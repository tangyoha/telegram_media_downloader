"""In-process projection of real TaskNodes. Never infer completion from byte count."""

import asyncio
import re
import sqlite3
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path

from loguru import logger

from module.app import ChatDownloadConfig, DownloadStatus, TaskNode, TaskType
from module.albums import ManualHistory, resolve_caption
from module.download_results import begin_history, receipt, single_allowed
from module.task_history import TaskHistory
from module.web_history import history_request, topic_request
from module.forum_topics import archive_spec, prepare_topic, valid_archive
from module.config_yaml import ConfigError
from module.download_stat import get_download_state, set_download_state, DownloadState
from utils.format import extract_info_from_link
from module.topic_scope import in_source
from module.user_client import user_problem, operator_can_access
from module.user_delivery import batches, forward_batch
from module.user_message import Chat, UserMessage
from module.web_login import TRANSIENT, WebError
from module.web_listeners import WebListeners, check_endpoints
from module.web_downloads import WebDownloads, digest, task_fingerprint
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
    def __init__(self, node, source, request=None, *, transfers=None):
        self.node = node
        self._transfers = transfers
        self.source = source
        self.request = request
        self.fingerprint = task_fingerprint(request) if request else None
        self.resolved = None
        self.source_ready = asyncio.Event()
        self.source_lookup: asyncio.Future[Chat | WebError | None] | None = None
        self.merged_into: str | None = None
        self.pending = None
        # Cloud uploads share live transfers but have no restart journal entry.
        self.message_verified = False
        self.ledger = None
        self.history = None
        self.results = None
        self.results_dirty = False
        self.forum = False
        self.scope = (request or {}).get("range", "one")
        self.expression = (request or {}).get("filter", "")
        self.interrupted = False
        self.recovered = False
        self.id = uuid.uuid4().hex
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

    def matches(self, fingerprint, resolved):
        return self.fingerprint == fingerprint or (
            resolved is not None and resolved in (self.fingerprint, self.resolved)
        )

    @property
    def single_download(self) -> bool:
        return self.request is not None and self.kind == "download" and self.scope == "one"

    @property
    def unstarted_name(self) -> bool:
        return (
            self.single_download and not self.message_verified
            and isinstance(self.request["peer"], str)
        )

    def set_paused(self, paused: bool) -> None:
        """Apply a committed pause or resume to the producer and alias waiters."""
        if self.pending:
            self.pending.paused = paused
        self.node.pause(paused)
        if paused:
            self.source_ready.set()
        elif not self.resolved:
            self.source_ready.clear()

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
        finished = n.web_done or (n.task_type == TaskType.Download and n.is_finish())
        if n.is_paused and not finished:
            return "paused"
        if self.kind == "listen":
            return "active" if n.listener_cursor is not None else "waiting"
        if finished:
            if n.scan_error or n.failed_download_task or n.failed_forward_task:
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
            if state == "failure" and self.request and self.kind == "download":
                result.append("retry")
            return result
        if self.kind == "listen" and self.node.listener_cursor is None:
            return []
        actions = ["resume" if state == "paused" else "pause"]
        if self.source == "web":
            actions.append("stop")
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
            missingAlbumIds=n.missing_album_ids,
            filter=self.expression,
            range=self.scope if self.kind == "download" else None,
            version=self.version,
            kind=self.kind,
            state=state,
            actions=self.actions(state),
            error=failure or self.notice or ("stats_unavailable" if self.incomplete_stats else None),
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
            failed=n.failed_download_task + n.failed_forward_task,
            cursor=n.listener_cursor,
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
        self.scan = history
        try:
            self.ledger = TaskHistory(app, client, jobs=self.jobs)
        except Exception as exc:
            logger.warning("History disabled ({})", type(exc).__name__)
            self.ledger = None
        self.closing = False

    def attach(self, node, source, request=None):
        if node.web_job:
            return node.web_job
        job = Job(
            node, source, request, transfers=getattr(self.app, "web_transfers", None)
        )
        node.archive = (request or {}).get("archive") or archive_spec(self.app)
        job.ledger = self.ledger
        self.jobs[job.id] = job
        if len(self.jobs) > 300:
            for old in list(self.jobs.values()):
                if not old.pending and "remove" in old.actions(old.state):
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
        records, keys = self.downloads.restore(MAX_WEB_TASKS - len(self._active()))
        recovered = {}
        for pending in records:
            job = self._launch(pending.spec, restored=pending)
            recovered[pending.token] = job
        for key, token, fingerprint in keys:
            if token in recovered:
                job = recovered[token]
                self.requests[key] = (fingerprint or job.fingerprint, job.id)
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
            if node.missing_album_ids and not node.is_stop_transmission:
                # Waiting is deliberate. Say so instead of looking idle.
                job.notice = "album_pending"
        except asyncio.CancelledError:
            if node.listener_pending and not node.is_stop_transmission:
                self.listeners.block(node)
            raise
        except Exception as exc:
            if node.is_stop_transmission:
                return
            code = user_problem(exc)
            if not node.listener_pending and code != "send_unknown":
                if self.closing or not self.app.is_running:
                    return
                if isinstance(exc, OSError) or code in TRANSIENT | {"source_changed"}:
                    job.notice = "listener_retry"
                    return
            job.error = code
            self.listeners.block(node)

    async def _source(self, peer: str | int, *, topic_source: int | None = None) -> Chat:
        options = {"topic_source": topic_source} if topic_source is not None else {}
        src = await self.client.configured_chat(peer, "source", **options)
        if (
            not operator_can_access(src.id, self.client.me.id, self.client.me.id)
            or src.is_bot
        ):
            raise ValueError("invalid_delivery_peer")
        return src

    async def _resolve_name(self, job: Job, lookup: asyncio.Future) -> None:
        """Discard late job results on stop. The client's normal peer binding still applies."""
        try:
            result = await self._source(job.node.chat_id)
        except asyncio.CancelledError:
            if not lookup.done():
                lookup.set_result(None)
            raise
        except Exception as exc:
            if lookup.done():
                return
            result = WebError(user_problem(exc))
            job.source_lookup = None
        if not lookup.done():
            lookup.set_result(result)

    async def _lookup_name(self, job: Job, *, producer: bool = False) -> Chat:
        """All control requests wait on the same interruptible result, including the first."""
        lookup = job.source_lookup
        if lookup is None:
            lookup = job.source_lookup = asyncio.get_running_loop().create_future()
            if producer:
                await self._resolve_name(job, lookup)
            else:
                self._run(self._resolve_name(job, lookup))
        src = await asyncio.shield(lookup)
        if src is None:
            raise WebError("task_changed", 409)
        if isinstance(src, WebError):
            raise src
        return src

    def _replace_job(self, job, replacement):
        for key, (fp, jid) in self.requests.items():
            if jid == job.id:
                self.requests[key] = (fp, replacement.id)
        job.finished.close()
        self.jobs.pop(job.id, None)

    def _join_unstarted(self, job: Job, *, resume: bool = False) -> Job | None:
        # Numeric requests already identify the route while their lookup is pending.
        if job.node.source_id is None and isinstance(job.request["peer"], str):
            return None
        other = self._matching_job(job.fingerprint, job.resolved or job.fingerprint, exclude=job)
        if not other or (job.pending is None) != (other.pending is None):
            return None
        # A late lookup can retire a paused alias while its transfer runs.
        # If both are paused, keep both controls until an explicit resume.
        if not resume and job.node.is_paused and other.state not in ("waiting", "active"):
            return None
        # Either row may receive the resume. Retire only a resolved name
        # without a message pin, never the producer holding the transfer.
        if resume and not job.unstarted_name:
            if other.node.source_id is None or other.state != "paused":
                return None
            job, other = other, job
        if not job.unstarted_name:
            return None
        if resume and other.state in TERMINAL:
            raise WebError("task_changed", 409)
        wake = resume and other.state == "paused"
        if job.pending:
            self.downloads.join_unstarted(job.pending, other.pending, resume=wake)
            job.pending = None
        self._replace_job(job, other)
        # Only callers already holding the retired job can see this receipt.
        job.merged_into = other.id
        if resume:
            # Let a producer waiting at wait_resume() exit without enqueuing.
            job.node.stop_transmission()
        if wake:
            other.set_paused(False)
            other.version += 1
        return other

    async def _produce(self, job, src=None):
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
            if src is None:
                if job.unstarted_name:
                    src = await self._lookup_name(job, producer=True)
                    job.source_lookup = None
                else:
                    src = await self._source(n.chat_id)
            if stopped():
                return
            n.source_id = src.id
            if job.single_download:
                if job.pending and job.pending.resolved_peer not in (None, src.id):
                    job.pending.block("recovery_changed")
                job.resolved = task_fingerprint(dict(spec, peer=src.id))
                job.source_ready.set()
                if isinstance(spec["peer"], str) and self._join_unstarted(job):
                    return
            n.has_protected_content = src.has_protected_content
            job.channel = src.title or src.username or str(src.id)
            await n.wait_resume()
            if stopped():
                return
            if job.kind == "download":
                if job.scope == "channel":
                    rule = ChatDownloadConfig()
                    rule.download_filter = job.expression
                    await self.scan(self.client, rule, n, source=src)
                    return
                if job.recovered and job.expression:
                    self._filter(job.expression)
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
                job.message_verified = True
                begin_history(n, src, job.expression, "one")
                verified = message
                await prepare_topic(self.client, self.app, n, message)
                if stopped():
                    return
                if isinstance(message, UserMessage):
                    await resolve_caption(self.client, self.app, n, message, job.expression)
                    if stopped():
                        return
                if not single_allowed(self.app, n, message, job.expression):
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
            history = self.client.history(
                src.id, cursor=n.start_offset_id, end=n.end_offset_id
            )
            manual = ManualHistory(history)
            async for rows in batches(manual):
                await n.wait_resume()
                if n.is_stop_transmission:
                    return
                if any(
                    not n.start_offset_id <= row.id <= n.end_offset_id for row in rows
                ):
                    raise ValueError("out_of_range")
                await forward_batch(self.client, self.app, n, rows, manual=manual)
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
                    if (set(body) != {"key", "kind", "peer", "confirm", "range"}
                            or body["confirm"] is not True):
                        raise WebError("confirmation_required")
                    return dict(kind=kind, peer=peer(body["peer"]), msg=0, end=0, range="channel")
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
        if body.get("kind") != "download" and {"filter", "range", "archive"} & body.keys():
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
        return digest(body["key"]), spec

    def _known(self, key):
        known = self.requests.get(key)
        if not known and (row := self.downloads.token_for(key)) is not None:
            token, fingerprint = row
            for job in self.jobs.values():
                if job.pending and job.pending.token == token:
                    known = (fingerprint or job.fingerprint, job.id)
                    break
            else:
                raise WebError("task_changed", 409)
        return known

    def _create(self, body, *, retry_result=False):
        return self._admit(*self._request(body), retry_result=retry_result)

    def _matching_job(self, fingerprint, resolved, *, exclude=None):
        return next(
            (
                j for j in self.jobs.values()
                if j is not exclude and j.matches(fingerprint, resolved)
                and (j.pending or j.state not in TERMINAL)
            ),
            None,
        )

    def _candidates(self, spec):
        return [
            job
            for job in self.jobs.values()
            if job.request
            and (job.pending or job.state not in TERMINAL)
            and dict(job.request, peer=spec["peer"]) == spec
        ]

    async def _prepare(self, body):
        """Resolve potential aliases before synchronous, account-scoped admission."""
        if isinstance(body, dict) and "topicSource" in body:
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
            return key, dict(spec, peer=src.id), src
        key, spec = self._request(body)
        if spec["kind"] != "download" or spec.get("range") == "channel":
            return key, spec, None
        fingerprint = task_fingerprint(spec)
        candidates = self._candidates(spec)
        if (
            not candidates
            or any(j.matches(fingerprint, fingerprint) for j in candidates)
            or self._known(key)
        ):
            return key, spec, None

        # If another request is resolving a name, share its result without
        # waiting for a transfer or waking a paused producer.
        for job in candidates:
            if (
                not job.resolved and isinstance(job.request["peer"], str)
                and job.state in ("active", "waiting")
            ):
                await job.source_ready.wait()
        src = None
        if isinstance(spec["peer"], str):
            # A new username may refer to an existing numeric task. Resolve it
            # once, only on a possible collision. Never infer it from a label
            # or a previous task's cached username.
            self._require_running()
            try:
                src = await self._source(spec["peer"])
            except Exception as exc:
                raise WebError(user_problem(exc)) from None
        return key, spec, src

    def _require_running(self):
        if self.closing or not self.app.is_running or self.client.me.id != self.downloads.owner:
            raise WebError("not_ready", 503)

    def _admit(self, key, spec, src=None, *, retry_result=False):
        # Recheck ownership, keys, candidates and capacity after any lookup.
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
        route = task_fingerprint(dict(spec, peer=src.id)) if src else fingerprint
        job = self._matching_job(fingerprint, route)
        if job is None and not retry_result:
            job = next(
                (j for j in self.jobs.values()
                 if j.fingerprint == fingerprint and time.time() - j.created < 5),
                None,
            )
        if job is None:
            if len(self._active()) >= MAX_WEB_TASKS:
                raise WebError("queue_full", 429)
            job = self._launch(spec, key=key, src=src)
        elif retry_result and job.state in ("failure", "stopped"):
            raise WebError("task_changed", 409)
        elif job.pending:
            alias = fingerprint if fingerprint != job.fingerprint else None
            self.downloads.add_key(job.pending.token, key, alias)
        self.requests[key] = (fingerprint, job.id)
        if len(self.requests) > 1024:
            self.requests.popitem(last=False)
        return {"id": job.id}

    def _launch(self, spec, *, key=None, restored=None, retry=None, src=None):
        tries = retry.tries + 1 if retry else 0
        pending = restored
        if spec["kind"] == "download" and spec.get("range") != "channel" and not restored:
            keys = (
                [(k, fp) for k, (fp, jid) in self.requests.items() if jid == retry.id]
                if retry
                else ([(key, None)] if key is not None else [])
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
        resolved_peer = src.id if src else getattr(pending, "resolved_peer", None)
        if resolved_peer is not None:
            job.resolved = task_fingerprint(dict(spec, peer=resolved_peer))
        if pending:
            job.message_verified = pending.source is not None
            if pending.blocked:
                job.error = pending.blocked
                return job
            node.pause(pending.paused)
        job.runner = self._run(self._produce(job, src))
        job.runner.add_done_callback(lambda _: job.source_ready.set())
        return job

    def _control_job(self, data: dict) -> Job:
        job = self.jobs.get(str(data.get("id")))
        if not job:
            raise WebError("unknown_task", 404)
        view = job.snapshot()
        if (
            type(data.get("version")) is not int
            or data.get("version") != view["version"]
            or data.get("action") not in view["actions"]
        ):
            raise WebError("task_changed", 409)
        return job

    async def _prepare_resume(self, data: dict) -> str | None:
        """Return the surviving ID if the producer merged this request while we waited."""
        job = self.jobs.get(str(data.get("id")))
        if not job or not job.unstarted_name or job.node.source_id is not None:
            return None
        self._control_job(data)
        versions = {
            other.id: other.snapshot()["version"]
            for other in self._candidates(job.request) if other is not job
        }
        if not versions:
            return None
        try:
            src = await self._lookup_name(job)
        except WebError:
            raise
        except Exception as exc:
            raise WebError(user_problem(exc)) from None
        self._require_running()
        if job.merged_into is not None:
            # The merge has committed. Acknowledge it without applying another
            # resume, which could undo a newer pause on the surviving job.
            survivor = self.jobs.get(job.merged_into)
            if not survivor or survivor.state not in ("waiting", "active", "done"):
                raise WebError("task_changed", 409)
            return survivor.id
        self._control_job(data)
        route = task_fingerprint(dict(job.request, peer=src.id))
        other = self._matching_job(job.fingerprint, route, exclude=job)
        # A pause made while we resolved the name supersedes this resume.
        if other and other.state == "paused" and versions.get(other.id) != other.version:
            raise WebError("task_changed", 409)
        job.node.source_id = src.id
        job.resolved = route
        return None

    def control(self, data):
        action = data.get("action")
        if action in ("pause_downloads", "resume_downloads"):
            self.downloads.set_pause(
                action == "pause_downloads",
                (row for job in self.jobs.values() for row in job.pause_snapshot()),
            )
            set_download_state(
                DownloadState.StopDownload
                if action == "pause_downloads"
                else DownloadState.Downloading
            )
            return {"ok": True}
        job = self._control_job(data)
        node = job.node
        if action == "remove":
            job.forget_download()
            job.finished.close()
            self.jobs.pop(job.id)
            if job.kind == "download":
                for key, (_, jid) in list(self.requests.items()):
                    if jid == job.id:
                        del self.requests[key]
        elif action == "retry":
            if self._matching_job(job.fingerprint, job.resolved or job.fingerprint, exclude=job):
                raise WebError("task_changed", 409)
            if len(self._active()) >= MAX_WEB_TASKS:
                raise WebError("queue_full", 429)
            replacement = self._launch(job.request, retry=job)
            self._replace_job(job, replacement)
            return {"id": replacement.id}
        elif action == "stop":
            if job.kind == "listen" and node.listener_cursor is not None:
                self.listeners.remove(node)
                job.error = None
            else:
                job.forget_download()
                node.stop_transmission()
                # Release history retries and shared resumes without cancelling the SDK read.
                job.source_ready.set()
                if job.source_lookup is not None and not job.source_lookup.done():
                    job.source_lookup.set_result(None)
            job.error = None
        elif job.kind == "listen" and job.source == "web":
            self.listeners.pause(node, action == "pause")
        else:
            if action == "resume" and job.single_download:
                joined = self._join_unstarted(job, resume=True)
                if joined:
                    return {"ok": True, "id": joined.id}
            queue = getattr(self.app, "web_transfers", None)
            if action == "pause" and queue and not queue.can_pause(node):
                raise WebError("queue_full", 409)
            if job.pending:
                self.downloads.set_pause(
                    action == "pause", job.pause_snapshot(), token=job.pending.token
                )
            job.set_paused(action == "pause")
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
            if data.get("action") == "resume":
                merged = await self._prepare_resume(data)
                if merged is not None:
                    return {"ok": True, "id": merged}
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
