"""Exercise the offline command on a real app journal. No worker or account."""
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tmd_grammers import Journal, UserError

from module.progress import Pending, Progress, task_key
from module.recover_sends import main
from tests.scan_world import DST, ROUTES, Killed, ScanWorld, single


class RecoverSends(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "user-v2.db"
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.close)
        self.journal.bind(41)
        self.db = self.journal.db
        self.task = task_key(41, "web", 41, -40, -93)
        self.stalled(self.task, 8, 9)

    def stalled(self, task, *ids):
        Progress(self.db, task, 8, imported=ids)
        self.db.execute("UPDATE scan_pending SET sends=3,caption='private' WHERE task=?", (task,))

    def send(self, *ids, receipt=None, **options):
        body = dict(mode="copy", source="-40", target="-93", topic=None, reply=None,
                    members=[dict(message_id=i, group_id="7") for i in ids])
        key, _, _ = self.journal.begin({**body, **options}, retry=True)
        if receipt != "pending":
            self.journal.finish(key, receipt)
        return key

    def command(self, *args, error=None):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            if error:
                with self.assertRaises(SystemExit) as failure:
                    main([str(self.path), *args])
                self.assertEqual(failure.exception.code, 2)
                self.assertIn(error, errors.getvalue())
                self.assertNotIn(str(self.path), errors.getvalue())
                return []
            main([str(self.path), *args])
        self.assertNotIn("private", output.getvalue())
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def read(self, sql, *values):
        with sqlite3.connect(self.path) as db:
            result = db.execute(sql, values).fetchall()
        db.close()
        return result

    def counts(self, task=None):
        return self.read("SELECT mid,sends FROM scan_pending WHERE task=? ORDER BY mid", task or self.task)

    def recover(self, token, key, **kwargs):
        self.command("--task", token, "--operation", key, "--verified-absent", **kwargs)

    def test_lease_then_atomic_recovery_only_for_the_selected_task(self):
        key = self.send(8, 9)
        other = task_key(41, "config", "private", -40, -93, 0)
        self.stalled(other, 8, 9)
        listing = self.command()
        token = next(row["task"] for row in listing if row["kind"] == "web")
        self.assertEqual(len({row["task"] for row in listing}), 2)
        original = self.read("SELECT source_id,random_id FROM members")
        self.recover(token, key, error="journal_in_use")
        self.db.execute("CREATE TRIGGER fault BEFORE UPDATE OF sends ON scan_pending "
                        "WHEN NEW.mid=9 BEGIN SELECT RAISE(ABORT,'fault'); END")
        self.journal.close()
        self.recover(token, key, error="IntegrityError")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.assertEqual(self.read("SELECT state FROM deliveries"), [("unknown",)])
        self.read("DROP TRIGGER fault")
        self.recover(token, key)
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        self.assertEqual(self.counts(other), [(8, 3), (9, 3)])
        self.assertEqual(self.read("SELECT source_id,random_id FROM members"), original)
        self.assertEqual(self.read("SELECT state,reason FROM deliveries"), [("ready", "manually_verified_absent")])
        self.recover(token, key, error="no_matching_send")

    def test_orphan_needs_a_specific_message_and_an_explicit_decision(self):
        token = self.command()[0]["task"]
        self.journal.close()
        self.command("--task", token, "--message", "8", error="verified-absent")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.command("--task", token, "--message", "8", "--verified-absent")
        self.assertEqual(self.counts(), [(8, 0), (9, 3)])
        self.assertFalse(self.read("SELECT operation FROM deliveries"))

    def test_old_verified_marker_is_never_a_blanket_reset(self):
        key = self.send(8)
        self.journal.reconcile(key, verified_absent=True)
        self.journal.close()
        listing = self.command()
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.recover(listing[0]["task"], key)
        self.assertEqual(self.counts(), [(8, 0), (9, 3)])

    def test_old_flood_wait_can_only_be_rearmed_with_the_exact_task_and_operation(self):
        key = self.send(8, 9, receipt="pending")
        self.journal.finish(key, retryable=True)
        with self.assertRaisesRegex(UserError, "invalid_delivery_state"):
            self.journal.reconcile(key, verified_absent=True)
        token = self.command()[0]["task"]
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.journal.close()
        self.recover(token, key)
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        self.assertEqual(self.read("SELECT state,reason FROM deliveries"), [("ready", "manually_verified_absent")])

    def test_legacy_rejection_needs_an_explicit_task_decision_even_below_the_limit(self):
        key = self.send(8, receipt="pending")
        self.journal.finish(key, rejected=True)
        self.db.execute("UPDATE scan_pending SET sends=1 WHERE mid=8")
        self.journal.close()
        row = self.command()[0]
        self.assertEqual((row["state"], row["sends"], row["review"]), ("rejected", 1, True))
        self.assertEqual(self.counts(), [(8, 1), (9, 3)])
        self.recover(row["task"], key)
        self.assertEqual(self.counts(), [(8, 0), (9, 3)])
        self.assertEqual(self.read("SELECT state,reason FROM deliveries"), [("ready", "manually_verified_absent")])

    def test_pre_upgrade_database_is_read_only_until_an_explicit_decision(self):
        key = self.send(8, 9)
        self.db.execute("UPDATE scan_pending SET sends=1")
        for table in (
            "scan_send_tickets", "publish_acks", "publish_attempts", "publish_history",
            "publish_parked", "publish_retained",
        ):
            self.db.execute(f"DROP TABLE IF EXISTS {table}")
        self.journal.close()
        listing = self.command()
        self.assertEqual([(r["message"], r["review"]) for r in listing], [(8, True), (9, True)])
        self.assertEqual(self.counts(), [(8, 1), (9, 1)])
        self.assertEqual(self.read("SELECT name FROM sqlite_master WHERE name LIKE 'publish_%'"), [])
        self.recover(listing[0]["task"], key)
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        self.assertEqual(self.command(), [])

    def test_ticket_link_blocks_reset_even_without_a_matching_journal_operation(self):
        self.db.execute("UPDATE scan_pending SET sends=0")
        progress = Progress(self.db, self.task, 8)
        with progress.sending(self.db, [8]) as attempt, self.journal.transaction():
            attempt.stage(self.db, "a" * 64)
        self.journal.close()
        row, = self.command()
        self.assertTrue(row["active"])
        self.assertNotIn("ticket", row)
        self.command("--task", row["task"], "--message", "8", "--verified-absent", error="receipt_conflict")
        self.assertEqual(self.read("SELECT mid FROM scan_send_tickets"), [(8,)])

    def test_does_not_assume_a_ready_album_has_the_same_attempt_history(self):
        key = self.send(8, 9, receipt="pending")
        self.journal.finish(key, retryable=True)
        self.db.execute("UPDATE scan_pending SET sends=2 WHERE mid=9")
        token = self.command()[0]["task"]
        self.journal.close()
        self.recover(token, key, error="receipt_conflict")
        self.assertEqual(self.counts(), [(8, 3), (9, 2)])

    def test_migration_does_not_erase_a_ready_album_attempt_history_mismatch(self):
        key = self.send(8, 9, receipt="pending")
        self.journal.finish(key, retryable=True)
        self.db.execute("UPDATE scan_pending SET sends=2 WHERE mid=9")
        self.journal.close()
        with closing(Journal(self.path)) as reopened:
            reopened.bind(41)
        listing = self.command()
        self.assertEqual([r["reason"] for r in listing], ["ready", "ready"])
        self.recover(listing[0]["task"], key, error="receipt_conflict")
        self.assertEqual(self.counts(), [(8, 3), (9, 2)])

    def test_old_untracked_attempt_needs_confirmation_even_below_the_limit(self):
        self.db.execute("UPDATE scan_pending SET sends=CASE WHEN mid=8 THEN 1 ELSE 0 END")
        self.journal.close()
        row, = self.command()
        self.assertEqual((row["message"], row["state"], row["review"]), (8, "untracked", True))
        args = ("--task", row["task"], "--message", "8", "--verified-absent")
        self.read("CREATE TRIGGER reject_reset BEFORE UPDATE OF sends ON scan_pending "
                  "BEGIN SELECT RAISE(ABORT,'reject reset'); END")
        self.command(*args, error="IntegrityError")
        self.assertEqual(self.counts(), [(8, 1), (9, 0)])
        self.read("DROP TRIGGER reject_reset")
        self.command(*args)
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        self.assertEqual(self.command(), [])

    def test_clearing_a_legacy_count_before_a_new_listeners_start_does_not_queue_it(self):
        self.db.execute("UPDATE scan_progress SET start=9 WHERE task=?", (self.task,))
        self.journal.close()
        token = self.command()[0]["task"]
        self.command("--task", token, "--message", "8", "--verified-absent")
        self.assertEqual(self.counts(), [(9, 3)])

    def test_an_unrelated_reply_cannot_supply_the_operation(self):
        key = self.send(8, reply=7)
        self.journal.close()
        row = self.command()[0]
        self.assertIsNone(row["operation"])
        self.recover(row["task"], key, error="no_matching_send")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])

    def test_confirmed_receipts_have_priority_over_a_stopped_task(self):
        key = self.send(8, receipt=[5008])
        self.journal.close()
        self.recover(self.command()[0]["task"], key, error="receipt_conflict")
        self.assertEqual(self.read("SELECT remote_id FROM members"), [(5008,)])

    def test_pending_interrupted_before_restart_can_be_checked_offline(self):
        key = self.send(8, receipt="pending")
        self.journal.close()
        self.recover(self.command()[0]["task"], key)
        self.assertEqual(self.counts(), [(8, 0), (9, 3)])

    def test_an_operation_cannot_be_claimed_by_another_task_route(self):
        key = self.send(8, topic=42)
        bot = task_key(41, "bot", 8, 41, -40, -93, 42)
        self.stalled(bot, 8)
        self.stalled(task_key(42, "web", 42, -40, -93), 8)
        listing = self.command()
        self.assertEqual({row["account"] for row in listing}, {41})
        tokens = {row["kind"]: row["task"] for row in listing}
        self.journal.close()
        self.recover(tokens["web"], key, error="no_matching_send")
        self.recover(tokens["bot"], key)
        self.assertEqual(self.counts(bot), [(8, 0)])
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])

    def test_withdrawn_member_cannot_be_mistaken_for_an_orphan(self):
        # A legacy client split an unconfirmed album and parked the remaining random ID.
        self.db.execute("INSERT INTO withdrawn VALUES('-40','-93',0,0,9,'12345')")
        self.send(8, receipt=[50])
        self.journal.close()
        listing = {row["message"]: row for row in self.command()}
        self.assertEqual(listing[9]["state"], "withdrawn")
        self.command("--task", listing[9]["task"], "--message", "9", "--verified-absent",
                     error="receipt_conflict")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])

    def test_partial_confirmation_cannot_be_erased(self):
        key = self.send(8, 9, receipt=[50, None])
        self.journal.close()
        token = self.command()[0]["task"]
        self.recover(token, key, error="receipt_conflict")
        self.command("--task", token, "--message", "9", "--verified-absent", error="no_matching_send")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.assertEqual(self.read("SELECT remote_id FROM members ORDER BY position"), [(50,), (None,)])
        with closing(Journal(self.path)) as journal:
            with self.assertRaisesRegex(UserError, "receipt_conflict"):
                journal.reconcile(key, confirmed=[51, 52])
            journal.reconcile(key, confirmed=[50, 52])
        self.assertEqual(self.read("SELECT remote_id FROM members ORDER BY position"), [(50,), (52,)])

    def test_malformed_receipt_with_evidence_cannot_be_reset(self):
        key = self.send(8, 9, receipt=[50])
        self.journal.close()
        self.recover(self.command()[0]["task"], key, error="receipt_conflict")
        self.assertEqual(self.read("SELECT remote_id FROM receipt_evidence"), [(50,)])

    def test_missing_album_member_or_stale_selection_rolls_back(self):
        key = self.send(8, 9)
        token = self.command()[0]["task"]
        self.db.execute("DELETE FROM scan_pending WHERE mid=9")
        self.journal.close()
        self.recover(token, key, error="receipt_conflict")
        self.assertEqual(self.counts(), [(8, 3)])
        self.assertEqual(self.read("SELECT state FROM deliveries"), [("unknown",)])

    def test_listing_uses_a_read_only_connection(self):
        self.journal.close()
        with patch.object(Journal, "__init__", side_effect=AssertionError("opened writable journal")):
            self.assertEqual(len(self.command()), 2)

    def test_verified_absent_requires_the_full_option_name(self):
        token = self.command()[0]["task"]
        self.journal.close()
        self.command("--task", token, "--message", "8", "--v", error="--v")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])

    def test_bot_operators_sharing_a_destination_can_identify_their_own_task(self):
        key = self.send(8, topic=42)
        tasks = [task_key(41, "bot", 10, owner, -40, -93, 42) for owner in (45, 46)]
        for task in tasks:
            self.stalled(task, 8)
        listing = {(row["bot_id"], row["owner_id"]): row for row in self.command() if row["kind"] == "bot"}
        self.assertEqual(set(listing), {(10, 45), (10, 46)})
        self.journal.close()
        self.recover(listing[10, 45]["task"], key)
        self.assertEqual(self.counts(tasks[0]), [(8, 0)])
        self.assertEqual(self.counts(tasks[1]), [(8, 3)])

    def test_malformed_evidence_prevents_a_second_attempt(self):
        key = self.send(8, 9, receipt=[50])
        with self.assertRaisesRegex(UserError, "send_review"):
            self.send(8, 9)
        self.journal.close()
        listing = self.command()
        self.assertTrue(all(row["conflict"] for row in listing))
        self.recover(listing[0]["task"], key, error="receipt_conflict")
        self.assertEqual(self.counts(), [(8, 3), (9, 3)])
        self.assertEqual(self.read("SELECT remote_id FROM receipt_evidence"), [(50,)])

    def test_desktop_entrypoints_work_without_starting_the_application(self):
        import media_downloader as md

        key = self.send(8)
        self.journal.close()
        with (
            patch.object(md.first_run, "prepare", side_effect=AssertionError("tried to launch")),
            patch.object(md, "main", side_effect=AssertionError("tried to connect")),
            patch("sys.argv", ["tdl", "--recover-sends", str(self.path)]),
            redirect_stdout(io.StringIO()) as output,
        ):
            md.cli()
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([row["message"] for row in rows], [8, 9])
            self.assertEqual(self.counts(), [(8, 3), (9, 3)])
            with patch("sys.argv", ["tdl", "--reconcile-delivery", str(self.path),
                                    "--operation", key, "--confirmed", "5008"]):
                md.cli()
        self.assertEqual(self.read("SELECT remote_id FROM members"), [(5008,)])

    def test_an_unrelated_database_is_not_initialized_as_a_journal(self):
        self.journal.close()
        self.path = self.path.with_name("other.db")
        self.read("CREATE TABLE unrelated(value)")
        before = self.path.read_bytes()
        self.command("--task", "bad", "--message", "8", "--verified-absent", error="no_matching_send")
        self.assertEqual(self.path.read_bytes(), before)


