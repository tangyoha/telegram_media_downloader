"""Bot downloads obey the configured size limit before entering the queue."""

import asyncio
from datetime import datetime
from types import SimpleNamespace

import media_downloader as md
from module import bot
from module.config_yaml import ConfigError
from tests.test_user_ipc import DST, SRC, IpcFixture, row, settings


class BotDownloadFilters(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        engine = await self.connected()
        self.download_bot = self.attach_bot()
        engine.content = [row(n) for n in (8, 9, 10)]
        for item, size in zip(engine.content, (150, 100, 50)):
            item["media"]["size"] = size * 1024**2

    def queued_ids(self):
        ids = []
        while not md.queue.empty():
            ids.append(md.queue.get_nowait()[0].id)
            md.queue.task_done()
        return ids

    async def batch(self, expression=""):
        await bot.download_from_bot(
            self.bot, self.command(f"/download https://t.me/source 8 10 {expression}")
        )
        await asyncio.gather(*self.download_bot.producers)
        return self.queued_ids()

    async def test_single_link_matches_id_username_and_link_alias_only(self):
        for peer in [SRC, str(SRC), "@ChAnNeL", "@Source", DST]:
            with self.subTest(peer=peer):
                self.app.assign_config(
                    settings(
                        chat=[dict(chat_id=peer, download_filter="file_size <= 100MB")]
                    )
                )
                for mid in (8, 9):
                    await bot.download_from_link(
                        self.bot, self.command(f"https://t.me/source/{mid}")
                    )
                self.assertEqual(self.queued_ids(), [8, 9] if peer == DST else [9])

    async def test_batch_preserves_size_limit_and_command_precedence(self):
        rule = self.rule(download_filter="file_size <= 100MB")
        self.assertEqual(await self.batch(), [9, 10])
        self.assertEqual(await self.batch("id == 8 || id == 10"), [10])
        self.assertEqual(rule.last_read_message_id, 8)
        self.assertEqual(rule.download_filter, "file_size <= 100MB")

    async def test_link_and_batch_filter_the_same_album_caption(self):
        self.rule(download_filter="caption != 'blocked/album'")
        self.engine.content = [
            row(8, group_id="a", text="blocked/album"),
            row(9, group_id="a", text=""),
        ]
        self.assertEqual(await self.batch(), [])
        await bot.download_from_link(self.bot, self.command("https://t.me/source/9"))
        self.assertEqual(self.queued_ids(), [])

        # Only the file name gets the underscore, even for a sibling without a caption.
        self.rule(download_filter="caption != 'blocked_album'")
        self.app.file_name_prefix = ["message_id", "caption"]
        await bot.download_from_bot(self.bot, self.command("/download https://t.me/source 8 10"))
        await asyncio.gather(*self.download_bot.producers)
        self.assertEqual(md.queue.qsize(), 2)
        for mid in (8, 9):
            message, node = md.queue.get_nowait()
            md.queue.task_done()
            self.assertEqual(message.id, mid)
            self.assertEqual(message.download_caption, "blocked/album")
            target, _, _ = await md._get_media_meta(
                node.chat_id, message, message.media_info, message.media_info.kind
            )
            self.assertIn("blocked_album", target)

    async def test_forward_filters_the_original_post_and_queues_the_bot_copy(self):
        self.app.assign_config(
            settings(
                chat=[
                    dict(
                        chat_id=SRC,
                        download_filter=(
                            "id >= 100 && message_date >= 2024-01-01 00:00:00"
                        ),
                    )
                ]
            )
        )
        msg = self.command("")
        msg.id = 101
        msg.date = datetime(2025, 1, 1)
        msg.from_user.username = "operator"
        msg.media = SimpleNamespace(value="document")
        msg.document = SimpleNamespace(file_name="sample.txt", file_size=42)
        msg.empty = False
        msg.forward_from_chat = SimpleNamespace(id=SRC, username=None)
        for mid, year in [(8, 2024), (100, 2023), (100, 2024)]:
            msg.forward_from_message_id = mid
            msg.forward_date = datetime(year, 1, 1)
            await bot.download_forward_media(self.bot, msg)
        self.assertEqual(self.queued_ids(), [101])
        self.engine.messages.assert_not_awaited()

    async def test_bot_only_limit_combines_with_chat_and_leaves_yaml_scan_alone(self):
        self.app.assign_config(
            settings(
                bot_download_filter="file_size < 100MB",
                chat=[dict(chat_id="source", download_filter="id == 8 || id == 10")],
            )
        )
        self.assertEqual(await self.batch(), [10])
        await md.download_all_chat(self.client)
        self.assertEqual(self.queued_ids(), [8, 10])

    async def test_attachment_and_forward_use_only_visible_source(self):
        self.app.assign_config(
            settings(
                bot_download_filter="file_size <= 100MB",
                chat=[dict(chat_id=SRC, download_filter="file_size < 50MB")],
            )
        )
        msg = self.command("")
        msg.from_user.username = "operator"
        msg.media = SimpleNamespace(value="document")
        msg.document = SimpleNamespace(file_name="example.txt", file_size=150 * 1024**2)
        msg.empty = False
        await bot.download_forward_media(self.bot, msg)
        self.assertFalse(self.download_bot.task_node)
        self.bot.send_message.assert_awaited_once()
        msg.document.file_size = 75 * 1024**2
        msg.forward_from_chat = SimpleNamespace(id=SRC, username=None)
        await bot.download_forward_media(self.bot, msg)
        self.assertEqual(self.queued_ids(), [])
        msg.forward_from_chat = None
        await bot.download_forward_media(self.bot, msg)
        self.assertEqual(self.queued_ids(), [msg.id])

    def test_invalid_bot_filter_rejected_at_startup(self):
        for bad in (123, False, ["id > 0"], "file_size << 100MB"):
            with self.assertRaisesRegex(ConfigError, "bot_download_filter"):
                self.app.assign_config(settings(bot_download_filter=bad))
