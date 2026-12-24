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


class CaptionJournal:
    """Remember known caption sources without persisting text or authorizing downloads."""

    def __init__(self, client: RustUserClient, node: TaskNode, rule: ChatDownloadConfig) -> None:
        self.log = client.journal
        if not self.log or self.log.account != client.me.id:
            raise ValueError("account_mismatch")
        self.route = json.dumps([client.me.id, peer_key(node.chat_id), node.source_id, node.source_topic_id])
        db = self.log.db
        self.start = rule.last_read_message_id
        self.end = rule.end_message_id
        self.retry = frozenset(rule.ids_to_retry)
        with self.log.transaction():
            db.execute("""CREATE TABLE IF NOT EXISTS caption_sources(
                route TEXT NOT NULL, topic INTEGER NOT NULL, album TEXT NOT NULL,
                mid INTEGER NOT NULL, provider INTEGER NOT NULL, PRIMARY KEY(route,mid))""")
            db.execute("""CREATE INDEX IF NOT EXISTS caption_group ON caption_sources(
                route,topic,album)""")
            # A self-reference is a recent candidate. Other rows are dependencies.
            # Prune them only after the checkpoint no longer requires the target.
            settled = [
                (self.route, mid)
                for mid, in db.execute(
                    "SELECT mid FROM caption_sources WHERE route=? AND mid<>provider AND mid<?",
                    (self.route, rule.last_read_message_id),
                )
                if mid not in self.retry
            ]
            db.executemany("DELETE FROM caption_sources WHERE route=? AND mid=?", settled)

    def observe(self, rows: Iterable[UserMessage]) -> None:
        """Only a current, verified caption is a candidate for a future sibling."""
        values = list(rows)
        if not values:
            return
        with self.log.transaction():
            db = self.log.db
            db.executemany(
                "DELETE FROM caption_sources WHERE route=? AND topic=? AND album=? AND provider=?",
                ((self.route, self._topic(m), m.media_group_id, m.id) for m in values if not m.caption),
            )
            db.executemany(
                "INSERT OR REPLACE INTO caption_sources VALUES(?,?,?,?,?)",
                ((self.route, self._topic(m), m.media_group_id, m.id, m.id) for m in values if m.caption),
            )
            for message in values:
                if not message.caption:
                    self._bind(message)
            # Keep a bounded overlap across scans, never evict a dependency.
            db.execute(
                """DELETE FROM caption_sources WHERE route=? AND mid=provider AND mid<(
                       SELECT mid FROM caption_sources WHERE route=? AND mid=provider
                       ORDER BY mid DESC LIMIT 1 OFFSET 99)""",
                (self.route, self.route),
            )

    @staticmethod
    def _topic(message: UserMessage) -> int:
        return message.message_thread_id if message.chat.is_forum else 0

    def _bind(self, message: UserMessage) -> None:
        # A verified sibling can precede its history page. Pin its dependency
        # without adding it to the retry list or bypassing this run's limit.
        mid = message.id
        if mid not in self.retry and (mid < self.start or (self.end and mid > self.end)):
            return
        self.log.db.execute(
            """INSERT OR REPLACE INTO caption_sources
               SELECT route,topic,album,?,provider FROM caption_sources
               WHERE route=? AND topic=? AND album=? AND (mid=provider OR mid=?)
               ORDER BY CASE WHEN provider<=? THEN -provider ELSE provider END LIMIT 1""",
            (mid, self.route, self._topic(message), message.media_group_id, mid, mid),
        )

    def expected(self, message: UserMessage) -> int | None:
        if message.caption:
            return None
        row = self.log.db.execute(
            """SELECT provider FROM caption_sources WHERE route=? AND topic=? AND album=? AND mid=?""",
            (self.route, self._topic(message), message.media_group_id, message.id),
        ).fetchone()
        return row[0] if row else None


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
