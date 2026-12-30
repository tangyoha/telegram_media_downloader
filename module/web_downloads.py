"""Durable intent for Web downloads: local single messages and whole channels.

The Rust worker owns part maps and final file verification. These tables only
say what to ask for again. Paused byte counts are for display only.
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
from module.progress import Progress, task_key
from module.web_login import WebError
from module.web_settings import peer
from module.forum_topics import archive_spec, valid_archive


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).digest()


def task_fingerprint(spec: dict) -> bytes:
    """Normalize only the route. Topic, range, method and request kind stay distinct."""
    values = dict(spec)
    # Following a channel or not, it is the same task.
    values.pop("follow", None)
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
        if self.source is None:
            self.store.update(self.token, source=fingerprint)
            self.source = fingerprint
        elif self.source != fingerprint:
            self.block("recovery_changed")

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
            "INSERT INTO web_download_keys(owner,request_key,token) VALUES(?,?,?)",
            ((self.owner, key, token) for key in keys),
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
                "SELECT token FROM web_download_keys WHERE owner=? AND request_key=?",
                (self.owner, key),
            ).fetchone()
        except sqlite3.Error as exc:
            logger.error("Web download journal read failed ({})", type(exc).__name__)
            raise WebError("recovery_storage", 503) from None
        return row[0] if row else None

    def add_key(self, token, key):
        with self._write():
            self._add_keys(token, (key,))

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
                       source=NULL,output=NULL,blocked=NULL WHERE owner=? AND token=?""",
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
        if not values or not values.keys() <= {"source", "output", "blocked"}:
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
                          source,output,blocked,done,total FROM web_downloads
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
            ) in rows:
                try:
                    # A filter and an archive fit in this. Larger rows are not ours.
                    spec = (
                        json.loads(raw)
                        if isinstance(raw, str) and len(raw) <= 26000
                        else None
                    )
                    valid = (
                        _valid_request(spec)
                        and fp in (digest(spec), task_fingerprint(spec))
                        and type(tries) is int
                        and 0 <= tries < 2**31
                        and paused in (0, 1)
                        and held in (0, 1)
                        and blocked in (None, "recovery_changed", "recovery_limit")
                        and (output is None or source is not None)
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
                # v3.0.2 requests have no archive. Give them the default one, so
                # that the same request finds this task again.
                if "archive" not in spec:
                    spec["archive"] = archive_spec(self.app)
                fingerprint = task_fingerprint(spec)
                if not self.local or saved not in (policy, _policy(self.app, spec["archive"])):
                    blocked = "recovery_changed"
                # Older workers could persist several spellings of one route.
                # Coalesce before starting producers or updating the unique index.
                previous = restored.get(fingerprint)
                if previous:
                    previous.paused |= bool(paused or held)
                    previous.tries = max(previous.tries, tries)
                    if (previous.source, previous.output) != (source, output):
                        previous.blocked = "recovery_changed"
                    elif blocked == "recovery_changed" or not previous.blocked:
                        previous.blocked = blocked
                    self.db.execute(
                        "UPDATE web_download_keys SET token=? WHERE owner=? AND token=?",
                        (previous.token, self.owner, token),
                    )
                    self._delete(token)
                    continue
                restored[fingerprint] = PendingDownload(
                    self, token, spec, tries, bool(paused or held), source, output, blocked,
                    (done, total) if (paused or held) and _valid_progress(done, total) else None,
                )

            for fingerprint, pending in restored.items():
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
                "SELECT request_key,token FROM web_download_keys WHERE owner=? ORDER BY rowid",
                (self.owner,),
            ).fetchall()
        return list(restored.values()), keys


@dataclass
class SavedChannel:
    """A whole channel on the task list. Its progress says where it stands."""

    token: str
    spec: dict
    progress: Progress
    paused: bool = False
    # Read to the end. It starts again only when the user asks, or when it follows the channel.
    done: bool = False


def _valid_channel(spec):
    return (
        isinstance(spec, dict)
        and (spec.get("kind"), spec.get("range")) == ("download", "channel")
        and type(spec.get("msg")) is int
        and 0 <= spec["msg"] < 2**31
        and peer(spec.get("peer")) == spec["peer"]
        and valid_archive(spec.get("archive"))
        and isinstance(spec.get("filter", ""), str)
        and type(spec.get("follow", False)) is bool
    )


class WebChannels:
    """Whole-channel downloads. Each one stays on the list until the user removes it."""

    def __init__(self, downloads: WebDownloads) -> None:
        self._write, self.db, self.owner = downloads._write, downloads.db, downloads.owner
        with self._write():
            self.db.execute("""CREATE TABLE IF NOT EXISTS web_channels(
                owner INTEGER NOT NULL, token TEXT NOT NULL, spec TEXT NOT NULL,
                paused INTEGER NOT NULL DEFAULT 0, global_pause INTEGER NOT NULL DEFAULT 0,
                done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(owner, token))""")

    def _open(self, token: str, spec: dict, **state: bool) -> SavedChannel:
        progress = Progress(self.db, task_key(self.owner, "channel", token), spec["msg"])
        return SavedChannel(token, spec, progress, **state)

    def add(self, token: str, spec: dict) -> SavedChannel:
        held = get_download_state() == DownloadState.StopDownload
        with self._write():
            self.db.execute(
                "INSERT INTO web_channels(owner,token,spec,global_pause) VALUES(?,?,?,?)",
                (self.owner, token, json.dumps(spec, sort_keys=True), int(held)),
            )
            return self._open(token, spec)

    def update(self, token: str, **values: object) -> None:
        columns = ",".join(f"{name}=?" for name in values)
        with self._write():
            self.db.execute(
                f"UPDATE web_channels SET {columns} WHERE owner=? AND token=?",
                (*values.values(), self.owner, token),
            )

    def hold(self, paused: bool) -> None:
        """Remember a pause of the whole queue."""
        with self._write():
            self.db.execute(
                "UPDATE web_channels SET global_pause=? WHERE owner=?", (int(paused), self.owner)
            )

    def remove(self, channel: SavedChannel) -> None:
        with self._write():
            self.db.execute(
                "DELETE FROM web_channels WHERE owner=? AND token=?", (self.owner, channel.token)
            )
            channel.progress.remove()
        # A stopped task may still have a request in flight. It must not write again.
        channel.progress.closed = True

    def restore(self) -> list[SavedChannel]:
        """After a restart, a pause of the whole queue is a pause of each task."""
        result = []
        with self._write():
            self.db.execute(
                "UPDATE web_channels SET paused=MAX(paused,global_pause),global_pause=0 WHERE owner=?",
                (self.owner,),
            )
            for token, raw, paused, done in self.db.execute(
                "SELECT token,spec,paused,done FROM web_channels WHERE owner=? ORDER BY rowid",
                (self.owner,),
            ).fetchall():
                try:
                    spec = json.loads(raw)
                    valid = _valid_channel(spec)
                except (ValueError, TypeError, ConfigError, RecursionError):
                    valid = False
                if valid:
                    result.append(self._open(token, spec, paused=bool(paused), done=bool(done)))
                else:
                    logger.warning("Ignored invalid local Web channel record")
        return result
