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
                        self.reply({"Name": "test", "Features": {"IsLocal": False}}),
                        self.output(b"test: drive\n"),
                    ],
                ),
            ):
                self.assertFalse(await self.upload())
                self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_ambiguous_or_overridden_cloud_type_never_authorizes_deletion(self):
        self.cfg.after_upload_file_delete = True
        digest = hashlib.sha256(b"safe").hexdigest()
        for listing, env in (
            (b"test: drive\ntest: drive\n", {}),
            (b"test: drive\ntest: sftp\n", {}),
            (b"test: drive\n", {"RCLONE_CONFIG_TEST_TYPE": "sftp"}),
        ):
            self.path.write_bytes(b"safe")
            with (
                self.subTest(listing=listing, env=env),
                patch.dict(os.environ, env),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        self.finished(0, transfers=0, bytes=0),
                        self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
                        self.reply({"Name": "test", "Features": {"IsLocal": False}}),
                        self.output(listing),
                    ],
                ),
            ):
                self.assertFalse(await self.upload())
                self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_alias_cannot_hide_a_type_conflict_behind_its_local_target(self):
        backup = self.root / "backup"
        backup.mkdir()
        (backup / self.path.name).write_bytes(b"safe")
        self.cfg.after_upload_file_delete = True
        with (
            patch.dict(os.environ, {"RCLONE_CONFIG_TEST_TYPE": "alias"}),
            patch(
                "asyncio.create_subprocess_exec",
                side_effect=[
                    self.finished(0),
                    self.reply({"Size": 4}),
                    self.reply({"Name": "local", "Root": str(backup),
                                "Features": {"IsLocal": True}}),
                    self.output(b"test: drive\ntest: drive\n"),
                ],
            ),
        ):
            self.assertFalse(await self.upload())
            self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_punctuation_in_either_environment_key_blocks_conflicting_types(self):
        from module.cloud_drive import _backend_type

        for name in ("cloud-disk", "cloud.disk"):
            for variant in (name.upper(), "CLOUD_DISK"):
                with (
                    self.subTest(name=name, variant=variant),
                    patch.dict(os.environ, {f"RCLONE_CONFIG_{variant}_TYPE": "alias"}),
                    patch(
                        "asyncio.create_subprocess_exec",
                        return_value=self.output(f"{name}: drive\n".encode()),
                    ),
                ):
                    self.assertEqual(await _backend_type(self.cfg, name), "")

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

    async def test_fresh_cloud_copy_without_sha_support(self) -> None:
        self.cfg.after_upload_file_delete = True
        backend = self.reply({"Name": "test", "Features": {"IsLocal": False}})
        with patch(
            "asyncio.create_subprocess_exec",
            side_effect=[
                self.finished(0),
                self.reply({"Size": 4, "IsDir": False}),
                backend,
                self.output(b"test: drive\n"),
            ],
        ):
            self.assertTrue(await self.upload())
        self.assertFalse(self.path.exists())

    async def test_shared_filesystem_needs_a_new_copy_before_cleanup(self) -> None:
        digest = hashlib.sha256(b"safe").hexdigest()
        for kind in ("sftp", "ftp", "smb", "webdav"):
            for fresh, cleanup in ((False, True), (False, False), (True, True)):
                self.path.write_bytes(b"safe")
                self.cfg.after_upload_file_delete = cleanup
                before = self.cfg.total_upload_success_file_count
                stats = (
                    self.finished(0)
                    if fresh
                    else self.finished(0, transfers=0, checks=0, bytes=0, totalBytes=0)
                )
                with (
                    self.subTest(kind=kind, fresh=fresh, cleanup=cleanup),
                    patch(
                        "asyncio.create_subprocess_exec",
                        side_effect=[
                            stats,
                            self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
                            self.reply(
                                {"Name": "test", "Features": {"IsLocal": False}}
                            ),
                            self.output(f"test: {kind}\n".encode()),
                        ],
                    ),
                    patch("module.cloud_drive.logger.warning") as warning,
                ):
                    ok = await self.upload()
                    self.assertEqual(self.path.exists(), not (fresh and cleanup))
                    self.assertEqual(ok, fresh or not cleanup)
                    self.assertEqual(
                        self.cfg.total_upload_success_file_count, before + ok
                    )
                    if not ok:
                        warning.assert_called_once()
                        self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_chunker_overhead_requires_verified_contents(self) -> None:
        backup = self.root / "backup"
        backup.mkdir()
        copy = backup / self.path.name
        copy.write_bytes(b"safe")
        for cleanup in (False, True):
            for contents in (None, b"else", b"safe"):
                self.path.write_bytes(b"safe")
                self.cfg.after_upload_file_delete = cleanup
                hashes = (
                    {"sha256": hashlib.sha256(contents).hexdigest()} if contents else {}
                )
                with (
                    self.subTest(cleanup=cleanup, contents=contents),
                    patch(
                        "asyncio.create_subprocess_exec",
                        side_effect=[
                            self.finished(0, bytes=8, totalBytes=8),
                            self.reply({"Size": 4, "Hashes": hashes}),
                            self.reply(
                                {
                                    "Name": "test",
                                    "Root": "/",
                                    "Features": {"IsLocal": False, "UnWrap": True},
                                }
                            ),
                            self.output(b"test: chunker\n"),
                            self.output(
                                f"[test]\ntype = chunker\nremote = {backup}\n".encode()
                            ),
                        ],
                    ),
                ):
                    self.assertEqual(await self.upload(), contents == b"safe")
                    self.assertEqual(
                        self.path.exists(), not (cleanup and contents == b"safe")
                    )
                    self.assertEqual(copy.read_bytes(), b"safe")

    async def test_chunker_index_is_not_itself_an_independent_copy(self) -> None:
        backup = self.root / "backup"
        backup.mkdir()
        index = backup / self.path.name
        digest = hashlib.sha1(b"safe").hexdigest()
        index.write_text(
            json.dumps({"ver": 1, "size": 4, "nchunks": 2, "sha1": digest})
        )
        (backup / (index.name + ".rclone_chunk.001")).write_bytes(b"sa")
        part = backup / (index.name + ".rclone_chunk.002")
        for cleanup, fresh, body, layout, ok in (
            (False, True, b"fe", "", True),
            (False, False, b"fe", "start_from = 0", True),
            (False, False, b"ke", "name_format = *.part.###", False),
            (False, False, b"f", "start_from = 0", False),
            (False, False, b"fee", "start_from = 0", False),
            (False, False, b"ke", "", False),
            (False, True, b"ke", "", False),
            (True, True, b"fe", "start_from = 0", False),
            (True, True, b"fe", "name_format = *.part.###", False),
            (True, False, None, "", False),
            (True, False, b"ke", "", False),
            (True, True, b"fe", "", True),
            (True, False, b"fe", "", True),
        ):
            self.path.write_bytes(b"safe")
            self.cfg.after_upload_file_delete = cleanup
            if body is None:
                part.unlink(missing_ok=True)
            else:
                part.write_bytes(body)
            conf = f"[test]\ntype = chunker\nremote = {backup}\n{layout}\n"
            readback = self.finished(0)
            readback.stdout = asyncio.StreamReader()
            readback.stdout.feed_data(b"sa" + (body or b""))
            readback.stdout.feed_eof()
            with (
                self.subTest(cleanup=cleanup, fresh=fresh, body=body, layout=layout),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        self.finished(0, transfers=int(fresh), bytes=8 if fresh else 0),
                        self.reply({"Size": 4, "Hashes": {"sha1": digest}}),
                        self.reply(
                            {
                                "Name": "test",
                                "Root": "/",
                                "Features": {"IsLocal": False},
                            }
                        ),
                        self.output(b"test: chunker\n"),
                        self.output(conf.encode()),
                        readback,
                    ],
                ),
            ):
                self.assertEqual(await self.upload(), ok)
                self.assertEqual(self.path.exists(), not (cleanup and ok))

    async def test_unknown_or_virtual_backend_cannot_authorize_cleanup(self) -> None:
        self.cfg.after_upload_file_delete = True
        digest = hashlib.sha256(b"safe").hexdigest()
        for listing in (b"", b"test: combine\n", b"test: memory\n", b"other: drive\n"):
            with (
                self.subTest(listing=listing),
                patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        self.finished(0),
                        self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
                        self.reply({"Name": "test", "Features": {"IsLocal": False}}),
                        self.output(listing),
                    ],
                ),
            ):
                self.assertFalse(await self.upload())
                self.assertEqual(self.path.read_bytes(), b"safe")

    async def test_virtual_root_is_not_a_physical_path(self) -> None:
        self.cfg.after_upload_file_delete = True
        other = self.root / "other"
        other.mkdir()
        copy = other / self.path.name
        digest = hashlib.sha256(b"safe").hexdigest()
        for kind in ("union", "chunker", "hasher"):
            for body in (b"else", b"safe"):
                self.path.write_bytes(b"safe")
                copy.write_bytes(body)
                if kind == "union":
                    base = f'upstreams = "{self.path.parent}" {other}'
                else:
                    base = f"remote = {other}"
                backend = self.reply(
                    {
                        "Name": "test",
                        "Root": "/",
                        "Features": {
                            "IsLocal": kind == "hasher",
                            "UnWrap": kind != "union",
                        },
                    }
                )
                with (
                    self.subTest(kind=kind, body=body),
                    patch(
                        "asyncio.create_subprocess_exec",
                        side_effect=[
                            self.finished(0, transfers=0, bytes=0),
                            self.reply({"Size": 4, "Hashes": {"sha256": digest}}),
                            backend,
                            self.output(f"test: {kind}\n".encode()),
                            self.output(f"[test]\ntype = {kind}\n{base}\n".encode()),
                        ],
                    ),
                ):
                    self.assertEqual(await self.upload(), body == b"safe")
                    self.assertEqual(self.path.exists(), body != b"safe")
                    self.assertEqual(copy.read_bytes(), body)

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
                backend = self.reply({"Name": "test", "Features": {"IsLocal": False}})
                skipped = self.finished(0, transfers=0, checks=0, bytes=0, totalBytes=0)
                self.cfg.after_upload_file_delete = cleanup
                with patch(
                    "asyncio.create_subprocess_exec",
                    side_effect=[
                        skipped,
                        query,
                        backend,
                        self.output(b"test: drive\n"),
                    ],
                ) as run:
                    self.assertEqual(await self.upload(), matches)
                self.assertEqual(run.call_args_list[1].args[1], "lsjson")
                if cleanup and matches:
                    self.assertFalse(self.path.exists())
                else:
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
