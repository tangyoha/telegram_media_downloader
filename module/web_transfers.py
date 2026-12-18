"""Bounded Web download admission on the application event loop.

The SDK releases its transfer slot on pause. A paused Python caller can then
wait without holding an admission slot. Re-admit it before starting new work.
"""

import asyncio
from contextvars import ContextVar


_gate = ContextVar("tmd_transfer_gate", default=None)


def current_gate():
    return _gate.get()


async def wait_for_transfer(node):
    gate = current_gate()
    while not node.is_stop_transmission:
        await node.wait_resume()
        if not gate or gate.is_set() or node.is_stop_transmission:
            return
        await gate.wait()


class WebTransfers:
    def __init__(self, slots, consume, capacity=100):
        self.slots = slots
        self.consume = consume
        self.capacity = capacity
        self.pending = []
        self.running = {}
        self.changed = asyncio.Event()
        self.space = asyncio.Event()
        self.closed = False

    async def put(self, item):
        _, node = item
        node.on_pause = self.wake
        while not self.closed and not node.is_stop_transmission:
            # Reserve space for unrelated work. A paused producer cannot
            # continue filling the queue.
            self.space.clear()
            if (
                not node.is_paused
                and len(self.pending) < self.capacity
                and sum(n is node for _, n in self.pending) < max(1, self.slots)
            ):
                self.pending.append(item)
                self.changed.set()
                return True
            await self.space.wait()
        return False

    def can_pause(self, node):
        """Leave room for a runnable source, including when several are paused."""

        def reserved(owner):
            return owner is node or owner.is_paused

        reserve = min(self.slots, self.capacity)
        return (
            sum(reserved(n) for _, n in self.pending) <= self.capacity - reserve
            and sum(reserved(n) for n, _ in self.running.values())
            <= self.capacity - reserve
        )

    def wake(self, node):
        # Pause takes effect synchronously even if pause/resume requests race.
        for owner, gate in self.running.values():
            if node is owner:
                if node.is_stop_transmission:
                    gate.set()
                elif node.is_paused:
                    gate.clear()
        self.changed.set()
        self.space.set()

    async def _consume(self, item, gate):
        token = _gate.set(gate)
        try:
            await wait_for_transfer(item[1])
            if not item[1].is_stop_transmission:
                await self.consume(*item)
        finally:
            _gate.reset(token)
            self.changed.set()

    async def run(self):
        try:
            while True:
                self.changed.clear()
                for task in list(self.running):
                    if task.done():
                        del self.running[task]
                        if not task.cancelled():
                            task.result()
                free = self.slots - sum(g.is_set() for _, g in self.running.values())
                for node, gate in self.running.values():
                    if free > 0 and not gate.is_set() and not node.is_paused:
                        gate.set()
                        free -= 1
                kept = []
                for item in self.pending:
                    _, node = item
                    if node.is_stop_transmission:
                        self.space.set()
                    elif (
                        not node.is_paused
                        and free > 0
                        and len(self.running) < self.capacity
                    ):
                        gate = asyncio.Event()
                        gate.set()
                        self.running[asyncio.create_task(self._consume(item, gate))] = (
                            node,
                            gate,
                        )
                        self.space.set()
                        free -= 1
                    else:
                        kept.append(item)
                self.pending = kept
                await self.changed.wait()
        finally:
            self.closed = True
            self.space.set()
            for task in self.running:
                task.cancel()
            await asyncio.gather(*self.running, return_exceptions=True)
            self.running.clear()
            self.pending.clear()
