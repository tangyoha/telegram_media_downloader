"""Durable constraints on album delivery. A snapshot never authorizes a send."""

from __future__ import annotations

import json
from contextlib import contextmanager
from collections.abc import Iterator
from typing import TYPE_CHECKING, Iterable

from module.config_yaml import peer_key

if TYPE_CHECKING:
    from module.app import ChatDownloadConfig, TaskNode
    from module.user_client import RustUserClient
    from module.user_message import UserMessage


def caption_rank(anchor: int, mid: int) -> int:
    """Prefer the nearest prior caption, then the first following one."""
    return -mid if mid <= anchor else mid


class CaptionJournal:
    """Track unsettled photos independently of the captions currently available."""

    RECENT_PROVIDERS = 100

    def __init__(self, client: RustUserClient, node: TaskNode, rule: ChatDownloadConfig) -> None:
        self.log = client.journal
        if not self.log or self.log.account != client.me.id:
            raise ValueError("account_mismatch")
        self.route = json.dumps([client.me.id, peer_key(node.chat_id), node.source_id, node.source_topic_id])
        self.start = rule.last_read_message_id
        self.end = rule.end_message_id
        self.retry = frozenset(rule.ids_to_retry)
        db = self.log.db
        with self.log.transaction():
            self._initialize()
            # Only a saved checkpoint can retire a target. An edit, a short
            # snapshot or a transfer starting says nothing about completion.
            settled = [
                (self.route, mid)
                for mid, in db.execute(
                    "SELECT mid FROM caption_targets WHERE route=? AND mid<?",
                    (self.route, self.start),
                )
                if mid not in self.retry
            ]
            db.executemany("DELETE FROM caption_targets WHERE route=? AND mid=?", settled)
            db.executemany(
                """INSERT OR IGNORE INTO caption_targets
                   SELECT * FROM caption_providers WHERE route=? AND mid=?""",
                ((self.route, mid) for mid in self.retry),
            )
            self._prune_candidates()

    def _initialize(self) -> None:
        db = self.log.db
        tables = {name for name, in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'caption_%'"
        )}
        if "caption_targets" in tables:
            return
        db.execute("""CREATE TABLE caption_targets(
            route TEXT NOT NULL, topic INTEGER NOT NULL, album TEXT NOT NULL,
            mid INTEGER NOT NULL, PRIMARY KEY(route,mid)) WITHOUT ROWID""")
        db.execute("CREATE INDEX caption_waiting ON caption_targets(route,topic,album)")
        db.execute("""CREATE TABLE caption_providers(
            route TEXT NOT NULL, topic INTEGER NOT NULL, album TEXT NOT NULL,
            mid INTEGER NOT NULL, PRIMARY KEY(route,mid))""")
        db.execute("CREATE INDEX caption_available ON caption_providers(route,topic,album)")
        if "caption_sources" in tables:
            # Upgrade the preview's combined representation once, in this transaction.
            db.execute("""INSERT INTO caption_targets SELECT route,topic,album,mid
                          FROM caption_sources WHERE mid<>provider""")
            db.execute("""INSERT OR IGNORE INTO caption_providers SELECT route,topic,album,provider
                          FROM caption_sources WHERE provider>0 ORDER BY rowid""")

    @staticmethod
    def _topic(message: UserMessage) -> int:
        return message.message_thread_id if message.chat.is_forum else 0

    def _key(self, message: UserMessage) -> tuple[str, int, str]:
        return self.route, self._topic(message), message.media_group_id

    def observe(self, rows: Iterable[UserMessage]) -> None:
        """Record verified edits and target identities before pruning any group."""
        batch = list(rows)
        if not batch:
            return
        db = self.log.db
        with self.log.transaction():
            db.executemany(
                "DELETE FROM caption_providers WHERE route=? AND topic=? AND album=? AND mid=?",
                ((*self._key(m), m.id) for m in batch if not m.caption),
            )
            db.executemany(
                "INSERT OR REPLACE INTO caption_providers VALUES(?,?,?,?)",
                ((*self._key(m), m.id) for m in batch if m.caption),
            )
            for m in batch:
                if m.id in self.retry or (
                    m.id >= self.start and (not self.end or m.id <= self.end)
                    and self._preferred_other(m) is not None
                ):
                    self._retain(m)
            self._prune_candidates()

    def _prune_candidates(self) -> None:
        self.log.db.execute(
            """DELETE FROM caption_providers WHERE rowid IN (
                 SELECT c.rowid FROM caption_providers c
                  WHERE c.route=? AND NOT EXISTS (
                    SELECT 1 FROM caption_targets t
                     WHERE t.route=c.route AND t.topic=c.topic AND t.album=c.album)
                  ORDER BY c.rowid DESC LIMIT -1 OFFSET ?)""",
            (self.route, self.RECENT_PROVIDERS),
        )

    def _retain(self, message: UserMessage) -> None:
        self.log.db.execute(
            "INSERT OR IGNORE INTO caption_targets VALUES(?,?,?,?)",
            (*self._key(message), message.id),
        )

    def retain(self, message: UserMessage) -> None:
        """A queued or deferred photo may need a caption observed later."""
        if message.media_group_id:
            with self.log.transaction():
                self._retain(message)

    def _preferred_other(self, message: UserMessage) -> int | None:
        rows = self.log.db.execute(
            """SELECT mid FROM caption_providers
               WHERE route=? AND topic=? AND album=? AND mid<>?""",
            (*self._key(message), message.id),
        )
        return min((mid for mid, in rows), key=lambda mid: caption_rank(message.id, mid), default=None)

    def expected(self, message: UserMessage) -> int | None:
        return None if message.caption else self._preferred_other(message)


