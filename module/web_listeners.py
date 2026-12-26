"""Web-owned persistent listeners share the verified account's delivery journal."""

from module.app import TaskNode, TaskType
from module.progress import listener_progress
from module.user_client import operator_can_access
from module.user_listeners import _closes_cycle
from module.user_delivery import DeliveryScan, RouteRefused


async def check_endpoints(client, source, target):
    owner = client.me.id
    if (
        source.id == target.id
        or source.is_bot
        or target.is_bot
        or not all(operator_can_access(p, owner, owner) for p in (source.id, target.id))
    ):
        raise RouteRefused("invalid_delivery_peer")
    if source.has_protected_content:
        raise RouteRefused("content_protected")
    perms = await client.permissions(target.id)
    if not perms.get("present") or not (
        perms.get("post") or perms.get("text") or perms.get("media")
    ):
        raise RouteRefused("permission_denied")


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
        self._open(node, cursor)

    def _open(self, node, cursor):
        node.upload_user = self.client
        progress = listener_progress(self.client, "web", self.key(node), cursor)
        DeliveryScan(self.client, self.client.app, node, progress, mode=node.listener_mode, live=True)
        node.listener_cursor = progress.next - 1

    def restore(self):
        graph = self.graph()
        for src, dst, cursor, mode, paused in self.db.execute(
            "SELECT source,target,cursor,mode,paused FROM web_listeners WHERE owner=?",
            (self.owner,),
        ).fetchall():
            node = TaskNode(
                src,
                from_user_id=self.owner,
                upload_telegram_chat_id=dst,
                task_type=TaskType.ListenForward,
            )
            node.source_id = src
            node.web_origin = "web"
            node.listener_cursor = cursor
            node.listener_mode = mode
            node.is_running = True
            # Old versions stored 2 or 3 when a send had no answer. It is repeated now.
            if paused in (2, 3):
                paused -= 2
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
            if not node.listener_blocked:
                self._open(node, cursor)
            yield node

    def pause(self, node, value):
        if node.listener_blocked:
            raise ValueError("listener_blocked")
        with self.journal.transaction():
            changed = self.db.execute(
                "UPDATE web_listeners SET paused=? WHERE owner=? AND source=? AND target=?",
                (int(bool(value)), *self.key(node)),
            ).rowcount
            if changed != 1:
                raise ValueError("listener_changed")
        node.pause(bool(value))

    def remove(self, node):
        with self.journal.transaction():
            self.db.execute(
                "DELETE FROM web_listeners WHERE owner=? AND source=? AND target=?",
                self.key(node),
            )
            # A rule that was blocked at startup never opened its progress.
            progress = node.scan.progress if node.scan else listener_progress(
                self.client, "web", self.key(node), 0
            )
            progress.remove()
        progress.closed = True
        node.stop_transmission()

    async def poll(self, node, app):
        if node.listener_blocked or node.is_paused or node.is_stop_transmission:
            return
        source = await self.client.get_chat(node.source_id)
        target = await self.client.get_chat(node.upload_telegram_chat_id)
        await check_endpoints(self.client, source, target)
        node.scan.skip = frozenset(app.skipped_ids(source))
        try:
            await node.scan.once()
        finally:
            node.listener_cursor = node.scan.progress.next - 1
