"""The one route from Telegram history to a finished message, shared by every task.

read a page and list it -> drop what was given up or delivered -> assemble the
album -> judge -> download or send -> take it off the list, or keep it for later

Only this module reads history and albums for a task. Subclasses do the work.
"""

from __future__ import annotations

import asyncio
import math
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from loguru import logger

from module.download_results import failed_clause, rejected
from module.forum_topics import prepare_topic
from module.progress import Pending, Progress
from module.pyrogram_extension import set_meta_data
from module.topic_scope import album_key, eligible, in_source
from module.user_client import user_problem
from utils.meta_data import MetaData

if TYPE_CHECKING:
    from module.app import Application, TaskNode
    from module.user_client import RustUserClient
    from module.user_message import UserMessage

# An album is "topic/number", a single message is its own ID.
Key = str | int


def needs_caption(app: Application, expression: str | None) -> bool:
    if "caption" in getattr(app, "file_name_prefix", ()):
        return True
    fields = app.download_filter.fields(expression) if expression else set()
    return not fields.isdisjoint({"caption", "message_caption"})


def merge_newest(known: dict[int, UserMessage], rows: Iterable[UserMessage]) -> None:
    """Keep the latest edit of each message. The copy already held wins a tie."""
    for row in rows:
        held = known.get(row.id)
        if held is None or (row.edit_timestamp or 0) > (held.edit_timestamp or 0):
            known[row.id] = row


def nearest_first(mid: int) -> Callable[[int], tuple[int, int]]:
    """A download prefers its own caption, then the nearest earlier one, then a later one."""
    return lambda other: (0, mid - other) if other <= mid else (1, other - mid)


def album_caption(
    node: TaskNode, mid: int, album: dict[int, UserMessage], *,
    forwarding: bool, saved: dict[int, str] | None = None,
) -> str:
    """The caption this album member is judged by. Saved text only replaces missing reads."""
    order = (lambda other: other) if forwarding else nearest_first(mid)
    row = album.get(mid)
    texts = {other: text for other, text in (saved or {}).items() if text and other not in album}
    texts |= {
        m.id: m.caption for m in album.values()
        if m.caption and (row is None or album_key(m) == album_key(row))
        and (not forwarding or not m.has_protected_content) and eligible(node, m)
    }
    if not texts and saved and not any(m.edit_timestamp for m in album.values()):
        # Without an edit nobody removed a caption, so its source is gone and only lent it.
        texts = {other: text for other, text in saved.items() if text}
    if mid in texts:
        return texts[mid]
    return texts[min(texts, key=order)] if texts else ""


def refusal(
    app: Application, node: TaskNode, row: UserMessage, caption: str, *, forwarding: bool, shared: str = ""
) -> tuple[str, str] | None:
    """Why this message is not wanted: its source, then the filter, then the ad list.

    Returns the reason and the part of the filter that failed.
    """
    if not in_source(node, row):
        return "scope", ""
    if not eligible(node, row):
        return "unsupported", ""
    if forwarding:
        caption = caption or row.text or ""
    meta = MetaData()
    set_meta_data(meta, row, caption)
    if not app.exec_filter(node, meta):
        return "filter", failed_clause(app, node.download_filter)
    if forwarding and any(text and app.is_match_advertisement(text) for text in (caption, shared)):
        return "advertisement", ""
    return None


async def single_caption(
    client: RustUserClient, app: Application, node: TaskNode, row: UserMessage, expression: str | None
) -> None:
    """Pin the caption of one linked message. Its album only lends the text."""
    row.download_caption = row.caption
    if row.caption or not row.media_group_id or not eligible(node, row) or not needs_caption(app, expression):
        return
    album = {row.id: row}
    try:
        merge_newest(album, await client.get_media_group(row.chat.id, row.id))
    except Exception as exc:
        if not client.missing_read(exc, album=True):
            raise
    if album[row.id].edit_timestamp != row.edit_timestamp:
        raise ValueError("source_changed")
    row.download_caption = album_caption(node, row.id, album, forwarding=False) or None


