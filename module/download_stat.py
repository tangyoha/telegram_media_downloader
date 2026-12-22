"""Publish a consistent snapshot of each message's latest download attempt."""

import asyncio
import time
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
from itertools import count
from threading import Lock

import module.pyrogram_compat  # noqa: F401
from pyrogram import Client

from module.app import TaskNode


class DownloadState(Enum):
    """Download state"""

    Downloading = 1
    StopDownload = 2


_lock = Lock()
monotonic = time.monotonic
_download_result: dict = {}
# One global bound, not one allocation per channel or task.
MAX_COMPLETED = 512
_completed = OrderedDict()
_download_state = DownloadState.Downloading
_state_listeners = set()
_generations = count(1)
_bot_attempt = ContextVar("bot_download", default=None)
_COMPLETE = ("completed", "verified_skip")
_IDLE_SECONDS = 3


@dataclass
class DownloadProgress:
    """The generation also distinguishes overlapping retries of the same media."""

    chat_id: int | str
    message_id: int
    task_id: int
    file_name: str = ""
    total_size: int = 0
    media_id: str | None = None
    generation: int = field(default_factory=lambda: next(_generations))
    status: str = "pending"
    down_byte: int = 0
    reused_bytes: int | None = None
    sampled_at: float | None = None
    sampled_bytes: int = 0
    rate: int = 0

    def sample(self, current, now):
        # IPC progress is cumulative. The first event may contain a large
        # verified prefix. Only the receipt identifies how much was reused.
        if self.sampled_at is None:
            self.rate = 0
        elif now - self.sampled_at < 1:
            return
        else:
            self.rate = int((current - self.sampled_bytes) / (now - self.sampled_at))
        self.sampled_at = now
        self.sampled_bytes = current

    def speed(self, now):
        if (
            self.status == "downloading"
            and self.sampled_at is not None
            and now - self.sampled_at <= _IDLE_SECONDS
        ):
            return self.rate
        return 0

    def finish(self, status, reused_bytes=None):
        """Publish once. A late receipt must never supersede a newer attempt."""
        with _lock:
            if self.status not in ("pending", "downloading"):
                return
            self.status = status
            if status in _COMPLETE:
                self.down_byte = self.total_size
                self.reused_bytes = reused_bytes
            key = (self.chat_id, self.message_id)
            if _download_result.get(self.chat_id, {}).get(self.message_id) is not self:
                return
            _completed[key] = self.generation
            _completed.move_to_end(key)
            while len(_completed) > MAX_COMPLETED:
                (chat, mid), generation = _completed.popitem(last=False)
                messages = _download_result.get(chat)
                row = messages.get(mid) if messages else None
                if row is not None and row.generation == generation:
                    del messages[mid]
                    if not messages:
                        del _download_result[chat]

    def snapshot(self, now):
        complete = self.status in _COMPLETE
        return {
            "task_id": self.task_id,
            "generation": self.generation,
            "media_id": self.media_id,
            "file_name": self.file_name,
            "total_size": self.total_size,
            "down_byte": self.down_byte,
            "status": self.status,
            "complete": complete,
            "verified_bytes": self.total_size if complete else None,
            "download_speed": self.speed(now),
            "reused_bytes": self.reused_bytes,
            "new_bytes": None
            if self.reused_bytes is None
            else self.total_size - self.reused_bytes,
        }


def begin_download(node, message_id, file_name, total_size, media_id):
    """Reserve the row before entering the SDK, even if progress is dropped."""
    with _lock:
        attempt = DownloadProgress(
            node.chat_id, message_id, node.task_id, file_name, total_size, media_id
        )
        _completed.pop((node.chat_id, message_id), None)
        _download_result.setdefault(node.chat_id, {})[message_id] = attempt
    if node.web_job:
        node.web_job.track(message_id, attempt)
    return attempt


@contextmanager
def bot_progress(node, message_id):
    """Keep Pyrogram's callback signature and bind progress to its own task."""
    attempt = DownloadProgress(node.chat_id, message_id, node.task_id)
    if node.web_job:
        node.web_job.track(message_id, attempt)
    token = _bot_attempt.set(attempt)
    try:
        yield attempt
    except asyncio.CancelledError:
        attempt.finish("cancelled")
        raise
    except Exception:
        attempt.finish("failed")
        raise
    finally:
        # A filtered attachment may never reserve a global row. Retire its
        # pending Web attempt as well, without overriding any real receipt.
        attempt.finish("skipped")
        _bot_attempt.reset(token)


