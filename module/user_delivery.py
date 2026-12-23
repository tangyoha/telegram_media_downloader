"""Python selects source rows. Only the owning Rust user may send them."""

import time
from functools import partial
from html.parser import HTMLParser
from itertools import groupby, islice
from pathlib import Path

from loguru import logger

from module.forum_topics import prepare_topic
from module.app import DownloadStatus, ForwardStatus, UploadProgressStat
from module.pyrogram_extension import set_meta_data
from module.topic_scope import caption_key, eligible, in_source
from module.user_client import RustUserClient, operator_can_access
from module.user_message import UserMessage
from module.web_transfers import reserve_outputs
from utils.meta_data import MetaData


class _Plain(HTMLParser):
    """Existing Bot replacement rules may contain Pyrogram markup."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    @classmethod
    def strip(cls, value):
        parser = cls()
        parser.feed(value)
        parser.close()
        return "".join(parser.parts)


def units(text):
    return len(text.encode("utf-16-le")) // 2


def _validate_ranges(text, entities):
    """An entity cannot split a surrogate pair or extend into an added suffix."""
    if not entities:
        return
    boundaries = {0}
    position = 0
    for char in text:
        position += 2 if ord(char) > 0xFFFF else 1
        boundaries.add(position)
    for entity in entities:
        offset, length = entity["offset"], entity["length"]
        if length < 1 or offset not in boundaries or offset + length not in boundaries:
            raise ValueError("invalid_entity")


def render_text(message, app, target, premium, *, limits=None):
    """Preserve complete text after explicit replacements, or refuse the send."""
    text = message.original_text
    entities = [dict(e) for e in message.raw_entities]
    _validate_ranges(text, entities)
    if not text:
        return "", []
    for pattern in app.replace_advertisement_list:
        if not isinstance(pattern, str):
            raise ValueError("invalid_advertisement")
        token = pattern if pattern in text else _Plain.strip(pattern)
        pos = 0
        while token:
            start = text.find(token, pos)
            if start < 0:
                break
            pos = start
            left, width = units(text[:start]), units(token)

            def remap(offset):
                return offset - min(width, max(0, offset - left))

            for entity in entities:
                begin = entity["offset"]
                end = begin + entity["length"]
                entity["offset"] = remap(begin)
                entity["length"] = remap(end) - entity["offset"]
            text = text[:start] + text[start + len(token) :]
    suffix = app.group_add_advertisement.get(target) or app.group_add_advertisement.get(
        str(target)
    )
    if suffix:
        if not isinstance(suffix, str):
            raise ValueError("invalid_advertisement")
        text += "\n" + suffix
    # The signed-in worker reports its limits. Standalone previews and older
    # handshakes use the same per-account defaults. Only offsets use UTF-16.
    if limits is None:
        limits = {"caption": 4096, "text": 8192} if premium else {"caption": 1024, "text": 4096}
    field = "caption" if message.media else "text"
    maximum = limits.get(field) if isinstance(limits, dict) else None
    if type(maximum) is not int or maximum <= 0:
        raise ValueError("invalid_delivery_limits")
    if len(text) > maximum:
        raise ValueError(f"{field}_too_long")
    return text, [e for e in entities if e["length"] > 0]


async def batches(rows, *, on_album_tail=None):
    """Preserve consecutive album members across page boundaries, including gaps."""
    items = []
    async for row in rows:
        if items and (
            not row.media_group_id or row.media_group_id != items[0].media_group_id
        ):
            yield items
            items = []
        items.append(row)
        if len(items) > 10:
            raise ValueError("invalid_album")
        if not row.media_group_id:
            yield items
            items = []
    if items:
        if on_album_tail:
            on_album_tail(items)
        yield items


class _MissingAlbumMember(Exception):
    """A configured upload must wait for a missing or unscanned member."""


async def album_context(
    client, node, rows, *, local_download=False, verify_missing=False, check_tail=False
):
    """Only a local read may use a protected sibling's existing caption."""
    group = rows[0].media_group_id
    if not group:
        return None

    async def read(request, *, album=False):
        try:
            return await request
        except Exception as exc:
            if verify_missing and client.missing_read(exc, album=album):
                raise _MissingAlbumMember from exc
            raise

    source = node.source_id or node.chat_id
    album = await read(client.get_media_group(source, rows[0].id), album=True)
    if any(
        not isinstance(m, UserMessage)
        or m.chat.id != source
        or m.media_group_id != group
        for m in album
    ):
        raise ValueError("invalid_album")
    known = {m.id: m for m in album}
    if len(known) != len(album) or any(
        known[m.id].media_group_id != group
        or known[m.id].edit_timestamp != m.edit_timestamp
        or caption_key(source, known[m.id]) != caption_key(source, m)
        for m in rows if m.id in known
    ):
        raise ValueError("source_changed")
    missing = [m.id for m in rows if m.id not in known]
    if missing:
        # A truncated album response alone is not evidence of deletion.
        if verify_missing:
            found = await read(client.get_messages(source, missing))
            if set(missing).difference(m.id for m in found):
                raise _MissingAlbumMember
        raise ValueError("source_changed")
    # A retry can span several limited scans. An album lookup is evidence
    # that a sibling exists, never permission to process it out of turn.
    if check_tail and any(
        m.id >= node.start_offset_id and m.id > rows[-1].id
        and (not node.end_offset_id or m.id <= node.end_offset_id)
        and in_source(node, m)
        for m in album
    ):
        raise _MissingAlbumMember
    if node.listener_cursor is not None and node.web_origin != "web":
        # The Web poller uses a monotonic hold on the stream tail instead.
        # A live album can be observed before the sender finishes publishing
        # it. Re-read on the next poll without consuming even its first row.
        # Historical albums may be split by ordinary messages. Only send
        # rows actually read in this batch, preserving the intervening cursor.
        if time.time() - max(m.date.timestamp() for m in album) < 10:
            raise ValueError("album_pending")
    key = caption_key(source, rows[0])
    if any(caption_key(source, m) != key for m in rows):
        raise ValueError("invalid_album")
    if local_download:
        # A scan carries the last preceding caption forward. At the start
        # of an album it can only borrow the first available later caption.
        anchor = rows[0].id
        album = sorted(album, key=lambda m: -m.id if m.id <= anchor else m.id)
    return next(
        (
            m for m in album
            if eligible(node, m)
            and (not m.has_protected_content or (
                local_download and not node.upload_telegram_chat_id
            ))
            and caption_key(source, m) == key and m.caption
        ),
        None,
    )


