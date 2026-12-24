"""Lazy directory names for Telegram forum messages, pinned across retries."""

import asyncio
import os
import re
import stat
from typing import Awaitable, Callable

from loguru import logger

from utils.format import validate_title


TOPIC_PREFIXES = ("topic", "topic_id", "topic_title")
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]) *(\.|$)", re.I)


def topic_mode(prefixes: list[str]) -> str | None:
    choices = [key for key in prefixes if key in TOPIC_PREFIXES]
    if len(choices) > 1:
        raise ValueError("multiple_topic_folders")
    return choices[0] if choices else None


def component(title: str | None, topic: int, mode: str) -> str:
    """Reserve space for the ID even on byte-limited file systems."""
    if mode == "topic_id":
        return str(topic)
    if not isinstance(title, str):
        title = ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "_", validate_title(title)).strip()
    cleaned = cleaned.encode("utf-8", "ignore")[:160].decode("utf-8", "ignore").rstrip(". ")
    if not cleaned:
        return f"话题_{topic}"
    if _RESERVED.match(cleaned):
        cleaned = "_" + cleaned
    return f"{cleaned}_{topic}" if mode == "topic" else cleaned


def checked_join(parent: str, name: str) -> str:
    if (
        not name or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
        or name.endswith((".", " ")) or _RESERVED.match(name)
    ):
        raise ValueError("invalid_topic_directory")
    path = os.path.join(parent, name)
    try:
        meta = os.lstat(path)
    except FileNotFoundError:
        return path
    if (
        not stat.S_ISDIR(meta.st_mode)
        or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("unsafe_topic_directory")
    return path


class TopicFolders:
    """Reuse the first directory name in a given download root and account."""

    def __init__(self, journal) -> None:
        self._journal = journal
        self._names: dict[tuple[str, int, int, str], str] = {}
        self._locks: dict[tuple[str, int, int, str], asyncio.Lock] = {}
        self._fallback_logged = False

    async def resolve(
        self, root: str, chat: int, topic: int, mode: str,
        lookup: Callable[[int, int], Awaitable[str | None]],
    ) -> str:
        if type(chat) is not int or chat >= 0 or type(topic) is not int or not 0 < topic < 2**31:
            raise ValueError("invalid_topic_metadata")
        if mode == "topic_id":
            return str(topic)
        key = (os.path.normcase(os.path.realpath(root)), chat, topic, mode)
        if key in self._names:
            return self._names[key]
        async with self._locks.setdefault(key, asyncio.Lock()):
            if key in self._names:
                return self._names[key]
            name = self._pin(key, None)
            if name is None:
                try:
                    title = await asyncio.wait_for(lookup(chat, topic), 12)
                except (TimeoutError, OSError, ValueError, RuntimeError):
                    title = None
                if not title and not self._fallback_logged:
                    logger.warning("Forum title unavailable. Using numbered fallback directories.")
                    self._fallback_logged = True
                name = self._pin(key, component(title, topic, mode))
            self._names[key] = name
            return name

    def _pin(self, key: tuple[str, int, int, str], proposed: str | None) -> str | None:
        """Serialize reservations, keeping the transaction outside the Telegram call."""
        db = self._journal.db
        with self._journal.transaction():
            db.execute(
                "CREATE TABLE IF NOT EXISTS topic_folders (root TEXT, chat INTEGER, topic INTEGER, "
                "mode TEXT, name TEXT, folded TEXT, PRIMARY KEY(root, chat, topic, mode), "
                "UNIQUE(root, chat, mode, folded))"
            )
            found = db.execute(
                "SELECT name FROM topic_folders WHERE root=? AND chat=? AND topic=? AND mode=?", key
            ).fetchone()
            if found or proposed is None:
                return found[0] if found else None
            name = proposed
            suffix = 0
            while db.execute(
                "SELECT 1 FROM topic_folders WHERE root=? AND chat=? AND mode=? AND folded=?",
                (key[0], key[1], key[3], name.casefold()),
            ).fetchone():
                name = f"{proposed}_{key[2]}" + (f"_{suffix}" if suffix else "")
                suffix += 1
            db.execute("INSERT INTO topic_folders VALUES (?,?,?,?,?,?)", (*key, name, name.casefold()))
            return name
