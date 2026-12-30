"""In-process projection of real TaskNodes. Never infer completion from byte count."""

import asyncio
import json
import re
import sqlite3
import time
import uuid
from collections import OrderedDict, deque
from contextlib import suppress
from functools import partial
from pathlib import Path

from loguru import logger

from module.app import ChatDownloadConfig, DownloadStatus, TaskNode, TaskType
from module.pipeline import single_caption, single_refusal
from module.download_results import begin_history, receipt, rejected
from module.task_history import TaskHistory
from module.web_history import history_request, topic_request
from module.forum_topics import archive_spec, prepare_topic, valid_archive
from module.config_yaml import ConfigError
from module.download_stat import get_download_state, set_download_state, DownloadState
from utils.format import extract_info_from_link
from module.topic_scope import in_source
from module.user_client import user_problem, operator_can_access
from module.user_delivery import forward_range
from module.user_message import Chat, UserMessage
from module.web_login import WebError
from module.web_listeners import WebListeners, check_endpoints
from module.web_downloads import SavedChannel, WebChannels, WebDownloads, digest, task_fingerprint
from module.web_settings import peer, integer
from module.web_progress import Contributions


MIB = 1024**2
TYPES = {
    "download": TaskType.Download,
    "forward": TaskType.Forward,
    "listen": TaskType.ListenForward,
}
TERMINAL = {"done", "stopped", "failure"}
MAX_WEB_TASKS = 32


