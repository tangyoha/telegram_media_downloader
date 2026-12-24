"""Verified album reads shared by user downloads and delivery."""

from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING, AsyncIterator, Awaitable, Iterable
from dataclasses import dataclass, field

from module.album_journal import CaptionJournal, caption_rank
from module.topic_scope import caption_key, eligible, in_source
from module.user_message import UserMessage
from utils.format import validate_title


if TYPE_CHECKING:
    from module.album_journal import AlbumJournal
    from module.app import Application, ChatDownloadConfig, TaskNode
    from module.user_client import RustUserClient


def observe_delivery(node: TaskNode, book: AlbumJournal, rows: Iterable[UserMessage]) -> None:
    """Record exactly the validated rows received, before processing any of them."""
    groups: dict[str, set[int]] = {}
    scanned = set()
    for row in rows:
        if row.media_group_id and in_source(node, row):
            groups.setdefault(row.media_group_id, set()).add(row.id)
            if node.listener_albums is None:
                scanned.add(row.id)
    book.merge(groups, scanned)


class ManualHistory:
    """Check the requested range against actual reads, keeping the original send order."""

    # The engine's album lookup inspects a window of 20 source rows. Never
    # buffer an unbounded range if the histories disagree between requests.
    WINDOW = 20

    def __init__(self, rows: AsyncIterator[UserMessage]) -> None:
        self.rows = aiter(rows)
        self.ahead: deque[UserMessage] = deque()
        self.recent: deque[UserMessage] = deque(maxlen=self.WINDOW)

    async def __aiter__(self) -> AsyncIterator[UserMessage]:
        while True:
            row = self.ahead.popleft() if self.ahead else await anext(self.rows, None)
            if row is None:
                return
            self.recent.append(row)
            yield row

    async def check(self, node: TaskNode, album: Iterable[UserMessage]) -> None:
        required = {
            m.id: m for m in album
            if node.start_offset_id <= m.id
            and (not node.end_offset_id or m.id <= node.end_offset_id)
            and in_source(node, m)
        }
        if not required:
            return
        last = max(required)
        # The grouping iterator may already have read the next fragment's
        # first row. Read further only for a known sibling, never by ID.
        while (self.ahead or self.recent)[-1].id < last:
            await node.wait_resume()
            if node.is_stop_transmission:
                return
            if len(self.ahead) >= self.WINDOW:
                raise ValueError("source_changed")
            row = await anext(self.rows, None)
            if row is None:
                break
            self.ahead.append(row)
        for row in (*self.recent, *self.ahead):
            expected = required.pop(row.id, None)
            if expected and (
                row.media_group_id != expected.media_group_id
                or caption_key(node.source_id, row) != caption_key(node.source_id, expected)
                or row.edit_timestamp != expected.edit_timestamp or row.caption != expected.caption
            ):
                raise ValueError("source_changed")
        if required:
            node.missing_album_ids = sorted(required)
            raise ValueError("album_incomplete")


@dataclass(frozen=True)
class AlbumWindow:
    start: int
    end: int
    book: AlbumJournal
    retries: frozenset[int] = frozenset()

    def observe(
        self, node: TaskNode, rows: list[UserMessage], album: Iterable[UserMessage]
    ) -> set[int]:
        """Remember observed IDs before any early return and report this fragment’s gaps."""
        seen = {row.id for row in rows}
        group = rows[0].media_group_id
        if node.listener_albums is not None:
            # A non-album message ends this fragment. Remember later siblings
            # for the next fragment without requiring them in the current one.
            required = {m.id for m in album if m.id >= self.start and in_source(node, m)}
            if not node.is_stop_transmission:
                required = self.book.remember(group, seen | required)
            return {mid for mid in required - seen if not self.end or mid <= self.end}

        required = self.book.groups.get(group, set())
        gaps = (required - seen) | {
            m.id for m in album
            if m.id not in seen
            and (m.id in self.retries or (m.id >= self.start and (not self.end or m.id <= self.end)))
            and in_source(node, m)
        }
        if gaps and not node.is_stop_transmission:
            self.book.remember(group, seen | gaps, scanned=seen)
        return gaps


