"""Offline Web requests through the real producer, queue and restart journal."""

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import media_downloader as md
from module.web_login import WebError
from module.web_tasks import Job, TaskRegistry
from module.web_transfers import WebTransfers
from tests.test_user_ipc import SRC, IpcFixture


class _HistoryFixture(IpcFixture):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.connected()
        self.open()
        ignored = await self.create(peer=SRC, msg=8, filter="id > 8")
        await ignored.runner
        self.assertEqual(ignored.snapshot()["results"]["filtered"], 1)
        self.retry = dict(
            action="retry", history=ignored.history, confirm=True, ids=[8], key=uuid4().hex
        )
        self.link = dict(link="https://t.me/source/8", key=uuid4().hex)

    def open(self) -> None:
        self.tasks = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.tasks
        self.addAsyncCleanup(self.tasks.close)

    async def restart(self) -> Job:
        await self.tasks.close()
        md.queue = asyncio.Queue(10)
        self.open()
        await self.tasks.start()
        (job,) = self.tasks.jobs.values()
        return job

    async def create(self, **fields: Any) -> Job:
        response = await self.tasks.dispatch(
            "create", {"key": uuid4().hex, "kind": "download", **fields}
        )
        return self.tasks.jobs[response["id"]]

    def pause(self, job: Job) -> None:
        self.tasks.control(dict(id=job.id, action="pause", version=job.snapshot()["version"]))

    async def retry_history(self, **fields: Any) -> dict:
        return await self.tasks.dispatch("history", dict(self.retry, **fields))


class HistoryRecoveryTests(_HistoryFixture):
    async def test_link_and_history_retry_of_one_file_save_it_once(self):
        """They are separate tasks. The second one finds the finished file."""
        queue = self.app.web_transfers = WebTransfers(
            2, lambda message, node: md.consume_download(self.client, message, node)
        )
        worker = asyncio.create_task(queue.run())
        link = await self.create(**self.link)
        numeric = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        self.assertIsNot(link, numeric)
        async with asyncio.timeout(3):
            await asyncio.gather(link.runner, numeric.runner)
            await queue.join()
        queue.close()
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.app.web_transfers = None
        self.assertEqual([link.state, numeric.state], ["done", "done"])
        self.assertEqual([link.node.success_download_task, numeric.node.success_download_task], [1, 0])
        files = [path for path in (self.root / "files").rglob("*") if path.is_file()]
        self.assertEqual(len(files), 1)

    async def test_explicit_new_archive_recovers_after_settings_reload(self):
        archive = dict(mode="id", order=["topic", "media_type"])
        job = await self.create(**self.link, archive=archive)
        self.pause(job)
        self.app.file_path_prefix = archive["order"]
        self.app.topic_folder_format = "id"
        restored = await self.restart()
        self.assertEqual(restored.state, "paused")
        self.assertEqual(restored.node.archive, archive)
        self.app.media_types = ["video"]
        self.assertEqual((await self.restart()).error, "recovery_changed")

    async def test_duplicate_folder_yaml_is_left_untouched_across_restart(self):
        config = Path(self.app.config_file)
        original = b"# keep\nfile_path_prefix: [chat_title, media_type, chat_title]\n"
        config.write_bytes(original)
        self.app.load_config()
        job = await self.create(**self.link)
        self.pause(job)
        self.app.load_config()
        restored = await self.restart()
        self.assertEqual(restored.state, "paused")
        self.assertEqual(restored.node.archive["order"], ["chat_title", "media_type"])
        self.assertIs(await self.create(**self.link), restored)
        self.assertEqual(config.read_bytes(), original)

    async def test_different_filter_topic_and_archive_remain_distinct(self):
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        for fields in (
            dict(filter="id == 8"),
            dict(archive=dict(order=["media_type"], mode="id")),
        ):
            other = await self.create(peer=SRC, msg=8, **fields)
            self.assertIsNot(other, job)
            await other.runner
        link = await self.create(**self.link)
        self.assertIsNot(await self.create(link="https://t.me/source/41/8"), link)

    async def test_shutdown_during_topic_check_does_not_accept_a_key(self):
        self.engine.forums.add(SRC)
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        db = self.client.journal.db
        keys = db.execute("SELECT * FROM web_download_keys").fetchall()

        async def close_during_lookup(key, **kwargs):
            await self.tasks.close()
            return self.engine.resolve(key, **kwargs)

        with patch.object(self.engine, "resolve_chat", side_effect=close_during_lookup):
            with self.assertRaisesRegex(WebError, "not_ready"):
                await self.create(**self.link, topicSource=SRC)
        self.assertEqual(md.queue.qsize(), 1)
        self.assertEqual(db.execute("SELECT * FROM web_download_keys").fetchall(), keys)

    async def test_changed_policy_is_not_a_successful_history_retry(self):
        job = await self.create(peer=SRC, msg=8)
        await job.runner
        self.pause(job)
        self.app.media_types = ["video"]
        blocked = await self.restart()
        self.assertEqual(blocked.error, "recovery_changed")
        self.assertEqual(await self.retry_history(), dict(ids=[], failed=[8]))
        self.assertEqual(await self.retry_history(), dict(ids=[], failed=[8]))
        self.assertEqual(blocked.pending.blocked, "recovery_changed")
        self.assertTrue(md.queue.empty())

    async def test_known_history_key_rechecks_blocked_intent(self):
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        self.pause(job)
        self.app.media_types = ["video"]
        blocked = await self.restart()
        self.assertEqual(blocked.error, "recovery_changed")
        self.assertEqual(await self.retry_history(), dict(ids=[], failed=[8]))
        self.assertTrue(md.queue.empty())

    async def test_blocked_task_waits_for_an_explicit_retry(self):
        job = await self.create(peer=SRC, msg=8)
        await job.runner
        self.pause(job)
        self.app.media_types = ["video"]
        blocked = await self.restart()
        self.assertEqual(await self.retry_history(), dict(ids=[], failed=[8]))
        self.assertEqual(blocked.error, "recovery_changed")
        self.assertTrue(md.queue.empty())
        result = self.tasks.control(
            dict(id=blocked.id, version=blocked.snapshot()["version"], action="retry")
        )
        replacement = self.tasks.jobs[result["id"]]
        await replacement.runner
        self.assertEqual(await self.retry_history(), dict(ids=[replacement.id], failed=[]))
        self.assertEqual(md.queue.qsize(), 1)
