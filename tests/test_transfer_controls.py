"""Stop, pause and Bot checks at asynchronous file boundaries."""

import asyncio
import threading
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace as NS
from typing import Any
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import media_downloader as md
from pyrogram.file_id import FileType
from pyrogram.session import Session
from tmd_grammers import DownloadCancelled

from module import bot, cloud_drive
from module.app import TaskNode
from module.forum_topics import catalog
from module.web_tasks import Job, TaskRegistry
from module.web_transfers import WebTransfers
from tests.test_file_turns import checkpoint, schedule
from tests.test_topics import forum_row
from tests.test_user_ipc import OWNER, SRC, IpcFixture, row, settings


class TransferControls(IpcFixture):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.connected()
        self.app.temp_save_path = str(self.root / "temp")
        self.owner = self.attach_bot()

    def start_transfers(self) -> WebTransfers:
        queue = self.app.web_transfers = schedule(
            self, lambda msg, node: md.consume_download(self.client, msg, node)
        )
        self.registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(self.registry.close)
        return queue

    async def web_download(self, mid: int) -> Job:
        key = self.registry._create(
            dict(kind="download", peer=SRC, msg=mid, key=uuid4().hex)
        )
        job = self.registry.jobs[key["id"]]
        await job.runner
        return job

    def control(self, job: Job, action: str) -> None:
        self.registry.control(
            dict(id=job.id, version=job.snapshot()["version"], action=action)
        )

    async def interrupt_link(
        self, *, via_bot: bool = False, pause: bool = False, fail: bool = False, close: bool = False
    ) -> Job:
        queue = self.start_transfers()
        entered, release = asyncio.Event(), asyncio.Event()

        async def transfer(*args: Any, **kwargs: Any) -> NS:
            if entered.is_set():
                return await self.engine.save(*args, **kwargs)
            entered.set()
            await release.wait()
            self.assertTrue(kwargs["cancelled"]())
            if fail:
                raise TimeoutError()
            raise DownloadCancelled("cancelled")

        self.engine.download.side_effect = transfer
        if via_bot:
            await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
            job = self.owner.task_node[1].web_job
        else:
            job = await self.web_download(8)
        await asyncio.wait_for(entered.wait(), 2)
        if close:
            self.app.is_running = False
        elif via_bot:
            self.owner.stop_task("1")
        else:
            self.control(job, "pause" if pause else "stop")
        release.set()
        if pause:
            await checkpoint()
            self.assertEqual(job.state, "paused")
            self.control(job, "resume")
        await asyncio.wait_for(queue.join(), 2)
        return job

    def assert_cancelled_link(self, job: Job) -> None:
        self.assertEqual(job.state, "stopped")
        self.assertEqual(job.snapshot()["failed"], 0)
        self.assertEqual(job.node.total_download_task, 0)
        self.assertEqual(self.registry.ledger.page(job.history, "all")["total"], 0)
        self.engine.download.assert_awaited_once()

    async def test_stop_web_link_does_not_record_cancelled_file(self) -> None:
        self.assert_cancelled_link(await self.interrupt_link())

    async def test_stop_bot_link_does_not_record_cancelled_file(self) -> None:
        self.assert_cancelled_link(await self.interrupt_link(via_bot=True))

    async def test_stop_does_not_discard_real_link_failure(self) -> None:
        job = await self.interrupt_link(fail=True)
        self.assertEqual((job.state, job.snapshot()["failed"]), ("stopped", 1))
        self.assertEqual(self.registry.ledger.lookup(job.history, 8)["status"], "failed")

    async def test_closing_the_app_does_not_record_an_unfinished_file(self) -> None:
        job = await self.interrupt_link(close=True)
        self.assertEqual(self.registry.ledger.page(job.history, "all")["total"], 0)

    async def test_pause_then_resume_link_settles_once(self) -> None:
        job = await self.interrupt_link(pause=True)
        self.assertEqual((job.state, job.snapshot()["failed"]), ("done", 0))
        self.assertEqual(job.node.total_download_task, 1)
        self.assertEqual(self.registry.ledger.lookup(job.history, 8)["status"], "saved")
        self.assertEqual(self.engine.download.await_count, 2)

    async def test_stop_during_verified_upload_retains_source_without_success(
        self,
    ) -> None:
        drive = self.app.cloud_drive_config
        drive.enable_upload_file = drive.after_upload_file_delete = True
        drive.remote_dir = str(self.root / "offsite")
        queue = self.start_transfers()
        entered, release = asyncio.Event(), asyncio.Event()

        async def upload(
            config: cloud_drive.CloudDriveConfig,
            path: Path,
            folder: str,
            *args: Any,
            **kwargs: Any,
        ) -> cloud_drive._UploadResult:
            entered.set()
            await release.wait()
            Path(folder).mkdir(parents=True)
            copyfile(path, Path(folder) / path.name)
            return cloud_drive._UploadResult.INDEPENDENT

        with patch.object(cloud_drive, "_rclone", side_effect=upload) as remote:
            job = await self.web_download(8)
            await asyncio.wait_for(entered.wait(), 2)
            _, source, folder, *_ = remote.await_args.args
            self.control(job, "stop")
            self.assertEqual(job.state, "stopped")
            self.control(job, "remove")
            release.set()
            await asyncio.wait_for(queue.join(), 2)
        self.assertEqual((Path(folder) / source.name).read_bytes(), b"test")
        self.assertEqual(source.read_bytes(), b"test")
        self.assertEqual(job.snapshot()["results"]["saved"], 0)
        self.assertEqual(job.node.upload_success_count, 0)
        self.assertEqual(drive.total_upload_success_file_count, 0)
        self.assertFalse(job.node.cloud_drive_upload_stat_dict)

    async def test_cancel_while_compressing_does_not_start_cloud_copy(self) -> None:
        drive = self.app.cloud_drive_config
        drive.enable_upload_file = drive.after_upload_file_delete = True
        drive.before_upload_file_zip = True
        drive.remote_dir = str(self.root / "offsite")
        source = Path(self.app.save_path) / "test.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"test")
        stopped = threading.Event()
        compress = cloud_drive._compress

        def stop_during_zip(path: Path, folder: str) -> Path:
            stopped.set()
            return compress(path, folder)

        with (
            patch.object(cloud_drive, "_compress", side_effect=stop_during_zip),
            patch.object(cloud_drive, "_rclone") as remote,
        ):
            result = await self.app.upload_file(str(source), cancelled=stopped.is_set)
        self.assertFalse(result)
        remote.assert_not_awaited()
        self.assertEqual(source.read_bytes(), b"test")

    async def test_pause_during_topic_lookup_parks_text_before_writing(self) -> None:
        self.app.enable_download_txt = True
        self.app.file_path_prefix = ["topic"]
        self.engine.forums.add(SRC)
        self.engine.content = [forum_row(8, 42, kind=None), forum_row(9, 42)]
        queue = self.start_transfers()
        entered, release = asyncio.Event(), asyncio.Event()

        async def resolve(chat: int, topic: int) -> str:
            if lookup.await_count == 2:
                entered.set()
                await release.wait()
            return "Arts"

        lookup = catalog(self.client).resolve = AsyncMock(side_effect=resolve)
        first = await self.web_download(8)
        await asyncio.wait_for(entered.wait(), 2)
        self.control(first, "pause")
        second = await self.web_download(9)
        release.set()
        for _ in range(20):
            await checkpoint()
        self.assertEqual((first.state, second.state), ("paused", "done"))
        self.assertFalse(queue.owns_turn(first.node))
        self.assertFalse(list(Path(self.app.save_path).rglob("8.txt")))
        self.control(first, "resume")
        await asyncio.wait_for(queue.join(), 2)
        self.assertEqual(first.state, "done")
        self.assertEqual(len(list(Path(self.app.save_path).rglob("8.txt"))), 1)

    def attachment(self, *, size: int = 4, uid: str = "original") -> NS:
        msg = self.command("")
        msg.from_user.username = "operator"
        msg.chat = NS(id=OWNER, title="Test")
        msg.media = NS(value="document")
        msg.document = NS(
            file_name="safe.txt",
            file_size=size,
            mime_type="text/plain",
            file_unique_id=uid,
            file_id="reference",
        )
        msg.empty = False
        msg.date = msg.media_group_id = msg.photo = None
        msg.caption = "allowed"
        return msg

    async def receive(self, msg: NS, *, file_name: str, **kwargs: Any) -> str:
        Path(file_name).write_bytes(b"A" * msg.document.file_size)
        return file_name

    async def consume_attachment(self) -> TaskNode:
        msg, node = md.queue.get_nowait()
        try:
            await md.consume_download(self.client, msg, node)
        finally:
            md.queue.task_done()
        return node

    async def test_refetch_must_match_original_attachment_and_filter(self) -> None:
        self.app.assign_config(settings(bot_download_filter="file_size <= 4B"))
        self.app.temp_save_path = str(self.root / "temp")
        self.bot.download_media = AsyncMock(side_effect=self.receive)
        for fresh in (self.attachment(size=8), self.attachment(uid="replacement")):
            await bot.download_forward_media(self.bot, self.attachment())
            self.bot.get_messages = AsyncMock(return_value=fresh)
            node = await self.consume_attachment()
            self.bot.download_media.assert_not_awaited()
            self.assertEqual(
                (node.failed_download_task, node.total_download_byte), (1, 0)
            )

    async def test_refetch_uses_queued_forward_rule_after_config_change(self) -> None:
        self.rule(download_filter="id == 8 && caption == 'allowed'")
        original = self.attachment()
        original.forward_from_chat = NS(id=SRC, username="source")
        original.forward_from_message_id = 8
        await bot.download_forward_media(self.bot, original)
        self.rule(download_filter="")
        original.caption = "blocked"
        self.bot.get_messages = AsyncMock(return_value=original)
        self.bot.download_media = AsyncMock(side_effect=self.receive)
        node = await self.consume_attachment()
        self.bot.download_media.assert_not_awaited()
        self.assertEqual(node.failed_download_task, 1)

    async def test_expired_reference_rechecks_identity_but_accepts_renewal(
        self,
    ) -> None:
        for uid, expected in (("replacement", 0), ("original", 1)):
            refreshed = self.attachment(uid=uid)
            refreshed.document.file_id = "renewed-reference"
            self.bot.get_messages = AsyncMock(
                side_effect=[self.attachment(), refreshed]
            )
            self.bot.download_media = AsyncMock(side_effect=self.receive_after_expiry)
            await bot.download_forward_media(self.bot, self.attachment())
            with patch.object(md, "RETRY_TIME_OUT", 0):
                node = await self.consume_attachment()
            self.assertEqual(node.success_download_task, expected)
            self.assertEqual(self.bot.download_media.await_count, 1 + expected)

    async def receive_after_expiry(self, msg: NS, **kwargs: Any) -> str:
        if self.bot.download_media.await_count == 1:
            raise md.pyrogram.errors.exceptions.bad_request_400.BadRequest()
        return await self.receive(msg, **kwargs)

    def attach_sdk_download(self, invoke: Any) -> Any:
        """Run Pyrogram's real file semaphore, progress callback and cleanup."""
        sdk = md.pyrogram.Client("offline", in_memory=True)
        file_id = NS(
            file_type=FileType.DOCUMENT, media_id=42, access_hash=42,
            file_reference=b"x", thumbnail_size="", dc_id=1,
        )

        async def download(msg: NS, *, file_name: str, progress: Any, progress_args: tuple) -> str:
            path = Path(file_name)
            return await sdk.handle_download((
                file_id, str(path.parent), path.name, False, msg.document.file_size,
                progress, progress_args,
            ))

        self.enterContext(patch("pyrogram.client.get_session", return_value=NS(invoke=invoke)))
        self.bot.download_media = AsyncMock(side_effect=download)
        return sdk

    async def test_paused_sdk_semaphore_blocks_only_same_bot_until_resume(self) -> None:
        queue = self.start_transfers()
        first, second = self.attachment(), self.attachment(uid="next")
        second.id += 1
        self.bot.get_messages = AsyncMock(side_effect=[first, second])
        entered, release = asyncio.Event(), asyncio.Event()

        async def invoke(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            await release.wait()
            return md.pyrogram.raw.types.upload.File(type=None, mtime=0, bytes=b"test")

        sdk = self.attach_sdk_download(invoke)
        await bot.download_forward_media(self.bot, first)
        await asyncio.wait_for(entered.wait(), 2)
        node = self.owner.task_node[1]
        self.control(node.web_job, "pause")
        await bot.download_forward_media(self.bot, second)
        release.set()
        web = await self.web_download(8)
        for _ in range(20):
            await checkpoint()
        self.assertEqual(web.state, "done")
        self.assertTrue(sdk.get_file_semaphore.locked())
        self.bot.download_media.assert_awaited_once()
        self.control(node.web_job, "resume")
        await asyncio.wait_for(queue.join(), 2)
        self.assertFalse(sdk.get_file_semaphore.locked())
        self.assertEqual(node.success_download_task, 1)
        self.assertEqual(self.owner.task_node[2].success_download_task, 1)

    def attach_sdk_metadata(self, send: Any) -> Any:
        sdk = md.pyrogram.Client("offline", in_memory=True, sleep_threshold=91)
        sdk.is_connected = True
        sdk.resolve_peer = AsyncMock(return_value=md.pyrogram.raw.types.InputPeerSelf())
        sdk.fetch_peers = AsyncMock()
        started = asyncio.Event()
        started.set()
        sdk.session = NS(
            is_started=started, WAIT_TIMEOUT=10, send=AsyncMock(side_effect=send), client=sdk
        )
        sdk.session.invoke = Session.invoke.__get__(sdk.session)
        self.bot.get_messages = sdk.get_messages
        return sdk

    async def check_stopped_metadata(
        self, error: Exception | None = None, *, refresh: bool = False
    ) -> None:
        queue = self.start_transfers()
        blocked_request_number = 2 if refresh else 1
        entered = asyncio.Event()
        web_started, finish_web = asyncio.Event(), asyncio.Event()
        reply = asyncio.get_running_loop().create_future()

        async def send(*args: Any, **kwargs: Any) -> None:
            if sdk.session.send.await_count == blocked_request_number:
                entered.set()
                await reply

        async def save(*args: Any, **kwargs: Any) -> NS:
            web_started.set()
            await finish_web.wait()
            return await self.engine.save(*args, **kwargs)

        sdk = self.attach_sdk_metadata(send)
        sdk.invoke = partial(sdk.invoke, retries=0)
        self.engine.download.side_effect = save
        self.enterContext(patch.object(md, "RETRY_TIME_OUT", 0))
        self.enterContext(
            patch("pyrogram.utils.parse_messages", return_value=[self.attachment()])
        )
        self.bot.download_media = AsyncMock(
            side_effect=self.receive_after_expiry if refresh else self.receive
        )
        await bot.download_forward_media(self.bot, self.attachment())
        await asyncio.wait_for(entered.wait(), 2)
        node = self.owner.task_node[1]
        attempt = next(iter(node.web_job.progress.values()))
        node.attachment_check = Mock(wraps=node.attachment_check)
        self.owner.stop_task("1")
        self.assertFalse(queue.owns_turn(node))
        await bot.download_forward_media(self.bot, self.attachment())
        web = await self.web_download(8)
        await asyncio.wait_for(web_started.wait(), 2)
        self.assertFalse(reply.done())
        self.assertEqual(sdk.session.send.await_count, blocked_request_number)
        if error is not None:
            reply.set_exception(error)
        else:
            reply.set_result(None)
        for _ in range(10):
            await checkpoint()
        self.assertTrue(queue.owns_turn(web.node))
        self.assertEqual(attempt.status, "cancelled")
        finish_web.set()
        second = self.owner.task_node[2]
        if isinstance(error, md.pyrogram.errors.FloodWait):
            for _ in range(20):
                await checkpoint()
            self.assertEqual(web.state, "done")
            self.assertEqual(sdk.session.send.await_count, blocked_request_number)
            second.stop_transmission()
        await asyncio.wait_for(queue.join(), 2)
        self.assertEqual((node.web_job.state, web.state), ("stopped", "done"))
        node.attachment_check.assert_not_called()
        self.assertEqual(node.failed_download_task, 0)
        self.assertEqual(node.web_job.snapshot()["failed"], 0)
        self.assertEqual(node.total_download_task, 0)
        if not second.is_stop_transmission:
            self.assertEqual(second.success_download_task, 1)
            self.assertEqual(self.bot.download_media.await_count, 2 if refresh else 1)

    async def test_stop_during_sdk_metadata_discards_late_reply(self) -> None:
        await self.check_stopped_metadata()

    async def test_stop_during_sdk_metadata_refresh_timeout(self) -> None:
        await self.check_stopped_metadata(TimeoutError(), refresh=True)

    async def test_stop_during_sdk_metadata_preserves_late_flood_wait(self) -> None:
        await self.check_stopped_metadata(md.pyrogram.errors.FloodWait(value=60))

    async def test_sdk_metadata_flood_parks_and_preserves_limit_after_stop(self) -> None:
        queue = self.start_transfers()
        entered = asyncio.Event()

        async def send(*args: Any, **kwargs: Any) -> None:
            entered.set()
            raise md.pyrogram.errors.FloodWait(value=60)

        sdk = self.attach_sdk_metadata(send)
        await bot.download_forward_media(self.bot, self.attachment())
        await asyncio.wait_for(entered.wait(), 2)
        node = self.owner.task_node[1]
        self.control(node.web_job, "pause")
        web = await self.web_download(8)
        for _ in range(20):
            await checkpoint()
        self.assertEqual(web.state, "done")
        self.assertFalse(queue.owns_turn(node))
        node.stop_transmission()
        await bot.download_forward_media(self.bot, self.attachment())
        for _ in range(10):
            await checkpoint()
        sdk.session.send.assert_awaited_once()
        self.assertEqual(sdk.sleep_threshold, 91)
        self.owner.task_node[2].stop_transmission()
        await asyncio.wait_for(queue.join(), 2)

    async def test_sdk_premium_wait_keeps_bot_cooldown(self) -> None:
        queue = self.start_transfers()
        invoke = AsyncMock(side_effect=md.pyrogram.errors.FloodPremiumWait(value=60))
        self.attach_sdk_download(invoke)
        self.bot.get_messages = AsyncMock(return_value=self.attachment())
        await bot.download_forward_media(self.bot, self.attachment())
        await bot.download_forward_media(self.bot, self.attachment())
        web = await self.web_download(8)
        for _ in range(20):
            await checkpoint()
        self.assertEqual(web.state, "done")
        invoke.assert_awaited_once()
        self.assertEqual(self.owner.task_node[1].web_job.state, "waiting")
        for node in self.owner.task_node.values():
            node.stop_transmission()
        await asyncio.wait_for(queue.join(), 2)

    async def test_stop_frees_web_turn_while_sdk_drains_short_flood_wait(self) -> None:
        queue = self.start_transfers()
        first, second = self.attachment(), self.attachment(uid="next")
        second.id += 1
        started, entered = asyncio.Event(), asyncio.Event()
        started.set()
        requests = []

        async def send(*args: Any, **kwargs: Any) -> Any:
            requests.append(asyncio.get_running_loop().time())
            if len(requests) == 1:
                entered.set()
                raise md.pyrogram.errors.FloodPremiumWait(value=1)
            return md.pyrogram.raw.types.upload.File(type=None, mtime=0, bytes=b"test")

        session = NS(is_started=started, WAIT_TIMEOUT=10, send=AsyncMock(side_effect=send))
        sdk = session.client = self.attach_sdk_download(Session.invoke.__get__(session))
        self.bot.stop_transmission = sdk.stop_transmission
        self.bot.get_messages = AsyncMock(side_effect=[first, second])
        await bot.download_forward_media(self.bot, first)
        await asyncio.wait_for(entered.wait(), 2)
        node = self.owner.task_node[1]
        self.assertTrue(sdk.get_file_semaphore.locked())
        folder = Path(self.bot.download_media.await_args.kwargs["file_name"]).parent
        node.stop_transmission()
        await bot.download_forward_media(self.bot, second)
        web = await self.web_download(8)
        for _ in range(20):
            await checkpoint()
        self.assertEqual((node.web_job.state, web.state), ("stopped", "done"))
        self.assertTrue(folder.is_dir())
        self.assertTrue(sdk.get_file_semaphore.locked())
        self.bot.get_messages.assert_awaited_once()
        await asyncio.wait_for(queue.join(), 4)
        self.assertEqual(node.web_job.snapshot()["failed"], 0)
        self.assertEqual(node.total_download_task, 0)
        self.assertEqual(len(requests), 3)
        self.assertGreaterEqual(requests[1] - requests[0], 0.95)
        self.assertEqual(self.owner.task_node[2].success_download_task, 1)
        self.assertFalse(sdk.get_file_semaphore.locked())
        self.assertFalse(folder.exists())

    async def test_stop_does_not_discard_real_attachment_error(self) -> None:
        queue = self.start_transfers()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fail(*args: Any, **kwargs: Any) -> None:
            entered.set()
            await release.wait()
            raise OSError("write failed")

        self.bot.get_messages = AsyncMock(return_value=self.attachment())
        self.bot.download_media = AsyncMock(side_effect=fail)
        await bot.download_forward_media(self.bot, self.attachment())
        await asyncio.wait_for(entered.wait(), 2)
        node = self.owner.task_node[1]
        self.owner.stop_task("1")
        release.set()
        await asyncio.wait_for(queue.join(), 2)
        self.assertEqual(node.web_job.snapshot()["failed"], 1)
        self.assertEqual(node.web_job.state, "stopped")

    async def test_stop_flood_wait_frees_web_turn_but_keeps_bot_limit(self) -> None:
        queue = self.start_transfers()
        entered = asyncio.Event()

        async def flood(*args: Any, **kwargs: Any) -> None:
            entered.set()
            raise md.pyrogram.errors.exceptions.flood_420.FloodWait(value=60)

        self.bot.download_media = AsyncMock(side_effect=flood)
        self.bot.get_messages = AsyncMock(return_value=self.attachment())
        await bot.download_forward_media(self.bot, self.attachment())
        await asyncio.wait_for(entered.wait(), 2)
        first = self.owner.task_node[1]
        first.stop_transmission()
        await bot.download_forward_media(self.bot, self.attachment())
        second = self.owner.task_node[2]
        job = await self.web_download(8)
        for _ in range(20):
            await checkpoint()
        self.assertEqual(job.state, "done")
        self.assertEqual(first.web_job.state, "stopped")
        self.assertFalse(queue.owns_turn(first))
        self.bot.download_media.assert_awaited_once()
        second.stop_transmission()
        await asyncio.wait_for(queue.join(), 2)

    async def test_flood_wait_expires_without_another_queue_event(self) -> None:
        queue = self.start_transfers()
        times = []

        async def receive(msg: NS, **kwargs: Any) -> str:
            times.append(asyncio.get_running_loop().time())
            if len(times) == 1:
                raise md.pyrogram.errors.exceptions.flood_420.FloodWait(value=1)
            return await self.receive(msg, **kwargs)

        self.bot.download_media = AsyncMock(side_effect=receive)
        self.bot.get_messages = AsyncMock(return_value=self.attachment())
        await bot.download_forward_media(self.bot, self.attachment())
        await asyncio.wait_for(queue.join(), 4)
        self.assertEqual(self.owner.task_node[1].success_download_task, 1)
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], 0.95)

    async def test_standalone_consumer_can_stop_during_bot_backoff(self) -> None:
        entered = asyncio.Event()

        async def flood(*args: Any, **kwargs: Any) -> None:
            entered.set()
            raise md.pyrogram.errors.exceptions.flood_420.FloodWait(value=60)

        self.bot.download_media = AsyncMock(side_effect=flood)
        self.bot.get_messages = AsyncMock(return_value=self.attachment())
        await bot.download_forward_media(self.bot, self.attachment())
        worker = asyncio.create_task(self.consume_attachment())
        await asyncio.wait_for(entered.wait(), 2)
        self.owner.task_node[1].stop_transmission()
        await asyncio.wait_for(worker, 2)
        self.bot.download_media.assert_awaited_once()

    async def poll_once(self) -> None:
        with (
            patch("module.bot.asyncio.sleep", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            await self.owner.update_reply_message()

    async def stalled_bot_edit(self) -> tuple[WebTransfers, TaskNode, asyncio.Event]:
        queue = self.start_transfers()
        self.engine.content = [row(8), row(9), row(10)]
        entered, release = asyncio.Event(), asyncio.Event()

        async def edit(*args: Any, **kwargs: Any) -> None:
            entered.set()
            await release.wait()

        self.bot.edit_message_text.side_effect = edit
        await bot.download_from_bot(
            self.bot, self.command("/download https://t.me/source 8 9")
        )
        node = self.owner.task_node[1]
        node.last_reply_time = 0
        await asyncio.wait_for(entered.wait(), 2)
        return queue, node, release

    async def test_stalled_bot_edit_does_not_hold_a_file_turn_after_stop(self) -> None:
        queue, node, release = await self.stalled_bot_edit()
        self.owner.stop_task("1")
        web = await self.web_download(10)
        try:
            await asyncio.wait_for(queue.join(), 2)
            self.assertEqual((node.web_job.state, web.state), ("stopped", "done"))
            self.assertFalse(queue.owns_turn(node))
            self.assertTrue(node.reply_lock.locked())
        finally:
            release.set()
        await checkpoint()
        self.assertFalse(node.reply_lock.locked())

    async def test_final_poll_follows_detached_progress_without_delaying_files(self) -> None:
        queue, node, release = await self.stalled_bot_edit()
        await asyncio.wait_for(queue.join(), 2)
        self.assertEqual(node.success_download_task, 2)
        await asyncio.wait_for(asyncio.gather(*self.owner.producers), 2)
        final = asyncio.create_task(self.poll_once())
        await checkpoint()
        self.assertFalse(final.done())
        self.bot.edit_message_text.assert_awaited_once()
        release.set()
        await asyncio.wait_for(final, 2)
        first, last = self.bot.edit_message_text.await_args_list
        self.assertIn(f"✅ {bot._t('Success')}: 1", first.args[2])
        self.assertIn(f"✅ {bot._t('Success')}: 2", last.args[2])
        self.assertEqual(node.last_edit_msg, last.args[2])
        self.assertFalse(self.owner.task_node)

    async def test_close_cancels_pending_bot_edit_and_releases_reply_lock(self) -> None:
        queue, node, _ = await self.stalled_bot_edit()
        await asyncio.wait_for(queue.join(), 2)
        self.assertTrue(node.reply_lock.locked())
        queue.close()
        await checkpoint()
        self.assertFalse(node.reply_lock.locked())
        self.assertFalse(node.last_edit_msg)

    async def test_scan_error_cached_only_after_final_reply_succeeds(self) -> None:
        async def fail(*args: Any, **kwargs: Any) -> AsyncIterator[dict]:
            raise RuntimeError("page unavailable")
            yield

        self.engine.history = fail
        self.bot.edit_message_text.side_effect = [RuntimeError("temporary"), None]
        await bot.download_from_bot(
            self.bot, self.command("/download https://t.me/source 8 10")
        )
        await asyncio.gather(*self.owner.producers)
        node = self.owner.task_node[1]
        self.assertTrue(node.scan_error)
        self.assertFalse(node.last_edit_msg)
        await self.poll_once()
        self.assertEqual(self.bot.edit_message_text.await_count, 2)
        self.assertIn(node.scan_error, node.last_edit_msg)
        self.assertFalse(self.owner.task_node)

    async def test_message_that_already_shows_the_status_is_not_edited_again(self) -> None:
        # A listener restored after a restart does not know what its message shows.
        # The same holds for a reply that the user has deleted.
        for error in (bot.pyrogram.errors.MessageNotModified, bot.pyrogram.errors.MessageIdInvalid):
            self.bot.edit_message_text = AsyncMock(side_effect=error())
            node = TaskNode(OWNER, bot=self.bot, reply_message_id=21, task_id=1)
            for _ in range(3):
                self.assertTrue(await md.report_bot_status(self.bot, node, True))
            self.bot.edit_message_text.assert_awaited_once()

    async def test_terminal_edit_retries_are_bounded_without_repeating_work(
        self,
    ) -> None:
        self.bot.edit_message_text.side_effect = RuntimeError("unavailable")
        node = TaskNode(OWNER, bot=self.bot, reply_message_id=21, task_id=1)
        node.is_running = True
        self.owner.add_task_node(node)
        await self.poll_once()
        self.assertIn(1, self.owner.task_node)
        for _ in range(4):
            await self.poll_once()
        self.assertFalse(self.owner.task_node)
        self.assertEqual(self.bot.edit_message_text.await_count, 3)
        self.assertFalse(node.last_edit_msg)

    async def test_inflight_progress_cannot_overwrite_final_reply(self) -> None:
        entered, release = asyncio.Event(), asyncio.Event()
        replies = []

        async def edit(chat: int, mid: int, text: str, **kwargs: Any) -> None:
            if not entered.is_set():
                entered.set()
                await release.wait()
            replies.append(text)

        self.bot.edit_message_text.side_effect = edit
        node = TaskNode(OWNER, bot=self.bot, reply_message_id=21, task_id=1)
        progress = asyncio.create_task(md.report_bot_status(self.bot, node, True))
        await asyncio.wait_for(entered.wait(), 2)
        self.assertFalse(await asyncio.wait_for(md.report_bot_status(self.bot, node), 1))
        node.scan_error = "source_changed"
        final = asyncio.create_task(md.report_bot_status(self.bot, node, True))
        await checkpoint()
        release.set()
        await asyncio.wait_for(asyncio.gather(progress, final), 2)
        self.assertEqual(len(replies), 2)
        self.assertIn(node.scan_error, replies[-1])
        self.assertEqual(node.last_edit_msg, replies[-1])