def selected(app, node, rows, context=None):
    """Validate membership before deriving or caching a shared caption."""
    rows = [row for row in rows if eligible(node, row)]
    if not rows:
        return []
    source = node.source_id or node.chat_id
    group = rows[0].media_group_id
    album_caption = None
    if group:
        key = caption_key(source, rows[0])
        if any(
            m.media_group_id != group or caption_key(source, m) != key for m in rows
        ):
            raise ValueError("invalid_album")
        if context is not None and (
            not eligible(node, context)
            or context.has_protected_content
            or context.media_group_id != group
            or caption_key(source, context) != key
        ):
            raise ValueError("invalid_album_context")
        album_caption = (context.caption if context else None) or next(
            (m.caption for m in rows if m.caption and not m.has_protected_content),
            None,
        )
        if album_caption:
            app.set_caption_name(caption_key(node.chat_id, rows[0]), group, album_caption)
    result = []
    for row in rows:
        caption = row.caption or album_caption or row.text or ""
        if app.is_match_advertisement(caption) or (
            album_caption and app.is_match_advertisement(album_caption)
        ):
            continue
        meta = MetaData()
        set_meta_data(meta, row, caption)
        if not app.exec_filter(node, meta):
            continue
        if row.has_protected_content or node.has_protected_content:
            raise ValueError("content_protected")
        result.append(row)
    return result


def _family(row):
    kind = row.media_info.kind if row.media_info else "text"
    return "visual" if kind in ("photo", "video") else kind


def member(client, app, message, target, mode):
    media = message.media_info
    if mode == "forward":
        text, entities = "", []
    else:
        identity = getattr(client.engine, "identity", None)
        limits = identity.get("delivery_limits") if isinstance(identity, dict) else None
        text, entities = render_text(message, app, target, client.me.is_premium, limits=limits)
    local = None
    if mode == "upload":
        if not media or not message.receipt:
            raise ValueError("missing_receipt")
        receipt = message.receipt
        item = client.engine.item(
            message.chat.id, message.id, media.media_id, media.file_size, receipt.path
        )
        local = {"path": item["path"], "sha256": receipt.sha256}
    return dict(
        message_id=message.id,
        media_id=media.media_id if media else None,
        size=media.file_size if media else None,
        group_id=message.media_group_id,
        edit_date=message.edit_timestamp,
        text=text,
        entities=entities,
        file=local,
    )


