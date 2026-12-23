"""Synthetic file trees and workers, no external remote or configuration."""

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile

from module.app import Application
from module.cloud_drive import CloudDrive, CloudDriveConfig


class CloudStorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "downloads" / "folder with spaces" / "report & 1.zip"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"safe")
        self.cfg = CloudDriveConfig(enable_upload_file=True, remote_dir="test:/archive")

    def upload(self):
        return CloudDrive.upload_file(
            self.cfg, str(self.root / "downloads"), str(self.path)
        )

    async def test_missing_aligo_does_not_disable_web_or_delete_the_file(self):
        from module.config_yaml import ConfigError

        app = Application("", "", runtime=False)
        app.session_file_path = str(self.root / "sessions")
        app.cloud_drive_config = self.cfg
        self.cfg.upload_adapter = "aligo"
        self.cfg.after_upload_file_delete = True
        self.cfg.before_upload_file_zip = True
        app.enable_web = True
        with (
            patch("module.cloud_drive.aligo_available", return_value=False),
            patch("module.cloud_drive._compress") as compress,
        ):
            app.pre_run()
            self.assertFalse(await self.upload())
            self.assertEqual(self.path.read_bytes(), b"safe")
            self.assertEqual(self.cfg.total_upload_success_file_count, 0)
            compress.assert_not_called()
            app.enable_web = False
            with self.assertRaisesRegex(ConfigError, "aligo_unavailable"):
                app.pre_run()

    @staticmethod
    def finished(exit_code, **overrides):
        stream = asyncio.StreamReader()
        stats = {"transfers": 1, "bytes": 4, "totalBytes": 4, "errors": 0, **overrides}
        stream.feed_data(json.dumps({"stats": stats}).encode() + b"\n")
        stream.feed_eof()
        return SimpleNamespace(
            stdout=stream, returncode=exit_code, wait=AsyncMock(return_value=exit_code)
        )

    def test_delete_requires_explicit_true(self):
        app = Application("unused", "unused", "test")
        self.addCleanup(app.executor.shutdown)
        base = dict(media_types=[], file_formats={}, chat=[])
        for config, expected in [
            ({}, False),
            ({"after_upload_file_delete": True}, True),
            ({"after_upload_file_delete": False}, False),
        ]:
            app.assign_config({**base, "upload_drive": config})
            self.assertIs(app.cloud_drive_config.after_upload_file_delete, expected)
        with self.assertRaisesRegex(ValueError, "true or false"):
            app.assign_config(
                {**base, "upload_drive": {"after_upload_file_delete": "false"}}
            )

    async def test_rclone_success_keeps_original_and_sibling_zip_by_default(self):
        sibling = self.path
        self.path = sibling.with_suffix(".bin")
        self.path.write_bytes(b"original")
        copied = self.root / "uploaded"

        async def copy(*args, **kwargs):
            copied.write_bytes(Path(args[-2]).read_bytes())
            size = copied.stat().st_size
            return self.finished(0, bytes=size, totalBytes=size)

        for zipped in (False, True):
            self.cfg.before_upload_file_zip = zipped
            with patch("asyncio.create_subprocess_exec", side_effect=copy) as run:
                self.assertTrue(await self.upload())
            target = sibling.name if zipped else self.path.name
            self.assertEqual(
                run.call_args.args[-1], "test:/archive/folder with spaces/" + target
            )
            if zipped:
                with ZipFile(copied) as archive:
                    self.assertEqual(archive.namelist(), [self.path.name])
                    self.assertEqual(archive.read(self.path.name), b"original")
            else:
                self.assertEqual(copied.read_bytes(), b"original")
            self.assertEqual(self.path.read_bytes(), b"original")
            self.assertEqual(sibling.read_bytes(), b"safe")

    async def test_local_destination_must_be_a_separate_file(self) -> None:
        root = self.root / "downloads"
        other = self.root / "other"
        linked = other / self.path.relative_to(root)
        linked.parent.mkdir(parents=True)
        linked.hardlink_to(self.path)
        for folder in (root, other):
            for cleanup in (False, True):
                with self.subTest(folder=folder, cleanup=cleanup):
                    self.cfg.remote_dir = str(folder)
                    self.cfg.after_upload_file_delete = cleanup
                    with patch("asyncio.create_subprocess_exec") as run:
                        self.assertFalse(await self.upload())
                        run.assert_not_called()
                    self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertEqual(self.cfg.total_upload_success_file_count, 0)

    @staticmethod
    def reply(payload: dict, code: int = 0) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=code,
            communicate=AsyncMock(return_value=(json.dumps(payload).encode(), None)),
        )

    async def test_matching_alias_must_prove_an_independent_copy(self) -> None:
        self.cfg.after_upload_file_delete = True
        other = self.root / "backup"
        other.mkdir()
        backup = other / self.path.name
        backup.write_bytes(b"safe")
        digest = hashlib.sha256(b"safe").hexdigest()
        for folder, code, ok in (
            (self.path.parent, 0, False),
            (None, 0, False),
            (other, 1, False),
            (other, 0, True),
        ):
            with self.subTest(folder=folder, code=code):
                skipped = self.finished(0, transfers=0, checks=0, bytes=0, totalBytes=0)
                meta = self.reply({"Size": 4, "Hashes": {"sha256": digest}})
                backend = self.reply(
                    {
                        "Features": {"IsLocal": True},
                        "Root": str(folder) if folder else "",
                    },
                    code,
                )
                with patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[skipped, meta, backend],
                ) as run:
                    self.assertEqual(await self.upload(), ok)
                self.assertEqual(
                    run.call_args.args[1:],
                    ("backend", "features", "--", "test:/archive/folder with spaces/"),
                )
                self.assertEqual(self.path.exists(), not ok)
                self.assertEqual(backup.read_bytes(), b"safe")

    async def test_ignored_destination_with_zero_checks_still_requires_a_hash(self):
        for remote, cleanup, matches in (
            (b"safe", False, True),
            (b"else", True, False),
            (None, True, False),
            (b"safe", True, True),
        ):
            with self.subTest(remote=remote, cleanup=cleanup):
                self.path.write_bytes(b"safe")
                hashes = {}
                if remote is not None:
                    hashes["sha256"] = hashlib.sha256(remote).hexdigest()
                query = self.reply({"Size": 4, "Hashes": hashes})
                backend = self.reply({"Features": {"IsLocal": False}})
                skipped = self.finished(0, transfers=0, checks=0, bytes=0, totalBytes=0)
                self.cfg.after_upload_file_delete = cleanup
                with patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[skipped, query, backend],
                ) as run:
                    self.assertEqual(await self.upload(), matches)
                self.assertEqual(run.call_args_list[1].args[1], "lsjson")
                if cleanup and matches:
                    self.assertFalse(self.path.exists())
                else:
                    self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_final_exit_wins_over_full_progress(self):
        self.cfg.after_upload_file_delete = True
        with patch(
            "asyncio.create_subprocess_exec", return_value=self.finished(9)
        ) as run:
            self.assertFalse(await self.upload())
        self.assertEqual(
            run.call_args.args[-2:],
            (
                str(self.path.resolve()),
                "test:/archive/folder with spaces/report & 1.zip",
            ),
        )
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertEqual(self.cfg.total_upload_success_file_count, 0)

    async def test_replacement_is_not_deleted(self):
        self.cfg.after_upload_file_delete = True

        async def worker(*args, **kwargs):
            self.path.write_bytes(b"other")
            return self.finished(0)

        with patch("asyncio.create_subprocess_exec", side_effect=worker):
            self.assertFalse(await self.upload())
        self.assertEqual(self.path.read_bytes(), b"other")

    async def test_zip_source_and_other_sibling_are_never_overwritten(self):
        self.cfg.before_upload_file_zip = True
        self.cfg.upload_adapter = "aligo"
        active = []

        def upload(file_paths, **kwargs):
            archive = Path(file_paths[0])
            active.append(archive)
            with ZipFile(archive) as z:
                if (
                    z.namelist() != [self.path.name]
                    or z.read(self.path.name) != b"safe"
                ):
                    return []
            return [SimpleNamespace(file_id="fixture")]

        self.cfg.aligo = Mock(upload_files=upload)
        self.assertTrue(await self.upload())
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertNotEqual(active[0], self.path)
        self.assertFalse(active[0].exists())

    async def test_out_of_tree_is_rejected_before_any_upload(self):
        self.path = self.root / "private"
        self.path.write_bytes(b"safe")
        with patch("asyncio.create_subprocess_exec") as run:
            self.assertFalse(await self.upload())
            run.assert_not_called()
