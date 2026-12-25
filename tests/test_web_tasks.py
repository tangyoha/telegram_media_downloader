"""No real account, messages, credentials or network delivery."""

import asyncio
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import uuid

import media_downloader as md
from module.app import Application, TaskNode, DownloadStatus, TaskType
from module.download_stat import DownloadProgress, update_download_status
from module.user_delivery import DeliveryNotStarted
from module.web_login import WebError
from module.web_tasks import TaskRegistry
from module.web_transfers import WebTransfers, wait_for_transfer
from tests.web_fixture import Client, enqueue


def request(kind="download", **kw):
    return dict(key=uuid.uuid4().hex, kind=kind, **kw)


class TaskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = Client(root)
        self.addCleanup(self.client.journal.close)
        self.app = NS(is_running=True)
        self.registry = TaskRegistry(self.app, self.client, enqueue, None)
        self.addAsyncCleanup(self.registry.close)

    async def create(self, body):
        jid = (await self.registry.dispatch("create", body))["id"]
        job = self.registry.jobs[jid]
        await job.runner
        return job

    def control(self, job, action, revision=None):
        return self.registry.control(
            dict(
                id=job.id,
                version=job.snapshot()["version"] if revision is None else revision,
                action=action,
            )
        )

    def test_unattended_history_retries_keep_exact_totals_until_removal(self):
        node = TaskNode(-101)
        job = self.registry.attach(node, "config")
        for mid in range(1, 20_001):
            row = DownloadProgress(node.chat_id, mid, 1, total_size=1024)
            job.track(mid, row)
            row.finish("completed", 0)
        self.assertEqual(len(job.progress), 1)
        self.assertLessEqual(len(job.finished.recent), job.finished.LIMIT)
        self.assertEqual(job.snapshot()["verified"], 20_000 / 1024)
        self.assertFalse(job.progress)
        # A very old, evicted entry must not be counted a second time.
        for mid in (7, 20_000, 7):
            row = DownloadProgress(node.chat_id, mid, 1, total_size=2048)
            job.track(mid, row)
            row.finish("completed", 0)
        self.assertEqual(job.snapshot()["verified"], 20_002 / 1024)
        other = self.registry.attach(TaskNode(-101), "config")
        self.assertEqual(other.snapshot()["verified"], 0)
        db = job.finished.db
        node.web_done = True
        self.control(job, "remove")
        self.assertNotIn(job.id, self.registry.jobs)
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_stats_failure_does_not_interrupt_download_or_claim_a_retry_twice(self):
        node = TaskNode(-101)
        job = self.registry.attach(node, "config")
        with patch.object(job.finished, "put", side_effect=sqlite3.OperationalError):
            for i in range(3):
                item = DownloadProgress(-101, i, 1, total_size=5)
                job.track(i, item)
                item.finish("completed", 0)
        current = DownloadProgress(-101, 3, 1, total_size=5, down_byte=2)
        job.track(3, current)
        self.assertEqual(job.snapshot()["error"], "stats_unavailable")
        for key in ("total", "done", "verified"):
            self.assertEqual(job.snapshot()[key], 0)

    def test_pause_cannot_hide_final_failure_but_partial_work_and_listeners_stay_paused(self):
        node = TaskNode(-101)
        node.is_running = True
        node.total_task = 2
        job = self.registry.attach(node, "config")
        node.pause(True)
        node.stat(DownloadStatus.SuccessDownload)
        self.assertEqual(job.state, "paused")
        node.stat(DownloadStatus.FailedDownload)
        self.assertEqual(job.state, "failure")
        self.assertNotIn("resume", job.snapshot()["actions"])
        listening = TaskNode(-101, task_type=TaskType.ListenForward)
        listening.listener_cursor = 10
        listening.is_running = True
        listening.pause(True)
        self.assertEqual(self.registry.attach(listening, "bot").state, "paused")

    async def test_delivery_aliases_respect_destination_topic_method_and_range(self):
        create = self.registry._create
        for kind in ("listen", "forward"):
            base = dict(
                peer="minios_news", dest="Archive", mode="copy", confirm=True,
                msg=7, end=9,
            )
            original = create(request(kind, **base))
            same = dict(base, peer="@MiniOS_News", dest="@archive")
            self.assertEqual(create(request(kind, **same)), original)
            for changes in (dict(dest="OtherChat"), dict(mode="forward")):
                self.assertNotEqual(create(request(kind, **(same | changes))), original)
            if kind == "forward":
                self.assertNotEqual(create(request(kind, **(same | {"end": 10}))), original)
        link = "https://t.me/minios_news/"
        self.assertNotEqual(
            create(request(link=link + "77/99")), create(request(link=link + "78/99"))
        )

    async def test_idempotent_create_stale_controls_and_no_file_deletion(self):
        body = request(link="https://t.me/minios_news/354")
        job = await self.create(body)
        view = job.snapshot()
        self.assertEqual(view["msg"], 354)
        self.assertEqual(view["state"], "active")
        self.assertEqual(view["done"], 376)
        again = {**body, "key": uuid.uuid4().hex}
        self.assertIs(job, await self.create(again))
        self.control(job, "pause")
        with self.assertRaisesRegex(WebError, "task_changed"):
            self.control(job, "resume", view["version"])
        self.control(job, "resume")
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            await self.create({**again, "link": "https://t.me/minios_news/349"})
        self.control(job, "stop")
        self.assertEqual(job.state, "stopped")
        job.created -= 60
        self.assertIs(job, await self.create(again))
        self.control(job, "remove")
        self.assertFalse(self.registry.jobs)
        self.assertNotEqual((await self.create(body)).id, job.id)

    async def test_pruned_job_cannot_be_replayed_by_its_original_request(self):
        body = request(peer="minios_news", msg=354)
        job = await self.create(body)
        self.control(job, "stop")
        for i in range(300):
            node = TaskNode(-101, start_offset_id=i + 1)
            node.web_done = True
            self.registry.attach(node, "config")
        self.assertEqual(len(self.registry.jobs), 250)
        self.assertNotIn(job.id, self.registry.jobs)
        with patch.object(self.registry, "_launch") as launch:
            for _ in range(2):
                with self.assertRaisesRegex(WebError, "task_expired") as expired:
                    await self.registry.dispatch("create", body)
                self.assertEqual(expired.exception.status, 410)
            with self.assertRaisesRegex(WebError, "idempotency_conflict") as conflict:
                await self.registry.dispatch("create", dict(body, msg=349))
            self.assertEqual(conflict.exception.status, 409)
            launch.assert_not_called()
        fresh = await self.create(dict(body, key=uuid.uuid4().hex))
        self.assertNotEqual(fresh.id, job.id)

    async def test_removing_delivery_history_does_not_authorize_a_replay(self):
        for kind in ("forward", "listen"):
            with self.subTest(kind=kind):
                body = request(
                    kind, peer="minios_news", dest="archive", msg=354,
                    mode="copy", confirm=True,
                )
                job = await self.create(body)
                if "stop" in job.snapshot()["actions"]:
                    self.control(job, "stop")
                self.control(job, "remove")
                with self.assertRaisesRegex(WebError, "task_expired") as expired:
                    await self.registry.dispatch("create", body)
                self.assertEqual(expired.exception.status, 410)
                self.assertFalse(self.registry.jobs)
                fresh = await self.create(dict(body, key=uuid.uuid4().hex))
                self.assertNotEqual(fresh.id, job.id)
                if "stop" in fresh.snapshot()["actions"]:
                    self.control(fresh, "stop")
                self.control(fresh, "remove")

    async def test_distinct_sources_same_message_final_receipt_and_retry(self):
        job = await self.create(request(peer="minios_news", msg=354))
        other = self.registry.attach(TaskNode("minios_news"), "bot")
        other.track(
            354,
            DownloadProgress(
                "minios_news", 354, 1, file_name="other.mp4", total_size=127
            ),
        )
        attempt = job.progress[354]
        attempt.down_byte = attempt.total_size
        self.assertEqual(job.snapshot()["verified"], 0)
        attempt.finish("completed", 0)
        job.node.stat(DownloadStatus.SuccessDownload)
        for _ in range(2):
            row = job.snapshot()
            self.assertEqual(
                (row["state"], row["verified"], row["name"]),
                ("done", 1024, "minios-test.iso"),
            )
        self.assertEqual(other.snapshot()["name"], "other.mp4")
        views = (await self.registry.dispatch("tasks", {}))["jobs"]
        self.assertEqual([j["from"] for j in views], ["bot", "web"])
        failed = await self.create(request(peer="minios_news", msg=404))
        self.assertEqual(failed.state, "failure")
        self.assertIn("retry", failed.snapshot()["actions"])
        retry = self.registry.jobs[self.control(failed, "retry")["id"]]
        self.assertEqual(retry.tries, 1)
        self.assertNotIn(failed.id, self.registry.jobs)
        await retry.runner

    async def test_web_links_are_normalized_and_topic_is_checked(self):
        spec = TaskRegistry._spec(request(link="https://t.me/minios_news/354?single"))
        self.assertEqual(spec, TaskRegistry._spec(request(peer="minios_news", msg=354)))
        for link in ("https://t.me/c/123456/9/13", "https://t.me/c/123456/13?thread=9"):
            spec = TaskRegistry._spec(request(link=link))
            self.assertEqual((spec["topic"], spec["msg"]), (9, 13))
            job = await self.create(request(link=link))
            self.assertEqual(job.state, "failure")
            self.assertEqual(job.error, "source_forum_changed")
        for link in [
            "https://t.me/minios_news/354?comment=3",
            "https://other.example/abc/123",
            "https://t.me/c/1/0/2",
        ]:
            with self.assertRaisesRegex(WebError, "invalid_link"):
                TaskRegistry._spec(request(link=link))

    async def test_explicit_forward_consent_and_protected_sources(self):
        for kind in ["forward", "listen"]:
            with self.assertRaisesRegex(WebError, "confirmation_required"):
                await self.create(
                    request(
                        kind, peer="minios_news", dest="archive", msg=10, mode="copy"
                    )
                )
        for source in [777000]:
            j = await self.create(request(peer=source, msg=1))
            self.assertEqual(j.error, "invalid_delivery_peer")
        original = self.client.configured_chat

        async def protected(peer, role):
            chat = await original(peer, role)
            chat.has_protected_content = role == "source"
            return chat

        with patch.object(self.client, "configured_chat", side_effect=protected):
            j = await self.create(
                request(
                    "forward",
                    peer="minios_news",
                    dest="archive",
                    msg=10,
                    confirm=True,
                    mode="copy",
                )
            )
            self.assertEqual(j.error, "content_protected")
            self.assertNotIn("retry", j.snapshot()["actions"])

    async def test_listener_no_replay_pending_album_shutdown_and_cycle_detection(self):
        spec = dict(peer="minios_news", dest="archive", confirm=True, mode="forward")
        job = await self.create(request("listen", **spec))
        self.assertEqual(job.state, "active")
        self.assertEqual(job.node.listener_cursor, 123)
        cycle = await self.create(
            request("listen", **{**spec, "peer": "archive", "dest": "minios_news"})
        )
        self.assertEqual(cycle.error, "listener_cycle")
        self.control(job, "pause")
        self.assertTrue(next(self.registry.listeners.restore()).is_paused)
        self.control(job, "resume")

        async def rows(*a, **kw):
            yield NS(id=124, media_group_id=None)

        self.client.history = rows
        with patch(
            "module.web_listeners.forward_batch",
            side_effect=ValueError("album_pending"),
        ):
            await self.registry._poll(job)
        self.assertEqual(job.state, "active")
        self.assertEqual(job.node.listener_cursor, 123)

        with patch(
            "module.web_listeners.forward_batch",
            side_effect=DeliveryNotStarted("cancelled"),
        ):
            await self.registry._poll(job)
        before = next(self.registry.listeners.restore())
        self.assertEqual(before.listener_cursor, 123)
        self.assertFalse(before.listener_blocked)
        self.assertFalse(before.is_paused)

        async def finish(*args):
            self.app.is_running = False

        with patch("module.web_listeners.forward_batch", side_effect=finish):
            await self.registry._poll(job)
        self.assertEqual(next(self.registry.listeners.restore()).listener_cursor, 124)
        self.app.is_running = True
        with patch(
            "module.web_listeners.forward_batch", side_effect=ValueError("send_unknown")
        ):
            await self.registry._poll(job)
        self.assertEqual(job.state, "failure")
        recovered = next(self.registry.listeners.restore())
        self.assertTrue(recovered.listener_blocked)
        self.assertNotIn("resume", job.snapshot()["actions"])
        self.control(job, "stop")
        self.assertEqual(job.state, "stopped")
        self.assertEqual(list(self.registry.listeners.restore()), [])

    async def test_stopping_during_backpressure_does_not_report_missing_message(self):
        waiting = asyncio.Event()

        q = self.app.web_transfers = WebTransfers(1, enqueue, capacity=1)
        await q.put((None, TaskNode(1)))

        async def enqueue_or_stop(message, node):
            waiting.set()
            return await q.put((message, node))

        self.registry.enqueue = enqueue_or_stop
        body = request(link="https://t.me/minios_news/354")
        job = self.registry.jobs[(await self.registry.dispatch("create", body))["id"]]
        await asyncio.wait_for(waiting.wait(), 1)
        self.control(job, "stop")
        await asyncio.wait_for(job.runner, 1)
        self.assertEqual(job.state, "stopped")
        self.assertIsNone(job.error)
        q.close()

    async def test_resumed_download_with_previous_progress_waits_for_its_turn(self):
        a, b = TaskNode(1), TaskNode(2)
        entered = asyncio.Queue()
        park, finish_b, finish_a = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def consume(mid, node):
            node.web_job.track(mid, DownloadProgress(node.chat_id, mid, 1, total_size=8))
            entered.put_nowait(mid)
            if node is a:
                await park.wait()
                await wait_for_transfer(a)
                entered.put_nowait("resumed")
                await finish_a.wait()
            else:
                await finish_b.wait()
            node.stat(DownloadStatus.SuccessDownload)

        q = self.app.web_transfers = WebTransfers(4, consume)
        first, second = (self.registry.attach(n, "config") for n in (a, b))

        def check(left, right):
            x, y = first.snapshot(), second.snapshot()
            self.assertEqual((x["state"], y["state"]), (left, right))
            self.assertLessEqual(sum(s["state"] == "active" for s in (x, y)), 1)
            return x

        runner = asyncio.create_task(q.run())
        try:
            async with asyncio.timeout(4):
                for node in (a, b):
                    node.is_running = True
                    node.total_task = 1
                    await q.put((node.chat_id, node))
                self.assertEqual(await entered.get(), 1)
                check("active", "waiting")
                self.control(first, "pause")
                park.set()
                self.assertEqual(await entered.get(), 2)
                paused = check("paused", "active")
                self.assertIn("resume", paused["actions"])
                self.control(first, "resume")
                waiting = check("waiting", "active")
                self.assertGreater(waiting["version"], paused["version"])
                self.assertIn("pause", waiting["actions"])
                self.assertEqual(waiting["rate"], 0)
                finish_b.set()
                self.assertEqual(await entered.get(), "resumed")
                active = check("active", "done")
                self.assertGreater(active["version"], waiting["version"])
                finish_a.set()
                await q.join()
                check("done", "done")
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_paused_inflight_download_releases_single_slot(self):
        first, second = TaskNode(11), TaskNode(22)
        events = asyncio.Queue()
        release = asyncio.Event()

        async def consume(mid, node):
            events.put_nowait(mid)
            if mid == 1:
                await release.wait()
                await wait_for_transfer(node)
                events.put_nowait("resumed")
            if mid == 3:
                await finish.wait()

        finish = asyncio.Event()
        q = WebTransfers(1, consume)
        runner = asyncio.create_task(q.run())
        try:
            await q.put((1, first))
            await q.put((2, first))
            self.assertEqual(await asyncio.wait_for(events.get(), 1), 1)
            first.pause(True)
            release.set()
            await q.put((3, second))
            self.assertEqual(await asyncio.wait_for(events.get(), 1), 3)
            first.pause(False)
            await asyncio.sleep(0)
            self.assertTrue(events.empty())
            finish.set()
            self.assertEqual(await asyncio.wait_for(events.get(), 1), "resumed")
            self.assertEqual(await asyncio.wait_for(events.get(), 1), 2)
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_listener_reads_retry_but_ambiguous_write_stays_blocked(self):
        job = await self.create(
            request(
                "listen",
                peer="minios_news",
                dest="archive",
                confirm=True,
                mode="forward",
            )
        )

        async def rows(*args, **kwargs):
            yield NS(id=124, media_group_id=None)

        self.client.history = rows
        for error in (OSError(), ValueError("source_changed"), ValueError("network")):
            with patch("module.web_listeners.forward_batch", side_effect=error):
                await self.registry._poll(job)
            self.assertEqual(job.state, "active")
            self.assertEqual(job.snapshot()["error"], "listener_retry")
            self.assertFalse(next(self.registry.listeners.restore()).listener_blocked)

        started = asyncio.Event()

        async def pending(client, app, node, group):
            node.before_delivery(node)
            started.set()
            await asyncio.Future()

        with patch("module.web_listeners.forward_batch", side_effect=pending):
            t = asyncio.create_task(self.registry._poll(job))
            await asyncio.wait_for(started.wait(), 2)
            try:
                # Immediately after a crash the durable state must already
                # forbid a replay, independent of a Python cleanup handler.
                self.assertTrue(
                    next(self.registry.listeners.restore()).listener_blocked
                )
                self.control(job, "pause")
                self.control(job, "resume")
                self.assertTrue(
                    next(self.registry.listeners.restore()).listener_blocked
                )
            finally:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
        self.assertEqual(job.state, "failure")
        restored = next(self.registry.listeners.restore())
        self.assertTrue(restored.listener_blocked)
        self.assertEqual(restored.listener_cursor, 123)

    async def test_listener_tail_album_uses_monotonic_time_and_commits_cursor_with_receipt(
        self,
    ):
        job = await self.create(
            request(
                "listen",
                peer="minios_news",
                dest="archive",
                confirm=True,
                mode="forward",
            )
        )

        async def rows(*args, **kwargs):
            chat = NS(is_forum=False)
            yield NS(id=124, media_group_id="test", chat=chat)
            yield NS(id=125, media_group_id="test", chat=chat)

        self.client.history = rows

        async def receipt(client, app, node, group):
            node.before_delivery(node)
            self.assertTrue(next(self.registry.listeners.restore()).listener_blocked)
            app.is_running = False

        clock = NS(monotonic=lambda: now)
        with (
            patch("module.web_listeners.time", clock),
            patch("module.web_listeners.forward_batch", side_effect=receipt) as sent,
        ):
            for now in (100, 109):
                await self.registry._poll(job)
                sent.assert_not_awaited()
                self.assertEqual(job.node.listener_cursor, 123)
            now = 110
            await self.registry._poll(job)
            sent.assert_awaited_once()
        restored = next(self.registry.listeners.restore())
        self.assertFalse(restored.listener_blocked)
        self.assertEqual(restored.listener_cursor, 125)

    async def test_direct_poll_fences_ambiguous_result_across_restore(self):
        await self.create(
            request(
                "listen",
                peer="minios_news",
                dest="archive",
                confirm=True,
                mode="forward",
            )
        )
        service = self.registry.listeners
        node = next(service.restore())
        service.pause(node, True)
        with self.assertRaises(DeliveryNotStarted):
            service.mark_pending(node)
        service.pause(node, False)

        async def rows(*args, **kwargs):
            yield NS(id=124, media_group_id=None)

        self.client.history = rows

        async def interrupted(client, app, node, group):
            node.before_delivery(node)
            raise TimeoutError

        with patch(
            "module.web_listeners.forward_batch", side_effect=interrupted
        ) as submit:
            with self.assertRaises(TimeoutError):
                await service.poll(node, self.app)
            self.assertTrue(node.listener_blocked)
            await service.poll(node, self.app)
            restored = next(service.restore())
            for paused in (False, True):
                with self.assertRaisesRegex(ValueError, "listener_blocked"):
                    service.pause(restored, paused)
            await service.poll(restored, self.app)
            self.assertTrue(next(service.restore()).listener_blocked)
            submit.assert_awaited_once()

    async def test_listener_album_no_longer_at_tail_is_not_held(self):
        await self.create(
            request(
                "listen",
                peer="minios_news",
                dest="archive",
                confirm=True,
                mode="forward",
            )
        )
        node = next(self.registry.listeners.restore())
        self.assertEqual(node.web_origin, "web")

        async def rows(*args, **kwargs):
            yield NS(id=124, media_group_id="test")
            if later:
                yield NS(id=125, media_group_id=None)

        self.client.history = rows
        with patch("module.web_listeners.forward_batch") as forwarded:
            later = False
            await self.registry.listeners.poll(node, self.app)
            forwarded.assert_not_awaited()
            later = True
            await self.registry.listeners.poll(node, self.app)
            self.assertEqual(forwarded.await_count, 2)
            self.assertEqual(node.listener_cursor, 125)

    async def test_multiple_paused_channels_leave_a_live_slot(self):
        seen = asyncio.Queue()

        async def consume(mid, node):
            seen.put_nowait(mid)

        q = self.app.web_transfers = WebTransfers(1, consume, capacity=4)
        jobs = [
            await self.create(request(link=f"https://t.me/minios_news/{i}"))
            for i in range(351, 355)
        ]
        for i, job in enumerate(jobs):
            await asyncio.wait_for(q.put((i, job.node)), 1)
            if i < 3:
                self.control(job, "pause")
        with self.assertRaisesRegex(WebError, "queue_full"):
            self.control(jobs[-1], "pause")
        self.assertFalse(jobs[-1].node.is_paused)
        runner = asyncio.create_task(q.run())
        try:
            self.assertEqual(await asyncio.wait_for(seen.get(), 1), 3)
            self.control(jobs[1], "resume")
            self.assertEqual(await asyncio.wait_for(seen.get(), 1), 1)
            self.assertTrue(seen.empty())
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_bot_attachment_pause(self):
        node = TaskNode(-1001122)
        node.pause(True)
        with patch("module.download_stat.record_download_progress") as progress:
            work = asyncio.create_task(
                update_download_status(10, 20, 1, "text", 0, node, NS())
            )
            await asyncio.sleep(0)
            self.assertFalse(work.done())
            progress.assert_not_called()
            node.pause(False)
            await work
            progress.assert_called_once()

    async def test_final_business_outcome_includes_text_and_cloud(self):
        from module.user_client import RustUserClient

        client = RustUserClient(self.app)
        self.app.media_types = []
        self.app.file_formats = {}
        self.app.cloud_drive_config = NS(enable_upload_file=False)
        self.app.enable_download_txt = True
        self.app.hide_file_name = False
        self.app.upload_file = AsyncMock(return_value=False)
        msg = NS(id=1, media=None, text="test", receipt=None)
        for cloud in [False, True]:
            self.app.cloud_drive_config.enable_upload_file = cloud
            node = TaskNode(-1001122)
            node.total_task = 1
            node.is_running = True
            job = self.registry.attach(node, "web")
            if cloud:
                node.cloud_drive_upload_stat_dict[msg.id] = object()
            with (
                patch.object(md, "app", self.app),
                patch.object(
                    md,
                    "download_media",
                    return_value=(DownloadStatus.SkipDownload, None),
                ),
                patch.object(
                    md,
                    "save_msg_to_file",
                    return_value=(DownloadStatus.SuccessDownload, __file__),
                ),
            ):
                await md.consume_download(client, msg, node)
            self.assertEqual(node.total_download_task, 1)
            self.assertEqual(job.state, "failure" if cloud else "done")
            self.assertFalse(node.cloud_drive_upload_stat_dict)


