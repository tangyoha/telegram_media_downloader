"""Offline release regressions at the YAML, delivery and filesystem boundaries."""

import errno
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import media_downloader as md
from module import bot
from module.app import DownloadStatus
from module.config_yaml import ConfigError
from tests.test_user_ipc import DST, IpcFixture, row
from utils.format import truncate_filename
from utils.meta_data import MetaData


class TestReleaseConfig(IpcFixture):
    def test_telegram_cleanup_requires_yaml_boolean(self):
        path = Path(self.app.config_file)
        base = "chat: []\nmedia_types: []\nfile_formats: {}\n"
        for value in ('"false"', "'true'", "0", "1", "null", "[]", "{}"):
            with self.subTest(value=value):
                path.write_text(base + f"after_upload_telegram_delete: {value}\n", encoding="utf8")
                with self.assertRaisesRegex(ConfigError, "after_upload_telegram_delete"):
                    self.app.load_config()
        for value, expected in [("", False), ("true", True), ("", False), ("false", False)]:
            option = f"after_upload_telegram_delete: {value}\n" if value else ""
            path.write_text(base + option, encoding="utf8")
            self.app.load_config()
            self.assertIs(self.app.after_upload_telegram_delete, expected)

    async def test_confirmed_upload_requests_cleanup_only_when_enabled(self):
        engine = await self.connected()
        self.rule(upload_telegram_chat_id=DST)
        engine.content = [row()]
        self.app.after_upload_telegram_delete = True
        await md.download_all_chat(self.client)
        engine.deliver.assert_awaited_once()
        self.assertIs(engine.deliver.await_args.kwargs["cleanup"], True)

    async def test_runtime_non_boolean_never_requests_cleanup(self):
        engine = await self.connected()
        self.rule(upload_telegram_chat_id=DST)
        engine.content = [row()]
        self.app.after_upload_telegram_delete = "false"
        await md.download_all_chat(self.client)
        engine.deliver.assert_awaited_once()
        self.assertIs(engine.deliver.await_args.kwargs["cleanup"], False)

    async def test_disk_full_never_publishes_partial_text_or_blocks_retry(self):
        msg = SimpleNamespace(id=7, chat=None, date=datetime(2024, 2, 29), text="文" * 4096)
        folder = Path(self.app.save_path) / "42" / "2024_02"
        original = Path.open

        def open_with_full_disk(path, mode="r", *args, **kwargs):
            stream = original(path, mode, *args, **kwargs)
            if mode == "xb":
                write = stream.write

                def interrupted(payload):
                    write(payload[:3])
                    raise OSError(errno.ENOSPC, "disk full")

                stream.write = interrupted
            return stream

        with patch.object(Path, "open", open_with_full_disk):
            with self.assertRaises(OSError) as raised:
                await md.save_msg_to_file(self.app, 42, msg)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertEqual(list(folder.iterdir()), [])
        status, path = await md.save_msg_to_file(self.app, 42, msg)
        self.assertIs(status, DownloadStatus.SuccessDownload)
        self.assertEqual(Path(path).read_bytes(), msg.text.encode())

    async def test_text_publish_never_replaces_a_concurrent_writer(self):
        msg = SimpleNamespace(id=7, chat=None, date=None, text="new")
        target = Path(self.app.save_path) / "42" / "0" / "7.txt"
        fsync = os.fsync

        def other_writer(fd):
            fsync(fd)
            self.assertFalse(target.exists())
            target.write_bytes(b"existing")

        with patch("os.fsync", side_effect=other_writer), self.assertRaises(FileExistsError):
            await md.save_msg_to_file(self.app, 42, msg)
        self.assertEqual(target.read_bytes(), b"existing")
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_date_filters_preserve_filename_caption_and_regex_literals(self):
        name = "报告-2024-02-29.pdf"
        caption = "2024.02  🎯"
        entry = MetaData(
            message_date=datetime(2024, 2, 29, 18, 3),
            media_file_name=name,
            message_caption=caption,
        )
        expressions = [
            (f"media_file_name == '{name}'", True),
            (f"media_file_name != '{name}'", False),
            (r"media_file_name == r'^报告-2024-02-29\.pdf$'", True),
            (f"message_caption == '{caption}'", True),
        ]
        for expression, expected in expressions:
            with self.subTest(expression=expression):
                rule = self.rule(download_filter=(
                    f"message_date >= 2024.02.29 and {expression} and message_date < 2024/03/01"
                ))
                self.assertEqual(self.app.exec_filter(rule, entry), expected)
                self.assertIn(expression, rule.download_filter)
        with self.assertRaises(ConfigError):
            self.rule(download_filter="message_date >= 2023.02.29")

    async def test_bot_inequality_does_not_forward_excluded_date_caption(self):
        engine = await self.connected()
        self.attach_bot()
        engine.content = [row(text="2024-02-29  🪴")]
        command = "/forward https://t.me/source https://t.me/target 8 8 caption != '2024-02-29  🪴'"
        await bot.forward_messages(self.bot, self.command(command))
        self.assertTrue(engine.cursors)
        engine.deliver.assert_not_awaited()

    async def test_long_extensions_keep_message_ids_and_distinct_names(self):
        outputs = set()
        for mid in (123456781, 123456782):
            for suffix in ("文" * 76, "文" * 100, "文" * 100 + "甲", "📎" * 260):
                msg = SimpleNamespace(
                    id=mid, chat=None, date=None, media_group_id=None, caption=None
                )
                doc = SimpleNamespace(file_name=f"测试.{suffix}", mime_type="application/pdf")
                final, pending, _ = await md._get_media_meta(42, msg, doc, "document")
                for path in (final, pending):
                    name = Path(path).name
                    self.assertTrue(name.startswith(str(mid)), name)
                    self.assertLessEqual(len(name.encode()), 230)
                    self.assertEqual(truncate_filename(name), name)
                self.assertEqual(Path(final).name, Path(pending).name)
                self.assertNotIn(final, outputs)
                outputs.add(final)

    async def test_truncation_keeps_custom_trailing_message_identity(self):
        self.app.file_name_prefix = ["file_name", "message_id"]
        for name in ("x" * 17 + "." + "a" * 213, "x" * 227 + ".pdf"):
            paths = []
            for mid in (41, 42):
                msg = SimpleNamespace(id=mid, chat=None, date=None, media_group_id=None, caption=None)
                doc = SimpleNamespace(file_name=name, mime_type="application/pdf")
                final, pending, _ = await md._get_media_meta(42, msg, doc, "document")
                self.assertEqual(Path(final).name, Path(pending).name)
                self.assertLessEqual(len(Path(final).name.encode()), 230)
                paths.append(final)
            self.assertNotEqual(*paths)

    def test_utf8_truncation_preserves_a_normal_extension(self):
        name = truncate_filename("e\u0301" * 200 + ".pdf")
        self.assertEqual(name, "é" * 113 + ".pdf")
        self.assertEqual(truncate_filename("报告.中文"), "报告.中文")

    def test_enabled_media_needs_a_nonempty_format_list_before_startup(self):
        for media in ("audio", "video", "document"):
            for malformed in (None, [], [None], [False], [1], [""], ["   "], "all", {}):
                with self.subTest(media=media, formats=malformed):
                    with self.assertRaisesRegex(ConfigError, f"file_formats[.]{media}"):
                        self.app.assign_config({
                            "media_types": [media], "file_formats": {media: malformed},
                        })
            for missing in ({}, {"file_formats": {}}, {"file_formats": {"photo": ["all"]}}):
                with self.subTest(media=media, config=missing):
                    source = {"media_types": [media], **missing}
                    self.app.assign_config(source)
                    self.assertEqual(self.app.file_formats[media], ["all"])
                    self.assertNotIn(media, source.get("file_formats", {}))

    def test_format_checks_apply_only_to_active_audio_video_document(self):
        for media, formats in (
            (["photo", "voice"], {}),
            (["document"], {"document": ["pdf"]}),
            (["video", "audio"], {"video": ["all"], "audio": ["ogg", "mp3"]}),
        ):
            self.app.assign_config({"media_types": media, "file_formats": formats})
            self.assertEqual(self.app.file_formats, formats)
