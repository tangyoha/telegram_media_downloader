"""Offline Telegram document filtering regressions for #148."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import media_downloader as md
from module.pyrogram_extension import set_meta_data
from module.user_message import UserMessage
from tests.test_user_ipc import IpcFixture, row, settings
from utils.meta_data import MetaData


def document(mid, name, mime="application/octet-stream"):
    message = row(mid, kind="document")
    message["media"].update(name=name, mime=mime)
    return message


class DocumentFilters(IpcFixture):
    async def check_txt_history(self, formats, rule):
        engine = await self.connected()
        self.app.assign_config(
            settings(
                media_types=["document"],
                file_formats={"document": formats},
                chat=[dict(chat_id="source", download_filter=rule)],
            )
        )
        engine.content = [
            document(8, "notes.v1.TxT"),
            document(9, "notes.txt.exe", "text/plain"),
            document(10, "notes", "text/plain"),
            document(11, "notes.bin"),
        ]
        await md.download_all_chat(self.client)
        while not md.queue.empty():
            await md.download_task(self.client, *md.queue.get_nowait())
            md.queue.task_done()
        calls = engine.download.await_args_list
        self.assertEqual([call.args[1] for call in calls], [8, 10])
        self.assertTrue(Path(calls[0].args[4]).name.endswith("notes.v1.TxT"))

    async def test_document_format_list(self):
        await self.check_txt_history(["txt"], "")

    async def test_chat_extension_expression(self):
        await self.check_txt_history(["all"], "file_extension == r'(txt)'")

    def test_names_and_mime_fallback(self):
        for name, mime, expected in [
            ("report.TXT", "application/octet-stream", "txt"),
            ("file.txt.exe", "text/plain", "exe"),
            ("report", "text/plain; charset=utf-8", "txt"),
            (None, "text/plain", "txt"),
            ("file.", "application/pdf", "pdf"),
            (".txt", "application/pdf", "pdf"),
        ]:
            with self.subTest(name=name, mime=mime):
                message = UserMessage(document(8, name, mime))
                metadata = MetaData()
                set_meta_data(metadata, message)
                self.assertEqual(metadata.file_extension, expected)
                self.assertEqual(metadata.media_file_name, name or "")
                self.assertEqual(
                    md._can_download(
                        "document",
                        {"document": [".TXT"]},
                        mime.partition("/")[2],
                        message.document,
                    ),
                    expected == "txt",
                )

    def test_pyrogram_uses_name_before_file_id_and_normalizes_mime_guess(self):
        media = SimpleNamespace(
            file_name="文件.TXT", mime_type="text/plain", file_id="id"
        )
        message = SimpleNamespace(from_user=None, document=media)
        metadata = MetaData()
        with patch(
            "module.pyrogram_extension.get_extension", return_value=".PDF"
        ) as guess:
            set_meta_data(metadata, message)
            self.assertEqual(metadata.file_extension, "txt")
            guess.assert_not_called()
            media.file_name, media.mime_type = None, "application/pdf"
            set_meta_data(metadata, message)
            self.assertEqual(metadata.file_extension, "pdf")
            guess.assert_called_once_with("id", "application/pdf", False)