class TicketRecovery(ScanWorld):
    async def orphan(self):
        route = ROUTES["web"](self)
        await route.begin()
        progress = route.node.scan.progress
        progress.add([Pending(8), Pending(11)], following=12)
        progress.db.execute("UPDATE scan_pending SET sends=1 WHERE mid=8")
        self.world.rows = [single(8), single(9)]
        return route

    async def test_count_without_an_operation_holds_same_route_across_tasks(self):
        await self.orphan()
        other = ROUTES["upload"](self)
        await other.begin()
        await other.turn()
        self.assertEqual(self.world.sent, [[9]])
        self.assertEqual(self.app.chat_download_config["source"].node.scan.problem(), "send_review")
        self.assertEqual(self._rows("SELECT sends FROM scan_pending WHERE mid=8 ORDER BY sends"), [0, 1])

    async def test_untracked_count_does_not_block_other_destinations_topics_or_replies(self):
        await self.orphan()
        self.world.rows = [single(8)]
        for mode in ("other", "topic", "reply", "same"):
            manual = ROUTES["manual"](self)
            await manual.begin()
            if mode == "other":
                manual.node.upload_telegram_chat_id = DST - 1
            elif mode == "topic":
                manual.node.topic_id = 41
            elif mode == "reply":
                manual.node.reply_to_message = SimpleNamespace(id=41, chat=SimpleNamespace(id=DST))
            await manual.turn()
            self.assertEqual(manual.node.scan.problem(), "send_review" if mode == "same" else None)
        self.assertEqual(self.world.sent, [[8]] * 3)

    async def test_skip_cannot_erase_a_lone_legacy_count(self):
        old = await self.orphan()
        old.options["skip_message_ids"] = [8]
        await old.restart()
        await old.turn()
        self.assertEqual(self._rows("SELECT sends FROM scan_pending WHERE mid=8"), [1])
        self.assertEqual(old.node.scan.problem(), "send_review")

    async def test_removing_listener_keeps_only_untracked_risk_until_verified(self):
        old = await self.orphan()
        old.stores.remove(old.node)
        self.assertEqual(self.pending(), [8])
        await self.reopen()
        manual = ROUTES["manual"](self)
        await manual.begin()
        await manual.turn()
        self.assertEqual(self.world.sent, [[9]])
        self.assertEqual(manual.node.scan.problem(), "send_review")
        path = self.client.journal.path
        await self.client.stop()
        with redirect_stdout(io.StringIO()) as listing:
            main([str(path)])
        row = json.loads(listing.getvalue())
        self.assertEqual((row["kind"], row["message"], row["sends"]), ("web", 8, 1))
        with redirect_stdout(io.StringIO()):
            main([str(path), "--task", row["task"], "--message", "8", "--verified-absent"])
        await self.reopen()
        self.assertEqual(self.pending(), [])
        manual = ROUTES["manual"](self)
        await manual.begin()
        await manual.turn()
        self.assertEqual(self.world.sent, [[9], [8]])

    async def authorize_retry(self, kind):
        self.world.rows = [single(8)]
        route = ROUTES[kind](self)
        await route.begin()

        def lost(ids):
            raise ConnectionError

        self.world.after = lost
        for _ in range(3):
            await route.turn()
        self.assertEqual(self.world.sent, [[8]])
        path = self.client.journal.path
        original = self._rows("SELECT random_id FROM members")
        await self.client.stop()
        with redirect_stdout(io.StringIO()) as listing:
            main([str(path)])
        row = json.loads(listing.getvalue())
        self.assertTrue(row["review"])
        with redirect_stdout(io.StringIO()):
            main([str(path), "--task", row["task"], "--operation", row["operation"], "--verified-absent"])
        self.world.after = lambda ids: None
        await route.restart()
        self.assertEqual(self._rows("SELECT sends FROM scan_pending"), [0])
        return route, original

    async def test_verified_absence_allows_only_the_original_upload_and_never_requests_cleanup(self):
        route, original = await self.authorize_retry("upload")
        with patch.object(self.engine, "_call", wraps=self.engine._call) as call:
            await route.turn()
        self.assertNotIn("cleanup", [args.args[0]["op"] for args in call.await_args_list])
        self.assertEqual(self.world.sent, [[8], [8]])
        self.assertEqual(self._rows("SELECT random_id FROM members"), original)
        self.assertEqual(self.pending(), [])

    async def test_verified_untracked_upload_and_other_uploads_keep_their_files(self):
        route = ROUTES["upload"](self)
        await route.begin()
        await route.turn()
        progress = self.app.chat_download_config["source"].node.scan.progress
        progress.add([Pending(8)], following=9)
        progress.db.execute("UPDATE scan_pending SET sends=1 WHERE mid=8")
        path = self.client.journal.path
        await self.client.stop()
        with redirect_stdout(io.StringIO()) as listing:
            main([str(path)])
        row = json.loads(listing.getvalue())
        self.assertEqual((row["message"], row["state"], row["review"]), (8, "untracked", True))
        with redirect_stdout(io.StringIO()):
            main([str(path), "--task", row["task"], "--message", "8", "--verified-absent"])
        await route.restart()
        self.world.rows = [single(8), single(9)]
        await route.turn()
        self.assertCountEqual(self.world.sent, [[8], [9]])
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.world.cleanup, [])

    async def test_edited_content_stays_held_after_an_explicit_absence_decision(self):
        route, original = await self.authorize_retry("web")
        self.world.rows = [single(8, "edited", edit_date=1700000001), single(9)]
        await route.turn()
        await route.restart()
        await route.turn()
        self.assertEqual(self.world.sent, [[8], [9]])
        self.assertEqual(self._rows("SELECT random_id FROM members WHERE source_id=8"), original)
        self.assertEqual(self.pending(), [8])
        self.assertEqual(route.node.scan.problem(), "send_review")

    async def test_a_real_prepared_ticket_requires_startup_recovery_even_at_zero_attempts(self):
        self.world.rows = [single(8)]
        route = ROUTES["web"](self)
        await route.begin()

        def die(ids):
            raise Killed

        self.world.prepared = die
        with self.assertRaises(Killed):
            await route.poll()
        path = self.client.journal.path
        await self.client.stop()
        with redirect_stdout(io.StringIO()) as listing:
            main([str(path)])
        row = json.loads(listing.getvalue())
        self.assertEqual((row["state"], row["sends"], row["active"]), ("pending", 0, True))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
            main([str(path), "--task", row["task"], "--operation", row["operation"], "--verified-absent"])
        self.assertIn("receipt_conflict", errors.getvalue())
        with closing(Journal(path)) as journal:
            with self.assertRaises(UserError):
                journal.reconcile(row["operation"], confirmed=[5008])
        await route.restart()
        self.assertEqual(self._rows("SELECT sends FROM scan_pending"), [0])
        self.assertEqual(self._rows("SELECT mid FROM scan_send_tickets"), [])
        self.world.prepared = lambda ids: None
        await route.poll()
        self.assertEqual(self.world.sent, [[8]])
