"""Offline integration tests. No Telegram credentials or live Bot are used."""

import asyncio
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from ruamel.yaml import YAML

import media_downloader as md
import module.bot as bot
from module.app import Application, DownloadStatus, TaskNode
from module.pyrogram_extension import parse_link, set_meta_data
from module.scan_state import Work
from module.user_client import LoginRequired, RustUserClient, StartupError
from module.user_delivery import forward_batch, render_text
from module.user_listeners import ListenerStore
from module.user_message import UserMessage, SUPPORTED
from utils.meta_data import MetaData

SRC = -1001234567890
DST = -1001234567891
DISC = -1001234567892
OWNER = 77
BOT = 929


def peer(key=SRC, **kwargs):
    return dict(
        {
            "id": str(key),
            "kind": "channel" if key < 0 else "private",
            "title": "Fixture",
            "forum": False,
            "username": "channel" if key < 0 else None,
        },
        **kwargs,
    )


def row(mid=8, kind="video", chat=SRC, **extra):
    media = None
    if kind:
        mime = {
            "photo": "image/jpeg",
            "video": "video/mp4",
            "video_note": "video/mp4",
            "audio": "audio/mpeg",
            "voice": "audio/ogg",
        }.get(kind, "application/octet-stream")
        media = dict(
            kind=kind,
            id=("photo:" if kind == "photo" else "document:") + str(200 + mid),
            size=4,
            mime=mime,
            date=1670000000,
            width=200,
            height=220,
            duration=3,
        )
    return dict(
        {
            "id": mid,
            "chat": peer(chat),
            "media": media,
            "text": "fixture",
            "date": 1670000000,
            "sender_id": "34",
            "sender_username": "sender",
            "topic_id": 41,
            "reply_id": 5,
        },
        **extra,
    )


def settings(**extra):
    return dict(
        {
            "telegram_backend": "rust_ipc",
            "proxy": {"scheme": "socks5", "hostname": "127.0.0.1", "port": 7897},
            "media_types": sorted(SUPPORTED),
            "file_formats": {k: ["all"] for k in SUPPORTED},
        },
        **extra,
    )


class Error(RuntimeError):
    pass


