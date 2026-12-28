"""Nothing is missed, nothing goes to a wrong target, and nothing is repeated forever."""

import ast
import asyncio
import shutil
import sqlite3
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from tmd_grammers import UserError

import media_downloader as md
from module import bot
from module.app import TaskNode
from module.config_yaml import config_yaml
from module.pipeline import Scan
from module.progress import MAX_SENDS, Pending, Progress, configured_progress
from module.user_delivery import member
from module.user_message import UserMessage
from module.web_listeners import WebListeners
from module.web_tasks import TaskRegistry
from tests.scan_world import DST, ROUTES, SRC, Killed, ScanWorld, photo, row, settings, single


def on(*names, rows=(), **options):
    """Run the test once for each kind of task, with everything else empty."""
    def wrap(test):
        async def run(self):
            for name in names or ROUTES:
                with self.subTest(route=name):
                    await self.client.stop()
                    await self.asyncSetUp()
                    self.world.rows = list(rows)
                    route = ROUTES[name](self, **options)
                    await route.begin()
                    await test(self, route)

        run.__doc__ = test.__doc__
        return run

    return wrap


SAVED = ("upload", "web", "bot")
FILTERED = ("download", "upload", "bot", "manual")


async def finish(route, turns=6):
    """Repeat until nothing is left. A manual task has a single turn."""
    for _ in range(turns if route.persistent else 1):
        await route.turn()


class SharedRules(ScanWorld):
    """Each rule holds for every entry point."""

    @on(rows=[single(8), photo(9), single(10), photo(11), single(12), photo(13, group="200"), photo(14, group="200")])
    async def test_every_message_once_and_albums_together(self, route):
        await finish(route)
        self.assertCountEqual(route.got(), range(8, 15))
        self.assertEqual(self.pending(), [])
        if self.world.sent:
            self.assertIn([9, 11], self.world.sent)
            self.assertIn([13, 14], self.world.sent)
            self.assertEqual(self.world.targets, {DST})

    @on(*FILTERED, rows=[photo(8), photo(9, "allow"), single(10)], download_filter="caption == 'allow'")
    async def test_short_album_answer_does_not_hide_rows_of_the_same_page(self, route):
        rows = self.world.rows
        self.world.album = lambda mid: [rows[0]] if mid == 8 else None
        await finish(route)
        self.assertCountEqual(route.got(), [8, 9])

    @on(*FILTERED, rows=[single(i, "x") for i in range(8, 38)] + [photo(38), photo(39), photo(40, "allow"), single(41)], download_filter="caption == 'allow'")
    async def test_album_across_a_page_boundary(self, route):
        self.world.fail_page = 2
        try:
            await route.turn()
        except TimeoutError:
            pass
        await finish(route)
        self.assertCountEqual(route.got(), [38, 39, 40])

    @on("download", *SAVED, rows=[photo(8), photo(9), single(10), single(11)])
    async def test_message_read_once_is_never_forgotten(self, route):
        """It vanishes right after the first read, and the program restarts."""
        def die(ids):
            raise Killed

        self.world.before = die
        with self.assertRaises(Killed):
            await finish(route)
        self.world.before = lambda ids: None
        await route.restart()
        self.world.hide(9, 11)
        await finish(route)
        await route.restart()
        self.world.show()
        await finish(route)
        self.assertEqual(set(route.got()), {8, 9, 10, 11})
        self.assertEqual(self.pending(), [])

    @on(*SAVED, rows=[photo(8), photo(9), single(10)])
    async def test_member_shown_only_by_the_album_lookup_is_sent_with_it(self, route):
        """Only the album lookup ever showed member 9."""
        rows = self.world.rows
        self.world.hide(9)
        self.world.album = lambda mid: [m for m in rows if m["id"] != 10]
        self.world.by_id = self.world.rows
        await finish(route, turns=1)
        self.assertCountEqual(self.world.sent, [[8, 9], [10]])

    @on(*SAVED, rows=[photo(8), photo(9), single(10), single(11)])
    async def test_unreadable_member_stops_holding_the_album_and_follows_later(self, route):
        # Read once, then unreadable while everything else still is.
        self.world.album = lambda mid: Killed()
        with self.assertRaises(Killed):
            await finish(route)
        self.world.album = None
        await route.restart()
        self.world.hide(9)
        await finish(route)
        self.assertCountEqual(self.world.sent, [[8], [10], [11]])
        self.assertEqual(self.pending(), [9])
        self.world.show()
        await finish(route)
        self.assertEqual(self.world.sent[-1], [9])
        self.assertEqual(self.pending(), [])

    @on(rows=[photo(8), photo(9), single(10), single(11)], skip_message_ids=[9, 10])
    async def test_given_up_messages_are_never_touched(self, route):
        await finish(route)
        self.assertCountEqual(route.got(), [8, 11])
        self.assertEqual(self.pending(), [])

    @on(*SAVED, rows=[photo(8, "sponsor"), photo(9), single(10)])
    async def test_advertisement_rejects_the_whole_album(self, route):
        self.world.album = lambda mid: Killed()
        with self.assertRaises(Killed):
            await finish(route)
        self.world.album = None
        await route.restart()
        self.app.filter_advertisement_list = ["sponsor"]
        # Only the caption is unreadable now. It was saved with the page.
        self.world.hide(8)
        await finish(route)
        self.assertEqual(self.world.sent, [[10]])

    @on(*SAVED, "manual", rows=[single(8), photo(9), photo(10), single(11)])
    async def test_failures_do_not_block_later_messages(self, route):
        def refuse(ids):
            if 9 in ids:
                raise UserError("caption_too_long")

        self.world.before = refuse
        await finish(route, turns=2)
        self.assertCountEqual(self.world.sent, [[8], [10], [11]])


    @on("web", "bot", rows=[single(8), photo(9), photo(10)])
    async def test_newest_album_waits_one_round_for_more_members(self, route):
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        self.world.rows.append(photo(11))
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9, 10, 11]])
        self.assertEqual(self.pending(), [])

    @on(*FILTERED, rows=[photo(8, "allow", unsupported=True), photo(9), single(10, "allow")],
        download_filter="caption == 'allow'")
    async def test_unusable_member_does_not_lend_its_caption(self, route):
        await finish(route)
        self.assertEqual(route.got(), [10])


