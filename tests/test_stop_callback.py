"""Stop-menu callbacks must answer promptly without weakening ownership checks."""

import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from module import bot
from module.app import TaskNode, TaskType


class StopCallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.instance = bot.DownloadBot()
        self.instance.allowed_user_ids = [10, 11]
        self.instance.admin_id = 10
        self.instance.is_running = True
        self.enterContext(patch.object(bot, "_bot", self.instance))
        self.query = NS(
            data="stop_listen_forward task 4",
            answer=AsyncMock(),
            from_user=NS(id=11),
            message=NS(chat=NS(id=11), id=44),
        )
        self.client = NS(edit_message_text=AsyncMock())
        self.task = TaskNode(
            12, task_id=4, from_user_id=11, task_type=TaskType.ListenForward
        )
        self.instance.add_task_node(self.task)

    async def click(self):
        await bot.on_query_handler(self.client, self.query)

    def button(self, row=1):
        markup = self.client.edit_message_text.await_args.kwargs["reply_markup"]
        data = markup.inline_keyboard[row][0].callback_data
        self.assertLessEqual(len(data.encode()), 64)
        return data

    async def open_menu(self, row=1):
        self.query.answer.side_effect = None
        self.query.data = "stop_listen_forward"
        await self.click()
        self.query.data = self.button(row)
        self.client.edit_message_text.reset_mock()
        self.query.answer.reset_mock()

    async def test_menu_and_stop_answer_before_edit_and_effect(self):
        order = Mock()
        order.attach_mock(self.query.answer, "answer")
        order.attach_mock(self.client.edit_message_text, "edit")
        self.query.data = "stop_listen_forward"
        await self.click()
        self.assertFalse(self.task.is_stop_transmission)
        self.query.data = self.button()
        self.query.answer.side_effect = lambda: self.assertFalse(
            self.task.is_stop_transmission
        )
        await self.click()
        self.assertTrue(self.task.is_stop_transmission)
        self.assertEqual([call[0] for call in order.mock_calls], ["answer", "edit"] * 2)
        self.query.answer.side_effect = None
        await self.click()  # A stale button cannot repeat the stop.
        self.assertEqual(self.client.edit_message_text.await_count, 2)
        self.assertEqual(self.query.answer.await_count, 3)

    async def test_download_and_forward_reply_before_effect(self):
        for i, command, kind in (
            (5, "stop_download", TaskType.Download),
            (6, "stop_forward", TaskType.Forward),
        ):
            with self.subTest(command=command):
                node = TaskNode(12, task_id=i, from_user_id=11, task_type=kind)
                self.instance.add_task_node(node)
                order = Mock()
                self.query.answer = AsyncMock(
                    side_effect=lambda: self.assertFalse(node.is_stop_transmission)
                )
                self.client.edit_message_text = AsyncMock()
                order.attach_mock(self.query.answer, "answer")
                order.attach_mock(self.client.edit_message_text, "edit")
                self.query.data = command
                await self.click()
                self.assertFalse(node.is_stop_transmission)
                self.query.data = self.button()
                await self.click()
                self.assertTrue(node.is_stop_transmission)
                self.assertEqual(
                    [call[0] for call in order.mock_calls], ["answer", "edit"] * 2
                )

    async def test_bad_syntax_or_no_permission(self):
        for data in [
            "",
            "stop",
            "stop_download task",
            "stop_listen_forward task 4 extra",
            "stop_listen_forward task -4",
            "stop_listen_forward task ４",
        ]:
            self.query.data = data
            await self.click()
        self.query.data = "stop_listen_forward task 4"
        self.instance.downloads_only = True
        await self.click()
        self.instance.downloads_only = False
        self.query.message.chat.id = -11
        await self.click()
        self.query.message.chat.id = self.query.from_user.id = 97
        await self.click()
        self.query.answer.assert_not_awaited()
        self.client.edit_message_text.assert_not_awaited()
        self.assertFalse(self.task.is_stop_transmission)

    async def test_answer_error_is_independent_of_stop(self):
        await self.open_menu()
        self.query.answer.side_effect = RuntimeError("expired")
        await self.click()
        self.query.answer.assert_awaited_once_with()
        self.assertTrue(self.task.is_stop_transmission)

    async def test_answer_has_a_deadline(self):
        await self.open_menu()
        self.query.answer.side_effect = asyncio.Event().wait
        with patch.object(bot, "CALLBACK_TIMEOUT", 0.02):
            await asyncio.wait_for(self.click(), timeout=0.8)
        self.assertTrue(self.task.is_stop_transmission)

    async def test_cancel_is_not_swallowed(self):
        await self.open_menu()
        self.query.answer.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.click()
        self.assertFalse(self.task.is_stop_transmission)

    async def test_recheck_after_answer(self):
        def revoke():
            self.instance.allowed_user_ids.clear()

        for action in [
            revoke,
            lambda: setattr(self.instance, "is_running", False),
            lambda: self.instance.remove_task_node(4),
            lambda: setattr(self.task, "from_user_id", 10),
        ]:
            self.instance.allowed_user_ids = [10, 11]
            self.instance.is_running = True
            self.instance.add_task_node(self.task)
            await self.open_menu()
            self.query.answer.side_effect = action
            await self.click()
            self.assertFalse(self.task.is_stop_transmission)
        self.client.edit_message_text.assert_not_awaited()

    async def test_concurrent_clicks_stop_once(self):
        await self.open_menu()
        with patch.object(
            self.instance, "forget_listener", wraps=self.instance.forget_listener
        ) as stop:
            await asyncio.gather(self.click(), self.click())
            stop.assert_called_once_with(self.task)
        self.assertEqual(self.query.answer.await_count, 2)

    async def test_old_button_cannot_stop_a_reused_number(self):
        await self.open_menu()
        restart = bot.DownloadBot()
        restart.allowed_user_ids = [11]
        fresh = TaskNode(
            12, task_id=4, from_user_id=11, task_type=TaskType.ListenForward
        )
        restart.add_task_node(fresh)
        with patch.object(bot, "_bot", restart):
            await self.click()
            self.query.data = "stop_listen_forward task 4"
            await self.click()
        self.assertEqual(self.query.answer.await_count, 2)
        self.client.edit_message_text.assert_not_awaited()
        self.assertFalse(fresh.is_stop_transmission)

    async def test_menu_is_scoped_and_all_is_a_snapshot(self):
        await self.open_menu(0)
        added = TaskNode(
            13, task_id=5, from_user_id=11, task_type=TaskType.ListenForward
        )
        self.instance.add_task_node(added)
        self.query.message.id = 88
        await self.click()
        self.query.message.id = 44
        self.query.from_user.id = self.query.message.chat.id = 10
        await self.click()
        self.assertFalse(self.task.is_stop_transmission)
        self.query.from_user.id = self.query.message.chat.id = 11
        await self.click()
        self.assertTrue(self.task.is_stop_transmission)
        self.assertFalse(added.is_stop_transmission)

    async def test_same_number_new_instance_and_expired_menu(self):
        await self.open_menu()
        fresh = TaskNode(
            12, task_id=4, from_user_id=11, task_type=TaskType.ListenForward
        )
        self.instance.add_task_node(fresh)
        await self.click()
        self.assertFalse(fresh.is_stop_transmission)
        self.instance.add_task_node(self.task)
        with patch.object(bot, "MENU_TTL", 0):
            await self.open_menu()
        await self.click()
        self.assertFalse(self.task.is_stop_transmission)
        with patch.object(bot, "MENU_LIMIT", 2):
            for i in range(3):
                self.query.message.id = 100 + i
                await self.open_menu()
                if not i:
                    old = self.query.data
        self.assertEqual(len(self.instance.stop_menus), 2)
        self.query.data = old
        self.query.message.id = 100
        await self.click()
        self.assertFalse(self.task.is_stop_transmission)
