"""Offline batch completion and Web receipts after an invalid message (#283)."""

import asyncio
from pathlib import Path

import media_downloader as md
from module import bot
from module.download_stat import DownloadState, get_download_state, set_download_state
from module.web_tasks import TaskRegistry
from module.web_transfers import WebTransfers
from tests.test_user_ipc import Error, IpcFixture, SRC, row


class BatchCompletionTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.config = self.rule()
        self.engine.content = [row(8), row(9)]

        async def download(chat, mid, *args, **kwargs):
            if mid == 8:
                raise Error("MESSAGE_IDS_EMPTY")
            return await self.engine.save(chat, mid, *args, **kwargs)

        self.engine.download.side_effect = download
        self.transfers = self.app.web_transfers = WebTransfers(
            1,
            lambda message, node: md.consume_download(self.client, message, node),
            running=lambda: self.app.is_running,
        )
        self.worker = asyncio.create_task(self.transfers.run())
        self.addAsyncCleanup(self.stop_transfers)

    async def stop_transfers(self):
        self.transfers.close()
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)

    async def run_batch(self):
        async with asyncio.timeout(5):
            producer = asyncio.create_task(md.download_all_chat(self.client))
            await md.run_until_all_task_finish(producer)
        self.assertTrue(self.app.is_running)
        self.assertFalse(self.worker.done())
        self.assertTrue(self.app.chat_download_config["source"].node.is_finish())

    async def test_download_failure_never_becomes_an_upload_on_restart(self):
        await self.run_batch()
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [8])
        self.engine.download.side_effect = self.engine.save
        rule.upload_telegram_chat_id = "target"
        rule.last_read_message_id, rule.end_message_id = 100, 120
        self.app.download_failed = False
        await md.download_all_chat(self.client)
        self.engine.deliver.assert_not_awaited()
        self.assertTrue(self.app.download_failed)
        self.assertEqual(rule.ids_to_retry, [8])

    async def test_invalid_message_finishes_batch_and_only_failure_is_retried(self):
        await self.run_batch()
        node = self.config.node
        self.assertTrue(self.app.download_failed)
        self.assertEqual((node.total_task, node.total_download_task), (2, 2))
        self.assertEqual(
            (node.failed_download_task, node.success_download_task), (1, 1)
        )
        self.assertEqual(self.config.finish_task, 2)
        calls = self.engine.download.await_args_list
        self.assertEqual([call.args[1] for call in calls], [8, 9])
        self.assertFalse(Path(calls[0].args[4]).exists())
        self.assertEqual(Path(calls[1].args[4]).read_bytes(), b"test")

        # Reload the actual temporary config.yaml and data.yaml checkpoint.
        self.app.update_config()
        self.app.load_config()
        restored = self.app.chat_download_config["source"]
        self.assertEqual(restored.last_read_message_id, 10)
        self.assertEqual(restored.ids_to_retry, [8])
        self.app.download_failed = False
        self.engine.download.side_effect = self.engine.save
        await self.run_batch()
        self.assertFalse(self.app.download_failed)
        self.engine.messages.assert_awaited_once_with(SRC, [8])
        calls = self.engine.download.await_args_list
        self.assertEqual([call.args[1] for call in calls], [8, 9, 8])
        self.assertEqual(Path(calls[-1].args[4]).read_bytes(), b"test")
        self.app.update_config()
        self.app.load_config()
        restored = self.app.chat_download_config["source"]
        self.assertEqual(restored.ids_to_retry, [])
        self.assertEqual(restored.last_read_message_id, 10)

    async def test_invalid_lookup_only_defers_bad_ids_and_keeps_scanning(self) -> None:
        def lookup(peer: int, ids: list[int]) -> list:
            if 5 in ids:
                raise Error("MESSAGE_IDS_EMPTY")
            if 7 in ids:
                raise Error("message_id_invalid")
            return self.engine.lookup_ids(peer, ids)

        self.config.ids_to_retry = [4, 5, 6, 7]
        self.app.update_config()
        self.app.load_config()
        self.engine.messages.side_effect = lookup
        self.engine.download.side_effect = self.engine.save
        self.engine.content = [row(i) for i in (4, 6, 8, 9)]
        await self.run_batch()
        self.assertFalse(self.app.download_failed)
        calls = self.engine.download.await_args_list
        self.assertEqual([call.args[1] for call in calls], [4, 6, 8, 9])
        self.app.update_config()
        self.app.load_config()
        restored = self.app.chat_download_config["source"]
        self.assertEqual(restored.last_read_message_id, 10)
        self.assertEqual(restored.ids_to_retry, [5, 7])

        self.engine.content.extend([row(5), row(7)])
        self.engine.messages.side_effect = self.engine.lookup_ids
        await self.run_batch()
        self.assertEqual([call.args[1] for call in calls], [4, 6, 8, 9, 5, 7])
        self.app.update_config()
        self.app.load_config()
        restored = self.app.chat_download_config["source"]
        self.assertEqual(restored.last_read_message_id, 10)
        self.assertEqual(restored.ids_to_retry, [])

    async def test_missing_retries_are_visible_across_restarts_and_recovery(self):
        registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(registry.close)
        self.config.ids_to_retry = [4, 5]
        self.app.update_config()
        self.app.load_config()
        self.engine.content = []
        self.engine.messages.side_effect = Error("message_ids_empty")
        await self.run_batch()
        job = self.app.chat_download_config["source"].node.web_job
        snapshot = job.snapshot()
        self.assertEqual(snapshot["state"], "done")
        self.assertEqual(snapshot["pendingRetry"], 2)
        self.assertEqual(
            snapshot["results"], dict(saved=0, filtered=0, existing=0, failed=0)
        )
        self.assertFalse(self.app.download_failed)
        self.app.update_config()
        self.app.load_config()
        self.assertEqual(self.app.chat_download_config["source"].ids_to_retry, [4, 5])
        self.assertEqual(registry.ledger.get(job.history)["pendingRetry"], 2)

        self.engine.messages.side_effect = self.engine.lookup_ids
        self.engine.content = [row(4), row(5)]
        await self.run_batch()
        recovered = self.app.chat_download_config["source"].node.web_job
        self.assertEqual(recovered.snapshot()["pendingRetry"], 0)
        self.assertEqual(registry.ledger.counts(recovered.history)["saved"], 2)
        self.assertEqual(registry.ledger.get(job.history)["pendingRetry"], 2)

    async def test_missing_retries_inside_scan_respect_its_limit_and_end(self):
        self.engine.content = [row(9), row(11)]
        rule = self.rule(limit=1)
        rule.ids_to_retry = [8, 9, 10, 12, 13]
        await self.run_batch()
        self.assertEqual(rule.node.pending_retry_ids, {8})
        self.engine.messages.assert_not_awaited()
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [8, 10, 12, 13])
        rule.limit = 0
        await self.run_batch()
        self.assertEqual(rule.node.pending_retry_ids, {8, 10, 12})
        self.engine.messages.assert_awaited_once_with(SRC, [8])

    async def test_unrelated_lookup_errors_do_not_split_or_discard_retries(self) -> None:
        for code in ("channel_private", "query_failed", "flood_wait", "rpc_bad_request"):
            with self.subTest(code=code):
                self.engine.messages.reset_mock()
                self.engine.messages.side_effect = Error(code)
                with self.assertRaisesRegex(Error, code):
                    await self.client.get_messages(SRC, [4, 5])
                self.engine.messages.assert_awaited_once_with(SRC, [4, 5])

    async def test_bot_scan_error_drains_downloads_already_in_the_queue(self):
        handler = self.attach_bot()
        registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(registry.close)
        self.engine.download.side_effect = self.engine.save

        async def interrupted(*args, **kwargs):
            for message in self.engine.content:
                yield message
            raise TimeoutError()

        self.engine.history = interrupted
        self.transfers.slots = 2
        self.addCleanup(set_download_state, get_download_state())
        set_download_state(DownloadState.StopDownload)
        async with asyncio.timeout(5):
            await bot.download_from_bot(
                self.bot, self.command("/download https://t.me/source 8 12")
            )
            await asyncio.gather(*handler.producers)
            (node,) = handler.task_node.values()
            self.assertEqual(node.total_task, 2)
            self.engine.download.assert_not_awaited()
            set_download_state(DownloadState.Downloading)
            await self.transfers.join()
        self.assertEqual(self.engine.download.await_count, 2)
        self.assertTrue(node.is_finish())
        self.assertEqual(node.web_job.state, "failure")
        self.assertEqual(node.web_job.snapshot()["results"]["saved"], 2)
        self.assertIn("TimeoutError", self.bot.edit_message_text.await_args.args[2])
        self.assertEqual(self.config.ids_to_retry, [])

    async def test_web_history_separates_failed_and_saved_messages(self):
        self.app.enable_web = True
        registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(registry.close)
        # Web mode stays resident, so wait for the transfer queue only.
        async with asyncio.timeout(5):
            await md.download_all_chat(self.client)
            await self.transfers.join()
        job = self.config.node.web_job
        snapshot = job.snapshot()
        self.assertEqual(snapshot["state"], "failure")
        self.assertEqual(
            snapshot["results"], dict(saved=1, failed=1, filtered=0, existing=0)
        )
        for status, mid in (("failed", 8), ("saved", 9)):
            page = await registry.dispatch(
                "history", dict(action="page", history=job.history, status=status)
            )
            self.assertEqual([item["id"] for item in page["items"]], [mid])