class EntrypointTests(unittest.TestCase):
    def test_main_loop_registers_web_on_existing_session_and_closes_cleanly(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cfg = root / "config.yaml"
        cfg.write_text(
            f"enable_web: true\nweb_host: 127.0.0.1\nweb_port: {port}\nweb_login_secret: local-only-secret\n",
            encoding="utf-8",
        )
        original = cfg.read_bytes()
        app = Application(str(cfg), str(root / "data.yaml"))
        self.addCleanup(app.executor.shutdown)
        self.addCleanup(asyncio.set_event_loop, None)
        self.addCleanup(app.loop.close)
        app.session_file_path = str(root)
        app.load_config()
        client = Client(root)
        client.signed = True
        client.drain = AsyncMock()
        client.stop = AsyncMock()
        self.addCleanup(client.journal.close)

        async def check(producer):
            await producer
            await asyncio.sleep(0.02)
            self.assertIsInstance(app.task_registry, TaskRegistry)
            self.assertTrue(app.task_registry.samples)

        with (
            patch.object(md, "app", app),
            patch.object(md, "create_user_client", return_value=client),
            patch.object(md, "run_until_all_task_finish", side_effect=check) as running,
        ):
            self.assertTrue(md.main())
            running.assert_awaited_once()
        self.assertEqual(original, cfg.read_bytes())
        client.stop.assert_awaited_once()
        self.assertFalse(asyncio.all_tasks(app.loop))
