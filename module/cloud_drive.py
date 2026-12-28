"""provide upload cloud drive"""

import asyncio
from enum import Enum, auto
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import tempfile
from typing import Callable
from zipfile import ZipFile

from loguru import logger

from utils import platform
from utils.format import format_byte


class _UploadResult(Enum):
    FAILED = auto()
    # The target already had this file. It might be the original itself, seen
    # through an alias, a mount or a share, so this never allows a deletion.
    VERIFIED = auto()
    # A separate copy now exists.
    INDEPENDENT = auto()


def aligo_available():
    """Check the optional driver without starting its interactive client."""
    try:
        return importlib.util.find_spec("aligo") is not None
    except (ImportError, ValueError):
        return False


# pylint: disable = R0902
class CloudDriveConfig:
    """Rclone Config"""

    def __init__(
        self,
        enable_upload_file: bool = False,
        before_upload_file_zip: bool = False,
        after_upload_file_delete: bool = False,
        rclone_path: str = os.path.join(
            os.path.abspath("."), "rclone", f"rclone{platform.get_exe_ext()}"
        ),
        remote_dir: str = "",
        upload_adapter: str = "rclone",
    ):
        self.enable_upload_file = enable_upload_file
        self.before_upload_file_zip = before_upload_file_zip
        self.after_upload_file_delete = after_upload_file_delete
        self.rclone_path = rclone_path
        self.remote_dir = remote_dir
        self.upload_adapter = upload_adapter
        self.dir_cache: dict = {}  # for remote mkdir
        self.total_upload_success_file_count = 0
        self.aligo = None

    def pre_run(self):
        """pre run init aligo"""
        if self.enable_upload_file and self.upload_adapter == "aligo":
            self.aligo = None
            if not aligo_available():
                raise ImportError("aligo_unavailable")
            self.aligo = importlib.import_module("aligo").Aligo()


def _identity(path: Path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _compress(source: Path, folder: str):
    # The source itself can be a ZIP. Never open it or a sibling for writing.
    target = Path(folder, source.with_suffix(".zip").name)
    with ZipFile(target, "x") as archive:
        archive.write(source, arcname=source.name)
    return target


def _digest(path: Path, name: str = "sha256") -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, name).hexdigest()


def _matches(source: Path, metadata: dict, *, allow_size_only: bool = False) -> bool:
    size = metadata.get("Size")
    if type(size) is not int or size != source.stat().st_size or metadata.get("IsDir"):
        return False
    hashes = metadata.get("Hashes") or {}
    for name in ("sha256", "sha1"):
        if hashes.get(name):
            return _digest(source, name) == hashes[name].lower()
    return allow_size_only


