"""Exercise download and delivery windows against a durable, isolated journal."""

import json
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import media_downloader as md
from module import bot
from module.albums import AlbumScan
from module.scan_state import ScanState, Work
from module.user_message import UserMessage
from module.app import TaskNode
from module.web_listeners import WebListeners
from module.web_tasks import TaskRegistry
from tests.test_user_ipc import DST, OWNER, SRC, Error, IpcFixture, row


class SimulatedExit(BaseException):
    pass


class AlbumJournalTests(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connected()

    def sent(self):
        return [
            [m["message_id"] for m in c.args[3]]
            for c in self.engine.deliver.await_args_list
        ]

    async def scan(self):
        await md.download_all_chat(self.client)
        self.app.update_config()
        self.app.load_config()
        return self.app.chat_download_config["source"]

    async def test_crash_before_yaml_restores_only_admitted_retries(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        self.app.update_config()
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [a, row(11)]
        self.engine.album.side_effect = lambda *_: [a, b]
        with patch.object(self.app, "update_config", side_effect=SimulatedExit):
            with self.assertRaises(BaseExceptionGroup) as caught:
                await md.download_all_chat(self.client)
        self.assertIsInstance(caught.exception.exceptions[0], SimulatedExit)
        self.assertEqual(self.pending(), [8, 9])
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [row(11)]
        self.assertEqual((await self.scan()).ids_to_retry, [8])
        self.engine.content = [a, b, row(11)]
        await self.scan()
        self.assertCountEqual(self.sent(), [[8, 9], [11]])
        self.assertFalse(self.pending())

    async def test_crash_after_yaml_does_not_revive_delivered_members(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        first, last = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [first, row(11)]
        self.engine.album.side_effect = lambda *_: [first, last]
        await self.scan()
        self.engine.content.insert(1, last)
        with patch.object(ScanState, "exported", side_effect=[None, SimulatedExit]):
            with self.assertRaises(BaseExceptionGroup) as caught:
                await md.download_all_chat(self.client)
        self.assertIsInstance(caught.exception.exceptions[0], SimulatedExit)
        # Outcomes and the start were committed together, before the YAML files.
        self.assertFalse(self.pending())
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [first, last, row(11)]
        self.assertFalse((await self.scan()).ids_to_retry)
        self.assertFalse(self.sent())
        self.assertFalse(self.pending())

    async def test_listener_cursor_and_gap_removal_rollback_together(self) -> None:
        listeners = WebListeners(self.client)
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.source_id = SRC
        node.listener_mode = "copy"
        listeners.register(node, 7)
        node.listener_albums.observe([UserMessage(row(i, group_id="42")) for i in (8, 9)])
        listeners.db.execute("""CREATE TEMP TRIGGER fail_clear BEFORE DELETE ON scan_members
            BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            listeners.advance(node, 9)
        self.assertEqual(next(listeners.restore()).listener_cursor, 7)
        self.assertEqual(self.pending(), [8, 9])
        listeners.db.execute("DROP TRIGGER fail_clear")
        listeners.advance(node, 9)
        self.assertEqual(next(listeners.restore()).listener_cursor, 9)
        self.assertFalse(self.pending())

    async def test_failed_commit_keeps_in_memory_gap_until_the_next_poll(self) -> None:
        listeners, node = self.web_listener()
        db = listeners.db
        node.listener_albums.observe([UserMessage(row(i, group_id="42")) for i in (8, 9)])
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("CREATE TABLE parent_item(id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE child_item(id INTEGER REFERENCES parent_item(id) DEFERRABLE INITIALLY DEFERRED)")
        db.execute("""CREATE TEMP TRIGGER abort_commit AFTER DELETE ON scan_members
            BEGIN INSERT INTO child_item VALUES(1); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            listeners.advance(node, 9)
        db.execute("DROP TRIGGER abort_commit")
        self.engine.content = [row(10)]
        await listeners.poll(node, self.app)
        self.assertEqual(node.listener_cursor, 7)
        self.assertFalse(self.sent())
        self.assertEqual(self.pending(), [8, 9])

    async def test_failed_transfer_keeps_a_fallback_when_own_caption_is_temporary(self) -> None:
        self.rule(end_message_id=200, download_filter="caption == 'ok' && id == 10")
        source = row(8, group_id="42", text="ok")
        photo = row(10, group_id="42", text="")
        self.engine.content = [source, photo, row(11)]
        self.engine.album.side_effect = Error("no_album")
        self.assertEqual((await self.scan()).ids_to_retry, [10])

        self.engine.album.side_effect = self.engine.group
        self.engine.content = [dict(photo, text="ok", edit_date=4)] + [
            row(i, group_id=str(i + 500)) for i in range(20, 120)
        ]
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        with patch.object(self.engine, "download", side_effect=Error("network_error")):
            await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.app.update_config()
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.assertEqual(self.app.chat_download_config["source"].ids_to_retry, [10])

        self.engine.content = [dict(photo, edit_date=5)]
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        self.engine.content.insert(0, source)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual((message.id, message.download_caption), (10, "ok"))
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    async def test_fallback_source_outlives_a_newer_caption_and_cache_turnover(self) -> None:
        self.rule(last_read_message_id=15, end_message_id=200, download_filter="caption == 'ok' && id == 11")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9, 11])]})
        a, b, c = [row(i, group_id="42", text=text) for i, text in [(8, "ok"), (9, "no"), (11, "")]]
        self.engine.content = [c]
        self.engine.messages.side_effect = [[a, None, c], [None]]
        self.assertEqual((await self.scan()).ids_to_retry, [9, 11])
        self.engine.messages.side_effect = self.engine.lookup_ids
        self.engine.content = [b] + [row(i, group_id=str(500 + i)) for i in range(20, 120)]
        self.assertEqual((await self.scan()).ids_to_retry, [11])
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [dict(b, text="", edit_date=4), c]
        self.assertEqual((await self.scan()).ids_to_retry, [11])
        self.engine.content.insert(0, a)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual((message.id, message.download_caption), (11, "ok"))
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    async def test_newly_deferred_photo_keeps_its_later_caption_across_eviction(self) -> None:
        self.rule(end_message_id=150, download_filter="caption == 'ok' && id == 10")
        a, b = row(10, group_id="42", text=""), row(11, group_id="42", text="ok")
        self.engine.content = [a, b] + [row(i, group_id=str(500 + i)) for i in range(20, 120)]
        self.engine.album.side_effect = Error("no_album")
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        self.engine.album.side_effect = self.engine.group
        self.engine.content = [a]
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        self.engine.content.append(b)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual((message.id, message.download_caption), (10, "ok"))
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    async def test_old_caption_candidates_survive_newer_ids_and_split_retries(self) -> None:
        self.rule(last_read_message_id=50, end_message_id=180, download_filter="caption == 'ok' && id == 41")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=list(range(8, 42)))]})
        self.engine.content = [row(i, group_id=str(500 + i)) for i in range(50, 150)]
        await self.scan()
        a, b = row(39, group_id="42", text="ok"), row(41, group_id="42", text="")
        self.engine.content = [b]
        self.engine.messages.side_effect = [[None] * 31 + [a], [None, b], [None]]
        self.assertIn(41, (await self.scan()).ids_to_retry)
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [b]
        self.assertIn(41, (await self.scan()).ids_to_retry)
        self.engine.content.insert(0, a)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 41)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    async def test_retry_target_binds_a_later_provider_before_a_third_page_timeout(self) -> None:
        self.rule(last_read_message_id=73, end_message_id=73, download_filter="caption == 'ok' && id == 39")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=list(range(8, 73)))]})
        self.app.update_config()
        a, b = row(39, group_id="42", text=""), row(40, group_id="42", text="ok")
        self.engine.messages.side_effect = [[None] * 31 + [a], [b] + [None] * 31, TimeoutError()]
        await self.scan()
        db = self.client.journal.db
        self.assertEqual(
            list(db.execute("SELECT mid,captioned FROM scan_members WHERE album='42' ORDER BY mid")),
            [(39, 0), (40, 1)],
        )
        self.assertTrue(md.queue.empty())

    async def test_unverified_retry_page_never_reaches_the_observer(self) -> None:
        seen: list[list[UserMessage]] = []
        first = row(8, group_id="42")
        for invalid in (row(9, chat=DST), row(40), first):
            with self.subTest(invalid=invalid["id"]):
                self.engine.messages.side_effect = [[first, invalid] + [None] * 30]
                with self.assertRaisesRegex(ValueError, "wrong_peer|source_changed"):
                    await self.client.get_messages(SRC, range(8, 41), observe=seen.append)
                self.assertFalse(seen)

    async def test_timeout_after_first_sdk_page_preserves_legacy_album_members(self) -> None:
        self.rule(last_read_message_id=41, end_message_id=41, upload_telegram_chat_id=DST)
        ids = list(range(8, 41))
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=ids)]})
        self.app.update_config()
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.messages.side_effect = [[a, b] + [None] * 30, TimeoutError()]
        await self.scan()
        self.assertEqual(self.pending(), [8, 9])
        self.assertFalse(self.sent())
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [a]
        await self.scan()
        self.assertFalse(self.sent())
        self.engine.content.append(b)
        await self.scan()
        self.assertEqual(self.sent(), [[8, 9]])

    async def test_split_retry_persists_caption_before_the_other_half_times_out(self) -> None:
        self.rule(last_read_message_id=14, end_message_id=14, download_filter="caption == 'ok' && id == 10")
        ids = list(range(8, 14))
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=ids)]})
        self.app.update_config()
        a = row(8, group_id="42", text="ok")
        b = row(10, group_id="42", text="")
        self.engine.messages.side_effect = [
            Error("message_id_invalid"), [a, None, b], TimeoutError()
        ]
        await self.scan()
        self.assertTrue(md.queue.empty())
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [b]
        self.assertIn(10, (await self.scan()).ids_to_retry)
        self.engine.content.insert(0, a)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 10)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    def test_page_write_failure_rolls_back_every_row(self) -> None:
        book = ScanState(self.client, "config", ("source", SRC, DST), source=SRC, target=DST)
        self.client.journal.db.execute(
            """CREATE TEMP TRIGGER fail_second BEFORE INSERT ON scan_members
               WHEN NEW.mid = 10 BEGIN SELECT RAISE(ABORT,'write interrupted'); END"""
        )
        page = [UserMessage(row(i, group_id="A" if i < 10 else "B")) for i in (8, 9, 10)]
        with self.assertRaisesRegex(sqlite3.IntegrityError, "write interrupted"):
            book.observe(page, Work.READ)
        self.assertEqual(self.pending(), [])
        self.assertFalse(book.members)
        self.assertFalse(book.groups)

    async def test_retry_page_is_observed_before_its_first_standalone_delivery(self) -> None:
        self.rule(last_read_message_id=12, upload_telegram_chat_id=DST)
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9, 10])]})
        self.app.update_config()
        a, b = [row(i, group_id="42") for i in (9, 10)]
        self.engine.content = [row(8), a, b]
        with patch("module.user_delivery.select_batch", side_effect=SimulatedExit):
            with self.assertRaises(BaseExceptionGroup):
                await md.download_all_chat(self.client)
        self.assertEqual(self.pending(), [9, 10])
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [row(8), b]
        await self.scan()
        self.assertEqual(self.sent(), [[8]])
        self.engine.content.insert(1, a)
        await self.scan()
        self.assertEqual(self.sent(), [[8], [9, 10]])
        self.assertFalse(self.pending())

    async def test_edited_empty_caption_waits_for_the_new_preferred_source(self) -> None:
        self.rule(download_filter="caption == 'ok' && id == 11", limit=2)
        a = row(8, group_id="42", text="ok")
        b = row(9, group_id="42", text="no")
        c = row(11, group_id="42", text="")
        self.engine.content = [a, b, c]
        self.assertEqual((await self.scan()).last_read_message_id, 10)
        self.engine.content = [dict(b, text="", edit_date=4), c]
        self.assertEqual((await self.scan()).ids_to_retry, [11])
        self.engine.content.insert(0, a)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 11)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.assertTrue(md.queue.empty())

    async def test_page_error_before_first_group_is_complete(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        self.app.update_config()
        a, b = [row(i, group_id="42") for i in (8, 9)]

        async def interrupted(*args: object, **kwargs: object) -> AsyncIterator[dict]:
            kwargs["observe"]([a, b])
            yield a
            yield b
            raise TimeoutError

        self.engine.history = interrupted
        await self.scan()
        self.assertTrue(self.app.download_failed)
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [a, row(10)]
        await self.scan()
        self.assertEqual(self.sent(), [[10]])
        self.engine.content.insert(1, b)
        self.assertFalse((await self.scan()).ids_to_retry)
        self.assertEqual(self.sent(), [[10], [8, 9]])
        self.assertFalse(self.pending())

    async def test_listener_keeps_lookahead_while_previous_album_waits(self) -> None:
        listeners, node = self.web_listener()
        a, b = [row(i, group_id="42") for i in (8, 9)]
        c, d = [row(i, group_id="43") for i in (10, 11)]
        self.engine.content = [a, c, d, row(12)]
        self.engine.album.side_effect = lambda *_: [a, b]
        await listeners.poll(node, self.app)
        self.assertEqual(node.listener_cursor, 7)
        restored = next(listeners.restore())
        self.engine.content = [a, b, d, row(12)]
        self.engine.album.side_effect = self.engine.group
        await listeners.poll(restored, self.app)
        self.assertEqual(restored.listener_cursor, 9)
        self.assertEqual(self.sent(), [[8, 9]])
        self.engine.content.insert(2, c)
        await listeners.poll(restored, self.app)
        self.assertEqual(self.sent(), [[8, 9], [10, 11], [12]])
        self.assertFalse(self.pending())

    async def test_snapshot_timeout_keeps_history_members_until_recovery(self) -> None:
        listeners, node = self.web_listener()
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [a, b, row(10)]
        self.engine.album.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await listeners.poll(node, self.app)
        restored = next(listeners.restore())
        self.engine.content = [a, row(10)]
        self.engine.album.side_effect = self.engine.group
        await listeners.poll(restored, self.app)
        self.assertEqual(restored.listener_cursor, 7)
        self.assertFalse(self.sent())
        self.engine.content.insert(1, b)
        await listeners.poll(restored, self.app)
        self.assertEqual(self.sent(), [[8, 9], [10]])
        self.assertFalse(self.pending())

    async def test_new_start_excludes_unanchored_members_from_before_the_range(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [a, b, row(10)]
        self.engine.album.side_effect = TimeoutError
        self.assertFalse((await self.scan()).ids_to_retry)
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=9)
        self.engine.album.side_effect = self.engine.group
        await self.scan()
        self.assertEqual(self.sent(), [[9], [10]])
        self.assertFalse(self.pending())

    async def test_exit_during_album_rpc_preserves_the_history_before_sending(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        self.app.update_config()
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [a, b, row(10)]
        self.engine.album.side_effect = SimulatedExit
        with self.assertRaises(BaseExceptionGroup) as caught:
            await md.download_all_chat(self.client)
        self.assertIsInstance(caught.exception.exceptions[0], SimulatedExit)
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [a, row(10)]
        await self.scan()
        self.assertEqual(self.sent(), [[10]])
        self.engine.content.insert(1, b)
        await self.scan()
        self.assertEqual(self.sent(), [[10], [8, 9]])

    async def test_config_query_failure_remembers_the_original_fragment(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        a, b = [row(i, group_id="42") for i in (8, 9)]
        self.engine.content = [a, b, row(10)]
        self.engine.album.side_effect = TimeoutError
        await self.scan()
        self.assertEqual(self.pending(), [8, 9])
        self.engine.content = [a, row(10)]
        self.engine.album.side_effect = self.engine.group
        await self.scan()
        self.assertEqual(self.sent(), [[10]])
        self.engine.content.insert(1, b)
        await self.scan()
        self.assertEqual(self.sent(), [[10], [8, 9]])

    async def test_disappearing_read_does_not_hide_a_new_sibling(self):
        self.rule(upload_telegram_chat_id=DST, limit=2)
        a, b, c = [row(i, group_id="42") for i in (8, 9, 10)]
        self.engine.content = [a, b, c, row(11)]

        def lose_second(chat, mid):
            self.engine.content.remove(b)
            return [a, c]

        self.engine.album.side_effect = lose_second
        self.assertEqual((await self.scan()).ids_to_retry, [8, 9])
        self.assertEqual(self.sent(), [])
        self.engine.content = [a, b, row(11)]
        self.engine.album.side_effect = self.engine.group
        self.assertEqual((await self.scan()).ids_to_retry, [8, 9])
        self.assertEqual(self.sent(), [[11]])
        self.engine.content.insert(2, c)
        self.assertEqual((await self.scan()).ids_to_retry, [])
        await self.scan()
        self.assertEqual(self.sent(), [[11], [8, 9, 10]])

    async def test_incomplete_retry_still_learns_new_siblings(self):
        self.rule(upload_telegram_chat_id=DST)
        first, second, third = [row(i, group_id="42") for i in (8, 9, 10)]
        self.app.assign_app_data(
            {
                "chat": [
                    dict(
                        chat_id="source",
                        ids_to_retry=[8, 9],
                        retry_route=[SRC, DST],
                        retry_albums=[dict(group_id="42", ids=[8, 9])],
                    )
                ]
            }
        )
        self.engine.content = [first, row(11)]
        self.engine.album.side_effect = lambda *_: [first, third]
        self.assertEqual((await self.scan()).ids_to_retry, [8, 9])
        self.engine.content = [first, second, row(11)]
        self.engine.album.side_effect = self.engine.group
        self.assertEqual((await self.scan()).ids_to_retry, [8, 9])
        self.assertEqual(self.sent(), [[11]])
        self.engine.content.insert(2, third)
        self.assertFalse((await self.scan()).ids_to_retry)
        self.assertEqual(self.sent(), [[11], [8, 9, 10]])

    async def test_migrates_gaps_only_for_the_matching_route_and_settles_once(self):
        self.rule(upload_telegram_chat_id=DST)
        self.app.assign_app_data(
            {
                "chat": [
                    dict(
                        chat_id="source",
                        ids_to_retry=[8],
                        retry_route=[SRC, DST],
                        retry_albums=[dict(group_id="A", ids=[8])],
                        retry_album_gaps={"A": [10]},
                    )
                ]
            }
        )
        self.engine.content = [row(8, group_id="A"), row(11)]
        for _ in range(2):
            saved = await self.scan()
            self.assertEqual(saved.ids_to_retry, [8])
            self.assertFalse(saved.retry_album_gaps)
            self.assertEqual(self.pending(), [8, 10])
        self.engine.content.insert(1, row(10, group_id="A"))
        await self.scan()
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.sent(), [[11], [8, 10]])

    def pending(self) -> list[int]:
        return [
            mid
            for (mid,) in self.client.journal.db.execute(
                "SELECT mid FROM scan_members WHERE album<>'' AND work<>? ORDER BY mid", (Work.DONE,)
            )
        ]

    def test_caption_cache_has_limits_for_both_groups_and_chats(self):
        for chat in range(100):
            for group in range(100):
                self.app.set_caption_name(chat, str(group), "recent")
        self.assertLessEqual(len(self.app.caption_name_dict), 64)
        self.assertLessEqual(max(map(len, self.app.caption_name_dict.values())), 64)
        self.assertEqual(self.app.get_caption_name(99, "99"), "recent")

    async def test_leading_gap_uses_actual_scan_bounds_and_survives_reopen(self):
        self.rule(upload_telegram_chat_id=DST)
        before, first, last = [row(i, group_id="42") for i in (7, 8, 9)]
        self.engine.content = [last, row(10)]
        self.engine.album.side_effect = lambda *_: [before, first, last]
        saved = await self.scan()
        self.assertEqual(self.sent(), [[10]])
        self.assertEqual(saved.ids_to_retry, [9])
        self.assertEqual(saved.last_read_message_id, 11)
        self.assertNotIn(
            "retry_album_gaps", Path(self.app.app_data_file).read_text("utf-8")
        )
        await self.client.stop()
        await self.connected()
        self.engine.content = [last, row(11)]
        await self.scan()
        self.assertEqual(self.sent(), [[11]])
        self.engine.content = [before, first, last, row(11)]
        self.assertFalse((await self.scan()).ids_to_retry)
        self.assertEqual(self.sent(), [[11], [8, 9]])
        self.assertFalse(self.app.download_failed)

    async def test_removed_caption_anchor_defers_only_the_unresolved_download(self):
        rule = self.rule(download_filter="caption == 'ok'")
        first = row(8, group_id="42", text="no")
        last = row(10, group_id="42", text="")
        self.engine.content = [first, last, row(11, text="ok")]

        def lose_first(chat: int, mid: int) -> list[dict]:
            self.engine.content.remove(first)
            return [last]

        self.engine.album.side_effect = lose_first
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(rule.node.pending_retry_ids, {10})
        self.assertEqual(md.queue.qsize(), 1)
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 11)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()

    async def test_missing_caption_dependency_survives_a_second_empty_read(self) -> None:
        self.rule(download_filter="caption == 'ok' && id == 10")
        first = row(8, group_id="42", text="ok")
        last = row(10, group_id="42", text="")
        self.engine.content = [first, last, row(11)]

        def lose_first(chat: int, mid: int) -> list[dict]:
            self.engine.content.remove(first)
            return [last]

        self.engine.album.side_effect = lose_first
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        self.engine.content = [last, row(11)]
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        self.assertTrue(md.queue.empty())
        self.engine.content.insert(0, first)
        await md.download_all_chat(self.client)
        message, node = md.queue.get_nowait()
        self.assertEqual(message.id, 10)
        await md.consume_download(self.client, message, node)
        md.queue.task_done()
        self.app.update_config()
        self.app.load_config()
        self.assertEqual(self.app.chat_download_config["source"].ids_to_retry, [])
        self.assertTrue(md.queue.empty())

    async def test_caption_source_survives_page_limit_before_first_lookup(self) -> None:
        self.rule(download_filter="caption == 'ok' && id == 10", limit=1)
        first = row(8, group_id="42", text="ok")
        last = row(10, group_id="42", text="")
        self.engine.content = [first, last]
        self.assertEqual((await self.scan()).last_read_message_id, 9)
        self.engine.content = [last]
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        # Restoring the provider with edited text must rerun the filter.
        self.engine.content = [dict(first, text="changed", edit_date=3), last]
        self.assertEqual((await self.scan()).ids_to_retry, [])
        self.assertTrue(md.queue.empty())

    async def test_caption_snapshot_only_source_survives_a_page_break(self) -> None:
        self.rule(download_filter="caption == 'ok' && id == 10", limit=1)
        source = row(7, group_id="42", text="ok")
        first = row(8, group_id="42", text="")
        last = row(10, group_id="42", text="")
        self.engine.content = [source, first, last]
        saved = await self.scan()
        self.assertEqual(saved.last_read_message_id, 9)
        self.assertEqual(saved.ids_to_retry, [])
        self.assertTrue(md.queue.empty())
        # A sibling seen in the snapshot is still constrained after both
        # bounded caches turn over. It gains no admission to the download.
        node = TaskNode("source")
        node.source_id = SRC
        scan = AlbumScan(ScanState.open(self.client, node, saved, captions=True))
        for mid in range(30, 135):
            message = UserMessage(row(mid, group_id=str(1000 + mid)))
            scan.group(node, message)
            scan.sources.observe([message])
        self.assertEqual(len(scan._groups), 10)
        db = self.client.journal.db
        ordinary = db.execute(
            "SELECT count(*) FROM scan_members WHERE album <> '42'"
        ).fetchone()[0]
        self.assertEqual(ordinary, 100)
        self.assertEqual(
            list(db.execute("SELECT mid,work FROM scan_members WHERE album='42' ORDER BY mid")),
            [(7, Work.KNOWN), (10, Work.KNOWN)],
        )
        self.assertEqual(scan.sources.expected(UserMessage(last)), 7)
        self.engine.content = [last]
        self.assertEqual((await self.scan()).ids_to_retry, [10])
        self.assertTrue(md.queue.empty())
        self.engine.content = [dict(source, text=""), last]
        self.assertEqual((await self.scan()).ids_to_retry, [])
        self.assertTrue(md.queue.empty())

    async def check_retry_snapshot(self, fresh: str, stale: str, last: int) -> None:
        self.rule(last_read_message_id=last + 1, end_message_id=last + 2,
                  download_filter="caption == 'ok' && id == 8")
        ids = [8, 10] if last == 10 else list(range(8, last + 1))
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=ids)]})
        self.app.update_config()
        photo = row(8, group_id="42", text="")
        source = row(last, group_id="42", text=fresh, edit_date=4)
        self.engine.content = [photo, source]
        self.engine.album.side_effect = lambda *_: [photo, dict(source, text=stale, edit_date=2)]
        await self.scan()
        # The direct read is newer, so the first run can already decide.
        self.assertFalse(self.app.download_failed)
        db = self.client.journal.db
        self.assertEqual(
            list(db.execute("SELECT mid FROM scan_members WHERE captioned AND album='42'")), [(last,)]
        )
        self.assertEqual(md.queue.qsize(), int(fresh == "ok"))
        if fresh == "ok":
            message, node = md.queue.get_nowait()
            self.assertEqual((message.id, message.download_caption), (8, "ok"))
            await md.consume_download(self.client, message, node)
            md.queue.task_done()

    async def test_stale_snapshot_cannot_clear_a_later_retry_caption(self) -> None:
        await self.check_retry_snapshot("ok", "", 10)

    async def test_stale_snapshot_cannot_admit_a_file_before_the_last_retry_row(self) -> None:
        await self.check_retry_snapshot("no", "ok", 135)

    async def test_earlier_preview_tables_move_into_the_single_record(self) -> None:
        db = self.client.journal.db
        db.execute("""CREATE TABLE album_pending(route TEXT, album TEXT, mid INTEGER,
            scanned INTEGER, PRIMARY KEY(route,mid)) WITHOUT ROWID""")
        send = json.dumps([OWNER, "config", "source", SRC, DST], separators=(",", ":"))
        db.executemany("INSERT INTO album_pending VALUES(?,?,?,?)", [(send, "A", 8, 1), (send, "A", 9, 0)])
        for name in ("caption_targets", "caption_providers"):
            db.execute(f"CREATE TABLE {name}(route TEXT, topic INTEGER, album TEXT, mid INTEGER)")
        read = json.dumps([OWNER, "source", SRC, None])
        db.execute("INSERT INTO caption_targets VALUES(?,0,'42',10)", (read,))
        db.execute("INSERT INTO caption_providers VALUES(?,0,'42',8)", (read,))

        rule = self.rule(last_read_message_id=12, download_filter="caption == 'ok'")
        rule.ids_to_retry = [10]
        node = TaskNode("source")
        node.source_id = SRC
        state = ScanState.open(self.client, node, rule, captions=True)
        self.assertEqual(state.expected(UserMessage(row(10, group_id="42", text=""))), 8)
        self.assertEqual(state.members[10].work, Work.OWED)
        waiting = ScanState(self.client, "config", ("source", SRC, DST), source=SRC, target=DST)
        self.assertEqual({m.mid: m.work for m in waiting.members.values()}, {8: Work.READ, 9: Work.KNOWN})
        names = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue(names.isdisjoint({"album_pending", "caption_targets", "caption_providers"}))

    async def test_empty_album_caption_does_not_create_a_dependency(self) -> None:
        self.rule(download_filter="caption == 'ok'")
        self.engine.content = [row(8, group_id="42", text=""), row(9, group_id="42", text="")]
        self.assertEqual((await self.scan()).ids_to_retry, [])
        self.assertFalse(self.client.journal.db.execute("SELECT * FROM scan_members").fetchall())
        self.assertTrue(md.queue.empty())

    async def test_snapshot_outside_config_end_is_not_a_retry(self) -> None:
        self.rule(upload_telegram_chat_id=DST, end_message_id=8)
        self.engine.content = [row(8, group_id="42"), row(9, group_id="42")]
        self.assertEqual((await self.scan()).ids_to_retry, [])
        self.assertEqual(self.sent(), [[8]])
        self.assertEqual(self.pending(), [])

    async def test_truncated_read_preserves_the_new_sibling_on_restart(self) -> None:
        self.rule(upload_telegram_chat_id=DST)
        a, b, c = [row(i, group_id="A") for i in (8, 9, 10)]
        self.engine.content = [a, b, row(11)]
        self.engine.album.side_effect = lambda *_: [a, c]
        await self.scan()
        self.assertEqual(self.pending(), [8, 9, 10])
        self.engine.album.side_effect = self.engine.group
        await self.scan()
        self.assertEqual(self.sent(), [[11]])
        self.engine.content.insert(2, c)
        await self.scan()
        self.assertEqual(self.sent(), [[11], [8, 9, 10]])

    async def test_manual_range_rejects_known_holes_before_filtering(self) -> None:
        self.attach_bot()
        a, b, c = [row(i, group_id="42") for i in (8, 9, 10)]
        self.engine.content = [a, c, row(11)]
        self.engine.album.side_effect = lambda *_: [a, b, c]
        await bot.forward_messages(
            self.bot, self.command("/forward https://t.me/source https://t.me/target 8 11")
        )
        self.assertFalse(self.sent())
        self.assertIn("#9", self.bot.edit_message_text.await_args.args[2])

        self.engine.permissions = AsyncMock(return_value=dict(present=True, post=True))
        tasks = TaskRegistry(self.app, self.client, md.add_download_task, md.download_chat_task)
        self.addAsyncCleanup(tasks.close)
        spec = dict(kind="forward", peer="source", dest="target", msg=8,
                    end=11, confirm=True, mode="copy", key=uuid4().hex)
        result = await tasks.dispatch("create", spec)
        job = tasks.jobs[result["id"]]
        await job.runner
        self.assertEqual(job.state, "failure")
        self.assertEqual(job.snapshot()["error"], "album_incomplete")
        self.assertEqual(job.snapshot()["missingAlbumIds"], [9])
        self.assertFalse(job.node.pending_retry_ids)
        self.assertFalse(self.sent())

        # An explicitly narrower range doesn't require the other two members.
        await bot.forward_messages(
            self.bot, self.command("/forward https://t.me/source https://t.me/target 10 10")
        )
        self.assertEqual(self.sent(), [[10]])

    async def test_manual_range_checks_past_interleaved_rows_without_reordering(self) -> None:
        self.attach_bot()
        a, c = [row(i, group_id="42") for i in (8, 10)]
        self.engine.content = [a, row(9), row(11)]
        self.engine.album.side_effect = lambda *_: [a, c]
        command = "/forward https://t.me/source https://t.me/target 8 11"
        await bot.forward_messages(self.bot, self.command(command))
        self.assertFalse(self.sent())
        self.engine.content.insert(2, c)
        await bot.forward_messages(self.bot, self.command(command))
        self.assertEqual(self.sent(), [[8], [9], [10], [11]])

    def web_listener(self) -> tuple[WebListeners, TaskNode]:
        listeners = WebListeners(self.client)
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.source_id = SRC
        node.listener_mode = "copy"
        node.web_origin = "web"
        node.upload_user = self.client
        listeners.register(node, 7)
        self.engine.permissions = AsyncMock(return_value=dict(present=True, post=True))
        return listeners, node

    async def test_bot_tail_survives_a_temporarily_shorter_album(self) -> None:
        owner = self.attach_bot()
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        owner.listeners.register(node, 7)
        a, b = [row(i, group_id="A") for i in (8, 9)]
        self.engine.content = [a, b]
        with patch("module.albums.time.time", return_value=1670000005):
            await bot.check_new_messages(self.client, SRC, node)
        restored = next(owner.listeners.restore(owner))
        self.engine.content = [a, row(11)]
        await bot.check_new_messages(self.client, SRC, restored)
        self.assertEqual(restored.listener_cursor, 7)
        self.assertFalse(self.sent())
        self.engine.content.insert(1, b)
        await bot.check_new_messages(self.client, SRC, restored)
        self.assertEqual(self.sent(), [[8, 9], [11]])

    async def test_album_gap_can_recover_across_a_later_ordinary_message(self) -> None:
        listeners, node = self.web_listener()
        a, b = [row(i, group_id="A") for i in (8, 10)]
        self.engine.content = [a, row(11)]
        self.engine.album.side_effect = lambda *_: [a, b]
        await listeners.poll(node, self.app)
        self.assertEqual(node.listener_cursor, 7)
        self.engine.content = [a, row(9), row(11)]
        restored = next(listeners.restore())
        await listeners.poll(restored, self.app)
        self.assertEqual(restored.listener_cursor, 9)
        self.assertEqual(self.pending(), [10])
        self.engine.content.insert(2, b)
        await listeners.poll(restored, self.app)
        self.assertEqual(self.sent(), [[8], [9], [10], [11]])
        self.assertEqual(self.pending(), [])

    async def test_tail_wait_retains_all_observed_members(self) -> None:
        listeners, node = self.web_listener()
        a, b = [row(i, group_id="A") for i in (8, 9)]
        self.engine.content = [a, b]
        await listeners.poll(node, self.app)
        self.engine.content = [a, row(11)]
        restored = next(listeners.restore())
        await listeners.poll(restored, self.app)
        self.assertEqual(restored.listener_cursor, 7)
        self.assertEqual(self.sent(), [])
        self.engine.content.insert(1, b)
        await listeners.poll(restored, self.app)
        self.assertEqual(self.sent(), [[8, 9], [11]])

    async def test_listener_waits_for_a_known_hole_after_restart(self):
        listeners, node = self.web_listener()
        await self.check_listener(
            node, listeners, lambda n: listeners.poll(n, self.app)
        )

    async def test_bot_listener_waits_for_a_known_hole_after_restart(self):
        owner = self.attach_bot()
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.upload_user = self.client
        owner.listeners.register(node, 7)
        await self.check_listener(
            node,
            owner.listeners,
            lambda n: bot.check_new_messages(self.client, SRC, n),
            owner,
        )

    async def check_listener(self, node, listeners, poll, *args):
        first, middle, last = [row(i, group_id="42") for i in (8, 9, 10)]
        self.engine.content = [first, last, row(11)]
        self.engine.album.side_effect = lambda *_: [first, middle, last]
        await poll(node)
        self.assertNotIn([8, 10], self.sent())
        self.assertEqual(self.pending(), [8, 9, 10])
        restored = next(listeners.restore(*args))
        self.engine.content = [row(11)]
        await poll(restored)
        self.assertEqual(restored.listener_cursor, 7)
        self.engine.content = [first, last, row(11)]
        self.engine.album.side_effect = self.engine.group
        await poll(restored)
        self.assertNotIn([8, 10], self.sent())
        self.engine.content.insert(1, middle)
        await poll(restored)
        await poll(next(listeners.restore(*args)))
        self.assertCountEqual(self.sent(), [[8, 9, 10], [11]])
        self.assertEqual(restored.listener_cursor, 11)
        self.assertFalse(self.pending())
