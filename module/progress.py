"""Where a task stands: the next message to read, and the messages still unfinished.

A message is listed until it is finished. A ticket links unfinished work to the
engine's publication record. Only a delivery receipt proves that a send arrived.
"""

from __future__ import annotations

import json
import re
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

# Stop at the first uncertain result. Older tasks can already have larger counts.
MAX_SENDS = 1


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


def has_table(db: sqlite3.Connection, name: str) -> bool:
    """A new or pre-ticket journal can be inspected before the first scan."""
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def send_task(task: str) -> tuple[dict, dict] | None:
    """Only saved senders have a recoverable route. None of them reply to a message."""
    try:
        parts = json.loads(task)
    except (TypeError, ValueError):
        return None
    identity = {}
    match parts:
        case [account, "web", owner, source, target] if owner == account:
            topic = 0
        case [account, "bot", bot, owner, source, target, topic]:
            if type(bot) is not int or type(owner) is not int or bot <= 0 or owner <= 0:
                return None
            identity.update(bot_id=bot, owner_id=owner)
        case [account, "config", str(), source, target, topic]:
            pass
        case _:
            return None
    if (
        any(type(n) is not int for n in (account, source, target, topic))
        or account <= 0 or not source or not target or topic == 1 or not 0 <= topic < 2**31
    ):
        return None
    route = dict(account=account, source=source, target=target, topic=topic or None)
    return route, dict(kind=parts[1], **identity)


def untracked_sends(db: sqlite3.Connection, route: dict, *, task: str | None = None) -> dict[int, int]:
    """Find pre-ticket counts with no delivery record on this exact destination route."""
    if not has_table(db, "scan_pending"):
        return {}
    from tmd_grammers.reconcile import inspect_delivery

    held = {}
    rows = db.execute("SELECT task,mid,sends FROM scan_pending WHERE sends>0")
    for owner, mid, count in rows:
        if task is not None and owner != task:
            continue
        if not (parsed := send_task(owner)) or parsed[0] != route:
            continue
        entry = inspect_delivery(db, **route, message=mid)
        if entry and entry["state"] == "untracked":
            held[mid] = count
    return held


def _count_unknown(
    db: sqlite3.Connection, rows: Iterable[tuple[str, int, int]], unknown_ids: set[int]
) -> None:
    db.executemany(
        "UPDATE scan_pending SET sends=sends+1 WHERE task=? AND mid=? AND sends=? AND sends<?",
        ((task, mid, before, MAX_SENDS) for task, mid, before in rows if mid in unknown_ids),
    )


def settle_send_ticket(db: sqlite3.Connection, ticket: str, unknown_ids: set[int]) -> None:
    """Consume a staged selection once, in the journal's receipt transaction, including at startup."""
    if not db.in_transaction:
        raise sqlite3.ProgrammingError("invalid_scan_transaction")
    if not has_table(db, "scan_send_tickets"):
        return
    if unknown_ids:
        rows = db.execute("SELECT task,mid,before FROM scan_send_tickets WHERE ticket=?", (ticket,)).fetchall()
        _count_unknown(db, rows, unknown_ids)
    db.execute("DELETE FROM scan_send_tickets WHERE ticket=?", (ticket,))


