"""Exercise the restart boundary against a real account-bound SQLite journal."""

import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import media_downloader as md
from tmd_grammers import DownloadCancelled
from module.user_client import RustUserClient
from module.user_message import UserMessage
from tests.test_user_ipc import row
from module.app import DownloadStatus, TaskNode
from module.download_stat import (
    DownloadState,
    begin_download,
    get_download_state,
    record_download_progress,
    set_download_state,
)
from module.web_downloads import WebDownloads, digest, task_fingerprint
from module.web_login import WebError
from module.web_tasks import TaskRegistry
from tests.web_fixture import Client, enqueue


def request(mid=354):
    return dict(kind="download", key=uuid.uuid4().hex, peer="minios_news", msg=mid)


class TestDownloadRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(set_download_state, get_download_state())
        set_download_state(DownloadState.Downloading)
        self.app = NS(
            is_running=True,
            save_path=str(self.root / "files"),
            cloud_drive_config=NS(enable_upload_file=False),
            skipped_ids=lambda *peers: set(),
        )
        self.enterContext(patch.object(md, "app", self.app))
        self.message = NS(
            chat=NS(id=-1001122, title="Original"),
            original_text="private caption",
            id=354,
            empty=False,
            media_info=NS(
                kind="document",
                media_id="document:35",
                file_size=700,
                file_name="private.dat",
            ),
        )
        self.open()
        self.addAsyncCleanup(self.close)

    def open(self):
        self.app.is_running = True
        self.client = Client(self.root)
        self.client.get_messages = AsyncMock(return_value=self.message)
        self.client.configured_chat = AsyncMock(wraps=self.client.configured_chat)
        self.db = self.client.journal.db
        self.queue = AsyncMock(side_effect=enqueue)
        self.r = TaskRegistry(self.app, self.client, self.queue, None)

    async def close(self):
        self.app.is_running = False
        await self.r.close()
        self.client.journal.close()

    async def restart(self):
        await self.close()
        set_download_state(DownloadState.Downloading)
        self.open()
        await self.r.start()
        await asyncio.sleep(0)
        return list(self.r.jobs.values())

    def submit(self, body):
        return self.r.jobs[self.r._create(body)["id"]]

    def control(self, job, action):
        return self.r.control(
            dict(id=job.id, action=action, version=job.snapshot()["version"])
        )

    def count(self):
        return self.db.execute("SELECT count(*) FROM web_downloads").fetchone()[0]

    async def test_duplicate_yaml_folders_keep_a_valid_paused_download(self):
        order = ["chat_title", "media_type", "chat_title"]
        self.app.file_path_prefix = list(order)
        body = request()
        job = self.submit(body)
        self.control(job, "pause")
        (restored,) = await self.restart()
        self.assertEqual(restored.state, "paused")
        self.assertIs(self.submit(body), restored)
        self.assertEqual(restored.node.archive["order"], order[:2])
        self.assertEqual(self.app.file_path_prefix, order)
        with self.assertRaisesRegex(WebError, "invalid_task"):
            self.submit(dict(request(), archive=dict(mode="both", order=order)))

    async def test_migrate_old_duplicate_folder_spec_after_verifying_digest(self):
        order = ["chat_title", "media_type", "chat_title"]
        self.app.file_path_prefix = list(order)
        body = request()
        job = self.submit(body)
        self.control(job, "pause")
        spec = dict(job.request, archive=dict(mode="both", order=order))
        self.db.execute(
            "UPDATE web_downloads SET spec=?,fingerprint=?",
            (json.dumps(spec), task_fingerprint(spec)),
        )
        for _ in range(2):
            (restored,) = await self.restart()
            self.assertEqual(restored.state, "paused")
            self.assertIs(self.submit(body), restored)
            self.assertEqual(restored.node.archive["order"], order[:2])
            self.client.get_messages.assert_not_awaited()

    async def test_legacy_folder_repair_never_accepts_a_mismatched_digest(self):
        self.app.file_path_prefix = ["chat_title", "media_type"]
        job = self.submit(request())
        order = self.app.file_path_prefix + ["chat_title"]
        spec = dict(job.request, archive=dict(mode="both", order=order))
        self.db.execute("UPDATE web_downloads SET spec=?", (json.dumps(spec),))
        self.assertEqual(await self.restart(), [])
        self.client.get_messages.assert_not_awaited()

    async def test_aliases_share_one_intent_even_after_reopen(self):
        original = request()
        job = self.submit(original)
        for name in ("MiniOS_News", "@minios_news", "@MINIOS_NEWS"):
            self.assertIs(job, self.submit({**request(), "peer": name}))
        self.assertIs(job, self.submit({**original, "peer": "@MiniOS_News"}))
        await job.runner
        self.assertEqual(self.count(), 1)
        (restored,) = await self.restart()
        self.assertIs(restored, self.submit({**original, "peer": "MiniOS_News"}))
        self.assertIs(restored, self.submit({**request(), "peer": "@MINIOS_NEWS"}))

    async def test_old_duplicate_records_do_not_replay_and_keep_pause_and_keys(self):
        first, alias = request(), request()
        self.submit(first)
        self.submit({**alias, "msg": 355})
        for i, name in enumerate(("MiniOS_News", "@minios_news"), 1):
            spec = dict(kind="download", peer=name, msg=354, end=354)
            self.db.execute(
                "UPDATE web_downloads SET spec=?, fingerprint=?, paused=? WHERE token=?",
                (json.dumps(spec), digest(spec), int(i == 2), i),
            )
        (job,) = await self.restart()
        self.assertEqual(job.state, "paused")
        self.assertEqual(self.count(), 1)
        self.assertIs(job, self.submit(first))
        self.assertIs(job, self.submit(alias))
        self.client.get_messages.assert_not_awaited()
        self.control(job, "resume")
        await job.runner
        self.client.get_messages.assert_awaited_once()
        self.queue.assert_awaited_once()

    async def test_alias_merge_does_not_hide_output_change_behind_capacity(self):
        for i, (name, reason) in enumerate(
            (("MiniOS_News", "recovery_limit"), ("@minios_news", "recovery_changed")), 1
        ):
            self.submit(request(100 + i))
            spec = dict(kind="download", peer=name, msg=354, end=354)
            self.db.execute(
                "UPDATE web_downloads SET spec=?, fingerprint=?, blocked=? WHERE token=?",
                (json.dumps(spec), digest(spec), reason, i),
            )
        (job,) = await self.restart()
        self.assertEqual(job.error, "recovery_changed")
        self.assertEqual(self.count(), 1)
        self.client.get_messages.assert_not_awaited()

    async def test_reopen_active_identity_keys_and_old_controls(self):
        a = request()
        original = self.submit(a)
        await original.runner
        b = dict(
            kind="download", key=uuid.uuid4().hex, link="https://t.me/minios_news/354"
        )
        self.assertIs(self.submit(b), original)
        original.pin_output(self.root / "hidden-path.iso")
        self.assertEqual(self.count(), 1)
        dump = "\n".join(self.db.iterdump())
        for secret in (
            a["key"],
            b["key"],
            b["link"],
            "hidden-path",
            "private caption",
            "private.dat",
        ):
            self.assertNotIn(secret, dump)
        (job,) = await self.restart()
        await job.runner
        self.assertEqual(job.state, "active")
        self.assertNotEqual(job.id, original.id)
        with self.assertRaisesRegex(WebError, "unknown_task"):
            self.control(original, "stop")
        self.assertIs(self.submit(a), job)
        self.assertIs(self.submit(b), job)
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            self.submit(dict(a, msg=349))
        self.queue.assert_awaited_once()
        self.control(job, "stop")
        self.assertEqual(self.count(), 0)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM web_download_keys").fetchone()[0], 0
        )
        self.assertEqual(await self.restart(), [])

    async def test_retry_after_terminal_failure_keeps_request_key_and_tries(self):
        body = request()
        self.client.get_messages.return_value = None
        job = self.submit(body)
        await job.runner
        self.assertEqual(self.count(), 0)
        self.client.get_messages.return_value = self.message
        retry = self.r.jobs[self.control(job, "retry")["id"]]
        self.assertEqual(self.count(), 1)
        await retry.runner
        (restored,) = await self.restart()
        self.assertIs(self.submit(body), restored)
        self.assertEqual(restored.tries, 1)
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            self.submit(dict(body, msg=7))

    def test_journal_must_be_bound_before_access(self):
        with self.assertRaisesRegex(ValueError, "account_mismatch"):
            WebDownloads(self.app, NS(me=self.client.me, journal=None))

    async def test_pending_keys_survive_eviction_by_other_actions(self):
        body = request()
        job = self.submit(body)
        self.control(job, "pause")
        # Aliases of a single, not-yet-started forward fill the in-memory cache.
        for _ in range(1024):
            self.submit(
                dict(
                    request(), kind="forward", confirm=True, dest="archive", mode="copy"
                )
            )
        self.assertNotIn(digest(body["key"]), self.r.requests)
        self.assertIs(self.submit(body), job)
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            self.submit(
                dict(body, kind="forward", confirm=True, dest="archive", mode="copy")
            )
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.r.jobs), 2)

    async def test_old_retry_cannot_replace_a_new_blocked_job(self):
        self.client.get_messages.return_value = None
        old = self.submit(request())
        await old.runner
        old.created -= 60
        self.client.get_messages.return_value = self.message
        current = self.submit(request())
        await current.runner
        current.error = "recovery_storage"
        with self.assertRaisesRegex(WebError, "task_changed"):
            self.control(old, "retry")
        self.assertEqual(self.count(), 1)
        self.assertIs(self.submit(request()), current)

    async def test_registered_before_producer_can_run(self):
        self.submit(request())
        self.assertEqual(self.count(), 1)
        self.assertIsNone(
            self.db.execute("SELECT source FROM web_downloads").fetchone()[0]
        )
        (job,) = await self.restart()
        await job.runner
        self.queue.assert_awaited_once()
        self.assertEqual(job.state, "active")

    async def test_paused_bytes_survive_restart_until_live_progress_takes_over(self):
        self.message.media_info.file_size = 1024**3
        job = self.submit(request())
        await job.runner
        self.control(job, "pause")

        for _ in range(2):
            (job,) = await self.restart()
            (view,) = (await self.r.dispatch("tasks", {}))["jobs"]
            self.assertEqual(view["state"], "paused")
            self.assertEqual((view["done"], view["total"]), (376, 1024))
            self.assertTrue(view["restoredProgress"])
            self.assertEqual((view["rate"], view["verified"], view["completed"]), (0, 0, 0))
            self.client.configured_chat.assert_not_awaited()
            self.queue.assert_not_awaited()

        # The worker may accept fewer bytes when it validates the partial file.
        attempts = []

        async def rechecked(message, node):
            node.total_task = 1
            attempts.append(begin_download(node, message.id, "item", 1024**3, "document:35"))
            return True

        self.queue.side_effect = rechecked
        self.control(job, "resume")
        # Resolving the message and validating the parts can take several seconds.
        (checking,) = (await self.r.dispatch("tasks", {}))["jobs"]
        self.assertEqual((checking["done"], checking["total"]), (376, 1024))
        self.assertTrue(checking["restoredProgress"])
        await job.runner
        (pending,) = (await self.r.dispatch("tasks", {}))["jobs"]
        self.assertEqual((pending["done"], pending["total"]), (376, 1024))
        self.assertTrue(pending["restoredProgress"])
        record_download_progress(
            128 * 1024**2, 1024**3, self.message.id, "item", 0, job.node, attempts[0]
        )
        (view,) = (await self.r.dispatch("tasks", {}))["jobs"]
        attempts[0].finish("cancelled")
        self.assertEqual((view["done"], view["total"]), (128, 1024))
        self.assertFalse(view.get("restoredProgress"))

    async def test_pause_again_before_the_first_event_keeps_the_last_snapshot(self):
        self.message.media_info.file_size = 1024**3
        job = self.submit(request())
        await job.runner
        self.r.control({"action": "pause_downloads"})
        (job,) = await self.restart()
        self.assertEqual(job.snapshot()["done"], 376)
        self.control(job, "resume")
        self.control(job, "pause")
        self.r.control({"action": "pause_downloads"})
        self.r.control({"action": "resume_downloads"})
        (job,) = await self.restart()
        self.assertEqual(job.snapshot()["done"], 376)
        self.assertTrue(job.snapshot()["restoredProgress"])
        self.client.configured_chat.assert_not_awaited()

    async def test_old_or_invalid_snapshot_keeps_task_paused_without_claiming_bytes(self):
        job = self.submit(request())
        await job.runner
        self.control(job, "pause")
        self.db.execute("UPDATE web_download_progress SET done=total+1")
        (job,) = await self.restart()
        self.assertEqual(job.state, "paused")
        self.assertFalse(job.snapshot()["restoredProgress"])
        self.assertEqual(job.snapshot()["done"], 0)
        # Simulate an existing 3.0.1 journal with no display table.
        self.db.execute("DROP TABLE web_download_progress")
        (job,) = await self.restart()
        self.assertEqual(job.state, "paused")
        self.assertFalse(job.snapshot()["restoredProgress"])
        self.assertEqual(job.snapshot()["total"], 0)
        self.client.configured_chat.assert_not_awaited()

    async def test_snapshot_cleanup_and_rollback_follow_the_original_control(self):
        self.message.media_info.file_size = 1024**3
        job = self.submit(request())
        await job.runner
        self.db.execute(
            """CREATE TRIGGER fail_snapshot BEFORE INSERT ON web_download_progress
               BEGIN SELECT RAISE(ABORT, 'no space'); END"""
        )
        with self.assertRaisesRegex(WebError, "recovery_storage"):
            self.control(job, "pause")
        self.assertEqual(job.state, "active")
        self.db.execute("DROP TRIGGER fail_snapshot")
        (job,) = await self.restart()
        await job.runner
        self.assertEqual(job.state, "active")
        self.control(job, "pause")
        self.app.date_format = "%Y"
        (blocked,) = await self.restart()
        self.assertEqual(blocked.state, "failure")
        self.assertFalse(blocked.snapshot()["restoredProgress"])
        replacement = self.r.jobs[self.control(blocked, "retry")["id"]]
        self.control(replacement, "pause")
        (job,) = await self.restart()
        self.assertEqual(job.state, "paused")
        self.assertFalse(job.snapshot()["restoredProgress"])
        self.control(job, "resume")
        await job.runner
        self.control(job, "pause")
        self.control(job, "stop")
        self.assertEqual(self.db.execute("SELECT count(*) FROM web_download_progress").fetchone()[0], 0)

    async def test_global_and_individual_pause_do_not_leak_to_other_origins(self):
        job = self.submit(request())
        self.control(job, "pause")
        self.r.control({"action": "pause_downloads"})
        self.submit(request(349))
        self.r.control({"action": "resume_downloads"})
        self.assertTrue(job.node.is_paused)
        self.assertEqual(
            self.db.execute(
                "SELECT paused,global_pause FROM web_downloads ORDER BY token"
            ).fetchall(),
            [(1, 0), (0, 0)],
        )
        self.r.control({"action": "pause_downloads"})
        self.submit(request(309))
        first, second, third = await self.restart()
        self.client.configured_chat.assert_not_awaited()
        self.queue.assert_not_awaited()
        self.assertEqual(get_download_state(), DownloadState.Downloading)
        self.assertEqual([j.state for j in (first, second, third)], ["paused"] * 3)
        self.control(first, "resume")
        await first.runner
        self.queue.assert_awaited_once()
        self.assertEqual(second.state, "paused")
        self.control(second, "stop")
        first, third = await self.restart()
        self.assertEqual([j.state for j in (first, third)], ["active", "paused"])

    async def test_cloud_transition_blocked_until_explicit_retry(self):
        body = request()
        job = self.submit(body)
        await job.runner
        self.app.cloud_drive_config.enable_upload_file = True
        for _ in range(2):
            (job,) = await self.restart()
            self.assertEqual(job.error, "recovery_changed")
            self.client.configured_chat.assert_not_awaited()
            self.queue.assert_not_awaited()
        retry = self.r.jobs[self.control(job, "retry")["id"]]
        self.assertEqual(self.count(), 0)
        await retry.runner
        self.assertIs(self.submit(body), retry)
        self.assertEqual(retry.tries, 1)
        self.queue.assert_awaited_once()
        self.assertEqual(await self.restart(), [])

    async def test_output_policy_change_retry_and_remove(self):
        body = request()
        first = self.submit(body)
        await first.runner
        self.app.file_name_prefix = ["caption"]
        (blocked,) = await self.restart()
        self.assertEqual(blocked.state, "failure")
        self.client.configured_chat.assert_not_awaited()
        self.assertIs(self.submit(request()), blocked)
        replacement = self.r.jobs[self.control(blocked, "retry")["id"]]
        await replacement.runner
        (again,) = await self.restart()
        self.assertIs(self.submit(body), again)
        self.assertEqual(again.tries, 1)
        self.assertEqual(again.state, "active")
        self.app.save_path = str(self.root / "different")
        (changed,) = await self.restart()
        self.assertEqual(changed.error, "recovery_changed")
        self.control(changed, "remove")
        self.assertEqual(await self.restart(), [])

    async def test_replaced_media_or_renamed_source_is_not_enqueued(self):
        for obj, attribute, value in (
            (self.message.media_info, "media_id", "document:37"),
            (self.message.media_info, "file_size", 701),
            (self.message.chat, "title", "Replacement"),
            (self.message, "original_text", "Edited caption"),
        ):
            with self.subTest(attribute=attribute):
                original = self.submit(request())
                await original.runner
                setattr(obj, attribute, value)
                (job,) = await self.restart()
                await job.runner
                self.queue.assert_not_awaited()
                self.assertEqual(job.error, "recovery_changed")
                (blocked,) = await self.restart()
                self.client.configured_chat.assert_not_awaited()
                self.control(blocked, "remove")

    async def test_actual_output_change_is_blocked_before_write(self):
        job = self.submit(request())
        await job.runner
        job.pin_output(self.root / "a.iso")
        (resumed,) = await self.restart()
        await resumed.runner
        with self.assertRaisesRegex(WebError, "recovery_changed"):
            resumed.pin_output(self.root / "b.iso")
        resumed.finish_download()
        (blocked,) = await self.restart()
        self.assertEqual(blocked.error, "recovery_changed")
        self.client.get_messages.assert_not_awaited()

    async def test_text_recovery_checks_digest_and_destination(self):
        self.message.media_info = None
        self.message.original_text = "test-only text"
        job = self.submit(request())
        await job.runner
        self.message.original_text = "changed after shutdown"
        (resumed,) = await self.restart()
        await resumed.runner
        self.assertEqual(resumed.error, "recovery_changed")
        self.queue.assert_not_awaited()
        self.assertNotIn("test-only text", "\n".join(self.db.iterdump()))

    async def test_producer_and_consumer_failures_settle_without_polling(self):
        for error in (
            "missing",
            "rejected",
            "worker_exception",
            *list(DownloadStatus)[:3],
        ):
            with self.subTest(error=error):
                self.client.get_messages.return_value = (
                    None if error == "missing" else self.message
                )
                self.queue.side_effect = None if error == "rejected" else enqueue
                self.queue.return_value = False
                job = self.submit(request())
                await job.runner
                if error not in ("missing", "rejected"):

                    async def run(client, message, node):
                        if error == "worker_exception":
                            raise ValueError("bad_attachment")
                        if error is DownloadStatus.SkipDownload:
                            job.progress[message.id].finish("verified_skip", 0)
                        node.stat(error)

                    with patch.object(md, "download_task", run):
                        await md.consume_download(self.client, self.message, job.node)
                self.assertEqual(self.count(), 0)
                self.assertEqual(await self.restart(), [])

    async def test_engine_cancellation_keeps_intent_without_relying_on_shutdown(self):
        job = self.submit(request())
        await job.runner
        client = RustUserClient(self.app)
        root = Path(self.app.save_path)
        client.engine = NS(
            root=root, download=AsyncMock(side_effect=DownloadCancelled("cancelled"))
        )
        message = UserMessage(row(354))
        with self.assertRaises(DownloadCancelled):
            await client.download(
                message,
                message.media_info.media_id,
                4,
                str(root / "a"),
                "file",
                job.node,
                root,
            )
        job.finish_download()
        self.assertEqual(self.count(), 1)
        (resumed,) = await self.restart()
        await resumed.runner
        self.queue.assert_awaited_once()

    async def test_background_completion_cannot_silently_ignore_storage_errors(self):
        job = self.submit(request())
        await job.runner
        self.db.execute("PRAGMA query_only=ON")
        job.finish_download()
        self.assertEqual(job.error, "recovery_storage")
        self.assertEqual(self.count(), 1)

    async def test_exit_during_metadata_and_consume_does_not_forget(self):
        async def during_drain(*_):
            self.app.is_running = False
            raise OSError("draining")

        self.client.get_messages.side_effect = during_drain
        job = self.submit(request())
        await job.runner
        self.assertEqual(self.count(), 1)
        (restored,) = await self.restart()
        await restored.runner
        with patch.object(md, "download_task", during_drain):
            await md.consume_download(self.client, self.message, restored.node)
        self.assertEqual(self.count(), 1)
        (again,) = await self.restart()
        await again.runner
        with patch.object(md, "download_task", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await md.consume_download(self.client, self.message, again.node)
        self.assertEqual(self.count(), 1)
        await self.r.close()
        again.finish_download()
        self.assertEqual(self.count(), 1)

    async def test_reject_corrupt_entries_and_ignore_foreign_rows(self):
        for i in range(1, 4):
            self.submit(request(i))
        self.db.execute("UPDATE web_downloads SET spec='broken' WHERE token=1")
        forged = {
            "kind": "forward",
            "peer": "minios_news",
            "msg": 2,
            "end": 2,
            "dest": 333,
        }
        self.db.execute(
            "UPDATE web_downloads SET spec=?,fingerprint=? WHERE token=2",
            (json.dumps(forged), digest(forged)),
        )
        self.db.execute("DELETE FROM web_download_keys WHERE token=3")
        self.db.execute("UPDATE web_downloads SET owner=777 WHERE token=3")
        self.assertEqual(await self.restart(), [])
        self.client.configured_chat.assert_not_awaited()
        self.assertEqual(
            self.db.execute("SELECT owner FROM web_downloads").fetchall(), [(777,)]
        )
        self.client.me.id = 99
        with self.assertRaisesRegex(ValueError, "account_mismatch"):
            TaskRegistry(self.app, self.client, self.queue, None)

    async def test_no_bot_config_forward_or_cloud_replay(self):
        for origin in ("bot", "config"):
            self.r.attach(TaskNode(72), origin)
        self.submit(
            dict(request(), kind="forward", confirm=True, dest="archive", mode="copy")
        )
        self.app.cloud_drive_config.enable_upload_file = True
        self.submit(request())
        self.assertEqual(self.count(), 0)
        self.assertEqual(await self.restart(), [])
        self.client.configured_chat.assert_not_awaited()

    async def test_limit_includes_existing_web_listeners(self):
        listener = self.submit(
            dict(request(), kind="listen", confirm=True, dest="archive", mode="copy")
        )
        await listener.runner
        for mid in range(1, 33):
            spec = self.r._spec(request(mid))
            self.r.downloads.create(spec, 0)
        jobs = await self.restart()
        self.assertEqual(sum(job.kind == "listen" for job in jobs), 1)
        self.assertEqual(sum(job.error == "recovery_limit" for job in jobs), 1)
        self.assertEqual(self.client.get_messages.await_count, 31)

    async def test_failed_persistence_does_not_accept_or_mutate_controls(self):
        job = self.submit(request())
        await job.runner
        self.db.execute("PRAGMA query_only=ON")
        for action in ("pause", "stop"):
            with self.assertRaisesRegex(WebError, "recovery_storage"):
                self.control(job, action)
        with self.assertRaisesRegex(WebError, "recovery_storage"):
            self.r.control({"action": "pause_downloads"})
        with self.assertRaisesRegex(WebError, "recovery_storage"):
            self.submit(request(349))
        self.assertEqual(get_download_state(), DownloadState.Downloading)
        self.assertEqual(len(self.r.jobs), 1)
        self.assertEqual(job.state, "active")
        self.assertFalse(job.node.is_stop_transmission)
        self.assertEqual(self.count(), 1)
        self.db.execute("PRAGMA query_only=OFF")
        self.app.date_format = "%Y"
        (blocked,) = await self.restart()
        self.db.execute("PRAGMA query_only=ON")
        for action in ("retry", "remove"):
            with self.assertRaisesRegex(WebError, "recovery_storage"):
                self.control(blocked, action)
        self.assertEqual(self.count(), 1)
        self.assertIn(blocked.id, self.r.jobs)
        self.client.configured_chat.assert_not_awaited()