class DeliveryNotStarted(ValueError):
    """The caller stopped before the first delivery request was submitted."""


async def send_selected(client, app, node, rows, mode):
    """A failed or ambiguous send propagates to its producer without a retry."""
    if not isinstance(client, RustUserClient) or node.upload_user is not client:
        raise ValueError("wrong_user_client")
    reply = node.reply_to_message
    target = reply.chat.id if reply else node.upload_telegram_chat_id
    source = node.source_id or node.chat_id
    if type(target) is not int or type(source) is not int:
        raise ValueError("unresolved_peer")
    if node.bot and (
        not operator_can_access(source, node.from_user_id, client.me.id)
        or not operator_can_access(target, node.from_user_id, client.me.id)
    ):
        raise ValueError("invalid_delivery_peer")
    if node.has_protected_content or any(
        not isinstance(row, UserMessage)
        or row.chat.id != source
        or not in_source(node, row)
        or row.has_protected_content
        for row in rows
    ):
        raise ValueError("content_protected")

    def stopped():
        return node.is_stop_transmission or not app.is_running

    for index, (_, batch) in enumerate(groupby(rows, _family)):
        group = list(batch)
        try:
            requests = [member(client, app, row, target, mode) for row in group]
        except ValueError:
            node.stat_forward(ForwardStatus.FailedForward, len(group))
            raise
        await node.wait_resume()
        await app.forward_limit_call.wait(node)
        await node.wait_resume()
        start = time.time()
        names = {r.id: Path(r.receipt.path).name for r in group if r.receipt}

        def progress(event):
            mid = event["message_id"]
            if mid not in names:
                return
            now = time.time()
            count = event["bytes"]
            node.upload_stat_dict[mid] = UploadProgressStat(
                "****" if app.hide_file_name else names[mid],
                event["total"],
                count,
                start,
                now,
                count / max(now - start, 0.1),
            )

        cleanup = mode == "upload" and app.after_upload_telegram_delete is True
        paths = [r.receipt.path for r in group] if cleanup else []
        try:
            async with reserve_outputs(app, node, paths):
                if stopped():
                    if index == 0:
                        raise DeliveryNotStarted("cancelled")
                    raise ValueError("cancelled")
                if node.before_delivery:
                    node.before_delivery(node)
                receipt = await client.engine.deliver(
                    client.journal,
                    source,
                    target,
                    requests,
                    mode=mode,
                    reply=reply.id if reply else None,
                    topic=node.topic_id or None,
                    source_topic=node.source_topic_id,
                    progress=progress,
                    cancelled=stopped,
                    cleanup=cleanup,
                )
            if receipt["retained"]:
                logger.warning(
                    "Retained {} local files after confirmed delivery",
                    len(receipt["retained"]),
                )
            node.stat_forward(
                ForwardStatus.SkipForward
                if receipt["duplicate"]
                else ForwardStatus.SuccessForward,
                len(group),
            )
        except DeliveryNotStarted:
            raise
        except Exception:
            node.stat_forward(ForwardStatus.FailedForward, len(group))
            raise
        finally:
            for row in group:
                node.upload_stat_dict.pop(row.id, None)


async def select_batch(client, app, node, rows, *, verify_missing=False, check_tail=False):
    # Keep all in-scope rows for the listener's incomplete-album check.
    scoped = [row for row in rows if in_source(node, row)]
    if not scoped:
        return []
    context = await album_context(
        client, node, scoped, verify_missing=verify_missing, check_tail=check_tail
    )
    return selected(app, node, scoped, context)


async def forward_batch(client, app, node, rows):
    items = await select_batch(client, app, node, rows)
    if len(items) < len(rows):
        node.stat_forward(ForwardStatus.SkipForward, len(rows) - len(items))
    if items:
        await send_selected(
            client, app, node, items, node.listener_mode or app.telegram_forward_mode
        )


