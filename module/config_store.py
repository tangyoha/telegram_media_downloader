"""Single-instance YAML edits. Keep runtime defaults outside the source document."""

import copy
import hashlib
import threading
from pathlib import Path

from module.config_yaml import ConfigError, chat_rules, config_yaml, peer_key
from module.mounted_yaml import read_yaml_bytes
from module.state_files import atomic_yaml


class Conflict(ConfigError):
    """A user edit must be rebased onto the latest document."""


def _revision(raw):
    return hashlib.sha256(raw).hexdigest()


def _rows(doc):
    rules = chat_rules(doc)
    if doc.get("chat_id") is not None:
        return {peer_key(doc["chat_id"]): doc}
    return {peer_key(row["chat_id"]): row for row in rules}


def _scope(row):
    return tuple(
        row.get(k)
        for k in (
            "download_filter",
            "end_message_id",
            "limit",
            "upload_telegram_chat_id",
        )
    )


class ConfigStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.source = {}
        self.path = None
        self.loaded = False

    def bind(self, path, document):
        with self.lock:
            self.path = path
            self.source = copy.deepcopy(document)

    def read(self, path):
        with self.lock:
            raw = read_yaml_bytes(path)
            try:
                doc = config_yaml().load(raw.decode("utf-8-sig").replace("\r\n", "\n"))
            except Exception:
                raise ConfigError("Cannot parse config.yaml") from None
            if not isinstance(doc, dict) or not doc:
                raise ConfigError("Expected a non-empty mapping in config.yaml")
            self.loaded = True
            return doc, _revision(raw)

    @staticmethod
    def _check(path, revision):
        if _revision(read_yaml_bytes(path)) != revision:
            raise Conflict("Configuration was changed on disk")

    def change(self, path, revision, apply):
        """Run a validated change against fresh bytes, never against the live app."""
        with self.lock:
            doc, current = self.read(path)
            if revision != current:
                raise Conflict("Configuration was changed on disk")
            before = copy.deepcopy(doc)
            apply(doc)
            if doc == before:
                return before, current, False
            self._check(path, current)
            atomic_yaml(config_yaml(), doc, path)
            doc, current = self.read(path)
            return doc, current, True

    def checkpoint(self, path, fallback, cursors, language, persist, write):
        """Called under lock after data.yaml has been persisted.

        Keep manual edits. A changed source scope or intentionally rewound
        cursor belongs to the next run. Never reuse a row's old list index.
        """
        from_disk = bool(path and Path(path).is_file())
        if from_disk:
            doc, revision = self.read(path)
        elif self.loaded:
            raise Conflict("Configuration file was removed")
        else:
            # Also support callers using assign_config() to create a file.
            doc, revision = copy.deepcopy(fallback), None
        baseline = self.source if self.path is not None else copy.deepcopy(fallback)
        source, rows = _rows(baseline), _rows(doc)
        dirty = False
        cleared = []
        for peer, row in rows.items():
            if peer not in source:
                continue
            old = source[peer]
            current = row.get("last_read_message_id", 0)
            if (
                type(current) is not int
                or current != old.get("last_read_message_id", 0)
                or _scope(old) != _scope(row)
            ):
                continue
            if cursors.get(peer, 0) > current:
                row["last_read_message_id"] = cursors[peer]
                dirty = True
            if "ids_to_retry" in row and row["ids_to_retry"] == old.get("ids_to_retry"):
                row.pop("ids_to_retry")
                cleared.append(old)
                dirty = True
        if (
            # A legacy single-chat document is itself the scoped row above.
            # Never clear its retries when the cursor or scope was edited.
            doc.get("chat_id") is None
            and "ids_to_retry" in doc
            and doc["ids_to_retry"] == baseline.get("ids_to_retry")
            and set(source) == set(rows)
        ):
            doc.pop("ids_to_retry")
            cleared.append(baseline)
            dirty = True
        if (
            language
            and doc.get("language") == baseline.get("language")
            and language != doc.get("language")
        ):
            doc["language"] = language
            dirty = True
        if persist and (dirty or not from_disk):
            if revision is not None:
                self._check(path, revision)
            write(doc)
            for previous in cleared:
                previous.pop("ids_to_retry", None)
            for peer, row in rows.items():
                if (
                    peer in source
                    and peer in cursors
                    and row.get("last_read_message_id") == cursors[peer]
                    and _scope(source[peer]) == _scope(row)
                ):
                    source[peer]["last_read_message_id"] = cursors[peer]
            if language and doc.get("language") == language:
                baseline["language"] = language
        return doc
