"""Exercise topic paths through the offline configuration download worker."""

from pathlib import Path
from unittest.mock import AsyncMock

from tests.test_topics import forum_row
from tests.test_user_ipc import SRC, IpcFixture


class TopicDownloadPaths(IpcFixture):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        engine = await self.connected()
        engine.forums.add(SRC)
        engine.forum_topics = AsyncMock()
        self.rule(last_read_message_id=101, end_message_id=105)

    async def test_parent_date_path_cannot_merge_files_from_distinct_topics(
        self,
    ) -> None:
        # Hand-written YAML accepts date formats that Web settings reject.
        self.app.assign_config(
            dict(
                self.app.config,
                file_path_prefix=[
                    "chat_title",
                    "topic",
                    "media_datetime",
                    "media_type",
                ],
                topic_folder_format="title",
                date_format="../%Y_%m",
                file_name_prefix=["file_name"],
                enable_download_txt=True,
            )
        )
        self.engine.forum_topics.return_value = dict(
            topics=[
                dict(id=41, title="../A:B"),
                dict(id=42, title="../A:B"),
                dict(id=43, title="..\\A?B"),
            ],
            next=None,
        )
        self.engine.content = [
            forum_row(101, 41),
            forum_row(102, 42),
            forum_row(103, 43),
            forum_row(104, 44),
        ]
        for item in self.engine.content:
            item["media"]["name"] = "same.mp4"
        self.engine.content.append(forum_row(105, 42, kind=None, text="second topic"))

        await self.run_config()

        self.assertFalse(self.app.download_failed)
        root = Path(self.app.save_path)
        expected = {
            101: "Fixture/.._A_B/2022_12/video/same.mp4",
            102: "Fixture/.._A_B (42)/2022_12/video/same.mp4",
            103: "Fixture/.._A_B (43)/2022_12/video/same.mp4",
            104: "Fixture/Topic_44/2022_12/video/same.mp4",
        }
        self.assertEqual(
            {
                call.args[1]: Path(call.args[4]).relative_to(root).as_posix()
                for call in self.engine.download.await_args_list
            },
            expected,
        )
        self.assertEqual(
            {path.relative_to(root).as_posix() for path in root.rglob("*.mp4")},
            set(expected.values()),
        )
        text = root / "Fixture/.._A_B (42)/2022_12/msg/105.txt"
        self.assertEqual(text.read_text("utf-8"), "second topic")

    async def test_date_folder_must_be_relative(self) -> None:
        for pattern in ("%Y/%m", "%Y/../../%m", "/%Y", r"C:\%Y", "C:%Y"):
            with self.subTest(pattern=pattern):
                self.app.assign_config(dict(self.app.config, date_format=pattern))
                expected = pattern if pattern == "%Y/%m" else "%Y_%m"
                self.assertEqual(self.app.date_format, expected)
