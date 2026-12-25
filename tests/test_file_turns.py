"""Deterministic file boundaries, SDK hand-off and delivery lifecycle."""

import asyncio
import unittest
from functools import wraps
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from tmd_grammers import DownloadCancelled

import media_downloader as md
from module.app import DownloadStatus, TaskNode
from module.download_stat import DownloadState, get_download_state, set_download_state
from module.scan_state import Work
from module.user_message import UserMessage
from module.web_tasks import Job
from module.web_transfers import WebTransfers, reserve_outputs, wait_for_transfer
from tests.test_user_ipc import DISC, DST, SRC, IpcFixture, row, settings


def bounded(test):
    @wraps(test)
    async def run(self):
        async with asyncio.timeout(8):
            await test(self)

    return run


def schedule(case, consume, *, slots=4, capacity=100):
    case.addCleanup(set_download_state, get_download_state())
    set_download_state(DownloadState.Downloading)
    q = WebTransfers(slots, consume, capacity=capacity)
    runner = asyncio.create_task(q.run())

    async def close():
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        if not runner.cancelled():
            runner.result()

    case.addAsyncCleanup(close)
    return q


async def checkpoint():
    """Allow previously scheduled callbacks to run, independent of wall time."""
    ready = asyncio.Event()
    asyncio.get_running_loop().call_soon(ready.set)
    await ready.wait()


