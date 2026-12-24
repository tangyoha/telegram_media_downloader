"""Offline Web requests through the real producer, queue and restart journal."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import media_downloader as md
from module.web_login import WebError
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import DST, SRC, IpcFixture, row


class HistoryRecoveryTests(IpcFixture):
    async def asyncSetUp(self):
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

    def open(self):
        self.tasks = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.tasks
        self.addAsyncCleanup(self.tasks.close)

    async def restart(self):
        await self.tasks.close()
        md.queue = asyncio.Queue(10)
        self.open()
        await self.tasks.start()
        (job,) = self.tasks.jobs.values()
        return job

    async def create(self, **fields):
        response = await self.tasks.dispatch(
            "create", {"key": uuid4().hex, "kind": "download", **fields}
        )
        return self.tasks.jobs[response["id"]]

    def pause(self, job):
        self.tasks.control(dict(id=job.id, action="pause", version=job.snapshot()["version"]))

    async def retry_history(self, **fields):
        return await self.tasks.dispatch("history", dict(self.retry, **fields))

    async def test_pending_message_read_cannot_bypass_recovery_with_a_fresh_key(self):
        entered = asyncio.Event()

        async def read(*args):
            entered.set()
            await asyncio.Event().wait()

        with patch.object(self.client, "get_messages", side_effect=read):
            job = await self.create(**self.link)
            await asyncio.wait_for(entered.wait(), 2)
            self.assertEqual(await self.retry_history(), dict(ids=[job.id], failed=[]))
            self.pause(job)
            self.app.media_types = ["video"]
            restored = await self.restart()
        self.assertEqual(restored.error, "recovery_changed")
        for key in (self.retry["key"], uuid4().hex):
            self.assertEqual(await self.retry_history(key=key), dict(ids=[], failed=[8]))
        self.assertTrue(md.queue.empty())

    async def test_pausing_before_resolution_wakes_inflight_retry(self):
        asyncio.get_running_loop().call_soon(lambda: self.pause(job))
        job = await self.create(**self.link)
        async with asyncio.timeout(1):
            response = await self.retry_history()
        self.assertEqual(job.state, "paused")
        self.assertNotIn(job.id, response["ids"])
        self.assertEqual(len(response["ids"]), 1)

    async def test_upgrade_recovers_pinned_source_without_metadata_lookup(self):
        job = await self.create(**self.link)
        await job.runner
        job.pin_output(self.root / "output.mp4")
        self.pause(job)
        self.client.journal.db.execute("UPDATE web_downloads SET resolved_peer=NULL")
        self.engine.resolve_chat.reset_mock()
        restored = await self.restart()
        self.assertEqual(await self.retry_history(), dict(ids=[restored.id], failed=[]))
        self.engine.resolve_chat.assert_not_awaited()
        self.assertEqual(restored.pending.source, job.pending.source)
        self.assertEqual(restored.pending.output, job.pending.output)
        self.tasks.control(dict(id=restored.id, action="resume", version=restored.snapshot()["version"]))
        await restored.runner
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(md.queue.qsize(), 1)

    async def test_duplicate_blocked_aliases_allow_explicit_retry(self):
        job = await self.create(**self.link)
        await job.runner
        self.tasks.downloads.create(dict(job.request, peer=SRC), 0)
        self.app.media_types = ["video"]
        await self.tasks.close()
        md.queue = asyncio.Queue(10)
        self.open()
        await self.tasks.start()
        blocked = next(iter(self.tasks.jobs.values()))
        self.assertEqual(blocked.error, "recovery_changed")
        result = self.tasks.control(
            dict(id=blocked.id, version=blocked.snapshot()["version"], action="retry")
        )
        replacement = self.tasks.jobs[result["id"]]
        await replacement.runner
        self.assertEqual(md.queue.qsize(), 1)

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

    async def test_resolved_link_reuses_history_key_across_restart(self):
        job = await self.create(**self.link)
        await job.runner
        self.assertEqual(job.node.source_id, SRC)
        self.assertEqual(await self.retry_history(), dict(ids=[job.id], failed=[]))
        self.assertEqual(md.queue.qsize(), 1)
        self.pause(job)
        restored = await self.restart()
        self.assertEqual(restored.state, "paused")
        self.assertIs(await self.create(**self.link), restored)
        self.assertEqual(await self.retry_history(), dict(ids=[restored.id], failed=[]))
        self.assertEqual(
            await self.retry_history(key=uuid4().hex), dict(ids=[restored.id], failed=[])
        )
        self.tasks.requests.clear()
        self.assertIs(await self.create(**self.link), restored)
        self.assertEqual(await self.retry_history(), dict(ids=[restored.id], failed=[]))
        self.assertTrue(md.queue.empty())
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            await self.create(key=self.link["key"], peer=DST, msg=8)

    async def test_history_first_then_link_checks_source_and_keeps_both_keys(self):
        result = await self.retry_history()
        job = self.tasks.jobs[result["ids"][0]]
        await job.runner
        self.engine.resolve_chat.reset_mock()
        self.assertIs(await self.create(**self.link), job)
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(md.queue.qsize(), 1)
        self.pause(job)
        restored = await self.restart()
        self.assertIs(await self.create(**self.link), restored)
        self.assertEqual(await self.retry_history(), dict(ids=[restored.id], failed=[]))

    async def test_concurrent_retry_waits_for_the_original_source_only(self):
        entered, proceed = asyncio.Event(), asyncio.Event()

        async def resolve(key, **kwargs):
            entered.set()
            await proceed.wait()
            return self.engine.resolve(key, **kwargs)

        self.engine.resolve_chat = AsyncMock(side_effect=resolve)
        job = await self.create(**self.link)
        await asyncio.wait_for(entered.wait(), 2)
        retry = asyncio.create_task(self.retry_history())
        await asyncio.sleep(0)
        proceed.set()
        self.assertEqual(await asyncio.wait_for(retry, 2), dict(ids=[job.id], failed=[]))
        await job.runner
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(md.queue.qsize(), 1)

    async def test_cancelled_history_wait_does_not_cancel_the_download(self):
        entered, proceed = asyncio.Event(), asyncio.Event()

        async def resolve(key, **kwargs):
            entered.set()
            await proceed.wait()
            return self.engine.resolve(key, **kwargs)

        self.engine.resolve_chat = AsyncMock(side_effect=resolve)
        job = await self.create(**self.link)
        await asyncio.wait_for(entered.wait(), 2)
        retry = asyncio.create_task(self.retry_history())
        await asyncio.sleep(0)
        retry.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await retry
        proceed.set()
        await job.runner
        self.assertEqual(await self.retry_history(), dict(ids=[job.id], failed=[]))
        self.assertEqual(md.queue.qsize(), 1)

    async def test_unresolved_paused_name_is_not_assumed_to_be_the_same_chat(self):
        other = await self.create(link="https://t.me/target/8")
        self.pause(other)
        self.engine.resolve_chat.reset_mock()
        job = self.tasks.jobs[(await asyncio.wait_for(self.retry_history(), 2))["ids"][0]]
        await job.runner
        self.assertIsNot(job, other)
        self.assertEqual(other.state, "paused")
        self.engine.resolve_chat.assert_awaited_once_with(SRC, linked=False)

    async def test_late_source_resolution_does_not_enqueue_a_second_copy(self):
        link = await self.create(**self.link)
        self.pause(link)
        current = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await current.runner
        self.tasks.control(dict(id=link.id, action="resume", version=link.snapshot()["version"]))
        await link.runner
        self.assertEqual(md.queue.qsize(), 1)
        self.assertIs(await self.create(**self.link), current)
        self.pause(current)
        restored = await self.restart()
        self.assertIs(await self.create(**self.link), restored)
        self.assertEqual(await self.retry_history(), dict(ids=[restored.id], failed=[]))

    async def test_reassigned_username_does_not_inherit_numeric_source(self):
        pinned = await self.create(peer="source", msg=8, filter="id > 10")
        await pinned.runner
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        self.engine.lookup["source"] = DST
        with self.assertRaisesRegex(WebError, "configured_peer_changed"):
            await self.create(**self.link)
        self.assertEqual(md.queue.qsize(), 1)

    async def test_distinct_peer_is_resolved_once_and_enqueued_separately(self):
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        self.engine.resolve_chat.reset_mock()
        self.engine.content = [row(8, chat=DST)]
        other = await self.create(link="https://t.me/target/8")
        await other.runner
        self.assertIsNot(job, other)
        self.assertEqual(other.node.source_id, DST)
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(md.queue.qsize(), 2)

    async def test_different_filter_topic_and_archive_remain_distinct(self):
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        for fields in (
            dict(filter="id == 8"),
            dict(link="https://t.me/source/41/8"),
            dict(archive=dict(order=["media_type"], mode="id")),
        ):
            body = {"link": self.link["link"], **fields}
            other = await self.create(**body)
            self.assertIsNot(other, job)
            await other.runner

    async def test_shutdown_during_alias_lookup_does_not_accept_a_key(self):
        job = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await job.runner
        db = self.client.journal.db
        keys = db.execute("SELECT * FROM web_download_keys").fetchall()

        async def close_during_lookup(key, **kwargs):
            await self.tasks.close()
            return self.engine.resolve(key, **kwargs)

        with patch.object(self.engine, "resolve_chat", side_effect=close_during_lookup):
            with self.assertRaisesRegex(WebError, "not_ready"):
                await self.create(**self.link)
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

    async def test_verified_alias_stays_blocked_until_explicit_task_retry(self):
        job = await self.create(**self.link)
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
