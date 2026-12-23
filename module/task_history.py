"""Download results in the signed-in user's existing SQLite journal.

All accesses run on the application loop. Result rows are a best-effort log,
never a source of download intent, progress checkpoints or retry decisions.
"""

import sqlite3
from collections import Counter
from contextlib import contextmanager, nullcontext
from time import time

from module.web_login import WebError


_STATUSES = ("saved", "filtered", "existing", "failed")
_RUN = """id, history, peer, channel, chat_id, source, expr, scope, created,
          CASE WHEN scope='one' THEN
              (SELECT mid FROM download_results WHERE run=download_runs.id LIMIT 1)
          END,
          saved, filtered, existing, failed"""
_ITEM = "mid, name, size, posted, reason, detail, status"
_DAYS = 30


def _bounds(offset, limit):
    if (
        type(offset) is not int
        or not 0 <= offset < 2**63
        or type(limit) is not int
        or not 1 <= limit <= 1000
    ):
        raise WebError("invalid_task")
    return limit, offset


class TaskHistory:
    """Buffer a bounded number of outcomes and expose consistent result counts."""

    BATCH_SIZE = 256

    def __init__(self, app, client, *, jobs=None):
        self.app = app
        self.client = client
        self.jobs = jobs if jobs is not None else {}
        self.owner = client.me.id
        self.journal = client.journal
        self._pending = {}
        self._queued = 0
        self._next_cleanup = 0
        self._closed = False
        with self._access(write=True) as db:
            # Use a compact local key for large result sets. History identifiers
            # are only looked up together with the authenticated account.
            db.execute("""CREATE TABLE IF NOT EXISTS download_runs (
                id INTEGER PRIMARY KEY, owner INTEGER NOT NULL,
                history TEXT NOT NULL, peer TEXT NOT NULL, channel TEXT NOT NULL,
                chat_id INTEGER, source TEXT NOT NULL, expr TEXT NOT NULL,
                scope TEXT NOT NULL, created INTEGER NOT NULL, touched INTEGER NOT NULL,
                saved INTEGER NOT NULL DEFAULT 0, filtered INTEGER NOT NULL DEFAULT 0,
                existing INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
                UNIQUE(owner, history))""")
            db.execute("""CREATE INDEX IF NOT EXISTS download_runs_age
                          ON download_runs(owner,touched)""")
            db.execute("""CREATE TABLE IF NOT EXISTS download_results (
                run INTEGER NOT NULL REFERENCES download_runs(id) ON DELETE CASCADE,
                mid INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
                name TEXT NOT NULL, size INTEGER NOT NULL, posted INTEGER NOT NULL,
                detail TEXT NOT NULL, PRIMARY KEY(run,mid)) WITHOUT ROWID""")
            db.execute("""CREATE INDEX IF NOT EXISTS download_results_status
                          ON download_results(run,status,mid)""")
            db.execute("""CREATE INDEX IF NOT EXISTS download_results_reason
                          ON download_results(run,status,reason,mid)""")
        self._cleanup()

    def _check_client(self):
        if (
            self._closed
            or self.journal is None
            or self.client.journal is not self.journal
            or getattr(self.client.me, "id", None) != self.owner
        ):
            raise WebError("history_unavailable", 503)

    @contextmanager
    def _access(self, *, write=False):
        self._check_client()
        try:
            with self.journal.transaction() if write else nullcontext():
                if self.journal.account != self.owner:
                    raise WebError("history_unavailable", 503)
                yield self.journal.db
        except sqlite3.Error:
            raise WebError("history_unavailable", 503) from None

    def _cleanup(self):
        now = int(time())
        if now < self._next_cleanup:
            return
        # Expire inactive tasks by the time of the last result, never the
        # original Telegram date (a channel may contain years of messages).
        with self._access(write=True) as db:
            expired = db.execute(
                """SELECT id,history FROM download_runs WHERE owner=? AND touched<?
                   ORDER BY touched LIMIT 128""",
                (self.owner, now - _DAYS * 86400),
            ).fetchall()
            for run, history in expired:
                # Long pauses must not invalidate the run a worker will resume.
                job = self.jobs.get(history)
                if job and (job.pending or "remove" not in job.actions(job.state)):
                    db.execute(
                        "UPDATE download_runs SET touched=? WHERE id=?", (now, run)
                    )
                    continue
                self._delete(db, run)
                if job:
                    job.history = None
        self._next_cleanup = now + (1 if len(expired) == 128 else 3600)

    def _delete(self, db, run):
        # Also work with journal connections that do not enable foreign keys.
        db.execute("DELETE FROM download_results WHERE run=?", (run,))
        db.execute(
            "DELETE FROM download_runs WHERE owner=? AND id=?", (self.owner, run)
        )

    def start(self, history, peer, channel, source, expr, scope):
        if not history or scope not in ("channel", "one"):
            raise WebError("invalid_task")
        now = int(time())
        with self._access(write=True) as db:
            db.execute(
                """INSERT INTO download_runs
                   (owner,history,peer,channel,source,expr,scope,created,touched)
                   VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(owner,history) DO NOTHING""",
                (
                    self.owner,
                    history,
                    str(peer),
                    channel or "",
                    source,
                    expr or "",
                    scope,
                    now,
                    now,
                ),
            )

    def bind(self, history, chat_id, channel):
        """Pin the numeric source before exposing message actions."""
        if type(chat_id) is not int or not 0 < abs(chat_id) < 2**63:
            raise WebError("invalid_task")
        with self._access(write=True) as db:
            result = db.execute(
                """UPDATE download_runs SET chat_id=?,channel=?,touched=?
                   WHERE owner=? AND history=? AND (chat_id IS NULL OR chat_id=?)""",
                (chat_id, channel or "", int(time()), self.owner, history, chat_id),
            )
            if not result.rowcount:
                raise WebError("history_not_found", 404)

    def _run(self, db, history):
        row = db.execute(
            f"SELECT {_RUN} FROM download_runs WHERE owner=? AND history=?",
            (self.owner, history),
        ).fetchone()
        if row is None:
            raise WebError("history_not_found", 404)
        return row

    @property
    def _hidden(self):
        return getattr(self.app, "hide_file_name", False)

    def record(self, history, mid, status, reason, name="", size=0, date=0, detail=""):
        self._check_client()
        if status not in _STATUSES or type(mid) is not int or not 0 < mid < 2**31:
            raise WebError("invalid_task")
        if self._queued >= self.BATCH_SIZE:
            self.flush()
        if history not in self._pending:
            with self._access() as db:
                self._run(db, history)
            self._pending[history] = {}
        batch = self._pending[history]
        # Never persist a save path. Also strip Windows paths on POSIX.
        basename = (
            "" if self._hidden else str(name or "").replace("\\", "/").split("/")[-1]
        )
        self._queued += mid not in batch
        batch[mid] = (
            status,
            reason or "",
            basename[:512],
            int(size or 0),
            int(date or 0),
            detail or "",
        )
        if self._queued >= self.BATCH_SIZE:
            self.flush()

    def _save(self, db, history, batch):
        run = self._run(db, history)[0]
        # A retry can change a previous outcome. Read only the affected keys
        # and adjust the four counters in the same transaction as the rows.
        delta = Counter(row[0] for row in batch.values())
        marks = ",".join("?" for _ in batch)
        delta.subtract(
            status
            for (status,) in db.execute(
                f"SELECT status FROM download_results WHERE run=? AND mid IN ({marks})",
                (run, *batch),
            )
        )
        db.executemany(
            """INSERT INTO download_results
               (run,mid,status,reason,name,size,posted,detail) VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(run,mid) DO UPDATE SET
                 status=excluded.status, reason=excluded.reason, name=excluded.name,
                 size=excluded.size, posted=excluded.posted, detail=excluded.detail""",
            (
                (
                    run,
                    mid,
                    status,
                    reason,
                    "" if self._hidden else name,
                    size,
                    date,
                    detail,
                )
                for mid, (status, reason, name, size, date, detail) in batch.items()
            ),
        )
        db.execute(
            """UPDATE download_runs SET saved=saved+?,filtered=filtered+?,
               existing=existing+?,failed=failed+?,touched=? WHERE id=? AND owner=?""",
            (*(delta[k] for k in _STATUSES), int(time()), run, self.owner),
        )

    def flush(self):
        self._check_client()
        if self._queued:
            with self._access(write=True) as db:
                for history, batch in self._pending.items():
                    self._save(db, history, batch)
            self._pending.clear()
            self._queued = 0
        self._cleanup()

    @staticmethod
    def _summary(row):
        (
            _,
            history,
            peer,
            channel,
            chat_id,
            source,
            expr,
            scope,
            created,
            msg,
            *counts,
        ) = row
        task = dict(
            history=history,
            peer=peer,
            channel=channel,
            chatId=chat_id,
            source=source,
            filter=expr,
            range=scope,
            created=created,
            results=dict(zip(_STATUSES, counts)),
        )
        if scope == "one":
            task["msg"] = msg or 0
        return task

    def get(self, history):
        self.flush()
        with self._access() as db:
            return self._summary(self._run(db, history))

    def counts(self, history):
        return self.get(history)["results"]

    def list_tasks(self, offset=0, limit=20):
        self.flush()
        with self._access() as db:
            total = db.execute(
                "SELECT COUNT(*) FROM download_runs WHERE owner=?", (self.owner,)
            ).fetchone()[0]
            rows = db.execute(
                f"""SELECT {_RUN} FROM download_runs WHERE owner=?
                    ORDER BY id DESC LIMIT ? OFFSET ?""",
                (self.owner, *_bounds(offset, limit)),
            )
            return dict(items=[self._summary(row) for row in rows], total=total)

    def _item(self, row):
        mid, name, size, date, reason, detail, status = row
        return dict(
            id=mid,
            name="" if self._hidden else name,
            bytes=size,
            date=date,
            reason=reason,
            detail=detail,
            status=status,
        )

    def page(self, history, status, reason="", query="", offset=0, limit=30):
        if status not in _STATUSES:
            raise WebError("invalid_task")
        self.flush()
        with self._access() as db:
            run = self._run(db, history)[0]
            where = "run=? AND status=?"
            args = [run, status]
            query = query.strip()
            if query:
                # instr treats '%' and '_' literally, unlike LIKE. A hidden
                # historic filename must not be discoverable via search either.
                tests = ["instr(CAST(mid AS TEXT),?)"]
                args.append(query.removeprefix("#") or query)
                if not self._hidden:
                    tests.append("instr(lower(name),lower(?))")
                    args.append(query)
                where += " AND (" + " OR ".join(tests) + ")"
            reasons = dict(
                db.execute(
                    f"""SELECT reason,COUNT(*) FROM download_results
                    WHERE {where} GROUP BY reason""",
                    args,
                )
            )
            if reason:
                where += " AND reason=?"
                args.append(reason)
            rows = db.execute(
                f"""SELECT {_ITEM} FROM download_results WHERE {where}
                    ORDER BY mid DESC LIMIT ? OFFSET ?""",
                (*args, *_bounds(offset, limit)),
            )
            return dict(
                items=[self._item(row) for row in rows],
                reasons=reasons,
                total=reasons.get(reason, 0) if reason else sum(reasons.values()),
            )

    def lookup(self, history, mid):
        self.flush()
        with self._access() as db:
            run = self._run(db, history)[0]
            row = db.execute(
                f"SELECT {_ITEM} FROM download_results WHERE run=? AND mid=?",
                (run, mid),
            ).fetchone()
            if row is None:
                raise WebError("history_not_found", 404)
            return self._item(row)

    def clear(self, history):
        self.flush()
        with self._access(write=True) as db:
            self._delete(db, self._run(db, history)[0])

    def close(self):
        if not self._closed:
            self.flush()
            self._closed = True
