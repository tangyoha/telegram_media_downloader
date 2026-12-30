"""Exercise Bot routing with offline, serialized Pyrogram updates."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import media_downloader as md
from module import bot, language
from module.pyrogram_extension import report_bot_status
from pyrogram.dispatcher import Dispatcher
from pyrogram.raw import types as raw
from pyrogram.raw.core import TLObject
from tests.test_user_ipc import BOT, OWNER, SRC, IpcFixture, row
from tmd_grammers import UserError

CHANNEL = -(10**12) - SRC


def decoded(value: TLObject) -> TLObject:
    return TLObject.read(BytesIO(value.write()))


class UnsupportedForwardTests(IpcFixture):
    async def start_bot(self) -> None:
        await self.connected()
        bot._bot.config_path = str(self.root / "bot.yaml")
        self.app.bot_token = f"{BOT}:fixture"
        self.bot.me = SimpleNamespace(id=BOT, username="fixture_bot")
        self.bot.message_cache = {}
        self.bot.no_updates = False
        self.bot.skip_updates = True
        self.bot.workers = 1
        with patch.object(bot.pyrogram, "Client", return_value=self.bot):
            await bot.start_download_bot(
                self.app, self.client, md.add_download_task, md.download_chat_task
            )
        self.addAsyncCleanup(bot.stop_download_bot)
        self.bot.send_message.reset_mock()

    async def receive(
        self,
        media: TLObject | None,
        text: str = "",
        *,
        user: int = OWNER,
        forwarded: bool = True,
        group: bool = False,
    ) -> None:
        dispatcher = Dispatcher(self.bot)
        for call in self.bot.add_handler.call_args_list:
            dispatcher.add_handler(call.args[0], group=0)
        sender = decoded(raw.User(id=user, first_name="Operator"))
        channel = decoded(
            raw.Channel(
                id=CHANNEL, title="Source", photo=raw.ChatPhotoEmpty(), date=1700000000
            )
        )
        header = raw.MessageFwdHeader(
            date=1700000000, from_id=raw.PeerChannel(channel_id=CHANNEL), channel_post=8
        )
        message = raw.Message(
            id=23,
            peer_id=raw.PeerChannel(channel_id=CHANNEL)
            if group
            else raw.PeerUser(user_id=user),
            from_id=raw.PeerUser(user_id=user),
            date=1700000001,
            fwd_from=header if forwarded else None,
            message=text,
            media=media,
        )
        update = decoded(raw.UpdateNewMessage(message=message, pts=1, pts_count=1))
        # A parser error also yields silence. Fail the test if Pyrogram logs one.
        with self.assertNoLogs("pyrogram.dispatcher", level="ERROR"):
            await dispatcher.start()
            dispatcher.updates_queue.put_nowait(
                (update, {user: sender}, {CHANNEL: channel})
            )
            await dispatcher.stop()

    async def test_forwarded_rich_post_is_read_by_the_user_account(self) -> None:
        await self.start_bot()
        self.engine.messages.side_effect = None
        self.engine.messages.return_value = [row(8, chat=SRC, more_files=2)]
        with patch.object(language, "_language", language.Language.EN):
            await self.receive(raw.MessageMediaUnsupported())
        message, node = md.queue.get_nowait()
        md.queue.task_done()
        await report_bot_status(self.bot, node, immediate_reply=True)
        self.assertEqual((message.chat.id, message.id), (SRC, 8))
        self.assertIsNone(node.client)
        self.bot.send_message.assert_awaited_once()
        # The progress replaces the first reply. The notice must stay.
        for reply in (self.bot.send_message, self.bot.edit_message_text):
            self.assertIn("Other files in this post: 2", reply.await_args.args[-1])

    async def test_unreadable_post_gets_one_hint_and_no_download(self) -> None:
        await self.start_bot()
        for answer in (UserError("peer_not_resolved"), [None], [row(8, None, chat=SRC)]):
            with self.subTest(answer=answer), patch.object(language, "_language", language.Language.EN):
                self.bot.send_message.reset_mock()
                self.engine.messages.side_effect = [answer]
                await self.receive(raw.MessageMediaUnsupported(), "private caption")
                self.bot.send_message.assert_awaited_once()
                text = self.bot.send_message.await_args.args[1]
                self.assertIn("link to the original post", text)
                self.assertNotIn("private caption", text)
        self.engine.messages.side_effect = UserError("flood_wait")
        await self.receive(raw.MessageMediaUnsupported())
        self.assertIn("flood_wait", self.bot.send_message.await_args.args[1])
        self.assertTrue(md.queue.empty())
        self.assertFalse(bot._bot.task_node)

    async def test_no_reply_without_marker_or_authorized_private_forward(
        self,
    ) -> None:
        await self.start_bot()
        await self.receive(None, "plain text")
        await self.receive(raw.MessageMediaUnsupported(), user=OWNER + 2)
        await self.receive(raw.MessageMediaUnsupported(), group=True)
        await self.receive(raw.MessageMediaUnsupported(), forwarded=False)
        self.bot.send_message.assert_not_awaited()
        self.assertTrue(md.queue.empty())
        self.engine.messages.assert_not_awaited()

    async def test_help_and_message_links_keep_priority_over_the_marker(self) -> None:
        await self.start_bot()
        await self.receive(raw.MessageMediaUnsupported(), "/help")
        self.bot.send_message.assert_awaited_once()
        self.assertIn("/download", self.bot.send_message.await_args.args[1])
        await self.receive(raw.MessageMediaUnsupported(), "https://t.me/source/8")
        message, node = md.queue.get_nowait()
        md.queue.task_done()
        self.assertEqual(message.id, 8)
        self.assertIsNone(node.client)
        self.assertEqual(self.bot.send_message.await_count, 2)
