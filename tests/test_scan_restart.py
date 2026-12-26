"""Run the batch downloader repeatedly against one isolated on-disk checkpoint."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from ruamel.yaml import YAML


def _scan(last_id):
    """Only the SDK is synthetic. Use the real scanner, workers and shutdown."""
    import media_downloader as md
    from tests.test_user_ipc import Engine, Error, Log, row

    root = Path.cwd()
    app = md.Application(str(root / "config.yaml"), str(root / "data.yaml"))
    app.load_config()
    engine = Engine(app.save_path)
    engine.content = [row(mid) for mid in range(8, last_id + 1)]
    try:
        with (
            patch.object(md, "app", app),
            patch(
                "module.user_client._sdk",
                return_value=(Log, lambda *a, **kw: engine, Error, None),
            ),
        ):
            if not md.main():
                raise AssertionError("Batch run failed")
    finally:
        app.executor.shutdown()
        app.loop.close()
    report = {
        "scans": [cursor for _, cursor, *_ in engine.cursors],
        "downloads": [call.args[1] for call in engine.download.await_args_list],
    }
    (root / "report.json").write_text(json.dumps(report), encoding="utf-8")


class ScanRestartTests(unittest.TestCase):
    def test_empty_restarts_preserve_the_next_inclusive_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.yaml"
            config.write_text(
                "enable_web: false\nchat:\n- chat_id: source\n  last_read_message_id: 8\n",
                encoding="utf-8",
            )
            for latest, cursor, downloads, saved in (
                (8, 8, [8], 9),
                (8, 9, [], 9),
                (8, 9, [], 9),
                (9, 9, [9], 10),
            ):
                with self.subTest(latest=latest, cursor=cursor):
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); "
                            "from tests.test_scan_restart import _scan; "
                            "_scan(int(sys.argv[2]))",
                            str(Path(__file__).resolve().parents[1]),
                            str(latest),
                        ],
                        cwd=tmp,
                        capture_output=True,
                        timeout=30,
                    )
                    self.assertEqual(
                        result.returncode, 0, result.stderr.decode(errors="replace")
                    )
                    report = json.loads((root / "report.json").read_text("utf-8"))
                    self.assertEqual(report, dict(scans=[cursor], downloads=downloads))
                    with closing(sqlite3.connect(next(root.rglob("user-v2.db")))) as db:
                        self.assertEqual(db.execute("SELECT next FROM scan_progress").fetchall(), [(saved,)])
                        self.assertEqual(db.execute("SELECT mid FROM scan_pending").fetchall(), [])
                    # The files belong to the user.
                    self.assertEqual(YAML().load(config)["chat"][0]["last_read_message_id"], 8)
                    self.assertFalse((root / "data.yaml").exists())
