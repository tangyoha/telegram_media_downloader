"""With the Web page enabled, a Bot that cannot connect must not hold anything back."""

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from ruamel.yaml.error import YAMLError

import media_downloader as md
from module import bot
from module.app import Application
from module.web_login import BOT_PATIENCE, Controller
from tests.test_user_ipc import settings


class BotStartupTests(unittest.TestCase):
    def run_main(self, start_bot, *, web, during):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = Application(str(root / "config.yaml"), str(root / "data.yaml"))
        self.addCleanup(app.executor.shutdown)
        self.addCleanup(asyncio.set_event_loop, None)
        self.addCleanup(app.loop.close)
        app.session_file_path = str(root)
        app.config = settings()
        app.assign_config(app.config)
        app.save_path = str(root / "files")
        app.bot_token, app.api_id, app.api_hash = "111:fixture", 1, "fixture"
        app.enable_web = web
        me = NS(id=1, title="Fixture")
        client = Mock(me=me, start=AsyncMock(), drain=AsyncMock(), stop=AsyncMock())
        registry = Mock(start=AsyncMock(), close=AsyncMock(), dispatch=AsyncMock())
        controller = Controller(app)

        async def serve(producer=None):
            await during(controller, registry)

        with (
            patch.object(md, "app", app),
            patch.object(app, "pre_run"),
            patch.object(app, "update_config"),
            patch.object(md, "create_user_client", return_value=client),
            patch.object(md, "init_web", return_value=Mock(controller=controller)),
            patch.object(md.first_run, "announce"),
            patch("module.web_tasks.TaskRegistry", return_value=registry),
            patch.object(md, "start_download_bot", start_bot),
            patch.object(md, "stop_download_bot", AsyncMock()) as self.stopped,
            patch.object(md, "quiesce_bot"),
            patch.object(md, "download_all_chat", AsyncMock()),
            patch.object(md, "run_until_all_task_finish", serve),
        ):
            result = md.main()
        return result, controller

    def test_the_page_works_while_the_bot_is_still_connecting(self):
        cancelled = []

        async def never(*args):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

        async def during(controller, registry):
            await asyncio.sleep(0)
            self.assertEqual(controller.phase, "connected")
            registry.start.assert_awaited_once()
            self.assertIsNone(controller.snapshot("me")["bot"])
            with patch("module.web_login.BOT_PATIENCE", -1):
                self.assertEqual(controller.snapshot("me")["bot"], "connecting")

        result, _ = self.run_main(never, web=True, during=during)
        self.assertTrue(result)
        self.assertEqual(cancelled, [True])

    def test_a_network_failure_is_tried_again_and_a_bad_token_is_not(self):
        attempts = []

        async def flaky(*args):
            attempts.append(1)
            if len(attempts) < 3:
                raise ConnectionError

        async def settle(controller, registry):
            for _ in range(20):
                await asyncio.sleep(0)

        with patch.object(md, "BOT_RETRY_DELAY", 0):
            result, controller = self.run_main(flaky, web=True, during=settle)
        self.assertEqual((result, len(attempts), self.stopped.await_count), (True, 3, 3))
        self.assertIsNone(controller.snapshot("me")["bot"])

        attempts.clear()

        async def refused(*args):
            attempts.append(1)
            raise bot.pyrogram.errors.AccessTokenInvalid

        result, controller = self.run_main(refused, web=True, during=settle)
        self.assertEqual((result, len(attempts)), (True, 1))
        state = controller.snapshot("me")
        self.assertEqual((state["bot"], state["botError"]), ("failed", "AccessTokenInvalid"))

    def test_only_failures_that_can_pass_are_tried_again(self):
        errors = bot.pyrogram.errors
        for exc, later in (
            # Pyrogram parses the empty reply of a dropped connection.
            (KeyError(0), True), (TimeoutError(), True), (OSError("proxy"), True),
            (errors.FloodWait(value=60), True), (errors.InternalServerError(), True),
            (errors.AccessTokenInvalid(), False), (errors.AuthKeyUnregistered(), False),
            (ValueError("bot_identity_mismatch"), False), (YAMLError(), False),
            (sqlite3.OperationalError("locked"), False),
            (PermissionError(13, "denied", "bot.yaml"), False),
        ):
            with self.subTest(type(exc).__name__):
                self.assertIs(md._bot_may_connect_later(exc), later)

    def test_without_the_page_a_bot_that_cannot_start_still_ends_the_program(self):
        ran = []

        async def during(*args):
            ran.append(True)

        result, _ = self.run_main(AsyncMock(side_effect=ConnectionError), web=False, during=during)
        self.assertFalse(result)
        self.assertFalse(ran)

    def test_the_notice_waits_for_an_unusually_long_start(self):
        controller = Controller(NS())
        with patch("module.web_login.time.monotonic", return_value=100) as now:
            self.assertIsNone(controller.bot_status())
            controller.bot_since = 100
            self.assertIsNone(controller.bot_status())
            now.return_value += BOT_PATIENCE + 1
            self.assertEqual(controller.bot_status(), "connecting")


class BotDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_interrupted_start_is_released(self):
        for connected, initialized, expected in (
            (True, True, "stop"), (True, False, "disconnect"), (False, False, "session"),
        ):
            client = NS(
                is_connected=connected, is_initialized=initialized,
                stop=AsyncMock(), disconnect=AsyncMock(),
                session=NS(stop=AsyncMock()), storage=NS(conn=object(), close=AsyncMock()),
            )
            instance = bot.DownloadBot()
            instance.bot = client
            with self.subTest(expected), patch.object(bot, "_bot", instance):
                await bot.stop_download_bot()
            self.assertEqual(client.stop.await_count, expected == "stop")
            self.assertEqual(client.disconnect.await_count, expected == "disconnect")
            self.assertEqual(client.session.stop.await_count, expected == "session")
            self.assertEqual(client.storage.close.await_count, expected == "session")

    async def test_a_session_that_fails_again_while_closing_is_released(self):
        client = NS(
            is_connected=False,
            session=NS(stop=AsyncMock(side_effect=bot.pyrogram.errors.Unauthorized())),
            storage=NS(conn=object(), close=AsyncMock()),
        )
        instance = bot.DownloadBot()
        instance.bot = client
        with patch.object(bot, "_bot", instance):
            await bot.stop_download_bot()
        client.storage.close.assert_awaited_once()
