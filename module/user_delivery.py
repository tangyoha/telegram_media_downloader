"""Python selects source rows. Only the owning Rust user may send them."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Collection
from functools import partial
from html.parser import HTMLParser
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from module.app import DownloadStatus, ForwardStatus, TaskNode, UploadProgressStat
from module.forum_topics import prepare_topic
from module.pipeline import Key, RoundOver, Scan
from module.progress import MAX_SENDS, Pending, Progress, configured_progress
from module.pyrogram_extension import report_bot_status
from module.topic_scope import in_source
from module.user_client import RustUserClient, Unfinished, operator_can_access, user_problem
from module.user_message import Chat, UserMessage
from module.web_transfers import reserve_outputs

if TYPE_CHECKING:
    from module.app import Application, ChatDownloadConfig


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


def _family(row):
    kind = row.media_info.kind if row.media_info else "text"
    return "visual" if kind in ("photo", "video") else kind


def families(rows: list[UserMessage]) -> list[list[UserMessage]]:
    """Split a batch the way Telegram requires it to be sent."""
    return [list(batch) for _, batch in groupby(rows, _family)]


def _source_digest(message: UserMessage) -> str | None:
    """Forward sends no rendered text. Prove the original text and entities to the worker."""
    if not message.has_source_content:
        return None
    try:
        _validate_ranges(message.original_text, message.raw_entities)
        entities = [[e["kind"], e["offset"], e["length"], e.get("value")] for e in message.raw_entities]
        content = json.dumps([message.original_text, entities], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(content.encode()).hexdigest()
    except (KeyError, TypeError, ValueError):
        return None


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
    request = dict(
        message_id=message.id,
        media_id=media.media_id if media else None,
        size=media.file_size if media else None,
        group_id=message.media_group_id,
        edit_date=message.edit_timestamp,
        text=text,
        entities=entities,
        file=local,
    )
    if mode == "forward":
        request["source_digest"] = _source_digest(message)
    return request


class RouteRefused(ValueError):
    """This source or target allows no sending at all, whatever the message."""


class DeliveryScan(Scan):
    """Copy or forward. The only code that asks the engine to send."""

    forwarding = True

    def __init__(self, *args, mode: str, **options) -> None:
        super().__init__(*args, **options)
        node = self.node
        if node.upload_user is not self.client:
            raise ValueError("wrong_user_client")
        reply = node.reply_to_message
        self.mode = mode
        self.target = reply.chat.id if reply else node.upload_telegram_chat_id
        self.route = dict(topic=node.topic_id or None, reply=reply.id if reply else None)
        if type(self.target) is not int or type(self.source) is not int:
            raise ValueError("unresolved_peer")
        if node.bot and not all(
            operator_can_access(peer, node.from_user_id, self.client.me.id) for peer in (self.source, self.target)
        ):
            raise ValueError("invalid_delivery_peer")
        if node.has_protected_content:
            raise ValueError("content_protected")
        self._unanswered = 0
        self._review: set[int] = set()

    def _states(self, ids: Collection[int]) -> dict[int, str]:
        return self.client.journal.member_states(self.source, self.target, sorted(ids), **self.route)

    def _delivered(self, ids: Collection[int]) -> set[int]:
        states = self._states(ids)
        self._review.difference_update(ids)
        self._review.update(mid for mid, state in states.items() if state in ("review", "pending"))
        return {mid for mid, state in states.items() if state == "confirmed"}

    def _drop(self, rows: list[Pending]) -> list[Pending]:
        """Keep the whole unresolved album on the list, out of filters, downloads and retries."""
        remaining = super()._drop(rows)
        # Older scans could spend a count before creating any journal record.
        # Without a random ID, even one such attempt requires human verification.
        charged = {row.mid for row in remaining if row.sends}
        if charged and (missing := charged.difference(self._states(charged))):
            from tmd_grammers.reconcile import inspect_delivery

            for mid in missing:
                entry = inspect_delivery(
                    self.client.journal.db, self.client.me.id, self.source, self.target, mid, **self.route
                )
                if not entry or entry["state"] == "untracked":
                    self._review.add(mid)
        blocked = {self._key(row) for row in remaining if row.mid in self._review}
        return [row for row in remaining if self._key(row) not in blocked]

    def _retryable(self, key: Key) -> bool:
        failure = self.failures.get(key)
        return (not failure or failure.code != "send_review") and super()._retryable(key)

    def _list(self, rows: Collection[UserMessage], following: int | None = None) -> set[int]:
        """Count what a page shows but needs no work as skipped."""
        new = {row.id for row in rows} - self._ahead
        listed = super()._list(rows, following)
        if following is not None and (skipped := len(new - listed)):
            self.node.stat_forward(ForwardStatus.SkipForward, skipped)
        return listed

    async def once(self) -> None:
        self._unanswered = 0
        await super().once()

    def problem(self) -> str | None:
        if any(
            self._in_range(row.mid) and (row.mid in self._review or row.sends >= MAX_SENDS)
            for row in self.progress.pending()
        ):
            return "send_review"
        return super().problem()

    def notice(self, error: Exception | None = None) -> str | None:
        """What a listener shows after a round, or after the error that ended it."""
        if isinstance(error, RouteRefused):
            return str(error)
        if error:
            return self.problem() or "listener_retry"
        return self.problem() or ("album_pending" if self.node.missing_album_ids else None)

    def _report(self) -> None:
        super()._report()
        # Show how many are unfinished now, not how many attempts have failed.
        node = self.node
        node.total_forward_task += len(node.pending_retry_ids) - node.failed_forward_task
        node.failed_forward_task = len(node.pending_retry_ids)

    def _hold_changed(self, ids: list[int]) -> bool:
        """A new refusal cannot resolve a previous send with no receipt."""
        states = self._states(ids)
        if any(state in ("unknown", "ready", "rejected") for state in states.values()):
            self.client.journal.hold_for_review(self.source, self.target, ids, **self.route)
            states = self._states(ids)
        held = {mid for mid, state in states.items() if state in ("review", "pending")}
        self._review.update(held)
        return bool(held)

    async def _refuse(self, row: UserMessage, reason: str, clause: str) -> None:
        if self._hold_changed([row.id]):
            raise Unfinished("send_review")
        self.node.stat_forward(ForwardStatus.SkipForward)

    async def _start(self, key: Key, rows: list[UserMessage]) -> None:
        for group in families(rows):
            await self._send(group, self.mode)
        if self.node.bot:
            await report_bot_status(self.node.bot, self.node)

    async def _send(self, rows: list[UserMessage], mode: str) -> None:
        """Send one group and settle each member by its receipt."""
        ids = [row.id for row in rows]
        try:
            requests = self._requests(rows, mode)
        except Exception as exc:
            await self._refused(rows, mode, exc, invalid_request=True)
            return
        try:
            result = await self._deliver(rows, requests, mode)
        except sqlite3.Error:
            raise
        except Exception as exc:
            if self.stopped():
                raise
            confirmed = self._delivered(ids)
            for mid in confirmed:
                self.node.stat_forward(ForwardStatus.SuccessForward)
                self.settle(mid, True)
            rows = [row for row in rows if row.id not in confirmed]
            code = user_problem(exc)
            if code == "send_review" or any(row.id in self._review for row in rows):
                self._unanswered = 0
                for row in rows:
                    self.settle(row.id, False, "send_review")
                return
            if code != "send_unknown":
                self._unanswered = 0
                await self._refused(rows, mode, exc)
                return
            for row in rows:
                self.settle(row.id, False, "send_unknown")
            # Two in a row suggest a broken connection. Do not risk a third.
            self._unanswered += 1
            if self._unanswered > 1:
                raise RoundOver("send_unknown") from exc
            return
        self._unanswered = 0
        self.node.stat_forward(
            ForwardStatus.SkipForward if result["duplicate"] else ForwardStatus.SuccessForward, len(rows)
        )
        for mid in ids:
            self.settle(mid, True)

    async def _refused(
        self, rows: list[UserMessage], mode: str, exc: Exception, *, invalid_request: bool = False
    ) -> None:
        """This attempt was refused. An earlier attempt may still need review."""
        code = user_problem(exc)
        if invalid_request or code in ("content_protected", "source_changed", "sha256_mismatch"):
            if self._hold_changed([row.id for row in rows]):
                code = "send_review"
        if code == "flood_wait":
            await self._cool_down()
        elif (
            code not in ("write_forbidden", "send_not_sent", "send_review") and len(rows) > 1
            and not {"unknown", "pending", "review"}.intersection(self._states([r.id for r in rows]).values())
        ):
            # One refused member must not hold back the others.
            for row in rows:
                await self._send([row], mode)
            return
        for row in rows:
            self.settle(row.id, False, code)
        if code == "write_forbidden":
            raise RoundOver(code) from exc

    async def _cool_down(self) -> None:
        status = await self.client.engine.status()
        await self.node.wait_retry(min(status.get("cooldown_ms") or 0, 300_000) / 1000)

    def _requests(self, rows: list[UserMessage], mode: str) -> list[dict]:
        if any(
            not isinstance(row, UserMessage) or row.chat.id != self.source
            or not in_source(self.node, row) or row.has_protected_content
            for row in rows
        ):
            raise ValueError("content_protected")
        return [member(self.client, self.app, row, self.target, mode) for row in rows]

    def _whole_upload(self, rows: list[UserMessage]) -> bool:
        unit = self._open.get(rows[0].id)
        if unit is None:
            return False
        if not isinstance(unit.key, str):
            return len(rows) == 1 and rows[0].media_group_id is None
        return unit.complete_album and unit.ids == {row.id for row in rows}

    async def _deliver(self, rows: list[UserMessage], requests: list[dict], mode: str) -> dict:
        client, app, node = self.client, self.app, self.node
        await node.wait_resume()
        await app.forward_limit_call.wait(node)
        await node.wait_resume()
        start = time.time()
        names = {r.id: Path(r.receipt.path).name for r in rows if r.receipt}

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

        cleanup = mode == "upload" and app.after_upload_telegram_delete is True and self._whole_upload(rows)
        paths = [r.receipt.path for r in rows] if cleanup else []
        try:
            async with reserve_outputs(app, node, paths):
                if self.stopped():
                    raise ValueError("cancelled")
                ids = [row.id for row in rows]
                with self.progress.sending(client.journal.db, ids) as attempt:
                    receipt = await client.engine.deliver(
                        client.journal,
                        self.source,
                        self.target,
                        requests,
                        mode=mode,
                        source_topic=node.source_topic_id,
                        progress=progress,
                        cancelled=self.stopped,
                        cleanup=cleanup,
                        retry=True,
                        attempt=attempt,
                        **self.route,
                    )
            if receipt["retained"]:
                logger.warning(
                    "Retained {} local files after confirmed delivery",
                    len(receipt["retained"]),
                )
            return receipt
        finally:
            for row in rows:
                node.upload_stat_dict.pop(row.id, None)


class UploadScan(DeliveryScan):
    """Download the files of one album, then send them as new messages."""

    def __init__(self, *args, download: Callable, save_text: Callable, **options) -> None:
        super().__init__(*args, mode="upload", **options)
        self.download, self.save_text = download, save_text

    async def _fetch(self, row: UserMessage) -> bool | None:
        """Return whether the message can be sent, or None if there is nothing to send."""
        client, app, node = self.client, self.app, self.node
        if row.media:
            start = partial(self.download, client, row, app.media_types, app.file_formats, node)
            transfers = getattr(app, "web_transfers", None)
            result = await transfers.submit(node, start) if transfers is not None else await start()
            state = result[0] if result else DownloadStatus.FailedDownload
        else:
            state = DownloadStatus.SkipDownload
            if row.text and app.enable_download_txt:
                await prepare_topic(client, app, node, row, reserve=True)
                state, _ = await self.save_text(app, node.chat_id, row)
        if state not in (DownloadStatus.SuccessDownload, DownloadStatus.SkipDownload):
            return False
        if state is DownloadStatus.SuccessDownload:
            app.total_download_task += 1
        return True if row.receipt or not row.media else None

    async def _start(self, key: Key, rows: list[UserMessage]) -> None:
        ready, failed = [], {}
        for row in rows:
            await self.node.wait_resume()
            if self.stopped():
                return
            try:
                found = await self._fetch(row)
            except Exception as exc:
                if self.stopped():
                    return
                logger.warning("Download for upload failed ({})", user_problem(exc))
                found, failed[row.id] = False, user_problem(exc)
            if self.stopped():
                return
            if found:
                ready.append(row)
            elif found is None:
                if self._hold_changed([row.id]):
                    self.settle(row.id, False, "send_review")
                else:
                    self.node.stat_forward(ForwardStatus.SkipForward)
                    self.settle(row.id, True)
            else:
                failed.setdefault(row.id, "download_failed")
        if failed and not self._last_try(key):
            # Keep the album together while another attempt may complete it.
            failed.update((row.id, "download_failed") for row in ready)
            ready = []
        for mid, code in failed.items():
            self.settle(mid, False, code)
        for group in families(ready):
            await self._send(group, "upload" if group[0].media else "copy")


async def forward_range(
    client: RustUserClient, app: Application, node: TaskNode, source: Chat, mode: str
) -> None:
    """A manual forward. It is not continued after a restart."""
    scan = DeliveryScan(
        client, app, node, Progress.temporary(node.start_offset_id), mode=mode, skip=app.skipped_ids(source)
    )
    if await scan.run():
        raise Unfinished(scan.problem() or scan.unreadable())


async def run_upload_history(
    client: RustUserClient, app: Application, node: TaskNode, rule: ChatDownloadConfig,
    download: Callable, save_text: Callable, skip: Collection[int] = (),
) -> None:
    """Continue one configured route from its saved position."""
    if node.bot:
        raise ValueError("unexpected_bot_upload")
    dest = await client.configured_chat(node.upload_telegram_chat_id, "target")
    if dest.id in (node.source_id, 777000) or dest.is_bot:
        raise ValueError("invalid_upload_target")
    if node.source_id == 777000:
        raise ValueError("content_protected")
    node.upload_user = client
    node.upload_telegram_chat_id = dest.id
    node.download_filter = rule.download_filter
    scan = UploadScan(
        client, app, node, configured_progress(client, node, rule, skip=skip),
        download=download, save_text=save_text, skip=skip,
    )
    if await scan.run() and (code := scan.problem()):
        raise Unfinished(code)
    node.is_running = True