async def _stat(config: CloudDriveConfig, target: str) -> dict:
    query = await asyncio.create_subprocess_exec(
        config.rclone_path,
        "lsjson",
        "--stat",
        "--hash",
        "--hash-type",
        "sha256",
        "--hash-type",
        "sha1",
        "--",
        target,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        result, _ = await query.communicate()
    finally:
        if query.returncode is None:
            try:
                query.kill()
            except ProcessLookupError:
                pass
            await query.communicate()
    return json.loads(result) or {} if query.returncode == 0 else {}


async def _copyto(
    config: CloudDriveConfig,
    path: Path,
    target: str,
    callback: Callable | None,
    args: tuple,
) -> dict:
    """Return final transfer statistics only after a successful rclone exit."""
    process = await asyncio.create_subprocess_exec(
        config.rclone_path,
        "copyto",
        "--ignore-existing",
        "--no-check-dest=false",
        "--use-json-log",
        "--stats=1s",
        "--stats-log-level",
        "NOTICE",
        "--",
        str(path),
        target,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stats = {}
    try:
        async for line in process.stdout:
            try:
                event = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(event, dict) or not isinstance(event.get("stats"), dict):
                continue
            stats = event["stats"]
            total = stats.get("totalBytes", 0)
            if callback and total:
                done = stats.get("bytes", 0)
                response = callback(
                    format_byte(done),
                    format_byte(total),
                    str(int(done * 100 / total)),
                    format_byte(stats.get("speed", 0)) + "/s",
                    str(stats.get("eta") or "-"),
                    *args,
                )
                if inspect.isawaitable(response):
                    await response
        code = await process.wait()
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()
    if code != 0 or stats.get("errors") != 0 or stats.get("fatalError"):
        return {}
    return stats


async def _rclone(
    config: CloudDriveConfig,
    path: Path,
    folder: str,
    callback: Callable | None,
    args: tuple,
    *,
    source: Path,
    cleanup: bool,
) -> _UploadResult:
    target = folder.rstrip("/") + "/" + path.name
    if os.getenv("RCLONE_DRY_RUN", "").strip().lower() not in ("", "0", "false", "f"):
        return _UploadResult.FAILED
    # A Windows drive letter is not an rclone remote. samefile also catches
    # hard links and different mount paths referring to the same local file.
    local = bool(Path(target).drive) or ":" not in target.partition("/")[0]
    if local and Path(target).exists() and Path(target).samefile(source):
        return _UploadResult.FAILED
    stats = await _copyto(config, path, target, callback, args)
    count, done = stats.get("transfers"), stats.get("bytes")
    if type(count) is not int or count not in (0, 1):
        return _UploadResult.FAILED
    copied = count == 1
    # Retries and chunked remotes can count more bytes than the file has.
    if copied and (type(done) is not int or done < path.stat().st_size):
        return _UploadResult.FAILED
    if copied and not cleanup:
        return _UploadResult.INDEPENDENT
    # Many remotes have no SHA hash. The size is enough for a file that rclone
    # has just written and checked, but not for one that was already there.
    metadata = await _stat(config, target)
    if not await asyncio.to_thread(_matches, path, metadata, allow_size_only=copied):
        return _UploadResult.FAILED
    # --ignore-existing skips every target that shows the original. A new file
    # is therefore a separate copy, whatever the type of the remote.
    return _UploadResult.INDEPENDENT if copied else _UploadResult.VERIFIED


def _aligo(config: CloudDriveConfig, path: Path, folder: str) -> _UploadResult:
    if not config.aligo:
        return _UploadResult.FAILED
    if folder not in config.dir_cache:
        directory = config.aligo.get_folder_by_path(folder)
        if not directory:
            config.aligo.create_folder(folder, check_name_mode="refuse")
            directory = config.aligo.get_folder_by_path(folder)
        if not directory:
            return _UploadResult.FAILED
        config.dir_cache[folder] = directory.file_id
    uploaded = config.aligo.upload_files(
        file_paths=[str(path)],
        parent_file_id=config.dir_cache[folder],
        check_name_mode="refuse",
    )
    if len(uploaded) == 1 and getattr(uploaded[0], "file_id", None):
        return _UploadResult.INDEPENDENT
    return _UploadResult.FAILED


class CloudDrive:
    @staticmethod
    async def upload_file(
        drive_config: CloudDriveConfig,
        save_path: str,
        local_file_path: str,
        progress_callback: Callable = None,
        progress_args: tuple = (),
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> bool:
        """Allow in-flight adapters to drain, but never clean up a stopped upload."""
        if not drive_config.enable_upload_file or not drive_config.remote_dir:
            return False
        if drive_config.upload_adapter == "aligo" and drive_config.aligo is None:
            return False
        try:
            if cancelled and cancelled():
                return False
            source = Path(local_file_path)
            if source.is_symlink() or not source.is_file():
                return False
            source = source.resolve(strict=True)
            root = Path(save_path).resolve(strict=True)
            relative = source.relative_to(root)
            original = _identity(source)
            cleanup = drive_config.after_upload_file_delete is True
            folder = (
                "/".join([drive_config.remote_dir.rstrip("/"), *relative.parent.parts])
                + "/"
            )
            with tempfile.TemporaryDirectory(prefix="tmd-upload-") as temp:
                path = source
                if drive_config.before_upload_file_zip:
                    path = await asyncio.to_thread(_compress, source, temp)
                    if cancelled and cancelled():
                        return False
                if drive_config.upload_adapter == "rclone":
                    result = await _rclone(
                        drive_config,
                        path,
                        folder,
                        progress_callback,
                        progress_args,
                        source=source,
                        cleanup=cleanup,
                    )
                elif drive_config.upload_adapter == "aligo":
                    result = await asyncio.to_thread(_aligo, drive_config, path, folder)
                else:
                    return False
            if result is _UploadResult.FAILED or _identity(source) != original:
                logger.warning(
                    "Could not verify the cloud copy or source. Original kept."
                )
                return False
            # Stop and shutdown run on this loop. Keep this check, unlink and
            # success accounting together without an intervening await.
            if cancelled and cancelled():
                return False
            if cleanup and drive_config.after_upload_file_delete is True:
                if result is _UploadResult.INDEPENDENT:
                    source.unlink()
                else:
                    logger.warning("The cloud already had this file. Original kept.")
            drive_config.total_upload_success_file_count += 1
            return True
        except Exception as exc:
            logger.error("Cloud upload failed ({})", type(exc).__name__)
            return False
