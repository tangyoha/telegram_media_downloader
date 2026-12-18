"""Regression tests for the local account proxy and Bot-only transport."""

import asyncio
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import media_downloader as md
from module.app import DownloadStatus, TaskNode
from module.app import Application
from module.user_client import engine_proxy, RustUserClient


class EngineBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def test_proxy_is_explicit_matches_master_and_never_reinterprets_http(self):
        self.assertIsNone(engine_proxy({}))
        for scheme in ("http", "socks5", "socks4"):
            self.assertEqual(
                engine_proxy(dict(scheme=scheme, hostname="localhost", port=1234)),
                dict(scheme=scheme, hostname="127.0.0.1", port=1234),
            )
            self.assertEqual(
                engine_proxy(dict(scheme=scheme, hostname="proxy.lan", port="1234"))[
                    "port"
                ],
                1234,
            )
        for host in ("http://example.com", "wrong@host", "999.0.0.1"):
            with self.assertRaises(ValueError):
                engine_proxy(dict(hostname=host, scheme="http", port=1234))

    def test_reject_ambiguous_proxy_before_login(self):
        base = dict(scheme="socks5", hostname="127.0.0.1", port="1234")
        self.assertEqual(engine_proxy(base), {**base, "port": 1234})
        for invalid in (True, 0, -1, 65536, 1.9, "+1", " 1", "１２", None, []):
            with (
                self.subTest(port=invalid),
                self.assertRaisesRegex(ValueError, "proxy"),
            ):
                engine_proxy({**base, "port": invalid})
        for invalid in (
            False,
            [],
            "remote",
            {**base, "password": "private"},
            {**base, "username": "private"},
        ):
            with self.assertRaisesRegex(ValueError, "proxy") as err:
                engine_proxy(invalid)
            self.assertNotIn("private", str(err.exception))

    def test_bot_attachment_publish_never_replaces_an_existing_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source, final = base / "part", base / "result.bin"
            source.write_bytes(b"new")
            final.write_bytes(b"old")
            with self.assertRaises(FileExistsError):
                md._move_to_download_path(str(source), str(final))
            self.assertEqual(
                (source.read_bytes(), final.read_bytes()), (b"new", b"old")
            )
            final.unlink()
            final.mkdir()
            with self.assertRaises(OSError):
                md._move_to_download_path(str(source), str(final))
            self.assertEqual(list(final.iterdir()), [])
            final.rmdir()
            md._move_to_download_path(str(source), str(final))
            self.assertFalse(source.exists())
            self.assertEqual(final.read_bytes(), b"new")

    def test_bot_attachment_cross_device_copy_is_never_visible_until_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source, final = base / "part", base / "result.bin"
            source.write_bytes(b"complete")
            original = md._publish_attachment

            def crossed(staged, target):
                if staged == source:
                    raise OSError(md.errno.EXDEV, "different filesystem")
                self.assertFalse(target.exists())
                self.assertEqual(staged.read_bytes(), b"complete")
                original(staged, target)

            with patch.object(md, "_publish_attachment", side_effect=crossed):
                md._move_to_download_path(str(source), str(final))
            self.assertEqual(list(base.iterdir()), [final])
            self.assertEqual(final.read_bytes(), b"complete")

    async def test_bot_attachment_never_logs_raw_transport_errors(self):
        from module import pyrogram_extension as ext

        client = NS(download_media=AsyncMock(side_effect=OSError("private-fixture")))
        node = TaskNode(chat_id=1, bot=client)
        node.client = client
        message = NS(id=2, photo=NS(file_size=3))
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(md, "logger") as log,
            patch.object(md, "fetch_message", AsyncMock(return_value=message)) as fetch,
            patch.object(
                md,
                "_get_media_meta",
                AsyncMock(
                    return_value=(
                        str(Path(folder) / "image.jpg"),
                        str(Path(folder) / "stage.jpg"),
                        "jpg",
                    )
                ),
            ),
            patch.object(ext, "logger", log),
        ):
            for phase in ("download", "fetch"):
                if phase == "fetch":
                    fetch.side_effect = OSError("private-fixture")
                status, _ = await md.download_media(
                    client, message, ["photo"], {"photo": ["all"]}, node
                )
                self.assertEqual(status, DownloadStatus.FailedDownload)
            client.download_media.assert_awaited_once()
            await ext.retry(client.download_media, max_attempts=1, wait_second=0)
            self.assertNotIn("private-fixture", str(log.mock_calls))
            self.assertNotIn("exc_info=True", str(log.mock_calls))
            log.exception.assert_not_called()

    async def test_foreign_pyrogram_client_never_downloads(self):
        client = NS(download_media=AsyncMock(), get_messages=AsyncMock())
        node = TaskNode(chat_id=1)
        result = await md.download_media(client, NS(id=9), ["photo"], {}, node)
        self.assertEqual(result, (DownloadStatus.FailedDownload, None))
        client.download_media.assert_not_awaited()
        client.get_messages.assert_not_awaited()

    async def test_drain_precedes_worker_cancel_even_during_shutdown(self):
        log = []

        async def work():
            try:
                await asyncio.Future()
            finally:
                log.append("worker")

        task = asyncio.create_task(work())
        await asyncio.sleep(0)
        client = RustUserClient(None)
        client.drain = AsyncMock(side_effect=lambda: log.append("drained"))
        client.stop = AsyncMock(side_effect=lambda: log.append("stopped"))
        with patch.object(md, "app", NS(bot_token=None)):
            controller = NS(close=AsyncMock(side_effect=lambda: log.append("web")))
            await md._shutdown(client, [], [task], controller)
        self.assertEqual(log, ["drained", "web", "worker", "stopped"])

    async def test_abort_paused_queue_on_restart(self):
        app = NS(
            is_running=True,
            restart_program=False,
            bot_token="",
            chat_download_config={},
        )
        queue = asyncio.Queue()
        await queue.put(1)
        with patch.object(md, "app", app), patch.object(md, "queue", queue):
            task = asyncio.create_task(md.run_until_all_task_finish())
            await asyncio.sleep(0)
            app.restart_program = True
            await asyncio.wait_for(task, 3)


