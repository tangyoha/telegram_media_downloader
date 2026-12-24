"""Offline checks with synthetic messages and a temporary, account-local journal."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import media_downloader as md
from module.app import Application, DownloadStatus, TaskNode
from module.config_yaml import ConfigError
from module.download_stat import DownloadState, get_download_state, set_download_state
from module.topic_folders import TopicFolders, checked_join, component
from module.user_client import RustUserClient
from module.user_message import UserMessage
from module.web_settings import apply_patch
from module.web_transfers import WebTransfers
from tests.test_topics import forum_row
from tests.test_user_ipc import DST, SRC, Engine, IpcFixture, Log, row, settings


class TopicFolderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.base / "downloads"
        self.app = Application("", "", runtime=False)
        self.app.assign_config(settings(file_path_prefix=["chat_title", "topic", "media_type"]))
        self.app.save_path = str(self.out)
        self.app.temp_save_path = str(self.base / "temp")
        self.enterContext(patch.object(md, "app", self.app))
        self.client = RustUserClient(self.app)
        self.client.engine = Engine(self.out)
        self.client.engine.forum_title = AsyncMock(side_effect=self.lookup)
        self.db = self.base / "test.db"
        self.reopen()

    def reopen(self):
        if self.client.journal:
            self.client.journal.close()
        self.client.journal = Log(self.db)
        self.client.topic_folders = TopicFolders(self.client.journal)

    def tearDown(self):
        self.client.journal.close()

    @staticmethod
    async def lookup(chat, topic):
        titles = {41: "软件分享", 82: "电影资源", 1: "综合讨论", 173: "软件分享"}
        return dict(chat=str(chat), topic_id=topic, title=titles.get(topic))

    async def path_for(self, message):
        return await md._message_directory(
            self.app, self.client, message, "document", "Fixture", "2026_12"
        )

    async def test_interleaved_media_and_text(self):
        for mid, topic, kind, folder in [
            (201, 41, "photo", "软件分享_41"), (202, 82, "document", "电影资源_82"),
            (203, 41, "video", "软件分享_41"), (204, 82, None, "电影资源_82"),
            (205, 1, "voice", "综合讨论_1"), (206, 173, "video_note", "软件分享_173"),
        ]:
            msg = UserMessage(forum_row(mid, topic, kind=kind))
            if kind:
                path, _, _ = await md._get_media_meta(
                    SRC, msg, msg.media_info, kind, client=self.client
                )
            else:
                status, path = await md.save_msg_to_file(self.app, SRC, msg, client=self.client)
                self.assertEqual(status, DownloadStatus.SuccessDownload)
                self.assertEqual(Path(path).read_text('utf-8'), 'fixture')
            self.assertEqual(Path(path).parent, self.out / "Fixture" / folder / (kind or "msg"))
        self.assertEqual(self.client.engine.forum_title.await_count, 4)

    async def test_concurrent_then_restart_after_rename(self):
        a = UserMessage(forum_row(230, 41))
        expected = str(self.out / 'Fixture' / '软件分享_41' / 'document')
        self.assertEqual(await asyncio.gather(*(self.path_for(a) for _ in range(12))), [expected] * 12)
        self.client.engine.forum_title.assert_awaited_once_with(SRC, 41)
        self.reopen()
        self.client.engine.forum_title.side_effect = None
        self.client.engine.forum_title.return_value = dict(chat=str(DST), topic_id=41, title='其他群')
        self.assertEqual(await self.path_for(a), expected)
        b = UserMessage(forum_row(231, 41, chat=DST))
        self.assertEqual(Path(await self.path_for(b)).parent.name, '其他群_41')
        self.assertEqual(self.client.engine.forum_title.await_count, 2)
        self.assertFalse(self.out.exists())

    async def test_regular_chat_and_disabled(self):
        ordinary = UserMessage(row(250))
        a = UserMessage(forum_row(251, 41))
        self.assertEqual(Path(await self.path_for(ordinary)), self.out / 'Fixture' / 'document')
        self.app.file_path_prefix = ['chat_title', 'media_datetime']
        self.assertEqual(Path(await self.path_for(a)), self.out / 'Fixture' / '2026_12')
        self.app.file_path_prefix = ['chat_title', 'topic_id']
        self.assertEqual(Path(await self.path_for(a)), self.out / 'Fixture' / '41')
        self.client.engine.forum_title.assert_not_called()

    async def test_title_only_collision_and_fallback(self):
        self.app.file_path_prefix = ['chat_title', 'topic_title']
        for tid, name in [(41, '软件分享'), (173, '软件分享_173'), (999, '话题_999')]:
            self.assertEqual(Path(await self.path_for(UserMessage(forum_row(2001, tid)))).name, name)
        self.client.engine.forum_title.side_effect = TimeoutError
        self.assertEqual(Path(await self.path_for(UserMessage(forum_row(2002, 82)))).name, '话题_82')
        self.client.engine.forum_title.side_effect = None
        self.client.engine.forum_title.return_value = dict(chat=str(DST), topic_id=1, title='Wrong')
        self.assertEqual(Path(await self.path_for(UserMessage(forum_row(2003, 1)))).name, '话题_1')

    def test_windows_names(self):
        for title in ('...', ' ', 'COM1.txt', 'NUL', '../x', 'a\\b:c?.', '🙂' * 195, 'a\x00b'):
            name = component(title, 41, 'topic')
            self.assertTrue(name.endswith('_41'))
            self.assertLessEqual(len(name.encode('utf-8')), 170)
            self.assertEqual(Path(checked_join(str(self.base), name)).parent, self.base)
        for bad in ('..', 'CON', '/root', '../escape', 'a\\b', 'C:x', 'a. '):
            with self.assertRaises(ValueError):
                checked_join(str(self.base), bad)

    def test_web_and_config(self):
        doc = settings()
        for mode in ('topic', 'topic_id', 'topic_title'):
            dirs = ['chat_title', mode, 'media_type']
            apply_patch(doc, {'dir': dirs})
            self.app.assign_config(doc)
            self.assertEqual(self.app.file_path_prefix, dirs)
        with self.assertRaises(ConfigError):
            apply_patch(doc, {'dir': ['topic', 'topic_id']})
        with self.assertRaises(ConfigError):
            self.app.assign_config(settings(file_path_prefix=['topic', 'topic_title']))


class ForumPipelineTests(IpcFixture):
    async def test_pause_all_during_lookup_holds_text_until_resume(self):
        engine = await self.connected()
        self.app.is_running = True
        self.app.enable_download_txt = True
        self.app.file_path_prefix = ["chat_title", "topic", "media_type"]
        started, release, parked = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def delayed(chat_id, topic_id):
            started.set()
            await release.wait()
            return dict(chat=str(chat_id), topic_id=topic_id, title="专题")

        engine.forum_title = AsyncMock(side_effect=delayed)

        async def consume(message, node):
            await md.consume_download(self.client, message, node)

        class ObservedTransfers(WebTransfers):
            async def park(self, work):
                parked.set()
                await super().park(work)

        transfers = ObservedTransfers(1, consume, running=lambda: self.app.is_running)
        self.app.web_transfers = transfers
        self.addCleanup(set_download_state, get_download_state())
        set_download_state(DownloadState.Downloading)
        runner = asyncio.create_task(transfers.run())
        try:
            message = UserMessage(forum_row(281, 41, kind=None))
            node = TaskNode(SRC)
            node.web_origin = "web"
            target = Path(self.app.save_path) / "Fixture" / "专题_41" / "msg" / "281.txt"
            self.assertTrue(await transfers.put((message, node)))
            await asyncio.wait_for(started.wait(), 3)
            set_download_state(DownloadState.StopDownload)
            release.set()
            await asyncio.wait_for(parked.wait(), 3)
            self.assertFalse(target.parent.exists())
            set_download_state(DownloadState.Downloading)
            await asyncio.wait_for(transfers.join(), 3)
            self.assertEqual(target.read_text("utf-8"), message.text)
            self.assertIs(node.download_status[message.id], DownloadStatus.SuccessDownload)
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_pause_and_stop_during_topic_lookup(self):
        engine = await self.connected()
        self.app.is_running = True
        self.app.enable_download_txt = True
        self.app.file_path_prefix = ["chat_title", "topic", "media_type"]

        async def consume(message, node):
            await md.consume_download(self.client, message, node)

        transfers = WebTransfers(1, consume, running=lambda: self.app.is_running)
        self.app.web_transfers = transfers
        runner = asyncio.create_task(transfers.run())
        try:
            for index, (kind, stop) in enumerate(((None, False), (None, True), ("photo", False), ("photo", True))):
                with self.subTest(kind=kind, stop=stop):
                    mid, topic = 280 + index, 41 + index
                    started, released = asyncio.Event(), asyncio.Event()

                    async def delayed(chat_id, topic_id):
                        started.set()
                        await released.wait()
                        return dict(chat=str(chat_id), topic_id=topic_id, title="专题")

                    engine.forum_title = AsyncMock(side_effect=delayed)
                    node = TaskNode(SRC)
                    node.web_origin = "web"
                    message = UserMessage(forum_row(mid, topic, kind=kind))
                    folder = Path(self.app.save_path) / "Fixture" / f"专题_{topic}"
                    self.assertTrue(await transfers.put((message, node)))
                    try:
                        await asyncio.wait_for(started.wait(), 3)
                        node.pause(True)
                        released.set()

                        async def check_other_turn():
                            return folder.exists()

                        written = await asyncio.wait_for(
                            transfers.submit(TaskNode(DST), check_other_turn), 3
                        )
                        self.assertFalse(written, "paused task wrote before being resumed")
                    finally:
                        if stop:
                            node.stop_transmission()
                        else:
                            node.pause(False)
                        await asyncio.wait_for(transfers.join(), 3)
                    self.assertEqual(folder.exists(), not stop)
                    expected = DownloadStatus.FailedDownload if stop else DownloadStatus.SuccessDownload
                    self.assertEqual(node.download_status[mid], expected)
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_one_history_job_two_topics_filtered_restart_and_retry(self):
        engine = await self.connected()
        rule = self.rule(last_read_message_id=201, end_message_id=206,
                         download_filter="message_thread_id != 99")
        engine.forums.add(SRC)
        engine.forum_title = AsyncMock(side_effect=TopicFolderTests.lookup)
        self.app.enable_download_txt = True
        self.app.file_path_prefix = ["chat_title", "topic", "media_type"]
        self.app.file_formats["document"] = ["txt"]
        self.app.is_running = True
        engine.content = [
            forum_row(201, 41, kind="photo"), forum_row(202, 82, kind="document"),
            forum_row(203, 41, kind="video"), forum_row(204, 82, kind=None),
            forum_row(205, 99, kind="photo"), forum_row(206, 120, kind="document"),
        ]
        engine.content[1]["media"].update(file_name="sample.txt", name="sample.txt", mime="text/plain")
        engine.content[-1]["media"].update(file_name="skip.bin", name="skip.bin")
        root = Path(self.app.save_path)
        writes = []

        async def save_stub(chat, mid, media_id, size, path, **callbacks):
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            exists = target.exists()
            if not exists:
                target.write_bytes(b"test")
            writes.append(target)
            return NS(path=target, skipped=exists, reused_bytes=0)

        engine.download.side_effect = save_stub
        node = TaskNode(chat_id="source", topic_id=777)
        await md.download_chat_task(self.client, rule, node)
        while not md.queue.empty():
            message, task = await md.queue.get()
            try:
                await md.consume_download(self.client, message, task)
            finally:
                md.queue.task_done()
        actual = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
        self.assertEqual(len(actual), 4, actual)
        self.assertEqual({str(Path(p).parent.as_posix()) for p in actual}, {
            "Fixture/软件分享_41/photo", "Fixture/软件分享_41/video",
            "Fixture/电影资源_82/document", "Fixture/电影资源_82/msg",
        })
        self.assertEqual({p.name for p in (root / "Fixture").iterdir()}, {"软件分享_41", "电影资源_82"})
        self.assertEqual(engine.forum_title.await_count, 2)
        self.assertEqual(len(engine.cursors), 1)
        self.assertEqual(len(writes), 3)
        await self.client.stop()
        restarted = await self.connected()
        restarted.forum_title = AsyncMock(side_effect=AssertionError("expected pinned folder"))
        restarted.download.side_effect = save_stub
        retry = UserMessage(engine.content[2])
        status, _ = await md.download_media(
            self.client, retry, self.app.media_types, self.app.file_formats, node
        )
        self.assertEqual(status, DownloadStatus.SkipDownload)
        self.assertEqual(writes[-1], writes[-2])
        restarted.forum_title.assert_not_called()
        print("Synthetic history, filtered, restarted and retried", actual)
