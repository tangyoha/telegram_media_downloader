"""Offline history tests using an isolated SDK journal and synthetic rows."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from tmd_grammers import Journal

from module.task_history import TaskHistory
from module.web_login import WebError


class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db"
        self.app = NS(hide_file_name=False)
        self.open_journal()

    def open_journal(self):
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.close)
        self.journal.bind(123)
        self.client = NS(me=NS(id=123), journal=self.journal)
        self.history = TaskHistory(self.app, self.client)

    def start(self, key="job", scope="channel"):
        self.history.start(
            key, "@test_feed", "Test Feed", "web", "file_size <= 10MB", scope, chat_id=-100111
        )

    def test_reopen_keeps_outcomes_not_an_extra_download_intent(self):
        self.start(scope="one")
        self.history.record(
            "job", 8, "filtered", "filter", "a.zip", 18000000, 1234, "file_size <= 10MB"
        )
        self.history.close()
        self.history.close()
        self.assertEqual(self.journal.account, 123)
        self.journal.close()
        self.open_journal()
        self.start(scope="one")
        expected = dict(saved=0, filtered=1, failed=0, existing=0)
        task = self.history.get("job")
        self.assertEqual(task["msg"], 8)
        self.assertEqual(task["chatId"], -100111)
        self.assertEqual(task["filter"], "file_size <= 10MB")
        self.assertEqual(task["results"], expected)
        self.assertEqual(self.history.list_tasks(), dict(items=[task], total=1))
        self.assertEqual(
            self.history.lookup("job", 8),
            dict(
                id=8,
                status="filtered",
                reason="filter",
                name="a.zip",
                bytes=18000000,
                date=1234,
                detail="file_size <= 10MB",
                topicId=None,
                topicName="",
                path="",
            ),
        )
        with self.assertRaisesRegex(WebError, "history_not_found"):
            self.history.start("job", "other", "Changed", "web", "", "one", chat_id=-100112)
        self.assertEqual(self.history.get("job"), task)

    def test_pin_and_validate_selection_each_use_one_statement(self):
        statements = []
        self.journal.db.set_trace_callback(statements.append)
        try:
            self.start()
            writes = [s for s in statements if "download_runs" in s]
            self.assertEqual(len(writes), 1)
            for mid in range(1, 21):
                self.history.record("job", mid, "filtered", "type")
            self.history.flush()
            statements.clear()
            self.history.validate_retries("job", list(range(1, 21)))
            self.assertEqual(sum("download_results" in s for s in statements), 1)
        finally:
            self.journal.db.set_trace_callback(None)

    def test_bounded_batch_transactions_and_retry_replaces_one_outcome(self):
        self.start()
        self.start("other")
        with patch.object(
            self.journal, "transaction", wraps=self.journal.transaction
        ) as tx:
            for mid in range(1, 1002):
                self.history.record("job", mid, "saved", "saved")
            self.history.record("other", 501, "failed", "failed")
            self.history.record("job", 1001, "existing", "exists")
            self.history.record("job", 501, "failed", "failed")
            self.history.flush()
            self.assertEqual(tx.call_count, 4)
        self.assertEqual(
            self.history.counts("job"),
            dict(saved=999, filtered=0, failed=1, existing=1),
        )
        self.history.record("job", 501, "saved", "saved")
        self.assertEqual(
            self.history.counts("job"),
            dict(saved=1000, filtered=0, failed=0, existing=1),
        )
        self.assertEqual(self.history.counts("other")["failed"], 1)
        self.assertEqual(
            self.history.page("job", "saved", offset=999)["items"][0]["id"], 1
        )
        self.assertEqual(
            self.history.list_tasks(limit=1)["items"][0]["history"], "other"
        )
        self.assertEqual(
            self.history.list_tasks(offset=1)["items"][0]["history"], "job"
        )

    def test_filename_search_is_literal_and_masks_hide_old_names_too(self):
        self.start()
        for mid, name in enumerate(
            (r"C:\private\Photo_20%.png", "/private/photo.mov", "风景.png"), start=1
        ):
            self.history.record(
                "job", mid, "filtered", "type" if mid != 2 else "filter", name
            )
        result = self.history.page("job", "filtered", "type", "PHO")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["reasons"], {"type": 1, "filter": 1})
        self.assertEqual(result["items"][0]["name"], "Photo_20%.png")
        self.assertEqual(self.history.page("job", "filtered", query="%")["total"], 1)
        self.assertEqual(self.history.page("job", "filtered", query="风景")["total"], 1)
        self.assertEqual(
            self.history.page("job", "filtered", query="private")["total"], 0
        )
        self.app.hide_file_name = True
        self.history.record("job", 4, "filtered", "filter", "secret.txt")
        self.assertEqual(
            self.history.page("job", "filtered", query="photo")["total"], 0
        )
        self.assertEqual(
            self.history.page("job", "filtered", query="#2")["items"][0]["name"], ""
        )
        self.assertEqual(self.history.lookup("job", 1)["name"], "")
        self.app.hide_file_name = False
        self.assertEqual(self.history.lookup("job", 4)["name"], "")

    def test_archive_path_scope_and_privacy(self):
        self.start()
        self.history.record(
            "job",
            1,
            "saved",
            "saved",
            "one.mp4",
            topic_id=42,
            topic_name="Science",
            path="A/Science/one.mp4",
        )
        self.history.record("job", 2, "filtered", "type", path="A/Science/two.mp3")
        for mid, path in enumerate(
            ("../file", "/var/log", "C:/secrets", "A/../file"), 3
        ):
            self.history.record("job", mid, "saved", "saved", path=path)
            self.assertEqual(self.history.lookup("job", mid)["path"], "")
        self.assertEqual(self.history.archive("job", [])["items"][0]["count"], 1)
        self.assertEqual(
            self.history.archive("job", ["A"], "one")["items"][0]["topicName"],
            "Science",
        )
        self.assertEqual(self.history.archive("job", ["A"], "two")["total"], 0)
        for parts in ([".."], ["A/Science"], ["C:"], [None], "", True, [""]):
            with self.assertRaises(WebError):
                self.history.archive("job", parts)
        self.app.hide_file_name = True
        self.assertEqual(self.history.lookup("job", 1)["path"], "")
        self.assertEqual(self.history.archive("job", [], "one")["total"], 0)
        self.history.record("job", 10, "existing", "exists", "hidden", path="A/hidden")
        self.app.hide_file_name = False
        self.assertEqual(self.history.lookup("job", 10)["path"], "")

    def test_history_upgrade_preserves_prior_rows(self):
        self.start()
        self.history.record("job", 5, "saved", "saved", "example.jpg")
        self.history.close()
        with self.journal.transaction():
            db = self.journal.db
            db.execute("DROP INDEX download_results_topic")
            for table, fields in (
                ("download_runs", ("forum", "archive")),
                ("download_results", ("topic_id", "topic_name", "path")),
            ):
                for field in fields:
                    db.execute(f"ALTER TABLE {table} DROP COLUMN {field}")
        self.history = TaskHistory(self.app, self.client)
        self.assertEqual(self.history.get("job")["results"]["saved"], 1)
        self.assertFalse(self.history.get("job")["forum"])
        self.assertEqual(self.history.lookup("job", 5)["name"], "example.jpg")
        self.assertEqual(self.history.topics("job"), [])
        self.assertEqual(self.history.archive("job", [])["items"], [])

    def test_expiry_does_not_break_a_paused_worker(self):
        day = 86400
        paused = NS(pending=None, state="paused", actions=lambda state: ["resume"])
        with patch("module.task_history.time", return_value=day * 100):
            self.history = TaskHistory(self.app, self.client, jobs={"job": paused})
            self.start()
        with patch("module.task_history.time", return_value=day * 131):
            self.history.flush()
            self.history.record("job", 2, "saved", "saved")
            self.assertEqual(self.history.counts("job")["saved"], 1)

    def test_expiry_depends_on_last_result_not_telegram_date(self):
        day = 86400
        with patch("module.task_history.time", return_value=day * 100):
            self.history = TaskHistory(self.app, self.client)
            self.start("old")
            self.start("live")
            self.history.record("old", 3, "filtered", "type", date=1)
            self.history.flush()
        with patch("module.task_history.time", return_value=day * 129):
            self.history.record("live", 3, "saved", "saved", date=1)
            self.history.flush()
        with patch("module.task_history.time", return_value=day * 131):
            self.assertEqual(self.history.list_tasks()["total"], 1)
            with self.assertRaisesRegex(WebError, "history_not_found"):
                self.history.lookup("old", 3)
            self.assertEqual(self.history.lookup("live", 3)["status"], "saved")
            self.history.clear("live")
            self.assertEqual(self.history.list_tasks()["total"], 0)
            with self.assertRaisesRegex(WebError, "history_not_found"):
                self.history.record("live", 3, "saved", "saved")
            self.assertEqual(
                self.journal.db.execute(
                    "SELECT COUNT(*) FROM download_results"
                ).fetchone()[0],
                0,
            )

    def test_account_checks_for_reads_writes_and_deletion(self):
        self.start()
        self.history.record("job", 1, "filtered", "filter")
        self.client.me.id = 456
        for operation in (
            self.history.flush,
            self.history.list_tasks,
            lambda: self.history.clear("job"),
        ):
            with self.assertRaisesRegex(WebError, "history_unavailable"):
                operation()
        with self.assertRaisesRegex(WebError, "history_unavailable"):
            TaskHistory(self.app, self.client)
        self.client.me.id = 123
        self.assertEqual(self.history.counts("job")["filtered"], 1)
        with self.journal.transaction():
            self.journal.db.execute("UPDATE download_runs SET owner=456")
        self.assertEqual(self.history.list_tasks()["total"], 0)
        with self.assertRaisesRegex(WebError, "history_not_found"):
            self.history.clear("job")
        self.start()
        self.assertEqual(self.history.counts("job")["filtered"], 0)

    def test_failed_commit_keeps_bounded_batch_and_rolls_back_counts(self):
        self.start()
        self.history.record("job", 1, "failed", "failed")
        self.history.flush()
        self.journal.db.execute("""CREATE TRIGGER block_counters BEFORE UPDATE ON download_runs
            BEGIN SELECT RAISE(ABORT, 'secret path omitted'); END""")
        self.history.record("job", 1, "saved", "saved")
        with self.assertRaisesRegex(WebError, "^history_unavailable$"):
            self.history.flush()
        status = self.journal.db.execute(
            "SELECT status FROM download_results"
        ).fetchone()[0]
        self.assertEqual(status, "failed")
        # A persistent error cannot leave an unbounded backlog in memory.
        for mid in range(2, self.history.BATCH_SIZE):
            self.history.record("job", mid, "saved", "saved")
        for mid in range(self.history.BATCH_SIZE, self.history.BATCH_SIZE + 4):
            with self.assertRaisesRegex(WebError, "history_unavailable"):
                self.history.record("job", mid, "saved", "saved")
        self.journal.db.execute("DROP TRIGGER block_counters")
        self.assertEqual(
            self.history.counts("job"),
            dict(saved=self.history.BATCH_SIZE, filtered=0, existing=0, failed=0),
        )
