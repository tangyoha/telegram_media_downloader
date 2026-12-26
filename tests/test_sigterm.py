"""Interrupt an offline YAML scan before the first periodic checkpoint."""

import asyncio
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import media_downloader as md
from module.app import Application, DownloadStatus
from module.web_login import Controller
from tests.web_fixture import Client


def _interrupt_scan(root, startup=None):
    """Run only in the child so a missing handler cannot kill the test runner."""
    cfg, data = root / "config.yaml", root / "data.yaml"
    app = Application(str(cfg), str(data))
    app.session_file_path = str(root)
    app.load_config()
    client = Client(root)
    client.signed = True
    client.drain = AsyncMock()
    client.stop = AsyncMock()
    handlers = {}

    async def interrupt():
        if os.name == "posix":
            os.kill(os.getpid(), signal.SIGTERM)
        else:
            app.loop.call_soon(handlers[signal.SIGTERM])
        await asyncio.Future()  # Shutdown must cancel the wait.

    async def scan(client, rule, node):
        node.record_download(8, DownloadStatus.SuccessDownload)
        app.set_download_id(node, 8, DownloadStatus.SuccessDownload)
        node.record_download(9, DownloadStatus.Downloading)
        await interrupt()

    if startup == "user":
        client.start = interrupt
        client.engine = SimpleNamespace(cooldown_seconds=600)

    with ExitStack() as stack:
        stack.callback(app.loop.close)
        stack.callback(app.executor.shutdown)
        stack.callback(client.journal.close)
        stack.enter_context(patch.object(md, "app", app))
        stack.enter_context(patch.object(md, "create_user_client", return_value=client))
        stack.enter_context(patch.object(md, "download_chat_task", scan))
        if startup == "bot":
            app.bot_token, app.api_id, app.api_hash = "fixture", 1, "fixture"
            client.engine = SimpleNamespace(cooldown_seconds=600)
            stack.enter_context(patch.object(md, "start_download_bot", lambda *args: interrupt()))
        web = stack.enter_context(patch.object(md, "init_web"))
        web.return_value.controller = Controller(app)
        stack.enter_context(patch.object(md.first_run, "announce"))
        if os.name != "posix":
            # Windows terminates a process unconditionally for SIGTERM.
            stack.enter_context(patch.object(md, "os", SimpleNamespace(name="posix")))
            stack.enter_context(patch.object(app.loop, "add_signal_handler", handlers.__setitem__))
            stack.enter_context(patch.object(app.loop, "remove_signal_handler", handlers.pop))
        if not md.main() or handlers or asyncio.all_tasks(app.loop):
            raise AssertionError("Shutdown failed or left pending work")
        client.drain.assert_awaited_once()
        client.stop.assert_awaited_once()


class StopCheckpointTests(unittest.TestCase):
    def test_sigterm_interrupts_startup_during_a_cooldown(self):
        for web, stage in [(True, "user"), (True, "bot"), (False, "bot")]:
            with self.subTest(web=web, stage=stage), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "config.yaml").write_text(
                    f"enable_web: {str(web).lower()}\nweb_login_secret: test-only\n",
                    encoding="utf-8",
                )
                result = subprocess.run(
                    [
                        sys.executable, "-c",
                        "from tests.test_sigterm import _interrupt_scan, Path, sys; "
                        "_interrupt_scan(Path(sys.argv[1]), startup=sys.argv[2])",
                        tmp, stage,
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_sigterm_saves_cursor_and_retries(self):
        for web in (False, True):
            with self.subTest(web=web), tempfile.TemporaryDirectory() as tmp:
                cfg, data = Path(tmp) / "config.yaml", Path(tmp) / "data.yaml"
                cfg.write_text(
                    f"enable_web: {str(web).lower()}\nweb_login_secret: test-only\n"
                    "chat:\n- chat_id: -100123\n  last_read_message_id: 8\n",
                    encoding="utf-8",
                )
                data.write_text("chat:\n- chat_id: -100123\n  ids_to_retry: [6, 8]\n", encoding="utf-8")
                result = subprocess.run(
                    [
                        sys.executable, "-c",
                        "from tests.test_sigterm import _interrupt_scan, Path, sys; "
                        "_interrupt_scan(Path(sys.argv[1]))",
                        tmp,
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
                restarted = Application(str(cfg), str(data), runtime=False)
                restarted.load_config()
                rule = restarted.chat_download_config[-100123]
                self.assertEqual(rule.last_read_message_id, 9)
                self.assertEqual(rule.ids_to_retry, [6, 9])
