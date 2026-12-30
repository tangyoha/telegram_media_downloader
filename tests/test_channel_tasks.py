"""Whole-channel downloads that outlive the program and can look for new messages again."""

import asyncio
import contextlib
import unittest
from unittest.mock import patch
from uuid import uuid4

import media_downloader as md
from module.download_stat import DownloadState, set_download_state
from module.pipeline import Scan
from module.web_login import WebError
from module.web_tasks import TaskRegistry
from module.web_transfers import WebTransfers
from tests.scan_world import ScanWorld, single


class ChannelTasks(ScanWorld):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(set_download_state, DownloadState.Downloading)
        self.world.files = True
        self.world.rows = [single(mid) for mid in range(8, 13)]
        self.app.check_interval = 1000
        self.running = None
        await self.boot()
        self.addAsyncCleanup(self.halt)

    async def boot(self):
        transfers = self.app.web_transfers = WebTransfers(
            1, lambda msg, node: md.consume_download(self.client, msg, node),
            running=lambda: self.app.is_running,
        )
        self.registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.running = asyncio.create_task(transfers.run())
        await self.registry.start()

    async def halt(self):
        """The program ends here, whatever it was doing."""
        await self.registry.close()
        self.running.cancel()
        await asyncio.gather(self.running, return_exceptions=True)

    async def restart(self):
        await self.halt()
        await self.reopen()
        set_download_state(DownloadState.Downloading)
        await self.boot()

    async def create(self, **extra):
        body = dict(kind="download", peer="source", range="channel", confirm=True, key=uuid4().hex)
        return self.registry.jobs[(await self.registry.dispatch("create", body | extra))["id"]]

    def control(self, job, action):
        return self.registry.control(dict(id=job.id, version=job.snapshot()["version"], action=action))

    async def until(self, ready):
        async with asyncio.timeout(5):
            while not ready():
                await asyncio.sleep(0.002)

    async def settled(self, job, state="done"):
        # A pass must end, so a state from before it does not count.
        checks = job.node.checks
        await self.until(lambda: job.node.checks > checks and job.state == state)

    async def test_interrupted_channel_goes_on_and_a_finished_one_waits_for_the_user(self):
        reached = asyncio.Event()
        self.engine.download.side_effect = self.stuck_at(10, reached)
        job = await self.create()
        await reached.wait()
        await self.restart()
        job, = self.registry.jobs.values()
        await self.settled(job)
        # Only the file that was cut off is asked for twice.
        self.assertEqual(self.world.downloads, [8, 9, 10, 11, 12])
        self.world.rows += [single(13), single(14)]
        await self.restart()
        again, = self.registry.jobs.values()
        view = again.snapshot()
        self.assertEqual((again.id, view["state"], view["actions"]), (job.id, "done", ["remove", "check"]))
        self.assertEqual((view["results"]["saved"], view["channel"]), (5, job.channel))
        await asyncio.sleep(0.02)
        self.assertEqual(self.world.downloads[5:], [])
        for expected, found in (([13, 14], 2), ([13, 14], 0)):
            # A pause that arrives together with the last file.
            again.node.pause(True)
            self.control(again, "check")
            self.assertNotIn("check", again.snapshot()["actions"])
            await self.settled(again)
            self.assertEqual((self.world.downloads[5:], again.snapshot()["found"]), (expected, found))

    def stuck_at(self, mid, reached):
        async def download(chat, message, *args, **kwargs):
            if message == mid:
                reached.set()
                await asyncio.Event().wait()
            return await self.engine.save(chat, message, *args, **kwargs)

        return download

    async def test_followed_channel_finds_new_messages_and_stays_paused_after_a_restart(self):
        self.app.check_interval = 0.0002
        job = await self.create(follow=True, msg=9)
        await self.settled(job, "waiting")
        self.world.rows += [single(13)]
        await self.until(lambda: 13 in self.world.downloads and job.state == "waiting")
        self.app.check_interval = 1000
        await self.until(lambda: "check" in job.snapshot()["actions"])
        self.control(job, "pause")
        await self.restart()
        job, = self.registry.jobs.values()
        self.world.rows += [single(14)]
        await asyncio.sleep(0.02)
        self.assertEqual((job.state, self.world.downloads[-1]), ("paused", 13))
        self.control(job, "resume")
        await self.settled(job, "waiting")
        self.world.rows += [single(15)]
        self.control(job, "check")
        await self.settled(job, "waiting")
        self.assertEqual(self.world.downloads, list(range(9, 16)))
        self.control(job, "stop")
        await job.runner
        self.assertEqual((job.state, self.pending()), ("stopped", []))
        await self.restart()
        self.assertFalse(self.registry.jobs)

    async def test_pause_of_the_whole_queue_holds_unfinished_channels_after_a_restart(self):
        await self.create()
        self.registry.control(dict(action="pause_downloads"))
        await self.create(filter="id > 99")
        await self.restart()
        job, other = self.registry.jobs.values()
        self.assertEqual((job.state, other.state), ("paused", "paused"))
        with patch("module.web_tasks.MAX_WEB_TASKS", 1):
            await self.restart()
        job, other = self.registry.jobs.values()
        self.assertEqual((job.state, other.error), ("paused", "queue_full"))
        self.control(job, "resume")
        await self.settled(job)
        self.assertEqual(self.world.downloads, [8, 9, 10, 11, 12])

    async def test_retry_or_a_restart_repeats_only_what_failed(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.world.downloads.clear()
                self.break_file(10)
                job = await self.create()
                await self.settled(job, "failure")
                self.assertEqual(job.snapshot()["failed"], 1)
                self.engine.download.side_effect = self.engine.save
                if restart:
                    await self.restart()
                    job, = self.registry.jobs.values()
                else:
                    self.assertEqual(self.control(job, "retry"), {"id": job.id})
                await self.settled(job)
                view = job.snapshot()
                self.assertEqual((view["failed"], view["pendingRetry"]), (0, 0))
                self.assertEqual(sorted(self.world.downloads), [8, 9, 10, 11, 12])
                self.control(job, "remove")

    async def test_message_deleted_before_its_turn_does_not_hold_the_channel_open(self):
        reached = asyncio.Event()
        self.engine.download.side_effect = self.stuck_at(9, reached)
        await self.create()
        await reached.wait()
        del self.world.rows[2]
        await self.restart()
        job, = self.registry.jobs.values()
        await self.settled(job)
        self.assertEqual(job.snapshot()["actions"], ["remove", "check"])
        self.world.rows += [single(13)]
        await self.restart()
        await asyncio.sleep(0.02)
        self.assertEqual(self.world.downloads, [8, 9, 11, 12])

    def break_file(self, mid):
        self.tries = 0

        async def download(chat, message, *args, **kwargs):
            if message == mid:
                self.tries += 1
                raise ValueError("file_changed")
            return await self.engine.save(chat, message, *args, **kwargs)

        self.engine.download.side_effect = download

    async def test_follower_does_not_repeat_a_broken_file_at_every_check(self):
        self.break_file(10)
        self.app.check_interval = 0.0002
        with patch.object(Scan, "PAUSE", 3600):
            job = await self.create(follow=True)
            await self.until(lambda: job.node.checks > 3)
            tries = self.tries
            self.assertEqual(tries, 1)
            self.app.check_interval = 1000
            await self.until(lambda: "check" in job.snapshot()["actions"])
            view = job.snapshot()
            self.assertEqual((view["state"], view["error"], view["pendingIds"]), ("waiting", "download_failed", [10]))
            self.control(job, "check")
            await self.settled(job, "waiting")
        # The user asked, so the file gets another try now.
        self.assertGreater(self.tries, tries)
        self.assertEqual(sorted(self.world.downloads), [8, 9, 11, 12])

    async def test_connection_loss_does_not_end_a_followed_channel(self):
        job = await self.create(follow=True)
        await self.settled(job, "waiting")
        with patch.object(self.client, "configured_chat", side_effect=TimeoutError):
            self.control(job, "check")
            await self.until(lambda: job.notice)
        self.assertEqual(job.state, "waiting")
        self.world.rows += [single(13)]
        self.control(job, "check")
        await self.settled(job, "waiting")
        self.assertEqual((self.world.downloads[-1], job.snapshot()["error"]), (13, None))

    async def test_adding_the_same_channel_again_continues_its_task(self):
        job = await self.create()
        await self.settled(job)
        self.world.rows += [single(13)]
        self.assertIs(await self.create(follow=True), job)
        await self.settled(job, "waiting")
        self.assertEqual(self.world.downloads, [8, 9, 10, 11, 12, 13])
        await self.restart()
        job, = self.registry.jobs.values()
        self.assertTrue(job.snapshot()["follow"])
        with self.assertRaisesRegex(WebError, "invalid_task"):
            await self.registry.dispatch("create", dict(
                kind="download", link="https://t.me/source/8", follow=True, key=uuid4().hex))

    async def test_configured_channel_is_checked_on_request_or_at_every_interval(self):
        # Another start is a new range for the rule.
        for start, keep in ((8, False), (9, True)):
            with self.subTest(keep=keep):
                self.app.is_running = True
                self.world.rows = [single(mid) for mid in range(8, 13)]
                self.world.downloads.clear()
                self.rule(last_read_message_id=start, end_message_id=0, keep_downloading=keep)
                producer = asyncio.create_task(md.download_all_chat(self.client))
                await self.until(lambda: any(j.node.checks for j in self.registry.jobs.values()))
                job, = self.registry.jobs.values()
                # Only a followed rule keeps the program busy when there is no Web page or Bot.
                await asyncio.wait([producer], timeout=0.05)
                self.assertEqual((job.state, producer.done()), ("waiting", False) if keep else ("done", True))
                self.world.rows += [single(13)]
                self.control(job, "check")
                await self.settled(job, "waiting" if keep else "done")
                self.assertEqual(self.world.downloads, list(range(start, 14)))
                producer.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await producer
                self.registry.jobs.clear()


del ScanWorld

if __name__ == "__main__":
    unittest.main()