class AtomicAttempts(ScanWorld):
    @on("web", "bot", rows=[single(8), single(9)])
    async def test_cancelled_listener_can_poll_again_without_restarting(self, route):
        entered = asyncio.Event()
        deliver = self.engine.deliver

        async def stop_on_second(*args, **options):
            if self.world.sent:
                entered.set()
                await asyncio.Future()
            return await deliver(*args, **options)

        with patch.object(self.engine, "deliver", stop_on_second):
            task = asyncio.create_task(route.turn())
            try:
                await asyncio.wait_for(entered.wait(), 5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(self.world.sent, [[8]])
        await asyncio.wait_for(route.turn(), 2)
        self.assertEqual(self.world.sent, [[8], [9]])
        self.assertEqual(self.pending(), [])

    @on(*SAVED, rows=[single(8)])
    async def test_waiting_for_either_write_lock_does_not_spend_an_attempt(self, route):
        for lock, method in (("_writes", "deliver"), ("_pipe", "_call")):
            entered = asyncio.Event()
            call = getattr(self.engine, method)

            async def queued(*args, **options):
                entered.set()
                return await call(*args, **options)

            with self.subTest(lock=lock), patch.object(self.engine, method, queued):
                async with getattr(self.engine, lock):
                    task = asyncio.create_task(route.turn())
                    try:
                        await asyncio.wait_for(entered.wait(), 5)
                        self.assertEqual(self.send_counts(), [0])
                        self.assertEqual(list(self.client.journal.unresolved()), [])
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
            await route.restart()
        await finish(route)
        self.assertEqual(self.world.sent, [[8]])

    @on(*SAVED, rows=[single(8)])
    async def test_temporary_status_failure_recovers_success_after_restart(self, route):
        with patch.object(self.world, "status_error", UserError("busy")):
            await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual(self.send_counts(), [0])
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual(self.pending(), [])

    @on(*SAVED, rows=[single(8)])
    async def test_status_timeout_then_restart_retries_only_a_known_non_send(self, route):
        with (
            patch.object(self.world, "before", side_effect=UserError("send_not_sent")),
            patch.object(self.world, "status_error", UserError("startup_timeout")),
        ):
            await route.turn()
        self.assertEqual(self.world.sent, [])
        self.assertEqual(self.send_counts(), [0])
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual(self.pending(), [])

    @on("web", rows=[single(8)])
    async def test_encode_failure_never_spends_an_attempt(self, route):
        call = self.engine._call

        async def encode(request, **options):
            if request["op"] == "send_prepare":
                return options["prepare"](Mock(side_effect=UserError("request_too_large")))
            return await call(request, **options)

        with patch.object(self.engine, "_call", encode):
            await finish(route, turns=3)
        self.assertEqual(self.world.sent, [])
        self.assertEqual(self.send_counts(), [0])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {})
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])

    @on("web", rows=[photo(8), photo(9)])
    async def test_changed_album_rolls_back_instead_of_sending_members_separately(self, route):
        await route.turn()  # Let the newest album settle.
        db, call = self.client.journal.db, self.engine._call
        for sends in (MAX_SENDS, 3, None):
            db.execute("UPDATE scan_pending SET sends=0 WHERE mid=9")

            async def changed(*args, **options):
                if sends is None:
                    db.execute("DELETE FROM scan_pending WHERE mid=9")
                else:
                    db.execute("UPDATE scan_pending SET sends=? WHERE mid=9", (sends,))
                return await call(*args, **options)

            with self.subTest(sends=sends), patch.object(self.engine, "_call", changed):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "scan_changed"):
                    await route.poll()
                self.assertEqual(self._rows("SELECT sends FROM scan_pending WHERE mid=8"), [0])
                self.assertEqual(self.client.journal.member_states(SRC, DST, [8, 9]), {})
                self.assertEqual(self.world.sent, [])

    @on("web", rows=[single(8)])
    async def test_definite_answers_never_charge_or_authorize_retries_after_an_unknown(self, route):
        journal = self.client.journal
        handler, saved = journal.ticket_handler, []

        def observe(db, ticket, unknown):
            handler(db, ticket, unknown)
            saved.append((set(unknown), self.send_counts()))

        def answer(ids):
            raise error

        with patch.object(journal, "ticket_handler", observe):
            self.world.before = answer
            for code in ("flood_wait", "send_not_sent", "send_cancelled", "send_rejected"):
                error = UserError(code)
                await route.turn()
            self.world.before = lambda ids: None
            error = ConnectionError()
            self.world.after = answer
            await finish(route, turns=3)
        self.assertEqual(saved, [(set(), [0])] * 4 + [({8}, [1])])
        self.assertEqual(route.node.scan.notice(), "send_review")

    @on("web", rows=[photo(8), photo(9)])
    async def test_failed_count_keeps_the_ticket_for_atomic_recovery(self, route):
        await route.turn()
        db = self.client.journal.db
        db.execute(
            "CREATE TRIGGER fail_count BEFORE UPDATE OF sends ON scan_pending "
            "WHEN OLD.mid=9 BEGIN SELECT RAISE(ABORT,'failed count'); END"
        )

        self.world.after = Mock(side_effect=ConnectionError)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "failed count"):
            await route.poll()
        self.assertFalse(db.in_transaction)
        self.assertEqual(self.pending(), [8, 9])
        self.assertEqual(self.send_counts(), [0, 0])
        self.assertEqual(self._rows("SELECT mid FROM scan_send_tickets ORDER BY mid"), [8, 9])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8, 9]), {8: "pending", 9: "pending"})
        db.execute("DROP TRIGGER fail_count")
        await route.restart()
        self.assertEqual(self.pending(), [8, 9])
        self.assertEqual(self.send_counts(), [1, 1])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8, 9]), {8: "review", 9: "review"})
        await finish(route)
        self.assertEqual(self.world.sent, [[8, 9]])

    @on("web", rows=[single(8)])
    async def test_settlement_cannot_touch_a_recreated_listener_or_another_task(self, route):
        old = route.node.scan.progress
        Progress(old.db, "other", 8, imported=[8])

        def replace(ids):
            route.stores.remove(route.node)
            Progress(old.db, old.task, 8, imported=[8])
            raise ConnectionError

        self.world.after = replace
        await route.poll()
        self.assertEqual(self.send_counts(), [0, 0])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {8: "review"})

    @on(*SAVED, rows=[single(8)])
    async def test_killed_after_prepare_never_spends_an_attempt(self, route):
        self.world.prepared = Mock(side_effect=Killed)
        for _ in range(3):
            with self.assertRaises(Killed):
                await route.turn()
            await route.restart()
            self.assertEqual(self.send_counts(), [0])
            self.assertEqual(self._rows("SELECT mid FROM scan_send_tickets"), [])
        self.assertEqual(self.world.sent, [])
        self.world.prepared = lambda ids: None
        await finish(route)
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual(self.pending(), [])

    @on(*SAVED, "manual", rows=[photo(8), photo(9), single(10)])
    async def test_partial_confirmation_holds_the_unanswered_member_for_review(self, route):
        self.world.receipt = lambda ids: [5008, None] if ids == [8, 9] else [5000 + mid for mid in ids]
        await finish(route)
        self.assertEqual(self.world.sent, [[8, 9], [10]])
        scan = route.node.scan if hasattr(route, "node") else self.app.chat_download_config["source"].node.scan
        self.assertEqual([(r.mid, r.sends) for r in scan.progress.pending()], [(9, 1)])
        self.assertEqual(scan.problem(), "send_review")
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8, 9]), {8: "confirmed", 9: "review"})
        if route.persistent:
            await route.restart()
            await finish(route)
            self.assertEqual(self.world.sent, [[8, 9], [10]])
            self.assertEqual(self.pending(), [9])

    @on("web", "bot", rows=[single(8), single(9)])
    async def test_missing_linked_worker_record_holds_only_that_message_even_on_restart(self, route):
        def interrupted(ids):
            if ids == [8]:
                self.world.tickets.clear()
                raise ConnectionError

        self.world.after = interrupted
        await finish(route)
        await route.restart()
        await finish(route)
        self.assertEqual(self.world.sent, [[8], [9]])
        self.assertEqual(self.pending(), [8])
        self.assertEqual(self.send_counts(), [0])
        self.assertEqual(self._rows("SELECT mid FROM scan_send_tickets"), [8])
        self.assertEqual(route.node.scan.problem(), "send_review")

    @on("manual", rows=[single(8)])
    async def test_manual_attempts_only_count_committed_unknown_sends_outside_the_journal(self, route):
        self.world.after = Mock(side_effect=ConnectionError)
        with patch.object(Scan, "DELAYS", ()):
            await route.turn()
        self.assertEqual([r.sends for r in route.node.scan.progress.pending()], [1])

        # A new manual task has fresh local counts but shares the delivery record.
        with patch.object(self.engine, "deliver", wraps=self.engine.deliver) as send:
            await route.turn()
        send.assert_not_called()
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual([r.sends for r in route.node.scan.progress.pending()], [0])


