"""Offline regression checks at the SDK, Bot and dashboard boundaries."""

import asyncio
from collections import OrderedDict
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from module import download_stat as stats, web
from module.app import DownloadStatus, TaskNode
from module.pyrogram_extension import record_download_status
from module.user_client import RustUserClient
from module.user_message import UserMessage

MIB = 1024**2


class DownloadProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(stats, "_download_result", {}))
        self.enterContext(patch.object(stats, "_completed", OrderedDict()))
        self.enterContext(
            patch.object(stats, "_download_state", stats.DownloadState.Downloading)
        )
        from module.app import Application
        from module.web_login import Controller

        app = Application("", "", runtime=False)
        app.assign_config(
            {"enable_web": True, "web_login_secret": "only-a-test", "web_port": 80}
        )
        self.http = web.create_web_app(Controller(app)).test_client()
        csrf = self.http.get("/api/session").json["csrf"]
        login = self.http.post(
            "/api/unlock",
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
            json={"password": "only-a-test"},
        )
        self.assertEqual(login.status_code, 200)
        self.csrf = login.json["csrf"]
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.node = TaskNode(chat_id=-123, task_id=1)
        self.client = RustUserClient(SimpleNamespace(is_running=True))
        self.client.engine = SimpleNamespace(root=self.root)

    def rows(self, complete=False):
        return json.loads(
            self.http.get(
                "/get_download_list?already_down=" + str(complete).lower()
            ).data
        )

    async def transfer(
        self, emit, *, media=11, name="one.mp4", size=2 * MIB, skipped=False, reused=0
    ):
        msg = UserMessage(
            dict(
                id=7,
                chat=dict(id="-123", kind="channel", forum=False),
                date=1,
                media=dict(
                    kind="video", id=f"document:{media}", name=name, size=size, date=1
                ),
            )
        )
        path = self.root / "test"

        async def download(*args, progress, **kwargs):
            await emit(progress, size)
            return SimpleNamespace(
                path=path, size=size, skipped=skipped, reused_bytes=reused
            )

        self.client.engine.download = download
        return await self.client.download(
            msg, msg.media_info.media_id, size, path, name, self.node, self.root
        )

    async def test_receipt_replaces_missing_progress_and_verified_skip_is_idempotent(
        self,
    ):
        async def missing(progress, total):
            pass

        async def partial(progress, total):
            progress(total // 2, total)

        for emit in (missing, partial):
            for skipped in (False, True):
                with self.subTest(emit=emit.__name__, skipped=skipped):
                    result, _ = await self.transfer(
                        emit, skipped=skipped, reused=2 * MIB if skipped else 0
                    )
                    self.assertEqual(
                        result,
                        DownloadStatus.SkipDownload
                        if skipped
                        else DownloadStatus.SuccessDownload,
                    )
                    self.assertEqual(len(self.rows(True)), 1)
                    self.assertEqual(self.rows(), self.rows(True))
                    row = self.rows(True)[0]
                    self.assertEqual(float(row["download_progress"]), 100)
                    self.assertEqual(
                        row["status"], "verified_skip" if skipped else "completed"
                    )
                    self.assertEqual(row["new_bytes"], 0 if skipped else 2 * MIB)

    async def test_replaced_media_ignores_late_progress_and_old_receipt(self):
        async def replacement(progress, total):
            progress(total // 2, total)

        async def old(progress, total):
            progress(total // 2, total)
            self.node = TaskNode(chat_id=-123, task_id=2)
            await self.transfer(replacement, name="new.mp4", media=12, size=4 * MIB)
            progress(total, total)

        await self.transfer(old)
        self.assertEqual([item["filename"] for item in self.rows(True)], ["new.mp4"])
        row = stats.get_download_result()[-123][7]
        self.assertEqual(
            (row["task_id"], row["total_size"], row["down_byte"]), (2, 4 * MIB, 4 * MIB)
        )

    async def test_retry_same_media_late_callback_cannot_reopen_a_terminal_row(self):
        callbacks = []

        async def partial(progress, total):
            callbacks.append(progress)
            progress(total // 2, total)
            raise OSError()

        async def verified(progress, total):
            callbacks.append(progress)

        with self.assertRaises(OSError):
            await self.transfer(partial)
        await self.transfer(verified, skipped=True, reused=2 * MIB)
        for callback in callbacks:
            callback(1, 2 * MIB)
        self.assertEqual(len(self.rows(True)), 1)
        self.assertEqual(self.rows()[0]["status"], "verified_skip")

    async def test_unverified_100_and_tail_cancellation_are_not_complete(self):
        for error, state, tail in (
            (OSError(), "failed", 0),
            (asyncio.CancelledError(), "cancelled", 128),
        ):
            with self.subTest(state=state):

                async def fail(progress, total):
                    progress(total - tail, total)
                    self.assertEqual(self.rows(True), [])
                    self.assertLess(float(self.rows()[0]["download_progress"]), 100)
                    raise error

                with self.assertRaises(type(error)):
                    await self.transfer(fail)
                self.assertEqual(self.rows(True), [])
                self.assertEqual(self.rows()[0]["status"], state)
                self.assertLess(float(self.rows()[0]["download_progress"]), 100)

    def test_byte_count_alone_cannot_prove_a_published_file(self):
        stats.record_download_progress(4096, 4096, 11, "one.mp4", 1.0, self.node)
        self.assertEqual(self.rows(True), [])
        self.assertLess(float(self.rows()[0]["download_progress"]), 100)

    async def test_rate_uses_monotonic_deltas_and_expires_while_idle(self):
        with patch.object(stats, "monotonic", create=True, return_value=100.0) as clock:

            async def emit(progress, total):
                # The first cumulative IPC event may include verified history.
                progress(3 * MIB, total)
                self.assertEqual(stats.get_total_download_speed(), 0)
                for second in (1, 2):
                    clock.return_value = 100.0 + second
                    progress((3 + second) * MIB, total)
                    progress((3 + second) * MIB, total)
                    self.assertEqual(stats.get_total_download_speed(), MIB)
                    self.assertEqual(
                        stats.get_download_result()[-123][7]["download_speed"], MIB
                    )
                clock.return_value = 162.0
                self.assertEqual(stats.get_total_download_speed(), 0)
                self.assertEqual(
                    stats.get_download_result()[-123][7]["download_speed"], 0
                )

            await self.transfer(emit, size=5 * MIB, reused=3 * MIB)
            row = self.rows(True)[0]
            self.assertEqual(
                (row["new_bytes"], row["reused_bytes"]), (2 * MIB, 3 * MIB)
            )

    async def test_bot_progress_waits_for_publication_and_filtered_skip_is_excluded(
        self,
    ):
        @record_download_status
        async def transfer(client, msg, types, formats, node):
            if msg.id == 8:
                return DownloadStatus.SkipDownload, None
            await stats.update_download_status(
                4, 4, msg.id, "photo.jpg", 1.0, node, client
            )
            self.assertEqual(self.rows(True), [])
            if msg.id == 9:
                return DownloadStatus.FailedDownload, None
            return DownloadStatus.SuccessDownload, "photo.jpg"

        for mid in (8, 9, 7):
            await transfer(object(), SimpleNamespace(id=mid), [], {}, self.node)
        self.assertEqual([r["id"] for r in self.rows(True)], ["7"])
        self.assertEqual(
            {r["id"]: r["status"] for r in self.rows()},
            {"7": "completed", "9": "failed"},
        )

    async def test_bot_retry_requires_verified_bytes_even_without_callbacks(self):
        import media_downloader as md
        from module.app import Application

        app = Application("", "", runtime=False)
        app.save_path = str(self.root)
        app.temp_save_path = str(self.root / "staging")
        app.file_path_prefix = ["topic"]
        app.file_name_prefix = ["message_id"]
        self.enterContext(patch.object(md, "app", app))
        output = self.root / "11.mp4"
        msg = SimpleNamespace(
            id=11,
            chat=SimpleNamespace(id=self.node.chat_id, title="Test group"),
            date=None,
            media_group_id=None,
            photo=None,
            video=SimpleNamespace(file_size=4, mime_type="video/mp4", file_name="sample.mp4"),
        )
        calls = []

        async def fetch(**kwargs):
            return msg

        async def receive(message, *, file_name, progress, progress_args):
            calls.append(message.id)
            Path(file_name).write_bytes(payload)
            if emit:
                await progress(4, 4, *progress_args)
                self.assertEqual(self.rows(True), [])
            return file_name

        client = SimpleNamespace(get_messages=fetch, download_media=receive)
        self.node.client = self.node.bot = client

        async def download(allowed="mp4"):
            state, _ = await md.download_media(
                client, msg, ["video"], {"video": [allowed]}, self.node
            )
            return state

        self.assertIs(await download("webm"), DownloadStatus.SkipDownload)
        self.assertEqual((calls, self.rows()), ([], []))

        payload, emit = b"same", False
        self.assertIs(await download(), DownloadStatus.SuccessDownload)
        self.assertEqual(len(self.rows(True)), 1)
        for emit in (True, False):
            self.assertIs(await download(), DownloadStatus.SkipDownload)
            self.assertEqual(len(self.rows(True)), 1)
            row = self.rows()[0]
            self.assertEqual(row["status"], "verified_skip")
            self.assertEqual(float(row["download_progress"]), 100)
            self.assertEqual(row["verified_bytes"], 4)
            self.assertEqual((row["new_bytes"], row["reused_bytes"]), (4, 0))

        payload, emit = b"diff", True
        with patch.object(md.logger, "success") as success:
            self.assertIs(await download(), DownloadStatus.FailedDownload)
            success.assert_not_called()
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.rows(True), [])
        self.assertEqual(self.rows()[0]["status"], "failed")
        self.assertEqual(output.read_bytes(), b"same")

    async def test_bot_stop_and_preflight_failures_supersede_prior_success(self):
        import media_downloader as md

        output = self.root / "bot.mp4"
        msg = SimpleNamespace(
            id=12, chat=SimpleNamespace(id=self.node.chat_id),
            video=SimpleNamespace(file_size=4),
        )
        calls = []

        async def fetch(**kwargs):
            return msg

        async def paths(*args):
            return str(output), str(self.root / "stage.mp4"), "mp4"

        async def receive(message, *, file_name, **kwargs):
            calls.append(message.id)
            Path(file_name).write_bytes(b"data")
            if stop:
                self.node.stop_transmission()
            return None if stop == "empty" else file_name

        client = SimpleNamespace(get_messages=fetch, download_media=receive)
        self.node.client = self.node.bot = client
        self.enterContext(patch.object(md, "_get_media_meta", paths))

        async def download():
            return await md.download_media(
                client, msg, ["video"], {"video": ["all"]}, self.node
            )

        stop = None
        self.assertIs((await download())[0], DownloadStatus.SuccessDownload)
        self.assertEqual(len(self.rows(True)), 1)
        output.write_bytes(b"longer")
        with self.subTest(reason="size mismatch"):
            self.assertEqual(await download(), (DownloadStatus.FailedDownload, None))
            self.assertEqual(output.read_bytes(), b"longer")
            self.assertEqual(calls, [12])
            self.assertEqual(self.rows()[0]["status"], "failed")
            self.assertEqual(self.rows(True), [])

        for stop in ("empty", "file", "before"):
            with self.subTest(reason=stop):
                output.unlink(missing_ok=True)
                calls.clear()
                self.node.is_stop_transmission = stop == "before"
                self.assertEqual(await download(), (DownloadStatus.FailedDownload, None))
                self.assertEqual(calls, [] if stop == "before" else [12])
                self.assertFalse(output.exists())
                self.assertEqual(self.rows()[0]["status"], "cancelled")
                self.assertEqual(self.rows(True), [])

    def test_twenty_thousand_receipts_retain_active_rows_and_recent_details_only(self):
        other = TaskNode(chat_id=3, task_id=1)
        stats.begin_download(other, 8, "old", 4, None).finish("failed")
        original = stats.begin_download(self.node, 7, "old", 4, None)
        active = stats.begin_download(self.node, 7, "current", 4, None)
        stats.record_download_progress(2, 4, 7, "current", 0, self.node, active)
        original.finish("completed", 0)
        pending = stats.begin_download(self.node, 6, "waiting", 10, None)
        for mid in range(10, 20_010):
            stats.begin_download(self.node, mid, "file", 8, None).finish("completed", 0)
        self.assertEqual(set(stats._download_result), {self.node.chat_id})
        rows = stats._download_result[self.node.chat_id]
        self.assertEqual(len(rows), stats.MAX_COMPLETED + 2)
        self.assertEqual(len(stats._completed), stats.MAX_COMPLETED)
        self.assertIs(rows[6], pending)
        self.assertIs(rows[7], active)
        self.assertIn(20_009, rows)
        with patch.object(rows[20_009], "snapshot", side_effect=AssertionError):
            current = stats.get_download_result(-123, active_task=1)
            self.assertEqual(list(current[-123]), [7])
            self.assertFalse(stats.get_download_result(-123, active_task=2)[-123])
        # A stale callback must not re-create an evicted empty channel.
        late = stats.begin_download(other, 22, "old", 4, None)
        late.finish("failed")
        for mid in range(1000, 1000 + stats.MAX_COMPLETED):
            stats.begin_download(self.node, mid, "new", 5, None).finish("completed", 0)
        stats.record_download_progress(1, 4, 22, "old", 0, other, late)
        self.assertNotIn(other.chat_id, stats._download_result)

    def test_only_config_keeps_terminal_status_until_its_checkpoint(self):
        for origin in ("bot", "web", "config"):
            node = TaskNode(-123)
            node.web_origin = origin
            node.record_download(3, DownloadStatus.FailedDownload)
            node.record_download(3, DownloadStatus.Downloading)
            for mid in range(5, 1005):
                node.record_download(mid, DownloadStatus.FailedDownload)
            self.assertIs(node.download_status[3], DownloadStatus.Downloading)
            self.assertIn(1004, node.download_status)
            self.assertEqual(len(node.download_status), 1001 if origin == "config" else 257)

    def test_snapshot_survives_concurrent_add_and_unusual_filename(self):
        def add(mid, name):
            stats.record_download_progress(1, 4, mid, name, 1, self.node)

        add(1, "one")
        waiting, release = threading.Event(), threading.Event()
        original = web.format_byte

        def format_while_writing(size):
            waiting.set()
            self.assertTrue(release.wait(3))
            return original(size)

        def write():
            if waiting.wait(3):
                add(2, 'a"b\n😀')
            release.set()

        writer = threading.Thread(target=write)
        writer.start()
        try:
            with patch.object(web, "format_byte", format_while_writing):
                self.assertEqual([item["id"] for item in self.rows()], ["1"])
        finally:
            release.set()
            writer.join()
        self.assertEqual(self.rows()[1]["filename"], 'a"b\n😀')
        stats.get_download_result()[-123][1]["down_byte"] = 99
        self.assertEqual(stats.get_download_result()[-123][1]["down_byte"], 1)

    def test_legacy_write_path_is_closed_even_to_authenticated_get_users(self):
        for action in ("pause", "continue", "bogus"):
            reply = self.http.post(
                "/set_download_state?state=" + action,
                headers={"Origin": "http://localhost", "X-CSRF-Token": self.csrf},
                json={},
            )
            self.assertEqual(reply.status_code, 404)
            self.assertIs(stats.get_download_state(), stats.DownloadState.Downloading)

    def test_completed_snapshots_exclude_unverified_rows(self):
        attempt = stats.begin_download(self.node, 1, "draft.bin", 100, 1)
        stats.record_download_progress(100, 100, 1, "draft.bin", 0, self.node, attempt)
        self.assertEqual(self.rows(True), [])
        self.assertEqual(len(self.rows()), 1)