class TestQueue(unittest.IsolatedAsyncioTestCase):
    @bounded
    async def test_late_tasks_beat_owners_backlog_even_for_the_same_chat(self):
        first, second, third = TaskNode(1), TaskNode(1), TaskNode(1)
        events, release = [], asyncio.Event()
        active = peak = cancelled = 0
        started = asyncio.Event()

        async def consume(name, node):
            nonlocal active, peak, cancelled
            active += 1
            peak = max(active, peak)
            try:
                events.append(name)
                if name == "A1":
                    started.set()
                    await release.wait()
            except asyncio.CancelledError:
                cancelled += 1
                raise
            finally:
                active -= 1

        q = schedule(self, consume)
        await q.put(("A1", first))
        await started.wait()
        for node, names in [(first, "A2 A3 A4"), (second, "B1 B2"), (third, "C1")]:
            for name in names.split():
                await q.put((name, node))
        await checkpoint()
        self.assertEqual(events, ["A1"])
        release.set()
        await q.join()
        self.assertEqual(events, "A1 B1 C1 A2 B2 A3 A4".split())
        self.assertEqual((active, peak, cancelled), (0, 1, 0))

    @bounded
    async def test_full_queue_global_pause_and_blocked_put_cancellation(self):
        events = []
        a, b, c = TaskNode(1), TaskNode(2), TaskNode(3)

        async def consume(name, node):
            events.append(name)

        q = schedule(self, consume, slots=1, capacity=2)
        set_download_state(DownloadState.StopDownload)
        await q.put(("A1", a))
        await q.put(("B1", b))
        blocked = asyncio.create_task(q.put(("A2", a)))
        earlier = asyncio.create_task(q.put(("C1", c)))
        later = asyncio.create_task(q.put(("B2", b)))
        await checkpoint()
        self.assertFalse(earlier.done())
        self.assertEqual(events, [])
        blocked.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await blocked
        set_download_state(DownloadState.Downloading)
        self.assertEqual(await asyncio.gather(earlier, later), [True, True])
        await q.join()
        self.assertEqual(events, ["A1", "B1", "C1", "B2"])

    @bounded
    async def test_stop_cancel_error_and_close_settle_waiters(self):
        a, b = TaskNode(1), TaskNode(2)
        q = schedule(self, AsyncMock(), slots=1)
        run = AsyncMock()
        set_download_state(DownloadState.StopDownload)
        stopped = asyncio.create_task(q.submit(a, run))
        queued = asyncio.create_task(q.submit(b, run))
        await checkpoint()
        a.stop_transmission()
        queued.cancel()
        self.assertIsNone(await stopped)
        with self.assertRaises(asyncio.CancelledError):
            await queued
        await q.join()
        set_download_state(DownloadState.Downloading)
        with self.assertRaisesRegex(ValueError, "one_file"):
            await q.submit(b, AsyncMock(side_effect=ValueError("one_file")))
        self.assertEqual(await q.submit(b, AsyncMock(return_value=9)), 9)
        set_download_state(DownloadState.StopDownload)
        waiting = [asyncio.create_task(q.submit(b, run)) for _ in range(2)]
        await checkpoint()
        q.close()
        self.assertEqual(await asyncio.gather(*waiting), [None, None])
        self.assertFalse(await q.put((1, b)))
        await q.join()
        run.assert_not_awaited()

    @bounded
    async def test_inflight_cancellation_keeps_turn_through_finally(self):
        entered, draining, drained = asyncio.Event(), asyncio.Event(), asyncio.Event()
        other = AsyncMock()
        q = schedule(self, other)

        async def start():
            try:
                entered.set()
                await asyncio.Future()
            finally:
                draining.set()
                await drained.wait()

        task = asyncio.create_task(q.submit(TaskNode(1), start))
        await entered.wait()
        await q.put((1, TaskNode(2)))
        task.cancel()
        await draining.wait()
        other.assert_not_awaited()
        self.assertFalse(task.done())
        drained.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await q.join()
        other.assert_awaited_once()

    @bounded
    async def test_headless_exit_waits_for_actual_file_even_with_empty_legacy_queue(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def consume(*args):
            started.set()
            await release.wait()

        q = schedule(self, consume)
        app = NS(
            web_transfers=q, is_running=True, restart_program=False, enable_web=False,
            bot_token=None,
        )
        await q.put((1, TaskNode(1)))
        await started.wait()
        with patch.object(md, "app", app), patch.object(md, "queue", asyncio.Queue()):
            with patch.object(q, "join", wraps=q.join) as join:
                exiting = asyncio.create_task(md.run_until_all_task_finish())
                await checkpoint()
                join.assert_called_once()
                self.assertFalse(exiting.done())
                release.set()
                await exiting

    @bounded
    async def test_cleanup_parks_only_matching_outputs(self):
        a, b, uploader = TaskNode(1), TaskNode(2), TaskNode(3)
        other = asyncio.Event()
        events = []

        async def consume(path, node):
            async with reserve_outputs(app, node, [path]):
                events.append(path)
                other.set()

        q = schedule(self, consume)
        app = NS(after_upload_telegram_delete=True, web_transfers=q)
        async with reserve_outputs(app, uploader, ["album/file", "second"]):
            await q.put(("album/./file", a))
            await q.put(("other", b))
            await other.wait()
            self.assertEqual(events, ["other"])
        await q.join()
        self.assertEqual(events, ["other", "album/./file"])


    @bounded
    async def test_close_releases_paused_uploader_waiting_on_same_output(self):
        q = schedule(self, AsyncMock())
        owner, sender = TaskNode(1), TaskNode(2)
        entered = asyncio.Event()

        async def send():
            async with q.reserve(sender, ["file"]):
                entered.set()

        async with q.reserve(owner, ["file"]):
            task = asyncio.create_task(send())
            await checkpoint()
            sender.pause(True)
            await checkpoint()
            self.assertFalse(task.done())
            q.close()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(entered.is_set())

    @bounded
    async def test_waiting_uploader_rechecks_pause_after_path_release(self):
        q = schedule(self, AsyncMock())
        owner, sender = TaskNode(1), TaskNode(2)

        async def send():
            async with q.reserve(sender, ["file"]):
                return "sent"

        async with q.reserve(owner, ["file"]):
            task = asyncio.create_task(send())
            await checkpoint()
            self.assertFalse(task.done())
            sender.pause(True)
        await checkpoint()
        self.assertFalse(task.done())
        sender.pause(False)
        self.assertEqual(await task, "sent")

    @bounded
    async def test_blocked_path_counts_toward_pause_reserve(self):
        blocked, other, uploader = TaskNode(1), TaskNode(2), TaskNode(3)
        running, release = asyncio.Event(), asyncio.Event()

        async def consume(path, node):
            async with q.reserve(node, [path]):
                if node is other:
                    running.set()
                    await release.wait()

        q = schedule(self, consume, slots=1, capacity=2)
        async with q.reserve(uploader, ["busy"]):
            await q.put(("busy", blocked))
            await q.put(("free", other))
            await running.wait()
            self.assertFalse(q.can_pause(other))
        self.assertTrue(q.can_pause(other))
        release.set()
        await q.join()

    @bounded
    async def test_close_settles_parked_submit_without_starting_next_file(self):
        owner, parked = TaskNode(1), asyncio.Event()
        start = AsyncMock()
        q = schedule(self, start)

        async def pause():
            owner.pause(True)
            parked.set()
            await wait_for_transfer(owner)
            return "finished"

        task = asyncio.create_task(q.submit(owner, pause))
        await parked.wait()
        await q.put((1, TaskNode(2)))
        q.close()
        self.assertIsNone(await task)
        await q.join()
        start.assert_not_awaited()


class TestDeliveryTurns(IpcFixture):
    def start_queue(self, slots=4):
        q = self.app.web_transfers = schedule(
            self, lambda msg, node: md.consume_download(self.client, msg, node), slots=slots
        )
        return q

    async def mixed(self, web):
        q = self.start_queue(slots=1 if web else 4)
        self.app.config = settings(
            enable_web=web,
            web_login_secret="fixture-only",
            chat=[
                dict(chat_id=DISC, last_read_message_id=1, end_message_id=2),
                dict(chat_id=SRC, last_read_message_id=8, upload_telegram_chat_id=DST),
            ],
        )
        self.app.assign_config(self.app.config)
        self.app.task_registry = NS(attach=Job) if web else None
        a, b = self.app.chat_download_config.values()
        events = []
        upload, next_download = asyncio.Event(), asyncio.Event()

        async def history(key, **kwargs):
            for mid in ([1, 2] if key == DISC else [8, 9]):
                yield row(mid, chat=key)

        async def download(chat, mid, *args, **kwargs):
            events.append(mid)
            if mid == 2:
                await upload.wait()
                events.append("overlap")
                next_download.set()
            return await self.engine.save(chat, mid, *args, **kwargs)

        async def deliver(journal, source, target, requests, **kwargs):
            mid = requests[0]["message_id"]
            if mid == 8:
                upload.set()
                await next_download.wait()
                events.append("sent")
            return dict(ids=[15], duplicate=False, retained=[])

        self.engine.history = history
        self.engine.download.side_effect = download
        self.engine.deliver.side_effect = deliver
        await md.download_all_chat(self.client)
        await q.join()
        self.assertFalse(self.app.download_failed)
        self.assertEqual(events, [1, 8, 2, "overlap", "sent", 9])
        self.assertEqual((a.finish_task, b.finish_task), (2, 2))
        self.assertEqual((a.last_read_message_id, b.last_read_message_id), (2, 9))
        self.assertEqual(self.engine.deliver.await_count, 2)
        self.assertTrue(md.queue.empty())

    @bounded
    async def test_web_config_upload_overlaps_next_download(self):
        await self.connected()
        await self.mixed(True)

    @bounded
    async def test_headless_config_upload_overlaps_next_download(self):
        await self.connected()
        await self.mixed(False)

    @bounded
    async def test_album_members_take_separate_turns_and_send_only_once(self):
        e = await self.connected()
        q = self.start_queue()
        rule = self.rule(upload_telegram_chat_id=DST)
        e.content = [row(8, "photo", group_id="92"), row(9, group_id="92")]
        events = []
        other = TaskNode(DISC)

        async def download(chat, mid, *args, **kwargs):
            events.append(mid)
            if mid == 8:
                await q.put((UserMessage(row(1, chat=DISC)), other))
            return await e.save(chat, mid, *args, **kwargs)

        e.download.side_effect = download
        await md.download_all_chat(self.client)
        await q.join()
        self.assertEqual(events, [8, 1, 9])
        e.deliver.assert_awaited_once()
        self.assertEqual([m["message_id"] for m in e.deliver.await_args.args[3]], [8, 9])
        self.assertEqual(rule.finish_task, 2)

    @bounded
    async def test_stopped_album_does_not_send_or_advance(self):
        e = await self.connected()
        q = self.start_queue()
        rule = self.rule(upload_telegram_chat_id=DST)
        e.content = [row(8, group_id="92"), row(9, group_id="92")]

        async def stop(*args, **kwargs):
            rule.node.stop_transmission()
            return await e.save(*args, **kwargs)

        e.download.side_effect = stop
        await md.download_all_chat(self.client)
        await q.join()
        e.download.assert_awaited_once()
        e.deliver.assert_not_awaited()
        self.assertEqual(rule.finish_task, 0)
        self.assertFalse(self.app.download_failed)

    @bounded
    async def test_failed_member_and_ambiguous_delivery_leave_batch_uncommitted(self):
        e = await self.connected()
        q = self.start_queue()
        rule = self.rule(upload_telegram_chat_id=DST)
        e.content = [row(8, group_id="92"), row(9, group_id="92")]

        async def fail_second(*args, **kwargs):
            if args[1] == 9:
                raise OSError
            return await e.save(*args, **kwargs)

        e.download.side_effect = fail_second
        await md.download_all_chat(self.client)
        e.deliver.assert_not_awaited()
        self.assertTrue(self.app.download_failed)
        self.assertEqual(rule.finish_task, 0)
        self.app.download_failed = False
        e.download.side_effect = e.save
        e.deliver.side_effect = ValueError("send_unknown")
        await md.download_all_chat(self.client)
        await q.join()
        e.deliver.assert_awaited_once()
        self.assertTrue(self.app.download_failed)
        # The scan moves on. Only a receipt can settle this send, never a retry.
        self.assertEqual(rule.state.owed, set())
        self.assertEqual({m.work for m in rule.state.members.values()}, {Work.SENT})
        self.assertEqual(rule.ids_to_retry, [])
        self.assertTrue(Path(e.download.await_args.args[4]).is_file())

    @bounded
    async def test_text_copy_does_not_take_a_download_turn(self):
        e = await self.connected()
        self.start_queue()
        set_download_state(DownloadState.StopDownload)
        rule = self.rule(upload_telegram_chat_id=DST)
        e.content = [row(8, kind=None)]
        await md.download_all_chat(self.client)
        e.download.assert_not_awaited()
        self.assertEqual(e.deliver.await_args.kwargs["mode"], "copy")
        self.assertEqual(rule.finish_task, 1)

    @bounded
    async def test_pause_requires_sdk_ack_even_after_quick_resume(self):
        e = await self.connected()
        q = self.start_queue()
        a, b = TaskNode(SRC), TaskNode(DISC)
        job = Job(a, "web")
        events = []
        draining, release = asyncio.Event(), asyncio.Event()

        async def download(chat, mid, *args, **kwargs):
            events.append(mid)
            if len(events) == 1:
                a.pause(True)
                a.pause(False)
                if not kwargs["cancelled"]():
                    raise AssertionError("missed pause")
                draining.set()
                await release.wait()
                raise DownloadCancelled("cancelled")
            return await e.save(chat, mid, *args, **kwargs)

        e.download.side_effect = download
        await md.add_download_task(UserMessage(row(8)), a)
        await draining.wait()
        await md.add_download_task(UserMessage(row(10)), a)
        await md.add_download_task(UserMessage(row(9, chat=DISC)), b)
        await checkpoint()
        self.assertEqual(events, [8])
        release.set()
        await q.join()
        self.assertEqual(events, [8, 9, 8, 10])
        self.assertFalse(job.interrupted)
        self.assertEqual(a.download_status[8], DownloadStatus.SuccessDownload)
        self.assertEqual(a.total_download_task, 2)

    @bounded
    async def test_sdk_receipt_wins_race_with_pause_without_reissuing(self):
        e = await self.connected()
        q = self.start_queue()
        n = TaskNode(SRC)

        async def finish(*args, **kwargs):
            n.pause(True)
            kwargs["cancelled"]()
            return await e.save(*args, **kwargs)

        e.download.side_effect = finish
        await md.add_download_task(UserMessage(row(8)), n)
        await q.join()
        e.download.assert_awaited_once()
        self.assertEqual(n.download_status[8], DownloadStatus.SuccessDownload)

    @bounded
    async def test_failed_history_does_not_abort_unrelated_channel(self):
        e = await self.connected()
        q = self.start_queue()
        self.app.config = settings(chat=[dict(chat_id=SRC), dict(chat_id=DISC)])
        self.app.assign_config(self.app.config)

        async def history(key, **kwargs):
            if key == SRC:
                raise ValueError("unknown_peer")
            yield row(3, chat=key)

        e.history = history
        await md.download_all_chat(self.client)
        await q.join()
        first, second = self.app.chat_download_config.values()
        self.assertTrue(self.app.download_failed)
        self.assertEqual((first.finish_task, second.finish_task), (0, 1))
        self.assertEqual(e.download.await_args.args[:2], (DISC, 3))

    @bounded
    async def test_stopped_sdk_request_is_not_restarted_as_a_pause(self):
        e = await self.connected()
        q = self.start_queue()
        rule = self.rule(upload_telegram_chat_id=DST)

        async def stop(*args, **kwargs):
            rule.node.pause(True)
            kwargs["cancelled"]()
            rule.node.stop_transmission()
            raise DownloadCancelled("cancelled")

        e.download.side_effect = stop
        await md.download_all_chat(self.client)
        await q.join()
        e.download.assert_awaited_once()
        e.deliver.assert_not_awaited()
        self.assertFalse(self.app.download_failed)
        self.assertFalse(rule.node.pending_retry_ids)
        self.assertEqual(rule.finish_task, 0)