class ReviewProtection(ScanWorld):
    @staticmethod
    def lose_first(ids):
        if ids == [8]:
            raise ConnectionError

    async def lose_and_restart(self, route):
        self.world.after = self.lose_first
        await route.turn()
        self.world.after = lambda ids: None
        self.assertEqual(self.pending(), [8])
        await route.restart()

    async def assert_held(self, route):
        await finish(route, turns=2)
        self.assertEqual(self.pending(), [8])
        self.assertEqual(route.node.scan.problem(), "send_review")
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {8: "review"})
        self.assertEqual(self.send_counts(), [1])
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent.count([8]), 1)
        self.assertEqual(self.pending(), [8])

    @on("bot", rows=[single(8, "allow")], download_filter="caption == 'allow'")
    async def test_edited_message_filtered_after_an_unknown_send_stays_visible(self, route):
        await self.lose_and_restart(route)
        self.world.rows = [single(8, "deny", edit_date=1700000000), single(9, "deny"), single(10, "allow")]
        await self.assert_held(route)
        self.assertEqual(self.world.sent, [[8], [10]])

    @on("upload", rows=[single(8)])
    async def test_new_media_exclusion_cannot_clear_an_uncertain_upload(self, route):
        with patch.object(Scan, "DELAYS", ()):
            await self.lose_and_restart(route)
        self.app.media_types = ["video"]
        self.world.rows = [single(8), single(9), row(10, "video")]
        await route.turn()
        self.assertEqual(self.pending(), [8])
        self.assertEqual(self.world.sent, [[8], [10]])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {8: "review"})
        self.assertEqual(self.app.chat_download_config["source"].node.scan.problem(), "send_review")

    @on("web", rows=[single(8)])
    async def test_now_protected_after_an_unknown_send_stays_visible_until_explicit_skip(self, route):
        await self.lose_and_restart(route)
        self.world.rows = [single(8, protected=True), single(9)]
        await self.assert_held(route)
        self.assertEqual(self.world.sent, [[8], [9]])
        route.options["skip_message_ids"] = [8]
        await route.turn()
        self.assertEqual(self.pending(), [])
        self.assertIsNone(route.node.scan.problem())

    @on("web", rows=[photo(8), row(9, "document", group_id="100"), single(10)])
    async def test_one_member_of_a_mixed_album_never_retries_on_its_own(self, route):
        await self.lose_and_restart(route)
        await self.assert_held(route)
        self.assertEqual(self.world.sent, [[8], [9], [10]])

    @on("upload", rows=[photo(8), photo(9), single(10)])
    async def test_fallback_after_refused_album_keeps_both_files_when_one_send_is_unknown(self, route):
        def refuse(ids):
            if ids == [8, 9]:
                raise UserError("caption_too_long")

        self.world.before = refuse
        self.world.after = self.lose_first
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9], [10]])
        self.assertEqual(self.world.cleanup, [])
        self.assertEqual(self.pending(), [8])
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9], [10]])
        self.assertEqual(self.world.cleanup, [])

    @on("upload", rows=[photo(8), row(9, "document", group_id="100"), single(10)])
    async def test_multiple_media_families_retain_the_whole_album(self, route):
        self.world.after = self.lose_first
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9], [10]])
        self.assertEqual(self.world.cleanup, [])

    async def test_mixed_new_and_reused_downloads_survive_a_confirmed_album_upload(self):
        self.world.rows = [photo(8)]
        download = ROUTES["download"](self)
        await download.begin()
        await download.turn()

        def enable_upload(doc):
            doc["chat"][0]["upload_telegram_chat_id"] = DST
            doc["after_upload_telegram_delete"] = True

        _, revision = self.app.store.read(self.app.config_file)
        self.app.store.change(self.app.config_file, revision, enable_upload)
        await download.restart()
        self.world.files = False
        self.world.rows.append(photo(9))
        receipts = {}

        async def save(chat, mid, *args, **kwargs):
            receipts[mid] = await self.engine.save(chat, mid, *args, **kwargs)
            return receipts[mid]

        self.engine.download.side_effect = save
        with patch.object(self.engine, "deliver", wraps=self.engine.deliver) as send:
            await self.run_config()
        self.assertEqual(self.world.sent, [[8, 9]])
        self.assertEqual({mid: r.skipped for mid, r in receipts.items()}, {8: True, 9: False})
        self.assertTrue(all(r.path.is_file() for r in receipts.values()))
        self.assertNotIn("cleanup", send.await_args.kwargs)
        self.assertEqual(self.world.cleanup, [])

    @on("upload", rows=[photo(8), photo(9), single(10)])
    async def test_confirmed_album_and_single_upload_never_request_cleanup(self, route):
        await route.turn()
        self.assertEqual(self.world.sent, [[8, 9], [10]])
        self.assertEqual(self.world.cleanup, [])

    @on("upload", rows=[photo(8), photo(9), photo(10), single(11)], skip_message_ids=[9])
    async def test_album_with_a_skipped_member_cannot_authorize_cleanup(self, route):
        await route.turn()
        self.assertEqual(self.world.sent, [[8, 10], [11]])
        self.assertEqual(self.world.cleanup, [])

    @on("web", rows=[single(8, "link", edit_date=1700000000, forward_digest="a" * 64, entities=[
        dict(kind="text_link", offset=0, length=4, value="https://a.test")
    ])], listener_mode="forward")
    async def test_unknown_forward_never_reenters_worker_preflight_even_after_edits(self, route):
        await self.lose_and_restart(route)
        original = self._rows("SELECT random_id FROM members")
        source, = self.world.rows
        changed = dict(source, forward_digest="b" * 64)
        link = dict(source["entities"][0], value="https://b.test")
        for case, message in (
            ("unchanged", source),
            ("undisplayed entity", changed),
            ("same-second text", dict(changed, text="other")),
            ("link destination", dict(changed, entities=[link])),
        ):
            with self.subTest(change=case), patch.object(self.engine, "deliver", wraps=self.engine.deliver) as send:
                self.world.rows = [message]
                await self.assert_held(route)
                send.assert_not_called()
                self.assertEqual(self.world.sent, [[8]])
                self.assertEqual(self._rows("SELECT random_id FROM members"), original)

    @on("web", rows=[single(8), single(9)])
    async def test_old_untracked_attempt_is_held_before_a_fresh_send(self, route):
        progress = route.node.scan.progress
        progress.add([Pending(8)], following=9)
        progress.db.execute("UPDATE scan_pending SET sends=1 WHERE mid=8")
        await route.restart()
        await finish(route, turns=2)
        self.assertEqual(self.world.sent, [[9]])
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {})
        self.assertEqual(self.pending(), [8])
        self.assertEqual(route.node.scan.problem(), "send_review")


