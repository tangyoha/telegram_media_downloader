"""Durable intent for local, one-message Web downloads only.

The Rust worker owns part maps and final file verification. This table only
says what to ask for again. Paused byte counts are for display only.
"""

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from module.config_yaml import ConfigError, peer_key
from module.download_stat import DownloadState, get_download_state
from module.user_client import configured_peer_pin
from module.web_login import WebError
from module.web_settings import peer
from module.forum_topics import archive_spec, valid_archive


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).digest()


def task_fingerprint(spec: dict) -> bytes:
    """Normalize only the route. Topic, range, method and request kind stay distinct."""
    values = dict(spec)
    for key in ("peer", "dest"):
        if key in values:
            values[key] = peer_key(values[key])
    return digest(values)


def _path(name):
    path = Path(name).absolute()
    return (os.path.normcase(str(path)), os.path.normcase(str(path.resolve())))


def _policy(app, archive=None):
    # A Web task can already use a newly saved archive while the running
    # process still has the previous global defaults.
    order = archive["order"] if archive else getattr(app, "file_path_prefix", None)
    return digest(
        [
            _path(getattr(app, "save_path", ".")),
            # Preserve pre-topic recovery digests for unchanged installations.
            *([(archive or archive_spec(app))["mode"]] if order and "topic" in order else []),
            order,
            *[
                getattr(app, name, None)
                for name in (
                    "file_name_prefix",
                    "file_name_prefix_split",
                    "date_format",
                    "enable_download_txt",
                    "media_types",
                    "file_formats",
                )
            ],
        ]
    )


def _valid_request(spec):
    fields = {"kind", "peer", "msg", "end"}
    return (
        isinstance(spec, dict)
        and fields <= set(spec) <= fields | {"topic", "filter", "archive"}
        and ("archive" not in spec or valid_archive(spec["archive"]))
        and ("filter" not in spec or (
            isinstance(spec["filter"], str) and 0 < len(spec["filter"]) <= 2048
        ))
        and spec["kind"] == "download"
        and peer(spec["peer"]) == spec["peer"]
        and all(type(spec[k]) is int and 0 < spec[k] < 2**31 for k in ("msg", "end"))
        and spec["msg"] == spec["end"]
        and (
            "topic" not in spec
            or type(spec["topic"]) is int
            and 0 < spec["topic"] < 2**31
        )
    )


def _restore_request(raw, fingerprint):
    if not isinstance(raw, str) or len(raw) > 26000:
        return None
    spec = json.loads(raw)
    if not isinstance(spec, dict) or fingerprint not in (digest(spec), task_fingerprint(spec)):
        return None
    # Early Web defaults inherited repeated folder names from hand-written
    # YAML. Verify the original record before repairing just that legacy shape.
    archive = spec.get("archive")
    if isinstance(archive, dict) and isinstance(archive.get("order"), list):
        archive["order"] = list(dict.fromkeys(archive["order"]))
    return spec if _valid_request(spec) else None


def _valid_progress(done, total):
    return type(done) is int and type(total) is int and 0 < done <= total < 2**63


@dataclass
class PendingDownload:
    store: "WebDownloads"
    token: int
    spec: dict
    tries: int
    paused: bool
    source: bytes | None = None
    output: bytes | None = None
    blocked: str | None = None
    last_progress: tuple[int, int] | None = None
    resolved_peer: int | None = None

    def pin_source(self, chat_id, message):
        media = getattr(message, "media_info", None)
        fingerprint = digest(
            [
                chat_id,
                message.id,
                getattr(getattr(message, "chat", None), "title", None),
                getattr(message, "original_text", None),
                None
                if media is None
                else [
                    media.kind,
                    media.media_id,
                    media.file_size,
                    media.file_name,
                ],
            ]
        )
        if self.source not in (None, fingerprint) or self.resolved_peer not in (None, chat_id):
            self.block("recovery_changed")
        if self.source is None or self.resolved_peer is None:
            self.store.update(self.token, source=fingerprint, resolved_peer=chat_id)
            self.source = fingerprint
            self.resolved_peer = chat_id

    def pin_output(self, path):
        fingerprint = digest(_path(path))
        if self.output is None:
            self.store.update(self.token, output=fingerprint)
            self.output = fingerprint
        elif self.output != fingerprint:
            self.block("recovery_changed")

    def block(self, reason):
        self.store.update(self.token, blocked=reason)
        self.blocked = reason
        raise WebError(reason, 409)


