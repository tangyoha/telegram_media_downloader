"""Crash recovery for YAML files mounted individually in a container."""

import errno
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module import mounted_yaml as recovery
from module import state_files
from module.config_yaml import config_yaml


class MountedYamlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, TMD_CONTAINER="0"))
        self.path = Path(tmp.name) / "config.yaml"
        self.old = b"\xef\xbb\xbfchat: []\r\n# preserve my settings\r\n"
        self.new = b"web_port: 6000\n"
        self.path.write_bytes(self.old)
        self.marker = recovery._marker(self.path.resolve())

    def tear(self, count):
        with self.path.open("r+b") as writer:
            recovery._prepare(self.marker, writer, self.old, self.new)
            writer.write(self.new[:count])

    def test_shorter_longer_and_already_committed(self):
        for new in (self.new, b"chat: []\n# " + b"x" * 100):
            self.new = new
            for n in (0, 1, 9, len(new)):
                with self.subTest(size=len(new), prefix=n):
                    self.path.write_bytes(self.old)
                    self.tear(n)
                    expected = new if self.path.read_bytes() == new else self.old
                    for _ in range(2):
                        self.assertEqual(recovery.read_yaml_bytes(self.path), expected)
                    self.assertFalse(self.marker.exists())
        self.path.write_bytes(self.old)
        self.tear(5)
        self.path.write_bytes(self.new)
        self.assertEqual(recovery.read_yaml_bytes(self.path), self.new)
        self.assertFalse(self.marker.exists())

    def test_conflict_corrupt_record_and_rollback_failure_stay_recoverable(self):
        self.tear(7)
        original = self.marker.read_bytes()
        partial = self.path.read_bytes()
        self.path.write_bytes(b"manual: true\n")
        with self.assertRaisesRegex(OSError, "edited"):
            recovery.read_yaml_bytes(self.path)
        self.assertEqual(self.path.read_bytes(), b"manual: true\n")
        self.path.write_bytes(partial)
        self.marker.write_bytes(original[:-1])
        with self.assertRaisesRegex(OSError, "Invalid"):
            recovery.read_yaml_bytes(self.path)
        self.assertEqual(self.path.read_bytes(), partial)
        self.marker.write_bytes(original)
        with patch.object(recovery.os, "fsync", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                recovery.read_yaml_bytes(self.path)
        self.assertTrue(self.marker.exists())
        self.assertEqual(recovery.read_yaml_bytes(self.path), self.old)
        self.assertFalse(self.marker.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX file locks")
    def test_live_writer_is_not_a_crash(self):
        with recovery.mounted_write(self.path, self.old, self.new) as writer:
            writer.write(self.new[:4])
            with self.assertRaises(BlockingIOError):
                recovery.read_yaml_bytes(self.path)
            self.assertTrue(self.marker.exists())
            self.assertEqual(self.marker.stat().st_mode & 0o077, 0)
            writer.write(self.new[4:])
        self.assertEqual(recovery.read_yaml_bytes(self.path), self.new)

    def test_disk_full_during_overwrite_does_not_publish_torn_yaml(self):
        fs = SimpleNamespace(
            name="posix",
            replace=Mock(side_effect=OSError(errno.EBUSY, "mount")),
            fsync=os.fsync,
            unlink=os.unlink,
        )

        def fail(src, dst):
            dst.write(src.read(9))
            raise OSError(errno.ENOSPC, "full")

        with patch.object(state_files, "os", fs):
            with patch.object(state_files.shutil, "copyfileobj", side_effect=fail):
                with self.assertRaises(OSError):
                    state_files.atomic_yaml(
                        config_yaml(), {"web_port": 6000}, self.path
                    )
            self.assertEqual(self.path.read_bytes(), self.old)
            state_files.atomic_yaml(config_yaml(), {"web_port": 6000}, self.path)
        self.assertEqual(self.path.read_bytes(), b"\xef\xbb\xbfweb_port: 6000\r\n")
        self.assertFalse(self.marker.exists())
