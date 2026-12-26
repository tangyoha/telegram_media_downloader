"""Offline Bot requests, download receipts and the periodic reply loop."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from ruamel.yaml import YAML

import media_downloader as md
from module import bot
from module.app import DownloadStatus, TaskNode
from module.config_yaml import ConfigError
from module.web_login import Controller
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import OWNER, IpcFixture, row, settings
from tools.run_download_bot import configure


class BotDownloadNotifications(IpcFixture):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.connected()
        self.owner = self.attach_bot()
        self.app.assign_config(settings(bot_download_notifications="final"))

    async def poll(self) -> None:
        """Run one pass without waiting for the next three-second tick."""
        with patch.object(asyncio, "sleep", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.owner.update_reply_message()

    async def batch(self) -> None:
        await bot.download_from_bot(
            self.bot, self.command("/download https://t.me/source 8 10")
        )
        await asyncio.wait_for(asyncio.gather(*self.owner.producers), 2)

    async def attachment(self, mid: int) -> None:
        msg = self.command("")
        msg.id, msg.empty = mid, False
        msg.media, msg.photo = NS(value="photo"), object()
        await bot.download_forward_media(self.bot, msg)

    def test_yaml_setting_survives_unrelated_web_save(self) -> None:
        path = Path(self.app.config_file)
        path.write_text("chat: []\n", encoding="utf-8")
        self.app.load_config()
        self.assertEqual(self.app.bot_download_notifications, "progress")
        path.write_text(
            "chat: []\nbot_download_notifications: final\n", encoding="utf-8"
        )
        self.app.load_config()
        self.assertEqual(self.app.bot_download_notifications, "final")
        controller = Controller(self.app)
        controller.phase = "connected"
        revision = controller.configuration()["revision"]
        controller.change({"revision": revision, "patch": {"txt": True}})
        self.app.load_config()
        self.assertTrue(self.app.enable_download_txt)
        self.assertEqual(self.app.bot_download_notifications, "final")

    def test_invalid_mode_rejected(self) -> None:
        path = Path(self.app.config_file)
        for value in ("null", "false", "1", "all", "FINAL", "[final]"):
            path.write_text(f"bot_download_notifications: {value}\n", encoding="utf-8")
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ConfigError, "bot_download_notifications"),
            ):
                self.app.load_config()

    def test_owner_only_launcher_imports_only_the_notification_preference(self) -> None:
        source, output = self.root / "source.yaml", self.root / "output"
        fields = dict(
            api_id=12,
            api_hash="fixture",
            bot_token="929:fixture",
            allowed_user_ids=[22],
            enable_web=True,
            web_login_secret="fixture-secret",
            chat=[dict(chat_id=123)],
            save_path="other",
            bot_download_filter="id > 100",
            upload_drive=dict(enable_upload_file=True),
        )
        YAML().dump(dict(fields, bot_download_notifications="final"), source)
        configure(self.app, source, output, 7897)
        self.assertEqual(self.app.bot_download_notifications, "final")
        self.assertEqual(self.app.save_path, str(output))
        self.assertEqual(set(fields) & self.app.config.keys(), {"save_path"})
        self.assertFalse(self.app.allowed_user_ids)
        self.assertFalse(self.app.enable_web)
        self.assertFalse(self.app.bot_download_filter)
        self.assertFalse(self.app.chat_download_config)
        self.assertFalse(self.app.cloud_drive_config.enable_upload_file)
        YAML().dump(fields, source)
        configure(self.app, source, output, 7897)
        self.assertEqual(self.app.bot_download_notifications, "progress")
        self.assertNotIn("bot_download_notifications", self.app.config)
        for value in (None, False, "quiet"):
            YAML().dump(dict(fields, bot_download_notifications=value), source)
            with self.assertRaisesRegex(ConfigError, "bot_download_notifications"):
                configure(self.app, source, output, 7897)

    async def test_default_still_announces_and_edits(self) -> None:
        self.app.assign_config(settings())
        await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
        self.bot.send_message.assert_awaited_once_with(
            OWNER, "Direct download...", reply_to_message_id=19
        )
        message, node = md.queue.get_nowait()
        node.last_reply_time = 0
        await md.consume_download(self.client, message, node)
        await self.poll()
        self.bot.edit_message_text.assert_awaited_once()
        self.assertEqual(self.bot.edit_message_text.await_args.args[:2], (OWNER, 321))
        self.bot.send_message.assert_awaited_once()

    async def test_flood_wait_cannot_prevent_queueing_or_later_replies(self) -> None:
        self.app.assign_config(settings(bot_download_notifications="progress"))
        self.bot.send_message.side_effect = bot.pyrogram.errors.FloodWait(14208)
        await self.attachment(21)
        await self.attachment(22)
        await self.batch()
        self.assertEqual(md.queue.qsize(), 3)
        while not md.queue.empty():
            _, node = md.queue.get_nowait()
            await md.report_bot_download_status(
                self.bot, node, DownloadStatus.FailedDownload
            )
        self.bot.send_message.reset_mock()
        self.bot.send_message.side_effect = [
            bot.pyrogram.errors.FloodWait(14208),
            NS(id=42),
            NS(id=43),
        ]
        await self.poll()
        await self.poll()
        replies = self.bot.send_message.await_args_list
        self.assertEqual(
            [c.kwargs["reply_to_message_id"] for c in replies], [21, 22, 19]
        )
        self.assertTrue(all("Failed: 1" in c.args[1] for c in replies))
        self.bot.edit_message_text.assert_not_awaited()
        self.assertFalse(self.owner.task_node)

    async def test_slow_final_reply_allows_another_attachment_to_queue(self) -> None:
        sending, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
        replies = []

        async def send(caller: int, text: str, *, reply_to_message_id: int) -> NS:
            if reply_to_message_id == 21:
                sending.set()
                await release.wait()
            replies.append((caller, reply_to_message_id, text))
            if reply_to_message_id == 22:
                delivered.set()
            return NS(id=reply_to_message_id + 10)

        await self.attachment(21)
        _, first = md.queue.get_nowait()
        first.stat(DownloadStatus.SuccessDownload)
        md.queue.task_done()
        self.bot.send_message.side_effect = send
        poller = asyncio.create_task(self.owner.update_reply_message())
        try:
            await asyncio.wait_for(sending.wait(), 2)
            await asyncio.wait_for(self.attachment(22), 2)
            _, second = md.queue.get_nowait()
            second.stat(DownloadStatus.FailedDownload)
            md.queue.task_done()
            self.bot.send_message.assert_awaited_once()
            self.assertFalse(replies)
            release.set()
            await asyncio.wait_for(delivered.wait(), 6)
        finally:
            release.set()
            poller.cancel()
            await asyncio.gather(poller, return_exceptions=True)
        self.assertEqual(
            [(uid, mid) for uid, mid, _ in replies], [(OWNER, 21), (OWNER, 22)]
        )
        self.assertIn("Success: 1", replies[0][2])
        self.assertIn("Failed: 1", replies[1][2])
        self.bot.edit_message_text.assert_not_awaited()
        self.assertFalse(self.owner.task_node)

    def attach_web(self) -> None:
        registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = registry
        self.addAsyncCleanup(registry.close)

    async def test_final_link_keeps_web_progress_and_reports_once(self) -> None:
        self.attach_web()
        await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
        message, node = md.queue.get_nowait()
        node.last_reply_time = 0
        await self.poll()
        self.bot.send_message.assert_not_awaited()
        await md.consume_download(self.client, message, node)
        await self.poll()
        await self.poll()
        self.bot.edit_message_text.assert_not_awaited()
        self.bot.send_message.assert_awaited_once()
        reply = self.bot.send_message.await_args
        self.assertEqual(
            (reply.args[0], reply.kwargs["reply_to_message_id"]), (OWNER, 19)
        )
        self.assertIn("Success: 1", reply.args[1])
        self.assertEqual(node.web_job.snapshot()["completed"], 1)
        self.assertEqual(node.web_job.state, "done")

    async def test_final_batch_waits_for_all_files_and_reports_mixed_results(
        self,
    ) -> None:
        self.engine.content = [row(mid) for mid in (8, 9, 10)]
        await self.batch()
        for status in (
            DownloadStatus.SuccessDownload,
            DownloadStatus.SkipDownload,
            DownloadStatus.FailedDownload,
        ):
            await self.poll()
            self.bot.send_message.assert_not_awaited()
            _, node = md.queue.get_nowait()
            node.last_reply_time = 0
            await md.report_bot_download_status(self.bot, node, status)
        await self.poll()
        await self.poll()
        self.bot.send_message.assert_awaited_once()
        summary = self.bot.send_message.await_args.args[1]
        for field in ("Success: 1", "Failed: 1", "Skipped: 1"):
            self.assertIn(field, summary)
        self.bot.edit_message_text.assert_not_awaited()

    async def test_final_attachments_are_independent_and_stop_is_not_success(
        self,
    ) -> None:
        await self.attachment(21)
        await self.attachment(22)
        self.bot.send_message.assert_not_awaited()
        _, first = md.queue.get_nowait()
        _, second = md.queue.get_nowait()
        first.stop_transmission()
        await md.report_bot_download_status(
            self.bot, second, DownloadStatus.SkipDownload
        )
        await self.poll()
        self.bot.send_message.assert_awaited_once()
        reply = self.bot.send_message.await_args
        self.assertEqual(reply.kwargs["reply_to_message_id"], 22)
        self.assertIn("Skipped: 1", reply.args[1])
        self.bot.edit_message_text.assert_not_awaited()

    async def test_empty_history_and_direct_filter_each_get_one_explanation(
        self,
    ) -> None:
        self.app.assign_config(
            settings(bot_download_notifications="final", bot_download_filter="id > 10")
        )
        await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
        await self.batch()
        await self.poll()
        await self.poll()
        self.assertTrue(md.queue.empty())
        replies = self.bot.send_message.await_args_list
        self.assertEqual(len(replies), 2)
        self.assertIn("Skipped by download filter", replies[0].args[1])
        self.assertIn("No matching messages", replies[1].args[1])
        self.bot.edit_message_text.assert_not_awaited()

    async def pending_history(self) -> tuple[TaskNode, asyncio.Future[dict]]:
        self.attach_web()
        reading = asyncio.Event()
        response = asyncio.get_running_loop().create_future()

        async def history(*args: object, **kwargs: object) -> AsyncIterator[dict]:
            reading.set()
            yield await response

        self.engine.history = history
        await bot.download_from_bot(
            self.bot, self.command("/download https://t.me/source 8 10")
        )
        await asyncio.wait_for(reading.wait(), 1)
        return next(iter(self.owner.task_node.values())), response

    async def test_history_failure_after_stop_preserves_web_and_bot_feedback(
        self,
    ) -> None:
        node, response = await self.pending_history()
        query = NS(
            data="stop_download",
            from_user=NS(id=OWNER),
            message=NS(chat=NS(id=OWNER), id=44),
            answer=AsyncMock(),
        )
        await bot.on_query_handler(self.bot, query)
        menu = self.bot.edit_message_text.await_args.kwargs["reply_markup"]
        query.data = menu.inline_keyboard[1][0].callback_data
        await bot.on_query_handler(self.bot, query)
        await self.poll()
        self.assertFalse(self.owner.task_node)
        self.assertEqual(node.web_job.state, "stopped")
        response.set_exception(RuntimeError("late reply"))
        await asyncio.gather(*self.owner.producers)
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(self.bot.edit_message_text.await_count, 2)
        self.assertEqual(node.web_job.state, "stopped")
        self.assertIsNone(node.web_job.error)

    async def test_history_failure_during_shutdown_is_silent(self) -> None:
        node, response = await self.pending_history()
        self.app.is_running = False
        response.set_exception(RuntimeError("draining"))
        await asyncio.gather(*self.owner.producers)
        await self.poll()
        self.assertEqual(node.web_job.state, "stopped")
        self.assertIsNone(node.web_job.error)
        self.bot.send_message.assert_not_awaited()
        self.bot.edit_message_text.assert_not_awaited()

    async def test_shutdown_before_a_valid_history_page_is_not_an_empty_result(
        self,
    ) -> None:
        _, response = await self.pending_history()
        self.app.is_running = False
        response.set_result(row(8))
        await asyncio.gather(*self.owner.producers)
        await self.poll()
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.owner.task_node)
        self.bot.send_message.assert_not_awaited()
        self.bot.edit_message_text.assert_not_awaited()

    async def test_bot_stopping_mid_poll_skips_remaining_replies_without_app(
        self,
    ) -> None:
        for mid in (21, 22):
            await self.attachment(mid)
            _, node = md.queue.get_nowait()
            node.stat(DownloadStatus.SuccessDownload)

        async def stop_bot(*args: object, **kwargs: object) -> NS:
            self.owner.is_running = False
            return NS(id=42)

        self.owner.app = None
        self.bot.send_message.side_effect = stop_bot
        await self.poll()
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(
            self.bot.send_message.await_args.kwargs["reply_to_message_id"], 21
        )

    async def test_failed_history_reports_once_without_exposing_details(self) -> None:
        node, response = await self.pending_history()
        response.set_exception(RuntimeError("private path"))
        await asyncio.gather(*self.owner.producers)
        await self.poll()
        await self.poll()
        self.assertEqual(node.web_job.state, "failure")
        self.assertEqual(node.web_job.error, "RuntimeError")
        self.bot.send_message.assert_awaited_once()
        summary = self.bot.send_message.await_args.args[1]
        self.assertIn("Download failed (RuntimeError)", summary)
        self.assertNotIn("private path", summary)
        self.bot.edit_message_text.assert_not_awaited()
        self.assertFalse(self.owner.task_node)
