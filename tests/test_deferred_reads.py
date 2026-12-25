"""Offline reads may disappear before a transfer. Sends must stay strict."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from ruamel.yaml import YAML

import media_downloader as md
from module import bot
from module.app import ChatDownloadConfig, TaskNode
from module.config_yaml import ConfigError
from module.web_listeners import WebListeners
from module.web_tasks import TaskRegistry
from module.web_transfers import WebTransfers
from tests.test_user_ipc import DISC, DST, OWNER, SRC, Error, IpcFixture, row


class DeferredReads(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()

    def sent(self):
        return [
            [member["message_id"] for member in call.args[3]]
            for call in self.engine.deliver.await_args_list
        ]

    def reload(self):
        self.app.update_config()
        self.app.load_config()
        return self.app.chat_download_config["source"]

    async def test_missing_album_caption_defers_before_filter_then_rechecks(self):
        rule = self.rule(download_filter="caption == 'allowed'")
        engine = self.engine
        engine.content = [
            row(8, group_id="42", text=""),
            row(9, group_id="42", text=""),
            row(10, text="allowed"),
        ]
        self.app.set_caption_name("source", "42", "allowed")
        engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(rule.node.pending_retry_ids, {8, 9})
        engine.album.assert_awaited_once()
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 10)
        self.assertTrue(md.queue.empty())
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(node.is_finish())
        restored = self.reload()
        self.assertEqual(restored.last_read_message_id, 11)
        self.assertEqual(restored.ids_to_retry, [8, 9])
        engine.content.insert(0, row(7, group_id="42", text="blocked"))
        engine.album.side_effect = engine.group
        await md.download_all_chat(self.client)
        self.assertTrue(md.queue.empty())
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.reload().ids_to_retry, [])
        engine.download.assert_awaited_once()

    async def test_manual_album_failure_has_a_final_result_and_no_config_retry(self):
        rule = self.rule()
        node = TaskNode("source")
        node.web_origin = "web"
        self.engine.content = [row(8, group_id="42", text=""), row(9)]
        self.engine.album.side_effect = Error("message_id_invalid")
        manual = ChatDownloadConfig()
        manual.download_filter = "caption == '' || caption == 'fixture'"
        await md.download_chat_task(self.client, manual, node)
        message, _ = md.queue.get_nowait()
        self.assertEqual(message.id, 9)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(node.is_finish())
        self.assertEqual((node.failed_download_task, node.success_download_task), (1, 1))
        self.assertEqual(rule.finish_task, 0)
        self.assertEqual(self.reload().ids_to_retry, [])

    async def test_upload_lost_mid_album_is_atomic_across_partial_retry(self):
        engine = self.engine
        rule = self.rule(upload_telegram_chat_id="target")
        first = row(8, "photo", group_id="42")
        second = row(9, group_id="42")
        engine.content = [first, second, row(10)]

        async def disappear(chat, mid, *args, **kwargs):
            if mid == 9:
                raise Error("no_message")
            return await engine.save(chat, mid, *args, **kwargs)

        engine.download.side_effect = disappear
        transfers = self.app.web_transfers = WebTransfers(
            1, md.consume_download, running=lambda: self.app.is_running
        )
        worker = asyncio.create_task(transfers.run())
        try:
            async with asyncio.timeout(5):
                await md.download_all_chat(self.client)
                await transfers.join()
        finally:
            transfers.close()
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            self.app.web_transfers = None
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [[10]])
        self.assertEqual(rule.node.pending_retry_ids, {8, 9})
        self.app.load_config()
        restored = self.app.chat_download_config["source"]
        self.assertEqual(restored.last_read_message_id, 11)
        self.assertEqual(restored.ids_to_retry, [8, 9])
        self.assertEqual(restored.retry_albums, {"42": (8, 9)})

        engine.download.side_effect = engine.save
        engine.content = [first, row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[10], [11]])
        self.assertEqual(restored.node.pending_retry_ids, {8, 9})
        self.assertEqual(self.reload().retry_albums, {"42": (8, 9)})
        engine.content = [first, second, row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[10], [11], [8, 9]])
        self.assertEqual(self.reload().ids_to_retry, [])
        self.assertNotIn("retry_albums", self.app.app_data["chat"][0])
        self.assertFalse(self.app.download_failed)

    async def test_deferred_album_cannot_be_replayed_to_a_different_chat(self):
        registry = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(registry.close)
        self.rule(upload_telegram_chat_id="target")
        self.engine.content = [row(8, group_id="42"), row(9, group_id="42"), row(10)]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[10]])
        self.engine.album.side_effect = self.engine.group
        yaml = YAML()
        config = Path(self.app.config_file)
        doc = yaml.load(config)
        entry = doc["chat"][0]
        entry.update(last_read_message_id=100, end_message_id=120)
        self.engine.lookup["target"] = DISC
        for source, changed, error in (
            (DISC, DST, "configured_peer_changed"),
            (SRC, "target", "configured_peer_changed"),
            (SRC, DISC, "retry_route_mismatch"),
            (SRC, None, "retry_route_mismatch"),
        ):
            with self.subTest(source=source, target=changed):
                self.engine.lookup["source"] = source
                entry["upload_telegram_chat_id"] = changed
                yaml.dump(doc, config)
                self.app.load_config()
                self.app.download_failed = False
                await md.download_all_chat(self.client)
                self.assertEqual(self.sent(), [[10]])
                self.assertTrue(md.queue.empty())
                self.assertTrue(self.app.download_failed)
                job = self.app.chat_download_config["source"].node.web_job
                snapshot = job.snapshot()
                self.assertEqual(snapshot["error"], error)
                self.assertEqual(snapshot["pendingRetry"], 2)
                if changed is None:
                    self.assertEqual(registry.ledger.get(job.history)["pendingRetry"], 2)
                saved = self.reload()
                self.assertEqual(saved.last_read_message_id, 100)
                self.assertEqual(saved.ids_to_retry, [8, 9])
                self.assertEqual(saved.retry_route, (SRC, DST))
        # A numeric peer equivalent to the former username is the same destination.
        entry["upload_telegram_chat_id"] = DST
        yaml.dump(doc, config)
        self.app.load_config()
        self.app.download_failed = False
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [[10], [8, 9]])
        self.assertEqual(self.reload().ids_to_retry, [])
        self.assertNotIn("retry_route", self.app.app_data["chat"][0])

    async def test_unbound_legacy_album_and_mismatched_source_stay_pending(self):
        for binding in ({}, {"retry_route": [DISC, DST]}):
            with self.subTest(binding=binding):
                self.rule(upload_telegram_chat_id=DST)
                entry = dict(chat_id="source", ids_to_retry=[4, 5], retry_albums=[[4, 5]], **binding)
                self.app.assign_app_data({"chat": [entry]})
                self.engine.content = [row(4, group_id="42"), row(5, group_id="42")]
                self.app.download_failed = False
                await md.download_all_chat(self.client)
                self.engine.deliver.assert_not_awaited()
                self.assertTrue(self.app.download_failed)
                self.app.update_config()
                self.assertEqual(self.app.app_data["chat"][0], entry)
                self.assertEqual(entry["ids_to_retry"], [4, 5])
                self.assertEqual(entry.get("retry_route"), binding.get("retry_route"))

    async def test_missing_non_anchor_is_confirmed_before_deferring_album(self):
        rule = self.rule(upload_telegram_chat_id=DST)
        first, second = row(8, group_id="42"), row(9, group_id="42")
        self.engine.content = [first, second, row(10)]

        def lose_second(chat, mid):
            self.engine.content.pop(1)
            return [first]

        self.engine.album.side_effect = lose_second
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [[10]])
        self.assertEqual(rule.node.pending_retry_ids, {8, 9})
        self.assertEqual(self.reload().retry_albums, {"42": (8, 9)})
        self.engine.album.side_effect = self.engine.group
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[10]])
        self.engine.content.insert(1, second)
        self.reload()
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[10], [8, 9]])

    async def test_partial_album_response_with_readable_members_is_not_a_miss(self):
        rule = self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [row(8, group_id="42"), row(9, group_id="42"), row(10)]
        self.engine.album.side_effect = lambda chat, mid: self.engine.content[:1]
        await md.download_all_chat(self.client)
        # Every member was read directly. The short lookup is not a conflict.
        self.assertFalse(self.app.download_failed)
        self.assertFalse(rule.node.pending_retry_ids)
        self.assertEqual(self.sent(), [[8, 9], [10]])

    async def test_album_error_is_not_a_valid_message_lookup_miss(self):
        rule = self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [row(8, group_id="42"), row(9, group_id="42"), row(10)]
        self.engine.album.side_effect = lambda chat, mid: self.engine.content[:1]
        self.engine.messages.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.engine.messages.assert_awaited_once_with(SRC, [9])
        self.assertTrue(self.app.download_failed)
        self.assertFalse(rule.node.pending_retry_ids)
        self.engine.deliver.assert_not_awaited()

    async def test_all_prior_album_members_missing_at_page_boundary(self):
        self.rule(upload_telegram_chat_id=DST, limit=2)
        album = [row(mid, group_id="42") for mid in (8, 9, 10)]
        self.engine.content = album + [row(11)]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().ids_to_retry, [8, 9])
        self.engine.album.side_effect = self.engine.group
        self.engine.content = [album[2], row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[11]])
        self.assertEqual(self.reload().ids_to_retry, [8, 9, 10])
        self.engine.content = album + [row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[11], [8, 9, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_readable_legacy_albums_do_not_block_one_another(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=10)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[4, 5, 8, 9], retry_route=[SRC, DST],
            retry_albums=[[4, 5], [8, 9]],
        )]})
        self.engine.content = [
            row(4, group_id="A"), row(5, group_id="A"),
            row(8, group_id="B"), row(9, group_id="B"), row(10),
        ]
        await md.download_all_chat(self.client)
        self.engine.messages.assert_awaited_once_with(SRC, [4, 5, 8, 9])
        self.assertEqual(self.sent(), [[4, 5], [8, 9], [10]])
        self.assertFalse(self.app.download_failed)
        self.assertFalse(self.reload().ids_to_retry)

    async def test_legacy_albums_after_cursor_rewind_do_not_block_each_other(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=4, limit=10)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[4, 5, 8, 9], retry_route=[SRC, DST],
            retry_albums=[[4, 5], [8, 9]],
        )]})
        self.engine.content = [row(i, group_id="A" if i < 8 else "B") for i in (4, 5, 8, 9)]
        await md.download_all_chat(self.client)
        # The history page already identifies both unnumbered groups.
        self.engine.messages.assert_not_awaited()
        self.assertEqual(self.sent(), [[4, 5], [8, 9]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_shutdown_stops_legacy_album_lookahead_between_pages(self):
        self.rule(upload_telegram_chat_id=DST, end_message_id=0)
        ids = list(range(10, 140))
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=ids, retry_route=[SRC, DST],
            retry_albums=[ids[i:i + 2] for i in range(0, len(ids), 2)],
        )]})
        self.engine.content = [row(8, group_id="A"), row(9)]

        def shutdown_after_page(peer, batch):
            if batch[-1] == ids[127]:
                self.app.is_running = False
            return self.engine.lookup_ids(peer, batch)

        self.engine.messages.side_effect = shutdown_after_page
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [])
        self.assertEqual(
            [mid for call in self.engine.messages.await_args_list for mid in call.args[1]], ids[:128]
        )

    async def test_legacy_missing_group_waits_before_claiming_a_new_member(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=10)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[8, 9], retry_route=[SRC, DST], retry_albums=[[8, 9]]
        )]})
        album = [row(mid, group_id="42") for mid in (8, 9, 10)]
        self.engine.content = [album[-1], row(11)]
        for _ in range(2):
            await md.download_all_chat(self.client)
            self.assertEqual(self.sent(), [[11]])
            self.assertEqual(self.reload().ids_to_retry, [8, 9, 10])
        self.engine.content = album + [row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[11], [8, 9, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_missing_legacy_group_inside_history_still_blocks_new_albums(self):
        self.rule(upload_telegram_chat_id=DST)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[8, 9], retry_route=[SRC, DST], retry_albums=[[8, 9]]
        )]})
        self.engine.content = [row(10, group_id="B"), row(11)]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[11]])
        self.assertEqual(self.reload().ids_to_retry, [8, 9, 10])

    async def test_legacy_and_known_retries_for_one_album_stay_together(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=10)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[4, 6, 8, 9], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="A", ids=[4]), [8, 9]],
        )]})
        self.engine.content = [row(4, group_id="A"), row(6), row(8, group_id="A")]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[6]])
        self.assertEqual(self.reload().retry_albums, {"A": (4, 8, 9)})
        self.engine.content.append(row(9, group_id="A"))
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[6], [4, 8, 9]])

    async def test_interleaved_albums_recover_once_after_restart(self):
        self.rule(upload_telegram_chat_id=DST)
        engine = self.engine
        engine.content = [
            row(i, group_id="42" if i % 2 == 0 else "44") for i in (8, 9, 10, 11)
        ] + [row(12)]
        engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        saved = self.reload()
        self.assertEqual(self.sent(), [[12]])
        self.assertEqual(saved.retry_albums, {"42": (8, 10), "44": (9, 11)})
        self.assertEqual(saved.last_read_message_id, 13)

        engine.album.side_effect = engine.group
        for _ in range(2):
            await md.download_all_chat(self.client)
            saved = self.reload()
            self.assertEqual(self.sent(), [[12], [8, 10], [9, 11]])
            self.assertFalse(saved.ids_to_retry)
            self.assertFalse(saved.retry_albums)
            self.assertFalse(self.app.download_failed)

    async def test_interleaved_history_settles_each_read_once(self):
        rule = self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [
            row(8, group_id="A"), row(9, group_id="B"),
            row(10, group_id="A"), row(11, group_id="B"), row(12),
        ]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[8, 10], [9, 11], [12]])
        self.assertEqual(rule.finish_task, 5)
        self.assertFalse(rule.node.pending_retry_ids)
        self.assertFalse(self.reload().ids_to_retry)

    async def test_checkpoint_only_covers_scanned_rows_before_independent_send(self):
        self.rule(upload_telegram_chat_id=DST, limit=2)
        self.engine.content = [
            row(8, group_id="A"), row(9), row(10, group_id="A"), row(11, group_id="A"),
        ]
        self.engine.deliver.side_effect = Error("send_unknown")
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.sent(), [[9]])
        self.app.load_config()
        saved = self.app.chat_download_config["source"]
        # Message 9 waits for a person to check its send. It is not a retry.
        self.assertEqual(saved.last_read_message_id, 10)
        self.assertEqual(saved.ids_to_retry, [8])
        self.assertEqual(saved.retry_albums, {"A": (8,)})
        self.assertEqual(saved.retry_route, (SRC, DST))

    async def test_stop_during_album_gap_lookup_does_not_checkpoint(self):
        rule = self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [row(8, group_id="A"), row(9), row(10, group_id="A")]

        async def stop_on_lookup(chat, mid):
            rule.node.stop_transmission()
            return self.engine.group(chat, mid)

        self.engine.album.side_effect = stop_on_lookup
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [])
        self.assertFalse(rule.node.pending_retry_ids)
        self.assertFalse(rule.finish_task)
        self.assertFalse(self.reload().ids_to_retry)

    async def test_snapshot_gap_is_not_an_admission_and_survives_paging(self):
        self.rule(upload_telegram_chat_id=DST, limit=2)
        first, last = row(8, group_id="A"), row(10, group_id="A")
        self.engine.content = [first, row(9), last, row(11)]
        await md.download_all_chat(self.client)
        saved = self.reload()
        self.assertEqual(saved.ids_to_retry, [8])
        self.assertEqual(self.sent(), [[9]])
        self.engine.messages.assert_not_awaited()

        # The next page and the album API both temporarily lose member 10.
        self.engine.content = [first, row(9), row(11)]
        await md.download_all_chat(self.client)
        saved = self.reload()
        self.assertEqual(self.sent(), [[9], [11]])
        self.assertEqual(saved.last_read_message_id, 12)
        self.assertEqual(saved.ids_to_retry, [8])

        self.engine.content.insert(2, last)
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9], [11], [8, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_snapshot_only_member_missed_by_history_does_not_split_delivery(self):
        self.rule(upload_telegram_chat_id=DST)
        first, last = row(8, group_id="A"), row(10, group_id="A")
        self.engine.content = [first, row(9), row(11)]
        self.engine.album.side_effect = lambda *_: [first, last]
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().ids_to_retry, [8])
        self.assertEqual(self.sent(), [[9], [11]])
        self.engine.messages.assert_not_awaited()
        self.engine.content.insert(2, last)
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9], [11], [8, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_shorter_end_keeps_plain_retry_album_together(self):
        await self.check_shorter_end({})

    async def test_shorter_end_keeps_outside_retries_and_does_not_split_an_album(self):
        await self.check_shorter_end(dict(
            retry_route=[SRC, DST], retry_albums=[dict(group_id="A", ids=[8, 10])]
        ))

    async def check_shorter_end(self, context):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=13, end_message_id=9)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[8, 9, 10, 11], **context,
        )]})
        self.engine.content = [row(8, group_id="A"), row(9), row(10, group_id="A"), row(11)]
        await md.download_all_chat(self.client)
        self.engine.messages.assert_awaited_once_with(SRC, [8, 9])
        self.assertEqual(self.sent(), [[9]])
        saved = self.reload()
        self.assertEqual(saved.ids_to_retry, [8, 10, 11])
        self.assertEqual(saved.retry_albums, {"A": (8, 10)})
        saved.end_message_id = 12
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9], [8, 10], [11]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_plain_retry_with_missing_first_or_middle_member_stays_atomic(self):
        self.engine.content = [row(i, group_id="A") for i in (7, 8, 9, 10, 11)] + [row(12)]
        for missing in (8, 9):
            with self.subTest(missing=missing):
                self.rule(upload_telegram_chat_id=DST, last_read_message_id=12)
                self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9, 10])]})
                self.engine.deliver.reset_mock()
                self.engine.messages.side_effect = lambda peer, ids: [
                    None if m["id"] == missing else m for m in self.engine.lookup_ids(peer, ids)
                ]
                await md.download_all_chat(self.client)
                self.assertEqual(self.sent(), [[12]])
                saved = self.reload()
                self.assertEqual(saved.ids_to_retry, [8, 9, 10])
                self.assertEqual(saved.retry_albums, {"A": (8, 9, 10)})
                self.engine.messages.side_effect = self.engine.lookup_ids
                # Even the album snapshot may lose this member on the next run.
                removed = self.engine.content.pop(missing - 7)
                await md.download_all_chat(self.client)
                self.assertEqual(self.sent(), [[12]])
                self.assertEqual(self.reload().retry_albums, {"A": (8, 9, 10)})
                self.engine.content.insert(missing - 7, removed)
                await md.download_all_chat(self.client)
                self.assertEqual(self.sent(), [[12], [8, 9, 10]])
                self.assertFalse(self.reload().ids_to_retry)

    async def test_incomplete_album_does_not_block_interleaved_retry_or_history(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=12)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[8, 9, 10, 11], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="A", ids=[8, 10]), dict(group_id="B", ids=[9, 11])],
        )]})
        self.engine.content = [
            row(9, group_id="B"), row(10, group_id="A"), row(11, group_id="B"), row(12),
        ]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9, 11], [12]])
        self.assertEqual(self.reload().retry_albums, {"A": (8, 10)})
        self.engine.content.insert(0, row(8, group_id="A"))
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9, 11], [12], [8, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_album_spans_retry_pages_and_limited_history(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=130, end_message_id=132, limit=2)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=list(range(1, 130)), retry_route=[SRC, DST],
            retry_albums=[dict(group_id="A", ids=[1, 129])],
        )]})
        self.engine.content = [
            row(1, group_id="A"), row(128), row(129, group_id="A"),
            row(130), row(131, group_id="A"), row(132), row(133, group_id="A"),
        ]
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[128], [130], [1, 129, 131]])
        saved = self.reload()
        self.assertEqual(saved.ids_to_retry, list(range(2, 128)))
        self.assertEqual(saved.last_read_message_id, 132)
        self.assertFalse(self.app.download_failed)

    async def test_distinct_deferred_albums_keep_their_own_identity(self):
        self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [row(8, group_id="A"), row(9), row(10, group_id="B")]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9]])
        self.assertEqual(self.reload().retry_albums, {"A": (8,), "B": (10,)})
        self.engine.content = [row(8, group_id="B"), row(10, group_id="B")]
        self.engine.album.side_effect = self.engine.group
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.sent(), [[9]])
        self.assertEqual(self.reload().ids_to_retry, [8, 10])

    async def test_mixed_missing_and_readable_members_keep_the_whole_group(self):
        self.rule(upload_telegram_chat_id=DST)
        album = [row(mid, group_id="42") for mid in (8, 9, 10)]
        self.engine.content = album + [row(11)]
        self.engine.album.side_effect = lambda chat, mid: album[:1]
        self.engine.messages.side_effect = lambda chat, ids: [None, album[2]]
        await md.download_all_chat(self.client)
        self.engine.messages.assert_awaited_once_with(SRC, [9, 10])
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [[11]])
        self.assertEqual(self.reload().ids_to_retry, [8, 9, 10])

    async def test_retry_and_limited_scan_rejoin_one_album(self):
        self.rule(upload_telegram_chat_id=DST, limit=1)
        self.engine.content = [row(8, group_id="42"), row(9, group_id="42"), row(10)]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().ids_to_retry, [8])
        self.engine.album.side_effect = self.engine.group
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[8, 9]])
        self.assertEqual(self.reload().last_read_message_id, 10)
        self.assertFalse(self.app.download_failed)

    async def test_retry_waits_for_in_range_album_tail_across_three_scans(self):
        self.rule(upload_telegram_chat_id=DST, limit=1, end_message_id=10)
        self.engine.content = [row(mid, group_id="42") for mid in (8, 9, 10, 11)]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().ids_to_retry, [8])
        self.engine.album.side_effect = self.engine.group
        await md.download_all_chat(self.client)
        self.engine.download.assert_not_awaited()
        self.engine.deliver.assert_not_awaited()
        saved = self.reload()
        self.assertEqual(saved.last_read_message_id, 10)
        self.assertEqual(saved.ids_to_retry, [8, 9])
        self.assertEqual(saved.retry_albums, {"42": (8, 9)})
        self.assertEqual(saved.retry_route, (SRC, DST))
        await md.download_all_chat(self.client)
        self.assertEqual(self.engine.cursors, [(SRC, mid, 10, True, 1) for mid in (8, 9, 10)])
        self.assertEqual([c.args[1] for c in self.engine.download.await_args_list], [8, 9, 10])
        self.assertEqual(self.sent(), [[8, 9, 10]])
        self.assertFalse(self.app.download_failed)
        self.assertFalse(self.reload().ids_to_retry)

    async def check_plain_retry_album(self, **binding):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=9, limit=1)
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8], **binding)]})
        self.engine.content = [row(i, group_id="A") for i in (8, 9, 10)]
        await md.download_all_chat(self.client)
        self.engine.deliver.assert_not_awaited()
        self.engine.download.assert_not_awaited()
        saved = self.reload()
        self.assertEqual(saved.last_read_message_id, 10)
        self.assertEqual(saved.retry_route, (SRC, DST))
        self.assertEqual(saved.retry_albums, {"A": (8, 9)})
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[8, 9, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_plain_retry_ids_wait_for_the_album_tail(self):
        await self.check_plain_retry_album(retry_route=[SRC, DST])

    async def test_unbound_plain_retry_ids_wait_for_the_album_tail(self):
        await self.check_plain_retry_album()

    async def test_retry_waits_across_intervening_messages_at_limit(self):
        self.rule(upload_telegram_chat_id=DST, limit=2)
        self.engine.content = [row(8, group_id="42"), row(9), row(10), row(11), row(12, group_id="42")]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().ids_to_retry, [8])
        self.engine.album.side_effect = self.engine.group
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9], [10], [11]])
        self.assertEqual(self.reload().last_read_message_id, 12)
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9], [10], [11], [8, 12]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_new_member_of_partial_retry_waits_for_whole_album(self):
        self.rule(upload_telegram_chat_id=DST)
        album = [row(mid, group_id="42") for mid in (8, 9, 10)]
        self.engine.content = album[:2]
        self.engine.album.side_effect = Error("no_album")
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().retry_albums, {"42": (8, 9)})
        self.engine.album.side_effect = self.engine.group
        self.engine.content = album[1:]
        await md.download_all_chat(self.client)
        self.assertEqual(self.reload().retry_albums, {"42": (8, 9, 10)})
        self.engine.content = album[2:]
        await md.download_all_chat(self.client)
        self.engine.deliver.assert_not_awaited()
        self.assertEqual(self.reload().ids_to_retry, [8, 9, 10])
        self.engine.content = album
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[8, 9, 10]])
        self.assertFalse(self.reload().ids_to_retry)

    async def test_upload_missing_album_and_missing_old_retry_keep_new_messages(self):
        rule = self.rule(upload_telegram_chat_id="target")
        rule.ids_to_retry = [4, 5]
        self.engine.content = [
            row(4),
            row(8, group_id="42"),
            row(9, group_id="42"),
            row(10),
        ]
        self.engine.album.side_effect = Error("message_ids_empty")
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(self.sent(), [[4], [10]])
        self.assertEqual(rule.node.pending_retry_ids, {5, 8, 9})
        self.assertEqual(self.reload().ids_to_retry, [5, 8, 9])

    async def test_single_upload_retry_applies_filter_and_never_resends_success(self):
        rule = self.rule(upload_telegram_chat_id="target", download_filter="caption == 'allowed'")
        engine = self.engine
        engine.content = [row(8, text="allowed"), row(9, text="allowed")]

        async def disappear(chat, mid, *args, **kwargs):
            if mid == 8:
                raise Error("message_id_invalid")
            return await engine.save(chat, mid, *args, **kwargs)

        engine.download.side_effect = disappear
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9]])
        self.assertEqual(rule.node.pending_retry_ids, {8})
        self.assertEqual(self.reload().ids_to_retry, [8])
        self.assertNotIn("retry_albums", self.app.app_data["chat"][0])
        self.assertEqual(self.app.app_data["chat"][0]["retry_route"], [SRC, DST])
        engine.content[0]["text"] = "blocked"
        engine.download.side_effect = engine.save
        await md.download_all_chat(self.client)
        self.assertEqual(self.sent(), [[9]])
        self.assertEqual(self.reload().ids_to_retry, [])
        self.assertFalse(self.app.download_failed)

    async def test_topic_lookup_error_is_not_a_media_read_miss(self):
        rule = self.rule(upload_telegram_chat_id="target")
        self.engine.content = [row(8), row(9)]
        with patch.object(md, "prepare_topic", side_effect=Error("message_id_invalid")):
            await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(rule.finish_task, 0)
        self.assertFalse(rule.node.pending_retry_ids)
        self.engine.download.assert_not_awaited()
        self.engine.deliver.assert_not_awaited()

    async def test_non_missing_reads_and_all_send_errors_still_abort(self):
        engine = self.engine
        for operation, error in (
            ("album", Error("channel_private")),
            ("album", ValueError("no_album")),
            ("download", Error("network")),
            ("download", Error("rpc_bad_request")),
            ("download", Error("no_album")),
            ("download", ValueError("no_message")),
            ("deliver", Error("message_id_invalid")),
        ):
            with self.subTest(operation=operation, error=error):
                self.app.download_failed = False
                rule = self.rule(upload_telegram_chat_id="target")
                engine.content = [row(8, group_id="42", text=""), row(9)]
                engine.deliver.reset_mock()
                engine.download.reset_mock()
                engine.album.side_effect = engine.group
                engine.download.side_effect = engine.save
                engine.deliver.side_effect = None
                getattr(engine, operation).side_effect = error
                await md.download_all_chat(self.client)
                self.assertTrue(self.app.download_failed)
                self.assertFalse(rule.node.pending_retry_ids)
                self.assertEqual(rule.finish_task, 0)
                self.assertNotIn(9, [call.args[1] for call in engine.download.await_args_list])
                self.assertEqual(engine.deliver.await_count, int(operation == "deliver"))

    async def test_two_unknown_sends_in_a_row_stop_before_a_third(self):
        self.rule(upload_telegram_chat_id=DST)
        self.engine.content = [row(8), row(9), row(10)]
        self.engine.deliver.side_effect = Error("send_unknown")
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.sent(), [[8], [9]])
        saved = self.reload()
        self.assertEqual((saved.last_read_message_id, saved.ids_to_retry), (10, []))

    def test_invalid_pending_album_data_does_not_expand_retry_scope(self):
        self.rule()
        for route in ([SRC], [SRC, SRC], [SRC, True], [0, DST], False):
            with self.subTest(route=route), self.assertRaises(ConfigError):
                self.app.assign_app_data(
                    {"chat": [dict(chat_id="source", ids_to_retry=[4], retry_route=route)]}
                )
        for groups in (
            [[4]], [[4, 4]], [[4, 5], [5, 6]], [[5, 4]], True,
            [{"group_id": "", "ids": [4]}],
            [{"group_id": "A", "ids": [4]}, {"group_id": "A", "ids": [5]}],
        ):
            with self.subTest(groups=groups), self.assertRaises(ConfigError):
                self.app.assign_app_data(
                    {"chat": [dict(chat_id="source", ids_to_retry=[4, 5, 6], retry_albums=groups)]}
                )

        # A user may shorten the ID list alone. Leftover hints add nothing to it.
        for groups in ([[4, 7]], [{"group_id": "A", "ids": [7]}]):
            self.app.assign_app_data(
                {"chat": [dict(chat_id="source", ids_to_retry=[4], retry_albums=groups)]}
            )
            rule = self.app.chat_download_config["source"]
            self.assertNotIn(7, {mid for ids in rule.retry_albums.values() for mid in ids})
            self.assertNotIn(7, rule.ids_to_retry)

        for gaps in (False, {"A": [4]}, {"A": [2]}, {"B": [5]}, {"A": [5, 5]}, {"A": [True]}):
            with self.subTest(gaps=gaps), self.assertRaises(ConfigError):
                self.app.assign_app_data({"chat": [dict(
                    chat_id="source", ids_to_retry=[4], retry_route=[SRC, DST],
                    retry_albums=[dict(group_id="A", ids=[4])], retry_album_gaps=gaps,
                )]})

    async def test_album_gap_requires_the_pinned_group_on_a_later_read(self):
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=12)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[8], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="A", ids=[8])], retry_album_gaps={"A": [10]},
        )]})
        self.engine.content = [row(8, group_id="A"), row(10, group_id="B")]
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.reload().ids_to_retry, [8])

    async def test_bot_listener_stops_at_maximum_after_restart(self):
        end = 2**31 - 1
        b = self.attach_bot()
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        b.listeners.register(node, end - 1)
        self.engine.content = [row(end)]
        self.assertEqual(await bot.check_new_messages(self.client, SRC, node), end)
        restored = next(b.listeners.restore(b))
        self.assertEqual(await bot.check_new_messages(self.client, SRC, restored), end)
        self.assertEqual(self.engine.cursors, [(SRC, end, 0, True, 0)])
        self.assertEqual(self.sent(), [[end]])

    async def test_web_listener_stops_at_maximum_after_restart(self):
        end = 2**31 - 1
        listeners = WebListeners(self.client)
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.source_id = SRC
        node.listener_mode = "copy"
        node.upload_user = self.client
        listeners.register(node, end - 1)
        self.engine.permissions = AsyncMock(return_value=dict(present=True, post=True))
        self.engine.content = [row(end)]
        await listeners.poll(node, self.app)
        restored = next(listeners.restore())
        await listeners.poll(restored, self.app)
        self.assertEqual(restored.listener_cursor, end)
        self.assertFalse(restored.listener_blocked)
        self.assertEqual(self.engine.cursors, [(SRC, end, 0, True, 0)])
        self.assertEqual(self.sent(), [[end]])
