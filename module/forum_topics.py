"""Forum metadata and stable per-account, per-source folder assignments."""

import asyncio
import re
import sqlite3
import unicodedata
from collections import OrderedDict
from time import monotonic

from utils.format import validate_title


FORMATS = {"both": "title_id", "name": "title", "id": "id"}
PARTS = ("chat_title", "topic", "media_datetime", "media_type")


def archive_spec(app):
    order = getattr(app, "file_path_prefix", ["chat_title", "media_datetime"])
    fmt = getattr(app, "topic_folder_format", "title_id")
    return dict(
        order=[key for key in order if key in PARTS],
        mode=next((k for k, v in FORMATS.items() if v == fmt), "both"),
    )


def valid_archive(value):
    return (
        isinstance(value, dict)
        and set(value) == {"order", "mode"}
        and value["mode"] in tuple(FORMATS)
        and isinstance(value["order"], list)
        and len(value["order"]) <= len(PARTS)
        and all(k in PARTS for k in value["order"])
        and len(value["order"]) == len(set(value["order"]))
    )


def _title(value):
    value = unicodedata.normalize("NFC", value)
    return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", value).strip()[:256]


def folder_name(topic, title, mode):
    """Return exactly one component, with room for an ID on all platforms."""
    fallback = f"Topic_{topic}"
    if mode == "id" or title == fallback:
        return fallback
    base = (
        validate_title(_title(title))
        .encode()[:160]
        .decode(errors="ignore")
        .rstrip(". ")
    )
    if not base:
        return fallback
    if re.fullmatch(
        r"(?i)CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", base.split(".")[0].rstrip()
    ):
        base = "_" + base
    return base if mode == "name" else f"{base} ({topic})"


