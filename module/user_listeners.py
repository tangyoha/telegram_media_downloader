"""Persist only explicit listen rules, under the verified user journal's lease."""

from module.app import TaskNode, TaskType
from module.progress import listener_progress
from module.user_delivery import DeliveryScan
from module.user_client import operator_can_access


def _closes_cycle(graph, source, target):
    """An edge belongs to a cycle exactly when its target can reach its source."""
    todo = [target]
    visited = set()
    while todo:
        peer = todo.pop()
        if peer == source:
            return True
        if peer not in visited:
            visited.add(peer)
            todo.extend(graph.get(peer, ()))
    return False


class ListenerRules:
    """What Bot and Web listeners share. Each rule owns one scan and its saved progress."""

    KIND: str
    DELETE: str

    def key(self, node: TaskNode) -> tuple[int, ...]:
        raise NotImplementedError

    def _open(self, node: TaskNode, cursor: int) -> None:
        node.upload_user = self.client
        progress = listener_progress(self.client, self.KIND, self.key(node), cursor)
        DeliveryScan(self.client, self.client.app, node, progress, mode=node.listener_mode, live=True)
        node.listener_cursor = progress.next - 1

    def remove(self, node: TaskNode) -> None:
        with self.journal.transaction():
            self.db.execute(self.DELETE, self.key(node))
            # A rule that was blocked at startup never opened its progress.
            progress = node.scan.progress if node.scan else listener_progress(
                self.client, self.KIND, self.key(node), 0
            )
            progress.remove()
        progress.closed = True
        node.pending_retry_ids, node.missing_album_ids = set(), []


class ListenerStore(ListenerRules):
    """The journal is bound to a single verified Telegram user and API."""

    KIND = "bot"
    DELETE = "DELETE FROM listeners WHERE bot=? AND owner=? AND source=? AND target=? AND topic=?"

    def __init__(self, client, bot_id):
        self.client = client
        self.journal = client.journal
        if (
            not self.journal
            or self.journal.account != client.me.id
            or type(bot_id) is not int
            or bot_id <= 0
        ):
            raise ValueError("account_mismatch")
        self.bot_id = bot_id
        self.allowed = None
        self.db = self.journal.db
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS listeners(
                bot INTEGER NOT NULL, owner INTEGER NOT NULL,
                source INTEGER NOT NULL, target INTEGER NOT NULL,
                topic INTEGER NOT NULL, expression TEXT, mode TEXT NOT NULL,
                cursor INTEGER NOT NULL CHECK(cursor>=0), status_post INTEGER NOT NULL,
                PRIMARY KEY(bot,owner,source,target,topic))
        """
        )

    def key(self, node):
        return (
            self.bot_id,
            node.from_user_id,
            node.chat_id,
            node.upload_telegram_chat_id,
            node.topic_id or 0,
        )

    def _legacy_general(self, key):
        # Keep the original key for /stop. A legacy topic=1 alias must
        # not start a second sender for the same General destination.
        return key[4] == 0 and self.db.execute(
            "SELECT 1 FROM listeners WHERE bot=? AND owner=? AND source=? AND target=? AND topic=1",
            key[:4],
        ).fetchone() is not None

    def register(self, node, cursor):
        key = self.key(node)
        if (
            any(type(n) is not int or n == 0 for n in key[:4])
            or type(cursor) is not int
            or not 0 <= cursor < 2**31
            or key[1] <= 0
            or (self.allowed is not None and key[1] not in self.allowed)
            or not 0 <= key[4] < 2**31
            or key[4] == 1
            or node.source_topic_id is not None
            or node.upload_telegram_chat_id == self.bot_id
            or not operator_can_access(key[2], key[1], self.client.me.id)
            or not operator_can_access(key[3], key[1], self.client.me.id)
            or node.reply_to_message
        ):
            raise ValueError("invalid_listener")
        with self.journal.transaction():
            if self._legacy_general(key):
                raise ValueError("stop_existing_listener_first")
            # Prevent recursive listener rules, even between different owners.
            graph = {}
            for owner, src, dst in self.db.execute(
                "SELECT owner,source,target FROM listeners WHERE bot=?", (self.bot_id,)
            ):
                if self.allowed is not None and owner not in self.allowed:
                    continue
                graph.setdefault(src, set()).add(dst)
            if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_listeners'"
            ).fetchone():
                for src, dst in self.db.execute(
                    "SELECT source,target FROM web_listeners WHERE owner=?",
                    (self.client.me.id,),
                ):
                    if (src, dst) == (key[2], key[3]):
                        raise ValueError("listener_exists")
                    graph.setdefault(src, set()).add(dst)
            if _closes_cycle(graph, key[2], key[3]):
                raise ValueError("listener_cycle")
            existing = self.db.execute(
                "SELECT expression,mode,cursor FROM listeners WHERE bot=? AND owner=? AND source=? AND target=? AND topic=?",
                key,
            ).fetchone()
            expression = node.download_filter or ""
            mode = self.client.app.telegram_forward_mode
            if existing:
                if existing[:2] != (expression, mode):
                    raise ValueError("stop_existing_listener_first")
                cursor = existing[2]
                self.db.execute(
                    "UPDATE listeners SET status_post=? WHERE bot=? AND owner=? AND source=? AND target=? AND topic=?",
                    (node.reply_message_id, *key),
                )
            else:
                self.db.execute(
                    "INSERT INTO listeners VALUES(?,?,?,?,?,?,?,?,?)",
                    (*key, expression, mode, cursor, node.reply_message_id),
                )
        node.listener_mode = mode
        node.source_id = node.chat_id
        self._open(node, cursor)

    def restore(self, bot):
        self.allowed = set(bot.allowed_user_ids)
        # Do not yield even the first runnable node until all authorized
        # rules are known. A previously revoked owner may close a cycle.
        nodes = []
        graph = {}
        for (
            owner,
            source,
            target,
            topic,
            expression,
            mode,
            cursor,
            status_post,
        ) in self.db.execute(
            "SELECT owner,source,target,topic,expression,mode,cursor,status_post FROM listeners WHERE bot=?",
            (self.bot_id,),
        ):
            if owner not in bot.allowed_user_ids:
                continue
            blocked = (
                source == target
                or type(topic) is not int or not 0 <= topic < 2**31 or topic == 1
                or self._legacy_general((self.bot_id, owner, source, target, topic))
                or target == self.bot_id
                or not operator_can_access(source, owner, self.client.me.id)
                or not operator_can_access(target, owner, self.client.me.id)
                or mode not in ("copy", "forward")
                or bool(expression and not bot.filter.validate_rule(expression)[0])
            )
            node = TaskNode(
                chat_id=source,
                from_user_id=owner,
                upload_telegram_chat_id=target,
                reply_message_id=status_post,
                replay_message="Listening...",
                bot=bot.bot,
                task_id=bot.gen_task_id(),
                task_type=TaskType.ListenForward,
                download_filter=expression,
                topic_id=topic,
            )
            node.upload_user = self.client
            node.source_id = source
            node.listener_needs_check = True
            node.listener_mode = mode
            node.listener_blocked = blocked
            node.listener_cursor = cursor
            if not blocked:
                self._open(node, cursor)
            node.is_running = True
            nodes.append(node)
            if not blocked:
                graph.setdefault(source, set()).add(target)
        for node in nodes:
            if not node.listener_blocked and _closes_cycle(
                graph, node.source_id, node.upload_telegram_chat_id
            ):
                node.listener_blocked = True
            yield node
