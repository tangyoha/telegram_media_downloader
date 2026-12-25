"""Python selects source rows. Only the owning Rust user may send them."""

from __future__ import annotations

import time
from functools import partial
from html.parser import HTMLParser
from itertools import groupby
from pathlib import Path

from loguru import logger

from module.albums import AlbumConflict, AlbumWindow, ManualHistory, MissingAlbumMember, album_context
from module.forum_topics import prepare_topic
from module.app import DownloadStatus, ForwardStatus, TaskNode, UploadProgressStat
from module.pyrogram_extension import set_meta_data
from module.retry import RetryScan
from module.topic_scope import album_key, caption_key, eligible, in_source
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


async def batches(rows, *, on_album_tail=None, listener=None):
    """Preserve consecutive album members across page boundaries, including gaps."""
    items = []
    async for row in rows:
        if listener is not None and listener.listener_albums is not None:
            if listener.is_stop_transmission:
                return
        if items and (
            not row.media_group_id or album_key(row) != album_key(items[0])
        ):
            if listener is not None:
                listener.listener_boundary = row.id - 1
            yield items
            items = []
        items.append(row)
        if len(items) > 10:
            raise ValueError("invalid_album")
        if not row.media_group_id:
            yield items
            items = []
    if items:
        if listener is not None:
            listener.listener_boundary = 0
        if on_album_tail:
            on_album_tail(items)
        yield items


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


def delivery_target(node: TaskNode) -> tuple[int, int]:
    """The same source and destination the journal uses for this node's sends."""
    return node.source_id or node.chat_id, node.upload_telegram_chat_id


def unsent(
    client: RustUserClient, node: TaskNode, rows: list[UserMessage]
) -> tuple[list[UserMessage], str | None]:
    """Drop members confirmed in another send. Report any outcome a person must check."""
    states = client.journal.delivery_states(
        *delivery_target(node), [row.id for row in rows], topic=node.topic_id or None
    )
    if not states:
        return rows, None
    result = []
    for _, batch in groupby(rows, _family):
        group = list(batch)
        ids = frozenset(row.id for row in group)
        for row in group:
            state, members = states.get(row.id, (None, None))
            if state in ("unknown", "rejected", "pending"):
                return rows, "send_rejected" if state == "rejected" else "send_unknown"
            # The unchanged request stays. The engine answers it from the receipt.
            if state != "confirmed" or members == ids:
                result.append(row)
    return result, None


async def select_batch(client, app, node, rows, *, window: AlbumWindow | ManualHistory | None = None):
    # Keep all in-scope rows for the listener's incomplete-album check.
    scoped = [row for row in rows if in_source(node, row)]
    if not scoped:
        return []
    context = await album_context(client, node, scoped, window=window)
    return selected(app, node, scoped, context)


async def forward_batch(client, app, node, rows, *, manual: ManualHistory | None = None):
    book = node.listener_albums
    window = manual
    if book is not None:
        if waiting := book.check_listener(rows):
            node.missing_album_ids = sorted(waiting)
            raise ValueError("album_pending")
        window = AlbumWindow(node.listener_cursor + 1, node.listener_boundary, book)
    try:
        items = await select_batch(client, app, node, rows, window=window)
    except MissingAlbumMember as exc:
        if book is None:
            raise
        ids = {m.id for m in rows}
        # Without a known gap, one of these rows itself became unreadable.
        node.missing_album_ids = sorted(book.required(album_key(rows[0])) - ids or ids)
        raise ValueError("album_pending") from exc
    if book is not None:
        node.missing_album_ids = []
        items, _ = unsent(client, node, items)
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

    async def stopped() -> bool:
        await node.wait_resume()
        return node.is_stop_transmission or not app.is_running

    scan = RetryScan(rule, node, client)
    record = scan.state

    def delivered(ids: set[int]) -> set[int]:
        found = client.journal.delivery_states(
            *delivery_target(node), sorted(ids), topic=node.topic_id or None
        ) if ids else {}
        return {mid for mid, (state, _) in found.items() if state == "confirmed"}

    window = AlbumWindow(record.horizon, node.end_offset_id, record, delivered, lambda: scan.page)
    # An earlier send that a person must check stays visible under any filter.
    held = record.problem
    unproven = 0

    def unfinished(rows: list[UserMessage]) -> None:
        """Move the start past these rows. The scan record keeps what each one needs."""
        for row in rows:
            app.set_download_id(node, row.id, DownloadStatus.FailedDownload)
        node.pending_retry_ids |= record.owed & {row.id for row in rows}
        app.update_config()

    def defer() -> None:
        scan.defer(rows)
        unfinished(fragment)

    async for fragment in batches(scan.rows()):
        if await stopped():
            return
        rows = await scan.assemble(fragment, stopped)
        if rows is None or await stopped():
            return
        if record.conflicts.intersection(row.id for row in rows):
            held = held or "source_changed"
            # A sibling that was only being looked up does not become owed.
            unfinished([row for row in rows if row.id >= scan.cursor or row.id in record.owed])
            continue
        if rows[0].media_group_id and record.anonymous:
            defer()
            continue
        try:
            chosen = await select_batch(client, app, node, rows, window=window)
        except (MissingAlbumMember, AlbumConflict) as exc:
            if await stopped():
                return
            if isinstance(exc, AlbumConflict):
                logger.warning("Album changed between reads. It will be checked again on the next run.")
            defer()
            continue
        # Trust receipts before local progress. An unresolved send holds only
        # this batch, and the task still reports it after the other messages.
        chosen, problem = unsent(client, node, chosen)
        if problem:
            held = held or problem
            record.receipts([row.id for row in chosen])
            unfinished(rows)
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
                if await stopped():
                    return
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
            except Exception as exc:
                code = str(exc)
                # The journal refuses this conflict before any request is made.
                if code == "operation_payload_mismatch":
                    held = held or code
                    defer()
                    continue
                if code != "send_unknown":
                    raise
                # One lost reply says nothing about other messages. Two in a
                # row suggest a broken connection, so stop before a third.
                held = held or code
                unproven += 1
                record.unproven([row.id for row in ready])
                for row in rows:
                    if row not in ready:
                        app.set_download_id(node, row.id, states[row.id])
                unfinished(ready)
                if unproven > 1:
                    raise
                continue
            unproven = 0
        for row in rows:
            app.set_download_id(node, row.id, states[row.id])
        node.pending_retry_ids.difference_update(row.id for row in rows)
        # A restart must never mistake an accepted upload for an ordinary
        # download retry (especially after optional local cleanup).
        app.update_config()
    if held:
        raise ValueError(held)
    node.is_running = True