class ForwardSource(unittest.TestCase):
    def test_worker_proof_covers_entities_missing_from_the_portable_display(self):
        original = UserMessage(single(8, "today", entities=[], forward_digest="a" * 64))
        self.assertEqual(member(None, None, original, DST, "forward")["source_digest"], "a" * 64)
        self.assertEqual(original.raw_entities, [])

    def test_no_proof_is_invented_from_rendered_entities(self):
        source = single(8, "🧭link", entities=[dict(kind="text_link", offset=2, length=4, value="https://a.test")])
        details = member(None, None, UserMessage(source), DST, "forward")
        self.assertEqual((details["text"], details["entities"]), ("", []))
        self.assertIsNone(details["source_digest"])


class Interruptions(ScanWorld):
    @on(*SAVED, "manual", rows=[single(8), single(9)])
    async def test_first_lost_answer_pauses_only_that_message(self, route):
        def lose(ids):
            if ids == [8]:
                raise ConnectionError

        self.world.after = lose
        await finish(route, turns=8)
        self.assertEqual(self.world.sent.count([8]), 1)
        self.assertEqual(self.world.sent.count([9]), 1)
        if route.persistent:
            await route.restart()
            await finish(route)
            self.assertEqual(self.world.sent.count([8]), 1)
            self.assertEqual(self.pending(), [8])

    @on(*FILTERED, rows=[photo(8, "no"), photo(9), single(10, "allow")], download_filter="caption != 'no'")
    async def test_removed_caption_is_not_replaced_by_the_saved_one(self, route):
        self.world.album = lambda mid: Killed()
        with self.assertRaises(Killed):
            await finish(route)
        self.world.album = None
        await route.restart()
        self.world.rows = [photo(8, edit_date=1700000000), photo(9), single(10, "allow")]
        await finish(route)
        self.assertCountEqual(route.got(), [8, 9, 10])

    @on("web", "bot", rows=[photo(8), photo(9), single(10)])
    async def test_changed_album_is_not_regrouped_after_an_unknown_publication(self, route):
        """A different caption cannot turn a held album into a fresh single send."""
        def lose(ids):
            if ids == [8, 9]:
                raise ConnectionError

        self.world.after = lose
        await route.turn()
        self.world.after = lambda ids: None
        self.world.rows = [photo(8, "x" * 5000), photo(9), single(10)]
        await route.restart()
        await finish(route)
        self.assertNotIn([9], self.world.sent)
        self.assertEqual(self.world.sent.count([8, 9]), 1)
        self.assertIn([10], self.world.sent)
        self.assertEqual(self.pending(), [8, 9])

    @on("web", "bot", rows=[photo(8)])
    async def test_failure_before_a_send_does_not_authorize_a_regrouped_retry(self, route):
        """A new album member may not change the selection of an unresolved send."""
        def lose(ids):
            raise ConnectionError

        await route.turn()
        self.world.after = lose
        await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        self.world.after = lambda ids: None
        self.world.rows = [photo(8), photo(9), single(10)]
        with patch.object(self.client.engine, "_get", side_effect=UserError("ipc_disconnected")):
            await route.turn()
        self.assertEqual([(row.mid, row.sends) for row in route.node.scan.progress.pending()], [(8, 1), (9, 0), (10, 0)])
        await route.restart()
        await finish(route)
        self.assertCountEqual(route.got(), [8, 10])
        self.assertEqual(self.pending(), [8, 9])
        self.assertEqual(route.node.scan.problem(), "send_review")

    @on(*FILTERED[:3], rows=[photo(8, "allow"), photo(9), photo(10, "other")], download_filter="caption == 'allow'")
    async def test_saved_caption_of_an_unreadable_member_still_counts(self, route):
        self.world.album = lambda mid: Killed()
        with self.assertRaises(Killed):
            await finish(route)
        self.world.album = None
        await route.restart()
        self.world.hide(8)
        await finish(route)
        # A download inherits the nearest earlier caption, a forward the first one.
        self.assertEqual(route.got(), [9])

    @on("download", rows=[photo(8, "allow"), photo(9), photo(10)], download_filter="caption == 'allow'")
    async def test_failed_file_does_not_repeat_the_rest_of_its_album(self, route):
        def fail(ids):
            if ids == [9]:
                raise UserError("file_unavailable")

        self.world.before = fail
        await route.turn()
        self.assertEqual((route.got(), self.pending()), ([8, 10], [9]))
        shutil.rmtree(self.app.save_path)
        self.world.before = lambda ids: None
        await route.restart()
        await route.turn()
        self.assertEqual((route.got(), self.pending()), ([8, 10, 9], []))

    @on("upload", "bot", rows=[photo(8, "allow"), photo(9), single(10, "allow")], download_filter="caption == 'allow'")
    async def test_borrowed_caption_outlives_its_deleted_source(self, route):
        def refuse(ids):
            if 9 in ids:
                raise UserError("caption_too_long")

        self.world.before = refuse
        await route.turn()
        await route.turn()
        self.world.before = lambda ids: None
        self.world.hide(8)
        await route.restart()
        await finish(route)
        self.assertCountEqual(route.got()[-1:], [9])
        self.assertEqual(self.pending(), [])

    @on("web", rows=[single(8)])
    async def test_unsaved_local_receipt_is_recovered_before_the_scan_restarts(self, route):
        def locked(*args):
            raise sqlite3.OperationalError("database is locked")

        with patch.object(self.client.journal, "ticket_handler", locked), self.assertRaises(sqlite3.OperationalError):
            await route.turn()
        self.assertEqual([row.sends for row in route.node.scan.progress.pending()], [0])
        self.assertEqual(self._rows("SELECT mid FROM scan_send_tickets"), [8])
        await route.restart()
        self.assertEqual(self.client.journal.member_states(SRC, DST, [8]), {8: "confirmed"})
        await finish(route)
        self.assertEqual(self.world.sent, [[8]])
        self.assertEqual(self.pending(), [])

    @on("bot", rows=[single(8)])
    async def test_bot_shows_why_a_message_is_left(self, route):
        self.world.after = Mock(side_effect=ConnectionError)
        await route.turn()
        self.assertEqual(route.node.scan_error, "send_review")
        await finish(route)
        self.assertEqual(route.node.scan_error, "send_review")

    @on(*SAVED, rows=[single(i) for i in range(8, 13)])
    async def test_two_consecutive_lost_receipts_stop_new_sends_until_the_next_poll(self, route):
        self.world.after = Mock(side_effect=ConnectionError)
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9]])
        self.assertEqual(self.send_counts(), [1, 1, 0, 0, 0])
        self.world.after = lambda ids: None
        await route.turn()
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9], [10], [11], [12]])
        self.assertEqual(self.pending(), [8, 9])

    async def test_lost_status_on_second_send_still_stops_the_batch_without_counting_it(self):
        for error in (UserError("busy"), ConnectionError()):
            @on(*SAVED, rows=[single(8), single(9), single(10)])
            async def check(self, route):
                def lose(ids):
                    if ids == [9]:
                        self.world.status_error = error
                    if ids != [10]:
                        raise ConnectionError

                self.world.after = lose
                await route.turn()
                self.world.status_error = None
                self.assertEqual(self.world.sent, [[8], [9]])
                self.assertEqual(self.send_counts(), [1, 0, 0])
                await route.restart()
                await route.turn()
                self.assertEqual(self.world.sent, [[8], [9], [10]])
                self.assertEqual(self.send_counts(), [1, 1])

            with self.subTest(status=error):
                await check(self)

    @on(*SAVED, rows=[single(i) for i in range(8, 12)])
    async def test_multiple_unanswered_messages_do_not_block_an_unrelated_send(self, route):
        def before(ids):
            if ids == [9]:
                raise UserError("send_rejected")

        def after(ids):
            if ids in ([8], [10]):
                raise ConnectionError

        self.world.before, self.world.after = before, after
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [10], [11]])
        self.world.before = self.world.after = lambda ids: None
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [10], [11], [9]])
        self.assertEqual(self.pending(), [8, 10])

    async def test_killed_at_every_send(self):
        """A prepared request can start again. A saved result survives the interruption."""
        for moment in ("before", "recorded"):
            for number in range(1, 4):
                @on(*SAVED, rows=[single(8), photo(9), photo(10), single(11)])
                async def check(self, route):
                    calls = []

                    def die(ids):
                        calls.append(ids)
                        if len(calls) == number:
                            raise Killed

                    setattr(self.world, moment, die)
                    with self.assertRaises(Killed):
                        await finish(route)
                    setattr(self.world, moment, lambda ids: None)
                    await route.restart()
                    await finish(route)
                    self.assertCountEqual(route.got(), [8, 9, 10, 11])
                    self.assertEqual(self.pending(), [])

                with self.subTest(moment=moment, number=number):
                    await check(self)

    async def test_killed_around_every_save(self):
        """Progress is written in steps. Stopping between any two of them loses nothing."""
        for method in ("add", "finish", "keep_captions", "_stage_send"):
            for early in (True, False):
                for number in range(1, 5):
                    @on("download", *SAVED, rows=[single(8), photo(9, "text"), photo(10), single(11)])
                    async def check(self, route):
                        save, calls = getattr(Progress, method), []

                        def die(progress, *args, **options):
                            calls.append(args)
                            if early and len(calls) == number:
                                raise Killed
                            save(progress, *args, **options)
                            if len(calls) == number:
                                raise Killed

                        with patch.object(Progress, method, die):
                            try:
                                await finish(route)
                            except Killed:
                                pass
                        await route.restart()
                        await finish(route)
                        self.assertEqual(set(route.got()), {8, 9, 10, 11})
                        self.assertEqual(self.pending(), [])
                        if self.world.sent:
                            self.assertLessEqual(len(self.world.sent), 4)

                    with self.subTest(method=method, early=early, number=number):
                        await check(self)

    @on(*SAVED, rows=[single(8), single(9)])
    async def test_confirmed_messages_survive_a_deleted_source(self, route):
        """The receipt was saved, but the list was not updated yet."""
        with patch("module.pipeline.Scan.settle", side_effect=Killed), self.assertRaises(Killed):
            await finish(route)
        self.world.rows = [single(9)]
        await route.restart()
        await finish(route)
        self.assertEqual(self.world.sent.count([8]), 1)
        self.assertEqual(self.pending(), [])


