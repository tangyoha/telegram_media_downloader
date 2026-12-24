"""One foreground download, round-robin between ready TaskNodes.

All mutations run on the application loop. A turn spans a whole file, including
SDK retries. An acknowledged pause or a Bot FloodWait can park it mid-transfer.
"""

import asyncio
import os
from collections import deque
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import Context, ContextVar
from functools import partial

from loguru import logger

from module.app import TaskNode
from module.download_stat import DownloadState, get_download_state, watch_download_state
from module.pyrogram_extension import report_bot_status


_current = ContextVar("tmd_file_turn", default=None)


class _File:
    def __init__(self, node, start, *, reply=False):
        self.node = node
        self.start = start
        loop = asyncio.get_running_loop()
        self.accepted = loop.create_future()
        self.result = loop.create_future() if reply else None
        self.task = None
        self.gate = asyncio.Event()
        self.blocked = frozenset()

    def discard(self):
        if not self.accepted.done():
            self.accepted.set_result(False)
        if self.result is not None and not self.result.done():
            self.result.set_result(None)


def current_gate():
    active = _current.get()
    return active[1].gate if active else None


async def wait_for_transfer(node: TaskNode) -> None:
    active = _current.get()
    if active and active[1].node is node:
        queue, work = active
        while not work.gate.is_set() and not node.is_stop_transmission:
            await queue.park(work)
    else:
        await node.wait_resume()


async def wait_for_bot_limit(node: TaskNode, seconds: float) -> None:
    """Keep the Bot's cooldown even if the triggering file is stopped."""
    active = _current.get()
    if not active or active[1].node is not node:
        await node.wait_retry(seconds)
        return
    queue, work = active
    queue.defer_bot(node.client, seconds)
    work.gate.clear()
    await wait_for_transfer(node)


@contextmanager
def bot_download(node: TaskNode):
    """Reserve the Bot until its metadata request or file transfer returns."""
    active = _current.get()
    if not active or active[1].node is not node:
        yield
        return
    queue, _ = active
    key = id(node.client)
    queue._bot_downloads[key] = node
    try:
        yield
    finally:
        del queue._bot_downloads[key]
        queue._changed.set()