class ReleaseBoundary(unittest.IsolatedAsyncioTestCase):
    def test_explains_migration_without_echoing_supplied_config(self):
        for settings, hint in [
            (dict(download_engine="sensitive"), "download_engine"),
            (dict(telegram_backend="sensitive"), "rust_ipc"),
            (dict(telegram_schedule="sensitive"), "priority"),
            (dict(telegram_schedule="legacy"), "single"),
        ]:
            with (
                self.subTest(hint=hint),
                patch.object(md, "logger") as log,
                patch.object(
                    md,
                    "_load_config",
                    side_effect=lambda: md.app.assign_config(settings),
                ),
            ):
                self.assertFalse(md._check_config())
                self.assertIn(hint, log.error.call_args.args[1])
                message = log.error.call_args.args[1]
                if "telegram_schedule" in settings:
                    self.assertIn("telegram_schedule: priority or single", message)
                else:
                    self.assertIn("telegram_backend: rust_ipc", message)
                    self.assertIn("Back up", message)
                self.assertNotIn("sensitive", str(log.error.call_args))

    def test_single_chat_migrates_filter_range_and_retries_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "config.yaml", Path(tmp) / "data.yaml"
            a.write_text(
                "media_types: []\nfile_formats: {}\nchat_id: -100123\n"
                "last_read_message_id: 34\nend_message_id: 50\nlimit: 7\n"
                "download_filter: 'id > 3'\nupload_telegram_chat_id: dst\n"
                "ids_to_retry: [17, 19]\n",
                encoding="utf8",
            )
            b.write_text("ids_to_retry: [17, 20]\n", encoding="utf8")
            for _ in range(2):
                app = Application(str(a), str(b), "test")
                self.addCleanup(app.executor.shutdown)
                app.load_config()
                chat = app.chat_download_config[-100123]
                self.assertEqual(
                    (chat.last_read_message_id, chat.end_message_id, chat.limit),
                    (34, 50, 7),
                )
                self.assertEqual(chat.download_filter, "id > 3")
                self.assertEqual(chat.upload_telegram_chat_id, "dst")
                self.assertEqual(chat.ids_to_retry, [17, 19, 20])
                app.update_config()
                self.assertNotIn("ids_to_retry", app.config)
                self.assertEqual(app.config["chat_id"], -100123)
                self.assertEqual(app.config["limit"], 7)
                self.assertNotIn("chat", app.config)
                self.assertNotIn("ids_to_retry", app.app_data)

    def test_ambiguous_legacy_options_never_drop_filter_or_retry_ids(self):
        app = Application("unused", "unused", "test")
        self.addCleanup(app.executor.shutdown)
        cfg = dict(media_types=[], file_formats={})
        rows = [{"chat_id": 1}, {"chat_id": 2}]
        for settings in [
            dict(chat_id=1, chat=rows),
            dict(chat_id=True),
            dict(chat_id=1, download_filter={2: "id > 3"}),
            dict(chat=rows, ids_to_retry=[1]),
            dict(chat=rows, limit=1),
            dict(chat=[{"chat_id": 1}, {"chat_id": "1"}]),
            dict(chat_id=1, ids_to_retry=[True]),
        ]:
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                app.assign_config({**cfg, **settings})
        app.assign_config({**cfg, "chat": rows})
        with self.assertRaisesRegex(ValueError, "ids_to_retry"):
            app.assign_app_data({"ids_to_retry": [3]})
        with self.assertRaisesRegex(ValueError, "unique"):
            app.assign_app_data({"chat": rows + rows})
        app.assign_app_data({"chat": [{"chat_id": "1", "ids_to_retry": [2]}]})
        self.assertEqual(app.chat_download_config[1].ids_to_retry, [2])

    def test_web_is_opt_in_and_requires_a_password(self):
        app = Application("unused", "unused", "test")
        cfg = dict(media_types=[], file_formats={}, chat=[{"chat_id": "example"}])
        app.assign_config(cfg)
        self.assertFalse(app.enable_web)
        self.assertEqual(app.web_host, "127.0.0.1")
        with self.assertRaisesRegex(ValueError, "web_login_secret"):
            app.assign_config({**cfg, "enable_web": True})
        # debug_web survives on disk but has no effect. The web server policy
        # independently requires a pinned HTTPS reverse proxy off loopback.
        app.assign_config(
            {
                **cfg,
                "enable_web": True,
                "web_login_secret": "example",
                "debug_web": True,
                "web_host": "0.0.0.0",
            }
        )
        self.assertFalse(app.debug_web)
        from module.web_security import policy

        with self.assertRaises(ValueError):
            policy(app)

    async def test_text_retries_preserve_utf8_and_reject_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            config = NS(save_path=tmp, get_file_save_path=lambda *args: tmp)
            msg = NS(id=24, chat=None, date=None, text="中\r\n文\rthree\nfour")
            target = folder / "24.txt"

            async def save():
                status, name = await md.save_msg_to_file(config, 42, msg)
                self.assertEqual(Path(name), target)
                return status

            self.assertIs(await save(), DownloadStatus.SuccessDownload)
            encoded = msg.text.encode("utf-8")
            self.assertEqual(target.read_bytes(), encoded)
            self.assertIs(await save(), DownloadStatus.SkipDownload)

            # An older Windows writer translated every LF, even after CR.
            old = encoded.replace(b"\n", b"\r\n")
            target.write_bytes(old)
            self.assertIs(await save(), DownloadStatus.SkipDownload)
            self.assertEqual(target.read_bytes(), old)

            for data in (b"\xff", encoded + b"!", b"X" + encoded[1:]):
                target.write_bytes(data)
                with self.assertRaises(FileExistsError):
                    await save()
                self.assertEqual(target.read_bytes(), data)

            target.write_bytes(encoded)
            alias = folder / "linked.txt"
            alias.hardlink_to(target)
            with self.assertRaises(FileExistsError):
                await save()
            self.assertEqual(alias.read_bytes(), encoded)

    async def test_status_failure_does_not_lose_or_duplicate_queue_results(self):
        for bot in (object(), None):
            node = TaskNode(42, bot=bot)
            node.total_task = 2
            node.is_running = True
            work = asyncio.Queue()
            for message_id in (8, 9):
                await work.put((NS(id=message_id), node))
            saved = []
            app = NS(
                is_running=True,
                download_failed=False,
                set_download_id=lambda _, mid, status: saved.append((mid, status)),
            )
            with (
                patch.object(md, "app", app),
                patch.object(md, "queue", work),
                patch.object(md, "download_task", side_effect=FileExistsError),
                patch("module.pyrogram_extension.logger") as log,
                patch(
                    "module.pyrogram_extension._report_bot_status",
                    new=AsyncMock(side_effect=OSError("private failure detail")),
                ) as status_update,
            ):
                task = asyncio.create_task(md.worker(None))
                try:
                    await asyncio.wait_for(work.join(), 5)
                    self.assertFalse(task.done())
                    self.assertTrue(node.is_finish())
                    self.assertEqual(
                        (node.total_download_task, node.failed_download_task), (2, 2)
                    )
                    self.assertEqual(status_update.await_count, 2)
                    self.assertNotIn(
                        "private failure detail", str(log.debug.call_args_list)
                    )
                    self.assertEqual(app.download_failed, bot is None)
                    expected = [(i, DownloadStatus.FailedDownload) for i in (8, 9)]
                    self.assertEqual(list(node.download_status.items()), expected)
                    self.assertEqual(saved, expected if bot is None else [])
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_bot_worker_finishes_a_conflicting_text_download(self):
        node = TaskNode(42, bot=object())
        node.total_task = 1
        node.is_running = True
        queue = asyncio.Queue()
        await queue.put((NS(id=7), node))
        with (
            patch.object(md, "app", NS(is_running=True)),
            patch.object(md, "queue", queue),
            patch.object(md, "download_task", side_effect=FileExistsError),
            patch(
                "module.pyrogram_extension.report_bot_status", new_callable=AsyncMock
            ) as progress,
        ):
            task = asyncio.create_task(md.worker(None))
            try:
                await asyncio.wait_for(queue.join(), 5)
                self.assertEqual(node.download_status[7], DownloadStatus.FailedDownload)
                self.assertTrue(node.is_finish())
                self.assertEqual(
                    (node.total_download_task, node.failed_download_task), (1, 1)
                )
                progress.assert_awaited_once()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