class WebDownloads:
    """All writes run on the app loop, without awaiting inside a transaction."""

    def __init__(self, app, client):
        self.app = app
        self.owner = client.me.id
        self.journal = client.journal
        self.closed = False
        if not self.journal or self.journal.account != self.owner:
            raise ValueError("account_mismatch")
        self.db = self.journal.db
        with self._write():
            self.db.execute("""CREATE TABLE IF NOT EXISTS web_downloads(
                token INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL,
                spec TEXT NOT NULL, fingerprint BLOB NOT NULL, policy BLOB NOT NULL,
                tries INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
                global_pause INTEGER NOT NULL, source BLOB, output BLOB, blocked TEXT,
                UNIQUE(owner, fingerprint), UNIQUE(owner, token))""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS web_download_keys(
                owner INTEGER NOT NULL, request_key BLOB NOT NULL, token INTEGER NOT NULL,
                PRIMARY KEY(owner, request_key),
                FOREIGN KEY(owner, token) REFERENCES web_downloads(owner, token)
                ON DELETE CASCADE)""")
            # An alias has its own request fingerprint even when two requests
            # share one producer. Old keys inherit the original job's spec.
            for table, field, kind in (
                ("web_downloads", "resolved_peer", "INTEGER"),
                ("web_download_keys", "request_fp", "BLOB"),
            ):
                columns = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
                if field not in columns:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {field} {kind}")

            # A separate table also works with existing journals without a backfill.
            self.db.execute("""CREATE TABLE IF NOT EXISTS web_download_progress(
                owner INTEGER NOT NULL, token INTEGER NOT NULL,
                done INTEGER NOT NULL, total INTEGER NOT NULL,
                PRIMARY KEY(owner, token),
                FOREIGN KEY(owner, token) REFERENCES web_downloads(owner, token)
                ON DELETE CASCADE)""")

    @property
    def local(self):
        drive = getattr(self.app, "cloud_drive_config", None)
        return not getattr(drive, "enable_upload_file", False)

    @property
    def running(self):
        return self.app.is_running and not self.closed

    @contextmanager
    def _write(self):
        if not self.running:
            raise WebError("not_ready", 503)
        try:
            with self.journal.transaction():
                if self.journal.account != self.owner:
                    raise WebError("account_mismatch", 409)
                yield
        except sqlite3.Error as exc:
            logger.error("Web download journal write failed ({})", type(exc).__name__)
            raise WebError("recovery_storage", 503) from None

    def _add_keys(self, token, keys):
        self.db.executemany(
            "INSERT INTO web_download_keys(owner,request_key,token,request_fp) VALUES(?,?,?,?)",
            ((self.owner, key, token, fp) for key, fp in keys),
        )
        self.db.execute(
            """DELETE FROM web_download_keys WHERE rowid IN (
                SELECT rowid FROM web_download_keys WHERE owner=?
                ORDER BY rowid DESC LIMIT -1 OFFSET 1024)""",
            (self.owner,),
        )

    def token_for(self, key):
        """Other task kinds may evict a key from memory while it is still durable."""
        try:
            row = self.db.execute(
                "SELECT token,request_fp FROM web_download_keys WHERE owner=? AND request_key=?",
                (self.owner, key),
            ).fetchone()
        except sqlite3.Error as exc:
            logger.error("Web download journal read failed ({})", type(exc).__name__)
            raise WebError("recovery_storage", 503) from None
        return row

    def add_key(self, token, key, fingerprint):
        with self._write():
            self._add_keys(token, [(key, fingerprint)])

    def _move_alias(self, pending: PendingDownload, target: PendingDownload) -> None:
        """Move even evicted keys with the fingerprint of their original request."""
        self.db.execute(
            """UPDATE web_download_keys SET token=?,request_fp=COALESCE(request_fp,?)
               WHERE owner=? AND token=?""",
            (target.token, task_fingerprint(pending.spec), self.owner, pending.token),
        )
        self._delete(pending.token)

    def join_unstarted(
        self, pending: PendingDownload, target: PendingDownload, *, resume: bool = False
    ) -> None:
        """Commit the alias and any explicit resume before waking either producer."""
        with self._write():
            self._move_alias(pending, target)
            if resume:
                self._set_pause(False, (), token=target.token)

    def _merge_restored(
        self, first: PendingDownload, second: PendingDownload
    ) -> PendingDownload:
        """Keep the best verified record. A missing pin is not a conflicting pin."""
        def evidence(item: PendingDownload) -> tuple[bool, bool, bool]:
            return item.source is not None, item.output is not None, item.last_progress is not None

        if evidence(second) > evidence(first):
            first, second = second, first
        first.paused |= second.paused
        first.tries = max(first.tries, second.tries)
        if second.blocked == "recovery_changed" or any(
            old is not None and new is not None and old != new
            for old, new in ((first.source, second.source), (first.output, second.output))
        ):
            first.blocked = "recovery_changed"
        elif not first.blocked:
            first.blocked = second.blocked
        if not first.last_progress and second.last_progress:
            first.last_progress = second.last_progress
            self.db.execute(
                "INSERT OR REPLACE INTO web_download_progress(owner,token,done,total) "
                "VALUES(?,?,?,?)",
                (self.owner, first.token, *first.last_progress),
            )
        self._move_alias(second, first)
        return first

    def create(self, spec, tries, keys=(), replace=None):
        if not self.local and not replace:
            return None
        with self._write():
            if not self.local:
                self._delete(replace.token)
                return None
            if replace:
                # Retry is new consent for the same request; keep its idempotency keys.
                result = self.db.execute(
                    """UPDATE web_downloads SET policy=?,tries=?,paused=0,global_pause=?,
                       source=NULL,output=NULL,blocked=NULL,resolved_peer=NULL
                       WHERE owner=? AND token=?""",
                    (
                        _policy(self.app, spec.get("archive")),
                        tries,
                        int(get_download_state() == DownloadState.StopDownload),
                        self.owner,
                        replace.token,
                    ),
                )
                if result.rowcount != 1:
                    raise WebError("task_changed", 409)
                self.db.execute(
                    "DELETE FROM web_download_progress WHERE owner=? AND token=?",
                    (self.owner, replace.token),
                )
                return PendingDownload(self, replace.token, spec, tries, False)
            paused = get_download_state() == DownloadState.StopDownload
            token = self.db.execute(
                """INSERT INTO web_downloads(
                   owner,spec,fingerprint,policy,tries,global_pause)
                   VALUES(?,?,?,?,?,?)""",
                (
                    self.owner,
                    json.dumps(spec, sort_keys=True),
                    task_fingerprint(spec),
                    _policy(self.app, spec.get("archive")),
                    tries,
                    int(paused),
                ),
            ).lastrowid
            if keys:
                self._add_keys(token, keys)
        return PendingDownload(self, token, spec, tries, False)

    def update(self, token, **values):
        if not values or not values.keys() <= {"source", "output", "blocked", "resolved_peer"}:
            raise ValueError("invalid_update")
        columns = ",".join(f"{k}=?" for k in values)
        with self._write():
            changed = self.db.execute(
                f"UPDATE web_downloads SET {columns} WHERE owner=? AND token=?",
                (*values.values(), self.owner, token),
            )
            if changed.rowcount != 1:
                raise WebError("task_changed", 409)

    def set_pause(
        self, paused: bool, snapshots: Iterable[tuple[int, int, int]], *, token: int | None = None
    ) -> None:
        """Commit the control and its display snapshot together, before pausing the worker."""
        with self._write():
            self._set_pause(paused, snapshots, token=token)

    def _set_pause(
        self, paused: bool, snapshots: Iterable[tuple[int, int, int]], *, token: int | None
    ) -> None:
        if token is None:
            self.db.execute(
                "UPDATE web_downloads SET global_pause=? WHERE owner=? AND blocked IS NULL",
                (int(paused), self.owner),
            )
        else:
            result = self.db.execute(
                "UPDATE web_downloads SET paused=? WHERE owner=? AND token=?",
                (int(paused), self.owner, token),
            )
            if result.rowcount != 1:
                raise WebError("task_changed", 409)
        if paused:
            self.db.executemany(
                "INSERT OR REPLACE INTO web_download_progress(owner,token,done,total) "
                "VALUES(?,?,?,?)",
                ((self.owner, key, done, total) for key, done, total in snapshots
                 if _valid_progress(done, total)),
            )
        else:
            # Resuming one pause must not release the other.
            self.db.execute(
                """DELETE FROM web_download_progress WHERE owner=? AND token IN (
                    SELECT token FROM web_downloads
                    WHERE owner=? AND paused=0 AND global_pause=0)""",
                (self.owner, self.owner),
            )

    def _delete(self, token):
        self.db.execute(
            "DELETE FROM web_downloads WHERE owner=? AND token=?", (self.owner, token)
        )

    def remove(self, token):
        with self._write():
            self._delete(token)

    def restore(self, capacity):
        """Commit local validation and pause state before starting any producers."""
        policy = _policy(self.app)
        restored = {}
        with self._write():
            rows = self.db.execute(
                """SELECT token,spec,fingerprint,policy,tries,paused,global_pause,
                          source,output,blocked,done,total,resolved_peer FROM web_downloads
                   LEFT JOIN web_download_progress USING(owner,token)
                   WHERE owner=? ORDER BY token""",
                (self.owner,),
            ).fetchall()
            for (
                token,
                raw,
                fp,
                saved,
                tries,
                paused,
                held,
                source,
                output,
                blocked,
                done,
                total,
                resolved_peer,
            ) in rows:
                try:
                    spec = _restore_request(raw, fp)
                    valid = (
                        spec is not None
                        and type(tries) is int
                        and 0 <= tries < 2**31
                        and paused in (0, 1)
                        and held in (0, 1)
                        and blocked in (None, "recovery_changed", "recovery_limit")
                        and (output is None or source is not None)
                        and (resolved_peer is None or (
                            type(resolved_peer) is int and source is not None
                            and (not isinstance(spec["peer"], int) or spec["peer"] == resolved_peer)
                        ))
                        and all(
                            type(v) is bytes and len(v) == 32
                            for v in (saved, source, output)
                            if v is not None
                        )
                    )
                except (ValueError, TypeError, ConfigError, RecursionError):
                    valid = False
                if not valid:
                    logger.warning("Ignored invalid local Web download record")
                    self._delete(token)
                    continue
                # Older requests omitted the default archive. Validate the old
                # digest before merging them with explicit history retries.
                if "archive" not in spec:
                    spec["archive"] = archive_spec(self.app)
                fingerprint = task_fingerprint(spec)
                if not self.local or saved not in (policy, _policy(self.app, spec["archive"])):
                    blocked = "recovery_changed"
                # configured_chat commits this pin before the message read.
                # It also covers older records without a resolved_peer column.
                if resolved_peer is None and isinstance(spec["peer"], str):
                    resolved_peer = configured_peer_pin(self.db, spec["peer"], "source")
                route = (
                    task_fingerprint(dict(spec, peer=resolved_peer))
                    if resolved_peer is not None else fingerprint
                )
                # Older workers could persist several spellings of one route.
                # Coalesce before starting producers or updating the unique index.
                pending = PendingDownload(
                    self, token, spec, tries, bool(paused or held), source, output, blocked,
                    (done, total) if (paused or held) and _valid_progress(done, total) else None,
                    resolved_peer,
                )
                previous = restored.get(route)
                restored[route] = self._merge_restored(previous, pending) if previous else pending

            for pending in restored.values():
                fingerprint = task_fingerprint(pending.spec)
                if not pending.blocked:
                    if capacity <= 0:
                        pending.blocked = "recovery_limit"
                    else:
                        capacity -= 1
                self.db.execute(
                    """UPDATE web_downloads SET spec=?,fingerprint=?,paused=?,global_pause=0,
                       blocked=?,tries=? WHERE owner=? AND token=?""",
                    (json.dumps(pending.spec, sort_keys=True), fingerprint,
                     int(pending.paused), pending.blocked, pending.tries, self.owner, pending.token),
                )
            keys = self.db.execute(
                "SELECT request_key,token,request_fp FROM web_download_keys WHERE owner=? ORDER BY rowid",
                (self.owner,),
            ).fetchall()
        return list(restored.values()), keys
