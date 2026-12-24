"""Offline regression coverage for per-message captions and download receipts."""

from pathlib import Path
from uuid import uuid4

import media_downloader as md
from module import bot
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import Error, IpcFixture, SRC, row


class AlbumResolutionTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.tasks = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.tasks
        self.addAsyncCleanup(self.tasks.close)

    async def drain(self):
        while not md.queue.empty():
            message, node = md.queue.get_nowait()
            await md.consume_download(self.client, message, node)
            md.queue.task_done()

    async def single(self, mid, expression=""):
        spec = dict(kind="download", peer="source", key=uuid4().hex, msg=mid, filter=expression)
        response = await self.tasks.dispatch("create", spec)
        job = self.tasks.jobs[response["id"]]
        await job.runner
        self.assertIsNone(job.error)
        await self.drain()
        return self.tasks.ledger.lookup(job.history, mid)

    async def test_sparse_retry_reads_nearest_caption_without_downloading_sibling(self):
        self.rule(last_read_message_id=11, download_filter="caption == 'second'")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 10])]})
        self.engine.content = [
            row(8, group_id="A", text="first"),
            row(9, group_id="A", text="second"),
            row(10, group_id="A", text=""),
        ]
        await md.download_all_chat(self.client)
        await self.drain()
        self.assertEqual([c.args[1] for c in self.engine.download.await_args_list], [10])
        self.engine.album.assert_awaited_once_with(SRC, 10)

    async def test_one_snapshot_serves_both_later_and_preceding_captions(self):
        self.rule(last_read_message_id=13, end_message_id=0, download_filter="id > 0")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 12])]})
        self.app.file_name_prefix = ["message_id", "caption"]
        self.engine.content = [
            row(8, group_id="A", text=""),
            row(9, group_id="A", text="first"),
            row(11, group_id="A", text="second"),
            row(12, group_id="A", text=""),
        ]
        await md.download_all_chat(self.client)
        await self.drain()
        names = [Path(c.args[4]).name for c in self.engine.download.await_args_list]
        self.assertEqual(names, ["8 - first.mp4", "12 - second.mp4"])
        self.engine.album.assert_awaited_once_with(SRC, 8)

    async def test_web_recognizes_the_caption_alias_but_ignores_literals(self):
        self.engine.content = [
            row(8, group_id="A", text="first"),
            row(9, group_id="A", text=""),
        ]
        await self.single(9, "file_name != 'caption' && file_name != r'message_caption'")
        self.engine.album.assert_not_awaited()
        expression = "'first' == message_caption"
        self.assertEqual((await self.single(9, expression))["status"], "existing")
        self.engine.album.assert_awaited_once_with(SRC, 9)
        rejected = await self.single(9, "'other' == message_caption")
        self.assertEqual(rejected["reason"], "keyword")

    async def test_a_changed_caption_invalidates_the_snapshot_before_reuse(self):
        self.rule(download_filter="id == 10 && caption == 'old'")
        self.engine.content = [
            row(8, group_id="A", text=""),
            row(9, group_id="A", text="new", edit_date=2),
            row(10, group_id="A", text=""),
        ]
        first, edited, last = self.engine.content
        self.engine.album.side_effect = lambda *_: [
            first, dict(edited, text="old", edit_date=1), last
        ]
        await md.download_all_chat(self.client)
        # The later edit wins, so the outdated caption cannot admit the file.
        self.assertFalse(self.app.download_failed)
        self.assertTrue(md.queue.empty())

    async def test_unreadable_anchor_does_not_hide_a_later_caption(self):
        rule = self.rule(last_read_message_id=9, download_filter="caption == 'own'")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8])]})
        self.engine.content = [
            row(8, group_id="A", text=""), row(9, group_id="A", text="own"),
            row(10, group_id="A", text=""), row(11, text="own"),
        ]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        await self.drain()
        self.assertEqual(rule.node.pending_retry_ids, {8})
        self.assertEqual([c.args[1] for c in self.engine.download.await_args_list], [9, 10, 11])
        self.engine.album.assert_awaited_once()

    async def test_new_snapshot_cannot_replace_an_already_read_caption(self):
        self.rule(download_filter="id == 11 && caption == 'old'")
        first = row(8, group_id="A", text="new", edit_date=2)
        middle = row(9, group_id="A", text="")
        last = row(11, group_id="A", text="")
        self.engine.content = [first, middle, last]
        self.engine.album.side_effect = lambda *_: [dict(first, text="old", edit_date=1), middle, last]
        await md.download_all_chat(self.client)
        # The later edit wins, so the outdated caption cannot admit the file.
        self.assertFalse(self.app.download_failed)
        self.assertTrue(md.queue.empty())

    async def test_bot_recognizes_the_caption_alias(self):
        self.engine.content = [
            row(8, group_id="A", text="first"),
            row(9, group_id="A", text=""),
        ]
        self.rule(download_filter="message_caption == 'first'")
        self.attach_bot()
        await bot.download_from_link(self.bot, self.command("https://t.me/source/9"))
        self.assertEqual(md.queue.qsize(), 1)
        await self.drain()
        self.engine.album.assert_awaited_once_with(SRC, 9)

    async def test_text_receipt_keeps_utf8_size_in_history_export_and_archive(self):
        self.app.enable_download_txt = True
        text = "你好\n🌎"
        self.engine.content = [row(8, None, text=text)]
        for status, expression in (("saved", ""), ("existing", "id == 8")):
            with self.subTest(status=status):
                item = await self.single(8, expression)
                self.assertEqual(item["status"], status)
                actual = (Path(self.app.save_path) / item["path"]).stat().st_size
                self.assertEqual(actual, len(text.encode("utf8")))
                history = next(reversed(self.tasks.jobs.values())).history
                ledger = self.tasks.ledger
                export = ledger.page(history, status)["items"][0]
                archived = ledger.archive(history, [], "8.txt")["items"][0]
                self.assertEqual([x["bytes"] for x in (item, export, archived)], [actual] * 3)