class Progress:
    """One task's position, pending members and send counts."""

    def __init__(
        self, db: sqlite3.Connection, task: str, start: int, *, imported: Iterable[int] = ()
    ) -> None:
        """Continue the task. A start other than the recorded one was changed by the user."""
        self.db, self.task = db, task
        self._temporary = False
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
            db.execute(
                "CREATE TABLE IF NOT EXISTS scan_send_tickets("
                "ticket TEXT NOT NULL, task TEXT NOT NULL, mid INTEGER NOT NULL, before INTEGER NOT NULL, "
                "PRIMARY KEY(ticket,mid), UNIQUE(task,mid), "
                "FOREIGN KEY(task,mid) REFERENCES scan_pending(task,mid) ON DELETE CASCADE)"
            )
            row = db.execute("SELECT start,next FROM scan_progress WHERE task=?", (task,)).fetchone()
            self.start, self.next = start, row[1] if row and row[0] == start else start
            if not row or row[0] != start:
                db.execute("INSERT OR REPLACE INTO scan_progress VALUES(?,?,?)", (task, start, start))
            self.add(Pending(mid) for mid in imported)

    @classmethod
    def temporary(cls, start: int, *, imported: Iterable[int] = ()) -> Progress:
        """A manual task ends with the program."""
        progress = cls(sqlite3.connect(":memory:", isolation_level=None), "manual", start, imported=imported)
        progress._temporary = True
        return progress

    @staticmethod
    def known(db: sqlite3.Connection, *parts: object) -> bool:
        """Whether any task whose key begins with these parts has ever started."""
        if not has_table(db, "scan_progress"):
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

    @contextmanager
    def sending(self, db: sqlite3.Connection, ids: Collection[int]) -> Iterator[_SendAttempt]:
        """Bind the journal callbacks to this call, even when a retry reuses an operation ID."""
        attempt = _SendAttempt(self, db, ids)
        try:
            yield attempt
        finally:
            attempt.closed = True

    def _send_counts(self, ids: Collection[int]) -> dict[int, int]:
        marks = ",".join("?" for _ in ids)
        return dict(self.db.execute(
            f"SELECT mid,sends FROM scan_pending WHERE task=? AND mid IN ({marks})", (self.task, *ids)
        ))

    def _stage_send(self, ticket: str, before: dict[int, int]) -> None:
        """Attach all members or roll the journal transaction back. No publication yet."""
        staged = self.db.executemany(
            "INSERT INTO scan_send_tickets(ticket,task,mid,before) "
            "SELECT ?,task,mid,sends FROM scan_pending JOIN scan_progress USING(task) "
            "WHERE task=? AND mid=? AND sends=? AND sends<?",
            ((ticket, self.task, mid, n, MAX_SENDS) for mid, n in before.items()),
        )
        if staged.rowcount != len(before):
            raise sqlite3.IntegrityError("scan_changed")

    def remove(self) -> None:
        """Forget the task, inside the transaction that deletes its rule."""
        if self.closed:
            return
        with _transaction(self.db):
            parsed = send_task(self.task)
            held = untracked_sends(self.db, parsed[0], task=self.task) if parsed else {}
            for table in ("scan_send_tickets", "scan_pending", "scan_progress"):
                self.db.execute(f"DELETE FROM {table} WHERE task=?", (self.task,))
            # Without an operation the old count is the only evidence. Keep no
            # cursor, album or caption, so removing a rule cannot restart it.
            self.db.executemany(
                "INSERT INTO scan_pending(task,mid,sends) VALUES(?,?,?)",
                ((self.task, mid, n) for mid, n in held.items()),
            )
        # ListenerRules closes us after its outer transaction commits.
        if not self.db.in_transaction:
            self.closed = True


class _SendAttempt:
    """Snapshot one selection before queuing. Only durable tasks survive a restart."""

    def __init__(self, progress: Progress, db: sqlite3.Connection, ids: Collection[int]) -> None:
        if not progress._temporary and db is not progress.db:
            raise sqlite3.ProgrammingError("wrong_scan_database")
        self.progress, self.db = progress, db
        self.staged = self.closed = False
        self.before = progress._send_counts(ids)
        if (
            progress.closed or not ids or len(self.before) != len(ids)
            or any(type(n) is not int or not 0 <= n < MAX_SENDS for n in self.before.values())
        ):
            raise sqlite3.IntegrityError("scan_changed")

    def stage(self, db: sqlite3.Connection, ticket: str) -> bool:
        """Return whether the journal must call settle_send_ticket to finish this send."""
        if self.closed or db is not self.db or not db.in_transaction:
            raise sqlite3.ProgrammingError("invalid_scan_transaction")
        if self.progress.closed or self.staged:
            raise sqlite3.IntegrityError("inactive_scan")
        if not isinstance(ticket, str) or not re.fullmatch("[a-f0-9]{64}", ticket):
            raise sqlite3.IntegrityError("invalid_send_ticket")
        if self.progress._temporary:
            if self.progress._send_counts(self.before) != self.before:
                raise sqlite3.IntegrityError("scan_changed")
        else:
            self.progress._stage_send(ticket, self.before)
        self.staged = True
        return not self.progress._temporary

    def settled(self, unknown_ids: set[int]) -> None:
        """A manual task has a separate memory database. Update it only after commit."""
        if self.closed or not self.staged or self.progress.closed or not self.progress._temporary:
            return
        if self.db.in_transaction:
            raise sqlite3.ProgrammingError("invalid_scan_transaction")
        self.closed = True
        if unknown_ids:
            rows = ((self.progress.task, mid, n) for mid, n in self.before.items())
            with _transaction(self.progress.db):
                _count_unknown(self.progress.db, rows, unknown_ids)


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