class WebTransfers:
    """Shared by config, Bot and Web. Slots bound per-task read-ahead only."""

    def __init__(self, slots, consume, capacity=100, *, running=lambda: True):
        self.slots = max(1, slots)
        self.consume = consume
        self.capacity = capacity
        self.running = running
        self.closed = False
        self._waiting = {}  # insertion order, at most one blocked put per producer
        self._pending = {}  # node -> FIFO of admitted files
        self._count = 0
        self._ready = {}  # ordered set; exclude the current owner until it finishes
        self._active = {}  # foreground plus parked files, one per node
        self._owner = None
        self._changed = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._outputs = set()
        self._released = asyncio.Event()
        self._bot_limits: dict[int, asyncio.TimerHandle] = {}
        self._bot_downloads: dict[int, TaskNode] = {}
        self._progress_edits: set[asyncio.Task[bool]] = set()

    def report_progress(self, node: TaskNode) -> None:
        """Keep ordinary Bot edits outside the file turn and its context."""
        if (
            self.closed or not node.bot or not node.reply_message_id
            or node.reply_lock.locked()
        ):
            return
        task = asyncio.create_task(report_bot_status(node.bot, node), context=Context())
        self._progress_edits.add(task)
        task.add_done_callback(self._progress_edits.discard, context=Context())

    def defer_bot(self, client: object, seconds: float) -> None:
        """Block this Bot transport only. User-session links use a different client."""
        key = id(client)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        previous = self._bot_limits.get(key)
        if previous:
            deadline = max(deadline, previous.when())
            previous.cancel()

        def release() -> None:
            self._bot_limits.pop(key, None)
            self._changed.set()

        # A long cooldown must not retain the stopped file and request context.
        self._bot_limits[key] = loop.call_at(deadline, release, context=Context())

    async def join(self):
        while self._waiting or self._count or self._active:
            await self._idle.wait()

    def _schedule(self, node):
        if node.is_paused or node.is_stop_transmission or node is self._owner:
            self._ready.pop(node, None)
        elif node in self._active or node in self._pending:
            self._ready[node] = None
        else:
            self._ready.pop(node, None)

    def _admit(self):
        # Older eligible producers get first refusal on newly available space.
        for work in list(self._waiting):
            node = work.node
            if self.closed or node.is_stop_transmission or work.accepted.cancelled():
                del self._waiting[work]
                work.discard()
            elif (
                self._count < self.capacity
                and not node.is_paused
                and len(self._pending.get(node, ())) < self.slots
            ):
                del self._waiting[work]
                self._pending.setdefault(node, deque()).append(work)
                self._count += 1
                self._schedule(node)
                work.accepted.set_result(True)
        if not (self._waiting or self._count or self._active):
            self._idle.set()
        self._changed.set()

    async def _enqueue(self, work):
        if self.closed or not self.running() or work.node.is_stop_transmission:
            return False
        work.node.on_pause = self.wake
        self._idle.clear()
        self._waiting[work] = None
        self._admit()
        try:
            return await work.accepted
        except asyncio.CancelledError:
            await self._withdraw(work)
            raise

    async def put(self, item):
        message, node = item
        return await self._enqueue(_File(node, partial(self.consume, message, node)))

    async def submit(self, node, start):
        """Return the local receipt to the producer. Sending uses no turn."""
        work = _File(node, start, reply=True)
        if not await self._enqueue(work):
            return None
        try:
            return await work.result
        except asyncio.CancelledError:
            await self._withdraw(work)
            raise

    async def _withdraw(self, work):
        node = work.node
        if work.task is not None:
            if not work.task.done():
                work.task.cancel()
            await asyncio.gather(work.task, return_exceptions=True)
            if work.result is not None and work.result.done() and not work.result.cancelled():
                work.result.exception()  # The producer was cancelled at admission.
            return
        self._waiting.pop(work, None)
        if work in self._pending.get(node, ()):
            self._pending[node].remove(work)
            self._count -= 1
            if not self._pending[node]:
                del self._pending[node]
        work.discard()
        self._schedule(node)
        self._admit()

    def owns_turn(self, node):
        """A resumed file may have progress but still be waiting its turn."""
        return self._owner is node

    def can_pause(self, node):
        """Keep space for at least one other runnable source."""
        return (
            sum(len(q) for n, q in self._pending.items() if n is node or n.is_paused)
            < self.capacity
            and sum(
                n is node or n.is_paused or bool(work.blocked & self._outputs)
                for n, work in self._active.items()
            ) < self.capacity
        )

    def wake(self, node=None):
        if node is not None:
            # An uploader can be paused while waiting for the same output.
            self._released.set()
            work = self._active.get(node)
            if node.is_stop_transmission:
                for pending in self._pending.pop(node, ()):
                    self._count -= 1
                    pending.discard()
                if work:
                    work.gate.set()
                # Let Pyrogram drain its request and any internal FloodWait.
                # Other clients can run, but this Bot stays reserved until return.
                if self._owner is node and self._bot_downloads.get(id(node.client)) is node:
                    self._owner = None
            elif node.is_paused and work:
                # The SDK may still be draining. Do not release the owner yet.
                work.gate.clear()
            self._schedule(node)
        self._admit()

    async def park(self, work):
        """Yield at a safe boundary, including a paused Bot progress callback."""
        if self.closed or not self.running():
            raise asyncio.CancelledError
        work.gate.clear()
        if self._owner is work.node:
            self._owner = None
        self._schedule(work.node)
        self._changed.set()
        await work.gate.wait()
        if self.closed or not self.running():
            raise asyncio.CancelledError

    def _dispatch(self):
        if (
            self._owner is not None
            or not self.running()
            or get_download_state() == DownloadState.StopDownload
        ):
            return
        for node in tuple(self._ready):
            key = id(node.client)
            if key in self._bot_limits or self._bot_downloads.get(key, node) is not node:
                continue
            work = self._active.get(node)
            if work and work.blocked & self._outputs:
                continue
            if not work and len(self._active) >= self.capacity:
                continue
            del self._ready[node]
            self._owner = node
            if not work:
                work = self._pending[node].popleft()
                self._count -= 1
                if not self._pending[node]:
                    del self._pending[node]
                self._active[node] = work
                work.task = asyncio.create_task(self._execute(work))
                work.task.add_done_callback(partial(self._done, work))
                self._admit()
            work.gate.set()
            return

    async def _execute(self, work):
        token = _current.set((self, work))
        try:
            await wait_for_transfer(work.node)
            if not self.closed and self.running() and not work.node.is_stop_transmission:
                return await work.start()
        finally:
            _current.reset(token)

    def _done(self, work, task):
        # A task can be cancelled before its coroutine ever executes.
        del self._active[work.node]
        if self._owner is work.node:
            self._owner = None
        self._schedule(work.node)
        self._admit()
        result = work.result
        if task.cancelled():
            if self.closed or work.node.is_stop_transmission:
                work.discard()
            elif result is not None and not result.done():
                result.cancel()
        elif task.exception() is not None:
            if result is not None and not result.done():
                result.set_exception(task.exception())
            else:
                logger.error("Download consumer failed ({})", type(task.exception()).__name__)
        elif result is not None and not result.done():
            result.set_result(task.result())

    def close(self):
        """Stop dispatch before draining the engine. Its callers are cancelled last."""
        self.closed = True
        for edit in self._progress_edits:
            edit.cancel()
        for handle in self._bot_limits.values():
            handle.cancel()
        self._bot_limits.clear()
        for queue in self._pending.values():
            for work in queue:
                work.discard()
        self._pending.clear()
        self._count = 0
        self._ready.clear()
        for node, work in self._active.items():
            if node is not self._owner:
                work.gate.set()
        self._released.set()
        self._admit()

    async def run(self):
        try:
            with watch_download_state(self._changed.set):
                while True:
                    self._changed.clear()
                    if not self.closed:
                        self._dispatch()
                    await self._changed.wait()
        finally:
            self.close()
            tasks = [w.task for w in self._active.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, *self._progress_edits, return_exceptions=True)

    @asynccontextmanager
    async def reserve(self, node, paths):
        """Serialize cleanup and downloads of the same output, never an album scan."""
        keys = {os.path.normcase(os.path.abspath(p)) for p in paths}
        active = _current.get()
        node.on_pause = self.wake
        while self._outputs & keys or node.is_paused:
            if self.closed or node.is_stop_transmission or not self.running():
                break
            if active and active[0] is self and active[1].node is node:
                # Wait for the output without blocking other downloads.
                work = active[1]
                work.blocked = keys
                work.gate.clear()
                await wait_for_transfer(node)
                work.blocked = frozenset()
            else:
                self._released.clear()
                # Pause, resume, stop, path release and close all signal this
                # event. Waiting on node.wait_resume() would miss close.
                await self._released.wait()
        if self.closed or not self.running():
            raise asyncio.CancelledError
        if node.is_stop_transmission:
            yield
            return
        self._outputs.update(keys)
        try:
            yield
        finally:
            self._outputs.difference_update(keys)
            self._released.set()
            self._changed.set()


def reserve_outputs(app, node, paths):
    queue = getattr(app, "web_transfers", None)
    if paths and queue is not None and getattr(app, "after_upload_telegram_delete", False) is True:
        return queue.reserve(node, paths)
    return nullcontext()