def single_refusal(
    app: Application, node: TaskNode, message: UserMessage, expression: str | None, alias: int | str
) -> tuple[str, str] | None:
    """Judge one linked message synchronously, after the final stop check."""
    if message.id in app.skipped_ids(message.chat, alias):
        return "scope", ""
    if not expression:
        return None
    node.download_filter = expression
    return refusal(app, node, message, message.download_caption or "", forwarding=False)


# The target does not take such a message. A listener asks again after a restart.
REFUSED = {"content_protected", "media_forbidden", "text_forbidden", "unsupported_media", "unsupported_message"}


class Incomplete(Exception):
    """Known members could not be read. Other messages continue."""


class RoundOver(ValueError):
    """Trying more messages is pointless now. The next round continues."""


@dataclass
class _Unit:
    """One message or album being worked on. It ends when every member has a result."""

    key: Key
    waiting: set[int]
    ids: frozenset[int]
    absent: list[int]
    captions: dict[int, str]
    failed: dict[int, str] = field(default_factory=dict)


@dataclass
class _Failure:
    tries: int
    round: int
    due: float
    code: str
    absent: list[int]


class Scan:
    forwarding = False
    # A one-shot task repeats what is left after these pauses, in seconds.
    DELAYS = (5, 30)
    # A lasting task waits this long before it repeats a failure, then twice as long.
    PAUSE = 60
    MAX_PAUSE = 3600
    # A known but unreadable member holds its album for this many attempts.
    TRIES = 3
    # A listener reads this many new messages before it returns to what is left.
    ROUND = 100

    def __init__(
        self, client: RustUserClient, app: Application, node: TaskNode, progress: Progress,
        *, grouped: bool = True, skip: Collection[int] = (), live: bool = False,
    ) -> None:
        self.client, self.app, self.node, self.progress = client, app, node, progress
        self.source = node.source_id or node.chat_id
        # Without captions, album members are downloaded independently.
        self.grouped = grouped
        self.skip = frozenset(skip)
        self.live = live
        self.patient = live
        self.count = self.round = 0
        # Messages before this one were listed earlier, and may be finished.
        self._first = progress.next
        self.failures: dict[Key, _Failure] = {}
        self._open: dict[int, _Unit] = {}
        # Finished members of an album that is not finished yet.
        self._partial: dict[Key, set[int]] = {}
        # Finished through an album lookup before history reached them.
        self._ahead: set[int] = set()
        # Albums at the end of a live channel may still be growing.
        self._growing: set[Key] = set()
        # Results that can wait for the end of the page before they are saved.
        self._finished: set[int] = set()
        self._broken = False
        node.scan = self

    # What subclasses provide.

    async def _start(self, key: Key, rows: list[UserMessage]) -> None:
        """Begin the work. Every row must end in settle(), unless the task stops."""
        raise NotImplementedError

    async def _refuse(self, row: UserMessage, reason: str, clause: str) -> None:
        raise NotImplementedError

    def _delivered(self, ids: Collection[int]) -> set[int]:
        return set()

    # Running.

    def stopped(self) -> bool:
        return (
            self.node.is_stop_transmission or not self.app.is_running
            or bool(getattr(getattr(self.app, "task_registry", None), "closing", False))
        )

    async def run(self) -> list[int]:
        """Read to the end, repeat what failed, and return the IDs that are still open."""
        for index, delay in enumerate((0, *self.DELAYS)):
            if delay:
                await self.node.wait_retry(delay)
            if self.stopped():
                return []
            try:
                await self.once()
            except Exception as exc:
                if self.stopped():
                    return []
                if isinstance(exc, RoundOver) and user_problem(exc) == "send_review":
                    break  # A new automatic round would put more messages at risk.
                if index == len(self.DELAYS):
                    raise
                logger.warning("Scan interrupted, trying again ({})", user_problem(exc))
            else:
                if self.patient or not any(self._retryable(key) for key in self.failures):
                    break
        return [] if self.stopped() else self.unfinished()

    async def once(self) -> None:
        """New messages first, then whatever an earlier attempt left on the list."""
        self.round += 1
        self._first = self.progress.next
        self._broken = False
        try:
            await self._read_history()
            # What is still being downloaded is on the list as well.
            await self._settled()
            self._first = self.progress.next
            if not self.stopped():
                await self._read_listed()
        except Exception:
            await self._end_round()
            raise
        await self._end_round()

    async def _settled(self) -> None:
        """Wait for the workers that still download files of this round."""
        while self._open and not self.stopped():
            await asyncio.sleep(0.05)
        if self._ahead:
            # After a restart only the saved position tells that these are finished.
            known = self._ahead | self.skip | {row.mid for row in self.progress.pending()}
            end = max(self._ahead) + 1
            self._list((), next((mid for mid in range(self.progress.next, end) if mid not in known), end))
        self._save()

    async def _end_round(self) -> None:
        await self._settled()
        if not self.stopped():
            self._report()

    def _save(self) -> None:
        self.progress.finish(self._finished)
        self._finished.clear()

    def unfinished(self) -> list[int]:
        return [
            row.mid for row in self.progress.pending()
            if self._in_range(row.mid) and self._key(row) not in self._growing
            and row.mid not in self._partial.get(self._key(row), ())
        ]

    def hurry(self) -> None:
        """The user asked to try again, so no failure has to wait any longer."""
        for failure in self.failures.values():
            failure.due = 0

    def problem(self) -> str | None:
        """Why messages are left over. One that cannot be read may simply be deleted."""
        codes = (failure.code for failure in self.failures.values())
        return next((code for code in codes if code != "message_unavailable"), None)

    def unreadable(self) -> str:
        """Nothing went wrong, but some messages cannot be read. They may be deleted."""
        return "album_incomplete" if self.node.missing_album_ids else "message_unavailable"

    def _report(self) -> None:
        # Nothing is left of a failure that the user or another task has settled.
        left = {self._key(row) for row in self.progress.pending()}
        self.failures = {key: failure for key, failure in self.failures.items() if key in left}
        ids = self.unfinished()
        self.node.pending_retry_ids = set(ids)
        self.node.missing_album_ids = sorted(
            {mid for key, f in self.failures.items() if isinstance(key, str) for mid in f.absent}
        )

    # Reading.

    def _in_range(self, mid: int) -> bool:
        return not self.node.end_offset_id or mid <= self.node.end_offset_id

    def _key(self, row: Pending) -> Key:
        return row.album or row.mid

    def _entry(self, row: UserMessage) -> Pending:
        if not self.grouped or not row.media_group_id:
            return Pending(row.id)
        usable = eligible(self.node, row) and not (self.forwarding and row.has_protected_content)
        return Pending(row.id, "{}/{}".format(*album_key(row)), row.caption or "" if usable else "")

    def _list(self, rows: Collection[UserMessage], following: int | None = None) -> set[int]:
        """Record rows before working on them. Return those that still need work."""
        ids = {row.id for row in rows}
        ids -= self.skip | self._ahead | self._delivered(ids)
        self.progress.add([self._entry(row) for row in rows if row.id in ids], following)
        if following is not None:
            self._ahead = {mid for mid in self._ahead if mid >= following}
        return ids

    async def _read_history(self) -> None:
        # Albums that may continue on the next page, and whatever follows them.
        held: dict[Key, dict[int, UserMessage]] = {key: {} for key in self._growing}
        self._growing.clear()
        node, end = self.node, self.node.end_offset_id
        left = node.limit - self.count if node.limit else self.ROUND if self.live else 0
        if self.progress.next >= 2**31 or (end and self.progress.next > end) or (node.limit and left <= 0):
            return
        pages: deque[tuple[list[UserMessage], set[int], bool]] = deque()

        def observe(rows: list[UserMessage], following: int | None) -> None:
            if any(row.id < self.progress.next or not self._in_range(row.id) for row in rows):
                raise ValueError("source_changed")
            if rows:
                self.count += len(rows)
                pages.append((rows, self._list(rows, following or rows[-1].id + 1), following is None))
            elif following:
                self._list((), following)

        topic = node.source_topic_id
        topics = {topic} if topic is not None else self.app.download_filter.topics(node.download_filter)
        async for _ in self.client.history(
            self.source, cursor=self.progress.next, end=end, limit=left, ascending=True, observe=observe, topics=topics
        ):
            while pages:
                await self._page(*pages.popleft(), held)
            if self.stopped():
                return
        for key, rows in held.items():
            if self.live and isinstance(key, str) and rows and max(rows) == self.progress.next - 1:
                # The newest album may still be growing. Send it on the next round.
                self._growing.add(key)
            else:
                await self._attempt(key, rows)

    async def _page(
        self, rows: list[UserMessage], wanted: set[int], last: bool, held: dict[Key, dict[int, UserMessage]]
    ) -> None:
        keys = {row.id: self._key(self._entry(row)) for row in rows}
        # An album has at most ten members. The newest one of a live channel may still grow.
        tail = {keys[row.id] for row in rows[-10:]} if not last else {keys[rows[-1].id]} if self.live else set()
        for row in rows:
            key = keys[row.id]
            if isinstance(key, str) or key in wanted:
                held.setdefault(key, {})[row.id] = row
        # Whatever follows an unfinished album waits for it, so the order is kept.
        for key in list(held):
            if isinstance(key, str) and key in tail:
                break
            await self._attempt(key, held.pop(key))
        self._save()

    async def _read_listed(self) -> None:
        """Messages listed earlier: by a previous run, or by an attempt that failed."""
        now = time.monotonic()
        units: dict[Key, list[int]] = {}
        for row in self._drop(self.progress.pending()):
            key = self._key(row)
            failure = self.failures.get(key)
            if (
                self._in_range(row.mid) and key not in self._growing
                and (failure is None or (failure.round < self.round and failure.due <= now))
            ):
                units.setdefault(key, []).append(row.mid)
        # An old failure never delays a message that was not tried yet.
        order = sorted(units, key=lambda key: (key in self.failures, units[key][0]))
        if self.live:
            # Those that waited longest come first, so that each one gets its turn.
            due = {key: failure.due for key, failure in self.failures.items()}
            order = sorted(order, key=lambda key: due.get(key, 0))[: self.ROUND]
        for index in range(0, len(order), 50):
            batch = order[index : index + 50]
            await self.node.wait_resume()
            if self.stopped():
                return
            ids = sorted(mid for key in batch for mid in units[key])
            found = {row.id: row for row in await self.client.get_messages(self.source, ids)}
            # An imported ID learns its album here.
            self._list(found.values())
            groups: dict[Key, dict[int, UserMessage]] = {}
            for key in batch:
                for mid in units[key]:
                    row = found.get(mid)
                    own = self._key(self._entry(row)) if row and isinstance(key, int) else key
                    groups.setdefault(own, {}).update({mid: row} if row else {})
            for key, rows in groups.items():
                await self._attempt(key, rows, read=ids)
            self._save()

    # One message or album.

    def _drop(self, rows: list[Pending]) -> list[Pending]:
        """Take off the list what the user gave up and what a receipt confirms."""
        ids = {row.mid for row in rows}
        gone = ids & self.skip | self._delivered(ids)
        lost = {row.album: row.caption for row in rows if row.mid in gone and row.album and row.caption}
        rows = [row for row in rows if row.mid not in gone]
        if gone:
            self.progress.keep_captions({r.mid: lost[r.album] for r in rows if r.album in lost})
            self.progress.finish(gone)
        return rows

    def _listed(self, key: Key) -> list[Pending]:
        return self.progress.pending(album=key) if isinstance(key, str) else self.progress.pending(mid=key)

    def _todo(self, key: Key, rows: list[Pending]) -> list[Pending]:
        """Those of its listed rows that may still be tried."""
        partial = self._partial.get(key, ())
        return [row for row in rows if self._in_range(row.mid) and row.mid not in partial]

    def _members(self, key: Key) -> list[Pending]:
        """What this attempt has to finish."""
        return self._todo(key, self._drop(self._listed(key)))

    async def _attempt(self, key: Key, rows: dict[int, UserMessage], read: Collection[int] = ()) -> None:
        failure = self.failures.get(key)
        if failure and failure.round == self.round or any(unit.key == key for unit in self._open.values()):
            return
        await self.node.wait_resume()
        if self.stopped():
            return
        try:
            await self._process(key, rows, read)
        except Incomplete as exc:
            self._fail(key, "message_unavailable", exc.args[0])
        except asyncio.CancelledError:
            # Senders have no background worker left to settle this selection.
            # Its durable rows remain available to the next poll.
            if self.forwarding:
                self._abandon(key)
            raise
        except (RoundOver, sqlite3.Error):
            self._abandon(key)
            raise
        except Exception as exc:
            if self.stopped():
                return
            self._abandon(key)
            self._fail(key, user_problem(exc))
            # Bad content only concerns this message. Anything else twice in a
            # row means that Telegram cannot be reached, so end this round.
            if not isinstance(exc, ValueError):
                if self._broken:
                    raise
                self._broken = True
        else:
            self._broken = False

    def _abandon(self, key: Key) -> None:
        """Whatever has no result yet stays on the list."""
        self._open = {mid: unit for mid, unit in self._open.items() if unit.key != key}

    async def _process(self, key: Key, rows: dict[int, UserMessage], read: Collection[int]) -> None:
        members = self._members(key)
        if not members:
            self._complete(key)
            return
        album, complete = dict(rows), True
        if not (album or read):
            # History only listed this album in an earlier round.
            merge_newest(album, await self.client.get_messages(self.source, [m.mid for m in members]))
        anchor = album[min(album)] if isinstance(key, str) and album else None
        # An album of another topic is refused below without looking it up.
        if anchor and in_source(self.node, anchor):
            try:
                found = await self.client.get_media_group(self.source, anchor.id)
            except Exception as exc:
                if not self.client.missing_read(exc, album=True):
                    raise
                complete = False
            else:
                found = [row for row in found if album_key(row) == album_key(anchor)]
                # A member seen here is remembered, even if no later read shows it.
                # Only receipts tell which earlier ones are finished. Files have none.
                first = self.progress.start if self.forwarding else self._first
                self._list([r for r in found if r.id >= first and self._in_range(r.id)])
                merge_newest(album, found)
                members = self._members(key)
        absent = [m.mid for m in members if m.mid not in album]
        if unread := [mid for mid in absent if mid not in read]:
            merge_newest(album, await self.client.get_messages(self.source, unread))
            absent = [mid for mid in absent if mid not in album]
        if self.stopped():
            return
        if isinstance(key, str):
            saved = {row.mid: row.caption for row in self.progress.pending(album=key)}
            captions = {
                m.mid: album_caption(self.node, m.mid, album, forwarding=self.forwarding, saved=saved)
                for m in members
            }
            # The first caption of the whole album, even if its message is not wanted here.
            shared = album_caption(self.node, 0, album, forwarding=self.forwarding, saved=saved)
        else:
            captions = {m.mid: album[m.mid].caption or "" for m in members if m.mid in album}
            shared = ""
        ready = [album[m.mid] for m in members if m.mid in album]
        if not ready or ((absent or not complete) and not self._last_try(key)):
            self.progress.keep_captions(captions if isinstance(key, str) else {})
            raise Incomplete(absent)
        ids = frozenset(row.id for row in ready)
        unit = _Unit(key, set(ids), ids, absent, captions)
        self._open.update(dict.fromkeys(ids, unit))
        await self._judge(key, ready, captions, shared)

    async def _judge(self, key: Key, rows: list[UserMessage], captions: dict[int, str], shared: str) -> None:
        chosen = []
        for row in rows:
            row.download_caption = captions[row.id] or None
            why = refusal(
                self.app, self.node, row, captions[row.id], forwarding=self.forwarding, shared=shared
            )
            if why is None:
                chosen.append(row)
                continue
            await self._refuse(row, *why)
            if self.stopped():
                return
            self.settle(row.id, True, saved=False)
        if chosen:
            await self._start(key, chosen)

    # Results.

    def settle(self, mid: int, done: bool, code: str = "download_failed", *, saved: bool = True) -> None:
        """Every message ends here. A refusal may be saved later, with its page."""
        unit = self._open.pop(mid, None)
        if unit is None:
            return
        unit.waiting.discard(mid)
        if not done:
            unit.failed[mid] = code
        if unit.waiting:
            return
        finished = unit.ids - unit.failed.keys()
        self._partial.setdefault(unit.key, set()).update(finished)
        if isinstance(unit.key, str):
            self.progress.keep_captions({mid: unit.captions[mid] for mid in (*unit.failed, *unit.absent)})
        if unit.failed:
            refused = not unit.absent and REFUSED.issuperset(unit.failed.values())
            self._fail(unit.key, next(iter(unit.failed.values())), refused=refused)
        elif unit.absent:
            self._fail(unit.key, "message_unavailable", unit.absent)
        # Only messages are sent as an album. Every file is finished on its own.
        if not self.forwarding or not unit.failed or not self._retryable(unit.key):
            self._complete(unit.key)
            if saved:
                self._save()

    def _complete(self, key: Key) -> None:
        """A sent album is finished together. An interruption before this repeats it whole."""
        ids = self._partial.pop(key, set())
        self._finished |= ids
        self._ahead |= {mid for mid in ids if mid >= self.progress.next}
        failure = self.failures.get(key)
        if failure and failure.round != self.round:
            del self.failures[key]

    def _retryable(self, key: Key) -> bool:
        return bool(self._todo(key, self._listed(key)))

    def _last_try(self, key: Key) -> bool:
        failure = self.failures.get(key)
        return failure is not None and failure.tries + 1 >= self.TRIES

    def _fail(self, key: Key, code: str, absent: Collection[int] = (), *, refused: bool = False) -> None:
        tries = self.failures[key].tries + 1 if key in self.failures else 1
        wait = min(self.MAX_PAUSE, self.PAUSE * 2 ** min(tries - 1, 11)) if self.patient else 0
        if self.live and refused and tries >= self.TRIES:
            wait = math.inf
        self.failures[key] = _Failure(tries, self.round, time.monotonic() + wait, code, sorted(absent))


