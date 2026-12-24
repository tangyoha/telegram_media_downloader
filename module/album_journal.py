"""Durable constraints on album delivery. A snapshot never authorizes a send."""

from __future__ import annotations

import json
from contextlib import contextmanager
from collections.abc import Iterator
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from module.user_client import RustUserClient
    from module.user_message import UserMessage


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
        old = self.groups.get(album, set())
        new = set(ids) - old
        promoted = set(scanned) - self.scanned
        if not new and not promoted:
            return old
        if (
            not album
            or len(new) + len(old) > 10
            or any(type(mid) is not int or not 0 < mid < 2**31 for mid in new)
        ):
            raise ValueError("invalid_album")
        with self.log.transaction():
            self.log.db.executemany(
                "INSERT INTO album_pending(route,album,mid,scanned) VALUES(?,?,?,?)",
                ((self.route, album, mid, int(mid in promoted)) for mid in new),
            )
            if promoted & old:
                self.log.db.executemany(
                    "UPDATE album_pending SET scanned=1 WHERE route=? AND mid=?",
                    ((self.route, mid) for mid in promoted & old),
                )
        self.scanned.update(promoted)
        self.groups[album] = old | new
        return self.groups[album]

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
