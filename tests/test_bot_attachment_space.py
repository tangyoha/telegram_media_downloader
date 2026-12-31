"""Exercise disk warnings through the Bot download entry point, without Telegram."""

import asyncio
import errno
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any, Callable
from unittest.mock import AsyncMock, Mock, call, patch

import media_downloader as md
from module.app import DownloadStatus, TaskNode
from module.download_stat import get_download_result
from module.user_client import RustUserClient
from module.user_message import UserMessage
from tests.test_file_turns import schedule
from tests.test_user_ipc import row


class BotAttachmentSpaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.staging = root / "private-stage"
        self.destination = root / "private-output"
        self.staging.mkdir()
        self.destination.mkdir()
        self.target = self.destination / "new" / "album" / "private.jpg"
        self.message = NS(id=23, chat=NS(id=91), photo=NS(file_size=5))
        self.started: list[int] = []
        self.client = NS(
            get_messages=AsyncMock(return_value=self.message),
            download_media=AsyncMock(side_effect=self.write),
        )
        self.node = TaskNode(chat_id=91, bot=self.client)
        self.node.client = self.client
        self.log = self.enterContext(patch.object(md, "logger"))
        self.usage = self.enterContext(
            patch.object(md.shutil, "disk_usage", return_value=NS(free=3))
        )
        paths = (str(self.target), str(self.staging / "chat" / "private.jpg"), "jpg")
        self.enterContext(patch.object(md, "_get_media_meta", return_value=paths))

    def running_app(self) -> None:
        app = NS(
            is_running=True,
            media_types=["photo"],
            file_formats={"photo": ["all"]},
            enable_download_txt=False,
            hide_file_name=True,
            cloud_drive_config=NS(enable_upload_file=False),
            upload_file=AsyncMock(return_value=False),
        )
        self.enterContext(patch.object(md, "app", app))

    def separate_volumes(self) -> None:
        find_volume = md._attachment_volume

        def volume(directory: Path) -> tuple[Path, int] | None:
            found = find_volume(directory)
            if found and found[0].is_relative_to(self.destination):
                return found[0], found[1] + 1
            return found

        self.enterContext(patch.object(md, "_attachment_volume", volume))

    def force_copy(self) -> Mock:
        publish = md._publish_attachment

        def cross_device(source: Path, target: Path) -> None:
            if source.is_relative_to(self.staging):
                raise OSError(errno.EXDEV, "different filesystem")
            # Even an existing target can be discovered only after a full copy.
            self.assertEqual(source.parent.parent, target.parent)
            self.assertEqual(source.read_bytes(), b"photo")
            publish(source, target)

        return self.enterContext(
            patch.object(md, "_publish_attachment", side_effect=cross_device)
        )

    async def write(self, message: NS, *, file_name: str, **kwargs: object) -> str:
        self.started.append(self.log.warning.call_count)
        Path(file_name).write_bytes(b"photo")
        return file_name

    async def download(self) -> tuple[DownloadStatus, str | None]:
        return await md.download_media(
            self.client, self.message, ["photo"], {"photo": ["all"]}, self.node
        )

    async def test_shared_volume_warns_once_before_transfer_and_still_publishes(
        self,
    ) -> None:
        self.assertEqual(
            await self.download(), (DownloadStatus.SuccessDownload, str(self.target))
        )
        self.assertEqual(self.target.read_bytes(), b"photo")
        self.assertEqual(self.started, [1])
        self.usage.assert_called_once_with(self.staging)
        self.log.warning.assert_called_once()
        self.assertEqual(
            self.log.warning.call_args.args[1:], ("temporary and destination", 5, 3)
        )
        self.assertNotIn("private", str(self.log.warning.call_args))
        self.assertEqual(get_download_result(91)[91][23]["status"], "completed")

    async def test_exactly_one_copy_fits_on_shared_volume(self) -> None:
        self.usage.return_value = NS(free=5)
        self.assertEqual(
            await self.download(), (DownloadStatus.SuccessDownload, str(self.target))
        )
        self.usage.assert_called_once_with(self.staging)
        self.log.warning.assert_not_called()

    async def test_cross_volume_probes_nearest_parents_only_once_across_retries(
        self,
    ) -> None:
        self.separate_volumes()
        self.usage.side_effect = [NS(free=2), NS(free=1)]

        async def retry(message: NS, *, file_name: str, **kwargs: object) -> str | None:
            if self.client.download_media.await_count == 1:
                self.started.append(self.log.warning.call_count)
                return None
            return await self.write(message, file_name=file_name)

        self.client.download_media.side_effect = retry
        self.assertEqual(
            await self.download(), (DownloadStatus.SuccessDownload, str(self.target))
        )
        self.assertEqual(self.started, [2, 2])
        self.assertEqual(
            self.usage.call_args_list, [call(self.staging), call(self.destination)]
        )
        self.assertEqual(
            [entry.args[1:] for entry in self.log.warning.call_args_list],
            [("temporary", 5, 2), ("destination", 5, 1)],
        )

    async def test_cross_device_copy_can_precede_existing_target_comparison(
        self,
    ) -> None:
        self.separate_volumes()
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"photo")
        self.usage.side_effect = [NS(free=5), NS(free=1)]
        attempt = self.force_copy()
        self.assertEqual(await self.download(), (DownloadStatus.SkipDownload, None))
        self.assertEqual(attempt.call_count, 2)
        self.assertEqual(
            self.usage.call_args_list, [call(self.staging), call(self.target.parent)]
        )
        self.assertEqual(self.started, [1])
        self.log.warning.assert_called_once()
        self.assertEqual(self.log.warning.call_args.args[1:], ("destination", 5, 1))
        self.assertEqual(get_download_result(91)[91][23]["status"], "verified_skip")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
        self.assertEqual(self.target.read_bytes(), b"photo")

    async def test_bind_mount_copy_estimates_free_space_without_another_probe(
        self,
    ) -> None:
        # Separate bind mounts can share st_dev and still reject a hard link.
        self.force_copy()
        self.usage.side_effect = [NS(free=7), AssertionError("unexpected second probe")]
        copy = md.shutil.copyfile
        before_copy = []

        def copy_file(source: Path, staged: Path) -> Path:
            before_copy.append(self.log.warning.call_count)
            return copy(source, staged)

        with patch.object(md.shutil, "copyfile", copy_file):
            self.assertEqual(
                await self.download(),
                (DownloadStatus.SuccessDownload, str(self.target)),
            )
        self.assertEqual(self.started, [0])
        self.usage.assert_called_once_with(self.staging)
        self.assertEqual(before_copy, [1])
        self.log.warning.assert_called_once()
        self.assertIn(
            "estimated {} bytes available", self.log.warning.call_args.args[0]
        )
        self.assertEqual(
            self.log.warning.call_args.args[1:], ("destination copy", 5, 2)
        )
        self.assertEqual(self.target.read_bytes(), b"photo")

    async def test_copy_only_warns_if_initial_space_fits_exactly_one_copy(self) -> None:
        self.force_copy()
        for first, warning in (
            (ValueError("private-error"), None),
            (NS(free=4), ("temporary and destination", 5, 4)),
            (NS(free=5), ("destination copy", 5, 0)),
            (NS(free=10), None),
        ):
            with self.subTest(first=first):
                self.target.unlink(missing_ok=True)
                self.usage.reset_mock()
                self.log.warning.reset_mock()
                self.usage.side_effect = [
                    first,
                    AssertionError("unexpected second probe"),
                ]
                self.assertEqual(
                    await self.download(),
                    (DownloadStatus.SuccessDownload, str(self.target)),
                )
                self.usage.assert_called_once()
                if warning is None:
                    self.log.warning.assert_not_called()
                else:
                    self.log.warning.assert_called_once()
                    self.assertEqual(self.log.warning.call_args.args[1:], warning)
                self.assertEqual(self.target.read_bytes(), b"photo")

    async def test_distinct_volumes_do_not_subtract_staging_from_destination(
        self,
    ) -> None:
        self.separate_volumes()
        self.force_copy()
        self.usage.side_effect = [NS(free=7), NS(free=7), AssertionError("extra probe")]
        self.assertEqual(
            await self.download(), (DownloadStatus.SuccessDownload, str(self.target))
        )
        self.assertEqual(self.usage.call_count, 2)
        self.log.warning.assert_not_called()

    async def test_probe_thread_failure_still_downloads_and_publishes(self) -> None:
        to_thread = asyncio.to_thread

        async def run(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            if func is md._attachment_space:
                raise RuntimeError("private-error")
            return await to_thread(func, *args, **kwargs)

        self.running_app()
        self.force_copy()
        with patch.object(asyncio, "to_thread", run):
            await md.consume_download(self.client, self.message, self.node)
        self.assertEqual(self.node.success_download_task, 1)
        self.assertEqual(self.node.failed_download_task, 0)
        self.usage.assert_not_called()
        self.client.download_media.assert_awaited_once()
        self.log.warning.assert_not_called()
        self.log.error.assert_not_called()

    async def test_stalled_probe_releases_queue_after_stop(self) -> None:
        self.running_app()
        queue = schedule(self, partial(md.consume_download, self.client), slots=3)
        loop = asyncio.get_running_loop()
        entered, exited = asyncio.Event(), asyncio.Event()
        release = threading.Event()

        def blocked(directory: Path) -> NS:
            loop.call_soon_threadsafe(entered.set)
            release.wait(8)
            loop.call_soon_threadsafe(exited.set)
            return NS(free=0)

        self.usage.side_effect = blocked
        await queue.put((self.message, self.node))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            self.node.stop_transmission()
            following = AsyncMock(return_value="ready")
            result = await asyncio.wait_for(queue.submit(TaskNode(92), following), 2)
            self.assertEqual(result, "ready")
            self.assertFalse(exited.is_set())
        finally:
            release.set()
            await asyncio.wait_for(exited.wait(), 3)
        self.client.download_media.assert_not_awaited()
        self.log.warning.assert_not_called()

    async def test_probe_cancellation_is_not_swallowed(self) -> None:
        with patch.object(asyncio, "to_thread", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.download()
        self.client.download_media.assert_not_awaited()

    async def test_inaccessible_probe_does_not_mask_another_volume_or_leak_paths(
        self,
    ) -> None:
        self.separate_volumes()
        self.usage.side_effect = [ValueError("private-error"), NS(free=0)]
        self.assertEqual(
            await self.download(), (DownloadStatus.SuccessDownload, str(self.target))
        )
        self.log.warning.assert_called_once()
        self.assertEqual(self.log.warning.call_args.args[1:], ("destination", 5, 0))
        self.assertNotIn("private", str(self.log.warning.call_args))
        self.log.error.assert_not_called()

    async def test_unknown_size_does_not_probe_or_suppress_existing_retries(
        self,
    ) -> None:
        self.client.download_media.side_effect = None
        self.client.download_media.return_value = None
        for size in (None, 0):
            with self.subTest(size=size):
                self.message.photo.file_size = size
                self.client.download_media.reset_mock()
                self.assertEqual(
                    await self.download(), (DownloadStatus.FailedDownload, None)
                )
                self.assertEqual(self.client.download_media.await_count, 3)
        self.usage.assert_not_called()
        self.log.warning.assert_not_called()

    async def test_pause_during_probe_is_honored_before_transfer(self) -> None:
        loop = asyncio.get_running_loop()
        wait_resume = self.node.wait_resume
        parked = asyncio.Event()

        def pause(directory: Path) -> NS:
            loop.call_soon_threadsafe(self.node.pause, True)
            return NS(free=5)

        async def wait() -> None:
            if self.node.is_paused:
                parked.set()
            await wait_resume()

        self.usage.side_effect = pause
        self.node.wait_resume = wait
        task = asyncio.create_task(self.download())
        try:
            await asyncio.wait_for(parked.wait(), 3)
            self.client.download_media.assert_not_awaited()
        finally:
            self.node.pause(False)
            result = await task
        self.assertEqual(result, (DownloadStatus.SuccessDownload, str(self.target)))

    async def test_stop_during_probe_or_before_start_prevents_transfer(self) -> None:
        loop = asyncio.get_running_loop()

        def stop(directory: Path) -> NS:
            loop.call_soon_threadsafe(self.node.stop_transmission)
            return NS(free=0)

        self.usage.side_effect = stop
        interrupted = await self.download()
        self.assertEqual(interrupted, await self.download())
        self.usage.assert_called_once()
        self.client.download_media.assert_not_awaited()
        self.log.warning.assert_not_called()

    async def test_rust_skip_never_checks_bot_storage(self) -> None:
        message = UserMessage(row(kind="photo"))
        client = RustUserClient(None)
        client.download = AsyncMock(return_value=(DownloadStatus.SkipDownload, None))
        result = await md.download_media(
            client, message, ["photo"], {"photo": ["all"]}, TaskNode(message.chat.id)
        )
        self.assertEqual(result, (DownloadStatus.SkipDownload, None))
        client.download.assert_awaited_once()
        self.usage.assert_not_called()
        self.log.warning.assert_not_called()