async def run_upload_history(client, app, node, rule, download, save_text):
    """Process a bounded group in order. Only advance after its business outcome."""
    if node.bot:
        raise ValueError("unexpected_bot_upload")
    dest = await client.configured_chat(node.upload_telegram_chat_id, "target")
    if dest.id in (node.source_id, 777000) or dest.is_bot:
        raise ValueError("invalid_upload_target")
    if node.has_protected_content or node.source_id == 777000:
        raise ValueError("content_protected")
    node.upload_user = client
    node.upload_telegram_chat_id = dest.id
    node.download_filter = rule.download_filter
    rule.node = node
    transfers = getattr(app, "web_transfers", None)

    async def stopped():
        await node.wait_resume()
        return node.is_stop_transmission or not app.is_running

    retry_ids = set(rule.ids_to_retry) if node.limit else set()
    albums = rule.retry_albums
    owner = {mid: key for key, members in albums.items() for mid in members}
    unidentified = {key for key in albums if isinstance(key, int)}
    identified = {}
    checked_ahead = False

    def identify_legacy(found):
        # A later row on this page can already identify a legacy album.
        # Keep its members together with any known retries for that group.
        for row in found:
            key = owner.get(row.id)
            if key in unidentified and row.media_group_id:
                identified.setdefault(row.media_group_id, set()).add(key)
                unidentified.remove(key)

    def defer() -> None:
        if album:
            # Only advance the cursor for rows actually read. Keep the Telegram
            # group ID even when this page has just one member.
            members = tuple(sorted(ids | required))
            if len(members) > 10:
                raise ValueError("invalid_album")
            for key in previous:
                albums.pop(key)
            albums[album] = members
            owner.update(dict.fromkeys(members, album))
        node.pending_retry_ids.update(ids)
        for mid in sorted(ids):
            app.set_download_id(node, mid, DownloadStatus.FailedDownload)
        app.update_config()

    stream = rule.candidates(client, node, on_retry_page=identify_legacy if unidentified else None)
    async for rows in batches(stream):
        if await stopped():
            return
        ids = {row.id for row in rows}
        album = rows[0].media_group_id
        previous = {owner[mid] for mid in ids if mid in owner}
        if previous and (not album or any(isinstance(k, str) and k != album for k in previous)):
            raise ValueError("source_changed")
        unidentified.difference_update(previous)
        if album and unidentified and not checked_ahead:
            # A rewound cursor can put legacy groups in history. Look up
            # only unresolved retry IDs without advancing the scan.
            checked_ahead = True
            pending = (
                mid for key in sorted(unidentified) for mid in albums[key]
                if mid > rows[-1].id and mid not in node.pending_retry_ids
                and (not node.end_offset_id or mid <= node.end_offset_id)
            )
            while page := list(islice(pending, 128)):
                if await stopped():
                    return
                identify_legacy(await client.get_messages(node.source_id, page))
        previous.update(identified.pop(album, ()))
        if album in albums:
            previous.add(album)
        required = {mid for key in previous for mid in albums[key]}
        if (album and unidentified) or not ids.issuperset(required):
            defer()
            continue
        try:
            chosen = await select_batch(
                client, app, node, rows, verify_missing=True,
                check_tail=not node.history_exhausted and not ids.isdisjoint(retry_ids),
            )
        except _MissingAlbumMember:
            defer()
            continue
        states = {row.id: DownloadStatus.SkipDownload for row in rows}
        ready = []
        for row in chosen:
            if await stopped():
                return
            state = DownloadStatus.SkipDownload
            if row.media:
                start = partial(
                    download, client, row, app.media_types, app.file_formats, node
                )
                try:
                    result = (
                        await transfers.submit(node, start)
                        if transfers is not None
                        else await start()
                    )
                except Exception as exc:
                    # The SDK may finish cancelling a paused read after the
                    # operator stopped it. Leave the checkpoint untouched.
                    if node.is_stop_transmission or not app.is_running:
                        return
                    if not client.missing_read(exc):
                        raise
                    defer()
                    ready = None
                    break
                if result is None or await stopped():
                    return
                state, _ = result
            elif row.text and app.enable_download_txt:
                await prepare_topic(client, app, node, row, reserve=True)
                state, _ = await save_text(app, node.chat_id, row)
            if state not in (
                DownloadStatus.SuccessDownload,
                DownloadStatus.SkipDownload,
            ):
                raise ValueError("download_incomplete")
            states[row.id] = state
            if row.receipt or not row.media:
                ready.append(row)
        if ready is None:
            continue
        if await stopped():
            return
        if ready:
            try:
                await send_selected(
                    client, app, node, ready, "upload" if ready[0].media else "copy"
                )
            except DeliveryNotStarted:
                return
        for row in rows:
            app.set_download_id(node, row.id, states[row.id])
        # A restart must never mistake an accepted upload for an ordinary
        # download retry (especially after optional local cleanup).
        app.update_config()
    node.is_running = True
