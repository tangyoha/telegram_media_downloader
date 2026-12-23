"""Check the local cursor one past Telegram's last representable message."""

import unittest

import media_downloader as md
from module.app import Application, DownloadStatus
from module.config_yaml import ConfigError, retry_ids
from module.web_settings import _channel, _channels
from tests.test_user_ipc import IpcFixture, SRC, row, settings

LAST = 2**31 - 1
END = LAST + 1


class MaxCursorTests(IpcFixture):
    async def test_filtered_last_message_and_older_pending_file(self):
        engine = await self.connected()
        self.rule(
            last_read_message_id=LAST - 1,
            end_message_id=0,
            download_filter=f"id < {LAST}",
        )
        engine.content = [row(LAST - 1), row(LAST)]
        await md.download_all_chat(self.client)
        self.assertEqual(md.queue.qsize(), 1)
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.last_read_message_id, END)
        self.assertEqual(rule.ids_to_retry, [LAST - 1])
        md.queue.get_nowait()
        md.queue.task_done()
        await md.download_all_chat(self.client)
        engine.messages.assert_awaited_once_with(SRC, [LAST - 1])
        self.assertEqual(len(engine.cursors), 1)
        self.assertEqual(md.queue.qsize(), 1)
        message, node = md.queue.get_nowait()
        try:
            self.assertEqual(message.id, LAST - 1)
            await md.consume_download(self.client, message, node)
        finally:
            md.queue.task_done()
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.last_read_message_id, END)
        self.assertEqual(rule.ids_to_retry, [])

    async def test_last_message_failure_retries_without_history(self):
        engine = await self.connected()
        self.rule(last_read_message_id=LAST, end_message_id=LAST)
        engine.content = [row(LAST)]
        await md.download_all_chat(self.client)
        msg, node = md.queue.get_nowait()
        md.queue.task_done()
        node.record_download(msg.id, DownloadStatus.FailedDownload)
        self.app.set_download_id(node, msg.id, DownloadStatus.FailedDownload)
        self.app.update_config()
        self.app.load_config()
        await md.download_all_chat(self.client)
        engine.messages.assert_awaited_once_with(SRC, [LAST])
        self.assertEqual(len(engine.cursors), 1)
        self.assertEqual(md.queue.qsize(), 1)
        msg, node = md.queue.get_nowait()
        try:
            await md.consume_download(self.client, msg, node)
        finally:
            md.queue.task_done()
        self.app.update_config()
        self.app.load_config()
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(len(engine.cursors), 1)
        self.assertTrue(md.queue.empty())
        self.assertEqual(self.app.chat_download_config["source"].ids_to_retry, [])

    async def test_last_upload_is_not_sent_twice(self):
        engine = await self.connected()
        self.rule(
            last_read_message_id=LAST,
            end_message_id=0,
            upload_telegram_chat_id="target",
        )
        engine.content = [row(LAST)]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.app.load_config()
        self.assertEqual(
            self.app.chat_download_config["source"].last_read_message_id, END
        )
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(len(engine.cursors), 1)
        engine.deliver.assert_awaited_once()


class MaxCursorConfigTests(unittest.TestCase):
    def test_only_saved_progress_can_use_end_marker(self):
        app = Application("", "", runtime=False)
        app.assign_config(settings(chat_id="source", last_read_message_id=END))
        self.assertEqual(app.chat_download_config["source"].last_read_message_id, END)
        for field, value in (
            ("last_read_message_id", END + 1),
            ("last_read_message_id", True),
            ("end_message_id", END),
            ("limit", END),
        ):
            with self.subTest(field=field), self.assertRaises(ConfigError):
                app.assign_config(settings(chat_id="source", **{field: value}))
        with self.assertRaises(ConfigError):
            retry_ids([END])
        row = dict(chat_id="source", last_read_message_id=END)
        doc = {"chat": [row]}
        _channels(doc, [dict(_channel(row), filter="id > 0")])
        self.assertEqual(doc["chat"][0]["last_read_message_id"], END)
        with self.assertRaises(ConfigError):
            _channels({"chat": []}, [_channel(row)])