def begin_bot_attachment(node, message_id, file_name, size, started):
    """Reserve a row only after filtering, even if Pyrogram emits no progress."""
    attempt = _bot_attempt.get()
    if attempt is None:
        raise RuntimeError("missing_bot_attempt")
    if size:
        record_download_progress(0, size, message_id, file_name, started, node, attempt)
    return attempt


def get_download_result(chat_id=None, *, active_task=None) -> dict:
    """Copy immutable fields under the lock. Format the snapshot after release."""
    with _lock:
        now = monotonic()
        chats = (
            _download_result.items()
            if chat_id is None
            else ((chat_id, _download_result.get(chat_id, {})),)
        )
        return {
            chat: {
                mid: row.snapshot(now)
                for mid, row in messages.items()
                if row.status != "pending"
                and (
                    active_task is None
                    or (row.task_id == active_task and row.status == "downloading")
                )
            }
            for chat, messages in chats
        }


def get_total_download_speed() -> int:
    """Sum current file progress rates, not cumulative network traffic."""
    with _lock:
        now = monotonic()
        return sum(
            row.speed(now)
            for messages in _download_result.values()
            for row in messages.values()
        )


def get_download_state() -> DownloadState:
    with _lock:
        return _download_state


@contextmanager
def watch_download_state(wake):
    """Wake each running scheduler on its own loop, regardless of the caller."""
    listener = (asyncio.get_running_loop(), wake)
    with _lock:
        _state_listeners.add(listener)
    try:
        yield
    finally:
        with _lock:
            _state_listeners.discard(listener)


def set_download_state(state: DownloadState):
    """Set the desired state even when a control request is replayed."""
    global _download_state
    with _lock:
        _download_state = state
        for loop, wake in _state_listeners:
            loop.call_soon_threadsafe(wake)


async def update_download_status(
    down_byte: int,
    total_size: int,
    message_id: int,
    file_name: str,
    start_time: float,
    node: TaskNode,
    client: Client,
):
    """Pause only Bot transfers. Rust handles pause in the SDK."""
    from module.web_transfers import wait_for_transfer

    await wait_for_transfer(node)
    if node.is_stop_transmission:
        client.stop_transmission()

    while get_download_state() == DownloadState.StopDownload:
        if node.is_stop_transmission:
            client.stop_transmission()
        await asyncio.sleep(1)
        await wait_for_transfer(node)

    record_download_progress(
        down_byte,
        total_size,
        message_id,
        file_name,
        start_time,
        node,
        _bot_attempt.get(),
    )


def record_download_progress(
    down_byte: int,
    total_size: int,
    message_id: int,
    file_name: str,
    start_time: float,
    node: TaskNode,
    attempt: DownloadProgress | None = None,
):
    """Accept only this generation's monotone progress, never a stale callback."""
    if not 0 <= down_byte <= total_size or not total_size:
        return
    with _lock:
        if attempt is not None and attempt.status not in ("pending", "downloading"):
            return
        messages = _download_result.setdefault(node.chat_id, {})
        current = messages.get(message_id)
        if attempt is None:
            # Standalone progress updates can never declare completion or
            # replace a finished row without starting a new attempt.
            if current and (
                current.media_id is not None or current.status != "downloading"
            ):
                return
            if not current or (
                current.task_id,
                current.file_name,
                current.total_size,
            ) != (node.task_id, file_name, total_size):
                current = DownloadProgress(
                    node.chat_id, message_id, node.task_id, file_name, total_size
                )
        else:
            if (
                current
                and current.generation > attempt.generation
                and not (
                    node.web_job and node.web_job.progress.get(message_id) is attempt
                )
            ):
                return
            current = attempt
        if (
            current.status not in ("pending", "downloading")
            or down_byte < current.down_byte
        ):
            return
        if not current.total_size:
            current.total_size, current.file_name = total_size, file_name
        if current.total_size != total_size:
            return
        if (
            message_id not in messages
            or messages[message_id].generation <= current.generation
        ):
            _completed.pop((node.chat_id, message_id), None)
            messages[message_id] = current
        current.status = "downloading"
        current.down_byte = down_byte
        current.sample(down_byte, monotonic())
