"""Exercise real Web producers, queue accounting, filters and SQLite together offline."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, patch
from pathlib import Path

from module.config_yaml import ConfigError
from module.forum_topics import archive_spec, catalog, folder_name
from tests.test_topics import forum_row

import media_downloader as md
from module.web_history import _link
from module.web_downloads import digest
from module.web_login import WebError
from module.web_settings import apply_patch, _view
from module.web_tasks import TaskRegistry
from module.user_client import configured_peer_pin
from tests.test_user_ipc import IpcFixture, SRC, DST, row, settings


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
        while params.get("range") and not job.runner.done():
            # A channel task ends after its last file.
            await self.drain()
            await asyncio.sleep(0.001)
        await job.runner
        self.assertIsNone(job.error)
        return job

    async def drain(self):
        while not md.queue.empty():
            message, node = md.queue.get_nowait()
            await md.consume_download(self.client, message, node)
            md.queue.task_done()

    def test_link_and_folder_contract_with_browser(self):
        cases = json.loads(
            Path(__file__).with_name("fixtures").joinpath("download_model.json").read_text("utf8")
        )
        def parse(url):
            return self.tasks._spec(dict(kind="download", link=url, key=uuid4().hex))

        for url, peer, msg, topic in cases["links"]:
            with self.subTest(url=url):
                spec = parse(url)
                self.assertEqual((str(spec["peer"]), spec["msg"], spec.get("topic")), (peer, msg, topic))
                if peer.startswith("-"):
                    original = _link(SimpleNamespace(id=int(peer)), msg)
                    self.assertEqual(parse(original)["peer"], int(peer))
        for url in cases["invalidLinks"]:
            with self.subTest(url=url), self.assertRaises(WebError):
                parse(url)
        for tid, title, mode, name in cases["folders"]:
            with self.subTest(title=title, mode=mode):
                self.assertEqual(folder_name(tid, title, mode), name)
        self.assertEqual(_link(SimpleNamespace(id=-1001122), 8), "")

    async def test_caption_filters_read_the_original_without_path_substitutions(self):
        text = "source: https://t.me/abc/100\nmore?"
        self.engine.content = [
            row(8, text=text, group_id="45"), row(9, text="", group_id="45"),
        ]
        include = "caption == r'(?s).*https://.*'"
        exclude = "caption != r'(?s).*https://.*'"
        single = await self.produce(msg=9, filter=include)
        await self.drain()
        channel = await self.produce(range="channel", confirm=True, filter=exclude)
        await self.drain()
        self.assertEqual(single.snapshot()["results"]["saved"], 1)
        self.assertEqual(channel.snapshot()["results"]["filtered"], 2)
        self.assertEqual(self.engine.download.await_count, 1)

    async def test_global_type_rejection_without_ledger_is_terminal(self):
        self.app.media_types = ["photo"]
        with patch.object(self.tasks.ledger, "start", side_effect=OSError):
            job = await self.produce(msg=8)
            await self.drain()
        self.assertIsNone(job.history)
        self.assertEqual(job.state, "done")
        self.assertIsNone(job.snapshot()["error"])
        self.assertNotIn("retry", job.snapshot()["actions"])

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
            if kwargs["cursor"] <= 8:
                kwargs["observe"]([row(8)], 9)
                yield row(8)
            raise RuntimeError("page unavailable")

        self.engine.history = interrupted
        body = dict(kind="download", peer="source", key=uuid4().hex, range="channel", confirm=True)
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        async with asyncio.timeout(5):
            while md.queue.empty():
                await asyncio.sleep(0)
        self.assertNotIn("retry", job.snapshot()["actions"])
        self.assertIn("pause", job.snapshot()["actions"])
        await self.drain()
        await job.runner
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

    async def test_history_retry_reuses_active_download_with_default_archive(self):
        self.app.file_path_prefix = ["topic", "media_type"]
        self.app.topic_folder_format = "id"
        previous = await self.produce(msg=8, filter="id > 8")
        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8)
        current = self.tasks._create(body)
        await self.tasks.jobs[current["id"]].runner
        retry = dict(
            action="retry", history=previous.history, confirm=True, ids=[8], key=uuid4().hex
        )
        expected = dict(ids=[current["id"]], failed=[])
        self.assertEqual(await self.tasks.dispatch("history", retry), expected)
        self.assertEqual(self.tasks._create(dict(body, archive=archive_spec(self.app))), current)
        other = dict(body, archive=dict(order=["media_type"], mode="id"))
        with self.assertRaisesRegex(WebError, "idempotency_conflict"):
            self.tasks._create(other)
        separate = self.tasks._create(dict(other, key=uuid4().hex))
        self.assertNotEqual(separate, current)
        await self.tasks.jobs[separate["id"]].runner
        self.assertEqual(len(self.tasks._active()), 2)
        self.assertEqual(md.queue.qsize(), 2)

    async def test_legacy_archive_aliases_restore_once_with_both_keys(self):
        db = self.client.journal.db
        archive = archive_spec(self.app)
        bodies = [
            dict(kind="download", peer=SRC, key=uuid4().hex, msg=8),
            dict(kind="download", peer=SRC, key=uuid4().hex, msg=8, archive=archive),
        ]
        for i, body in enumerate(bodies):
            job = self.tasks.jobs[self.tasks._create(dict(body, msg=10 + i))["id"]]
            spec = dict(body, end=8)
            del spec["key"]
            db.execute(
                "UPDATE web_downloads SET spec=?,fingerprint=?,paused=? WHERE token=?",
                (json.dumps(spec), digest(dict(spec, peer=str(SRC))), i, job.pending.token),
            )
        for _ in range(2):
            await self.tasks.close()
            self.tasks = TaskRegistry(
                self.app, self.client, md.add_download_task, md.download_chat_task
            )
            self.addAsyncCleanup(self.tasks.close)
            await self.tasks.start()
            (restored,) = self.tasks.jobs.values()
            self.assertEqual(restored.state, "paused")
            for body in bodies:
                self.assertEqual(self.tasks._create(body), {"id": restored.id})

    async def test_unfiltered_album_retry_uses_the_previewed_caption(self):
        self.engine.content = [
            row(8, group_id="45", text="album/title"), row(9, group_id="45", text="")
        ]
        await self.check_album_retry(9, "9 - album_title.mp4")

    async def test_unfiltered_album_retry_uses_the_last_preceding_caption(self):
        self.engine.content = [
            row(8, group_id="A", text="first"),
            row(9, group_id="A", text="second"),
            row(10, group_id="A", text=""),
            row(11, group_id="A", text="later"),
        ]
        await self.check_album_retry(10, "10 - second.mp4")

    async def check_album_retry(self, mid, expected):
        self.app.file_name_prefix = ["message_id", "caption"]
        previous = await self.produce(range="channel", confirm=True, filter=f"id < {mid}")
        await self.drain()
        store = self.tasks.ledger
        preview = store.lookup(previous.history, mid)["path"]
        self.assertEqual(Path(preview).name, expected)
        self.engine.album.reset_mock()
        result = await self.tasks.dispatch(
            "history",
            dict(action="retry", history=previous.history, confirm=True, ids=[mid], key=uuid4().hex),
        )
        retry = self.tasks.jobs[result["ids"][0]]
        await retry.runner
        await self.drain()
        self.assertEqual(store.lookup(retry.history, mid)["path"], preview)
        self.assertTrue((Path(self.app.save_path) / preview).is_file())
        self.engine.album.assert_awaited_once_with(SRC, mid)

    async def test_album_without_caption_ignores_cached_caption(self):
        self.app.file_name_prefix = ["message_id", "caption"]
        self.app.set_caption_name("source", "45", "old")
        self.engine.content = [row(8, group_id="45", text="")]
        job = await self.produce(msg=8)
        await self.drain()
        path = self.tasks.ledger.lookup(job.history, 8)["path"]
        self.assertEqual(Path(path).name, "8.mp4")
        self.engine.album.assert_awaited_once()

    async def test_no_album_lookup_if_filter_and_naming_do_not_use_caption(self):
        self.engine.content = [row(8, group_id="45", text="")]
        await self.produce(msg=8, filter="file_size < 1MB && file_name != 'caption'")
        await self.drain()
        self.engine.album.assert_not_awaited()

    async def test_stop_or_shutdown_during_album_read_does_not_settle_filter(self):
        self.engine.content = [row(mid, group_id="42", text="") for mid in (8, 9, 10)]

        async def interrupt(chat, mid):
            if mid == 8:
                job = next(reversed(self.tasks.jobs.values()))
                self.tasks.control(dict(action="stop", id=job.id, version=job.snapshot()["version"]))
            elif mid == 9:
                self.tasks.closing = True
            else:
                self.app.is_running = False
            return self.engine.group(chat, mid)

        self.engine.album.side_effect = interrupt
        for mid in (8, 9, 10):
            with self.subTest(mid=mid), patch.object(self.tasks, "closing", False), patch.object(
                self.app, "is_running", True
            ):
                job = await self.produce(msg=mid, filter="caption == 'a'")
                view = job.snapshot()
                if mid == 8:
                    self.assertEqual(view["state"], "stopped")
                else:
                    self.assertIsNotNone(job.pending)
                self.assertEqual((view["skipped"], view["failed"]), (0, 0))
                self.assertEqual(sum(view["results"].values()), 0)
                self.assertTrue(md.queue.empty())

    async def test_stop_during_channel_album_lookup_does_not_settle_a_message(self):
        self.engine.content = [row(8, group_id="42", text="")]

        async def stop_on_lookup(chat, mid):
            job = next(reversed(self.tasks.jobs.values()))
            self.tasks.control(dict(action="stop", id=job.id, version=job.snapshot()["version"]))
            return self.engine.group(chat, mid)

        self.engine.album.side_effect = stop_on_lookup
        job = await self.produce(range="channel", confirm=True, filter="caption == 'missing'")
        view = job.snapshot()
        self.assertEqual(view["state"], "stopped")
        self.assertEqual((view["skipped"], view["failed"]), (0, 0))
        self.assertEqual(sum(view["results"].values()), 0)
        self.assertTrue(md.queue.empty())

    async def test_changed_album_before_enqueue_has_one_retryable_failure(self):
        self.engine.content = [row(8, group_id="45", text="")]
        self.engine.album.side_effect = None
        self.engine.album.return_value = [dict(self.engine.content[0], edit_date=1)]
        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8, filter="caption != 'ad'")
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        await job.runner
        self.assertEqual(job.error, "source_changed")
        self.assertTrue(md.queue.empty())
        run = self.tasks.ledger.get(job.history)
        self.assertEqual((run["msg"], run["results"]["failed"]), (8, 1))
        self.assertEqual((job.snapshot()["files"], job.snapshot()["failed"]), (1, 1))
        self.assertEqual(job.node.total_download_task, 1)
        self.assertIsNone(job.pending)
        result = await self.tasks.dispatch(
            "history",
            dict(action="retry", history=job.history, confirm=True, ids=[8], key=uuid4().hex),
        )
        retry = self.tasks.jobs[result["ids"][0]]
        await retry.runner
        await self.drain()
        self.assertEqual(retry.snapshot()["results"]["saved"], 1)

    async def test_accepted_message_is_only_settled_by_the_consumer(self):
        async def after_enqueue(message, node):
            await md.add_download_task(message, node)
            raise RuntimeError("producer error")

        self.tasks.enqueue = after_enqueue
        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8)
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        await job.runner
        self.assertEqual(job.snapshot()["results"]["failed"], 0)
        await self.drain()
        self.assertEqual(job.node.total_task, 1)
        self.assertEqual(job.node.total_download_task, 1)
        self.assertEqual(job.snapshot()["results"]["saved"], 1)

    async def test_stop_and_cancel_before_enqueue_do_not_record_failures(self):
        async def stop(message, node):
            node.stop_transmission()
            raise ValueError("source_changed")

        body = dict(kind="download", peer=SRC, key=uuid4().hex, msg=8)
        self.tasks.enqueue = stop
        stopped = self.tasks.jobs[self.tasks._create(body)["id"]]
        await stopped.runner
        self.assertEqual(stopped.state, "stopped")
        self.tasks.enqueue = AsyncMock(side_effect=asyncio.CancelledError)
        cancelled = self.tasks.jobs[
            self.tasks._create(dict(body, key=uuid4().hex, filter="id == 8"))["id"]
        ]
        with self.assertRaises(asyncio.CancelledError):
            await cancelled.runner
        for job in (stopped, cancelled):
            self.assertEqual(job.snapshot()["results"]["failed"], 0)
            self.assertEqual(job.snapshot()["failed"], 0)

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

    async def test_topic_selection_rejects_reassigned_name_before_pin_or_admission(self) -> None:
        self.forum()
        self.engine.forums.add(DST)
        selected = await self.tasks.dispatch("topics", dict(peer="source"))
        self.assertEqual(selected["chatId"], SRC)
        self.engine.lookup["source"] = DST
        self.engine.content = [forum_row(101, 42, chat=DST)]
        for route in (
            dict(peer="source", range="channel", confirm=True),
            dict(peer="source", msg=101),
            dict(link="https://t.me/source/42/101"),
        ):
            with self.subTest(route=route), self.assertRaisesRegex(WebError, "topic_source_changed"):
                await self.tasks.dispatch("create", dict(
                    kind="download", key=uuid4().hex, topicSource=selected["chatId"],
                    filter="topic_id == 42", **route,
                ))
        self.assertFalse(self.tasks.jobs)
        self.assertFalse(self.engine.cursors)
        self.engine.messages.assert_not_awaited()
        self.assertIsNone(configured_peer_pin(self.client.journal.db, "source", "source"))
        self.engine.lookup["source"] = SRC
        self.engine.content = [forum_row(101, 42)]
        job = await self.produce(
            range="channel", confirm=True, topicSource=selected["chatId"], filter="topic_id == 42"
        )
        await self.drain()
        self.assertEqual(self.tasks.ledger.get(job.history)["chatId"], SRC)
        self.assertEqual(job.snapshot()["results"]["saved"], 1)
        self.assertEqual(configured_peer_pin(self.client.journal.db, "source", "source"), SRC)
        # Even a freshly selected topic in the new forum cannot replace a configured binding.
        self.engine.lookup["source"] = DST
        with self.assertRaisesRegex(WebError, "configured_peer_changed"):
            await self.produce(msg=101, topicSource=DST, filter="topic_id == 42")

    async def test_topic_source_guard_preserves_validation_and_paused_aliases(self) -> None:
        self.forum()
        request = dict(kind="download", peer="source", msg=101, filter="topic_id == 42")
        for invalid in (None, True, 0, "source", str(SRC), 777000, -(2**53)):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(WebError, "invalid_task"):
                await self.tasks.dispatch("create", dict(request, key=uuid4().hex, topicSource=invalid))
        with self.assertRaisesRegex(WebError, "confirmation_required"):
            await self.produce(range="channel", topicSource=SRC)
        with self.assertRaisesRegex(WebError, "invalid_task"):
            await self.tasks.dispatch("create", dict(
                request, key=uuid4().hex, kind="forward", dest=DST, mode="copy",
                confirm=True, topicSource=SRC, filter="",
            ))
        self.assertFalse(self.tasks.jobs)
        paused = self.tasks.jobs[self.tasks._create(dict(request, key=uuid4().hex))["id"]]
        self.tasks.control(dict(action="pause", id=paused.id, version=paused.snapshot()["version"]))
        self.assertIsNone(paused.node.source_id)
        self.engine.lookup["source"] = DST
        with self.assertRaisesRegex(WebError, "topic_source_changed"):
            await self.tasks.dispatch("create", dict(request, key=uuid4().hex, topicSource=SRC))
        self.assertEqual(paused.state, "paused")
        self.assertEqual(list(self.tasks.jobs), [paused.id])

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

    async def test_numeric_topic_search_combines_id_and_paged_titles(self):
        self.forum()
        by_id = dict(id=2026, title="May 2026")
        self.engine.forum_topics.side_effect = [
            dict(topics=[by_id], next=None),
            dict(topics=[dict(id=18, title="2026")], next="older"),
            dict(topics=[by_id, dict(id=20, title="2026 archive")], next=None),
            dict(topics=[], next=None),
            dict(topics=[dict(id=18, title="2026")], next=None),
            dict(topics=[dict(id=7, title="2147483648")], next=None),
        ]

        async def search(query, offset=0):
            return await self.tasks.dispatch(
                "topics", dict(peer="source", query=query, offset=offset)
            )

        exact = await search("#2026")
        self.assertEqual(exact["topics"], [dict(id=2026, name="May 2026")])
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [2026])
        first = await search("2026")
        self.assertEqual([t["id"] for t in first["topics"]], [2026, 18])
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["query"], "2026")
        with self.assertRaises(WebError):
            await search("#2026", first["offset"])
        second = await search("2026", first["offset"])
        self.assertEqual([t["id"] for t in second["topics"]], [20])
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["cursor"], "older")
        self.assertEqual(await search("#2026"), exact)
        self.assertEqual((await search("26"))["topics"], [dict(id=18, name="2026")])
        self.assertEqual((await search("2147483648"))["topics"][0]["id"], 7)
        with self.assertRaises(WebError):
            await search("#2147483648")

    async def test_numeric_search_prefers_updated_titles_and_survives_id_failure(self):
        self.forum()
        # The ID and the title are looked up together, so neither comes first.
        replies = {
            (7, ""): dict(topics=[dict(id=7, title="Prior title")], next=None),
            (None, "7"): dict(topics=[dict(id=7, title="Class 7")], next=None),
            (2099, ""): TimeoutError(),
            (None, "2099"): dict(topics=[dict(id=8, title="2099")], next=None),
        }

        async def reply(chat, *, query, ids, **kwargs):
            answer = replies[ids[0] if ids else None, query]
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.engine.forum_topics.side_effect = reply
        page = await self.tasks.dispatch("topics", dict(peer="source", query="7"))
        self.assertEqual(page["topics"], [dict(id=7, name="Class 7")])
        page = await self.tasks.dispatch("topics", dict(peer="source", query="2099"))
        self.assertEqual(page["topics"], [dict(id=8, name="2099")])
        self.assertTrue(page["limited"])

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

    async def test_background_refresh_cannot_advance_a_stale_picker(self):
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="First")], next="old"),
            dict(topics=[dict(id=2, title="Second")], next="new"),
            dict(topics=[dict(id=1, title="First")], next=None),
        ]
        body = dict(peer="source")
        with patch("module.forum_topics.monotonic", return_value=0) as now:
            first = await self.tasks.dispatch("topics", body)
            now.return_value = 301
            self.assertEqual(await catalog(self.client).resolve(SRC, 2), "Second")
            with self.assertRaises(WebError):
                await self.tasks.dispatch("topics", dict(body, offset=first["offset"]))
            fresh = await self.tasks.dispatch("topics", body)
            self.assertNotEqual(first["offset"], fresh["offset"])
            second = await self.tasks.dispatch(
                "topics", dict(body, offset=fresh["offset"])
            )
            self.assertEqual(
                [t["id"] for t in fresh["topics"] + second["topics"]], [2, 1]
            )
            self.assertEqual(self.engine.forum_topics.await_count, 3)

    async def test_global_filters_never_claim_topic_folders(self):
        self.forum()
        self.engine.forum_topics.return_value = dict(
            topics=[dict(id=tid, title="Forest") for tid in (42, 18)], next=None
        )
        self.engine.content = [
            forum_row(101, 42),
            forum_row(102, 42, kind="audio"),
            forum_row(103, 42, kind=None, text="text"),
            forum_row(104, 18),
        ]
        self.app.media_types = ["video"]
        self.app.file_formats["video"] = ["avi"]
        self.app.enable_download_txt = False
        archive = dict(mode="name", order=["topic"])
        db = self.client.journal.db
        catalog(self.client).folder(SRC, 42, "Forest", "name", reserve=False)
        db.execute("""CREATE TRIGGER block_folder BEFORE INSERT ON forum_folders
                      BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        for mid in (101, 102, 103):
            job = await self.produce(msg=mid, archive=archive)
            await self.drain()
            self.assertEqual(job.snapshot()["results"]["filtered"], 1)
            self.assertEqual(job.state, "done")
            self.assertIsNone(job.snapshot()["error"])
            self.assertNotIn("retry", job.snapshot()["actions"])
        self.engine.download.assert_not_awaited()
        db.execute("DROP TRIGGER block_folder")
        job = await self.produce(msg=101, archive=archive)
        await self.drain()
        self.assertEqual(self.tasks.ledger.lookup(job.history, 101)["reason"], "format")
        self.assertEqual(db.execute("SELECT * FROM forum_folders").fetchall(), [])
        self.app.file_formats["video"] = ["all"]
        job = await self.produce(msg=104, archive=archive)
        await self.drain()
        self.assertEqual(self.tasks.ledger.lookup(job.history, 104)["path"], "Forest/104.mp4")

    def legacy_folder(self, topic, folder, mode="name"):
        # Existing journals can contain any title, even another topic's ID path.
        store = catalog(self.client)
        store.folder(SRC, 1, "General", "name", reserve=False)
        self.client.journal.db.execute(
            "INSERT INTO forum_folders VALUES(?,?,?,?,?,?)",
            (store.owner, SRC, topic, mode, folder, folder.casefold()),
        )

    async def test_stop_while_reserving_a_text_folder_skips_the_write(self):
        self.forum()
        self.engine.content = [forum_row(8, 42, kind=None, text="own")]
        self.app.enable_download_txt = True
        body = dict(kind="download", peer="source", key=uuid4().hex, range="channel",
                    confirm=True, archive=dict(mode="id", order=["topic"]))
        job = self.tasks.jobs[self.tasks._create(body)["id"]]
        while md.queue.empty():
            await asyncio.sleep(0)
        prepare = md.prepare_topic

        async def stop_on_reserve(*args, **kwargs):
            await prepare(*args, **kwargs)
            if kwargs.get("reserve"):
                self.tasks.control(dict(action="stop", id=job.id, version=job.snapshot()["version"]))

        with patch.object(md, "prepare_topic", stop_on_reserve):
            await self.drain()
        await job.runner
        self.assertEqual(job.state, "stopped")
        self.assertFalse(any(Path(self.app.save_path).rglob("*.txt")))
        self.assertEqual(sum(job.snapshot()["results"].values()), 0)

    async def test_folder_failure_stops_text_and_media_until_retry(self):
        self.forum()
        self.legacy_folder(5, "Topic_42")
        self.engine.content = [
            forum_row(101, 42, kind=None, text="text"),
            forum_row(102, 42),
        ]
        self.app.enable_download_txt = True
        archive = dict(mode="name", order=["topic"])
        db = self.client.journal.db
        db.execute("""CREATE TRIGGER block_folder BEFORE INSERT ON forum_folders
                      BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        failed = {}
        for mid in (101, 102):
            job = await self.produce(msg=mid, archive=archive)
            await self.drain()
            self.assertEqual(job.snapshot()["results"]["failed"], 1)
            failed[mid] = job.history
        self.assertFalse(any(p.is_file() for p in Path(self.app.save_path).rglob("*")))
        self.engine.download.assert_not_awaited()
        db.execute("DROP TRIGGER block_folder")
        for mid, history in failed.items():
            response = await self.tasks.dispatch(
                "history",
                dict(
                    action="retry",
                    history=history,
                    confirm=True,
                    ids=[mid],
                    key=uuid4().hex,
                ),
            )
            job = self.tasks.jobs[response["ids"][0]]
            await job.runner
            await self.drain()
            self.assertEqual(job.snapshot()["results"]["saved"], 1)
            file = self.tasks.ledger.lookup(job.history, mid)["path"]
            self.assertEqual(Path(file).parent, Path("风光摄影"))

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

    async def test_expired_topic_outside_prefetched_pages_is_refreshed_by_id(self):
        self.forum()
        cache = catalog(self.client)
        cache.names[SRC, 19] = (0, "Old name")
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="General")], next="next-page"),
            dict(topics=[dict(id=2, title="Other")], next="third-page"),
            dict(topics=[dict(id=19, title="New name")], next=None),
        ]
        self.assertEqual(await cache.resolve(SRC, 19), "New name")
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [19])
        self.assertEqual(await cache.resolve(SRC, 19), "New name")
        self.assertEqual(self.engine.forum_topics.await_count, 3)

    async def test_single_page_missing_a_topic_can_still_resolve_its_id(self):
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="General")], next=None),
            dict(topics=[dict(id=19, title="Just created")], next=None),
        ]
        cache = catalog(self.client)
        await cache.page(SRC)
        self.assertEqual(await cache.resolve(SRC, 19), "Just created")
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [19])

    async def test_resolve_many_topics_shares_paged_windows_with_picker(self):
        self.forum()

        async def window(chat, *, ids, query, cursor, limit):
            start = int(cursor or 0)
            stop = min(207, start + 64)
            return dict(
                topics=[
                    dict(id=i, title=f"Topic {i}")
                    for i in ids or range(start + 1, stop + 1)
                ],
                next=str(stop) if not ids and stop < 207 else None,
            )

        self.engine.forum_topics.side_effect = window
        cache = catalog(self.client)
        with patch("module.forum_topics.monotonic", return_value=1) as now:
            # Recheck after expiry and in a non-sequential order.
            for step in (1, 1, 83):
                self.engine.forum_topics.reset_mock()
                first = await cache.page(SRC)
                for n in range(207):
                    i = (n * step) % 207 + 1
                    self.assertEqual(await cache.resolve(SRC, i), f"Topic {i}")
                second = await cache.page(SRC, offset=first["offset"])
                self.assertEqual(second["topics"][0]["id"], 65)
                self.assertGreater(second["offset"], first["offset"])
                if step == 1:
                    self.assertEqual(self.engine.forum_topics.await_count, 4)
                else:
                    self.assertLessEqual(self.engine.forum_topics.await_count, 6)
                now.return_value += 301

    async def test_resolution_falls_back_to_topic_id_after_expired_sdk_cursor(self):
        self.forum()
        self.engine.forum_topics.side_effect = [
            dict(topics=[dict(id=1, title="General")], next="old"),
            ValueError("invalid_topic_cursor"),
            dict(topics=[dict(id=81, title="Found")], next=None),
        ]
        self.assertEqual(await catalog(self.client).resolve(SRC, 81), "Found")
        self.assertEqual(self.engine.forum_topics.await_args.kwargs["ids"], [81])

    async def test_read_only_journal_never_reserves_a_conflicting_topic_fallback(self):
        self.forum()
        self.legacy_folder(5, "Topic_42")
        cache = catalog(self.client)
        db = self.client.journal.db
        db.execute("PRAGMA query_only = ON")
        try:
            self.assertEqual(
                cache.folder(SRC, 42, "Books", "name", reserve=False), "Topic_42"
            )
            with self.assertRaisesRegex(ValueError, "topic_folder_unavailable"):
                cache.folder(SRC, 42, "Books", "name", reserve=True)
        finally:
            db.execute("PRAGMA query_only = OFF")
        self.assertEqual(cache.folder(SRC, 42, "Books", "name", reserve=True), "Books")

    async def test_topic_folders_disambiguate_across_modes_and_restart(self):
        self.forum()
        self.legacy_folder(5, "Topic_42")
        self.engine.content = [forum_row(101, 42)]
        job = await self.produce(msg=101, archive=dict(mode="id", order=["topic"]))
        await self.drain()
        item = self.tasks.ledger.lookup(job.history, 101)
        self.assertEqual(item["path"], "Topic_42 (42)/101.mp4")
        self.assertTrue((Path(self.app.save_path) / item["path"]).is_file())
        self.client.topic_catalog = None

        def assign(tid, title, mode):
            return catalog(self.client).folder(SRC, tid, title, mode, reserve=True)

        self.assertEqual(assign(5, "renamed", "name"), "Topic_42")
        self.assertEqual(assign(42, "", "id"), "Topic_42 (42)")
        # Earlier ID-only runs never recorded a mapping.
        self.assertEqual(assign(6, "topic_7", "name"), "topic_7 (6)")
        self.assertEqual(assign(7, "", "id"), "Topic_7")
        self.assertEqual(assign(7, "Topic_7", "name"), "Topic_7")
        self.assertEqual(assign(8, "forest (18)", "name"), "forest (18)")
        self.assertEqual(assign(18, "Forest", "both"), "Forest (18)_2")
        self.assertEqual(assign(19, "Books", "both"), "Books (19)")
        self.assertEqual(assign(20, "Books (19)", "name"), "Books (19) (20)")

    async def test_conflicting_legacy_records_cannot_mix_more_files(self):
        self.forum()
        self.legacy_folder(5, "Forest (42)")
        self.legacy_folder(42, "forest (42)", "both")
        cache = catalog(self.client)
        for tid, mode in [(5, "name"), (42, "both")]:
            with self.assertRaisesRegex(ValueError, "topic_folder_unavailable"):
                cache.folder(SRC, tid, "Renamed", mode, reserve=True)

    async def test_id_only_without_web_history_checks_mappings_without_title_rpc(self):
        from types import SimpleNamespace

        from module.forum_topics import prepare_topic
        from module.user_message import UserMessage

        self.forum()
        self.legacy_folder(5, "Topic_42")
        node = SimpleNamespace(archive=dict(mode="id", order=["topic"]))
        message = UserMessage(forum_row(101, 42))
        await prepare_topic(self.client, self.app, node, message, reserve=True)
        self.assertEqual(message.topic_folder, "Topic_42 (42)")
        self.engine.forum_topics.assert_not_awaited()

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

    def test_archive_defaults_match_valid_requests_without_rewriting_yaml(self):
        parts = ["chat_title", "media_type", "chat_title"]
        doc = settings(file_path_prefix=list(parts))
        self.assertEqual(_view(doc)["dir"], ["chat_title", "media_type"])
        self.assertEqual(doc["file_path_prefix"], parts)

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
