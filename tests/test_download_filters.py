"""Exercise real Web producers, queue accounting, filters and SQLite together offline."""

from uuid import uuid4
from unittest.mock import patch

import media_downloader as md
from module.web_login import WebError
from module.web_settings import apply_patch, _view
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import IpcFixture, SRC, row, settings


class WebFilterTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.tasks = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.tasks
        self.addAsyncCleanup(self.tasks.close)

    async def produce(self, **params):
        spec = dict(kind="download", peer="source", key=uuid4().hex, **params)
        response = await self.tasks.dispatch("create", spec)
        job = self.tasks.jobs[response["id"]]
        await job.runner
        self.assertIsNone(job.error)
        return job

    async def drain(self):
        while not md.queue.empty():
            message, node = md.queue.get_nowait()
            await md.consume_download(self.client, message, node)
            md.queue.task_done()

    async def test_channel_counts_explanations_and_retry(self):
        rule = self.rule()
        self.engine.content = [
            row(8),
            row(9, "audio"),
            row(10),
            row(11, text="广告"),
            row(12, "photo"),
        ]
        self.engine.content[2]["media"]["size"] = 120 * 1024**2
        expr = (
            "(media_type == 'photo' || media_type == 'video') "
            "&& file_size <= 100MB && caption != r'(?s).*广告.*'"
        )
        job = await self.produce(range="channel", confirm=True, filter=expr)
        self.assertEqual(md.queue.qsize(), 2)
        self.assertFalse(job.node.is_finish())
        await self.drain()
        self.assertEqual(job.state, "done")
        snap = job.snapshot()
        self.assertEqual(snap["skipped"], 3)
        self.assertEqual(
            snap["results"], dict(saved=2, filtered=3, existing=0, failed=0)
        )
        page = self.tasks.ledger.page(job.history, "filtered")
        self.assertEqual(page["reasons"], dict(type=1, size=1, keyword=1))
        self.assertEqual(page["items"][1]["detail"], "file_size <= 100MB")
        self.assertEqual(rule.last_read_message_id, 8)
        self.assertFalse((self.root / "data.yaml").exists())
        result = await self.tasks.dispatch(
            "history",
            dict(
                action="retry",
                history=job.history,
                confirm=True,
                ids=[9],
                key=uuid4().hex,
            ),
        )
        retry = self.tasks.jobs[result["ids"][0]]
        await retry.runner
        await self.drain()
        self.assertEqual(retry.snapshot()["results"]["saved"], 1)
        self.assertEqual(job.snapshot()["results"], snap["results"])

    async def test_whole_scan_rejects_all_without_queueing(self):
        job = await self.produce(
            range="channel", confirm=True, filter="file_size > 100MB"
        )
        self.assertTrue(md.queue.empty())
        self.assertEqual(job.state, "done")
        self.assertEqual(job.snapshot()["results"]["filtered"], 1)

    async def test_single_filter_existing_and_unfiltered_compatibility(self):
        rejected = await self.produce(msg=8, filter="file_size > 1MB")
        self.assertEqual(rejected.state, "done")
        self.assertIsNone(rejected.pending)
        self.assertEqual(rejected.snapshot()["results"]["filtered"], 1)
        self.assertTrue(md.queue.empty())
        first = await self.produce(msg=8)
        await self.drain()
        self.assertEqual(first.snapshot()["results"]["saved"], 1)
        another = await self.produce(msg=8, filter="file_size < 1MB")
        await self.drain()
        self.assertEqual(another.snapshot()["results"]["existing"], 1)

    async def test_failed_storage_does_not_cancel_download(self):
        with patch.object(self.tasks.ledger, "start", side_effect=OSError):
            job = await self.produce(msg=8)
            await self.drain()
        self.assertEqual(job.state, "done")
        self.assertIsNone(job.history)

    async def test_interrupted_scan_can_drain_before_allowing_retry(self):
        async def interrupted(*args, **kwargs):
            yield row(8)
            raise RuntimeError("page unavailable")

        self.engine.history = interrupted
        job = await self.produce(range="channel", confirm=True)
        self.assertFalse(md.queue.empty())
        self.assertNotIn("retry", job.snapshot()["actions"])
        self.assertIn("pause", job.snapshot()["actions"])
        await self.drain()
        self.assertEqual(job.state, "failure")
        self.assertIn("retry", job.snapshot()["actions"])
        self.assertEqual(job.snapshot()["results"]["saved"], 1)

    async def test_immediate_retry_after_failed_transfer(self):
        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8)
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        await job.runner
        with patch.object(md, "download_task", side_effect=RuntimeError("test error")):
            await self.drain()
        self.assertEqual(job.snapshot()["results"]["failed"], 1)
        request = dict(
            action="retry", history=job.history, confirm=True, ids=[8], key=uuid4().hex
        )
        response = await self.tasks.dispatch("history", request)
        retry = self.tasks.jobs[response["ids"][0]]
        self.assertNotEqual(retry.id, job.id)
        await retry.runner
        await self.drain()
        self.assertEqual(retry.snapshot()["results"]["saved"], 1)
        self.assertEqual(await self.tasks.dispatch("history", request), response)

    async def test_single_rule_survives_restart(self):
        expression = "file_size < 1MB"
        job = await self.produce(msg=8, filter=expression)
        self.assertIsNotNone(job.pending)
        await self.tasks.close()
        md.queue.get_nowait()
        md.queue.task_done()
        restored = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(restored.close)
        await restored.start()
        (job,) = restored.jobs.values()
        await job.runner
        self.assertTrue(job.recovered)
        self.assertEqual(job.expression, expression)
        await self.drain()
        self.assertEqual(job.snapshot()["results"]["saved"], 1)

    async def test_invalid_or_ambiguous_request_cannot_scan(self):
        for changes in [
            dict(range="channel"),
            dict(range="channel", confirm=True, msg=7),
            dict(range="channel", confirm=1),
            dict(range="other"),
            dict(msg=8, filter="bad_name > 1"),
            dict(msg=8, filter=[]),
            dict(msg=8, filter="x" * 2049),
        ]:
            with self.subTest(changes=changes), self.assertRaises(WebError):
                await self.produce(**changes)
        self.assertFalse(self.tasks.jobs)

    def test_bot_rule_only_updates_the_requested_key(self):
        doc = settings(unknown="kept")
        original = doc.copy()
        expr = "file_size >= 5MB"
        apply_patch(doc, {"botFilter": expr})
        self.assertEqual(_view(doc)["botFilter"], expr)
        self.assertEqual(doc, dict(original, bot_download_filter=expr))
        apply_patch(doc, {"botFilter": ""})
        self.assertEqual(doc, original)
