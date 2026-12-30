import asyncio
from types import SimpleNamespace as NS
from unittest.mock import patch

import media_downloader as md
from module import bot
from module.app import DownloadStatus
from module.config_yaml import ConfigError
from tests.test_user_ipc import IpcFixture, row, settings


class BotDownloadNotifications(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.owner = self.attach_bot()

    async def poll(self):
        with patch.object(asyncio, "sleep", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.owner.update_reply_message()

    async def attachment(self, mid=21):
        message = self.command("")
        message.id, message.empty = mid, False
        message.media, message.photo = NS(value="photo"), object()
        await bot.download_forward_media(self.bot, message)

    async def test_progress_flood_wait_still_queues_and_reports_once(self):
        self.app.assign_config(settings(bot_download_notifications="progress"))
        self.bot.send_message.side_effect = bot.pyrogram.errors.FloodWait(14208)
        await self.attachment()
        _, node = md.queue.get_nowait()
        node.stat(DownloadStatus.SuccessDownload)
        self.bot.send_message.side_effect = [bot.pyrogram.errors.BadRequest(), NS(id=42)]
        await self.poll()
        await self.poll()
        await self.poll()
        self.assertEqual(self.bot.send_message.await_count, 3)
        self.assertEqual(self.bot.send_message.await_args.kwargs["reply_to_message_id"], 21)
        self.assertIn("Success: 1", self.bot.send_message.await_args.args[1])

    async def test_final_download_sends_one_mixed_result_after_queueing(self):
        self.app.assign_config(settings(bot_download_notifications="final"))
        self.engine.content = [row(8), row(9)]
        await bot.download_from_bot(self.bot, self.command("/download https://t.me/source 8 9"))
        self.bot.send_message.assert_not_awaited()
        producers = tuple(self.owner.producers)

        async def settle_queue():
            while not all(task.done() for task in producers) or not md.queue.empty():
                try:
                    message, queued = md.queue.get_nowait()
                except asyncio.QueueEmpty:
                    await asyncio.sleep(0)
                    continue
                queued.stat(
                    DownloadStatus.SuccessDownload
                    if message.id == 8
                    else DownloadStatus.FailedDownload
                )
                if queued.scan:
                    queued.scan.settle(message.id, True)
                md.queue.task_done()

        await asyncio.wait_for(asyncio.gather(asyncio.gather(*producers), settle_queue()), 2)
        await self.poll()
        self.bot.send_message.assert_awaited_once()
        reply = self.bot.send_message.await_args
        self.assertEqual(reply.kwargs["reply_to_message_id"], 19)
        self.assertIn("Success: 1", reply.args[1])
        self.assertIn("Failed: 1", reply.args[1])

    async def test_stopped_request_sends_no_result(self):
        self.app.assign_config(settings(bot_download_notifications="final"))
        await self.attachment()
        _, node = md.queue.get_nowait()
        node.stop_transmission()
        await self.poll()
        self.bot.send_message.assert_not_awaited()

    def test_invalid_value_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.app.assign_config(settings(bot_download_notifications="quiet"))