class RoundsCutShort(ScanWorld):
    """What stops a round halfway never loses a message, and never turns into a loop."""

    def setUp(self) -> None:
        super().setUp()
        self.waits = []

        async def wait(node, seconds):
            self.waits.append(seconds)

        self.enterContext(patch.object(TaskNode, "wait_retry", wait))

    @on("upload", rows=[photo(8), photo(9), single(10)])
    async def test_download_errors_never_publish_a_partial_album(self, route):
        for code in ("busy", "startup_timeout", "flood_wait", "sha256_mismatch"):
            attempts = []

            async def interrupted(chat, mid, *args, **kwargs):
                if mid == 9:
                    attempts.append(mid)
                    raise UserError(code)
                return await self.engine.save(chat, mid, *args, **kwargs)

            with self.subTest(code=code):
                self.engine.download.side_effect = interrupted
                self.engine.status = AsyncMock(return_value={"cooldown_ms": 65_000})
                await route.turn()
                self.assertEqual(attempts, [9] * Scan.TRIES)
                self.assertEqual(self.world.sent, [[10]])
                self.assertEqual(self.pending(), [8, 9])
                self.assertEqual(self.client.journal.member_states(SRC, DST, [8, 9]), {})
                if code == "flood_wait":
                    self.assertIn(65, self.waits)
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[10], [8, 9]])
        self.assertEqual(self.pending(), [])

    @on(*SAVED, rows=[photo(8), photo(9), single(10)])
    async def test_preparation_failures_never_split_the_album(self, route):
        for code in ("busy", "startup_timeout", "unauthorized", "storage_error", "send_rejected"):
            calls = []

            def fail(ids):
                if 8 in ids or 9 in ids:
                    calls.append(ids)
                    raise UserError(code)

            with self.subTest(code=code), patch.object(Scan, "DELAYS", ()):
                self.world.prepared = fail
                await route.turn()
                self.assertTrue(calls)
                self.assertEqual(calls, [[8, 9]] * len(calls))
                self.assertEqual(self.world.sent, [[10]])
        self.world.prepared = lambda ids: None
        await route.turn()
        self.assertEqual(self.world.sent, [[10], [8, 9]])
        self.assertEqual(self.pending(), [])

    @on("upload", "web", "bot", "manual", rows=(photo(8), photo(9), single(10)))
    async def test_rate_limit_is_waited_for(self, route):
        self.client.engine.status = AsyncMock(return_value={"cooldown_ms": 65_000})
        self.waits.clear()
        limits = [UserError("flood_wait")]

        def limited(ids):
            if limits:
                raise limits.pop()

        self.world.before = limited
        await finish(route)
        self.assertEqual(self.waits[0], 65)
        self.assertCountEqual(self.world.sent, [[8, 9], [10]])

    @on("web", "bot", rows=[single(mid) for mid in range(8, 12)])
    async def test_target_that_forbids_writing_ends_the_round(self, route):
        tried = []

        def deny(ids):
            tried.append(ids)
            raise UserError("write_forbidden")

        self.world.before = deny
        await route.turn()
        self.assertEqual((len(tried), route.node.scan.problem()), (1, "write_forbidden"))
        self.world.before = lambda ids: None
        await finish(route)
        self.assertCountEqual(route.got(), range(8, 12))

    @on("web", "bot", rows=[photo(mid, group=str(mid // 2)) for mid in range(8, 16)])
    async def test_second_failed_read_in_a_row_ends_the_round(self, route):
        asked = []

        def down(mid):
            asked.append(mid)
            raise ConnectionError

        self.world.album = down
        await route.turn()
        self.assertEqual((len(asked), route.got()), (2, []))
        self.world.album = None
        await finish(route)
        self.assertCountEqual(route.got(), range(8, 16))

    @on("download", rows=(single(8), single(9)))
    async def test_result_that_cannot_be_saved_stops_the_app(self, route):
        settle = Scan.settle

        def full(scan, mid, *args, **options):
            if mid == 9:
                raise sqlite3.OperationalError("database or disk is full")
            settle(scan, mid, *args, **options)

        with patch.object(Scan, "settle", full):
            await route.turn()
        self.assertEqual((self.app.is_running, self.app.download_failed, self.pending()), (False, True, [9]))


class Reported(ScanWorld):
    """What the task page shows once a round has ended."""

    async def test_failure_that_is_filtered_later_is_no_longer_counted(self):
        self.world.rows = [single(8, "allow"), single(9, "allow")]
        route = ROUTES["download"](self, download_filter="caption == 'allow'")
        await route.begin()

        def edited(ids):
            if ids == [8]:
                self.world.rows[0] = single(8, "deny", edit_date=5)
                raise ConnectionError

        self.world.before = edited
        await route.turn()
        node = self.app.chat_download_config["source"].node
        self.assertEqual((self.pending(), node.failed_download_task, node.filtered_before_queue), ([], 0, 1))

    async def test_reason_is_not_replaced_by_the_filter_of_another_task(self):
        self.world.rows = [single(8), single(30)]
        route = ROUTES["download"](self, download_filter="id > 20")
        await route.begin()

        async def slow(client, app, node, row, **options):
            app.download_filter.filter.failed_clause = "file_size < 1MB"

        with (
            patch("module.pipeline.prepare_topic", slow),
            patch("module.download_results.record") as record,
        ):
            await route.turn()
        reasons = [call.args[1:5] for call in record.call_args_list if call.args[2] == "filtered"]
        self.assertEqual([(row.id, *rest) for row, *rest in reasons], [(8, "filtered", "id", "id > 20")])

    async def shown(self, source: str, node: TaskNode, rule: object, **request) -> dict:
        """Run one task the way its entry point does and return its row on the task page."""
        registry = TaskRegistry(self.app, self.client, md.add_download_task, md.download_chat_task)
        try:
            job = registry.attach(node, source, request or None)
            await md.download_chat_task(self.client, rule, node)
            row = job.snapshot()
        finally:
            await registry.close()
        return {name: row[name] for name in ("state", "error", "pendingIds", "failed")}

    async def test_unreadable_message_only_waits(self):
        for target in ({}, {"upload_telegram_chat_id": DST}):
            with self.subTest(**target):
                await self.client.stop()
                await self.asyncSetUp()
                rule = self.rule(end_message_id=0, **target)
                self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[5])]})
                node = TaskNode("source", start_offset_id=8, **target)
                shown = await self.shown("config", node, rule)
                self.assertEqual(shown, dict(state="done", error=None, pendingIds=[5], failed=0))
                self.assertFalse(self.app.download_failed)

    async def test_failure_before_the_queue_shows_its_real_reason(self):
        for source, request in (("config", {}), ("web", dict(kind="download", peer=SRC, msg=0, end=0, range="channel"))):
            with self.subTest(source=source):
                await self.client.stop()
                await self.asyncSetUp()
                self.world.rows = [photo(8, "allow"), photo(9)]

                def down(mid):
                    raise UserError("network_error")

                self.world.album = down
                rule = self.rule(end_message_id=0, download_filter="caption == 'allow'")
                shown = await self.shown(source, TaskNode("source", start_offset_id=8), rule, **request)
                self.assertEqual(shown, dict(state="failure", error="network_error", pendingIds=[8, 9], failed=0))

    async def test_album_of_another_topic_is_not_looked_up(self):
        self.world.rows = [photo(8), photo(9)]
        route = ROUTES["manual"](self)
        await route.begin()
        with patch("module.pipeline.in_source", return_value=False):
            await route.turn()
        self.client.engine.album.assert_not_awaited()
        self.assertEqual((route.got(), route.node.skip_forward_task), ([], 2))

    @on("web", "bot", rows=[single(mid) for mid in range(8, 308)])
    async def test_long_backlog_does_not_hold_back_a_failure(self, route):
        failures = [UserError("send_rejected")]

        def refuse(ids):
            if ids == [8] and failures:
                raise failures.pop()

        self.world.before = refuse
        with patch.object(type(self.app.forward_limit_call), "wait", AsyncMock()):
            await route.turn()
            self.assertEqual((route.got(), self.pending()), ([*range(9, 108)], [8]))
            await route.turn()
            self.assertEqual(route.got(), [*range(9, 208), 8])
            await finish(route)
        self.assertCountEqual(route.got(), range(8, 308))


    @on("web", "bot", rows=[single(8), single(9), single(10)])
    async def test_refused_messages_do_not_hold_up_a_listener(self, route):
        def refuse(ids):
            tried.append(ids)
            raise UserError("media_forbidden")

        self.world.before, attempts = refuse, []
        with patch.object(Scan, "ROUND", 2):
            for _ in range(5):
                tried = []
                await route.turn()
                attempts.append(len(tried))
        # Each message three times, and never more than two old ones in a round.
        self.assertEqual(attempts, [2, 3, 2, 2, 0])
        self.world.before = lambda ids: None
        await route.restart()
        await finish(route)
        self.assertCountEqual(route.got(), [8, 9, 10])

    @on("web", "bot", rows=[photo(8), photo(9)])
    async def test_refused_member_does_not_end_the_attempts_of_the_others(self, route):
        failures = [UserError("send_rejected")] * 4

        def refuse(ids):
            if 8 in ids:
                raise UserError("media_forbidden")
            if failures:
                raise failures.pop()

        self.world.before = refuse
        await finish(route)
        self.assertEqual((route.got(), route.node.pending_retry_ids), ([9], {8}))


