"""Offline batch completion and Web receipts after an invalid message (#283)."""

import asyncio
from pathlib import Path

import media_downloader as md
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
            await md.download_all_chat(self.client)
            await md.run_until_all_task_finish()
        self.assertTrue(self.app.is_running)
        self.assertFalse(self.worker.done())
        self.assertTrue(self.app.chat_download_config["source"].node.is_finish())

    async def test_invalid_message_finishes_batch_and_only_failure_is_retried(self):
        await self.run_batch()
        node = self.config.node
        self.assertTrue(self.app.download_failed)
        self.assertEqual((node.total_task, node.total_download_task), (2, 2))
        self.assertEqual(
            (node.failed_download_task, node.success_download_task), (1, 1)
        )
        self.assertEqual((self.config.total_task, self.config.finish_task), (2, 2))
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
