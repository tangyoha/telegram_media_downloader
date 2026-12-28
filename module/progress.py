"""Where a task stands: the next message to read, and the messages still unfinished.

A message is listed from the moment it was read until it is finished. There is no
other state. Whether a send arrived is answered by the delivery receipts alone.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger

from module.config_yaml import peer_key

if TYPE_CHECKING:
    from module.app import ChatDownloadConfig, TaskNode
    from module.user_client import RustUserClient

# A send without a result is repeated until it was submitted this many times.
MAX_SENDS = 3


@dataclass(frozen=True, slots=True)
class Pending:
    mid: int
    # Empty for a single message, and for an imported ID that was never read.
    album: str = ""
    caption: str = ""
    sends: int = 0


@contextmanager
def _transaction(db: sqlite3.Connection) -> Iterator[None]:
    """Join the caller's transaction, or run one of our own."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def task_key(*parts: object) -> str:
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


class Progress:
    """One task's rows. Tasks never read each other's rows."""

    def __init__(
        self, db: sqlite3.Connection, task: str, start: int, *, imported: Iterable[int] = ()
    ) -> None:
        """Continue the task. A start other than the recorded one was changed by the user."""
        self.db, self.task = db, task
        # A stopped listener may still have a request in flight. It must not write again.
        self.closed = False
        with _transaction(db):
            db.execute(
                "CREATE TABLE IF NOT EXISTS scan_progress("
                "task TEXT PRIMARY KEY, start INTEGER NOT NULL, next INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS scan_pending("
                "task TEXT NOT NULL, mid INTEGER NOT NULL, album TEXT NOT NULL DEFAULT '', "
                "caption TEXT NOT NULL DEFAULT '', sends INTEGER NOT NULL DEFAULT 0, "
                "PRIMARY KEY(task,mid))"
            )
            row = db.execute("SELECT start,next FROM scan_progress WHERE task=?", (task,)).fetchone()
            self.start, self.next = start, row[1] if row and row[0] == start else start
            if not row or row[0] != start:
                db.execute("INSERT OR REPLACE INTO scan_progress VALUES(?,?,?)", (task, start, start))
            self.add(Pending(mid) for mid in imported)

    @classmethod
    def temporary(cls, start: int, *, imported: Iterable[int] = ()) -> Progress:
        """A manual task ends with the program."""
        return cls(sqlite3.connect(":memory:", isolation_level=None), "manual", start, imported=imported)

    @staticmethod
    def known(db: sqlite3.Connection, *parts: object) -> bool:
        """Whether any task whose key begins with these parts has ever started."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='scan_progress'").fetchone():
            return False
        prefix = task_key(*parts)[:-1] + ","
        return db.execute(
            "SELECT 1 FROM scan_progress WHERE substr(task,1,?)=? LIMIT 1", (len(prefix), prefix)
        ).fetchone() is not None

    def _many(self, sql: str, rows: Iterable[tuple]) -> None:
        if not self.closed:
            with _transaction(self.db):
                self.db.executemany(sql, rows)

    def add(self, rows: Iterable[Pending], following: int | None = None) -> None:
        """List messages before any work on them, together with the next position."""
        if self.closed:
            return
        with _transaction(self.db):
            self.db.executemany(
                "INSERT INTO scan_pending(task,mid,album,caption) VALUES(?,?,?,?) "
                "ON CONFLICT(task,mid) DO UPDATE SET album=excluded.album,caption=excluded.caption "
                "WHERE scan_pending.album=''",
                ((self.task, r.mid, r.album, r.caption) for r in rows),
            )
            if following is not None:
                self.db.execute("UPDATE scan_progress SET next=? WHERE task=?", (following, self.task))
        if following is not None:
            self.next = following

    def pending(self, *, album: str | None = None, mid: int | None = None) -> list[Pending]:
        where, value = ("", ()) if album is None and mid is None else (
            (" AND mid=?", (mid,)) if album is None else (" AND album=?", (album,))
        )
        return [
            Pending(*row) for row in self.db.execute(
                f"SELECT mid,album,caption,sends FROM scan_pending WHERE task=?{where} ORDER BY mid",
                (self.task, *value),
            )
        ]

    def finish(self, ids: Collection[int]) -> None:
        if ids:
            self._many("DELETE FROM scan_pending WHERE task=? AND mid=?", ((self.task, mid) for mid in ids))

    def keep_captions(self, captions: dict[int, str]) -> None:
        """A message kept for later may need the caption that its album shows now."""
        self._many(
            "UPDATE scan_pending SET caption=? WHERE task=? AND mid=? AND caption=''",
            ((caption, self.task, mid) for mid, caption in captions.items() if caption),
        )

    def count_send(self, ids: Collection[int], change: int) -> None:
        """Count a send before it is submitted. Take it back if it certainly did not happen."""
        self._many(
            "UPDATE scan_pending SET sends=max(0,sends+?) WHERE task=? AND mid=?",
            ((change, self.task, mid) for mid in ids),
        )

    def remove(self) -> None:
        """Forget the task, inside the transaction that deletes its rule."""
        with _transaction(self.db):
            for table in ("scan_pending", "scan_progress"):
                self.db.execute(f"DELETE FROM {table} WHERE task=?", (self.task,))


def _continue_renamed(client: RustUserClient, chat: tuple[int, str, str], route: tuple[int, ...]) -> None:
    """A rule that only spells its chat differently goes on where the former one stood."""
    db = client.journal.db
    if not Progress.known(db, *chat[:2]):
        return
    tasks = [json.loads(task) for task, in db.execute("SELECT task FROM scan_progress")]
    names = {key[2] for key in tasks if (*key[:2], *key[3:]) == (*chat[:2], *route)}
    if not names or chat[2] in names:
        return
    # A rule that still exists keeps its own progress.
    for name in sorted(names.difference(map(peer_key, client.app.chat_download_config)))[:1]:
        with _transaction(db):
            for table in ("scan_progress", "scan_pending"):
                db.execute(
                    f"UPDATE {table} SET task=? WHERE task=?",
                    (task_key(*chat, *route), task_key(*chat[:2], name, *route)),
                )


def configured_progress(
    client: RustUserClient, node: TaskNode, rule: ChatDownloadConfig, *, skip: Collection[int] = ()
) -> Progress:
    """Continue a rule of config.yaml with the IDs it lists.

    Its first run ever also adopts the list of an old version.
    """
    db, chat = client.journal.db, (client.me.id, "config", peer_key(node.chat_id))
    route = (node.source_id, node.upload_telegram_chat_id or 0, node.topic_id or 0)
    _continue_renamed(client, chat, route)
    imported = set(rule.ids_to_retry)
    if not Progress.known(db, *chat):
        if rule.retry_error:
            raise rule.retry_error
        imported.update(rule.old_retries)
    progress = Progress(
        db, task_key(*chat, *route), rule.last_read_message_id, imported=imported.difference(skip),
    )
    # They are on the task's list now. Left in the file, a crash would repeat them.
    listed, rule.ids_to_retry, rule.retries_imported = rule.ids_to_retry, [], True
    if listed:
        try:
            client.app.update_config()
        except (OSError, ValueError) as exc:
            logger.warning("ids_to_retry could not be removed from config.yaml yet ({})", type(exc).__name__)
    return progress


def listener_progress(client: RustUserClient, kind: str, key: tuple[int, ...], cursor: int) -> Progress:
    """The rule keeps the message it started after. Everything later lives here."""
    return Progress(client.journal.db, task_key(client.me.id, kind, *key), cursor + 1)
