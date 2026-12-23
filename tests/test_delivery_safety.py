"""Hard boundaries shared by the old app and the user IPC migration."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from module import bot
from module import pyrogram_extension as ext
from module.app import TaskNode, TaskType


class DeliverySafety(unittest.IsolatedAsyncioTestCase):
    async def test_failed_or_unstarted_bot_never_overwrites_bot_yaml(self):
        instance = bot.DownloadBot()
        with tempfile.TemporaryDirectory() as directory, patch.object(
            bot, "_bot", instance
        ):
            path = Path(directory) / "bot.yaml"
            path.write_text("old: value\n", encoding="utf-8")
            instance.config_path = str(path)
            await bot.stop_download_bot()
            self.assertEqual(path.read_text(encoding="utf-8"), "old: value\n")

    async def test_failed_bot_start_does_not_rewrite_comment_only_yaml(self):
        instance = bot.DownloadBot()
        instance.admin_id = 999
        with tempfile.TemporaryDirectory() as directory, patch.object(
            bot, "_bot", instance
        ):
            path = Path(directory) / "bot.yaml"
            path.write_text("# reserved\n", encoding="utf-8")
            instance.config_path = str(path)
            client = NS(start=AsyncMock(side_effect=OSError), is_connected=False)
            app = NS(
                application_name="test",
                api_hash="fixture",
                api_id=1,
                bot_token="111:fixture",
                session_file_path=directory,
                proxy={},
            )
            with patch.object(bot.pyrogram, "Client", return_value=client):
                with self.assertRaises(OSError):
                    await instance.start(app, bot.RustUserClient(app), None, None)
                await bot.stop_download_bot()
            self.assertIsNone(instance.admin_id)
            self.assertEqual(path.read_text(encoding="utf-8"), "# reserved\n")

    async def test_bot_config_is_atomic_and_written_to_its_own_file(self):
        instance = bot.DownloadBot()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bot.yaml"
            instance.config_path = str(path)
            instance.config = {"other": "intact"}
            instance.download_filter = ["x"]
            instance.update_config()
            written = path.read_text(encoding="utf-8")
            self.assertIn("other: intact", written)
            self.assertIn("download_filter:", written)
            with patch.object(instance._yaml, "dump", side_effect=OSError):
                with self.assertRaises(OSError):
                    instance.update_config()
            self.assertEqual(path.read_text(encoding="utf-8"), written)
            self.assertEqual(os.listdir(directory), ["bot.yaml"])

    async def test_stop_buttons_respect_the_caller_and_task_type(self):
        instance = bot.DownloadBot()
        instance.is_running = True
        instance.allowed_user_ids = [14, 15]
        instance.admin_id = 14
        for index, (owner, kind) in enumerate(
            [(14, TaskType.Download), (15, TaskType.Download), (15, TaskType.Forward)],
            1,
        ):
            instance.add_task_node(
                TaskNode(12, task_id=index, task_type=kind, from_user_id=owner)
            )
        client = NS(edit_message_text=AsyncMock())
        query = NS(
            from_user=NS(id=15),
            data="stop_download task all",
            answer=AsyncMock(),
            message=NS(chat=NS(id=15), id=7),
        )
        with patch.object(bot, "_bot", instance):
            query.data = "stop_download task 1"
            await bot.on_query_handler(client, query)
            client.edit_message_text.assert_not_called()
            query.data = "stop_download"
            await bot.on_query_handler(client, query)
            keyboard = client.edit_message_text.await_args.kwargs["reply_markup"]
            query.data = keyboard.inline_keyboard[0][0].callback_data
            await bot.on_query_handler(client, query)
            self.assertTrue(instance.task_node[2].is_stop_transmission)
            self.assertFalse(instance.task_node[1].is_stop_transmission)
            self.assertFalse(instance.task_node[3].is_stop_transmission)
            query.data = "stop_forward task 3"
            query.from_user.id = 18
            await bot.on_query_handler(client, query)
            self.assertFalse(instance.task_node[3].is_stop_transmission)
            query.from_user.id = 14
            query.message.chat.id = 14
            query.data = "stop_download"
            await bot.on_query_handler(client, query)
            keyboard = client.edit_message_text.await_args.kwargs["reply_markup"]
            query.data = keyboard.inline_keyboard[1][0].callback_data
            await bot.on_query_handler(client, query)
            self.assertTrue(instance.task_node[1].is_stop_transmission)

    def test_utf16_length_for_bot_edits(self):
        self.assertEqual(ext.get_utf16_length("🌟ab"),4)