class ListenerReasons(ScanWorld):
    async def test_a_failure_settled_by_another_task_is_forgotten(self):
        for name in ("web", "bot"):
            with self.subTest(route=name):
                await self.client.stop()
                await self.asyncSetUp()
                self.world.rows = [single(8), single(9)]
                route = ROUTES[name](self)
                await route.begin()

                def refuse(ids):
                    if 8 in ids:
                        raise UserError("send_rejected")

                self.world.before = refuse
                await route.turn()
                scan = route.node.scan
                self.assertEqual((scan.notice(), self.pending()), ("send_rejected", [8]))
                self.world.before = lambda ids: None
                manual = ROUTES["manual"](self)
                await manual.begin()
                await manual.turn()
                await route.turn()
                self.assertEqual((scan.notice(), self.pending()), (None, []))
                self.assertCountEqual(route.got(), [8, 9])

    async def test_bot_listener_that_cannot_read_says_so(self):
        route = ROUTES["bot"](self)
        await route.begin()
        job = route.node.web_job = SimpleNamespace(notice=None)
        for error, reason in ((UserError("not_found"), "listener_retry"), (None, None)):
            polled = asyncio.Event()
            check = bot.check_new_messages

            async def once(client, node):
                try:
                    with patch.object(client, "get_chat", side_effect=error) if error else nullcontext():
                        await check(client, node)
                finally:
                    polled.set()

            with patch.object(bot, "check_new_messages", once), patch("module.bot.report_bot_status", AsyncMock()):
                monitor = asyncio.create_task(bot.start_message_monitor())
                await asyncio.wait_for(polled.wait(), 5)
                await asyncio.sleep(0)
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            self.assertEqual(job.notice, reason)


    async def test_repeated_listen_command_moves_the_status_to_the_new_reply(self):
        route = ROUTES["bot"](self)
        await route.begin()
        node, command = route.node, self.command("/listen_forward https://t.me/source https://t.me/target")
        node.is_running, node.last_edit_msg = True, "shown in the old reply"
        self.bot.send_message.return_value = SimpleNamespace(id=77, text="")
        with patch.object(route.owner, "monitor"):
            await bot.set_listen_forward_msg(self.bot, command)
        self.assertEqual(list(route.owner.listen_forward_chat.values()), [node])
        self.assertEqual((node.reply_message_id, node.last_edit_msg), (77, ""))

    async def test_new_reply_gets_the_status_even_if_the_old_one_was_being_edited(self):
        route = ROUTES["bot"](self)
        await route.begin()
        node, edited = route.node, []

        async def edit(chat, reply, text, **options):
            edited.append(reply)
            if len(edited) == 1:
                # The command is repeated while this request is on its way.
                node.reply_message_id, node.last_edit_msg = 77, ""

        self.bot.edit_message_text = AsyncMock(side_effect=edit)
        old = node.reply_message_id
        for _ in range(3):
            await md.report_bot_status(self.bot, node, True)
        self.assertEqual(edited, [old, 77])