class Job:
    def __init__(self, node, source, request=None, *, transfers=None, token=None):
        self.node = node
        self._transfers = transfers
        self.source = source
        self.request = request
        self.fingerprint = task_fingerprint(request) if request else None
        self.pending = None
        # A whole channel that stays on the list, also after a restart.
        self.saved: SavedChannel | None = None
        # Starts another pass of a channel download that has ended.
        self.again = None
        self.ledger = None
        self.history = None
        self.results = None
        self.results_dirty = False
        self.forum = False
        self.scope = (request or {}).get("range", "one")
        self.expression = (request or {}).get("filter", "")
        self.interrupted = False
        self.recovered = False
        self.id = token or uuid.uuid4().hex
        self.created = time.time()
        self.version = 0
        self.tries = 0
        self.error = None
        self.notice = None
        self.channel = ""
        self.activity = None
        self.progress = {}
        self.finished = Contributions()
        self.first_mid = None
        self.incomplete_stats = False
        self.totals = [0, 0, 0]
        self.last_file = ""
        self.confirmed_skip = False
        self.runner = None
        self.last_state = None
        node.web_origin = source
        node.web_job = self

    def history_error(self, exc):
        logger.warning("Download results unavailable ({})", type(exc).__name__)
        self.history = self.ledger = None

    def pin_output(self, path):
        if self.pending:
            try:
                self.pending.pin_output(path)
            except WebError as exc:
                self.error = exc.code
                raise

    def finish_download(self):
        """Called by the producer or consumer, independently of UI polling."""
        if not self.pending or not self.pending.store.running or self.interrupted:
            return
        if self.pending.blocked or self.error == "recovery_storage":
            return
        try:
            self.forget_download()
        except WebError as exc:
            self.error = exc.code

    def forget_download(self):
        if self.pending:
            self.pending.store.remove(self.pending.token)
            self.pending = None

    def _settle(self):
        # Fold receipts on the producer path too: a browser need never connect.
        for mid, item in list(self.progress.items()):
            if item.status in ("pending", "downloading"):
                continue
            row = item.snapshot(time.monotonic())
            contribution = (row["total_size"], row["down_byte"], row["verified_bytes"] or 0)
            self.last_file = row["file_name"] or self.last_file
            self.confirmed_skip |= row["status"] == "verified_skip"
            self.progress.pop(mid)
            if self.incomplete_stats:
                continue
            try:
                self.finished.put(mid, contribution)
            except sqlite3.Error:
                # A full temp volume must not break the real download or
                # display incorrect totals on a subsequent retry.
                self._discard_stats()
            else:
                self.totals = [a + b for a, b in zip(self.totals, contribution)]

    def _discard_stats(self):
        self.incomplete_stats = True
        self.totals = [0, 0, 0]
        self.finished.close()

    def track(self, mid, attempt):
        self._settle()
        if self.first_mid is None:
            self.first_mid = mid
        if not self.incomplete_stats:
            try:
                previous = self.finished.take(mid)
            except sqlite3.Error:
                self._discard_stats()
            else:
                if previous:
                    self.totals = [v - old for v, old in zip(self.totals, previous)]
        self.progress[mid] = attempt
        self.activity = time.time()

    @property
    def kind(self):
        n = self.node
        if n.task_type is TaskType.ListenForward:
            return "listen"
        return (
            "forward"
            if n.upload_telegram_chat_id or n.task_type is TaskType.Forward
            else "download"
        )

    @property
    def state(self):
        n = self.node
        if (
            n.is_stop_transmission
            and not n.web_done
            and (not self.error or self.kind == "listen")
        ):
            return "stopped"
        if self.error or n.listener_blocked:
            return "failure"
        # A final receipt wins a simultaneous pause. An individual file's
        # receipt cannot complete a producer that still has more work.
        finished = n.web_done or (
            n.task_type == TaskType.Download and not n.follow and n.is_finish()
        )
        if n.is_paused and not finished:
            return "paused"
        if self.kind == "listen":
            return "active" if n.listener_cursor is not None else "waiting"
        if finished:
            # A forward reports its problem itself. Unreadable messages only wait.
            if n.scan_error or n.failed_download_task:
                return "failure"
            if (
                self.source == "web"
                and self.kind == "download"
                and not n.success_download_task
                and self.scope != "channel"
                and not n.filtered_before_queue
                and not self.confirmed_skip
                and not any(a.status == "verified_skip" for a in self.progress.values())
            ):
                return "failure"
            return "done"
        if n.check_now:
            return "waiting"
        if self.kind == "download" and self._transfers is not None:
            return "active" if self._transfers.owns_turn(n) else "waiting"
        if (
            self.progress
            or self.first_mid is not None
            or n.total_forward_task
            or n.total_download_task
            or self.kind == "forward"
        ):
            return "active"
        return "waiting"

    def actions(self, state):
        if state in TERMINAL:
            if self.runner and not self.runner.done():
                return []
            if (
                self.kind == "listen"
                and self.node.listener_cursor is not None
                and not self.node.is_stop_transmission
            ):
                return ["stop"] if self.source == "web" else []
            result = ["remove"]
            if state == "failure" and (self.request or self.again) and self.kind == "download":
                result.append("retry")
            elif state == "done" and self.again:
                result.append("check")
            return result
        if self.kind == "listen" and self.node.listener_cursor is None:
            return []
        actions = ["resume" if state == "paused" else "pause"]
        if self.source == "web":
            actions.append("stop")
        if state == "waiting" and self.node.check_now:
            actions.append("check")
        return actions

    def pause_snapshot(self):
        if not self.pending or self.pending.blocked:
            return
        attempt = self.progress.get(self.pending.spec["msg"])
        if attempt and attempt.status == "downloading":
            yield self.pending.token, attempt.down_byte, attempt.total_size
        elif self.pending.last_progress:
            # Resume followed by pause before the worker reported any bytes.
            yield self.pending.token, *self.pending.last_progress

    def snapshot(self):
        self._settle()
        n = self.node
        state = self.state
        now = time.monotonic()
        if self.last_state != state:
            self.last_state = state
            self.version += 1
        # Final receipts are immutable. Only resample unfinished transfers
        # each second, even when this channel contains thousands of files.
        current = ""
        total, done, verified = self.totals
        rate = 0
        for item in self.progress.values():
            row = item.snapshot(now)
            if not self.incomplete_stats:
                total += row["total_size"]
                done += row["down_byte"]
            if state == "active":
                rate += row["download_speed"]
            current = row["file_name"]
        # A restored producer waits for resume before reading any Telegram metadata.
        # Never seed the live attempt or verified counters with historical bytes.
        restored = False
        if state not in TERMINAL and self.pending and self.pending.last_progress:
            attempt = self.progress.get(self.pending.spec["msg"])
            if (not attempt and not total) or (attempt and attempt.status == "pending"):
                done, total = self.pending.last_progress
                restored = True
        total, done, rate = total / MIB, done / MIB, rate / MIB
        if self.kind != "download":
            done = n.success_forward_task
            total = n.total_forward_task if state == "done" else 0
        failure = self.error or (n.scan_error if state == "failure" else None)
        if state == "failure" and not failure:
            failure = (
                "listener_blocked"
                if n.listener_blocked
                else (
                    "download_skipped"
                    if n.skip_download_task and not n.failed_download_task
                    else "download_failed"
                )
            )
        if self.history and (self.results_dirty or self.results is None):
            try:
                self.results = self.ledger.counts(self.history)
                self.results_dirty = False
            except Exception as exc:
                self.history_error(exc)
        return dict(
            id=self.id,
            history=self.history,
            forum=self.forum,
            archive=n.archive,
            hideFileName=bool(self.ledger and self.ledger.hidden),
            results=self.results if self.history else None,
            pendingRetry=len(n.pending_retry_ids),
            pendingIds=sorted(n.pending_retry_ids)[:20],
            missingAlbumIds=n.missing_album_ids,
            filter=self.expression,
            range=self.scope if self.kind == "download" else None,
            version=self.version,
            kind=self.kind,
            state=state,
            actions=self.actions(state),
            error=failure or (self.notice if state != "stopped" else None) or ("stats_unavailable" if self.incomplete_stats else None),
            from_=self.source,
            peer=str(n.chat_id),
            channel=self.channel or str(n.chat_id),
            msg=n.start_offset_id
            or next(iter(self.progress), self.first_mid or 0),
            end=n.end_offset_id,
            dest=str(n.upload_telegram_chat_id or ""),
            mode=n.listener_mode,
            name=Path(current or self.last_file).name,
            age=max(0, int(time.time() - self.created)),
            total=total,
            done=done,
            rate=rate,
            tries=self.tries,
            files=n.total_task,
            completed=n.success_download_task,
            skipped=n.skip_download_task + n.skip_forward_task + n.filtered_before_queue,
            verified=verified / MIB,
            restoredProgress=restored,
            # After a finished forward, what is left only waits. pendingRetry shows it.
            failed=n.failed_download_task + (0 if state == "done" else n.failed_forward_task),
            cursor=n.listener_cursor,
            follow=n.follow,
            # The last finished check of a channel, and how many new messages it read.
            checks=n.checks,
            found=n.found,
            checked=max(0, int(time.time() - n.checked)) if n.checked and self.again else None,
            last=None
            if self.activity is None
            else max(0, int(time.time() - self.activity)),
        )


