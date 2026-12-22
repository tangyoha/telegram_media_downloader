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

    def test_mount_identity_accepts_path_aliases_but_not_a_replaced_file(self):
        base = self.path.parent
        subdir = base / "folder"
        subdir.mkdir()
        paths = [subdir / ".." / self.path.name]
        if os.name == "posix":
            link = base / "alias"
            link.symlink_to(base, target_is_directory=True)
            paths.append(link / self.path.name)
        for alias in paths:
            with self.subTest(alias=alias):
                self.assertTrue(alias.samefile(self.path))
                with patch.dict(os.environ, TMD_CONTAINER="1"):
                    self.assertEqual(
                        recovery._marker(alias), recovery._marker(self.path.resolve())
                    )
                with alias.open("r+b") as writer:
                    recovery._prepare(self.marker, writer, self.old, self.new)
                    writer.write(self.new[:4])
                self.assertEqual(
                    recovery.read_yaml_bytes(self.path.resolve()), self.old
                )
                with recovery.mounted_write(alias, self.old, self.new) as writer:
                    writer.write(self.new)
                self.assertEqual(recovery.read_yaml_bytes(self.path), self.new)
                self.path.write_bytes(self.old)

        self.tear(6)
        # Keep both inodes alive and make even the contents look identical.
        torn = self.path.read_bytes()
        self.path.rename(base / "disconnected.yaml")
        self.path.write_bytes(torn)
        with self.assertRaisesRegex(recovery.RecoveryError, "changed mount"):
            recovery.read_yaml_bytes(self.path)
        self.assertEqual(self.path.read_bytes(), torn)
        self.assertTrue(self.marker.exists())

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

    def test_recovery_conflict_is_visible_without_revealing_private_bytes(self):
        from module.user_client import user_problem
        from module.web_login import Controller, WebError

        self.tear(7)
        self.path.write_bytes(b"private: value")
        with self.assertRaises(recovery.RecoveryError) as raised:
            recovery.read_yaml_bytes(self.path)
        problem = user_problem(raised.exception)
        self.assertIn("refusing to overwrite", problem)
        self.assertNotIn("private", problem)
        self.assertEqual(user_problem(OSError("private: value")), "OSError")
        controller = Controller(
            SimpleNamespace(
                config_file=str(self.path),
                store=SimpleNamespace(read=lambda path: recovery.read_yaml_bytes(path)),
            )
        )
        with patch.object(controller, "alive", return_value=True):
            with self.assertRaisesRegex(WebError, "yaml_recovery_required"):
                import asyncio

                asyncio.run(controller.dispatch("settings", "owner", {}))
        self.assertTrue(self.marker.exists())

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
        self.assertTrue(recovery._pending(self.marker))
        self.assertEqual(recovery.read_yaml_bytes(self.path), self.old)
        self.assertFalse(self.marker.exists())

    def test_interruption_during_rollback_is_safe_to_retry(self):
        self.new = b"X" * 105
        for cut, restored in ((9, 3), (81, 7), (81, len(self.old))):
            with self.subTest(cut=cut, restored=restored):
                self.tear(cut)
                torn = self.path.read_bytes()
                middle = self.old[:restored] + torn[restored:]
                self.path.write_bytes(middle)
                with self.assertRaisesRegex(OSError, "edited"):
                    recovery.read_yaml_bytes(self.path)
                self.path.write_bytes(torn)

                def crash(file, data):
                    os.write(file.fileno(), data[:restored])
                    raise OSError("interrupted rollback")

                with patch.object(recovery._MountedFile, "write", crash):
                    with self.assertRaisesRegex(OSError, "interrupted rollback"):
                        recovery.read_yaml_bytes(self.path)
                self.assertEqual(self.path.read_bytes(), middle)
                self.assertTrue(recovery._rollback(self.marker).exists())
                self.assertEqual(recovery.read_yaml_bytes(self.path), self.old)
                self.assertFalse(recovery._pending(self.marker))

    def test_short_writes_do_not_drop_bytes(self):
        output = bytearray()

        def short(data):
            output.extend(data[:3])
            return min(len(data), 3)

        self.assertEqual(recovery._write_all(short, self.new), len(self.new))
        self.assertEqual(output, self.new)
        with self.assertRaisesRegex(OSError, "no progress"):
            recovery._write_all(lambda data: 0, self.new)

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
