"""Exercise Bot routing with offline, serialized Pyrogram updates."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import media_downloader as md
from module import bot, language
from pyrogram.dispatcher import Dispatcher
from pyrogram.raw import types as raw
from pyrogram.raw.core import TLObject
from tests.test_user_ipc import BOT, OWNER, IpcFixture

OPERATOR = OWNER + 1


def decoded(value: TLObject) -> TLObject:
    return TLObject.read(BytesIO(value.write()))


class UnsupportedForwardTests(IpcFixture):
    async def start_bot(self, *, downloads_only: bool = False) -> None:
        await self.connected()
        bot._bot.downloads_only = downloads_only
        bot._bot.config_path = str(self.root / "bot.yaml")
        self.app.bot_token = f"{BOT}:fixture"
        self.app.allowed_user_ids = [OPERATOR]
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
        outgoing: bool = False,
    ) -> None:
        dispatcher = Dispatcher(self.bot)
        for call in self.bot.add_handler.call_args_list:
            dispatcher.add_handler(call.args[0], group=0)
        sender = decoded(raw.User(id=user, first_name="Operator"))
        channel = decoded(
            raw.Channel(
                id=123, title="Source", photo=raw.ChatPhotoEmpty(), date=1700000000
            )
        )
        header = raw.MessageFwdHeader(
            date=1700000000, from_id=raw.PeerChannel(channel_id=123), channel_post=8
        )
        message = raw.Message(
            id=23,
            peer_id=raw.PeerChannel(channel_id=123)
            if group
            else raw.PeerUser(user_id=user),
            from_id=raw.PeerUser(user_id=user),
            date=1700000001,
            out=outgoing,
            fwd_from=header if forwarded else None,
            message=text,
            media=media,
        )
        update = decoded(raw.UpdateNewMessage(message=message, pts=1, pts_count=1))
        # A parser error also yields silence. Fail the test if Pyrogram logs one.
        with self.assertNoLogs("pyrogram.dispatcher", level="ERROR"):
            await dispatcher.start()
            dispatcher.updates_queue.put_nowait(
                (update, {user: sender}, {123: channel})
            )
            await dispatcher.stop()

    async def test_unsupported_forward_replies_once_without_downloading(self) -> None:
        await self.start_bot()
        with patch.object(language, "_language", language.Language.EN):
            await self.receive(raw.MessageMediaUnsupported(), user=OPERATOR)
        self.bot.send_message.assert_awaited_once()
        sent = self.bot.send_message.await_args
        self.assertEqual(
            (sent.args[0], sent.kwargs["reply_to_message_id"]), (OPERATOR, 23)
        )
        self.assertIn("separately", sent.args[1])
        self.assertTrue(md.queue.empty())
        self.assertFalse(bot._bot.task_node)
        self.engine.messages.assert_not_awaited()

    async def test_downloads_only_explains_the_next_step_in_each_language(self) -> None:
        await self.start_bot(downloads_only=True)
        await self.receive(raw.MessageMediaUnsupported(), user=OPERATOR)
        self.bot.send_message.assert_not_awaited()
        for locale, action in (
            (language.Language.EN, "separately"),
            (language.Language.ZH, "单独"),
            (language.Language.RU, "отдельно"),
            (language.Language.UA, "окремо"),
        ):
            with (
                self.subTest(locale=locale),
                patch.object(language, "_language", locale),
            ):
                self.bot.send_message.reset_mock()
                await self.receive(raw.MessageMediaUnsupported(), "private caption")
                self.bot.send_message.assert_awaited_once()
                text = self.bot.send_message.await_args.args[1]
                self.assertIn(action, text)
                self.assertNotIn("private caption", text)
        self.assertTrue(md.queue.empty())
        self.engine.messages.assert_not_awaited()

    async def test_no_reply_without_marker_or_authorized_incoming_private_forward(
        self,
    ) -> None:
        await self.start_bot()
        await self.receive(None)
        await self.receive(None, "plain text")
        await self.receive(raw.MessageMediaEmpty())
        await self.receive(raw.MessageMediaWebPage(webpage=raw.WebPageEmpty(id=1)))
        await self.receive(raw.MessageMediaUnsupported(), user=OWNER + 2)
        await self.receive(raw.MessageMediaUnsupported(), group=True)
        await self.receive(raw.MessageMediaUnsupported(), outgoing=True)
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

    async def test_forwarded_video_still_queues_the_bot_copy(self) -> None:
        await self.start_bot()
        video = raw.Document(
            id=42,
            access_hash=0,
            file_reference=b"",
            date=1700000000,
            mime_type="video/mp4",
            size=1024,
            dc_id=1,
            attributes=[raw.DocumentAttributeVideo(w=1280, h=720, duration=5274)],
        )
        await self.receive(raw.MessageMediaDocument(document=video))
        message, node = md.queue.get_nowait()
        md.queue.task_done()
        self.assertEqual(message.id, 23)
        self.assertIs(node.client, self.bot)
        self.bot.send_message.assert_awaited_once()
        self.engine.messages.assert_not_awaited()