class Log:
    """Tiny binding fixture. The real Journal is exercised in wheel tests."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS account(id INTEGER, binding TEXT)")
        self.account, self.binding = self.db.execute(
            "SELECT * FROM account"
        ).fetchone() or (None, None)

    def bind(self, uid, binding):
        if self.account is None:
            self.db.execute("INSERT INTO account VALUES(?,?)", (uid, binding))
            self.account, self.binding = uid, binding
        assert (self.account, self.binding) == (uid, binding)

    def unresolved(self):
        return ()

    def delivery_states(self, source, target, ids, *, topic=None, reply=None):
        return {}

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            yield


class Engine:
    binding = "f" * 64

    def __init__(self, root, **options):
        self.root = Path(root).absolute()
        self.options = options
        self.start = AsyncMock(return_value=peer(OWNER))
        schedule = options.get("schedule", "priority")
        self.status = AsyncMock(
            return_value=dict(
                engine="desktop-download",
                engine_version="0.7.1",
                network_part_size=128 * 1024,
                schedule=schedule,
            )
        )
        self.close = AsyncMock()
        self.download = AsyncMock(side_effect=self.save)
        self.deliver = AsyncMock(
            return_value=dict(ids=[11], duplicate=False, retained=[])
        )
        self.lookup = {"source": SRC, "target": DST, "me": OWNER, "@operator": 123}
        self.forums = set()
        self.content = [row()]
        self.resolve_chat = AsyncMock(side_effect=self.resolve)
        self.messages = AsyncMock(side_effect=self.lookup_ids)
        self.discussion = AsyncMock(return_value=row(32, chat=DISC))
        self.album = AsyncMock(side_effect=self.group)
        self.cursors = []

    def resolve(self, key, linked=False):
        number = self.lookup.get(key, key)
        return peer(number, linked_id=str(DISC) if linked else None, forum=number in self.forums)

    def lookup_ids(self, key, ids):
        index = {item["id"]: item for item in self.content}
        return [index.get(mid) for mid in ids]

    def group(self, key, mid):
        item = self.lookup_ids(key, [mid])[0]
        return [msg for msg in self.content if msg.get("group_id") == item["group_id"]]

    async def history(self, key, cursor, end, ascending, limit, observe=None):
        self.cursors.append((key, cursor, end, ascending, limit))
        rows = [
            m
            for m in self.content
            if (not cursor or (m["id"] >= cursor if ascending else m["id"] < cursor))
            and (not end or m["id"] <= end)
        ]
        page = (rows if ascending else rows[::-1])[: limit or None]
        if observe is not None:
            observe(page)
        for m in page:
            yield m

    def item(self, chat, mid, media_id, size, path):
        return {"path": Path(path).relative_to(self.root).as_posix()}

    async def save(self, chat, mid, media_id, size, path, **options):
        path = Path(path)
        self.item(chat, mid, media_id, size, path)
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        if not existed:
            path.write_bytes(b"test")
        return NS(
            path=path,
            skipped=existed,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


class IpcFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = Application(
            str(self.root / "config.yaml"), str(self.root / "data.yaml")
        )
        self.app.loop.close()
        self.app.loop = asyncio.get_running_loop()
        asyncio.set_event_loop(self.app.loop)
        self.addCleanup(self.app.executor.shutdown)
        self.app.session_file_path = str(self.root)
        self.app.save_path = str(self.root / "files")
        self.app.config = settings()
        self.app.assign_config(self.app.config)
        self.factory = Mock(side_effect=Engine)
        self.login = Mock()
        for target, key, value in [
            (md, "app", self.app),
            (md, "queue", asyncio.Queue(10)),
            (bot, "_bot", bot.DownloadBot()),
        ]:
            cm = patch.object(target, key, value)
            cm.start()
            self.addCleanup(cm.stop)
        cm = patch(
            "module.user_client._sdk",
            return_value=(Log, self.factory, Error, self.login),
        )
        cm.start()
        self.addCleanup(cm.stop)
        self.client = md.create_user_client()
        self.addAsyncCleanup(self.client.stop)
        self.bot = NS(
            get_me=AsyncMock(return_value=NS(id=BOT, is_bot=True)),
            send_message=AsyncMock(return_value=NS(id=321, text="UI")),
            edit_message_text=AsyncMock(),
            is_connected=True,
            stop=AsyncMock(),
            start=AsyncMock(),
            set_bot_commands=AsyncMock(),
            add_handler=Mock(),
        )

    async def connected(self):
        await self.client.start()
        self.engine = self.client.engine
        return self.engine

    def rule(self, **extra):
        cfg = dict(chat_id="source", last_read_message_id=8, end_message_id=12)
        cfg.update(extra)
        self.app.config = settings(chat=[cfg])
        self.app.assign_config(self.app.config)
        return self.app.chat_download_config["source"]

    def command(self, text):
        return NS(id=19, from_user=NS(id=OWNER), text=text)

    def attach_bot(self):
        b = bot._bot
        b.app = self.app
        b.bot = self.bot
        b.bot_info = NS(id=BOT, is_bot=True)
        b.client = self.client
        b.allowed_user_ids = [OWNER]
        b.admin_id = OWNER
        b.add_download_task = md.add_download_task
        b.download_chat_task = md.download_chat_task
        b.listeners = ListenerStore(self.client, BOT)
        return b


class UserTests(IpcFixture):
    def test_rust_default_rejects_old_or_ambiguous_configs(self):
        self.assertIsInstance(md.create_user_client(), RustUserClient)
        self.assertFalse(hasattr(md,"HookClient"))
        for cfg in (
            settings(telegram_schedule="legacy"),
            settings(telegram_backend="unknown"),
            settings(telegram_user_id=True),
            settings(api_id=True),
            settings(api_id=2**31),
            settings(max_download_task=False),
            settings(max_concurrent_transmissions=0),
            settings(telegram_schedule="parallel"),
            settings(telegram_schedule=None),
            settings(start_timeout=-1),
            settings(forward_limit=-1),
            settings(bot_token="bot"),
            settings(chat=[{"chat_id": "x", "last_read_message_id": -1}]),
        ):
            with self.assertRaises(ValueError):
                self.app.assign_config(cfg)
        old=settings(api_id=12,api_hash="fixture",download_engine="rust")
        del old["telegram_backend"]
        for item in (
            old,
            settings(telegram_backend="pyrogram"),
            settings(download_engine="python"),
            settings(telegram_schedule="single", telegram_backend="pyrogram"),
        ):
            self.app.assign_config(item)
            self.assertEqual(self.app.telegram_backend, "rust_ipc")
        del old["download_engine"]
        self.app.assign_config(old)
        self.assertIsInstance(md.create_user_client(), RustUserClient)
        self.assertEqual(self.app.telegram_backend,"rust_ipc")

    async def test_migration_never_opens_an_old_session_or_login(self):
        from module.user_client import StartupError
        for suffix in ("","-journal","-shm","-wal"):
            path=Path(self.app.session_file_path)/("media_downloader.session"+suffix)
            path.write_bytes(b"fixture")
            with self.assertRaisesRegex(StartupError,"Old media_downloader"):
                await self.client.start()
            self.assertEqual(path.read_bytes(),b"fixture")
            path.unlink()
        self.factory.assert_not_called()
        self.login.assert_not_called()

    async def test_interactive_first_login_exactly_once_and_reopen(self):
        count = 0

        def worker(root, **options):
            nonlocal count
            count += 1
            engine = Engine(root, **options)
            if count == 1:
                engine.start.side_effect = Error("missing_profile")
            return engine

        self.factory.side_effect = worker
        with patch("sys.stdin.isatty", return_value=True):
            with self.assertRaises(LoginRequired):
                await self.connected()
            self.assertIsNone(self.client.journal)
            self.client.first_login()
            await self.connected()
            await self.client.start()
            self.login.assert_called_once_with(
                config=None, proxy=settings()["proxy"], expected_user_id=None
            )
            self.assertEqual(count, 2)
            await self.client.stop()
            await self.connected()
        self.assertEqual(self.engine.options["user_id"], OWNER)
        self.assertEqual(self.engine.options["schedule"], "priority")
        self.assertEqual(self.engine.options["connections"], 8)
        self.assertEqual(self.engine.options["binding"], Engine.binding)
        self.assertEqual(self.login.call_count, 1)
        self.assertEqual(self.engine.options["proxy"], settings()["proxy"])

    async def test_pinned_user_does_not_relogin_or_change_accounts(self):
        await self.connected()
        await self.client.stop()
        engine = Engine(self.app.save_path)
        self.factory.side_effect = None
        self.factory.return_value = engine
        engine.start.side_effect = Error("missing_session")
        with patch("sys.stdin.isatty", return_value=True), self.assertRaises(
            StartupError
        ):
            await self.client.start()
        self.login.assert_not_called()
        engine.start.side_effect = None
        engine.start.return_value = peer(OWNER + 1)
        with self.assertRaisesRegex(Error, "identity_mismatch"):
            await self.client.start()
        self.assertIsNone(self.client.journal)
        self.app.telegram_user_id = OWNER + 1
        with self.assertRaisesRegex(Error, "account_mismatch"):
            await self.client.start()
        self.assertEqual(self.factory.call_count, 3)

    async def test_wrong_engine_or_stale_worker_cannot_start_or_relogin(self):
        for field, value in (
            ("engine", "legacy"), ("engine_version", "0.4.0"),
            ("network_part_size", 512 * 1024), ("schedule", "single"),
        ):
            engine = Engine(self.app.save_path)
            engine.status.return_value[field] = value
            self.factory.side_effect = None
            self.factory.return_value = engine
            with self.assertRaisesRegex(StartupError, "Unexpected Rust"):
                await self.client.start()
            engine.close.assert_awaited_once()
            self.assertIsNone(self.client.journal)
            self.assertFalse(self.client.is_connected)
        self.login.assert_not_called()

    async def test_noninteractive_missing_authorization_and_corruption(self):
        engine = Engine(self.app.save_path)
        self.factory.side_effect = None
        self.factory.return_value = engine
        for error in (
            "missing_profile",
            "invalid_session",
            "profile_in_use",
            "account_mismatch",
        ):
            engine.start.side_effect = Error(error)
            with self.assertRaises(
                StartupError if error == "missing_profile" else Error
            ), patch("sys.stdin.isatty", return_value=False):
                await self.client.start()
            self.assertIsNone(self.client.journal)
            self.assertFalse(self.client.is_connected)
        self.login.assert_not_called()

    async def test_configured_peer_change_and_wrong_peer_replies_fail_closed(self):
        e = await self.connected()
        await self.client.configured_chat("source", "source")
        e.lookup["source"] = DST
        with self.assertRaisesRegex(ValueError, "configured_peer_changed"):
            await self.client.configured_chat("source", "source")
        with self.assertRaisesRegex(ValueError, "wrong_peer"):
            await self.client.get_messages(DST, 8)
        with self.assertRaisesRegex(ValueError, "wrong_peer"):
            _ = [m async for m in self.client.history(DST)]
        e.discussion.return_value = row(chat=DST)
        with self.assertRaisesRegex(ValueError, "wrong_peer"):
            await self.client.get_discussion_message(SRC, 10)

    async def test_six_media_filter_path_and_no_pyrogram_fallback(self):
        e = await self.connected()
        node = TaskNode(SRC)
        with patch.object(
            md, "fetch_message", side_effect=AssertionError
        ), patch.object(md, "get_extension", side_effect=AssertionError):
            for i, kind in enumerate(sorted(SUPPORTED)):
                message = UserMessage(row(i + 1, kind))
                meta = MetaData()
                set_meta_data(meta, message)
                self.assertEqual(
                    (
                        meta.media_type,
                        meta.media_file_size,
                        meta.media_width,
                        meta.sender_id,
                    ),
                    (kind, 4, 200, 34),
                )
                self.assertEqual(
                    (meta.reply_to_message_id, meta.message_thread_id), (5, 41)
                )
                self.assertTrue(meta.file_extension)
                status, path = await md.download_media(
                    self.client, message, [kind], self.app.file_formats, node
                )
                self.assertIs(status, DownloadStatus.SuccessDownload)
                self.assertTrue(Path(path).is_file())
                self.assertIsNotNone(message.receipt)
                self.assertIn("Fixture", path)
            await md.download_media(
                self.client, UserMessage(row(kind=None)), ["photo"], {}, node
            )
            self.assertEqual(e.download.await_count, 6)
            e.download.side_effect = Error("network")
            status, _ = await md.download_media(
                self.client, UserMessage(row()), ["video"], self.app.file_formats, node
            )
            self.assertIs(status, DownloadStatus.FailedDownload)
            self.assertEqual(e.download.await_count, 7)

    async def test_restart_filters_old_retries_by_caption_and_date(self):
        """A persisted retry must still match the configured media filter (#155)."""
        engine = await self.connected()
        rule = self.rule(
            last_read_message_id=272,
            end_message_id=273,
            download_filter=(
                "caption == r'.*#sample.*' and "
                "(message_date >= 2024-08-31 00:00:00 and "
                "message_date <= 2024-09-25 00:00:00)"
            ),
        )
        rule.ids_to_retry = [268, 269, 270, 271, 272]
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [268, 269, 270, 271, 272])
        # Mid-month timestamps avoid any dependency on the host time zone.
        september = 1726358400
        engine.content = [
            row(268, text="#sample", date=september - 31 * 86400),
            row(269, text="unrelated", date=september),
            row(270, text="match #sample", date=september),
            row(271, text="#sample", date=september + 31 * 86400),
            row(272, text="unrelated", date=september),
            row(273, text="new #sample", date=september),
        ]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(engine.messages.await_args.args, (SRC, [268, 269, 270, 271]))
        self.assertEqual(md.queue.qsize(), 2)
        for expected in (270, 273):
            message, node = md.queue.get_nowait()
            try:
                self.assertEqual(message.id, expected)
                await md.consume_download(self.client, message, node)
            finally:
                md.queue.task_done()
        self.assertEqual(
            [c.args[1] for c in engine.download.await_args_list], [270, 273]
        )
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [])
        self.assertEqual(rule.last_read_message_id, 274)

    async def test_inclusive_range_and_out_of_order_retry_never_skips_history(self):
        e = await self.connected()
        rule = self.rule()
        self.app.assign_app_data(
            {"chat": [{"chat_id": "source", "ids_to_retry": [3, 11]}]}
        )
        e.content = [row(3), row(8), row(9), row(11), row(14)]
        await md.download_all_chat(self.client)
        self.assertEqual(e.cursors, [(SRC, 8, 12, True, 0)])
        self.assertEqual(e.messages.await_args.args, (SRC, [3]))
        items = [md.queue.get_nowait() for _ in range(4)]
        self.assertEqual([msg.id for msg, _ in items], [3, 8, 9, 11])
        await md.download_task(self.client, *items[0])
        self.app.update_config(False)
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 8)
        await md.download_task(self.client, *items[-1])
        self.app.update_config()
        self.assertEqual(rule.ids_to_retry, [8, 9])
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 12)
        self.assertEqual(
            YAML().load(Path(self.app.app_data_file))["chat"][0]["ids_to_retry"], [8, 9]
        )
        self.assertEqual(
            [r.id async for r in self.client.history(SRC, ascending=False, limit=1)], [14]
        )

    async def test_cloud_failure_can_reuse_verified_file(self):
        e = await self.connected()
        self.app.cloud_drive_config.enable_upload_file = True
        self.app.upload_file = AsyncMock(side_effect=[False, True])
        node = TaskNode(SRC)
        for expected in [DownloadStatus.FailedDownload, DownloadStatus.SkipDownload]:
            await md.download_task(self.client, UserMessage(row()), node)
            self.assertIs(node.download_status[8], expected)
        self.assertEqual(node.upload_success_count, 1)
        self.assertEqual(e.download.await_count, 2)
        self.assertTrue(Path(self.app.upload_file.await_args.args[0]).exists())

    async def test_bot_link_range_and_direct_upload_keep_actors_separate(self):
        e = await self.connected()
        b = self.attach_bot()
        await bot.download_from_link(self.bot, self.command("https://t.me/source/8"))
        msg, node = md.queue.get_nowait()
        self.assertIsInstance(msg, UserMessage)
        self.assertIsNone(node.client)
        self.assertEqual(e.messages.await_args.args, (SRC, [8]))
        await md.download_task(self.client, msg, node)
        self.assertEqual(e.download.await_count, 1)
        attachment = self.command("")
        attachment.empty = False
        attachment.media = NS(value="photo")
        attachment.photo = object()
        await bot.download_forward_media(self.bot, attachment)
        received, other = md.queue.get_nowait()
        self.assertIs(received, attachment)
        self.assertIs(other.client, self.bot)
        self.assertEqual(e.messages.await_count, 1)
        e.content = [row(8), row(9), row(10)]
        await bot.download_from_bot(
            self.bot, self.command("/download https://t.me/source 8 9")
        )
        await asyncio.gather(*b.producers)
        self.assertEqual([md.queue.get_nowait()[0].id for _ in range(2)], [8, 9])
        self.assertEqual(e.cursors, [(SRC, 8, 9, True, 2)])
        await bot.get_info(self.bot, self.command("/get_info https://t.me/source/8"))
        self.assertIn("sender_id", self.bot.send_message.await_args.args[1])
        e.deliver.assert_not_awaited()

    async def test_bot_start_checks_cached_bot_identity_and_operator_allowlist(self):
        await self.connected()
        b = bot._bot
        b.config_path = str(self.root / "bot.yaml")
        self.app.bot_token = f"{BOT}:fixture"
        self.app.allowed_user_ids = [33, "me", "@operator", -88]
        with patch.object(bot.pyrogram, "Client", return_value=self.bot), patch.object(
            bot, "send_help_str", new=AsyncMock()
        ):
            self.bot.get_me.return_value = NS(id=OWNER, is_bot=False)
            with self.assertRaisesRegex(ValueError, "bot_identity_mismatch"):
                await b.start(
                    self.app, self.client, md.add_download_task, md.download_chat_task
                )
            self.bot.add_handler.assert_not_called()
            self.bot.get_me.return_value = NS(id=BOT, is_bot=True)
            await b.start(
                self.app, self.client, md.add_download_task, md.download_chat_task
            )
            try:
                self.assertEqual(set(b.allowed_user_ids), {33, 123, OWNER})
                self.assertEqual(b.admin_id, OWNER)
                self.assertTrue(self.bot.add_handler.called)
                self.assertIs(b.client, self.client)
            finally:
                await bot.stop_download_bot()
        self.login.assert_not_called()
        self.assertEqual(self.factory.call_count, 1)

    async def test_forward_preserves_album_order_and_uses_only_user(self):
        e = await self.connected()
        e.forums.add(DST)
        self.attach_bot()
        e.content = [
            row(8, "photo", group_id="544"),
            row(11, "video", group_id="544"),
            row(12, None),
        ]
        self.assertFalse(hasattr(bot, "check_user_permission"))
        self.assertFalse(hasattr(bot, "upload_telegram_chat_message"))
        await bot.forward_messages(
            self.bot,
            self.command(
                "/forward https://t.me/source https://t.me/target/6/25 8 12"
            ),
        )
        self.assertEqual(e.deliver.await_count, 2)
        album, text = e.deliver.await_args_list
        self.assertEqual(album.args[1:3], (SRC, DST))
        self.assertEqual([m["message_id"] for m in album.args[3]], [8, 11])
        self.assertTrue(all(m["file"] is None for m in album.args[3]))
        self.assertEqual(album.kwargs["topic"], 6)
        self.assertEqual(album.kwargs["mode"], "copy")
        self.assertEqual(text.args[3][0]["text"], "fixture")
        self.assertIsNone(text.args[3][0]["media_id"])
        e.download.assert_not_awaited()
        self.app.telegram_forward_mode = "forward"
        await bot.forward_to_comments(
            self.bot,
            self.command(
                "/forward_to_comments https://t.me/source https://t.me/target/11 8 11"
            ),
        )
        req = e.deliver.await_args
        self.assertEqual(req.args[2], DISC)
        self.assertEqual(
            (req.kwargs["topic"], req.kwargs["reply"], req.kwargs["mode"]),
            (None, 32, "forward"),
        )
        self.assertTrue(all(m["text"] == "" and not m["entities"] for m in req.args[3]))

    async def test_private_discussion_and_invalid_link(self):
        await self.connected()
        for source in ["https://t.me/source/10", "https://t.me/c/1234567890/10"]:
            self.assertEqual(
                await parse_link(self.client, source + "?comment=42"), (DISC, 42, None)
            )
        for malformed in [
            "https://t.me/c/foo/1",
            "https://t.me/source/1?comment=text",
            "https://other.test/source/1",
            "https://t.me/source/12345678901234",
            "https://t.me/?comment=1",
        ]:
            self.assertEqual(
                await parse_link(self.client, malformed), (None, None, None)
            )

    async def test_restricted_or_filtered_messages_are_never_reuploaded(self):
        e = await self.connected()
        self.attach_bot()
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        with self.assertRaisesRegex(ValueError, "content_protected"):
            await forward_batch(
                self.client, self.app, node, [UserMessage(row(protected=True))]
            )
        self.app.filter_advertisement_list = ["fixture"]
        await forward_batch(self.client, self.app, node, [UserMessage(row())])
        self.app.filter_advertisement_list = []
        node.download_filter = "id > 88"
        await forward_batch(self.client, self.app, node, [UserMessage(row())])
        self.assertEqual(node.skip_forward_task, 2)
        e.deliver.assert_not_awaited()
        e.download.assert_not_awaited()
        node.download_filter = ""
        node.upload_user = self.bot
        with self.assertRaisesRegex(ValueError, "wrong_user_client"):
            await forward_batch(self.client, self.app, node, [UserMessage(row())])

    async def test_config_album_requires_all_receipts_and_commits_after_delivery(self):
        e = await self.connected()
        rule = self.rule(upload_telegram_chat_id="target")
        first, second = row(8, "photo", group_id="92"), row(9, "video", group_id="92")
        e.content = [first, second]

        class OutputError(Exception):
            pass

        async def interrupted(*args, **kwargs):
            if args[1] == 9:
                raise OutputError
            return await e.save(*args, **kwargs)

        e.download.side_effect = interrupted
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.app.update_config(False)
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 8)
        e.deliver.assert_not_awaited()
        self.assertEqual(rule.ids_to_retry, [])
        self.app.download_failed = False
        e.download.side_effect = e.save
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        request = e.deliver.await_args
        self.assertEqual(request.args[1:3], (SRC, DST))
        self.assertEqual([m["message_id"] for m in request.args[3]], [8, 9])
        for member in request.args[3]:
            self.assertTrue(
                (Path(self.app.save_path) / member["file"]["path"]).is_file()
            )
            self.assertEqual(
                member["file"]["sha256"], hashlib.sha256(b"test").hexdigest()
            )
        self.assertEqual(request.kwargs["mode"], "upload")
        self.assertIs(request.kwargs["cleanup"], False)
        self.assertEqual(
            YAML().load(Path(self.app.config_file))["chat"][0]["last_read_message_id"],
            10,
        )

    async def test_unknown_delivery_keeps_its_file_and_is_not_a_download_retry(self):
        e = await self.connected()
        rule = self.rule(upload_telegram_chat_id=DST)
        e.deliver.side_effect = Error("send_unknown")
        await md.download_all_chat(self.client)
        self.app.update_config(False)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 9)
        self.assertEqual({m.mid: m.work for m in rule.state.members.values()}, {8: Work.SENT})
        self.assertEqual(rule.ids_to_retry, [])
        self.assertTrue(Path(e.download.await_args.args[4]).exists())

    async def test_listener_persists_only_confirmed_progress_and_stops_explicitly(self):
        e = await self.connected()
        b = self.attach_bot()
        e.content = []
        with patch.object(b, "monitor"):
            await bot.set_listen_forward_msg(
                self.bot,
                self.command("/listen_forward https://t.me/source https://t.me/target"),
            )
        node = next(iter(b.listen_forward_chat.values()))
        self.assertEqual(node.listener_cursor, 0)
        e.content = [
            row(1),
            row(4, "photo", group_id="77"),
            row(6, "video", group_id="77"),
        ]
        e.deliver.side_effect = [
            dict(ids=[33], duplicate=False, retained=[]),
            Error("send_unknown"),
        ]
        self.assertEqual(await bot.check_new_messages(self.client, SRC, node), 1)
        self.assertEqual(node.listener_cursor, 1)
        self.assertEqual(e.cursors[:2], [(SRC, 0, 0, False, 1), (SRC, 1, 0, True, 0)])
        await bot.stop_download_bot()
        await self.client.stop()
        second = await self.connected()
        second.content = e.content
        b = bot.DownloadBot()
        with patch.object(bot, "_bot", b):
            self.attach_bot()
            b.allowed_user_ids = []
            self.assertEqual(list(b.listeners.restore(b)), [])
            b.allowed_user_ids = [OWNER]
            self.assertEqual(list(ListenerStore(self.client, BOT + 1).restore(b)), [])
            resumed = next(b.listeners.restore(b))
            self.assertEqual(resumed.listener_cursor, 1)
            b.add_task_node(resumed)
            b.listen_forward_chat[b.listeners.key(resumed)] = resumed
            self.assertEqual(await bot.check_new_messages(self.client, SRC, resumed), 6)
            self.assertEqual(second.cursors[0][1], 2)
            self.assertEqual(
                [m["message_id"] for m in second.deliver.await_args.args[3]], [4, 6]
            )
            query = NS(
                data="stop_listen_forward",
                answer=AsyncMock(),
                from_user=NS(id=OWNER),
                message=NS(id=44, chat=NS(id=OWNER)),
            )
            await bot.on_query_handler(self.bot, query)
            query.answer.assert_awaited_once_with()
            menu = self.bot.edit_message_text.await_args.kwargs["reply_markup"]
            query.data = menu.inline_keyboard[1][0].callback_data
            await bot.on_query_handler(self.bot, query)
            self.assertEqual(query.answer.await_count, 2)
            self.assertFalse(b.listen_forward_chat)
            self.assertEqual(list(b.listeners.restore(b)), [])

    async def test_listener_does_not_reset_or_recursively_route(self):
        await self.connected()
        b = self.attach_bot()
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        b.listeners.register(node, 10)
        b.listeners.register(node, 900)
        self.assertEqual(node.listener_cursor, 10)
        with self.assertRaisesRegex(ValueError, "listener_cycle"):
            b.listeners.register(
                TaskNode(DST, from_user_id=OWNER, upload_telegram_chat_id=SRC), 0
            )

    def test_utf16_removal_and_suffix_keep_the_whole_scalar(self):
        message = UserMessage(
            row(
                text="🧭adbold",
                entities=[
                    {"kind": "bold", "offset": 4, "length": 4},
                    {"kind": "italic", "offset": 0, "length": 8},
                ],
            )
        )
        self.app.replace_advertisement_list = ["<b>ad</b>"]
        self.app.group_add_advertisement[DST] = "end"
        text, entities = render_text(message, self.app, DST, False)
        self.assertEqual(text, "🧭bold\nend")
        self.assertEqual(
            [(e["offset"], e["length"]) for e in entities], [(2, 4), (0, 6)]
        )
        self.assertEqual(message.raw_entities[0]["offset"], 4)
        long = UserMessage(row(text="a" * 1019 + "🧭"))
        for premium in (False, True):
            self.assertEqual(
                render_text(long, self.app, DST, premium)[0], "a" * 1019 + "🧭\nend"
            )
        self.app.group_add_advertisement[DST] = "ends"
        with self.assertRaisesRegex(ValueError, "^caption_too_long$"):
            render_text(long, self.app, DST, False)
        self.assertEqual(long.original_text, "a" * 1019 + "🧭")

    def test_delivery_limits_preserve_nested_entities_at_character_boundaries(self):
        for premium, caption, body in [(False, 1024, 4096), (True, 4096, 8192)]:
            for kind, size, error in [
                ("photo", caption, "caption_too_long"),
                (None, body, "text_too_long"),
            ]:
                with self.subTest(premium=premium, kind=kind):
                    text = "a" * (size - 1) + "🧭"
                    entities = [
                        dict(kind="bold", offset=0, length=size + 1),
                        dict(kind="italic", offset=size - 1, length=2),
                    ]
                    source = UserMessage(row(kind=kind, text=text, entities=entities))
                    self.assertEqual(render_text(source, self.app, DST, premium), (text, entities))
                    too_long = UserMessage(row(kind=kind, text=text + "b", entities=entities))
                    with self.assertRaisesRegex(ValueError, "^" + error + "$"):
                        render_text(too_long, self.app, DST, premium)
                    self.assertEqual(too_long.original_text, text + "b")
                    self.assertEqual(too_long.raw_entities, entities)

    async def test_delivery_uses_worker_limits_and_never_cuts_a_native_forward(self):
        engine = await self.connected()
        engine.identity = dict(delivery_limits=dict(caption=5, text=8))
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        node.source_id = SRC
        msg = UserMessage(row(kind="photo", text="ab🧭cde"))
        with self.assertRaisesRegex(ValueError, "^caption_too_long$"):
            await forward_batch(self.client, self.app, node, [msg])
        engine.deliver.assert_not_awaited()
        self.assertEqual(node.success_forward_task, 0)
        self.assertEqual(node.failed_forward_task, 1)
        node.listener_mode = "forward"
        await forward_batch(self.client, self.app, node, [msg])
        sent = engine.deliver.await_args
        self.assertEqual(sent.kwargs["mode"], "forward")
        self.assertEqual(sent.args[3][0]["text"], "")
        self.assertEqual(msg.original_text, "ab🧭cde")

    def test_invalid_entity_must_not_be_silently_removed_or_cover_suffix(self):
        self.app.group_add_advertisement[DST] = "suffix"
        for offset, length in [(0, 1), (1, 1), (0, 3), (2, 0)]:
            with self.subTest(offset=offset, length=length):
                entity = dict(kind="bold", offset=offset, length=length)
                msg = UserMessage(row(text="🧭", entities=[entity]))
                with self.assertRaisesRegex(ValueError, "^invalid_entity$"):
                    render_text(msg, self.app, DST, True)

    async def test_premium_copy_and_upload_pass_the_complete_payload_to_the_sdk(self):
        engine = await self.connected()
        engine.identity = dict(premium=True, delivery_limits=dict(caption=4096, text=8192))
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        node.source_id = SRC
        photo = row(kind="photo", text="c" * 4095 + "🧭",
                    entities=[dict(kind="bold", offset=4095, length=2)])
        body = row(9, None, text="b" * 8191 + "🧭",
                   entities=[dict(kind="italic", offset=8191, length=2)])
        for sample in (photo, body):
            await forward_batch(self.client, self.app, node, [UserMessage(sample)])
        self.rule(upload_telegram_chat_id=DST)
        engine.content = [photo, body]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        calls = engine.deliver.await_args_list
        self.assertEqual([c.kwargs["mode"] for c in calls], ["copy", "copy", "upload", "copy"])
        for sent, expected in zip(calls, (photo, body, photo, body), strict=True):
            payload = sent.args[3][0]
            self.assertEqual(payload["text"], expected["text"])
            self.assertEqual(payload["entities"], expected["entities"])

    async def test_server_length_rejection_keeps_original_and_cursor(self):
        engine = await self.connected()
        rule = self.rule(upload_telegram_chat_id=DST)
        engine.content = [row(kind="photo", text="c" * 1024)]
        engine.deliver.side_effect = Error("caption_too_long")
        await md.download_all_chat(self.client)
        self.app.update_config(False)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(rule.node.success_forward_task, 0)
        self.assertEqual(rule.node.failed_forward_task, 1)
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 8)
        self.assertTrue(Path(engine.download.await_args.args[4]).is_file())
        engine.deliver.assert_awaited_once()
        self.assertEqual(engine.deliver.await_args.args[3][0]["text"], "c" * 1024)

    async def test_oversize_upload_retains_download_and_cursor_until_edited(self):
        engine = await self.connected()
        rule = self.rule(upload_telegram_chat_id=DST)
        engine.content = [row(kind="photo", text="x" * 1025)]
        await md.download_all_chat(self.client)
        self.app.update_config(False)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 8)
        self.assertEqual(rule.node.success_forward_task, 0)
        engine.deliver.assert_not_awaited()
        self.assertTrue(Path(engine.download.await_args.args[4]).is_file())
        self.app.download_failed = False
        engine.content = [row(kind="photo", text="x" * 1024, edit_date=1670000001)]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        engine.deliver.assert_awaited_once()
        sent = engine.deliver.await_args.args[3][0]
        self.assertEqual((sent["text"], sent["edit_date"]), ("x" * 1024, 1670000001))
        self.assertEqual(self.app.config["chat"][0]["last_read_message_id"], 9)

    async def test_cached_user_wrong_bot_and_test_profile_refused_before_connect(self):
        self.app.bot_token = f"{BOT}:fixture"
        session = self.root / (self.app.application_name + "_bot.session")
        db = sqlite3.connect(session, isolation_level=None)
        self.addCleanup(db.close)
        db.execute(
            "CREATE TABLE sessions(user_id INTEGER,is_bot INTEGER,test_mode INTEGER)"
        )
        for record in [(OWNER, 0, 0), (BOT + 1, 1, 0), (BOT, 1, 1)]:
            db.execute("DELETE FROM sessions")
            db.execute("INSERT INTO sessions VALUES(?,?,?)", record)
            with self.assertRaisesRegex(ValueError, "bot_identity_mismatch"):
                bot.check_bot_profile(self.app)
        db.execute("DELETE FROM sessions")
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (BOT, 1, 0))
        bot.check_bot_profile(self.app)

    async def test_private_commands_reject_groups_foreign_users_and_login_chat(self):
        e = await self.connected()
        b = self.attach_bot()
        callback = AsyncMock()
        handler = b.message_handler(callback, bot.pyrogram.filters.text)
        event = self.command("/help")
        event.chat = NS(id=SRC)
        await handler.callback(self.bot, event)
        event.chat.id = event.from_user.id = OWNER + 1
        await handler.callback(self.bot, event)
        callback.assert_not_awaited()
        b.allowed_user_ids.append(OWNER + 1)
        await handler.callback(self.bot, event)
        callback.assert_awaited_once()
        self.assertFalse(b.producers)
        for user, name in [(OWNER + 1, "me"), (OWNER, "notice")]:
            e.lookup["notice"] = 777000
            cmd = self.command("/get_info https://t.me/" + name + "/8")
            cmd.from_user.id = user
            await bot.get_info(self.bot, cmd)
            cmd.text = "https://t.me/" + name + "/8"
            await bot.download_from_link(self.bot, cmd)
        e.messages.assert_not_awaited()
        e.deliver.assert_not_awaited()
        self.assertTrue(md.queue.empty())

    async def test_listener_interleaved_album_waits_then_only_delivers_in_scope(self):
        from module.user_delivery import DeliveryNotStarted

        e = await self.connected()
        e.content = [
            row(7, "photo", group_id="101", text=""),
            row(9, "video", group_id="101", text=""),
        ]
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        node.listener_cursor = 6
        first = [UserMessage(e.content[0])]
        with patch("module.user_delivery.time.time", return_value=1670000005):
            with self.assertRaisesRegex(ValueError, "album_pending"):
                await forward_batch(self.client, self.app, node, first)
        e.deliver.assert_not_awaited()
        self.app.is_running = False
        with self.assertRaises(DeliveryNotStarted):
            await forward_batch(self.client, self.app, node, first)
        e.deliver.assert_not_awaited()
        self.app.is_running = True
        for part in [
            first,
            [UserMessage(row(8, kind=None))],
            [UserMessage(e.content[1])],
        ]:
            await forward_batch(self.client, self.app, node, part)
        self.assertEqual(
            [[r["message_id"] for r in c.args[3]] for c in e.deliver.await_args_list],
            [[7], [8], [9]],
        )

    async def test_selection_uses_album_caption_outside_range_without_extra_sends(self):
        e = await self.connected()
        e.content = [
            row(7, "photo", group_id="101", text="sponsor"),
            row(8, "video", group_id="101", text=""),
        ]
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        self.app.filter_advertisement_list = ["sponsor"]
        await forward_batch(self.client, self.app, node, [UserMessage(e.content[1])])
        e.deliver.assert_not_awaited()
        self.app.filter_advertisement_list = []
        await forward_batch(self.client, self.app, node, [UserMessage(e.content[1])])
        self.assertEqual([m["message_id"] for m in e.deliver.await_args.args[3]], [8])

    async def test_private_targets_and_bots_are_checked_before_forward_and_restore(
        self,
    ):
        e = await self.connected()
        b = self.attach_bot()
        b.allowed_user_ids.append(OWNER + 1)
        e.lookup.update(notice=777000, private=388, otherbot=511)

        def resolve(key, linked=False):
            chat = e.resolve(key, linked)
            if chat["id"] == "511":
                chat["kind"] = "bot"
            return chat

        e.resolve_chat.side_effect = resolve
        for user, target in [
            (OWNER + 1, "private"),
            (OWNER, "notice"),
            (OWNER, "otherbot"),
        ]:
            command = self.command(
                "/forward https://t.me/source https://t.me/" + target + " 8 8"
            )
            command.from_user.id = user
            await bot.forward_messages(self.bot, command)
            command.text = "/listen_forward https://t.me/source https://t.me/" + target
            await bot.set_listen_forward_msg(self.bot, command)
        self.assertFalse(b.listen_forward_chat)
        e.deliver.assert_not_awaited()
        self.assertFalse(e.cursors)
        for owner, target in [(OWNER + 1, 388), (OWNER, 777000)]:
            with self.assertRaisesRegex(ValueError, "invalid_listener"):
                b.listeners.register(
                    TaskNode(SRC, from_user_id=owner, upload_telegram_chat_id=target), 7
                )
        # Pre-fix rows may still be present in an existing journal.
        for owner, target in [(OWNER + 1, 388), (OWNER, 777000), (OWNER, 511)]:
            b.listeners.db.execute(
                "INSERT INTO listeners VALUES(?,?,?,?,?,?,?,?,?)",
                (BOT, owner, SRC, target, 0, "", "copy", 7, 8),
            )
        restored = list(b.listeners.restore(b))
        self.assertEqual(len(restored), 3)
        for node in restored:
            self.assertEqual(await bot.check_new_messages(self.client, SRC, node), 7)
            self.assertTrue(node.listener_blocked)
        self.assertFalse(e.cursors)
        e.deliver.assert_not_awaited()

    async def test_download_only_bot_uses_real_pyrogram_filters_without_startup_writes(
        self,
    ):
        e = await self.connected()
        b = bot.DownloadBot(downloads_only=True)
        b.config_path = str(self.root / "bot.yaml")
        self.bot.me = NS(id=BOT, username="fixture_bot")
        self.bot.loop = asyncio.get_running_loop()
        self.bot.executor = self.app.executor
        self.app.bot_token = f"{BOT}:fixture"
        self.app.allowed_user_ids = [OWNER + 1]

        async def receive(text, user=OWNER, preview=False):
            m = bot.types.Message(
                id=23,
                text=text,
                chat=bot.types.Chat(id=user, type=bot.pyrogram.enums.ChatType.PRIVATE),
                from_user=bot.types.User(id=user),
                media=bot.pyrogram.enums.MessageMediaType.WEB_PAGE if preview else None,
                web_page=NS() if preview else None,
            )
            for call in self.bot.add_handler.call_args_list:
                handler = call.args[0]
                if isinstance(handler, bot.MessageHandler) and await handler.check(
                    self.bot, m
                ):
                    await handler.callback(self.bot, m)
                    return True
            return False

        with patch.object(bot, "_bot", b), patch.object(
            bot.pyrogram, "Client", return_value=self.bot
        ), patch.object(bot, "ListenerStore", side_effect=AssertionError):
            await bot.start_download_bot(
                self.app, self.client, md.add_download_task, md.download_chat_task
            )
            try:
                self.bot.set_bot_commands.assert_not_awaited()
                self.bot.send_message.assert_not_awaited()
                self.assertEqual(b.allowed_user_ids, [OWNER])
                self.assertFalse(await receive("/start", OWNER + 1))
                self.assertTrue(await receive("/start"))
                self.assertIn("IPC v2", self.bot.send_message.await_args.args[1])
                self.assertTrue(await receive("hello"))
                self.assertTrue(
                    await receive("/get_info https://t.me/source/8", preview=True)
                )
                self.assertIn("sender_id", self.bot.send_message.await_args.args[1])
                for url in ("https://t.me/source/8", "t.me/source/8"):
                    self.assertTrue(await receive(url, preview=True))
                    message, node = md.queue.get_nowait()
                    self.assertIsInstance(message, UserMessage)
                    self.assertEqual(message.id, 8)
                    self.assertIsNone(node.client)
                    md.queue.task_done()
                self.assertEqual(b.completed_commands, 5)
                for text in (
                    "/forward https://t.me/source https://t.me/target 8 8",
                    "/listen_forward https://t.me/source https://t.me/target",
                    "/forward_to_comments https://t.me/source https://t.me/target/5 8 8",
                ):
                    self.assertTrue(await receive(text))
                    self.assertIn("未开启转发", self.bot.send_message.await_args.args[1])
                self.assertFalse(b.listen_forward_chat)
                e.deliver.assert_not_awaited()
                self.assertEqual(b.failed_commands, 0)
            finally:
                await bot.stop_download_bot()

    def test_rust_limits_do_not_depend_on_file_worker_count(self):
        for schedule, cap, expected in [
            ("priority", None, 8), ("single", None, 8),
            ("priority", 2, 2), ("single", 1, 1),
        ]:
            options = settings(telegram_schedule=schedule, max_download_task=1)
            if cap is not None:
                options["max_concurrent_transmissions"] = cap
            self.app.assign_config(options)
            self.assertEqual(self.app.max_concurrent_transmissions, expected)
            self.assertEqual(self.app.telegram_schedule, schedule)

    def test_private_launcher_ignores_production_jobs_permissions_and_secrets_on_disk(
        self,
    ):
        from tools.run_download_bot import configure

        cfg = self.root / "production.yaml"
        params = settings(
            api_id=12,
            api_hash="private-api-hash",
            bot_token=f"{BOT}:fixture",
            max_concurrent_transmissions=2,
            max_download_task=1,
            allowed_user_ids=[22],
            chat=[dict(chat_id=SRC, upload_telegram_chat_id=DST)],
            upload_drive=dict(enable_upload_file=True),
        )
        YAML().dump(params, cfg)
        old = cfg.read_bytes()
        configure(self.app, cfg, self.root / "downloads", 7897)
        self.app.update_config()
        self.assertEqual(self.app.max_concurrent_transmissions, 2)
        self.assertEqual(self.app.max_download_task, 1)
        self.assertFalse(self.app.cloud_drive_config.enable_upload_file)
        self.assertFalse(self.app.chat_download_config)
        self.assertFalse(self.app.allowed_user_ids)
        self.assertEqual(cfg.read_bytes(), old)
        config = Path(self.app.config_file).read_text(encoding="utf-8")
        self.assertNotIn("private-api-hash", config)
        self.assertNotIn("fixture", config)
        self.assertEqual(self.app.telegram_backend, "rust_ipc")

    def test_launcher_caps_connections_and_handles_a_null_schedule(self):
        from tools.run_download_bot import configure

        cfg = self.root / "launch.yaml"
        for chosen, configured, effective, limit in [
            ("priority", "single", "priority", 8), ("single", None, "single", 8),
            (None, None, "priority", 8), (None, "single", "single", 8),
        ]:
            YAML().dump(dict(
                api_id=12, api_hash="fixture", bot_token=f"{BOT}:fixture",
                max_concurrent_transmissions=12, telegram_schedule=configured,
            ), cfg)
            configure(self.app, cfg, self.root / "downloads", 7897, chosen)
            self.assertEqual(self.app.config["max_concurrent_transmissions"], limit)
            self.assertEqual(self.app.telegram_schedule, effective)

    async def test_listener_keeps_registered_mode_across_config_changes(self):
        e = await self.connected()
        b = self.attach_bot()
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        b.listeners.register(node, 7)
        self.app.telegram_forward_mode = "forward"
        with self.assertRaisesRegex(ValueError, "stop_existing_listener_first"):
            b.listeners.register(node, 8)
        restored = next(b.listeners.restore(b))
        self.assertEqual(await bot.check_new_messages(self.client, SRC, restored), 8)
        self.assertEqual(e.deliver.await_args.kwargs["mode"], "copy")

    async def test_checkpoint_survives_reorder_with_pending_and_failed_downloads(self):
        rule = self.rule(end_message_id=0)
        self.app.app_data = {
            "chat": [
                {"chat_id": "offline", "ids_to_retry": [7]},
                {"chat_id": "source", "ids_to_retry": [111]},
            ]
        }
        self.app.assign_app_data(self.app.app_data)
        node = rule.node = TaskNode("source", start_offset_id=8)
        node.download_status[9] = DownloadStatus.Downloading
        for mid in range(10, 110):
            state = (
                DownloadStatus.FailedDownload
                if mid == 17
                else DownloadStatus.SuccessDownload
            )
            node.download_status[mid] = state
            self.app.set_download_id(node, mid, state)
        self.assertEqual(node.download_status, {9: DownloadStatus.Downloading})
        self.assertEqual(rule.ids_to_retry, [9, 17, 111])
        self.assertEqual(
            YAML().load(Path(self.app.config_file))["chat"][0]["last_read_message_id"],
            110,
        )
        node.download_status[9] = DownloadStatus.SuccessDownload
        self.app.set_download_id(node, 9, DownloadStatus.SuccessDownload)
        self.app.update_config()
        self.app.load_config()
        self.assertEqual(
            self.app.chat_download_config["source"].ids_to_retry, [17, 111]
        )
        self.assertEqual(
            self.app.app_data["chat"][1], {"chat_id": "offline", "ids_to_retry": [7]}
        )
        self.assertEqual(
            self.app.chat_download_config["source"].last_read_message_id, 110
        )

    async def test_text_cloud_retry_uses_verified_text_only(self):
        await self.connected()
        self.app.enable_download_txt = True
        self.app.cloud_drive_config.enable_upload_file = True
        self.app.upload_file = AsyncMock(side_effect=[False, True])
        node = TaskNode(SRC)
        for expected in [DownloadStatus.FailedDownload, DownloadStatus.SkipDownload]:
            await md.download_task(self.client, UserMessage(row(8, None)), node)
            self.assertIs(node.download_status[8], expected)
        target = Path(self.app.upload_file.await_args.args[0])
        self.assertEqual(target.read_text(encoding="utf-8"), "fixture")
        target.write_text("changed", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            await md.download_task(self.client, UserMessage(row(8, None)), node)
        self.assertEqual(self.app.upload_file.await_count, 2)


class EntrypointTests(unittest.TestCase):
    def test_failed_startup_cannot_send_or_advance_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            app = Application(str(path / "config.yaml"), str(path / "data.yaml"))
            app.session_file_path = tmp
            app.config = settings()
            app.assign_config(app.config)
            app.save_path = str(path / "files")
            app.bot_token = "fixture"
            app.enable_web = True
            self.addCleanup(app.executor.shutdown)
            self.addCleanup(asyncio.set_event_loop, None)
            self.addCleanup(app.loop.close)
            client = Mock(start=AsyncMock(side_effect=RuntimeError("private")),
                          drain=AsyncMock(), stop=AsyncMock())
            with (
                patch.object(md, "app", app),
                patch.object(md, "create_user_client", return_value=client),
                patch.object(md, "init_web") as web,
                patch.object(md, "start_download_bot") as bot,
                patch.object(md, "stop_download_bot"),
                patch.object(md, "quiesce_bot"),
                patch.object(md, "download_all_chat") as chats,
                patch.object(app, "update_config") as save,
                patch.object(md, "logger") as log,
            ):
                from module.web_login import Controller

                web.return_value.controller = Controller(app)
                self.assertFalse(md.main())
                client.start.assert_awaited_once()
                client.stop.assert_awaited_once()
                client.first_login.assert_not_called()
                web.assert_called_once_with(app)
                web.return_value.close.assert_called_once()
                for method in (bot, chats, save):
                    method.assert_not_called()
                self.assertNotIn("private", str(log.error.call_args))


    def test_main_first_login_stops_worker_and_only_then_reopens(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            app = Application(str(path / "config.yaml"), str(path / "data.yaml"))
            app.session_file_path = tmp
            app.config = settings()
            app.assign_config(app.config)
            app.save_path = str(path / "files")
            self.addCleanup(app.executor.shutdown)
            self.addCleanup(asyncio.set_event_loop, None)
            self.addCleanup(app.loop.close)
            old = Engine(app.save_path)
            old.start.side_effect = Error("missing_profile")
            new = Engine(app.save_path)
            factory = Mock(side_effect=[old, new])

            def before_login(*args, **kwargs):
                self.assertFalse(app.loop.is_running())
                old.close.assert_awaited_once()
                self.assertEqual(factory.call_count, 1)

            login = Mock(side_effect=before_login)
            with patch.object(md, "app", app), patch.object(
                md, "queue", asyncio.Queue()
            ), patch.object(md, "init_web"), patch(
                "sys.stdin.isatty", return_value=True
            ), patch(
                "module.user_client._sdk", return_value=(Log, factory, Error, login)
            ):
                self.assertTrue(md.main())
            login.assert_called_once_with(
                config=None, proxy=settings()["proxy"], expected_user_id=None
            )
            new.start.assert_awaited_once()
            new.close.assert_awaited()
            self.assertEqual(factory.call_count, 2)
            self.assertFalse(list(path.glob("*.session*")))
