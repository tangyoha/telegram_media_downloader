"""Offline Web requests through the real producer, queue and restart journal."""

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from tmd_grammers import DownloadCancelled, Journal

import media_downloader as md
from module.download_stat import get_download_state, set_download_state
from module.web_login import WebError
from module.web_tasks import Job, TaskRegistry
from module.web_transfers import WebTransfers
from tests.test_user_ipc import DST, SRC, IpcFixture, row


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


class PausedAliasTests(_HistoryFixture):
    async def asyncSetUp(self) -> None:
        self.enterContext(patch("tests.test_user_ipc.Log", Journal))
        self.addCleanup(set_download_state, get_download_state())
        await super().asyncSetUp()

    async def resolving_link(self) -> tuple[Job, asyncio.Event]:
        resolving, proceed = asyncio.Event(), asyncio.Event()

        async def resolve(key: str | int, **kwargs: Any) -> dict:
            if key == "source":
                resolving.set()
                await proceed.wait()
            return self.engine.resolve(key, **kwargs)

        self.engine.resolve_chat.side_effect = resolve
        link = await self.create(**self.link)
        await asyncio.wait_for(resolving.wait(), 2)
        return link, proceed

    async def resolving_aliases(self) -> tuple[Job, Job, asyncio.Event]:
        link, proceed = await self.resolving_link()
        self.pause(link)
        numeric = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        return link, numeric, proceed

    async def paused_aliases(self) -> tuple[Job, Job]:
        transferring, pause = asyncio.Event(), asyncio.Event()

        async def transfer(*args: Any, **kwargs: Any) -> Any:
            if transferring.is_set():
                return await self.engine.save(*args, **kwargs)
            kwargs["progress"](2, 4)
            transferring.set()
            await pause.wait()
            self.assertTrue(kwargs["cancelled"]())
            raise DownloadCancelled("cancelled")

        self.engine.download.side_effect = transfer
        self.queue = self.app.web_transfers = WebTransfers(
            1, lambda message, node: md.consume_download(self.client, message, node)
        )
        self.worker = asyncio.create_task(self.queue.run())
        self.addAsyncCleanup(self.close_worker)
        async with asyncio.timeout(2):
            link, numeric, proceed = await self.resolving_aliases()
            await numeric.runner
            await transferring.wait()
            self.pause(numeric)
            pause.set()
            proceed.set()
            await asyncio.sleep(0)
        self.assertEqual(link.resolved, numeric.resolved)
        self.assertIsNone(link.pending.source)
        self.assertIsNotNone(numeric.pending.source)
        self.assertIsNotNone(numeric.pending.output)
        self.assertEqual(list(numeric.pause_snapshot()), [(numeric.pending.token, 2, 4)])
        return link, numeric

    async def close_worker(self) -> None:
        self.queue.close()
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)
        self.app.web_transfers = None

    async def resume(self, job: Job) -> dict:
        return await self.tasks.dispatch(
            "control", dict(action="resume", id=job.id, version=job.snapshot()["version"])
        )

    async def test_stop_releases_history_retry_before_name_lookup_returns(self) -> None:
        link, proceed = await self.resolving_link()
        retry = asyncio.create_task(self.retry_history())
        await asyncio.sleep(0)
        self.assertFalse(retry.done())
        await self.tasks.dispatch(
            "control", dict(id=link.id, action="stop", version=link.snapshot()["version"])
        )
        response = await asyncio.wait_for(retry, 2)
        (jid,) = response["ids"]
        numeric = self.tasks.jobs[jid]
        self.assertIsNot(numeric, link)
        self.assertEqual(link.state, "stopped")
        self.assertFalse(link.runner.done())
        proceed.set()
        await asyncio.wait_for(asyncio.gather(link.runner, numeric.runner), 2)
        self.assertIsNone(link.history)
        self.assertEqual(md.queue.qsize(), 1)

    async def test_stop_releases_the_resume_that_started_the_lookup(self) -> None:
        link = await self.create(**self.link)
        self.pause(link)
        numeric = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await numeric.runner
        self.pause(numeric)
        started, release = asyncio.Event(), asyncio.Event()

        async def resolve(key: str | int, **kwargs: Any) -> dict:
            started.set()
            await release.wait()
            return self.engine.resolve(key, **kwargs)

        self.engine.resolve_chat.side_effect = resolve
        resume = asyncio.create_task(self.resume(link))
        await asyncio.wait_for(started.wait(), 2)
        try:
            await self.tasks.dispatch(
                "control", dict(id=link.id, action="stop", version=link.snapshot()["version"])
            )
            with self.assertRaisesRegex(WebError, "task_changed"):
                await asyncio.wait_for(resume, 2)
        finally:
            release.set()
        self.assertEqual([link.state, numeric.state], ["stopped", "paused"])
        self.assertEqual(md.queue.qsize(), 1)

    async def test_stop_releases_resume_sharing_the_producer_lookup(self) -> None:
        self.app.cloud_drive_config.enable_upload_file = True
        link, numeric, proceed = await self.resolving_aliases()
        await numeric.runner
        self.pause(numeric)
        resume = asyncio.create_task(self.resume(link))
        await asyncio.sleep(0)
        self.assertFalse(resume.done())
        await self.tasks.dispatch(
            "control", dict(id=link.id, action="stop", version=link.snapshot()["version"])
        )
        with self.assertRaisesRegex(WebError, "task_changed"):
            await asyncio.wait_for(resume, 2)
        proceed.set()
        await asyncio.wait_for(link.runner, 2)
        self.assertEqual([link.state, numeric.state], ["stopped", "paused"])
        self.assertEqual(md.queue.qsize(), 1)

    async def test_cloud_late_name_joins_waiting_download_before_upload(self) -> None:
        self.app.cloud_drive_config.enable_upload_file = True
        self.app.upload_file = AsyncMock(return_value=True)
        link, numeric, proceed = await self.resolving_aliases()
        await numeric.runner
        proceed.set()
        await asyncio.sleep(0)
        if link.id in self.tasks.jobs:
            await self.resume(link)
        await asyncio.wait_for(link.runner, 2)
        self.assertEqual(md.queue.qsize(), 1)
        self.assertIsNone(link.history)
        self.assertIs(await self.create(**self.link), numeric)
        self.assertEqual(await self.retry_history(), dict(ids=[numeric.id], failed=[]))
        await md.consume_download(self.client, *md.queue.get_nowait())
        self.engine.download.assert_awaited_once()
        self.app.upload_file.assert_awaited_once()
        self.assertEqual(numeric.state, "done")
        self.assertIsNone(self.client.journal.db.execute("SELECT 1 FROM web_downloads").fetchone())

    async def test_cloud_resume_keeps_verified_transfer_when_both_paused(self) -> None:
        self.app.cloud_drive_config.enable_upload_file = True
        link, numeric, proceed = await self.resolving_aliases()
        await numeric.runner
        self.pause(numeric)
        proceed.set()
        await asyncio.sleep(0)
        self.assertEqual([link.state, numeric.state], ["paused", "paused"])
        self.assertEqual((await self.resume(numeric))["id"], numeric.id)
        await asyncio.wait_for(link.runner, 2)
        self.assertNotIn(link.id, self.tasks.jobs)
        self.assertIs(await self.create(**self.link), numeric)
        self.assertEqual(md.queue.qsize(), 1)

    async def test_restart_keeps_verified_alias_and_paused_progress(self) -> None:
        _, numeric = await self.paused_aliases()
        await self.close_worker()
        self.engine.resolve_chat.reset_mock()
        for _ in range(2):
            recovered = await self.restart()
            self.assertEqual(recovered.state, "paused")
            self.assertEqual(recovered.pending.source, numeric.pending.source)
            self.assertEqual(recovered.pending.output, numeric.pending.output)
            self.assertEqual(recovered.pending.resolved_peer, SRC)
            self.assertEqual(recovered.pending.last_progress, (2, 4))
            self.assertTrue(recovered.snapshot()["restoredProgress"])
            self.tasks.requests.clear()
            self.assertIs(await self.create(**self.link), recovered)
            for key in (self.retry["key"], uuid4().hex):
                self.assertEqual(await self.retry_history(key=key), dict(ids=[recovered.id], failed=[]))
            with self.assertRaisesRegex(WebError, "idempotency_conflict"):
                await self.create(peer=SRC, msg=8, key=self.link["key"])
        self.engine.resolve_chat.assert_not_awaited()
        self.assertTrue(md.queue.empty())

    async def test_resume_link_wakes_the_existing_transfer_and_returns_its_id(self) -> None:
        link, numeric = await self.paused_aliases()
        result = await self.resume(link)
        await asyncio.wait_for(link.runner, 2)
        self.assertIn(numeric.state, ("active", "waiting", "done"))
        self.assertEqual(result["id"], numeric.id)
        self.assertNotIn(link.id, self.tasks.jobs)
        self.assertIs(await self.create(**self.link), numeric)
        await asyncio.wait_for(self.queue.join(), 2)
        self.assertEqual(numeric.state, "done")
        self.assertEqual(numeric.node.success_download_task, 1)
        self.assertEqual(self.engine.download.await_count, 2)

    async def test_resume_before_source_read_joins_without_waiting_for_transfer(self) -> None:
        link = await self.create(**self.link)
        self.pause(link)
        numeric = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await numeric.runner
        self.pause(numeric)
        self.engine.resolve_chat.reset_mock()
        result = await asyncio.wait_for(self.resume(link), 2)
        await asyncio.wait_for(link.runner, 2)
        self.assertEqual(result["id"], numeric.id)
        self.assertEqual(numeric.state, "waiting")
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(md.queue.qsize(), 1)

    async def test_resuming_verified_alias_retires_the_paused_duplicate(self) -> None:
        link, numeric = await self.paused_aliases()
        await self.resume(numeric)
        self.assertNotIn(link.id, self.tasks.jobs)
        await asyncio.wait_for(link.runner, 2)
        self.assertIs(await self.create(**self.link), numeric)
        await asyncio.wait_for(self.queue.join(), 2)
        self.assertEqual(numeric.state, "done")
        self.assertEqual(numeric.node.success_download_task, 1)

    async def test_numeric_resume_joins_resolved_link_before_numeric_lookup(self) -> None:
        link, numeric, proceed = await self.resolving_aliases()
        self.pause(numeric)
        proceed.set()
        await asyncio.sleep(0)
        self.assertEqual(link.node.source_id, SRC)
        self.assertIsNone(numeric.node.source_id)
        self.assertEqual((await self.resume(numeric))["id"], numeric.id)
        self.assertNotIn(link.id, self.tasks.jobs)
        self.tasks.requests.clear()
        self.engine.resolve_chat.reset_mock()
        self.assertIs(await self.create(**self.link), numeric)
        self.engine.resolve_chat.assert_not_awaited()
        await asyncio.wait_for(asyncio.gather(link.runner, numeric.runner), 2)
        self.assertEqual(md.queue.qsize(), 1)
        await md.consume_download(self.client, *md.queue.get_nowait())
        self.engine.download.assert_awaited_once()
        self.assertIsNone(self.client.journal.db.execute("SELECT 1 FROM web_downloads").fetchone())

    async def test_paused_link_resolves_after_numeric_resume(self) -> None:
        link, numeric, proceed = await self.resolving_aliases()
        self.pause(numeric)
        await asyncio.wait_for(self.resume(numeric), 2)
        proceed.set()
        await asyncio.wait_for(numeric.runner, 2)
        await md.consume_download(self.client, *md.queue.get_nowait())
        self.assertNotIn(link.id, self.tasks.jobs)
        await asyncio.wait_for(link.runner, 2)
        self.assertIs(await self.create(**self.link), numeric)
        self.assertIsNone(link.history)
        self.assertEqual(numeric.state, "done")
        self.assertTrue(md.queue.empty())
        self.engine.download.assert_awaited_once()

    async def test_concurrent_resume_returns_the_job_that_absorbed_the_link(self) -> None:
        link, numeric, proceed = await self.resolving_aliases()
        self.pause(numeric)
        unrelated = await self.create(peer=DST, msg=8)
        self.pause(unrelated)
        await self.resume(numeric)
        request = dict(id=link.id, action="resume", version=link.snapshot()["version"])
        waiting = asyncio.create_task(self.tasks.dispatch("control", request))
        await asyncio.sleep(0)
        self.assertFalse(waiting.done())
        proceed.set()
        result = await asyncio.wait_for(waiting, 2)
        self.assertEqual(result, {"ok": True, "id": numeric.id})
        await asyncio.wait_for(asyncio.gather(link.runner, numeric.runner), 2)
        self.assertNotIn(link.id, self.tasks.jobs)
        self.assertEqual(unrelated.state, "paused")
        self.assertIs(await self.create(**self.link), numeric)
        self.assertEqual(md.queue.qsize(), 1)
        await md.consume_download(self.client, *md.queue.get_nowait())
        self.engine.download.assert_awaited_once()
        self.assertEqual(numeric.state, "done")
        self.assertIsNone(link.history)
        # A later command for an ID which no longer exists must still fail.
        with self.assertRaisesRegex(WebError, "unknown_task"):
            await self.tasks.dispatch("control", request)

    async def test_resume_receipt_does_not_override_a_pause_after_merge(self) -> None:
        link, numeric, proceed = await self.resolving_aliases()
        self.pause(numeric)
        await self.resume(numeric)
        waiting = asyncio.create_task(self.resume(link))
        await asyncio.sleep(0)
        proceed.set()
        await asyncio.sleep(0)
        self.assertNotIn(link.id, self.tasks.jobs)
        self.pause(numeric)
        with self.assertRaisesRegex(WebError, "task_changed"):
            await asyncio.wait_for(waiting, 2)
        self.assertEqual(numeric.state, "paused")

    async def test_distinct_resolved_name_does_not_resume_a_paused_candidate(self) -> None:
        link = await self.create(link="https://t.me/target/8")
        self.pause(link)
        numeric = self.tasks.jobs[(await self.retry_history())["ids"][0]]
        await numeric.runner
        self.pause(numeric)
        self.engine.resolve_chat.reset_mock()
        self.engine.content = [row(8, chat=DST)]
        await self.resume(link)
        await asyncio.wait_for(link.runner, 2)
        self.engine.resolve_chat.assert_awaited_once()
        self.assertEqual(link.node.source_id, DST)
        self.assertEqual(numeric.state, "paused")
        self.assertEqual(md.queue.qsize(), 2)

    async def test_pending_resume_does_not_override_a_newer_pause(self) -> None:
        link, numeric, proceed = await self.resolving_aliases()
        await numeric.runner
        self.pause(numeric)
        self.engine.resolve_chat.reset_mock()
        cancelled = asyncio.create_task(self.resume(link))
        await asyncio.sleep(0)
        cancelled.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cancelled
        self.assertEqual([link.state, numeric.state], ["paused", "paused"])
        pending = asyncio.create_task(self.resume(link))
        await asyncio.sleep(0)
        await self.resume(numeric)
        self.pause(numeric)
        proceed.set()
        with self.assertRaisesRegex(WebError, "task_changed"):
            await asyncio.wait_for(pending, 2)
        self.assertEqual(numeric.state, "paused")
        self.engine.resolve_chat.assert_not_awaited()
        self.assertEqual(md.queue.qsize(), 1)

    async def test_alias_resume_respects_global_pause_and_unrelated_job(self) -> None:
        link, numeric = await self.paused_aliases()
        unrelated = await self.create(peer=DST, msg=9)
        self.pause(unrelated)
        self.tasks.control({"action": "pause_downloads"})
        self.assertEqual((await self.resume(link))["id"], numeric.id)
        await asyncio.wait_for(link.runner, 2)
        self.assertEqual(numeric.state, "waiting")
        self.assertEqual(unrelated.state, "paused")
        self.assertEqual(self.client.journal.db.execute(
            "SELECT paused,global_pause,done,total FROM web_downloads "
            "LEFT JOIN web_download_progress USING(owner,token) ORDER BY token"
        ).fetchall(), [(0, 1, 2, 4), (1, 1, None, None)])
        self.tasks.control({"action": "resume_downloads"})
        await asyncio.wait_for(self.queue.join(), 2)
        self.assertEqual(numeric.state, "done")
        self.assertEqual(unrelated.state, "paused")

    async def test_failed_alias_merge_leaves_both_paused(self) -> None:
        link, numeric = await self.paused_aliases()
        db = self.client.journal.db
        db.execute("""CREATE TRIGGER fail_alias BEFORE UPDATE OF paused ON web_downloads
                      BEGIN SELECT RAISE(ABORT, 'no space'); END""")
        with self.assertRaisesRegex(WebError, "recovery_storage"):
            await self.resume(link)
        self.assertEqual([link.state, numeric.state], ["paused", "paused"])
        self.assertEqual(db.execute("SELECT paused FROM web_downloads").fetchall(), [(1,), (1,)])
        self.assertEqual(db.execute("SELECT done,total FROM web_download_progress").fetchall(), [(2, 4)])
        self.tasks.requests.clear()
        self.assertIs(await self.create(**self.link), link)
        self.assertEqual(await self.retry_history(), dict(ids=[numeric.id], failed=[]))

    async def test_restart_combines_partial_pins_and_pause_in_either_order(self) -> None:
        link = await self.create(**self.link)
        await link.runner
        self.pause(link)
        alias = self.tasks.downloads.create(dict(link.request, peer=SRC), 3)
        alias.pin_source(SRC, await self.client.get_messages(SRC, 8))
        alias.pin_output(self.root / "video.mp4")
        self.tasks.downloads.set_pause(True, [(link.pending.token, 2, 4)], token=link.pending.token)
        for _ in range(2):
            recovered = await self.restart()
            self.assertEqual(recovered.state, "paused")
            self.assertEqual(recovered.tries, 3)
            self.assertEqual(recovered.pending.output, alias.output)
            self.assertEqual(recovered.pending.last_progress, (2, 4))
        self.tasks.downloads.create(link.request, 0)
        self.assertEqual((await self.restart()).pending.output, alias.output)

    async def test_conflicting_source_or_output_still_blocks_recovery(self) -> None:
        for field in ("source", "output"):
            with self.subTest(field=field):
                link = await self.create(**self.link)
                await link.runner
                link.pin_output(self.root / "video.mp4")
                self.pause(link)
                alias = self.tasks.downloads.create(dict(link.request, peer=SRC), 0)
                alias.pin_source(SRC, await self.client.get_messages(SRC, 8))
                alias.pin_output(self.root / "video.mp4")
                self.tasks.downloads.update(alias.token, **{field: b"x" * 32})
                for _ in range(2):
                    recovered = await self.restart()
                    self.assertEqual(recovered.error, "recovery_changed")
                    self.assertEqual(await self.retry_history(), dict(ids=[], failed=[8]))
                    self.assertTrue(md.queue.empty())
                self.tasks.control(dict(
                    id=recovered.id, version=recovered.snapshot()["version"], action="remove"
                ))


class HistoryRecoveryTests(_HistoryFixture):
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
