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


def chat_rows(doc):
    rules = chat_rules(doc)
    if doc.get("chat_id") is not None:
        return {peer_key(doc["chat_id"]): doc}
    return {peer_key(row["chat_id"]): row for row in rules}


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

    def checkpoint(self, path, fallback, language, persist, write, *, imported=frozenset()):
        """Save the language and drop retry lists that the journal now holds.

        Called under lock. Everything else in the file belongs to the user.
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
        source, rows = chat_rows(baseline), chat_rows(doc)
        before = copy.deepcopy(doc)
        # A list edited since it was read stays. A single-chat file is its own row.
        old = [(row, source[peer]) for peer, row in rows.items() if peer in imported and peer in source]
        if doc.get("chat_id") is None and set(rows) == set(source) and rows and set(rows) <= imported:
            old.append((doc, baseline))
        cleared = [
            (row, known) for row, known in old
            if "ids_to_retry" in row and row["ids_to_retry"] == known.get("ids_to_retry")
        ]
        for row, _ in cleared:
            row.pop("ids_to_retry", None)
        if language and doc.get("language") == baseline.get("language"):
            doc["language"] = language
        if persist and (doc != before or not from_disk):
            if revision is not None:
                self._check(path, revision)
            write(doc)
            for _, known in cleared:
                known.pop("ids_to_retry", None)
            if language and doc.get("language") == language:
                baseline["language"] = language
        return doc
