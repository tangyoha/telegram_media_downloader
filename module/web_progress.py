"""Bounded memory for Web byte totals, including retries of old messages."""

import sqlite3
import weakref


class Contributions:
    """Small jobs stay in RAM. Large jobs keep only numeric deltas on disk.

    SQLite's empty filename creates a private, auto-removed temporary database.
    The download journal and actual file receipts are intentionally independent.
    """

    LIMIT = 256

    def __init__(self):
        self.recent = {}
        self.db = None
        self._cleanup = None

    def put(self, mid, amounts):
        if len(self.recent) >= self.LIMIT:
            if self.db is None:
                self.db = sqlite3.connect("", check_same_thread=False)
                self._cleanup = weakref.finalize(self, self.db.close)
                self.db.execute("PRAGMA cache_size=-128")
                self.db.execute(
                    "CREATE TABLE history(mid INTEGER PRIMARY KEY, total, done, verified)"
                )
            with self.db:
                self.db.executemany(
                    "INSERT INTO history VALUES (?,?,?,?)",
                    ((key, *values) for key, values in self.recent.items()),
                )
            self.recent.clear()
        self.recent[mid] = amounts

    def take(self, mid):
        """Undo just this message's previous contribution before a retry."""
        amounts = self.recent.pop(mid, None)
        if amounts is None and self.db is not None:
            row = self.db.execute(
                "SELECT total,done,verified FROM history WHERE mid=?", (mid,)
            ).fetchone()
            if row is not None:
                with self.db:
                    self.db.execute("DELETE FROM history WHERE mid=?", (mid,))
                amounts = row
        return amounts

    def close(self):
        self.recent.clear()
        if self._cleanup:
            self._cleanup()
            self._cleanup = self.db = None
