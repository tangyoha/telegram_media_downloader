"""One durable record per message: what it is, and what is still owed for it.

The rows live beside the delivery receipts, in the same SQLite transaction.
config.yaml keeps settings and the next start. data.yaml is an export.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import TYPE_CHECKING

from loguru import logger

from module.config_yaml import peer_key
from module.topic_scope import album_key, eligible

if TYPE_CHECKING:
    from module.app import ChatDownloadConfig, TaskNode
    from module.user_client import RustUserClient
    from module.user_message import UserMessage

AlbumKey = tuple[int, str]
# An imported album does not say which topic it belongs to until it is read.
UNKNOWN_TOPIC = -1


class Work(IntEnum):
    """Only OWED authorizes a direct read later. Nothing here authorizes a send."""

    KNOWN = 0  # Seen beside another message. Completes an album or lends a caption.
    READ = 1  # Returned by history. This run has not reached a decision.
    OWED = 2  # Accepted for processing and unfinished.
    SENT = 3  # Submitted with an unproven result. Only the receipt can settle it.


@dataclass(frozen=True, slots=True)
class Member:
    mid: int
    work: Work
    # None means unverified, "" means not an album. "?8" is an old list
    # without a number, whose first member is 8.
    album: str | None = None
    topic: int = 0
    edited: int = 0
    captioned: bool = False

    @property
    def key(self) -> AlbumKey | None:
        return (self.topic, self.album) if self.album else None


def caption_rank(anchor: int, mid: int) -> int:
    """Prefer the nearest prior caption, then the first following one."""
    return -mid if mid <= anchor else mid


def _dump(value: object) -> str:
    return json.dumps(value, separators=(",", ":"))


def _initialize(db: sqlite3.Connection) -> None:
    """Create the tables once and move the rows of earlier previews into them."""
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "scan_members" in tables:
        return
    db.execute("""CREATE TABLE scan_members(
        route TEXT NOT NULL, mid INTEGER NOT NULL, work INTEGER NOT NULL,
        album TEXT, topic INTEGER NOT NULL, edited INTEGER NOT NULL,
        captioned INTEGER NOT NULL, PRIMARY KEY(route,mid))""")
    db.execute("""CREATE TABLE scan_tasks(
        task TEXT PRIMARY KEY, route TEXT NOT NULL,
        floor INTEGER NOT NULL, cursor INTEGER NOT NULL,
        exported_cursor INTEGER NOT NULL, exported_ids TEXT NOT NULL) WITHOUT ROWID""")
    if "album_pending" in tables:
        db.execute(
            """INSERT INTO scan_members SELECT route,mid,scanned,album,?,0,0 FROM album_pending""",
            (UNKNOWN_TOPIC,),
        )
        db.execute("DROP TABLE album_pending")
    for table, captioned in (("caption_providers", 1), ("caption_targets", 0)):
        if table not in tables:
            continue
        for route, topic, album, mid in db.execute(
            f"SELECT route,topic,album,mid FROM {table}"
        ).fetchall():
            account, peer, source, _ = json.loads(route)
            db.execute(
                "INSERT OR IGNORE INTO scan_members VALUES(?,?,?,?,?,0,?)",
                (_dump([account, "config", peer, source, None]), mid, Work.KNOWN, album, topic, captioned),
            )
        db.execute(f"DROP TABLE {table}")


class ScanState:
    """The members of one account and route. Memory changes only after a commit."""

    RECENT_CAPTIONS = 100

    def __init__(
        self, client: RustUserClient, kind: str, key: tuple, *,
        node: TaskNode | None = None, captions: bool = False,
    ) -> None:
        self.log = client.journal
        if not self.log or self.log.account != client.me.id:
            raise ValueError("account_mismatch")
        self.route = _dump([client.me.id, kind, *key])
        self.source, self.target = key[-2:]
        self.listener = kind != "config"
        self.node = node
        self.captions = captions and not self.target
        # The user's own start. Progress moves only the second value.
        self.floor = self.start = self.end = 0
        self.task: str | None = None
        self.problem: str | None = None
        # Set when a listener is removed. A late read must not recreate its rows.
        self.closed = False
        # Owed members that a read assigned to another album.
        self.conflicts: set[int] = set()
        self._verified: set[int] = set()
        self._exported: tuple[int, list[int]] | None = None
        with self.log.transaction():
            _initialize(self.log.db)
        self.members: dict[int, Member] = {}
        self.groups: dict[AlbumKey, set[int]] = {}
        for mid, work, album, topic, edited, captioned in self.log.db.execute(
            "SELECT mid,work,album,topic,edited,captioned FROM scan_members WHERE route=? ORDER BY rowid",
            (self.route,),
        ):
            self._put(Member(mid, Work(work), album, topic, edited, bool(captioned)))

    # Configured tasks

    @classmethod
    def open(
        cls, client: RustUserClient, node: TaskNode, rule: ChatDownloadConfig, *, captions: bool
    ) -> ScanState:
        """Reconcile the settings with the last saved position of this task."""
        source, target = node.source_id or node.chat_id, node.upload_telegram_chat_id or None
        peer = peer_key(node.chat_id)

        def load(*route: int | None) -> ScanState:
            return cls(client, "config", (peer, *route), node=node, captions=captions)

        state = load(source, target)
        task, listed = _dump([client.me.id, "config", peer]), set(rule.ids_to_retry)
        start, added, removed = rule.last_read_message_id, listed, set()
        saved = state.log.db.execute(
            "SELECT route,floor,cursor,exported_cursor,exported_ids FROM scan_tasks WHERE task=?", (task,)
        ).fetchone()
        old = state
        if saved:
            route, floor, cursor, exported_cursor, exported = saved
            exported = set(json.loads(exported))
            if route != state.route:
                old = load(*json.loads(route)[-2:])
            # Files equal to the last export were not edited. Whatever SQLite
            # holds beyond them was committed just before an interruption.
            # A new route has done nothing yet and begins where the file says.
            if old is state and (start in (exported_cursor, cursor) or rule.finish_task):
                state.floor = min(floor, start)
                if start == exported_cursor and not rule.finish_task:
                    start = cursor
            if listed in (exported, old.owed):
                added = set()
            else:
                added, removed = listed - exported, exported - listed
        old.receipts()
        waiting = old.owed - removed if old is not state else set()
        if waiting or added and (
            (rule.retry_route and rule.retry_route != (source, target))
            or (rule.retry_albums and not rule.retry_route)
        ):
            node.pending_retry_ids.update(waiting | added)
            # Name the paused messages and their route in data.yaml.
            rule.ids_to_retry = sorted(waiting | added)
            if waiting:
                rule.retry_route = old.source, old.target
            logger.warning("Pending retries paused. Check retry_route in data.yaml before resuming.")
            raise ValueError("retry_route_mismatch")
        if old is not state:
            # Rows only read for the former route were never promised to this one.
            old._commit({m.mid: None for m in old.members.values() if m.work is not Work.SENT})
            if old.members:
                logger.warning("Sends to the previous target still need verification")
            state.receipts()
        listing = None if rule.finish_task else (rule.last_read_message_id, sorted(listed))
        state._adopt(rule, task, start, added, removed, listing)
        rule.last_read_message_id = node.start_offset_id = start
        rule.ids_to_retry = sorted(state.owed)
        rule.state = state
        return state

    def _adopt(
        self, rule: ChatDownloadConfig, task: str, start: int, added: set[int], removed: set[int],
        listing: tuple[int, list[int]] | None,
    ) -> None:
        """Import listed IDs and apply a start the user moved by hand."""
        changes: dict[int, Member | None] = {}
        albums, gaps = (rule.retry_albums, rule.retry_album_gaps) if self.target else ({}, {})
        names = {
            mid: name if isinstance(name, str) else f"?{name}"
            for name, ids in albums.items() for mid in ids
        }
        anchored = {self.members[mid].key for mid in self.owed - removed}
        for mid in added:
            member = self.members.get(mid) or Member(mid, Work.OWED)
            if member.album is None and mid in names:
                member = replace(member, album=names[mid], topic=UNKNOWN_TOPIC)
            changes[mid] = replace(member, work=max(member.work, Work.OWED))
            anchored.add(member.key)
        for name, ids in gaps.items():
            for mid in ids - self.members.keys():
                changes[mid] = Member(mid, Work.KNOWN, name, UNKNOWN_TOPIC)
        # An album already being processed stays whole, even across a new start.
        anchored = anchored - {None} if self.target else set()
        for mid, member in self.members.items():
            skipped = mid < start and mid not in changes and member.key not in anchored and (
                member.work is Work.READ or (self.target and member.work is Work.KNOWN)
            )
            if skipped or mid in removed:
                changes[mid] = None
        self.task, self.start, self.end = task, start, rule.end_message_id
        self.floor = self.floor or start
        self._commit(changes, position=True)
        # What both files say now. Only a later difference is a user's edit.
        self.exported(*listing or (start, sorted(self.owed)))

    @property
    def owed(self) -> set[int]:
        return {m.mid for m in self.members.values() if m.work is Work.OWED}

    def receipts(self, ids: Iterable[int] | None = None) -> str | None:
        """Let delivery receipts settle, hold or release rows. Return what a person must check."""
        if not self.target:
            return None
        rows = [
            m for m in (self.members.values() if ids is None else map(self.members.get, ids))
            if m and m.work >= Work.READ
        ]
        found = self.log.delivery_states(self.source, self.target, sorted(m.mid for m in rows))
        changes: dict[int, Member | None] = {}
        problem = None
        for m in rows:
            state, _ = found.get(m.mid, (None, None))
            if state in ("unknown", "pending", "rejected"):
                changes[m.mid] = replace(m, work=Work.SENT)
                if problem != "send_unknown":
                    problem = "send_rejected" if state == "rejected" else "send_unknown"
            elif state == "confirmed" and m.work is not Work.READ:
                changes[m.mid] = None
            elif m.work is Work.SENT:
                # Verified absent, or never submitted.
                changes[m.mid] = replace(m, work=Work.OWED)
        self._commit(changes)
        if ids is None:
            self.problem = problem
        return problem

    def unproven(self, ids: list[int]) -> None:
        """A send ended without a result. Its receipt says which members it covered."""
        if not self.receipts(ids):
            self._commit({mid: replace(self.members[mid], work=Work.SENT) for mid in ids})

    def promote(self, ids: Iterable[int]) -> None:
        """The scan reached these rows and could not finish them."""
        self._commit({
            m.mid: replace(m, work=Work.OWED)
            for m in map(self.members.get, ids) if m and m.work < Work.OWED
        })

    def checkpoint(self, done: set[int], unfinished: set[int], cursor: int) -> None:
        """Commit outcomes and the next start together, before either YAML file."""
        changes: dict[int, Member | None] = {}
        for mid in done:
            if member := self.members.get(mid):
                keep = self.captions and member.captioned and member.key
                changes[mid] = replace(member, work=Work.KNOWN) if keep else None
        for mid in unfinished:
            member = self.members.get(mid) or Member(mid, Work.OWED)
            changes[mid] = replace(member, work=max(member.work, Work.OWED))
        for mid, member in self.members.items():
            # Once the start passes a row, history will not return it again.
            if member.work is Work.READ and mid < cursor and mid not in changes:
                changes[mid] = replace(member, work=Work.OWED)
        moved, self.start = self.start != cursor, cursor
        self._commit(changes, position=moved)

    def export(self, row: dict) -> list[int]:
        """Write the owed IDs in the form that data.yaml has always used."""
        ids = sorted(self.owed)
        row["ids_to_retry"] = ids
        albums: dict[str, list[int]] = {}
        if self.target:
            for mid in ids:
                if album := self.members[mid].album:
                    albums.setdefault(album, []).append(mid)
        groups = [
            members if album.startswith("?") else dict(group_id=album, ids=members)
            for album, members in albums.items()
            if (2 if album.startswith("?") else 1) <= len(members) <= 10
        ]
        for name, value in (
            ("retry_route", [self.source, self.target] if ids else None), ("retry_albums", groups)
        ):
            if value:
                row[name] = value
            else:
                row.pop(name, None)
        row.pop("retry_album_gaps", None)
        return ids

    def exported(self, start: int, ids: list[int]) -> None:
        """Remember the values on disk, so that an interruption is not taken for an edit."""
        if self._exported != (start, ids) and self._writable():
            with self.log.transaction():
                self.log.db.execute(
                    "UPDATE scan_tasks SET exported_cursor=?,exported_ids=? WHERE task=?",
                    (start, _dump(ids), self.task),
                )
            self._exported = start, ids

    # Reads

    def observe(self, rows: Iterable[UserMessage], work: Work = Work.KNOWN) -> None:
        """Record a verified read as a whole, before any of its rows is used."""
        batch = {row.id: row for row in rows}
        changes: dict[int, Member | None] = {}
        for mid, row in batch.items():
            topic, album = album_key(row)
            if self.listener and not album:
                continue
            old = self.members.get(mid)
            new = Member(
                mid, work, album, topic, row.edit_timestamp or 0,
                bool(row.caption) and (self.node is None or eligible(self.node, row)),
            )
            if old:
                if old.album is not None and (old.topic, old.album) != (topic, album):
                    if not self._rename(old, new, batch, changes):
                        self.conflicts.add(mid)
                        continue
                if new.edited < old.edited:
                    new = replace(new, edited=old.edited, captioned=old.captioned)
                new = replace(new, work=max(old.work, work))
            changes[mid] = new
        self._commit(changes)
        self._verified.update(batch)

    def _rename(
        self, old: Member, new: Member, batch: dict[int, UserMessage], changes: dict[int, Member | None]
    ) -> bool:
        """Accept a better identity. Refuse one that would split an album already owed."""
        same = bool(new.album) and (old.album == new.album or old.album.startswith("?"))
        siblings = self.groups.get(old.key, set()) if old.key else set()
        if same:
            # The number was missing, or the topic is known only now. Members
            # that no read has confirmed since then still belong together.
            confirmed = {mid for mid in siblings & batch.keys() if album_key(batch[mid])[1] == new.album}
            for mid in siblings - confirmed - self._verified:
                changes[mid] = replace(self.members[mid], album=new.album, topic=new.topic)
            return True
        return not (self.target and any(self.members[mid].work >= Work.OWED for mid in siblings))

    def required(self, key: AlbumKey) -> set[int]:
        return set(self.groups.get(key, ()))

    @property
    def anonymous(self) -> set[int]:
        """Old lists whose album is still unknown. Any new album could be theirs."""
        return {mid for key, ids in self.groups.items() if key[1].startswith("?") for mid in ids}

    def expected(self, message: UserMessage) -> int | None:
        """The caption this message inherits, even if its source is unavailable now."""
        if message.caption:
            return None
        return min(
            (
                mid for mid in self.groups.get(album_key(message), ())
                if mid != message.id and self.members[mid].captioned
            ),
            key=lambda mid: caption_rank(message.id, mid), default=None,
        )

    # Listeners

    def check_listener(self, rows: list[UserMessage]) -> set[int]:
        """A cursor must never pass a hole, even if the entire album disappears."""
        key, last = album_key(rows[0]), rows[-1].id
        return {mid for album, ids in self.groups.items() if album != key for mid in ids if mid <= last}

    @contextmanager
    def advance_through(self, cursor: int) -> Iterator[None]:
        """Commit the listener change and its members before touching memory."""
        passed = [mid for mid in self.members if mid <= cursor]
        with self.log.transaction():
            yield
            self.log.db.executemany(
                "DELETE FROM scan_members WHERE route=? AND mid=?", ((self.route, m) for m in passed)
            )
        for mid in passed:
            self._put(None, mid)

    # Storage

    def _writable(self) -> bool:
        """The final YAML export may follow the close of the journal."""
        try:
            return self.log.db.total_changes >= 0
        except sqlite3.ProgrammingError:
            return False

    def _put(self, member: Member | None, mid: int = 0) -> None:
        old = self.members.pop(mid or member.mid, None)
        if old and old.key:
            ids = self.groups[old.key]
            ids.discard(old.mid)
            if not ids:
                del self.groups[old.key]
        if member:
            self.members[member.mid] = member
            if member.key:
                self.groups.setdefault(member.key, set()).add(member.mid)

    def _retire(self, changes: dict[int, Member | None]) -> None:
        """Drop identities that no unfinished message depends on."""
        after = {**self.members, **changes}
        waiting = {
            m.key for m in after.values() if m and m.key and (
                m.work is not Work.KNOWN
                or (self.captions and m.mid >= self.start and (not self.end or m.mid <= self.end))
            )
        }
        idle = [m for m in after.values() if m and m.work is Work.KNOWN and m.key not in waiting]
        recent = [m for m in idle if m.captioned and m.key] if self.captions else []
        keep = {m.mid for m in recent[-self.RECENT_CAPTIONS:]}
        changes.update((m.mid, None) for m in idle if m.mid not in keep)

    def _commit(self, changes: dict[int, Member | None], *, position: bool = False) -> None:
        if self.closed:
            return
        changes = {mid: m for mid, m in changes.items() if self.members.get(mid) != m}
        if not changes and not position:
            return
        if not self.listener:
            self._retire(changes)
        sizes: dict[AlbumKey, set[int]] = {}
        for mid, m in changes.items():
            if m and m.key:
                sizes.setdefault(m.key, self.required(m.key)).add(mid)
        for key, ids in sizes.items():
            gone = {mid for mid in ids & changes.keys() if not changes[mid] or changes[mid].key != key}
            if len(ids - gone) > 10:
                raise ValueError("invalid_album")
        if self._writable():
            with self.log.transaction():
                self._write(changes, position)
        for mid, member in changes.items():
            self._put(member, mid)

    def _write(self, changes: dict[int, Member | None], position: bool) -> None:
        db = self.log.db
        db.executemany(
            "DELETE FROM scan_members WHERE route=? AND mid=?",
            ((self.route, mid) for mid, m in changes.items() if m is None),
        )
        db.executemany(
            "INSERT OR REPLACE INTO scan_members VALUES(?,?,?,?,?,?,?)",
            (
                (self.route, m.mid, m.work, m.album, m.topic, m.edited, m.captioned)
                for m in changes.values() if m
            ),
        )
        if position and self.task:
            db.execute(
                """INSERT INTO scan_tasks VALUES(?,?,?,?,-1,'[]') ON CONFLICT(task)
                   DO UPDATE SET route=excluded.route,floor=excluded.floor,cursor=excluded.cursor""",
                (self.task, self.route, self.floor, self.start),
            )
