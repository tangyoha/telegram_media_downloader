"""Exercise the app's side of the journal transactions across real database reopens."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tmd_grammers import Journal

from module.progress import MAX_SENDS, Progress, settle_send_ticket


class TicketAccounting(unittest.TestCase):
    ticket = "a" * 64

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "user-v2.db"
        self.open_journal()
        self.progress = Progress(self.db, "listener", 8, imported=[8, 9])

    def open_journal(self):
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.close)
        self.journal.bind(41)
        self.db = self.journal.db

    def staged(self):
        with self.progress.sending(self.db, [8, 9]) as attempt, self.journal.transaction():
            self.assertTrue(attempt.stage(self.db, self.ticket))

    def settle(self, ids):
        with self.journal.transaction():
            settle_send_ticket(self.db, self.ticket, ids)

    def counts(self):
        return self.db.execute("SELECT mid,sends FROM scan_pending ORDER BY task,mid").fetchall()

    def test_recovery_charges_only_the_unknown_member_once_and_only_on_its_task(self):
        Progress(self.db, "other", 8, imported=[8, 9])
        self.db.execute("UPDATE scan_pending SET sends=1 WHERE task='other'")
        self.staged()
        self.assertEqual(self.counts(), [(8, 0), (9, 0), (8, 1), (9, 1)])
        self.journal.close()
        self.open_journal()
        self.settle({9})
        self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, 0), (9, 1), (8, 1), (9, 1)])
        self.assertEqual(self.db.execute("SELECT * FROM scan_send_tickets").fetchall(), [])

    def test_no_unknown_members_consume_the_ticket_without_changing_previous_counts(self):
        self.staged()
        self.db.execute("UPDATE scan_pending SET sends=2")
        self.settle(set())
        self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, 2), (9, 2)])
        with self.assertRaisesRegex(sqlite3.IntegrityError, "scan_changed"):
            self.staged()

    def test_failed_settlement_keeps_all_links_and_all_counts_for_recovery(self):
        self.staged()
        self.db.execute(
            "CREATE TRIGGER fail_count BEFORE UPDATE OF sends ON scan_pending "
            "WHEN OLD.mid=9 BEGIN SELECT RAISE(ABORT,'failed count'); END"
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "failed count"):
            self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM scan_send_tickets").fetchone(), (2,))
        self.db.execute("DROP TRIGGER fail_count")
        self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, 1), (9, 1)])

    def test_stopped_or_recreated_listener_cannot_inherit_the_old_ticket(self):
        self.staged()
        self.progress.remove()
        Progress(self.db, "listener", 8, imported=[8, 9])
        self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
        with self.assertRaises(sqlite3.IntegrityError):
            self.staged()

    def test_stage_requires_exact_connection_transaction_selection_and_live_call(self):
        with closing(sqlite3.connect(self.path)) as other:
            with self.assertRaises(sqlite3.ProgrammingError), self.progress.sending(other, [8]):
                pass
            with self.progress.sending(self.db, [8]) as attempt:
                with self.assertRaises(sqlite3.ProgrammingError):
                    attempt.stage(self.db, self.ticket)
                other.execute("BEGIN")
                with self.assertRaises(sqlite3.ProgrammingError):
                    attempt.stage(other, self.ticket)
            with self.assertRaises(sqlite3.ProgrammingError), self.journal.transaction():
                attempt.stage(self.db, self.ticket)
        with self.assertRaises(sqlite3.ProgrammingError):
            settle_send_ticket(self.db, self.ticket, {8})
        for ids in ([], [8, 8], [8, 10]):
            with self.subTest(ids=ids), self.assertRaises(sqlite3.IntegrityError), self.progress.sending(self.db, ids):
                pass
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])

    def test_changed_rows_cannot_be_charged_by_an_older_publication(self):
        self.staged()
        self.db.execute("UPDATE scan_pending SET sends=? WHERE mid=8", (MAX_SENDS,))
        self.db.execute("UPDATE scan_pending SET sends=1 WHERE mid=9")
        self.settle({8, 9})
        self.assertEqual(self.counts(), [(8, MAX_SENDS), (9, 1)])

    def test_manual_attempt_does_not_touch_either_database_during_staging(self):
        progress = Progress.temporary(8, imported=[8, 9])
        self.addCleanup(progress.db.close)
        with progress.sending(self.db, [8, 9]) as attempt:
            with self.journal.transaction():
                self.assertFalse(attempt.stage(self.db, self.ticket))
                self.assertEqual(self.db.execute("SELECT * FROM scan_send_tickets").fetchall(), [])
                self.assertEqual([row.sends for row in progress.pending()], [0, 0])
                with self.assertRaises(sqlite3.ProgrammingError):
                    attempt.settled({8})
            attempt.settled({9})
            attempt.settled({8, 9})
        self.assertEqual([row.sends for row in progress.pending()], [0, 1])
        self.assertEqual(self.counts(), [(8, 0), (9, 0)])
