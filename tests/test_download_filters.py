"""Exercise real Web producers, queue accounting, filters and SQLite together offline."""

from uuid import uuid4
from unittest.mock import AsyncMock, patch
from pathlib import Path

from module.config_yaml import ConfigError
from module.forum_topics import catalog, folder_name
from tests.test_topics import forum_row

import media_downloader as md
from module.web_login import WebError
from module.web_settings import apply_patch, _view
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import IpcFixture, SRC, row, settings


class WebFilterTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()
        self.tasks = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.app.task_registry = self.tasks
        self.addAsyncCleanup(self.tasks.close)

    async def produce(self, **params):
        spec = dict(kind="download", peer="source", key=uuid4().hex, **params)
        response = await self.tasks.dispatch("create", spec)
        job = self.tasks.jobs[response["id"]]
        await job.runner
        self.assertIsNone(job.error)
        return job

    async def drain(self):
        while not md.queue.empty():
            message, node = md.queue.get_nowait()
            await md.consume_download(self.client, message, node)
            md.queue.task_done()

    async def test_channel_counts_explanations_and_retry(self):
        rule = self.rule()
        self.engine.content = [
            row(8),
            row(9, "audio"),
            row(10),
            row(11, text="广告"),
            row(12, "photo"),
        ]
        self.engine.content[2]["media"]["size"] = 120 * 1024**2
        expr = (
            "(media_type == 'photo' || media_type == 'video') "
            "&& file_size <= 100MB && caption != r'(?s).*广告.*'"
        )
        job = await self.produce(range="channel", confirm=True, filter=expr)
        self.assertEqual(md.queue.qsize(), 2)
        self.assertFalse(job.node.is_finish())
        await self.drain()
        self.assertEqual(job.state, "done")
        snap = job.snapshot()
        self.assertEqual(snap["skipped"], 3)
        self.assertEqual(
            snap["results"], dict(saved=2, filtered=3, existing=0, failed=0)
        )
        page = self.tasks.ledger.page(job.history, "filtered")
        self.assertEqual(page["reasons"], dict(type=1, size=1, keyword=1))
        self.assertEqual(page["items"][1]["detail"], "file_size <= 100MB")
        self.assertEqual(rule.last_read_message_id, 8)
        self.assertFalse((self.root / "data.yaml").exists())
        result = await self.tasks.dispatch(
            "history",
            dict(
                action="retry",
                history=job.history,
                confirm=True,
                ids=[9],
                key=uuid4().hex,
            ),
        )
        retry = self.tasks.jobs[result["ids"][0]]
        await retry.runner
        await self.drain()
        self.assertEqual(retry.snapshot()["results"]["saved"], 1)
        self.assertEqual(job.snapshot()["results"], snap["results"])

    async def test_whole_scan_rejects_all_without_queueing(self):
        job = await self.produce(
            range="channel", confirm=True, filter="file_size > 100MB"
        )
        self.assertTrue(md.queue.empty())
        self.assertEqual(job.state, "done")
        self.assertEqual(job.snapshot()["results"]["filtered"], 1)

    async def test_single_filter_existing_and_unfiltered_compatibility(self):
        rejected = await self.produce(msg=8, filter="file_size > 1MB")
        self.assertEqual(rejected.state, "done")
        self.assertIsNone(rejected.pending)
        self.assertEqual(rejected.snapshot()["results"]["filtered"], 1)
        self.assertTrue(md.queue.empty())
        first = await self.produce(msg=8)
        await self.drain()
        self.assertEqual(first.snapshot()["results"]["saved"], 1)
        another = await self.produce(msg=8, filter="file_size < 1MB")
        await self.drain()
        self.assertEqual(another.snapshot()["results"]["existing"], 1)

    async def test_failed_storage_does_not_cancel_download(self):
        with patch.object(self.tasks.ledger, "start", side_effect=OSError):
            job = await self.produce(msg=8)
            await self.drain()
        self.assertEqual(job.state, "done")
        self.assertIsNone(job.history)

    async def test_interrupted_scan_can_drain_before_allowing_retry(self):
        async def interrupted(*args, **kwargs):
            yield row(8)
            raise RuntimeError("page unavailable")

        self.engine.history = interrupted
        job = await self.produce(range="channel", confirm=True)
        self.assertFalse(md.queue.empty())
        self.assertNotIn("retry", job.snapshot()["actions"])
        self.assertIn("pause", job.snapshot()["actions"])
        await self.drain()
        self.assertEqual(job.state, "failure")
        self.assertIn("retry", job.snapshot()["actions"])
        self.assertEqual(job.snapshot()["results"]["saved"], 1)

    async def test_immediate_retry_after_failed_transfer(self):
        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8)
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        await job.runner
        with patch.object(md, "download_task", side_effect=RuntimeError("test error")):
            await self.drain()
        self.assertEqual(job.snapshot()["results"]["failed"], 1)
        request = dict(
            action="retry", history=job.history, confirm=True, ids=[8], key=uuid4().hex
        )
        response = await self.tasks.dispatch("history", request)
        retry = self.tasks.jobs[response["ids"][0]]
        self.assertNotEqual(retry.id, job.id)
        await retry.runner
        await self.drain()
        self.assertEqual(retry.snapshot()["results"]["saved"], 1)
        self.assertEqual(await self.tasks.dispatch("history", request), response)

    async def test_single_rule_survives_restart(self):
        expression = "file_size < 1MB"
        self.forum()
        self.engine.content = [forum_row(8, 1)]
        archive = dict(order=["topic"], mode="id")
        job = await self.produce(msg=8, filter=expression, archive=archive)
        self.assertIsNotNone(job.pending)
        await self.tasks.close()
        md.queue.get_nowait()
        md.queue.task_done()
        restored = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(restored.close)
        await restored.start()
        (job,) = restored.jobs.values()
        await job.runner
        self.assertTrue(job.recovered)
        self.assertEqual(job.expression, expression)
        self.assertEqual(job.node.archive, archive)
        await self.drain()
        self.assertTrue(
            restored.ledger.lookup(job.history, 8)["path"].startswith("Topic_1/")
        )
        self.assertEqual(job.snapshot()["results"]["saved"], 1)

    async def test_invalid_or_ambiguous_request_cannot_scan(self):
        for changes in [
            dict(range="channel"),
            dict(range="channel", confirm=True, msg=7),
            dict(range="channel", confirm=1),
            dict(range="other"),
            dict(msg=8, filter="bad_name > 1"),
            dict(msg=8, filter=[]),
            dict(msg=8, filter="x" * 2049),
        ]:
            with self.subTest(changes=changes), self.assertRaises(WebError):
                await self.produce(**changes)
        self.assertFalse(self.tasks.jobs)

    def forum(self):
        self.engine.forums.add(SRC)
        self.engine.forum_topics = AsyncMock(
            return_value=dict(
                topics=[
                    {"id": 42, "title": "风光摄影"},
                    {"id": 18, "title": "航拍与延时"},
                ],
                next=None,
            )
        )

    async def test_topic_filter_folders_history_and_retry(self):
        self.forum()
        self.engine.content = [
            forum_row(101, 42),
            forum_row(102, 18),
            forum_row(103, 42),
        ]
        archive = dict(mode="both", order=["chat_title", "topic", "media_type"])
        job = await self.produce(
            range="channel",
            confirm=True,
            archive=archive,
            filter="(topic_id == 42 || topic_id == 19) && media_type == 'video'",
        )
        await self.drain()
        snap = job.snapshot()
        self.assertTrue(snap["forum"])
        self.assertEqual(snap["archive"], archive)
        self.assertEqual(
            snap["results"], dict(saved=2, filtered=1, existing=0, failed=0)
        )
        self.assertEqual(self.engine.forum_topics.await_count, 1)
        store = self.tasks.ledger
        self.assertEqual(store.get(job.history)["archive"], archive)
        self.assertEqual(store.get(job.history)["forum"], True)
        self.assertEqual([r["total"] for r in store.topics(job.history)], [2, 1])
        result = store.page(job.history, "all", topic=18)
        self.assertEqual(result["results"]["filtered"], 1)
        self.assertEqual(result["total"], 1)
        skipped = result["items"][0]
        self.assertEqual(skipped["reason"], "topic")
        self.assertIn("航拍与延时 (18)", skipped["path"])
        self.assertFalse((Path(self.app.save_path) / skipped["path"]).exists())
        tree = store.archive(job.history, ["Fixture"])
        self.assertEqual(
            tree["items"],
            [
                dict(
                    dir=True,
                    name="风光摄影 (42)",
                    path="Fixture/风光摄影 (42)",
                    count=2,
                )
            ],
        )
        self.assertEqual(store.archive(job.history, [], offset=5)["total"], 1)
        files = store.archive(job.history, [], "#101")
        file = files["items"][0]
        self.assertEqual(file["topicId"], 42)
        self.assertEqual(file["path"], store.lookup(job.history, 101)["path"])
        self.assertTrue((Path(self.app.save_path) / file["path"]).is_file())
        self.assertEqual(
            store.archive(job.history, file["path"].split("/")[:-1])["total"], 2
        )
        repeat = await self.produce(msg=101, archive=archive)
        await self.drain()
        self.assertEqual(store.lookup(repeat.history, 101)["status"], "existing")
        self.assertEqual(store.archive(repeat.history, [])["results"]["existing"], 1)
        retry = await self.tasks.dispatch(
            "history",
            dict(
                history=job.history,
                action="retry",
                key=uuid4().hex,
                confirm=True,
                ids=[102],
            ),
        )
        task = self.tasks.jobs[retry["ids"][0]]
        await task.runner
        await self.drain()
        self.assertEqual(task.node.archive, archive)
        self.assertEqual(store.lookup(task.history, 102)["path"], skipped["path"])
        self.assertTrue((Path(self.app.save_path) / skipped["path"]).is_file())
        self.assertEqual(store.lookup(job.history, 102)["status"], "filtered")

    async def test_topic_pages_and_ordinary_channels(self):
        self.assertFalse(
            (await self.tasks.dispatch("topics", dict(peer="source")))["forum"]
        )
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=42, title="First")], next="cursor"),
            dict(topics=[dict(id=18, title="Second")], next=None),
            dict(topics=[dict(id=18, title="Second")], next=None),
            dict(topics=[dict(id=42, title="First")], next=None),
        ]
        first = await self.tasks.dispatch("topics", dict(peer="source"))
        self.assertTrue(first["more"])
        self.assertEqual(
            first, await self.tasks.dispatch("topics", dict(peer="source"))
        )
        page = await self.tasks.dispatch(
            "topics", dict(peer="source", offset=first["offset"])
        )
        self.assertFalse(page["more"])
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["cursor"], "cursor")
        await self.tasks.dispatch("topics", dict(peer="source", query="Second"))
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["query"], "Second")
        await self.tasks.dispatch("topics", dict(peer="source", query="#42"))
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [42])
        for body in (
            dict(peer=777000),
            dict(peer="source", offset=True),
            dict(peer="source", query="a" * 129),
        ):
            with self.assertRaises(WebError):
                await self.tasks.dispatch("topics", body)

    async def test_refreshed_topic_list_discards_only_its_older_pages(self):
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="First")], next="old"),
            dict(topics=[dict(id=2, title="Second")], next=None),
            dict(topics=[dict(id=3, title="Other")], next=None),
            dict(topics=[dict(id=2, title="Second")], next="new"),
            dict(topics=[dict(id=1, title="First")], next=None),
        ]
        body = dict(peer="source")
        search = dict(peer="source", query="Other")
        with patch("module.forum_topics.monotonic", return_value=0) as now:
            first = await self.tasks.dispatch("topics", body)
            now.return_value = 250
            await self.tasks.dispatch("topics", dict(body, offset=first["offset"]))
            other = await self.tasks.dispatch("topics", search)
            now.return_value = 301
            fresh = await self.tasks.dispatch("topics", body)
            second = await self.tasks.dispatch(
                "topics", dict(body, offset=fresh["offset"])
            )
            self.assertEqual(second["topics"], [dict(id=1, name="First")])
            self.assertEqual(
                self.engine.forum_topics.await_args.kwargs["cursor"], "new"
            )
            self.assertEqual(await self.tasks.dispatch("topics", search), other)
            self.assertEqual(self.engine.forum_topics.await_count, 5)

    async def test_expired_web_topic_offset_can_restart_from_first_page(self):
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="First")], next="old"),
            dict(topics=[dict(id=1, title="First")], next="new"),
            dict(topics=[dict(id=2, title="Second")], next=None),
        ]
        body = dict(peer="source")
        with patch("module.forum_topics.monotonic", return_value=0) as now:
            first = await self.tasks.dispatch("topics", body)
            now.return_value = 300
            with self.assertRaises(WebError):
                await self.tasks.dispatch("topics", dict(body, offset=first["offset"]))
            self.assertEqual(self.engine.forum_topics.await_count, 1)
            retry = await self.tasks.dispatch("topics", body)
            second = await self.tasks.dispatch(
                "topics", dict(body, offset=retry["offset"])
            )
            self.assertEqual(second["topics"], [dict(id=2, name="Second")])
            self.assertEqual(
                self.engine.forum_topics.await_args.kwargs["cursor"], "new"
            )

    async def test_failed_topic_continuation_can_restart_from_first_page(self):
        self.forum()
        for query, error in (
            ("timeout", TimeoutError()),
            ("expired", ValueError("invalid_topic_cursor")),
        ):
            with self.subTest(query=query):
                self.engine.forum_topics.side_effect = [
                    dict(topics=[dict(id=1, title="First")], next="old"),
                    error,
                    dict(topics=[dict(id=1, title="First")], next="new"),
                    dict(topics=[dict(id=2, title="Second")], next=None),
                ]
                body = dict(peer="source", query=query)
                first = await self.tasks.dispatch("topics", body)
                with self.assertRaises(WebError):
                    await self.tasks.dispatch(
                        "topics", dict(body, offset=first["offset"])
                    )
                retry = await self.tasks.dispatch("topics", body)
                second = await self.tasks.dispatch(
                    "topics", dict(body, offset=retry["offset"])
                )
                self.assertEqual(second["topics"], [dict(id=2, name="Second")])
                self.assertEqual(
                    self.engine.forum_topics.await_args.kwargs["cursor"], "new"
                )

    async def test_expired_topic_outside_first_page_is_refreshed_by_id(self):
        self.forum()
        cache = catalog(self.client)
        cache.names[SRC, 19] = (0, "Old name")
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="General")], next="next-page"),
            dict(topics=[dict(id=19, title="New name")], next=None),
        ]
        self.assertEqual(await cache.resolve(SRC, 19), "New name")
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [19])
        self.assertEqual(await cache.resolve(SRC, 19), "New name")
        self.assertEqual(self.engine.forum_topics.await_count, 2)

    async def test_names_survive_restart_and_fallback(self):
        self.forum()
        cache = catalog(self.client)

        def assign(tid, title):
            return cache.folder(SRC, tid, title, "name", reserve=True)

        self.assertEqual(assign(42, "Forest"), "Forest")
        self.assertEqual(assign(18, "forest"), "forest (18)")
        self.assertEqual(assign(8, "CON"), "_CON")
        self.assertEqual(assign(9, ".."), "Topic_9")
        self.assertEqual(assign(10, " A/B:*? "), "A_B___")
        self.assertLessEqual(len(folder_name(2, "景" * 256, "both").encode()), 180)
        self.client.topic_catalog = None
        cache = catalog(self.client)
        self.assertEqual(assign(42, "Renamed"), "Forest")
        self.assertEqual(
            cache.folder(SRC - 1, 42, "Other", "name", reserve=True), "Other"
        )
        self.engine.forum_topics.side_effect = TimeoutError()
        self.engine.content = [forum_row(106, 7, kind=None, text="风景")]
        self.app.enable_download_txt = True
        self.app.file_path_prefix = ["topic"]
        job = await self.produce(msg=106)
        await self.drain()
        path = self.tasks.ledger.lookup(job.history, 106)["path"]
        self.assertEqual(path, "Topic_7/106.txt")
        self.assertEqual((Path(self.app.save_path) / path).read_text("utf8"), "风景")
        self.assertEqual(self.engine.forum_topics.await_count, 1)

    async def test_ordinary_thread_is_not_a_forum_and_bad_layouts_rejected(self):
        self.app.file_path_prefix = ["chat_title", "topic"]
        job = await self.produce(msg=8)
        await self.drain()
        self.assertFalse(job.snapshot()["forum"])
        item = self.tasks.ledger.lookup(job.history, 8)
        self.assertIsNone(item["topicId"])
        self.assertEqual(Path(item["path"]).parent, Path("Fixture"))
        for bad in (
            None,
            [],
            dict(mode="bad", order=[]),
            dict(mode=[], order=[]),
            dict(mode="both", order=["topic", "topic"]),
            dict(mode="both", order=[".."]),
        ):
            with self.assertRaises(WebError):
                await self.produce(msg=8, archive=bad)

    def test_archive_settings_are_opt_in(self):
        doc = settings()
        original = doc.copy()
        apply_patch(doc, dict(topicMode="both"))
        self.assertEqual(doc, original)
        apply_patch(doc, dict(dir=["topic", "media_type"], topicMode="name"))
        self.assertEqual(doc["file_path_prefix"], ["topic", "media_type"])
        self.assertEqual(doc["topic_folder_format"], "title")
        self.assertEqual(_view(doc)["topicMode"], "name")
        with self.assertRaises(ConfigError):
            apply_patch(doc, dict(topicMode="file"))

    def test_bot_rule_only_updates_the_requested_key(self):
        doc = settings(unknown="kept")
        original = doc.copy()
        expr = "file_size >= 5MB"
        apply_patch(doc, {"botFilter": expr})
        self.assertEqual(_view(doc)["botFilter"], expr)
        self.assertEqual(doc, dict(original, bot_download_filter=expr))
        apply_patch(doc, {"botFilter": ""})
        self.assertEqual(doc, original)