class DownloadScan(Scan):
    """Files are queued here. The download workers report each result to settle()."""

    # A large file that always fails must not be downloaded again every hour.
    MAX_PAUSE = 86400

    def __init__(self, *args, enqueue: Callable[[UserMessage, TaskNode], Awaitable[bool]], **options) -> None:
        super().__init__(*args, **options)
        self.enqueue = enqueue
        self._counted: set[int] = set()

    def _recount(self, mid: int) -> None:
        """A new result replaces the failure that was already counted."""
        if mid in self._counted:
            self._counted.discard(mid)
            self.node.forget_failure()

    async def _refuse(self, row: UserMessage, reason: str, clause: str) -> None:
        await prepare_topic(self.client, self.app, self.node, row)
        if not self.stopped():
            self._recount(row.id)
            rejected(self.app, self.node, row, reason, clause)

    async def _start(self, key: Key, rows: list[UserMessage]) -> None:
        for row in rows:
            await prepare_topic(self.client, self.app, self.node, row)
            if self.stopped():
                return
            self._recount(row.id)
            if not await self.enqueue(row, self.node):
                if self.stopped():
                    return
                # It never entered the queue, so nothing was counted.
                super().settle(row.id, False)

    def settle(self, mid: int, done: bool, code: str = "download_failed", **options) -> None:
        if not done and mid in self._open:
            self._counted.add(mid)
        try:
            super().settle(mid, done, code, **options)
        except sqlite3.Error as exc:
            # A worker reports here. Stop instead of losing track of its results.
            logger.error("Progress could not be saved ({})", type(exc).__name__)
            self.app.download_failed = True
            self.app.is_running = False
