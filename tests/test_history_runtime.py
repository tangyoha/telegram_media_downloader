"""Exercise channel configuration and history at the SDK boundary."""

import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from tmd_grammers.user import UserClient
import media_downloader as md
from module import bot
from module.app import TaskNode, TaskType
from module.config_yaml import config_yaml
from module.web_login import Controller
from tests.test_file_turns import schedule
from tests.test_user_ipc import DISC, DST, OWNER, SRC, IpcFixture, peer, row


class HistoryTests(IpcFixture):
    async def test_filename_filter_survives_a_web_edit_and_checkpoint(self):
        await self.connected()
        queue = schedule(self, lambda msg, n: md.consume_download(self.client, msg, n))
        self.app.web_transfers = queue
        config = Path(self.app.config_file)
        config.write_text(
            f"chat:\n- chat_id: {SRC}\n  last_read_message_id: 8\n"
            "  end_message_id: 11\n  ids_to_retry: [8,9,10]\n",
            encoding="utf8",
        )
        self.app.load_config()
        ctrl = Controller(self.app)
        ctrl.phase = "connected"
        ctrl.change(
            dict(
                revision=ctrl.configuration()["revision"],
                patch={"formats": dict(audio="mp3", video="mp4,mkv", document="iso")},
            )
        )
        self.app.load_config()
        self.engine.content = []
        for mid, kind, mime, name in [
            (8, "audio", "audio/mpeg", "music.MP3"),
            (9, "video", "video/x-matroska", "movie.mkv"),
            (10, "document", "application/octet-stream", "archive.x.iso"),
            (11, "video", "video/mp4", "movie.mp4"),
        ]:
            item = row(mid, kind=kind)
            item["media"].update(name=name, mime=mime)
            self.engine.content.append(item)
        await md.download_all_chat(self.client)
        await asyncio.wait_for(queue.join(), 5)
        self.app.update_config()
        self.assertEqual(
            sorted(c.args[1] for c in self.engine.download.await_args_list),
            [8, 9, 10, 11],
        )
        self.assertEqual(self.app.chat_download_config[SRC].ids_to_retry, [])
        self.assertEqual(
            config_yaml().load(config.read_text(encoding="utf8"))["chat"][0][
                "last_read_message_id"
            ],
            12,
        )

    def test_format_compatibility(self):
        for allow, name, mime, wanted in [
            (["mp3"], None, "audio/mpeg", True),
            (["mpeg"], "recording.mp3", "audio/mpeg", True),
            ([".MKV"], "movie.mkv", None, True),
            (["mp3"], None, "video/mpeg", False),
            (["iso"], None, "application/octet-stream", False),
            (["iso"], "not.iso.exe", "application/octet-stream", False),
            (["mkv"], None, "video/x-matroska", True),
            (["all"], None, None, True),
        ]:
            with self.subTest(allow=allow, name=name, mime=mime):
                media = NS(file_name=name, mime_type=mime)
                subtype = mime and mime.partition("/")[2]
                self.assertEqual(
                    md._can_download("document", {"document": allow}, subtype, media),
                    wanted,
                )

    async def test_quoted_channel_roundtrip_and_username_pin(self):
        await self.connected()
        cfg = Path(self.app.config_file)
        cfg.write_text("chat: []\nallowed_user_ids: ['OwnerName']\n", encoding="utf8")
        self.app.load_config()
        ctrl = Controller(self.app)
        ctrl.phase = "connected"
        entry = dict.fromkeys(("id", "from", "to", "limit", "filter", "dest"), "")
        entry.update(id="@ChannelA", dest="@ChannelB")
        ctrl.change(
            dict(revision=ctrl.configuration()["revision"], patch={"chats": [entry]})
        )
        self.app.load_config()
        self.assertIs(type(self.app.allowed_user_ids[0]), str)
        source, rule = next(iter(self.app.chat_download_config.items()))
        query = AsyncMock(return_value=peer(SRC))
        self.engine.resolve_chat = lambda key, **kw: UserClient.resolve_chat(
            NS(_query=query), key, **kw
        )
        for name, role in (
            (source, "source"),
            (rule.upload_telegram_chat_id, "target"),
        ):
            self.assertIs(type(name), str)
            self.assertEqual((await self.client.configured_chat(name, role)).id, SRC)
        query.return_value = peer(DST)
        quoted = config_yaml().load("key: 'ChannelA'")["key"]
        with self.assertRaisesRegex(ValueError, "configured_peer_changed"):
            await self.client.configured_chat(quoted, "source")
        self.assertIn("'@ChannelA'", cfg.read_text(encoding="utf8"))

    async def test_one_paused_bot_listener_does_not_hold_another(self):
        await self.connected()
        owner = self.attach_bot()
        nodes = []
        for source in (SRC, DISC):
            n = TaskNode(
                source,
                from_user_id=OWNER,
                bot=owner.bot,
                task_type=TaskType.ListenForward,
                upload_telegram_chat_id=DST,
                task_id=owner.gen_task_id(),
            )
            n.source_id = source
            n.upload_user = self.client
            n.is_running = True
            owner.listeners.register(n, 7)
            owner.add_task_node(n)
            owner.listen_forward_chat[owner.listeners.key(n)] = n
            nodes.append(n)
        entered, go, second = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def history(chat, **kw):
            if chat == SRC:
                entered.set()
                await go.wait()
                yield row(8, chat=SRC)
            else:
                await go.wait()
                second.set()

        self.engine.history = history
        worker = asyncio.create_task(bot.start_message_monitor())
        try:
            await asyncio.wait_for(entered.wait(), 3)
            nodes[0].pause(True)
            go.set()
            await asyncio.wait_for(second.wait(), 3)
            self.assertEqual(nodes[0].listener_cursor, 7)
            self.engine.deliver.assert_not_awaited()
            nodes[0].pause(False)
            async with asyncio.timeout(4):
                while nodes[0].listener_cursor != 8:
                    await asyncio.sleep(0.01)
            self.engine.deliver.assert_awaited_once()
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
