"""Single Bot links are user-session results. Bot inbox copies never are."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import media_downloader as md
from module import bot
from module.user_message import UserMessage
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import DST, OWNER, SRC, IpcFixture, row, settings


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

    async def test_rejection_is_complete_without_a_bot_task_or_extra_reply(self):
        self.app.assign_config(
            settings(
                bot_download_filter="id >= 7",
                chat=[dict(chat_id="source", download_filter="file_size > 1MB")],
            )
        )
        self.engine.content = [row(8), row(9)]
        self.engine.content[1]["media"]["size"] = 2 * 1024**2
        await self.link()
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

    async def test_link_filter_reads_literal_url_before_path_cleanup(self):
        self.rule(download_filter="caption == r'(?s).*https://.*'")
        self.engine.content = [row(8, text="source: https://t.me/source/8")]
        await self.link()
        await self.consume()
        self.assertEqual(self.engine.download.await_count, 1)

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
