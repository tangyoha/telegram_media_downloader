"""In-process projection of real TaskNodes. Never infer completion from byte count."""

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path

from module.app import TaskNode, TaskType
from module.config_yaml import ConfigError
from module.download_stat import get_download_state, set_download_state, DownloadState
from utils.format import extract_info_from_link
from module.topic_scope import in_source
from module.user_client import user_problem, operator_can_access
from module.user_delivery import batches, forward_batch
from module.web_login import TRANSIENT, WebError
from module.web_listeners import WebListeners, check_endpoints
from module.web_settings import peer, integer


MIB = 1024**2
TYPES = {
    "download": TaskType.Download,
    "forward": TaskType.Forward,
    "listen": TaskType.ListenForward,
}
TERMINAL = {"done", "stopped", "failure"}


class Job:
    def __init__(self, node, source, request=None):
        self.node = node
        self.source = source
        self.request = request
        self.id = uuid.uuid4().hex
        self.created = time.time()
        self.version = 0
        self.tries = 0
        self.error = None
        self.notice = None
        self.channel = ""
        self.activity = None
        self.progress = {}
        self.finished = {}
        self.totals = [0, 0, 0]
        self.last_file = ""
        self.verified_skip = False
        self.runner = None
        self.last_state = None
        node.web_origin = source
        node.web_job = self

    def track(self, mid, attempt):
        if mid in self.finished:
            self.totals = [
                v - old for v, old in zip(self.totals, self.finished.pop(mid))
            ]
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
        if n.is_paused:
            return "paused"
        if self.kind == "listen":
            return "active" if n.listener_cursor is not None else "waiting"
        finished = n.web_done or (n.task_type == TaskType.Download and n.is_finish())
        if finished:
            if n.failed_download_task or n.failed_forward_task:
                return "failure"
            if (
                self.source == "web"
                and self.kind == "download"
                and not n.success_download_task
                and not self.verified_skip
                and not any(a.status == "verified_skip" for a in self.progress.values())
            ):
                return "failure"
            return "done"
        if (
            self.progress
            or self.finished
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

    def snapshot(self):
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
        for mid, item in list(self.progress.items()):
            row = item.snapshot(now)
            contribution = (
                row["total_size"],
                row["down_byte"],
                row["verified_bytes"] or 0,
            )
            total += contribution[0]
            done += contribution[1]
            verified += contribution[2]
            if row["status"] in ("pending", "downloading"):
                if state == "active":
                    rate += row["download_speed"]
                current = row["file_name"]
            else:
                self.last_file = row["file_name"]
                self.verified_skip |= row["status"] == "verified_skip"
                self.finished[mid] = contribution
                self.totals = [a + b for a, b in zip(self.totals, contribution)]
                self.progress.pop(mid)
        total, done, rate = total / MIB, done / MIB, rate / MIB
        if self.kind != "download":
            done = n.success_forward_task
            total = n.total_forward_task if state == "done" else 0
        failure = self.error
        if state == "failure" and not failure:
            failure = (
                "listener_blocked"
                if n.listener_blocked
                else ("download_skipped" if n.skip_download_task else "download_failed")
            )
        return dict(
            id=self.id,
            version=self.version,
            kind=self.kind,
            state=state,
            actions=self.actions(state),
            error=failure or self.notice,
            from_=self.source,
            peer=str(n.chat_id),
            channel=self.channel or str(n.chat_id),
            msg=n.start_offset_id
            or next(iter(self.progress), next(iter(self.finished), 0)),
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
            skipped=n.skip_download_task + n.skip_forward_task,
            verified=verified / MIB,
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
        self.closing = False

    def attach(self, node, source, request=None):
        if node.web_job:
            return node.web_job
        job = Job(node, source, request)
        self.jobs[job.id] = job
        if len(self.jobs) > 300:
            for old in list(self.jobs.values()):
                if "remove" in old.actions(old.state):
                    self.jobs.pop(old.id, None)
                    if len(self.jobs) <= 250:
                        break
        return job

    def _run(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    async def start(self):
        for node in self.listeners.restore():
            self.attach(node, "web")
        self._run(self._monitor())
        self._run(self._sample())

    async def close(self):
        self.closing = True
        tasks = list(self.background)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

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

    async def _produce(self, job):
        spec = job.request
        n = job.node
        try:
            n.source_topic_id = spec.get("topic")
            src = await self.client.configured_chat(n.chat_id, "source")
            if (
                not operator_can_access(src.id, self.client.me.id, self.client.me.id)
                or src.is_bot
            ):
                raise ValueError("invalid_delivery_peer")
            n.source_id = src.id
            n.has_protected_content = src.has_protected_content
            job.channel = src.title or src.username or str(src.id)
            await n.wait_resume()
            if n.is_stop_transmission:
                return
            if job.kind == "download":
                message = await self.client.get_messages(src.id, n.start_offset_id)
                if (
                    not message
                    or message.id != n.start_offset_id
                    or message.empty
                    or not in_source(n, message)
                ):
                    raise ValueError("message_unavailable")
                if n.is_stop_transmission:
                    return
                if not await self.enqueue(message, n):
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
            async for rows in batches(history):
                await n.wait_resume()
                if n.is_stop_transmission:
                    return
                if any(
                    not n.start_offset_id <= row.id <= n.end_offset_id for row in rows
                ):
                    raise ValueError("out_of_range")
                await forward_batch(self.client, self.app, n, rows)
            if n.total_forward_task == 0:
                raise ValueError("message_unavailable")
            n.web_done = True
        except Exception as exc:
            if not n.is_stop_transmission:
                job.error = user_problem(exc)

    @staticmethod
    def _spec(body):
        if (
            set(body)
            - {"key", "kind", "peer", "link", "msg", "end", "dest", "mode", "confirm"}
            or not isinstance(body.get("key"), str)
            or not re.fullmatch("[a-zA-Z0-9_-]{16,64}", body["key"])
        ):
            raise WebError("invalid_task")
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in TYPES:
            raise WebError("invalid_task")
        try:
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
                    msg=link.post_id,
                    end=link.post_id,
                )
                if link.topic_id is not None:
                    result["topic"] = link.topic_id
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

    def _create(self, body):
        spec = self._spec(body)
        key = body["key"]
        fingerprint = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).digest()
        if key in self.requests:
            previous, jid = self.requests[key]
            if previous != fingerprint:
                raise WebError("idempotency_conflict", 409)
            return {"id": jid}
        active = [
            j
            for j in self.jobs.values()
            if j.source == "web" and j.state not in TERMINAL
        ]
        job = next(
            (
                j
                for j in self.jobs.values()
                if j.request == spec and (j in active or time.time() - j.created < 5)
            ),
            None,
        )
        if job is None:
            if len(active) >= 32:
                raise WebError("queue_full", 429)
            job = self._launch(spec)
        self.requests[key] = (fingerprint, job.id)
        if len(self.requests) > 1024:
            self.requests.popitem(last=False)
        return {"id": job.id}

    def _launch(self, spec):
        node = TaskNode(
            chat_id=spec["peer"],
            from_user_id=self.client.me.id,
            upload_telegram_chat_id=spec.get("dest"),
            start_offset_id=spec["msg"],
            end_offset_id=spec["end"],
            task_type=TYPES[spec["kind"]],
        )
        job = self.attach(node, "web", spec)
        job.runner = self._run(self._produce(job))
        return job

    def control(self, data):
        action = data.get("action")
        if action in ("pause_downloads", "resume_downloads"):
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
            self.jobs.pop(job.id)
        elif action == "retry":
            active = [
                j
                for j in self.jobs.values()
                if j.source == "web" and j.state not in TERMINAL
            ]
            if any(j.request == job.request for j in active):
                raise WebError("task_changed", 409)
            if len(active) >= 32:
                raise WebError("queue_full", 429)
            replacement = self._launch(job.request)
            replacement.tries = job.tries + 1
            self.jobs.pop(job.id, None)
            return {"id": replacement.id}
        elif action == "stop":
            if job.kind == "listen" and node.listener_cursor is not None:
                self.listeners.remove(node)
                job.error = None
            else:
                node.stop_transmission()
            job.error = None
        elif job.kind == "listen" and job.source == "web":
            self.listeners.pause(node, action == "pause")
        else:
            queue = getattr(self.app, "web_transfers", None)
            if action == "pause" and queue and not queue.can_pause(node):
                raise WebError("queue_full", 409)
            node.pause(action == "pause")
        job.version += 1
        return {"ok": True}

    async def dispatch(self, op, data):
        if op == "create":
            return self._create(data)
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
            "samples": list(self.samples),
            "paused": get_download_state() == DownloadState.StopDownload,
        }