class Configured(ScanWorld):
    async def test_data_yaml_list_is_adopted_once(self):
        self.rule(end_message_id=0, last_read_message_id=20, upload_telegram_chat_id=DST)
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9])]})
        self.world.rows = [photo(8), photo(9), single(10), single(20)]
        route = ROUTES["upload"](self)
        for _ in range(2):
            await route.turn()
            await self.reopen()
        self.assertCountEqual(self.world.sent, [[8, 9], [20]])

    async def test_ids_written_to_config_yaml_are_repeated_at_any_time(self):
        self.world.rows = [single(5), single(8)]
        route = ROUTES["upload"](self)
        await route.begin()
        await route.turn()
        path = Path(self.app.config_file)
        for _ in range(2):
            await route.restart()
            document = config_yaml().load(path)
            document["chat"][0]["ids_to_retry"] = [5]
            config_yaml().dump(document, path)
            self.app.load_config()
            await route.turn()
            self.assertNotIn("ids_to_retry", path.read_text(encoding="utf-8"))
        # A receipt still prevents a second copy.
        self.assertEqual(self.world.sent, [[8], [5]])

    async def test_raised_and_lowered_start(self):
        self.world.rows = [single(i) for i in range(8, 12)]
        route = ROUTES["download"](self)
        await route.begin()
        await route.turn()
        self.assertEqual(self.app.chat_download_config["source"].last_read_message_id, 8)
        self.world.downloads.clear()
        await self.reopen()
        self.rule(end_message_id=0, last_read_message_id=10)
        await route.turn()
        self.assertEqual(self.world.downloads, [10, 11])

    async def test_another_spelling_of_the_chat_continues_the_task(self):
        # While the first rule still exists, the second one is a task of its own.
        for chats, expected in (([SRC], []), (["source", SRC], [8, 9])):
            with self.subTest(chats=chats):
                await self.client.stop()
                await self.asyncSetUp()
                self.world.rows = [single(8), single(9)]
                route = ROUTES["download"](self)
                await route.begin()
                await route.turn()
                shutil.rmtree(self.app.save_path)
                self.world.downloads.clear()
                await self.reopen()
                self.app.assign_config(settings(chat=[dict(chat_id=c, last_read_message_id=8) for c in chats]))
                await route.turn()
                self.assertEqual(self.world.downloads, expected)

    async def test_other_target_is_another_task(self):
        self.world.rows = [single(8), single(9)]
        route = ROUTES["upload"](self)
        await route.begin()

        self.world.after = Mock(side_effect=ConnectionError)
        await route.turn()
        self.assertEqual(self.pending(), [8, 9])
        await self.reopen()
        self.world.after = lambda ids: None
        self.world.sent.clear()
        self.world.targets.clear()
        self.rule(end_message_id=0, last_read_message_id=9, upload_telegram_chat_id=SRC - 5)
        await route.turn()
        self.assertEqual((self.world.sent, self.world.targets), ([[9]], {SRC - 5}))

    async def test_imported_album_is_judged_once(self):
        """An old list does not know albums. Its members must not start one each."""
        self.rule(end_message_id=0, last_read_message_id=20, download_filter="caption == 'allow'")
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9])]})
        self.world.rows, lookups = [photo(8, "no"), photo(9)], []
        self.world.album = lambda mid: lookups.append(mid)
        route = ROUTES["download"](self)
        await route.turn()
        self.assertEqual((len(lookups), self.pending()), (1, []))

    async def test_given_up_ids_are_never_imported(self):
        self.rule(end_message_id=0, last_read_message_id=20, skip_message_ids=[8])
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9])]})
        rule = self.app.chat_download_config["source"]
        rule.node.source_id = SRC
        progress = configured_progress(self.client, rule.node, rule, skip={8})
        self.assertEqual([row.mid for row in progress.pending()], [9])

    async def test_giving_up_in_saved_messages(self):
        """The rule may say "me" while a command names the account."""
        self.app.assign_config(settings(chat=[dict(chat_id="me", skip_message_ids=[8])]))
        own = await self.client.get_chat("me")
        self.assertEqual(self.app.skipped_ids(own), {8})
        self.assertEqual(self.app.skipped_ids(await self.client.get_chat(SRC)), set())

    async def test_giving_up_applies_to_every_rule_of_the_source(self):
        self.world.rows = [single(8), single(9)]
        self.app.assign_config(settings(chat=[
            dict(chat_id="channel", last_read_message_id=8, skip_message_ids=[8]),
            dict(chat_id=SRC, last_read_message_id=8, upload_telegram_chat_id=DST),
        ]))
        await self.run_config()
        self.assertEqual((self.world.sent, set(self.world.downloads)), ([[9]], {9}))

    async def test_repeated_forward_counts_what_it_skips(self):
        """Without a count, the task would look as if it had found nothing."""
        self.world.rows = [photo(8), photo(9), single(10), single(11)]
        for expected in ((3, 1), (0, 4)):
            route = ROUTES["manual"](self, skip_message_ids=[10])
            await route.begin()
            await route.turn()
            node = route.node
            self.assertEqual((node.success_forward_task, node.skip_forward_task), expected)
            self.assertEqual(node.total_forward_task, 4)
        self.assertCountEqual(self.world.sent, [[8, 9], [11]])

    async def test_removed_listener_leaves_nothing_behind(self):
        self.world.rows = [single(8), single(9)]
        route = ROUTES["web"](self)
        await route.begin()
        self.world.before = lambda ids: (_ for _ in ()).throw(UserError("send_rejected"))
        await route.turn()
        self.assertEqual(self.pending(), [8, 9])
        route.stores.remove(route.node)
        self.assertEqual(self.pending(), [])
        self.assertEqual(list(WebListeners(self.client).restore()), [])


class OnePath(unittest.TestCase):
    def test_only_the_pipeline_reads_and_only_delivery_sends(self):
        root = Path(md.__file__).parent
        found = {}
        for path in [root / "media_downloader.py", *(root / "module").glob("*.py")]:
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    found.setdefault(node.func.attr, set()).add(path.name)
        self.assertEqual(found["get_media_group"], {"pipeline.py"})
        self.assertEqual(found["deliver"], {"user_delivery.py"})
        # Bot and Web only look up the newest message, to start a listener after it.
        self.assertEqual(found["history"], {"pipeline.py", "bot.py", "web_tasks.py", "user_client.py"})


if __name__ == "__main__":
    unittest.main()