class ForumTopics:
    """Cache Telegram pages briefly. Only folder assignments survive a restart."""

    def __init__(self, client):
        self.client = client
        self.owner = client.me.id
        self.journal = getattr(client, "journal", None)
        self.names = OrderedDict()
        self.pages = OrderedDict()
        self.folders = OrderedDict()
        self.previews = OrderedDict()
        self.lock = asyncio.Lock()
        self.ready = False

    def current(self):
        return self.owner == getattr(
            self.client.me, "id", None
        ) and self.journal is getattr(self.client, "journal", None)

    @staticmethod
    def _put(cache, key, value, bound=4096):
        cache[key] = value
        cache.move_to_end(key)
        if len(cache) > bound:
            cache.popitem(last=False)

    def folder(self, chat, topic, title, mode, *, reserve):
        key = (chat, topic, mode)
        if key in self.folders:
            return self.folders[key]
        if not reserve and (key, title) in self.previews:
            return self.previews[key, title]
        preferred = folder_name(topic, title, mode)
        if mode == "id":
            return preferred
        if not self.current() or self.journal is None:
            return f"Topic_{topic}"
        try:
            db = self.journal.db
            with self.journal.transaction():
                if self.journal.account != self.owner:
                    return f"Topic_{topic}"
                if not self.ready:
                    db.execute("""CREATE TABLE IF NOT EXISTS forum_folders (
                        owner INTEGER, chat INTEGER, topic INTEGER, mode TEXT,
                        folder TEXT NOT NULL, normalized TEXT NOT NULL,
                        PRIMARY KEY(owner,chat,topic,mode),
                        UNIQUE(owner,chat,mode,normalized))""")
                    self.ready = True
                row = db.execute(
                    "SELECT folder FROM forum_folders WHERE owner=? AND chat=? AND topic=? AND mode=?",
                    (self.owner, *key),
                ).fetchone()
                if row:
                    preferred = row[0]
                    if (
                        not preferred
                        or preferred.rstrip(". ") != preferred
                        or validate_title(preferred) != preferred
                    ):
                        return f"Topic_{topic}"
                else:
                    suffix = 0
                    base = preferred
                    while db.execute(
                        "SELECT 1 FROM forum_folders WHERE owner=? AND chat=? AND mode=? AND normalized=?",
                        (self.owner, chat, mode, preferred.casefold()),
                    ).fetchone():
                        suffix += 1
                        preferred = f"{base} ({topic})" + (
                            f"_{suffix}" if suffix > 1 else ""
                        )
                    if not reserve:
                        self._put(self.previews, (key, title), preferred, 256)
                        return preferred
                    db.execute(
                        "INSERT INTO forum_folders VALUES(?,?,?,?,?,?)",
                        (self.owner, *key, preferred, preferred.casefold()),
                    )
            # Reserving a previously unused name changes collision previews.
            self.previews.clear()
            self._put(self.folders, key, preferred)
            return preferred
        except sqlite3.Error:
            # A journal failure must not cause two named topics to share a folder.
            self.ready = False
            return f"Topic_{topic}"

    def _discard_pages(self, chat, query, topic):
        """Drop one cursor chain without disturbing other searches or title lookups."""
        for key in tuple(self.pages):
            if key[0] == chat and key[1] == query and key[3] == topic:
                del self.pages[key]

    async def page(self, chat, query="", offset=0, *, topic=None):
        """Expose numeric offsets only for cursors returned by this account."""
        async with self.lock:
            if not self.current():
                raise ValueError("user_session_closed")
            key = (chat, query, offset, topic)
            cached = self.pages.get(key)
            if cached and cached[0] > monotonic():
                return cached[1]
            cursor = None
            if offset:
                prev = self.pages.get((chat, query, offset - 1, topic))
                if not prev or prev[0] <= monotonic() or not prev[2]:
                    raise ValueError("invalid_offset")
                cursor = prev[2]
            else:
                # Later pages can outlive page zero after a refresh or eviction.
                # Their numeric offsets belong to the previous Telegram order.
                self._discard_pages(chat, query, topic)
            rows = []
            next_cursor = None
            limited = False
            fetch = getattr(getattr(self.client, "engine", None), "forum_topics", None)
            try:
                if not fetch:
                    raise NotImplementedError
                result = await asyncio.wait_for(
                    fetch(
                        chat,
                        query=query,
                        cursor=cursor,
                        limit=100,
                        ids=[topic] if topic else None,
                    ),
                    timeout=10,
                )
                for entry in result["topics"]:
                    tid, title = entry["id"], entry["title"]
                    if type(tid) is int and 0 < tid < 2**31 and isinstance(title, str):
                        rows.append((tid, _title(title) or f"Topic_{tid}"))
                next_cursor = result.get("next") if not topic else None
            except Exception:
                if offset:
                    # The picker retries from page zero. Never reuse a failed
                    # cursor or substitute cached names for a continuation.
                    self._discard_pages(chat, query, topic)
                    raise
                # A forum may still have downloadable messages after a topic
                # was deleted, or when Telegram denies the list request.
                limited = True
                rows = [
                    (tid, name)
                    for (peer, tid), (_, name) in self.names.items()
                    if peer == chat
                    and (not topic or tid == topic)
                    and query.casefold() in name.casefold()
                ][:100]
            if not self.current():
                raise ValueError("user_session_closed")
            expiry = monotonic() + (60 if limited else 300)
            for tid, title in rows:
                self._put(self.names, (chat, tid), (expiry, title))
            result = dict(
                topics=[dict(id=tid, name=name) for tid, name in rows],
                more=bool(next_cursor),
                offset=offset + 1,
                limited=limited,
            )
            self._put(self.pages, key, (expiry, result, next_cursor), 64)
            return result

    async def resolve(self, chat, topic):
        key = (chat, topic)
        if self.names.get(key, (0,))[0] <= monotonic():
            initial = await self.page(chat)
            if (
                self.names.get(key, (0,))[0] <= monotonic()
                and initial["more"]
                and not initial["limited"]
            ):
                await self.page(chat, topic=topic)
            if self.names.get(key, (0,))[0] <= monotonic():
                self._put(self.names, key, (monotonic() + 60, f"Topic_{topic}"))
        return self.names[key][1]


def catalog(client):
    store = getattr(client, "topic_catalog", None)
    if store is None or not store.current():
        client.topic_catalog = store = ForumTopics(client)
    return store


async def prepare_topic(client, app, node, message, *, reserve=False):
    """Use only a verified source forum, never the upload destination thread."""
    from module.user_message import UserMessage

    if not isinstance(message, UserMessage):
        return
    message.archive = getattr(node, "archive", None) or archive_spec(app)
    if not message.chat.is_forum or not message.message_thread_id:
        return
    chat, topic = message.chat.id, message.message_thread_id
    grouped = "topic" in message.archive["order"]
    mode = message.archive["mode"]
    # Avoid Telegram metadata RPCs for untracked downloads that need no title.
    track = getattr(getattr(node, "web_job", None), "ledger", None)
    if not track and (not grouped or mode == "id"):
        if grouped:
            message.topic_folder = f"Topic_{topic}"
        return
    store = catalog(client)
    message.topic_name = await store.resolve(chat, topic)
    if grouped:
        message.topic_folder = store.folder(
            chat, topic, message.topic_name, message.archive["mode"], reserve=reserve
        )