class MissingAlbumMember(Exception):
    """Wait for a missing source row or for an in-range sibling later in the scan."""

    def __init__(self, unread: Iterable[int] = ()) -> None:
        super().__init__()
        self.unread = unread


@dataclass
class _Album:
    seen: list[UserMessage] = field(default_factory=list)
    snapshot: dict[int, UserMessage] | None = None
    missing: int | None = None


def needs_caption(app: Application, expression: str | None) -> bool:
    if "caption" in getattr(app, "file_name_prefix", ()):
        return True
    fields = app.download_filter.fields(expression) if expression else set()
    return not fields.isdisjoint({"caption", "message_caption"})


class AlbumScan:
    """Bound the cache to recent groups in this scan, including interleaved retries."""

    def __init__(self, sources: CaptionJournal | None = None) -> None:
        self._groups = {}
        self.sources = sources

    @classmethod
    def for_task(
        cls, client: RustUserClient, app: Application, node: TaskNode, rule: ChatDownloadConfig
    ) -> AlbumScan:
        if node.web_origin == "config" and not node.bot and needs_caption(app, rule.download_filter):
            return cls(CaptionJournal(client, node, rule))
        return cls()

    def group(self, node: TaskNode, message: UserMessage) -> _Album:
        source = node.source_id or node.chat_id
        key = (caption_key(source, message), message.media_group_id)
        if key not in self._groups:
            if len(self._groups) >= 10:
                self._groups.pop(next(iter(self._groups)))
            self._groups[key] = _Album()
        return self._groups[key]


async def _verified_album(
    client: RustUserClient, node: TaskNode, rows: list[UserMessage], *,
    verify_missing: bool, cache: _Album | None = None, window: AlbumWindow | None = None,
    sources: CaptionJournal | None = None,
    page: dict[int, UserMessage] | None = None,
) -> Iterable[UserMessage]:
    """Validate every candidate against the read, even when reusing a snapshot."""

    async def read(request: Awaitable[list[UserMessage]], *, album: bool = False) -> list[UserMessage]:
        try:
            return await request
        except Exception as exc:
            if verify_missing and client.missing_read(exc, album=album):
                raise MissingAlbumMember from exc
            raise

    source = node.source_id or node.chat_id
    group = rows[0].media_group_id
    known = cache.snapshot if cache else None
    fresh = known is None
    if fresh:
        album = await read(client.get_media_group(source, rows[0].id), album=True)
        if any(
            not isinstance(m, UserMessage)
            or m.chat.id != source
            or m.media_group_id != group
            for m in album
        ):
            raise ValueError("invalid_album")
        known = {m.id: m for m in album}
        if len(known) != len(album):
            raise ValueError("source_changed")
    key = caption_key(source, rows[0])
    if any(m.media_group_id != group or caption_key(source, m) != key for m in rows):
        raise ValueError("invalid_album")
    # Preserve verified identities even if the direct cross-check below
    # rejects an inconsistent snapshot. No cursor or receipt is advanced.
    missing = [m.id for m in rows if m.id not in known]
    # The snapshot must agree with the entire direct read, including
    # siblings the consumer has not reached yet. They are not extra targets.
    checks = {m.id: m for m in rows}
    if page:
        checks.update((mid, page[mid]) for mid in known if mid in page)
    changed = any(
        known[mid].media_group_id != m.media_group_id
        or known[mid].edit_timestamp != m.edit_timestamp
        or known[mid].caption != m.caption
        or caption_key(source, known[mid]) != caption_key(source, m)
        for mid, m in checks.items() if mid in known
    )
    unread = window.observe(node, rows, known.values()) if window else set()
    if changed:
        raise ValueError("source_changed")
    if sources and fresh:
        # Even a partial snapshot can reveal a source outside this scan's page.
        sources.observe(
            m for m in known.values() if caption_key(source, m) == key and eligible(node, m)
        )
    if missing:
        # A truncated album response alone is not evidence of deletion.
        if verify_missing and fresh:
            try:
                found = await read(client.get_messages(source, missing))
            except MissingAlbumMember as exc:
                raise MissingAlbumMember(unread) from exc
            if set(missing).difference(m.id for m in found):
                raise MissingAlbumMember(unread)
        raise ValueError("source_changed")
    if unread:
        raise MissingAlbumMember(unread)
    if cache:
        cache.snapshot = known
    return known.values()


