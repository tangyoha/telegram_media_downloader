"""Web-owned persistent listeners share the verified account's delivery journal."""

import time

from module.album_journal import AlbumJournal
from module.app import ChatDownloadConfig, TaskNode, TaskType
from module.user_client import operator_can_access
from module.user_listeners import _closes_cycle
from module.user_delivery import DeliveryNotStarted, batches, forward_batch


async def check_endpoints(client, source, target):
    owner = client.me.id
    if (
        source.id == target.id
        or source.is_bot
        or target.is_bot
        or not all(operator_can_access(p, owner, owner) for p in (source.id, target.id))
    ):
        raise ValueError("invalid_delivery_peer")
    if source.has_protected_content:
        raise ValueError("content_protected")
    perms = await client.permissions(target.id)
    if not perms.get("present") or not (
        perms.get("post") or perms.get("text") or perms.get("media")
    ):
        raise ValueError("permission_denied")


class WebListeners:
    def __init__(self, client):
        self.client = client
        self.journal = client.journal
        self.owner = client.me.id
        if not self.journal or self.journal.account != self.owner:
            raise ValueError("account_mismatch")
        self.db = self.journal.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS web_listeners(
            owner INTEGER NOT NULL, source INTEGER NOT NULL, target INTEGER NOT NULL,
            cursor INTEGER NOT NULL CHECK(cursor>=0), mode TEXT NOT NULL,
            paused INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(owner,source,target))""")

    def key(self, node):
        return self.owner, node.source_id, node.upload_telegram_chat_id

    def graph(self):
        graph = {}
        for src, dst in self.db.execute(
            "SELECT source,target FROM web_listeners WHERE owner=?", (self.owner,)
        ):
            graph.setdefault(src, set()).add(dst)
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='listeners'"
        ).fetchone():
            for src, dst in self.db.execute("SELECT source,target FROM listeners"):
                graph.setdefault(src, set()).add(dst)
        return graph

    def register(self, node, cursor):
        _, source, target = self.key(node)
        if (
            type(cursor) is not int
            or not 0 <= cursor < 2**31
            or node.listener_mode not in ("forward", "copy")
            or not all(
                operator_can_access(n, self.owner, self.owner) for n in (source, target)
            )
        ):
            raise ValueError("invalid_listener")
        with self.journal.transaction():
            graph = self.graph()
            if _closes_cycle(graph, source, target):
                raise ValueError("listener_cycle")
            if target in graph.get(source, set()):
                raise ValueError("listener_exists")
            self.db.execute(
                "INSERT INTO web_listeners(owner,source,target,cursor,mode) VALUES(?,?,?,?,?)",
                (*self.key(node), cursor, node.listener_mode),
            )
        node.listener_cursor = cursor
        node.listener_albums = AlbumJournal(self.client, "web", self.key(node))

    def restore(self):
        graph = self.graph()
        for src, dst, cursor, mode, paused in self.db.execute(
            "SELECT source,target,cursor,mode,paused FROM web_listeners WHERE owner=?",
            (self.owner,),
        ):
            node = TaskNode(
                src,
                from_user_id=self.owner,
                upload_telegram_chat_id=dst,
                task_type=TaskType.ListenForward,
            )
            node.source_id = src
            node.web_origin = "web"
            node.listener_cursor = cursor
            node.listener_albums = AlbumJournal(self.client, "web", self.key(node))
            node.listener_mode = mode
            node.upload_user = self.client
            node.is_running = True
            node.listener_blocked = (
                _closes_cycle(graph, src, dst)
                or mode not in ("copy", "forward")
                or type(cursor) is not int
                or not 0 <= cursor < 2**31
                or paused not in (0, 1)
                or not all(
                    operator_can_access(n, self.owner, self.owner) for n in (src, dst)
                )
            )
            node.pause(bool(paused))
            yield node

    def mark_pending(self, node):
        """Fence an uncertain write before handing control to the SDK.

        A crash, cancellation or lost acknowledgement leaves this listener
        blocked. Commit the cursor and release the fence in one transaction.
        """
        if node.is_paused or node.is_stop_transmission:
            raise DeliveryNotStarted("cancelled")
        if node.listener_pending:
            return
        with self.journal.transaction():
            if (
                self.db.execute(
                    "UPDATE web_listeners SET paused=2 WHERE owner=? AND source=? AND target=? AND cursor=? AND paused=0",
                    (*self.key(node), node.listener_cursor),
                ).rowcount
                != 1
            ):
                raise ValueError("listener_changed")
        node.listener_pending = True

    def block(self, node):
        # A delivery with an unknown outcome must remain blocked on restart.
        node.listener_blocked = True
        self.pause(node, 2)

    def pause(self, node, value):
        if node.listener_blocked and value != 2:
            raise ValueError("listener_blocked")
        with self.journal.transaction():
            if (
                self.db.execute(
                    "UPDATE web_listeners SET paused=? WHERE owner=? AND source=? AND target=?",
                    (
                        2
                        if node.listener_pending or node.listener_blocked
                        else int(value),
                        *self.key(node),
                    ),
                ).rowcount
                != 1
            ):
                raise ValueError("listener_changed")
        node.pause(bool(value))

    def remove(self, node):
        with self.journal.transaction():
            node.listener_albums.discard_through(2**31)
            self.db.execute(
                "DELETE FROM web_listeners WHERE owner=? AND source=? AND target=?",
                self.key(node),
            )
        node.stop_transmission()

    def advance(self, node, mid):
        if type(mid) is not int or not node.listener_cursor < mid < 2**31:
            raise ValueError("invalid_listener_cursor")
        with self.journal.transaction():
            if (
                self.db.execute(
                    "UPDATE web_listeners SET cursor=?,paused=? WHERE owner=? AND source=? AND target=? AND cursor=?",
                    (mid, int(node.is_paused), *self.key(node), node.listener_cursor),
                ).rowcount
                != 1
            ):
                raise ValueError("listener_changed")
            node.listener_albums.discard_through(mid)
        node.listener_cursor = mid
        node.listener_pending = False

    async def poll(self, node, app):
        if (
            node.listener_blocked
            or node.listener_pending
            or node.is_paused
            or node.is_stop_transmission
            or node.listener_polling
        ):
            return
        node.listener_polling = True
        try:
            await self._read(node, app)
        finally:
            node.listener_polling = False
            if node.listener_pending and not node.is_stop_transmission:
                # mark_pending already set paused=2 on disk. Keep the same
                # invariant in memory even for direct callers and cancellation.
                node.listener_blocked = True
                node.pause(True)

    async def _read(self, node, app):
        if node.listener_cursor == ChatDownloadConfig.HISTORY_END - 1:
            return
        source = await self.client.get_chat(node.source_id)
        target = await self.client.get_chat(node.upload_telegram_chat_id)
        await check_endpoints(self.client, source, target)
        count = 0
        stream = self.client.history(node.source_id, cursor=node.listener_cursor + 1)
        node.before_delivery = self.mark_pending
        tail = None

        def observe_tail(items):
            nonlocal tail
            tail = items
            if not node.is_stop_transmission:
                node.listener_albums.remember(items[0].media_group_id, (m.id for m in items))
            # Only an album at the live end of history might still be forming.
            # A non-album between members is a boundary, never a reason to
            # delay all subsequent history. Do not rely on local wall time.
            key = (items[0].media_group_id, tuple(m.id for m in items))
            now = time.monotonic()
            if not node.listener_album or node.listener_album[0] != key:
                node.listener_album = (key, now)

        async for group in batches(stream, on_album_tail=observe_tail, listener=node):
            if tail is group and time.monotonic() - node.listener_album[1] < 10:
                return
            node.listener_album = None
            if node.is_paused or node.is_stop_transmission or not app.is_running:
                return
            try:
                await forward_batch(self.client, app, node, group)
            except DeliveryNotStarted:
                # No write was attempted. Leave this batch pending for restart.
                return
            except ValueError as exc:
                if exc.args == ("album_pending",):
                    # Another part can still arrive. Re-read this album on the
                    # next poll, without changing the cursor or pausing it.
                    return
                raise
            if node.is_stop_transmission:
                return
            self.advance(node, group[-1].id)
            if not app.is_running:
                return
            count += len(group)
            if count >= 100:
                return