class AlbumJournal:
    """One account and route, using the same SQLite lease as delivery receipts."""

    def __init__(self, client: RustUserClient, kind: str, key: tuple) -> None:
        self.log = client.journal
        if not self.log or self.log.account != client.me.id:
            raise ValueError("account_mismatch")
        self.route = json.dumps([client.me.id, kind, *key], separators=(",", ":"))
        db = self.log.db
        db.execute("""CREATE TABLE IF NOT EXISTS album_pending(
            route TEXT NOT NULL, album TEXT NOT NULL, mid INTEGER NOT NULL,
            scanned INTEGER NOT NULL, PRIMARY KEY(route,mid)) WITHOUT ROWID""")
        # Set when the listener is removed. A late read must not recreate its rows.
        self.closed = False
        self.groups: dict[str, set[int]] = {}
        self.scanned: set[int] = set()
        for album, mid, scanned in db.execute(
            "SELECT album,mid,scanned FROM album_pending WHERE route=?", (self.route,)
        ):
            self.groups.setdefault(album, set()).add(mid)
            if scanned:
                self.scanned.add(mid)

    def remember(
        self, album: str, ids: Iterable[int], *, scanned: Iterable[int] = ()
    ) -> set[int]:
        """Union before exposing progress. A later, shorter read cannot erase evidence."""
        self.merge({album: set(ids)}, set(scanned))
        return self.groups.get(album, set())

    def merge(self, groups: dict[str, set[int]], scanned: set[int]) -> None:
        """Commit a whole read before its first row can leave the iterator."""
        if self.closed:
            return
        additions = []
        promoted = scanned - self.scanned
        for album, ids in groups.items():
            old = self.groups.get(album, set())
            if (
                not album or len(old | ids) > 10
                or any(type(mid) is not int or not 0 < mid < 2**31 for mid in ids)
            ):
                raise ValueError("invalid_album")
            additions.extend((self.route, album, mid, int(mid in promoted)) for mid in ids - old)
        if not additions and not promoted:
            return
        with self.log.transaction():
            self.log.db.executemany(
                "INSERT INTO album_pending(route,album,mid,scanned) VALUES(?,?,?,?)", additions
            )
            self.log.db.executemany(
                "UPDATE album_pending SET scanned=1 WHERE route=? AND mid=?",
                ((self.route, mid) for mid in promoted.difference(row[2] for row in additions)),
            )
        self.scanned.update(promoted)
        for album, ids in groups.items():
            self.groups.setdefault(album, set()).update(ids)

    def recover(self, album: str, start: int, retries: frozenset[int]) -> set[int]:
        """Reconcile a SQLite-only observation with the current authorized range."""
        members = self.groups[album]
        excluded = {mid for mid in members if mid < start and mid not in retries}
        observed = (members - excluded) & self.scanned
        if not observed:
            self.completed(album)
        elif excluded:
            with self.log.transaction():
                self.log.db.executemany(
                    "DELETE FROM album_pending WHERE route=? AND mid=?",
                    ((self.route, mid) for mid in excluded),
                )
            members.difference_update(excluded)
            self.scanned.difference_update(excluded)
        return observed

    def completed(self, album: str) -> None:
        if album in self.groups:
            with self.log.transaction():
                self.log.db.execute(
                    "DELETE FROM album_pending WHERE route=? AND album=?",
                    (self.route, album),
                )
            self.scanned.difference_update(self.groups.pop(album))

    def check_listener(self, rows: list[UserMessage]) -> None:
        """A cursor must never pass a hole, even if the entire album disappears."""
        ids = {row.id for row in rows}
        for album, required in self.groups.items():
            if ids & required and rows[0].media_group_id != album:
                raise ValueError("source_changed")
            if album != rows[0].media_group_id and min(required) <= rows[-1].id:
                raise ValueError("album_pending")

    @contextmanager
    def advance_through(self, cursor: int) -> Iterator[None]:
        """Commit the listener change and pending rows before touching memory."""
        with self.log.transaction():
            yield
            if self.groups:
                self.log.db.execute(
                    "DELETE FROM album_pending WHERE route=? AND mid<=?",
                    (self.route, cursor),
                )
        if self.groups:
            self.groups = {
                key: {mid for mid in ids if mid > cursor}
                for key, ids in self.groups.items() if max(ids) > cursor
            }
