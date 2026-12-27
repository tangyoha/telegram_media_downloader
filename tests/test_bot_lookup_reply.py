"""A Bot command that asks Telegram replies first, then turns that reply into the result."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from tmd_grammers import UserError

from module import bot
from tests.test_user_ipc import OWNER, IpcFixture

COMMANDS = {
    "https://t.me/source/8": bot.download_from_link,
    "/get_info https://t.me/source/8": bot.get_info,
    "/download https://t.me/source 8 9": bot.download_from_bot,
    "/forward https://t.me/source https://t.me/target 8 9": bot.forward_messages,
    "/listen_forward https://t.me/source https://t.me/target": bot.set_listen_forward_msg,
    "/forward_to_comments https://t.me/source https://t.me/target/5 8 9": bot.forward_to_comments,
}


class BotLookupReplyTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.owner = self.attach_bot()
        self.owner.is_running = True
        self.addCleanup(setattr, self.owner, "is_running", False)

    async def send(self, text):
        message = self.command(text)
        message.chat = NS(id=OWNER)
        handler = self.owner.message_handler(COMMANDS[text], bot.pyrogram.filters.all)
        await handler.callback(self.bot, message)

    async def test_a_slow_lookup_is_announced_before_it_ends(self):
        note = self.bot.send_message.return_value.id
        for text in COMMANDS:
            self.bot.send_message.reset_mock()
            self.bot.edit_message_text.reset_mock()
            asked, release = asyncio.Event(), asyncio.Event()

            async def lookup(*args, **kwargs):
                asked.set()
                await release.wait()
                raise UserError("peer_not_resolved")

            with self.subTest(text), patch.object(self.client, "get_chat", lookup):
                work = asyncio.create_task(self.send(text))
                await asyncio.wait_for(asked.wait(), 2)
                self.bot.send_message.assert_awaited_once_with(
                    OWNER, bot._t(bot.LOOKING_UP), reply_to_message_id=19
                )
                self.bot.edit_message_text.assert_not_awaited()
                release.set()
                await asyncio.wait_for(work, 2)
                self.bot.send_message.assert_awaited_once()
                self.bot.edit_message_text.assert_awaited_once()
                caller, reply, result = self.bot.edit_message_text.await_args.args
                self.assertEqual((caller, reply), (OWNER, note))
                self.assertIn("(peer_not_resolved)", result)
                self.assertFalse(self.owner.notes)

    async def test_a_deleted_reply_is_sent_again(self):
        self.bot.edit_message_text.side_effect = bot.pyrogram.errors.MessageIdInvalid()
        with patch.object(
            self.client, "get_chat", AsyncMock(side_effect=UserError("channel_private"))
        ):
            await self.send("https://t.me/source/8")
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("(channel_private)", self.bot.send_message.await_args.args[1])

    async def test_a_failed_edit_does_not_leave_the_lookup_reply(self):
        for error in (bot.pyrogram.errors.MessageTooLong(), TimeoutError()):
            self.bot.send_message.reset_mock()
            self.bot.edit_message_text.reset_mock()
            self.bot.edit_message_text.side_effect = [error, None]
            with self.subTest(type(error).__name__):
                await self.send("/get_info https://t.me/source/8")
                self.bot.send_message.assert_awaited_once()
                self.assertEqual(self.bot.edit_message_text.await_count, 2)
                self.assertIn("Command failed", self.bot.edit_message_text.await_args.args[2])
                self.assertFalse(self.owner.notes)

    async def test_an_answer_still_arrives_when_edits_keep_failing(self):
        self.bot.edit_message_text.side_effect = TimeoutError()
        await self.send("/get_info https://t.me/source/8")
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("Command failed", self.bot.send_message.await_args.args[1])
        self.assertFalse(self.owner.notes)

    async def test_a_link_without_a_message_does_not_keep_the_lookup_reply(self):
        message = self.command("https://t.me/source")
        await bot.download_from_link(self.bot, message)
        self.bot.edit_message_text.assert_awaited_once()
        self.assertIn("https://t.me/", self.bot.edit_message_text.await_args.args[2])
        self.assertFalse(self.owner.notes)
