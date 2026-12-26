"""Single Bot links are user-session results. Bot inbox copies never are."""

import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import media_downloader as md
from module import bot
from module.app import DownloadStatus
from module.user_message import UserMessage
from module.web_tasks import TaskRegistry
from tests.test_topics import forum_row
from tests.test_user_ipc import DST, OWNER, SRC, Error, IpcFixture, row, settings


class BotLinkHistoryTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.handler = self.attach_bot()
        self.registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.registry
        self.addAsyncCleanup(self.registry.close)
        self.store = self.registry.ledger

    async def link(self, mid=8):
        await bot.download_from_link(
            self.bot, self.command(f"https://t.me/source/{mid}")
        )

    async def consume(self):
        message, node = md.queue.get_nowait()
        try:
            await md.consume_download(self.client, message, node)
        finally:
            md.queue.task_done()
        return node

    async def test_only_an_accepted_link_prepares_the_user_download(self):
        self.engine.content = [row(8)]
        self.engine.content[0]["media"]["size"] = 32 << 20
        self.engine.prepare_download = AsyncMock(return_value=True)
        await self.client.get_messages(SRC, 8)
        self.engine.prepare_download.assert_not_awaited()
        await self.link()
        self.engine.prepare_download.assert_awaited_once_with(SRC, 8, "document:208", 32 << 20)
        self.assertEqual(md.queue.qsize(), 1)

    async def test_web_link_queues_even_if_the_optional_hint_is_rejected(self):
        self.engine.content = [row(8)]
        self.engine.content[0]["media"]["size"] = 32 << 20
        self.engine.prepare_download = AsyncMock(side_effect=Error("busy"))
        job = self.registry._create(dict(
            kind="download", key="a" * 32, peer="source", msg=8
        ))
        await self.registry.jobs[job["id"]].runner
        self.engine.prepare_download.assert_awaited_once_with(SRC, 8, "document:208", 32 << 20)
        self.assertEqual(md.queue.qsize(), 1)

    async def test_rejection_is_complete_without_a_bot_task_or_extra_reply(self):
        self.engine.prepare_download = AsyncMock()
        self.app.assign_config(
            settings(
                bot_download_filter="id >= 7",
                chat=[dict(chat_id="source", download_filter="file_size > 1MB")],
            )
        )
        self.engine.content = [row(8), row(9)]
        self.engine.content[1]["media"]["size"] = 2 * 1024**2
        await self.link()
        self.engine.prepare_download.assert_not_awaited()
        self.bot.send_message.assert_awaited_once_with(
            OWNER, bot._t("Skipped by download filter"), reply_to_message_id=19
        )
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.handler.task_node)
        self.assertEqual(self.handler.task_id, 0)
        (job,) = self.registry.jobs.values()
        self.assertEqual((job.state, job.snapshot()["msg"]), ("done", 8))
        self.assertEqual(job.history, job.id)
        run = self.store.get(job.id)
        self.assertEqual((run["source"], run["range"], run["msg"]), ("bot", "one", 8))
        self.assertEqual(run["chatId"], SRC)
        self.assertEqual(run["results"]["filtered"], 1)
        item = self.store.lookup(job.id, 8)
        self.assertEqual(item["reason"], "size")
        self.assertIn("file_size > 1MB", item["detail"])
        self.assertNotIn("id >=", item["detail"])
        await self.link(9)
        self.assertEqual(list(self.handler.task_node), [1])
        self.assertEqual(self.handler.task_node[1].web_job.snapshot()["msg"], 9)
        self.assertEqual(md.queue.get_nowait()[0].id, 9)
        md.queue.task_done()

    async def test_a_missing_message_is_not_reported_as_a_missing_chat(self):
        self.engine.content = [row(9)]
        await self.link(8)
        self.bot.send_message.assert_awaited_once()
        self.assertIn(bot._t(bot.MESSAGE_NOT_FOUND), self.bot.send_message.await_args.args[1])
        self.assertTrue(md.queue.empty())

    async def test_link_filter_reads_literal_url_before_path_cleanup(self):
        self.rule(download_filter="caption == r'(?s).*https://.*'")
        self.engine.content = [row(8, text="source: https://t.me/source/8")]
        await self.link()
        await self.consume()
        self.assertEqual(self.engine.download.await_count, 1)

    async def test_filtered_forum_link_keeps_topic_without_topic_folders(self):
        self.rule(download_filter="file_size > 1MB")
        self.engine.forums.add(SRC)
        self.engine.content = [forum_row(81, 42), forum_row(82, 42)]
        self.engine.forum_topics = AsyncMock(
            return_value=dict(topics=[dict(id=42, title="Science")], next=None)
        )
        self.assertNotIn("topic", self.app.file_path_prefix)
        with patch.object(self.app, "task_registry", None):
            await self.link(81)
        self.engine.forum_topics.assert_not_awaited()
        for mid in (81, 82):
            await self.link(mid)
            job = next(reversed(self.registry.jobs.values()))
            item = self.store.lookup(job.id, mid)
            self.assertEqual((item["status"], item["reason"]), ("filtered", "size"))
            self.assertEqual((item["topicId"], item["topicName"]), (42, "Science"))
            self.assertNotIn("Science", item["path"])
        self.engine.forum_topics.assert_awaited_once()
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.handler.task_node)

    async def test_single_link_names_only_from_current_album(self):
        self.engine.content = [
            row(8, group_id="a", text="fresh/title"),
            row(9, group_id="a", text=""),
        ]
        self.app.set_caption_name(SRC, "a", "stale")
        await self.link(9)
        await self.consume()
        self.engine.album.assert_not_awaited()
        for expression in ("", "caption == 'fresh/title'"):
            self.rule(download_filter=expression)
            self.app.file_name_prefix = ["message_id", "caption"]
            self.engine.album.reset_mock()
            await self.link(9)
            node = await self.consume()
            item = self.store.lookup(node.web_job.id, 9)
            self.assertIn("fresh_title", item["path"])
            self.engine.album.assert_awaited_once_with(SRC, 9)

    async def test_verified_link_album_error_replies_once_and_records_failure(self):
        self.app.file_name_prefix = ["message_id", "caption"]
        self.engine.content = [row(8, group_id="42", text="")]
        self.engine.album.side_effect = Error("query_failed")
        await self.link(8)
        self.bot.send_message.assert_awaited_once_with(
            OWNER, "Download failed (Error)", reply_to_message_id=19
        )
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.handler.task_node)
        self.assertEqual(self.handler.task_id, 0)
        (job,) = self.registry.jobs.values()
        self.assertEqual((job.state, job.snapshot()["msg"]), ("failure", 8))
        self.assertEqual((job.node.total_task, job.node.failed_download_task), (1, 1))
        self.assertTrue(job.node.is_finish())
        self.assertEqual(self.store.get(job.id)["results"]["failed"], 1)
        self.assertEqual(self.store.lookup(job.id, 8)["status"], "failed")
        self.engine.download.assert_not_awaited()

        self.bot.send_message.reset_mock()
        with patch.object(self.app, "task_registry", None):
            await self.link(8)
        self.bot.send_message.assert_awaited_once_with(
            OWNER, "Download failed (Error)", reply_to_message_id=19
        )
        self.assertEqual(self.store.list_tasks()["total"], 1)

    async def test_cancelled_link_album_read_is_not_a_failed_download(self):
        self.app.file_name_prefix = ["message_id", "caption"]
        self.engine.content = [row(8, group_id="42", text="")]
        self.engine.album.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.link(8)
        self.bot.send_message.assert_not_awaited()
        self.assertFalse(self.registry.jobs)
        self.assertTrue(md.queue.empty())

    def inbox_attachment(self):
        self.app.temp_save_path = str(self.root / "temp")
        self.app.file_name_prefix = ["message_id", "caption", "file_name"]
        msg = self.command("")
        msg.chat = NS(id=OWNER, title=None)
        msg.media = NS(value="document")
        msg.media_group_id = "inbox"
        msg.document = NS(file_name="private.txt", file_size=4)
        msg.empty, msg.date = False, None
        self.bot.get_messages = AsyncMock(return_value=msg)

        async def receive(message, *, file_name, **kwargs):
            Path(file_name).write_bytes(b"test")
            return file_name

        self.bot.download_media = AsyncMock(side_effect=receive)
        return msg

    async def test_inbox_cloud_failure_and_retry_require_verified_attachment(self):
        msg = self.inbox_attachment()
        self.app.cloud_drive_config.enable_upload_file = True
        self.app.upload_file = AsyncMock(side_effect=[False, False, True])
        self.engine.forum_topics = AsyncMock()
        await bot.download_forward_media(self.bot, msg)
        failed = await self.consume()
        target = Path(self.app.upload_file.await_args.args[0])
        self.assertEqual(target.read_bytes(), b"test")
        self.assertEqual(failed.web_job.state, "failure")
        self.assertEqual((failed.failed_download_task, failed.upload_success_count), (1, 0))

        msg.forward_from_chat = NS(id=SRC, username="source")
        await bot.download_forward_media(self.bot, msg)
        self.assertEqual((await self.consume()).web_job.state, "failure")
        await bot.download_forward_media(self.bot, msg)
        retried = await self.consume()
        self.assertEqual(retried.web_job.state, "done")
        self.assertEqual((retried.skip_download_task, retried.upload_success_count), (1, 1))
        self.assertEqual(self.app.upload_file.await_count, 3)
        self.assertEqual(Path(self.app.upload_file.await_args.args[0]), target)

        target.write_bytes(b"diff")
        await bot.download_forward_media(self.bot, msg)
        conflict = await self.consume()
        self.assertEqual(conflict.web_job.state, "failure")
        self.assertEqual(target.read_bytes(), b"diff")
        self.assertEqual(self.app.upload_file.await_count, 3)
        self.engine.album.assert_not_awaited()
        self.engine.messages.assert_not_awaited()
        self.engine.forum_topics.assert_not_awaited()
        self.assertEqual(self.store.list_tasks()["total"], 0)

    async def test_inbox_local_only_and_stopped_jobs_do_not_upload(self):
        msg = self.inbox_attachment()
        self.app.upload_file = AsyncMock(return_value=False)
        for status in (DownloadStatus.SuccessDownload, DownloadStatus.SkipDownload):
            await bot.download_forward_media(self.bot, msg)
            node = await self.consume()
            self.assertEqual(node.web_job.state, "done")
            self.assertEqual(node.success_download_task, status is DownloadStatus.SuccessDownload)

        self.app.cloud_drive_config.enable_upload_file = True
        await bot.download_forward_media(self.bot, msg)
        node = self.handler.task_node[self.handler.task_id]
        node.pause(True)
        work = asyncio.create_task(self.consume())
        await asyncio.sleep(0)
        self.assertFalse(work.done())
        node.stop_transmission()
        await asyncio.wait_for(work, 2)
        self.assertEqual(node.web_job.state, "stopped")
        self.assertEqual(self.bot.download_media.await_count, 2)
        self.app.upload_file.assert_not_awaited()

    async def poll_replies_once(self):
        with (
            patch("module.bot.asyncio.sleep", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            await self.handler.update_reply_message()

    async def test_fast_cloud_failure_gets_final_reply_before_task_removal(self):
        msg = self.inbox_attachment()
        self.app.cloud_drive_config.enable_upload_file = True
        self.app.upload_file = AsyncMock(return_value=False)
        with patch("module.bot.time.time", return_value=1700000000.0):
            await bot.download_forward_media(self.bot, msg)
            node = await self.consume()
            self.assertEqual(node.web_job.state, "failure")
            await self.poll_replies_once()
        self.bot.edit_message_text.assert_awaited_once()
        caller, mid, status = self.bot.edit_message_text.await_args.args
        self.assertEqual((caller, mid), (OWNER, node.reply_message_id))
        self.assertIn(f"❌ {bot._t('Failed')}: 1", status)
        self.assertFalse(self.handler.task_node)

    async def test_final_reply_already_sent_by_worker_is_not_repeated(self):
        await self.link()
        self.handler.task_node[1].last_reply_time = 0
        await self.consume()
        self.bot.edit_message_text.assert_awaited_once()
        await self.poll_replies_once()
        self.bot.edit_message_text.assert_awaited_once()
        self.assertFalse(self.handler.task_node)

    async def test_user_link_receipts_are_pinned_to_the_message_and_job(self):
        for status in ("saved", "existing"):
            await self.link()
            node = await self.consume()
            job = node.web_job
            self.assertEqual(node.source_id, SRC)
            self.assertEqual((job.state, job.snapshot()["msg"]), ("done", 8))
            self.assertEqual(self.store.lookup(job.id, 8)["status"], status)
            self.assertEqual(job.snapshot()["results"][status], 1)
        self.assertEqual(self.store.list_tasks()["total"], 2)
        self.assertEqual(self.handler.task_id, 2)
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_forward_or_inbox_attachment_never_creates_link_history(self):
        msg = self.command("")
        msg.from_user.username = "operator"
        msg.media = NS(value="document")
        msg.document = NS(file_name="private.txt", file_size=12)
        msg.empty = False
        msg.forward_from_chat = NS(id=SRC, username="source")
        msg.forward_from_message_id = 8
        self.rule(download_filter="file_size > 1MB")
        await bot.download_forward_media(self.bot, msg)
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.registry.jobs)
        self.rule(download_filter="")
        for source in (msg.forward_from_chat, None):
            msg.forward_from_chat = source
            await bot.download_forward_media(self.bot, msg)
            _, node = md.queue.get_nowait()
            md.queue.task_done()
            self.assertIs(node.client, self.bot)
            self.assertIsNone(node.web_job.history)
        self.assertEqual(self.store.list_tasks()["total"], 0)

    async def test_unavailable_or_mismatched_sources_leave_no_history(self):
        self.handler.allowed_user_ids = []
        await self.link()
        self.engine.messages.assert_not_awaited()
        self.handler.allowed_user_ids = [OWNER]
        for invalid in (None, UserMessage(row(9)), UserMessage(row(8, chat=DST))):
            with patch.object(
                self.client, "get_messages", AsyncMock(return_value=invalid)
            ):
                await self.link()
        self.assertFalse(self.registry.jobs)
        self.assertTrue(md.queue.empty())
        self.assertEqual(self.store.list_tasks()["total"], 0)

    async def test_unavailable_storage_keeps_both_bot_paths_working(self):
        with patch.object(self.store, "start", side_effect=OSError):
            self.rule(download_filter="file_size > 1MB")
            await self.link()
            self.assertTrue(md.queue.empty())
            self.rule(download_filter="")
            await self.link()
            node = await self.consume()
        self.assertEqual(node.success_download_task, 1)
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertEqual(self.store.list_tasks()["total"], 0)
