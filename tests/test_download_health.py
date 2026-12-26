"""Heartbeat and process identity checks. No real account or worker required."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tools import run_download_bot as bot


class HealthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = dict(
            state="ready",
            updated=int(time.time()),
            pid=1,
            pid_start=10,
            worker=2,
            worker_start=20,
            schedule="priority",
            engine="desktop-download",
            engine_version="0.7.2",
            network_part_size=131072,
            owner_only=True,
            active_downloads=2,
            part_retries=0,
            extra="never echo me",
        )

    def check(self, **changes):
        (self.root / bot.STATUS).write_text(json.dumps(dict(self.data, **changes)))
        with patch.object(
            bot, "process_stamp", side_effect=lambda pid: {1: 10, 2: 20}.get(pid)
        ):
            return bot.health(self.root)

    def test_check_rejects_stale_reused_or_missing_worker(self):
        self.assertEqual(bot.health(self.root)["state"], "unavailable")
        for changes, reason in [
            ({"updated": 0}, "stale"),
            ({"updated": int(time.time()) + 60}, "stale"),
            ({"worker": 3}, "process_changed"),
            ({"pid_start": 7}, "process_changed"),
            ({"worker_start": 7}, "process_changed"),
            ({"owner_only": False}, "not_ready"),
            ({"state": "worker_unavailable"}, "not_ready"),
        ]:
            self.assertEqual(self.check(**changes)["state"], reason)
        result = self.check()
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["active_downloads"], 2)
        self.assertNotIn("extra", result)

    @unittest.skipUnless(os.name == "nt", "Windows process identity")
    def test_real_process_stamp(self):
        stamp = bot.process_stamp(os.getpid())
        self.assertGreater(stamp, 0)
        self.assertEqual(stamp, bot.process_stamp(os.getpid()))
        self.assertIsNone(bot.process_stamp(None))

    def test_desktop_heartbeat_includes_only_known_engine_and_counters(self):
        result = self.check(
            engine="desktop-download",
            engine_version="0.7.2",
            network_part_size=131072,
            session_replays=4,
            connect_timeouts=1,
            unknown_key="private",
            media_keys_bound=True,
        )
        self.assertEqual(result["engine"], "desktop-download")
        self.assertEqual(result["engine_version"], "0.7.2")
        self.assertEqual(result["network_part_size"], 131072)
        self.assertEqual(result["session_replays"], 4)
        self.assertNotIn("unknown_key", result)
        self.assertNotIn("media_keys_bound", result)
        self.assertNotIn("engine", self.check(engine="never echo me"))
        self.assertNotIn("engine_version", self.check(engine_version="private"))

    def test_ready_requires_matching_worker_version_and_fragment_size(self):
        for key, value in [
            ("engine", "legacy"),
            ("engine_version", "0.4.0"),
            ("network_part_size", 262144),
            ("network_part_size", 131072.0),
            ("active_downloads", -1),
        ]:
            self.assertEqual(self.check(**{key: value})["state"], "invalid")
        self.assertEqual(
            self.check(schedule="legacy", engine="legacy", network_part_size=262144)["state"],
            "invalid",
        )
        for key in ("engine", "network_part_size", "engine_version"):
            self.assertEqual(self.check(**{key: None})["state"], "invalid")

    async def test_restart_rechecks_engine_and_propagates_terminal_errors(self):
        engine = SimpleNamespace(
            schedule="priority", start=AsyncMock(), status=AsyncMock(return_value=self.data)
        )
        await bot.restart_worker(engine)
        engine.status.assert_awaited_once_with(restart=False)
        engine.status.return_value = dict(self.data, engine_version="0.4.0")
        with self.assertRaises(bot.EngineMismatch):
            await bot.restart_worker(engine)

        class UserError(Exception):
            __module__ = "tmd_grammers.protocol"

        for reason in ("auth_key_duplicated", "unauthorized", "transport_flood", "flood_wait", "network"):
            engine.start.side_effect = UserError(reason)
            task = asyncio.create_task(bot.restart_worker(engine))
            await asyncio.gather(task, return_exceptions=True)
            if reason == "network":
                bot.finish_restart(task)
            else:
                with self.assertRaisesRegex(UserError, reason):
                    bot.finish_restart(task)
                engine.status.side_effect = UserError(reason)
                with self.assertRaisesRegex(UserError, reason):
                    await bot.heartbeat(engine)

    async def test_stop_request_interrupts_an_initial_cooldown(self):
        cancelled = asyncio.Event()

        async def waiting(client):
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        client = SimpleNamespace(engine=SimpleNamespace(cooldown_seconds=600))
        md = SimpleNamespace(
            app=SimpleNamespace(is_running=True),
            create_user_client=lambda: client,
            start_server=waiting,
            start_download_bot=AsyncMock(),
            _shutdown=AsyncMock(),
        )
        with patch.object(bot, "status"), patch.object(bot, "STOP") as stop:
            stop.exists.return_value = True
            await asyncio.wait_for(bot.serve(md, None), 3)
        self.assertTrue(cancelled.is_set())
        md.start_download_bot.assert_not_awaited()
        md._shutdown.assert_awaited_once()

    async def test_cooldown_does_not_fail_or_restart_the_worker(self):
        class UserError(Exception):
            __module__ = "tmd_grammers.protocol"

        class PipeLost(Exception):
            __module__ = "tmd_grammers.protocol"

        engine = SimpleNamespace(pid=None, cooldown_seconds=43, status=AsyncMock())
        for exc in (UserError("flood_wait"), UserError("transport_flood"), PipeLost()):
            engine.status.side_effect = exc
            self.assertIsNone(await bot.heartbeat(engine))
        engine.start = AsyncMock(side_effect=UserError("flood_wait"))
        restart = asyncio.create_task(bot.restart_worker(engine))
        await asyncio.gather(restart, return_exceptions=True)
        bot.finish_restart(restart, engine)
        engine.status.side_effect = UserError("unauthorized")
        with self.assertRaisesRegex(UserError, "unauthorized"):
            await bot.heartbeat(engine)

        engine.status.side_effect = PipeLost()
        md = SimpleNamespace(
            app=SimpleNamespace(is_running=True, max_download_task=0),
            create_user_client=lambda: SimpleNamespace(engine=engine, me=SimpleNamespace(id=1)),
            start_server=AsyncMock(), start_download_bot=AsyncMock(), _shutdown=AsyncMock(),
            add_download_task=None, download_chat_task=None, queue=asyncio.Queue(),
        )
        current = SimpleNamespace(
            is_running=True, bot_info=SimpleNamespace(username="testbot"),
            admin_id=1, allowed_user_ids=[1], bot=SimpleNamespace(is_connected=True),
            task_node={}, producers=set(), completed_commands=0, failed_commands=0,
        )
        with (
            patch.object(bot, "process_stamp", return_value=123),
            patch.object(bot, "keep_replies"),
            patch.object(bot, "status") as status,
            patch.object(bot, "restart_worker") as restart,
            patch.object(bot, "STOP") as stop,
            patch.object(bot.asyncio, "sleep"),
        ):
            stop.exists.side_effect = [False, True]
            await bot.serve(md, SimpleNamespace(_bot=current))
            restart.assert_not_called()
            self.assertEqual(status.call_args.args[0], "worker_unavailable")

    async def test_failed_reply_task_does_not_stop_downloads(self):
        old = asyncio.create_task(asyncio.sleep(0))
        await old
        current = SimpleNamespace(
            is_running=True, reply_task=old, update_reply_message=AsyncMock()
        )
        bot.keep_replies(current)
        fresh = current.reply_task
        self.assertIsNot(fresh, old)
        bot.keep_replies(current)
        self.assertIs(fresh, current.reply_task)
        await fresh
        current.update_reply_message.assert_awaited_once()

    async def test_heartbeat_checks_response_and_excludes_secrets(self):
        engine = SimpleNamespace(
            pid=2, schedule="priority", status=AsyncMock(return_value=self.data)
        )
        with patch.object(bot, "process_stamp", return_value=20):
            self.assertEqual(
                await bot.heartbeat(engine),
                dict(
                    worker=2,
                    worker_start=20,
                    schedule="priority",
                    engine="desktop-download",
                    engine_version="0.7.2",
                    network_part_size=131072,
                    active_downloads=2,
                    part_retries=0,
                ),
            )
            engine.status.return_value = dict(self.data, schedule="legacy")
            self.assertIsNone(await bot.heartbeat(engine))
            engine.status.return_value = dict(self.data, engine_version="0.4.0")
            self.assertIsNone(await bot.heartbeat(engine))
            engine.status.side_effect = asyncio.TimeoutError
            self.assertIsNone(await bot.heartbeat(engine))
            engine.status.side_effect = asyncio.CancelledError
            with self.assertRaises(asyncio.CancelledError):
                await bot.heartbeat(engine)
