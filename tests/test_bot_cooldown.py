"""A user-account cooldown must leave Bot commands and cancellation responsive."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import media_downloader as md
from module import bot
from tests.test_user_ipc import IpcFixture, OWNER, row


class BotCooldownTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.instance = self.attach_bot()
        self.addAsyncCleanup(bot.stop_download_bot)
        self.handler = self.instance.message_handler(
            bot.download_from_link, bot.pyrogram.filters.text
        )
        self.resolving = asyncio.Event()
        self.resume = asyncio.Event()

        async def resolve(*args, **kwargs):
            self.resolving.set()
            await self.resume.wait()
            return self.engine.resolve(*args, **kwargs)

        self.engine.resolve_chat.side_effect = resolve

    async def submit(self, link, caller=OWNER):
        message = self.command(link)
        message.chat = message.from_user = NS(id=caller)
        await asyncio.wait_for(self.handler.callback(self.bot, message), 1)
        await asyncio.sleep(0)

    async def refresh(self):
        for node in self.instance.task_node.values():
            node.last_reply_time = 0
        with patch.object(bot.asyncio, "sleep", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.instance.update_reply_message()

    async def test_links_wait_in_background_and_merge_only_for_the_same_caller(self):
        self.engine.content = [row(8), row(9)]
        self.engine.cooldown_seconds = 73
        self.instance.allowed_user_ids.append(OWNER + 1)
        await self.submit("https://t.me/source/8")
        await asyncio.wait_for(self.resolving.wait(), 1)
        self.assertIn("73", self.bot.send_message.await_args.args[1])
        await self.submit("t.me/source/8")
        self.assertIn("1", self.bot.send_message.await_args.args[1])
        self.assertNotIn("73", self.bot.send_message.await_args.args[1])
        await self.submit("https://t.me/source/9")
        await self.submit("https://t.me/source/8", OWNER + 1)
        self.assertEqual(len(self.instance.task_node), 3)
        self.assertTrue(md.queue.empty())
        self.engine.cooldown_seconds = 0
        self.resume.set()
        await asyncio.gather(*self.instance.producers)
        self.assertEqual(self.engine.messages.await_count, 3)
        self.assertEqual(md.queue.qsize(), 3)
        self.assertCountEqual(
            [(msg.id, node.from_user_id) for msg, node in
             (md.queue.get_nowait() for _ in range(3))],
            [(8, OWNER), (9, OWNER), (8, OWNER + 1)],
        )

    async def test_mixed_lookups_release_the_dispatcher_for_stop(self):
        await self.submit("https://t.me/source/8")
        await asyncio.wait_for(self.resolving.wait(), 1)
        self.engine.cooldown_seconds = 42
        for callback, text in (
            (bot.get_info, "/get_info https://t.me/source/8"),
            (bot.download_from_bot, "/download https://t.me/source 8 9"),
            (bot.stop, "/stop"),
        ):
            handler = self.instance.message_handler(callback, bot.pyrogram.filters.text)
            message = self.command(text)
            message.chat = message.from_user
            await asyncio.wait_for(handler.callback(self.bot, message), 1)
        self.assertIn("reply_markup", self.bot.send_message.await_args.kwargs)
        self.assertEqual(len(self.instance.producers), 3)
        self.assertTrue(md.queue.empty())

    async def test_stop_during_lookup_cancels_query_without_enqueuing(self):
        await self.submit("https://t.me/source/8")
        await asyncio.wait_for(self.resolving.wait(), 1)
        self.engine.cooldown_seconds = 42
        await self.refresh()
        self.assertIn("42", self.bot.send_message.await_args.args[1])
        query = NS(
            data="stop_download", answer=AsyncMock(), from_user=NS(id=OWNER),
            message=NS(chat=NS(id=OWNER), id=44),
        )
        await bot.on_query_handler(self.bot, query)
        menu = self.bot.edit_message_text.await_args.kwargs["reply_markup"]
        query.data = menu.inline_keyboard[1][0].callback_data
        await bot.on_query_handler(self.bot, query)
        await asyncio.wait_for(
            asyncio.gather(*self.instance.producers, return_exceptions=True), 1
        )
        self.assertFalse(self.instance.task_node)
        self.assertEqual(self.instance.failed_commands, 0)
        self.resume.set()
        self.engine.messages.assert_not_awaited()
        self.assertTrue(md.queue.empty())

    async def test_waiting_links_still_obey_privacy_and_filters_before_registration(self):
        self.instance.allowed_user_ids.append(OWNER + 1)
        self.app.task_registry = Mock()
        self.app.bot_download_filter = "id == 9"
        self.engine.cooldown_seconds = 35
        await self.submit("https://t.me/me/8", OWNER + 1)
        await self.submit("https://t.me/source/8")
        self.app.task_registry.attach.assert_not_called()
        self.engine.cooldown_seconds = 0
        self.resume.set()
        await asyncio.gather(*self.instance.producers)
        self.app.task_registry.attach.assert_not_called()
        self.engine.messages.assert_awaited_once()
        self.assertFalse(self.instance.task_node)
        self.assertTrue(md.queue.empty())
        self.assertNotIn("Fixture", str(self.bot.send_message.await_args_list))

    async def test_bot_attachment_status_is_independent_of_the_user_account(self):
        self.engine.cooldown_seconds = 197
        message = self.command("")
        message.empty = False
        message.media = NS(value="photo")
        message.photo = object()
        await bot.download_forward_media(self.bot, message)
        await self.refresh()
        self.assertNotIn("197", self.bot.edit_message_text.await_args.args[2])
        self.assertIs(md.queue.get_nowait()[1].client, self.bot)

    async def test_waiting_transfer_reuses_task_then_allows_resubmission(self):
        self.resume.set()
        await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
        message, node = md.queue.get_nowait()
        self.engine.cooldown_seconds = 83
        await self.refresh()
        self.assertIn("83", self.bot.edit_message_text.await_args.args[2])
        await bot.download_from_link(self.bot, self.command("t.me/source/8"))
        self.assertTrue(md.queue.empty())
        self.engine.cooldown_seconds = 0
        await md.consume_download(self.client, message, node)
        self.assertEqual(node.success_download_task, 1)
        self.assertNotIn("83", self.bot.edit_message_text.await_args.args[2])
        self.engine.cooldown_seconds = 30
        await bot.download_from_link(self.bot, self.command("t.me/source/8"))
        self.assertEqual(md.queue.qsize(), 1)