async def album_context(
    client: RustUserClient, node: TaskNode, rows: list[UserMessage], *,
    window: AlbumWindow | ManualHistory | None = None
) -> UserMessage | None:
    """Only an explicit scan window can create durable missing members."""
    if not rows[0].media_group_id:
        return None
    durable = window if isinstance(window, AlbumWindow) else None
    album = await _verified_album(
        client, node, rows, verify_missing=durable is not None, window=durable
    )
    if isinstance(window, ManualHistory):
        await window.check(node, album)
    if node.listener_cursor is not None and node.web_origin != "web":
        # A live album may still be publishing. Web holds the stream tail separately.
        if time.time() - max(m.date.timestamp() for m in album) < 10:
            raise ValueError("album_pending")
    return _provider(node, album, rows[0], local_download=False)


def _provider(
    node: TaskNode, album: Iterable[UserMessage], message: UserMessage, *, local_download: bool
) -> UserMessage | None:
    source = node.source_id or node.chat_id
    key = caption_key(source, message)
    allow_protected = local_download and not node.upload_telegram_chat_id
    if local_download:
        # Pick the nearest preceding caption, then the first later one.
        anchor = message.id
        album = sorted(album, key=lambda m: caption_rank(anchor, m.id))
    return next(
        (
            m for m in album
            if eligible(node, m)
            and (allow_protected or not m.has_protected_content)
            and caption_key(source, m) == key and m.caption
        ),
        None,
    )


async def resolve_caption(
    client: RustUserClient, app: Application, node: TaskNode, message: UserMessage,
    expression: str | None, *, scan: AlbumScan | None = None,
    page: dict[int, UserMessage] | None = None,
) -> str | None:
    """Resolve raw text for filtering and pin it to the row for later naming."""
    message.download_caption = message.caption
    if not message.media_group_id or not eligible(node, message):
        return message.caption
    if scan is None:
        if message.caption:
            return message.caption
        if not needs_caption(app, expression):
            return None

    sources = scan.sources if scan else None
    group = scan.group(node, message) if scan else _Album()
    # An unavailable anchor only explains the following uncaptioned run.
    # A new caption is usable on its own, even if an earlier retry failed.
    if not message.caption and group.missing == message.id - 1:
        group.missing = message.id
        raise MissingAlbumMember
    # Only consecutive IDs prove there is no unseen caption between rows.
    previous = group.seen[-1] if group.seen else None
    if group.snapshot is None and previous and previous.id + 1 == message.id:
        message.download_caption = message.caption or previous.download_caption
    elif group.snapshot is not None or not message.caption:
        try:
            # Validate every previously seen member when taking the first
            # snapshot. The previous row may itself have inherited its text.
            album = await _verified_album(
                client, node, [message, *group.seen], verify_missing=scan is not None,
                cache=group, sources=sources, page=page,
            )
            group.seen.clear()
        except MissingAlbumMember:
            group.missing = message.id
            raise
        provider = _provider(node, album, message, local_download=True)
        # A confirmed edit may have replaced the preferred source during the read.
        expected = sources.expected(message) if sources else None
        if expected is not None and not any(
            m.id == expected and caption_key(node.source_id, m) == caption_key(node.source_id, message)
            for m in album
        ):
            # A short snapshot cannot turn a known missing caption into an
            # empty caption. Only a higher-priority provider can supersede it.
            if not provider or caption_rank(message.id, provider.id) > caption_rank(message.id, expected):
                raise MissingAlbumMember
        if provider:
            message.download_caption = provider.caption
    if group.snapshot is None:
        if len(group.seen) >= 10:
            raise ValueError("invalid_album")
        group.seen.append(message)
    if scan and message.download_caption:
        app.set_caption_name(
            caption_key(node.chat_id, message), message.media_group_id,
            validate_title(message.download_caption),
        )
    return message.download_caption
