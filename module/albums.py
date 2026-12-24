"""Verified album reads shared by user downloads and delivery."""

import time
from dataclasses import dataclass, field

from module.topic_scope import caption_key, eligible, in_source
from module.user_message import UserMessage
from utils.format import validate_title


class MissingAlbumMember(Exception):
    """Wait for a missing source row or for an in-range sibling later in the scan."""

    def __init__(self, unread=()):
        super().__init__()
        self.unread = unread


@dataclass
class _Album:
    seen: list[UserMessage] = field(default_factory=list)
    snapshot: dict[int, UserMessage] | None = None
    missing: int | None = None


class AlbumScan:
    """Bound the cache to recent groups in this scan, including interleaved retries."""

    def __init__(self):
        self._groups = {}

    def group(self, node, message):
        source = node.source_id or node.chat_id
        key = (caption_key(source, message), message.media_group_id)
        if key not in self._groups:
            if len(self._groups) >= 10:
                self._groups.pop(next(iter(self._groups)))
            self._groups[key] = _Album()
        return self._groups[key]


async def _verified_album(client, node, rows, *, verify_missing, cache=None):
    """Validate every candidate against the read, even when reusing a snapshot."""

    async def read(request, *, album=False):
        try:
            return await request
        except Exception as exc:
            if verify_missing and client.missing_read(exc, album=album):
                raise MissingAlbumMember from exc
            raise

    source = node.source_id or node.chat_id
    group = rows[0].media_group_id
    known = cache.snapshot if cache else None
    if known is None:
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
    if any(
        known[m.id].edit_timestamp != m.edit_timestamp
        or known[m.id].caption != m.caption
        or caption_key(source, known[m.id]) != key
        for m in rows if m.id in known
    ):
        raise ValueError("source_changed")
    missing = [m.id for m in rows if m.id not in known]
    if missing:
        # A truncated album response alone is not evidence of deletion.
        if verify_missing and cache is None:
            found = await read(client.get_messages(source, missing))
            if set(missing).difference(m.id for m in found):
                raise MissingAlbumMember
        raise ValueError("source_changed")
    if cache:
        cache.snapshot = known
    return known.values()


async def album_context(
    client, node, rows, *, verify_missing=False, check_tail=False, retry_ids=()
):
    """A delivery must wait for its scanned members and exclude protected captions."""
    if not rows[0].media_group_id:
        return None
    album = await _verified_album(client, node, rows, verify_missing=verify_missing)
    # A sibling identifies a gap, never permission to process it out of turn.
    if check_tail:
        seen = {row.id for row in rows}
        unread = [
            m.id for m in album
            # Old retries remain part of the group even beyond a lowered end.
            if (m.id in retry_ids or (
                m.id >= node.start_offset_id and (not node.end_offset_id or m.id <= node.end_offset_id)
            ))
            and m.id not in seen
            and in_source(node, m)
        ]
        if unread:
            raise MissingAlbumMember(unread)
    if node.listener_cursor is not None and node.web_origin != "web":
        # A live album may still be publishing. Web holds the stream tail separately.
        if time.time() - max(m.date.timestamp() for m in album) < 10:
            raise ValueError("album_pending")
    return _provider(node, album, rows[0], local_download=False)


def _provider(node, album, message, *, local_download):
    source = node.source_id or node.chat_id
    key = caption_key(source, message)
    allow_protected = local_download and not node.upload_telegram_chat_id
    if local_download:
        # Pick the nearest preceding caption, then the first later one.
        anchor = message.id
        album = sorted(album, key=lambda m: -m.id if m.id <= anchor else m.id)
    return next(
        (
            m for m in album
            if eligible(node, m)
            and (allow_protected or not m.has_protected_content)
            and caption_key(source, m) == key and m.caption
        ),
        None,
    )


async def resolve_caption(client, app, node, message, expression, *, scan=None):
    """Resolve raw text for filtering and pin it to the row for later naming."""
    message.download_caption = message.caption
    if not message.media_group_id or not eligible(node, message):
        return message.caption
    if scan is None:
        if message.caption:
            return message.caption
        if "caption" not in getattr(app, "file_name_prefix", ()):
            fields = app.download_filter.fields(expression) if expression else set()
            if fields.isdisjoint({"caption", "message_caption"}):
                return None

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
                client, node, [message, *group.seen], verify_missing=scan is not None, cache=group
            )
            group.seen.clear()
        except MissingAlbumMember:
            group.missing = message.id
            raise
        provider = _provider(node, album, message, local_download=True)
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