class TaskRegistry:
    def __init__(self, app, client, enqueue, history):
        self.app, self.client, self.enqueue = app, client, enqueue
        self.jobs = OrderedDict()
        self.requests = OrderedDict()
        self.samples = deque(maxlen=60)
        self.background = set()
        self.listeners = WebListeners(client)
        self.downloads = WebDownloads(app, client)
        self.channels = WebChannels(self.downloads)
        self.scan = history
        try:
            self.ledger = TaskHistory(app, client, jobs=self.jobs)
        except Exception as exc:
            logger.warning("History disabled ({})", type(exc).__name__)
            self.ledger = None
        self.closing = False

    def attach(self, node, source, request=None, *, token=None):
        if node.web_job:
            return node.web_job
        job = Job(
            node, source, request, transfers=getattr(self.app, "web_transfers", None), token=token
        )
        node.archive = (request or {}).get("archive") or archive_spec(self.app)
        job.ledger = self.ledger
        self.jobs[job.id] = job
        if len(self.jobs) > 300:
            for old in list(self.jobs.values()):
                if not (old.pending or old.saved) and "remove" in old.actions(old.state):
                    old.finished.close()
                    self.jobs.pop(old.id, None)
                    if len(self.jobs) <= 250:
                        break
        return job

    def detach(self, node: TaskNode) -> None:
        """Forget a job whose node was replaced before it did any work."""
        job = self.jobs.pop(node.web_job.id, None) if node.web_job else None
        if job:
            job.finished.close()
            node.web_job = None

    def _run(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    async def start(self):
        for node in self.listeners.restore():
            self.attach(node, "web")
        for saved in self.channels.restore():
            self._open_channel(saved, restored=True)
        records, keys = self.downloads.restore(MAX_WEB_TASKS - len(self._active()))
        recovered = {}
        for pending in records:
            job = self._launch(pending.spec, restored=pending)
            recovered[pending.token] = job
        for key, token in keys:
            if token in recovered:
                job = recovered[token]
                self.requests[key] = (job.fingerprint, job.id)
        self._run(self._monitor())
        self._run(self._sample())

    async def close(self):
        self.closing = True
        self.downloads.closed = True
        tasks = list(self.background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for job in self.jobs.values():
            job.finished.close()
        if self.ledger:
            try:
                self.ledger.close()
            except Exception as exc:
                logger.warning("History flush failed ({})", type(exc).__name__)

    async def _sample(self):
        while not self.closing:
            speed = sum(
                r.speed(time.monotonic())
                for j in self.jobs.values()
                if j.kind == "download" and j.state == "active"
                for r in j.progress.values()
                if r.status == "downloading"
            )
            self.samples.append([int(time.time()), speed / MIB])
            if self.ledger:
                try:
                    self.ledger.flush()
                except Exception as exc:
                    logger.warning("History unavailable ({})", type(exc).__name__)
                    self.ledger = None
                    for job in self.jobs.values():
                        job.ledger = job.history = None
            await asyncio.sleep(1)

    async def _monitor(self):
        while not self.closing:
            for job in list(self.jobs.values()):
                if (
                    self.app.is_running
                    and job.kind == "listen"
                    and job.source == "web"
                    and job.state == "active"
                    and (not job.runner or job.runner.done())
                ):
                    job.runner = self._run(self._poll(job))
            await asyncio.sleep(60)

    async def _poll(self, job):
        node = job.node
        job.notice = None
        try:
            await self.listeners.poll(node, self.app)
        except Exception as exc:
            if not node.is_stop_transmission and self.app.is_running:
                # Whatever was read is on the list, so the next round tries again.
                job.notice = node.scan.notice(exc)
                logger.warning("Listener will try again ({})", user_problem(exc))
            return
        if node.scan:
            job.notice = node.scan.notice()

    async def _source(self, peer: str | int, *, topic_source: int | None = None) -> Chat:
        options = {"topic_source": topic_source} if topic_source is not None else {}
        src = await self.client.configured_chat(peer, "source", **options)
        if (
            not operator_can_access(src.id, self.client.me.id, self.client.me.id)
            or src.is_bot
        ):
            raise ValueError("invalid_delivery_peer")
        return src

    async def _produce(self, job):
        spec = job.request
        n = job.node
        verified = None

        def stopped():
            return n.is_stop_transmission or self.closing or not self.app.is_running

        try:
            n.source_topic_id = spec.get("topic")
            await n.wait_resume()
            if stopped():
                return
            src = await self._source(n.chat_id)
            if stopped():
                return
            if job.recovered and job.expression:
                self._filter(job.expression)
            n.source_id = src.id
            n.has_protected_content = src.has_protected_content
            job.channel = src.title or src.username or str(src.id)
            await n.wait_resume()
            if stopped():
                return
            if job.kind == "download":
                if job.scope == "channel":
                    rule = ChatDownloadConfig()
                    rule.download_filter = job.expression
                    await self.scan(self.client, rule, n, source=src, progress=job.saved.progress)
                    return
                message = await self.client.get_messages(src.id, n.start_offset_id)
                if (
                    not message
                    or message.id != n.start_offset_id
                    or message.empty
                    or not in_source(n, message)
                ):
                    raise ValueError("message_unavailable")
                if stopped():
                    return
                if job.pending:
                    job.pending.pin_source(src.id, message)
                begin_history(n, src, job.expression, "one")
                verified = message
                await prepare_topic(self.client, self.app, n, message)
                if stopped():
                    return
                if isinstance(message, UserMessage):
                    await single_caption(self.client, self.app, n, message, job.expression)
                    if stopped():
                        return
                if why := single_refusal(self.app, n, message, job.expression, n.chat_id):
                    rejected(self.app, n, message, *why)
                    n.is_running = True
                    job.finish_download()
                    return
                if not await self.enqueue(message, n):
                    transfers = getattr(self.app, "web_transfers", None)
                    if n.is_stop_transmission or (transfers and transfers.closed):
                        return
                    raise ValueError("message_unavailable")
                n.is_running = True
                return
            target = await self.client.configured_chat(
                n.upload_telegram_chat_id, "target"
            )
            await check_endpoints(self.client, src, target)
            n.upload_telegram_chat_id = target.id
            n.upload_user = self.client
            n.listener_mode = spec["mode"]
            if n.is_stop_transmission:
                return
            if job.kind == "listen":
                cursor = 0
                async for row in self.client.history(src.id, ascending=False, limit=1):
                    cursor = row.id
                if not n.is_stop_transmission:
                    self.listeners.register(n, cursor)
                    n.is_running = True
                return
            await forward_range(self.client, self.app, n, src, n.listener_mode)
            if n.is_stop_transmission:
                return
            if n.total_forward_task == 0:
                raise ValueError("message_unavailable")
            n.web_done = True
        except Exception as exc:
            if stopped():
                return
            # Only settle a verified single that never reached a consumer.
            if verified is not None and not (
                n.total_task or n.total_download_task or n.filtered_before_queue
            ):
                n.total_task += 1
                receipt(self.app, n, verified, DownloadStatus.FailedDownload)
            n.scan_failed(exc.code if isinstance(exc, WebError) else user_problem(exc))
            if (
                job.recovered
                and job.pending
                and job.error
                in {"configured_peer_changed", "wrong_peer", "source_forum_changed"}
            ):
                try:
                    job.pending.block("recovery_changed")
                except WebError as blocked:
                    job.error = blocked.code
            job.finish_download()

    async def _read_channel(self, job):
        """Read a whole channel, and again at every interval while the task follows it."""
        node = job.node
        while True:
            checks = node.checks
            await self._produce(job)
            if node.checks > checks and job.saved and not node.pending_retry_ids:
                # If this cannot be saved, a restart only looks for new messages once more.
                with suppress(WebError):
                    self.channels.update(job.saved.token, done=1)
            if not await node.next_check(self.app):
                return

    def _open_channel(self, saved, *, restored=False):
        """Start a channel download, or put it back on the list after a restart."""
        spec = saved.spec
        node = TaskNode(
            chat_id=spec["peer"], from_user_id=self.client.me.id, start_offset_id=spec["msg"]
        )
        node.follow = spec.get("follow", False)
        job = self.attach(node, "web", spec, token=saved.token)
        job.saved, job.again = saved, partial(self._read_channel, job)
        job.recovered = restored
        if restored and self.ledger:
            # Show the title and the results from before the restart. They expire after a while.
            with suppress(WebError):
                run = self.ledger.get(job.id)
                job.channel, job.forum, job.history = run["channel"], run["forum"], job.id
        if saved.done and not node.follow:
            node.is_running = True
            return job
        if restored and len(self._active()) > MAX_WEB_TASKS:
            job.error = "queue_full"
            return job
        node.pause(saved.paused)
        job.runner = self._run(job.again())
        return job

    def _check(self, job, *, follow=False):
        """Look for new messages now. This also repeats what failed."""
        node = job.node
        if {"check", "retry"} & set(job.actions(job.state)):
            if node.scan:
                node.scan.hurry()
            if node.check_now:
                node.check_now.set()
            else:
                if job.source == "web" and len(self._active()) >= MAX_WEB_TASKS:
                    raise WebError("queue_full", 429)
                if job.saved:
                    self.channels.update(job.saved.token, done=0, paused=0)
                job.error = job.notice = node.scan_error = None
                # A pause that came with the last file does not hold the next pass.
                node.pause(False)
                node.is_running = False
                job.runner = self._run(job.again())
        if follow and not node.follow:
            job.request = job.saved.spec = dict(job.saved.spec, follow=True)
            self.channels.update(job.saved.token, spec=json.dumps(job.request, sort_keys=True))
            node.follow = True

    def _filter(self, value):
        if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value):
            raise WebError("invalid_filter")
        if not value.strip():
            return ""
        try:
            checked = self.app._checked_filter(value.strip(), "filter")
        except (ConfigError, ValueError, OverflowError, RecursionError):
            raise WebError("invalid_filter") from None
        if len(checked) > 2048:
            raise WebError("invalid_filter")
        return checked

    @staticmethod
    def _spec(body):
        if (
            set(body)
            - {"key", "kind", "peer", "link", "msg", "end", "dest", "mode", "confirm", "range"}
            or not isinstance(body.get("key"), str)
            or not re.fullmatch("[a-zA-Z0-9_-]{16,64}", body["key"])
        ):
            raise WebError("invalid_task")
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in TYPES:
            raise WebError("invalid_task")
        try:
            # Only this explicit, confirmed request may start an unbounded scan.
            if "range" in body:
                if kind != "download" or body["range"] not in ("one", "channel"):
                    raise WebError("invalid_task")
                if body["range"] == "channel":
                    if (set(body) - {"msg"} != {"key", "kind", "peer", "confirm", "range"}
                            or body["confirm"] is not True):
                        raise WebError("confirmation_required")
                    start = integer(body["msg"]) if "msg" in body else 0
                    return dict(kind=kind, peer=peer(body["peer"]), msg=start, end=0, range="channel")
            if kind == "download" and body.get("link"):
                url = body["link"]
                if not isinstance(url, str) or not re.fullmatch(
                    r"https://(?:www\.)?(?:t\.me|telegram\.me)/(?:c/[0-9]{1,13}|[A-Za-z0-9_]{1,32})"
                    r"(?:/[1-9][0-9]{0,9}){1,2}(?:\?(?:single(?:=1)?|thread=[1-9][0-9]{0,9})(?:&single)?)?",
                    url,
                ):
                    raise WebError("invalid_link")
                link = extract_info_from_link(url)
                if not link.group_id or not link.post_id or link.comment_id:
                    raise WebError("invalid_link")
                result = dict(
                    kind=kind,
                    peer=peer(link.group_id),
                    msg=integer(link.post_id),
                    end=integer(link.post_id),
                )
                if link.topic_id is not None:
                    result["topic"] = integer(link.topic_id)
                return result
            result = dict(kind=kind, peer=peer(body.get("peer")), msg=0, end=0)
            if kind != "listen":
                result["msg"] = integer(body.get("msg"))
                result["end"] = (
                    integer(body.get("end") or result["msg"])
                    if kind == "forward"
                    else result["msg"]
                )
                if result["end"] < result["msg"]:
                    raise WebError("invalid_range")
            if kind != "download":
                if body.get("confirm") is not True or body.get("mode") not in (
                    "copy",
                    "forward",
                ):
                    raise WebError("confirmation_required")
                result.update(dest=peer(body.get("dest")), mode=body["mode"])
            return result
        except ConfigError:
            raise WebError("invalid_task") from None

    def _active(self):
        return [
            j
            for j in self.jobs.values()
            if j.source == "web" and j.state not in TERMINAL
        ]

    def _request(self, body):
        if not isinstance(body, dict):
            raise WebError("invalid_task")
        request = dict(body)
        if body.get("kind") != "download" and {"filter", "range", "archive", "follow"} & body.keys():
            raise WebError("invalid_task")
        follow = request.pop("follow", False)
        if type(follow) is not bool or (follow and body.get("range") != "channel"):
            raise WebError("invalid_task")
        expression = self._filter(request.pop("filter", ""))
        archive = request.pop("archive", None)
        if "archive" in body and not valid_archive(archive):
            raise WebError("invalid_task")
        spec = self._spec(request)
        if spec["kind"] == "download":
            spec["archive"] = archive or archive_spec(self.app)
        if expression:
            spec["filter"] = expression
        if follow:
            spec["follow"] = True
        return digest(body["key"]), spec

    def _known(self, key):
        known = self.requests.get(key)
        if not known and (token := self.downloads.token_for(key)) is not None:
            for job in self.jobs.values():
                if job.pending and job.pending.token == token:
                    known = (job.fingerprint, job.id)
                    break
            else:
                raise WebError("task_changed", 409)
        return known

    def _create(self, body, *, retry_result=False):
        return self._admit(*self._request(body), retry_result=retry_result)

    def _matching_job(self, fingerprint, *, exclude=None):
        return next(
            (
                j for j in self.jobs.values()
                if j is not exclude and j.fingerprint == fingerprint
                and (j.pending or j.saved or j.state not in TERMINAL)
            ),
            None,
        )

    async def _prepare(self, body):
        """Check that a selected topic still belongs to this chat before admission."""
        if not isinstance(body, dict) or "topicSource" not in body:
            return self._request(body)
        request = dict(body)
        expected = request.pop("topicSource")
        if request.get("kind") != "download" or type(expected) is not int or not -(2**53) < expected < 0:
            raise WebError("invalid_task")
        key, spec = self._request(request)
        self._require_running()
        try:
            src = await self._source(spec["peer"], topic_source=expected)
        except Exception as exc:
            code = user_problem(exc)
            raise WebError(code, 409 if code == "topic_source_changed" else 400) from None
        # Use the verified route for matching, retries and recovery. An
        # unresolved task with the same username cannot stand in for it.
        return key, dict(spec, peer=src.id)

    def _require_running(self):
        if self.closing or not self.app.is_running or self.client.me.id != self.downloads.owner:
            raise WebError("not_ready", 503)

    def _admit(self, key, spec, *, retry_result=False):
        # Recheck ownership, keys and capacity after any lookup.
        self._require_running()
        fingerprint = task_fingerprint(spec)
        known = self._known(key)
        if known:
            previous, jid = known
            if previous != fingerprint:
                raise WebError("idempotency_conflict", 409)
            # Request keys outlive pruned jobs. Retain the key so a delayed
            # retry cannot enqueue another download or forward.
            if jid not in self.jobs:
                raise WebError("task_expired", 410)
            if retry_result and self.jobs[jid].state in ("failure", "stopped"):
                raise WebError("task_changed", 409)
            return {"id": jid}
        job = self._matching_job(fingerprint)
        if job is None and not retry_result:
            job = next(
                (j for j in self.jobs.values()
                 if j.fingerprint == fingerprint and time.time() - j.created < 5),
                None,
            )
        if job is None:
            if len(self._active()) >= MAX_WEB_TASKS:
                raise WebError("queue_full", 429)
            job = self._launch(spec, key=key)
        elif retry_result and job.state in ("failure", "stopped"):
            raise WebError("task_changed", 409)
        elif job.pending:
            self.downloads.add_key(job.pending.token, key)
        elif job.saved:
            self._check(job, follow=spec.get("follow", False))
        self.requests[key] = (fingerprint, job.id)
        if len(self.requests) > 1024:
            self.requests.popitem(last=False)
        return {"id": job.id}

    def _launch(self, spec, *, key=None, restored=None, retry=None):
        if spec.get("range") == "channel":
            return self._open_channel(self.channels.add(uuid.uuid4().hex, spec))
        tries = retry.tries + 1 if retry else 0
        pending = restored
        if spec["kind"] == "download" and not restored:
            keys = (
                [k for k, (_, jid) in self.requests.items() if jid == retry.id]
                if retry
                else ([key] if key is not None else [])
            )
            pending = self.downloads.create(
                spec, tries, keys, replace=retry.pending if retry else None
            )
        node = TaskNode(
            chat_id=spec["peer"],
            from_user_id=self.client.me.id,
            upload_telegram_chat_id=spec.get("dest"),
            start_offset_id=spec["msg"],
            end_offset_id=spec["end"],
            task_type=TYPES[spec["kind"]],
        )
        job = self.attach(node, "web", spec)
        job.pending = pending
        job.recovered = restored is not None
        job.tries = pending.tries if pending else tries
        if pending:
            if pending.blocked:
                job.error = pending.blocked
                return job
            node.pause(pending.paused)
        job.runner = self._run(self._produce(job))
        return job

    def _forget(self, job):
        """Do not bring this task back after a restart."""
        job.forget_download()
        if job.saved:
            self.channels.remove(job.saved)
            job.saved = job.again = None

    def control(self, data):
        action = data.get("action")
        if action in ("pause_downloads", "resume_downloads"):
            self.downloads.set_pause(
                action == "pause_downloads",
                (row for job in self.jobs.values() for row in job.pause_snapshot()),
            )
            self.channels.hold(action == "pause_downloads")
            set_download_state(
                DownloadState.StopDownload
                if action == "pause_downloads"
                else DownloadState.Downloading
            )
            return {"ok": True}
        job = self.jobs.get(str(data.get("id")))
        if not job:
            raise WebError("unknown_task", 404)
        view = job.snapshot()
        if (
            type(data.get("version")) is not int
            or data.get("version") != view["version"]
            or action not in view["actions"]
        ):
            raise WebError("task_changed", 409)
        node = job.node
        if action == "remove":
            self._forget(job)
            job.finished.close()
            self.jobs.pop(job.id)
            if job.kind == "download":
                for key, (_, jid) in list(self.requests.items()):
                    if jid == job.id:
                        del self.requests[key]
        elif job.again and action in ("check", "retry"):
            self._check(job)
            if action == "retry":
                job.tries += 1
                job.version += 1
                return {"id": job.id}
        elif action == "retry":
            if self._matching_job(job.fingerprint, exclude=job):
                raise WebError("task_changed", 409)
            if len(self._active()) >= MAX_WEB_TASKS:
                raise WebError("queue_full", 429)
            replacement = self._launch(job.request, retry=job)
            for key, (fp, jid) in self.requests.items():
                if jid == job.id:
                    self.requests[key] = (fp, replacement.id)
            job.finished.close()
            self.jobs.pop(job.id, None)
            return {"id": replacement.id}
        elif action == "stop":
            if job.kind == "listen" and node.listener_cursor is not None:
                self.listeners.remove(node)
                job.error = None
            else:
                self._forget(job)
                node.stop_transmission()
            job.error = None
        elif job.kind == "listen" and job.source == "web":
            self.listeners.pause(node, action == "pause")
        else:
            queue = getattr(self.app, "web_transfers", None)
            if action == "pause" and queue and not queue.can_pause(node):
                raise WebError("queue_full", 409)
            if job.pending:
                self.downloads.set_pause(
                    action == "pause", job.pause_snapshot(), token=job.pending.token
                )
            if job.saved:
                self.channels.update(job.saved.token, paused=int(action == "pause"))
            node.pause(action == "pause")
        job.version += 1
        return {"ok": True}

    async def dispatch(self, op, data):
        if op == "topics":
            return await topic_request(self, data)
        if op == "history":
            return await history_request(self, data)
        if op == "create":
            return self._admit(*await self._prepare(data))
        if op == "control":
            return self.control(data)
        if op != "tasks":
            raise WebError("invalid_request")
        views = []
        for j in reversed(self.jobs.values()):
            row = j.snapshot()
            row["from"] = row.pop("from_")
            views.append(row)
        return {
            "jobs": views,
            "history": self.ledger is not None,
            "samples": list(self.samples),
            "paused": get_download_state() == DownloadState.StopDownload,
        }
