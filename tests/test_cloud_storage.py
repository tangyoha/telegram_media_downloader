"""Synthetic file trees and workers, no external remote or configuration."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile

from module.app import Application
from module.cloud_drive import CloudDrive, CloudDriveConfig, _UploadResult


class CloudStorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "downloads" / "folder with spaces" / "report & 1.zip"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"safe")
        self.cfg = CloudDriveConfig(enable_upload_file=True, remote_dir="test:/archive")

    async def upload(self, *, progress_callback: Mock | None = None) -> bool:
        return await CloudDrive.upload_file(
            self.cfg,
            str(self.root / "downloads"),
            str(self.path),
            progress_callback=progress_callback,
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
                self.assertFalse(Path(run.call_args.args[-2]).exists())
                with ZipFile(copied) as archive:
                    self.assertEqual(archive.namelist(), [self.path.name])
                    self.assertEqual(archive.read(self.path.name), b"original")
            else:
                self.assertEqual(copied.read_bytes(), b"original")
            self.assertEqual(self.path.read_bytes(), b"original")
            self.assertEqual(sibling.read_bytes(), b"safe")

    async def test_skipped_sibling_zip_keeps_both_local_files(self) -> None:
        sibling = self.path
        self.path = sibling.with_suffix(".bin")
        self.path.write_bytes(b"safe")
        with ZipFile(sibling, "w") as archive:
            archive.writestr(self.path.name, b"else")
        existing = sibling.read_bytes()
        self.cfg.remote_dir = str(self.root / "downloads")
        self.cfg.before_upload_file_zip = True
        self.cfg.after_upload_file_delete = False
        skipped = self.finished(0, transfers=0, bytes=0, totalBytes=0)
        metadata = self.reply(
            {
                "Size": len(existing),
                "Hashes": {"sha256": hashlib.sha256(existing).hexdigest()},
            }
        )
        with patch(
            "asyncio.create_subprocess_exec", side_effect=[skipped, metadata]
        ) as run:
            self.assertFalse(await self.upload())
        copy, verify = run.call_args_list
        self.assertEqual(copy.args[1], "copyto")
        self.assertIn("--ignore-existing", copy.args)
        self.assertEqual(Path(copy.args[-1]), sibling)
        self.assertEqual(verify.args[1], "lsjson")
        self.assertFalse(Path(copy.args[-2]).exists())
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertEqual(sibling.read_bytes(), existing)
        self.assertEqual(self.cfg.total_upload_success_file_count, 0)

    async def test_compression_failure_discards_only_the_temporary_zip(self) -> None:
        self.cfg.before_upload_file_zip = True
        self.cfg.after_upload_file_delete = False
        with (
            patch.object(
                ZipFile, "write", autospec=True, side_effect=OSError("disk full")
            ) as write,
            patch("asyncio.create_subprocess_exec") as run,
        ):
            self.assertFalse(await self.upload())
        write.assert_called_once()
        run.assert_not_awaited()
        self.assertFalse(Path(write.call_args.args[0].filename).exists())
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertEqual(self.cfg.total_upload_success_file_count, 0)

    async def test_cleanup_requires_opt_in_at_start_and_finish(self) -> None:
        async def verified(*args: object, **kwargs: object) -> _UploadResult:
            self.cfg.after_upload_file_delete = not self.cfg.after_upload_file_delete
            return _UploadResult.INDEPENDENT

        for initial in (False, True):
            self.path.write_bytes(b"safe")
            self.cfg.after_upload_file_delete = initial
            with (
                self.subTest(initial=initial),
                patch("module.cloud_drive._rclone", side_effect=verified),
            ):
                self.assertTrue(await self.upload())
                self.assertIs(self.cfg.after_upload_file_delete, not initial)
                self.assertEqual(self.path.read_bytes(), b"safe")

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
        return CloudStorageTests.output(json.dumps(payload).encode(), code)

    @staticmethod
    def output(payload: bytes, code: int = 0) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=code,
            communicate=AsyncMock(return_value=(payload, None)),
        )

    async def test_dry_run_never_cleans_or_counts_a_transfer(self) -> None:
        self.cfg.after_upload_file_delete = True
        with patch.dict(os.environ, {"RCLONE_DRY_RUN": "true"}):
            with patch("asyncio.create_subprocess_exec") as run:
                for zipped in (False, True):
                    self.cfg.before_upload_file_zip = zipped
                    self.assertFalse(await self.upload())
                run.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"safe")
        self.assertEqual(self.cfg.total_upload_success_file_count, 0)

    async def test_transfer_stats_alone_cannot_authorize_cleanup(self) -> None:
        self.cfg.after_upload_file_delete = True
        for metadata in (
            {},
            {"Size": 3},
            {"Size": 4, "IsDir": True},
            {"Size": 4, "Hashes": {"sha256": hashlib.sha256(b"else").hexdigest()}},
        ):
            with (
                self.subTest(metadata=metadata),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[self.finished(0), self.reply(metadata)],
                ) as run,
            ):
                self.assertFalse(await self.upload())
                self.assertEqual(run.call_args.args[1], "lsjson")
                self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_invalid_counts_cannot_be_repaired_by_matching_metadata(self) -> None:
        self.cfg.after_upload_file_delete = True
        digest = hashlib.sha256(b"safe").hexdigest()
        for counts in (
            {"bytes": 3},
            {"bytes": 8.5},
            {"transfers": True},
            {"transfers": 2},
            {"errors": 1},
            {"fatalError": True},
        ):
            self.path.write_bytes(b"safe")
            with (
                self.subTest(counts=counts),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        self.finished(0, **counts),
                        self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
                    ],
                ),
            ):
                self.assertFalse(await self.upload())
                self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_no_check_dest_cannot_override_ignore_existing(self):
        with (
            patch.dict(os.environ, {"RCLONE_NO_CHECK_DEST": "true"}),
            patch(
                "asyncio.create_subprocess_exec", return_value=self.finished(0)
            ) as run,
        ):
            self.assertTrue(await self.upload())
            self.assertIn("--ignore-existing", run.call_args.args)
            self.assertIn("--no-check-dest=false", run.call_args.args)

    async def test_only_a_new_copy_allows_deletion(self) -> None:
        good = {"sha256": hashlib.sha256(b"safe").hexdigest()}
        bad = {"sha256": hashlib.sha256(b"else").hexdigest()}
        for copied, sent, hashes, cleanup, ok, deleted in (
            (1, 4, {}, True, True, True),  # Encrypted remotes have no hash.
            (1, 8, {}, True, True, True),  # Retries and chunks send more bytes.
            (1, 4, bad, True, False, False),
            # The remote may be showing the original itself.
            (0, 0, good, True, True, False),
            (0, 0, good, False, True, False),
            (0, 0, bad, True, False, False),
            (0, 0, {}, True, False, False),
        ):
            self.path.write_bytes(b"safe")
            self.cfg.after_upload_file_delete = cleanup
            before = self.cfg.total_upload_success_file_count
            with (
                self.subTest(copied=copied, sent=sent, hashes=hashes, cleanup=cleanup),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        self.finished(0, transfers=copied, bytes=sent, totalBytes=sent),
                        self.reply({"Size": 4, "Hashes": hashes}),
                    ],
                ) as run,
            ):
                self.assertEqual(await self.upload(), ok)
                self.assertEqual(run.call_args.args[1], "lsjson")
                self.assertEqual(self.path.exists(), not deleted)
                self.assertEqual(self.cfg.total_upload_success_file_count, before + ok)

    async def test_existing_file_in_a_local_folder_keeps_the_original(self) -> None:
        """A mount can show the original as a different file."""
        self.cfg.remote_dir = str(self.root / "backup")
        self.cfg.after_upload_file_delete = True
        copy = self.root / "backup" / self.path.relative_to(self.root / "downloads")
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"safe")
        digest = hashlib.sha256(b"safe").hexdigest()
        with patch(
            "asyncio.create_subprocess_exec",
            side_effect=[
                self.finished(0, transfers=0, bytes=0, totalBytes=0),
                self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
            ],
        ):
            self.assertTrue(await self.upload())
        self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_final_exit_wins_over_full_progress(self) -> None:
        def fail(*args: str, **kwargs: object) -> SimpleNamespace:
            size = Path(args[-2]).stat().st_size
            return self.finished(9, bytes=size, totalBytes=size)

        for cleanup in (False, True):
            for zipped in (False, True):
                self.cfg.after_upload_file_delete = cleanup
                self.cfg.before_upload_file_zip = zipped
                with (
                    self.subTest(cleanup=cleanup, zipped=zipped),
                    patch("asyncio.create_subprocess_exec", side_effect=fail) as run,
                ):
                    progress = Mock()
                    self.assertFalse(await self.upload(progress_callback=progress))
                    progress.assert_called_once()
                    self.assertEqual(progress.call_args.args[2], "100")
                    run.assert_awaited_once()
                    payload, target = run.call_args.args[-2:]
                    self.assertEqual(
                        target, "test:/archive/folder with spaces/report & 1.zip"
                    )
                    if zipped:
                        self.assertFalse(Path(payload).exists())
                    else:
                        self.assertEqual(Path(payload), self.path.resolve())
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
