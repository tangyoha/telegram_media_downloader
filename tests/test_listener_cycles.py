"""Restoring operator permissions must never activate a forwarding cycle."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tmd_grammers import Journal

from module.app import TaskNode
from module.user_listeners import ListenerStore


class ListenerCycles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        journal = Journal(Path(folder.name) / "rules.db")
        self.addCleanup(journal.close)
        journal.bind(12)
        self.client = SimpleNamespace(
            me=SimpleNamespace(id=12),
            journal=journal,
            app=SimpleNamespace(telegram_forward_mode="forward"),
        )
        self.bot = SimpleNamespace(
            allowed_user_ids=[12, 23], bot=object(), gen_task_id=lambda: 1
        )
        self.store = ListenerStore(self.client, 45)

    def add(self, owner, source, target):
        node = TaskNode(
            chat_id=source, from_user_id=owner, upload_telegram_chat_id=target,
            reply_message_id=8,
        )
        self.store.register(node, 21)

    def restore(self):
        self.store = ListenerStore(self.client, 45)
        return list(self.store.restore(self.bot))

    def test_restored_reverse_route_pauses_both_directions(self):
        self.add(23, -111, -222)
        self.bot.allowed_user_ids = [12]
        self.assertEqual(self.restore(), [])
        self.add(12, -222, -111)
        self.assertFalse(self.restore()[0].listener_blocked)
        self.bot.allowed_user_ids.append(23)
        for _ in range(2):
            nodes = self.restore()
            self.assertEqual(len(nodes), 2)
            self.assertTrue(all(n.listener_blocked for n in nodes))
            self.assertEqual([n.listener_cursor for n in nodes], [21, 21])
        self.store.remove(nodes[0])
        self.assertFalse(self.restore()[0].listener_blocked)

    def test_three_node_cycle_does_not_block_outgoing_branch(self):
        self.add(23, -111, -222)
        self.bot.allowed_user_ids = [12]
        self.restore()
        self.add(12, -222, -333)
        self.add(12, -333, -111)
        self.add(12, -333, -444)
        self.bot.allowed_user_ids.append(23)
        nodes = self.restore()
        self.assertEqual(len(nodes), 4)
        self.assertEqual(
            [n.upload_telegram_chat_id for n in nodes if not n.listener_blocked], [-444]
        )
