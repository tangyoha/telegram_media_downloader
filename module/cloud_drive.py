"""provide upload cloud drive"""

import asyncio
import configparser
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import shlex
import tempfile
from typing import Callable
from zipfile import ZipFile

from loguru import logger

from utils import platform
from utils.format import format_byte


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


def _matches(source, metadata):
    if metadata.get("Size") != source.stat().st_size or metadata.get("IsDir"):
        return False
    hashes = metadata.get("Hashes") or {}
    for name in ("sha256", "sha1"):
        if hashes.get(name):
            with source.open("rb") as stream:
                return (
                    hashlib.file_digest(stream, name).hexdigest()
                    == hashes[name].lower()
                )
    return False


async def _rclone_output(config: CloudDriveConfig, *args: str) -> bytes:
    query = await asyncio.create_subprocess_exec(
        config.rclone_path,
        *args,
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
    return result if query.returncode == 0 else b""


async def _rclone_json(config: CloudDriveConfig, *args: str) -> dict:
    return json.loads(await _rclone_output(config, *args) or b"{}")


async def _backend_type(config: CloudDriveConfig, name: str) -> str:
    """Use resolved remote names, including aliases, without dumping credentials."""
    if name.startswith(":"):
        return name[1:]
    if name:
        remotes = await _rclone_output(config, "listremotes", "--long")
        for line in remotes.decode().splitlines():
            remote, _, kind = line.partition(":")
            if remote == name:
                return kind.strip()
    return ""


def _physical_copy(
    roots: list[str], relative: str, source: Path, path: Path, metadata: dict
) -> bool:
    """A wrapper root is virtual. Check actual files, including their contents."""
    for root in roots:
        base = Path(root.strip('"') if os.name == "nt" else root)
        if not base.is_absolute():
            continue
        candidate = base / relative / path.name
        if (
            candidate.is_file()
            and not candidate.samefile(source)
            and not candidate.samefile(path)
            and _matches(candidate, metadata)
        ):
            return True
    return False


async def _independent_remote(
    config: CloudDriveConfig, folder: str, source: Path, path: Path, metadata: dict
) -> bool:
    backend = await _rclone_json(config, "backend", "features", "--", folder)
    features = backend.get("Features", {})
    local = features.get("IsLocal")
    root = backend.get("Root")
    name = backend.get("Name", "")
    # Plain filesystem targets (including resolved aliases) use the intrinsic
    # local name. Other names can be wrappers regardless of advertised flags.
    kind = (
        "local"
        if local is True and name in ("", "local", ":local")
        else await _backend_type(config, name)
    )
    if local is True and kind == "local" and not features.get("UnWrap"):
        if not root or not Path(root).is_absolute():
            return False
        target = Path(root) / path.name
        return not target.samefile(source) and not target.samefile(path)

    # Union reports IsLocal=false even when every upstream is a local folder.
    # Hasher can report IsLocal=true with a virtual Root of "/".
    if kind in ("hasher", "chunker", "union") and not name.startswith(":"):
        # Query this wrapper alone. Never print its options or read an entire
        # configuration. A stale mapping cannot authorize deletion on its own.
        raw = await _rclone_output(config, "config", "show", "--", name)
        options = configparser.ConfigParser(interpolation=None)
        options.read_string(raw.decode())
        if options.get(name, "type", fallback="") != kind or root is None:
            return False
        if kind == "union":
            roots = shlex.split(options[name]["upstreams"], posix=os.name != "nt")
        else:
            base = options[name]["remote"]
            if not Path(base).is_absolute() and local is True:
                # A hasher may itself wrap a named alias. Let rclone resolve
                # that alias, and verify the physical file below it separately.
                inner = await _rclone_json(config, "backend", "features", "--", base)
                flags = inner.get("Features", {})
                if flags.get("IsLocal") is not True or flags.get("UnWrap"):
                    return False
                base = inner.get("Root") or ""
            roots = [base]
        return await asyncio.to_thread(
            _physical_copy, roots, root.lstrip("/"), source, path, metadata
        )
    return (
        local is False
        and bool(kind)
        and kind
        not in ("alias", "local", "combine", "union", "chunker", "hasher", "memory")
        and not features.get("UnWrap")
    )


async def _rclone(config, path, folder, callback, args, *, source: Path):
    # This is a single source file. rclone creates the remote directory.
    # File names and destination arguments must never go through a shell.
    target = folder.rstrip("/") + "/" + path.name
    if os.getenv("RCLONE_DRY_RUN", "").strip().lower() not in ("", "0", "false", "f"):
        return False
    # A Windows drive letter is not an rclone remote. samefile also catches
    # hard links and different mount paths referring to the same local file.
    local = bool(Path(target).drive) or ":" not in target.partition("/")[0]
    if local and Path(target).exists() and Path(target).samefile(source):
        return False
    process = await asyncio.create_subprocess_exec(
        config.rclone_path,
        "copyto",
        "--ignore-existing",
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
        return False
    transferred = stats.get("transfers") == 1
    if transferred:
        if stats.get("bytes") != path.stat().st_size:
            return False
        if config.after_upload_file_delete is not True:
            return True
    elif stats.get("transfers") != 0:
        return False
    # --ignore-existing can report zero checks even for an existing file.
    # A skipped destination may be a different file with the same size.
    metadata = await _rclone_json(
        config,
        "lsjson",
        "--stat",
        "--hash",
        "--hash-type",
        "sha256",
        "--hash-type",
        "sha1",
        "--",
        target,
    )
    # A dry run can report one transfer and the full byte count. Require an
    # actual object before cleanup, even after an apparently successful copy.
    hashes = metadata.get("Hashes") or {}
    if transferred and not (hashes.get("sha256") or hashes.get("sha1")):
        if metadata.get("IsDir") or metadata.get("Size") != path.stat().st_size:
            return False
    elif not await asyncio.to_thread(_matches, path, metadata):
        return False
    if local:
        return not Path(target).samefile(source) and not Path(target).samefile(path)
    return await _independent_remote(config, folder, source, path, metadata)


def _aligo(config, path, folder):
    if not config.aligo:
        return False
    if folder not in config.dir_cache:
        directory = config.aligo.get_folder_by_path(folder)
        if not directory:
            config.aligo.create_folder(folder, check_name_mode="refuse")
            directory = config.aligo.get_folder_by_path(folder)
        if not directory:
            return False
        config.dir_cache[folder] = directory.file_id
    uploaded = config.aligo.upload_files(
        file_paths=[str(path)],
        parent_file_id=config.dir_cache[folder],
        check_name_mode="refuse",
    )
    return len(uploaded) == 1 and bool(getattr(uploaded[0], "file_id", None))


class CloudDrive:
    @staticmethod
    async def upload_file(
        drive_config: CloudDriveConfig,
        save_path: str,
        local_file_path: str,
        progress_callback: Callable = None,
        progress_args: tuple = (),
    ) -> bool:
        if not drive_config.enable_upload_file or not drive_config.remote_dir:
            return False
        if drive_config.upload_adapter == "aligo" and drive_config.aligo is None:
            return False
        try:
            source = Path(local_file_path)
            if source.is_symlink() or not source.is_file():
                return False
            source = source.resolve(strict=True)
            root = Path(save_path).resolve(strict=True)
            relative = source.relative_to(root)
            original = _identity(source)
            folder = (
                "/".join([drive_config.remote_dir.rstrip("/"), *relative.parent.parts])
                + "/"
            )
            with tempfile.TemporaryDirectory(prefix="tmd-upload-") as temp:
                path = source
                if drive_config.before_upload_file_zip:
                    path = await asyncio.to_thread(_compress, source, temp)
                if drive_config.upload_adapter == "rclone":
                    ok = await _rclone(
                        drive_config,
                        path,
                        folder,
                        progress_callback,
                        progress_args,
                        source=source,
                    )
                elif drive_config.upload_adapter == "aligo":
                    ok = await asyncio.to_thread(_aligo, drive_config, path, folder)
                else:
                    return False
            if not ok or _identity(source) != original:
                return False
            if drive_config.after_upload_file_delete is True:
                source.unlink()
            drive_config.total_upload_success_file_count += 1
            return True
        except Exception as exc:
            logger.error("Cloud upload failed ({})", type(exc).__name__)
            return False
