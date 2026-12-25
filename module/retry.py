"""One configured task's ordered read window, including earlier retries."""

from __future__ import annotations

from collections import deque
from heapq import heappop, heappush
from typing import TYPE_CHECKING, AsyncIterator, Awaitable, Callable

from loguru import logger

from module.language import _t
from module.scan_state import AlbumKey, ScanState, Work
from module.topic_scope import album_key


if TYPE_CHECKING:
    from module.app import ChatDownloadConfig, TaskNode
    from module.user_client import RustUserClient
    from module.user_message import UserMessage


class RetryScan:
    """One pinned route and cursor, including retries before the history window."""

    def __init__(
        self, rule: ChatDownloadConfig, node: TaskNode, client: RustUserClient,
        *, captions: bool = False,
    ) -> None:
        self.node = node
        self.client = client
        self.source = node.source_id or node.chat_id
        self.page: dict[int, UserMessage] = {}
        # Bot and Web downloads end with their process and keep no scan record.
        self.state: ScanState | None = None
        if node.web_origin == "config" and not node.bot:
            self.state = ScanState.open(client, node, rule, captions=captions)
        self.cursor = rule.last_read_message_id
        self._at_end = self.cursor == rule.HISTORY_END or (
            node.end_offset_id and self.cursor > node.end_offset_id
        )
        self._checked_anonymous = False
        self._waiting: dict[AlbumKey, tuple[int, list[UserMessage]]] = {}
        self._deadlines: list[tuple[int, AlbumKey]] = []

    async def _lookup(self, requested: list[int]) -> list[UserMessage]:
        return await self.client.get_messages(self.source, requested, observe=self.state.observe)

    def _older(self) -> list[int]:
        """Owed rows before the cursor, and the known siblings their albums need."""
        members, end = self.state.members, self.node.end_offset_id
        ids = set(self.state.owed)
        if self.state.target:
            for key in {members[mid].key for mid in ids} - {None}:
                ids |= {m for m in self.state.required(key) if members[m].work is not Work.SENT}
        return sorted(mid for mid in ids if mid < self.cursor and (not end or mid <= end))

    async def rows(self) -> AsyncIterator[UserMessage]:
        """Older IDs are explicit reads. History alone admits new members."""
        node, state = self.node, self.state
        end = node.end_offset_id
        older = self._older() if state else []
        unseen = {
            m.mid for m in state.members.values()
            if m.work in (Work.READ, Work.OWED) and m.mid >= self.cursor and (not end or m.mid <= end)
        } if state else set()
        if older:
            logger.info("{}...", _t("Downloading files failed during last run"))
        for start in range(0, len(older), 128):
            requested = older[start : start + 128]
            found = await self._lookup(requested)
            node.pending_retry_ids |= state.owed.intersection(requested) - {row.id for row in found}
            # Expose all direct reads for snapshot checks before the first
            # row is evaluated, even if the page required several SDK reads.
            self.page = {row.id: row for row in found}
            try:
                for row in found:
                    yield row
            finally:
                self.page.clear()
        if self._at_end:
            node.history_exhausted = True
            return
        count = last = page_start = 0
        hold_from: int | None = None
        held: deque[UserMessage] = deque()

        def received(rows: list[UserMessage]) -> None:
            """Save the whole page first. Stopping mid-page must not forget the rest."""
            if any(row.id < self.cursor or (end and row.id > end) for row in rows):
                raise ValueError("source_changed")
            self.page = {row.id: row for row in (*held, *rows)}
            if state:
                state.observe(rows, Work.READ)
            # An album near the end may continue on the next page. Keep it and
            # the rows after it until that page arrives, or history ends.
            open_groups = {album_key(row) for row in rows[-10:] if row.media_group_id}
            nonlocal hold_from, page_start
            page_start = rows[0].id if rows else 0
            hold_from = next((row.id for row in rows if album_key(row) in open_groups), None)

        async for row in self.client.history(
            self.source, cursor=self.cursor, end=end, limit=node.limit,
            ascending=True, observe=received,
        ):
            if (
                row.id < self.cursor or row.id <= last or (end and row.id > end)
                or (node.limit and count >= node.limit)
            ):
                raise ValueError("source_changed")
            count += 1
            last = row.id
            unseen.discard(last)
            if last == page_start:
                while held:
                    yield held.popleft()
            if hold_from is not None and last >= hold_from:
                held.append(row)
            else:
                yield row
        while held:
            yield held.popleft()
        if node.limit and count >= node.limit:
            unseen = {mid for mid in unseen if mid <= last}
        else:
            node.history_exhausted = True
        node.pending_retry_ids.update(unseen)

    async def assemble(
        self, fragment: list[UserMessage], stopped: Callable[[], Awaitable[bool]]
    ) -> list[UserMessage] | None:
        """Join actual reads across gaps, retry pages and the history boundary."""
        # Once an expected member has been skipped, this scan cannot complete
        # its group. Keep the checkpoint and release the buffered messages.
        while self._deadlines and self._deadlines[0][0] < fragment[0].id:
            deadline, key = heappop(self._deadlines)
            if key in self._waiting and self._waiting[key][0] == deadline:
                del self._waiting[key]
        if not fragment[0].media_group_id:
            return fragment
        if self.state.anonymous and not self._checked_anonymous:
            # A rewound cursor can leave unnumbered groups in history. Use a
            # lookahead for identity only. Never add those rows to a batch.
            end = self.node.end_offset_id
            self._checked_anonymous = True
            later = sorted(
                mid for mid in self.state.anonymous - self.node.pending_retry_ids
                if mid > fragment[-1].id and (not end or mid <= end)
            )
            for start in range(0, len(later), 128):
                if await stopped():
                    return None
                await self._lookup(later[start : start + 128])
        _, waiting = self._waiting.pop(album_key(fragment[0]), (None, []))
        rows = waiting + fragment
        if len(rows) > 10:
            raise ValueError("invalid_album")
        return rows

    def defer(self, rows: list[UserMessage]) -> None:
        """Keep this message, and every album member already read, for a later attempt."""
        state, key = self.state, album_key(rows[0])
        ids = {row.id for row in rows}
        required = state.required(key) if rows[0].media_group_id else set()
        # A sibling seen only in an album lookup completes the group. It is not owed.
        state.promote(ids | {mid for mid in required if state.members[mid].work is Work.READ})
        # Hold messages only while a later read could complete the group.
        next_id = min(required - ids, default=None)
        end = self.node.end_offset_id
        if (
            next_id and next_id > rows[-1].id and (not end or next_id <= end)
            and not state.anonymous and not self.node.history_exhausted
        ):
            self._waiting[key] = (next_id, rows)
            heappush(self._deadlines, (next_id, key))
        self.node.pending_retry_ids |= state.owed & ids
