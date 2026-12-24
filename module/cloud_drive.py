"""provide upload cloud drive"""

import asyncio
import configparser
from contextlib import asynccontextmanager
from enum import Enum, auto
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
from typing import Callable
from zipfile import ZipFile

from loguru import logger

from utils import platform
from utils.format import format_byte


class _UploadResult(Enum):
    FAILED = auto()
    VERIFIED = auto()
    INDEPENDENT = auto()


# With --ignore-existing a file service (SFTP, SMB, WebDAV, etc.) can present
# the download directory itself. Only trust skipped files on known cloud
# providers or when we can check a distinct physical file below.
_CLOUD_PROVIDERS = {
    "b2",
    "box",
    "drive",
    "dropbox",
    "google cloud storage",
    "mega",
    "onedrive",
    "pcloud",
    "yandex",
}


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


@asynccontextmanager
async def _query(config: CloudDriveConfig, *args: str):
    query = await asyncio.create_subprocess_exec(
        config.rclone_path,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        yield query
    finally:
        if query.returncode is None:
            try:
                query.kill()
            except ProcessLookupError:
                pass
            await query.communicate()


async def _rclone_output(config: CloudDriveConfig, *args: str) -> bytes:
    async with _query(config, *args) as query:
        result, _ = await query.communicate()
        return result if query.returncode == 0 else b""


async def _readback(config: CloudDriveConfig, folder: str, path: Path) -> _UploadResult:
    """Read custom chunk layouts through rclone. This cannot prove independence."""
    target = folder.rstrip("/") + "/" + path.name
    digest = hashlib.sha256()
    remaining = path.stat().st_size
    async with _query(config, "cat", "--", target) as query:
        while block := await query.stdout.read(256 * 1024):
            remaining -= len(block)
            if remaining < 0:
                return _UploadResult.FAILED
            digest.update(block)
        if await query.wait() or remaining:
            return _UploadResult.FAILED
    if digest.hexdigest() == await asyncio.to_thread(_digest, path):
        return _UploadResult.VERIFIED
    return _UploadResult.FAILED


async def _rclone_json(config: CloudDriveConfig, *args: str) -> dict:
    return json.loads(await _rclone_output(config, *args) or b"{}")


def _remote_env(name: str) -> tuple[str, ...]:
    # Some rclone versions retain punctuation in remote names. Never let
    # a normalized key mask an override using the literal name (or vice versa).
    raw = f"RCLONE_CONFIG_{name.upper()}_"
    normalized = re.sub("[^A-Z0-9_]", "_", raw)
    return (raw,) if raw == normalized else (raw, normalized)


async def _backend_type(config: CloudDriveConfig, name: str) -> str:
    """Use resolved remote names, including aliases, without dumping credentials."""
    if name.startswith(":"):
        return name[1:]
    if not name:
        return ""
    remotes = await _rclone_output(config, "listremotes", "--long")
    kinds = [
        kind.strip()
        for remote, _, kind in (
            line.partition(":") for line in remotes.decode().splitlines()
        )
        if remote == name
    ]
    # An environment override may make listremotes report the file's type
    # twice even when the live backend is a shared filesystem.
    if len(kinds) != 1 or any(
        os.environ.get(prefix + "TYPE", kinds[0]).strip() != kinds[0]
        for prefix in _remote_env(name)
    ):
        return ""
    return kinds[0]


def _separate_file(candidate: Path, source: Path, path: Path) -> bool:
    return (
        candidate.is_file()
        and not candidate.samefile(source)
        and not candidate.samefile(path)
    )


def _chunker_result(
    index: Path,
    source: Path,
    path: Path,
    metadata: dict,
    options: configparser.SectionProxy,
) -> _UploadResult | None:
    """Verify the default chunker v1 layout without trusting a cached index hash."""
    if index.is_symlink() or index.stat().st_size > 4096:
        return _UploadResult.FAILED
    try:
        info = json.loads(index.read_bytes())
    except ValueError:
        return _UploadResult.FAILED
    count = info.get("nchunks") if isinstance(info, dict) else None
    size = metadata["Size"]
    if type(count) is not int or not 2 <= count <= size:
        return _UploadResult.FAILED
    if (
        options.get("name_format", "*.rclone_chunk.###") != "*.rclone_chunk.###"
        or options.get("start_from", "1") != "1"
        or options.get("meta_format", "simplejson") != "simplejson"
        or options.get("transactions", "rename") != "rename"
    ):
        return None  # Only rclone knows how to reassemble this layout.
    # The default index often contains only MD5. Verify the real parts
    # against the payload with SHA-256 instead of trusting the index digest.
    key = "sha1" if "sha1" in info else "md5"
    pattern = r"[0-9a-f]{40}" if key == "sha1" else r"[0-9a-f]{32}"
    if not re.fullmatch(pattern, info.pop(key, "")):
        return _UploadResult.FAILED
    if info != {"ver": 1, "size": size, "nchunks": count}:
        return _UploadResult.FAILED
    digest = hashlib.sha256()
    total = 0
    for number in range(1, count + 1):
        part = index.with_name(f"{index.name}.rclone_chunk.{number:03d}")
        if part.is_symlink() or not _separate_file(part, source, path):
            return _UploadResult.FAILED
        length = part.stat().st_size
        if not 0 < length <= size - total:
            return _UploadResult.FAILED
        total += length
        with part.open("rb") as stream:
            hashlib.file_digest(stream, lambda: digest)
    if total == size and digest.hexdigest() == _digest(path):
        return _UploadResult.INDEPENDENT
    return _UploadResult.FAILED


def _physical_copy(
    roots: list[str],
    relative: str,
    source: Path,
    path: Path,
    metadata: dict,
    *,
    chunker: configparser.SectionProxy | None,
) -> _UploadResult | None:
    """A wrapper root is virtual. Check actual files, including their contents."""
    for root in roots:
        base = Path(root)
        if not base.is_absolute():
            continue
        candidate = base / relative / path.name
        if not _separate_file(candidate, source, path):
            continue
        if _matches(candidate, metadata):
            return _UploadResult.INDEPENDENT
        if chunker is not None:
            return _chunker_result(candidate, source, path, metadata, chunker)
    return _UploadResult.FAILED


async def _remote_result(
    config: CloudDriveConfig,
    folder: str,
    source: Path,
    path: Path,
    metadata: dict,
    *,
    transferred: bool,
    exact: bool,
) -> _UploadResult:
    """Classify a verified destination without relying on IsLocal alone."""
    backend = await _rclone_json(config, "backend", "features", "--", folder)
    features = backend.get("Features", {})
    local = features.get("IsLocal")
    root = backend.get("Root")
    name = backend.get("Name", "")
    # The resolved name may be "local" even if the declared remote is a
    # different backend. Check the user's remote before trusting that alias.
    requested = folder.partition(":")[0]
    if (
        requested
        and any(prefix + "TYPE" in os.environ for prefix in _remote_env(requested))
        and not await _backend_type(config, requested)
    ):
        return _UploadResult.FAILED
    # Plain filesystem targets (including resolved aliases) use the intrinsic
    # local name. Other names can be wrappers regardless of advertised flags.
    kind = (
        "local"
        if local is True and name in ("", "local", ":local")
        else await _backend_type(config, name)
    )
    hashes = metadata.get("Hashes") or {}
    if not exact and not (hashes.get("sha256") or hashes.get("sha1")) and kind != "chunker":
        return _UploadResult.FAILED
    if local is True and kind == "local" and not features.get("UnWrap"):
        if not root or not Path(root).is_absolute():
            return _UploadResult.FAILED
        target = Path(root) / path.name
        if target.samefile(source) or target.samefile(path):
            return _UploadResult.FAILED
        return _UploadResult.INDEPENDENT

    # Union reports IsLocal=false even when every upstream is a local folder.
    # Hasher can report IsLocal=true with a virtual Root of "/".
    if kind in ("hasher", "chunker", "union") and not name.startswith(":"):
        # config show omits live environment options. Old parts on disk
        # cannot prove what the current wrapper reads or where it reads it.
        prefixes = (*_remote_env(name), f"RCLONE_{kind.upper()}_")
        if any(key.startswith(prefixes) for key in os.environ):
            return await _readback(config, folder, path)
        # Query this wrapper alone. Never print its options or read an entire
        # configuration. A stale mapping cannot authorize deletion on its own.
        raw = await _rclone_output(config, "config", "show", "--", name)
        options = configparser.ConfigParser(interpolation=None)
        options.read_string(raw.decode())
        if options.get(name, "type", fallback="") != kind or root is None:
            return _UploadResult.FAILED
        if kind == "union":
            bases = shlex.split(options[name]["upstreams"], posix=os.name != "nt")
        else:
            bases = [options[name]["remote"]]
        roots = []
        for base in bases:
            base = base.strip('"') if os.name == "nt" else base
            if not Path(base).is_absolute():
                # A union need not advertise IsLocal even for local aliases.
                inner = await _rclone_json(config, "backend", "features", "--", base)
                flags = inner.get("Features", {})
                if flags.get("IsLocal") is not True or flags.get("UnWrap"):
                    continue
                base = inner.get("Root") or ""
            roots.append(base)
        result = await asyncio.to_thread(
            _physical_copy,
            roots,
            root.lstrip("/"),
            source,
            path,
            metadata,
            chunker=options[name] if kind == "chunker" else None,
        )
        if result is None:
            return await _readback(config, folder, path)
        return result
    if (
        local is not False
        or not kind
        or kind in ("alias", "local", "combine", "union", "chunker", "hasher", "memory")
        or features.get("UnWrap")
    ):
        return _UploadResult.FAILED
    if transferred or kind in _CLOUD_PROVIDERS:
        return _UploadResult.INDEPENDENT
    return _UploadResult.VERIFIED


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
    transferred = count == 1
    size = path.stat().st_size
    if transferred and (type(done) is not int or done < size):
        return _UploadResult.FAILED
    exact = transferred and done == size
    if exact and not cleanup:
        return _UploadResult.VERIFIED
    # Chunker can account for the same bytes twice. Require a matching hash
    # for extra traffic and skipped objects, even with zero reported checks.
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
    # Missing SHA is allowed past this gate only for further verification.
    if not await asyncio.to_thread(
        _matches, path, metadata, allow_size_only=exact or not local
    ):
        return _UploadResult.FAILED
    if local:
        if Path(target).samefile(source) or Path(target).samefile(path):
            return _UploadResult.FAILED
        return _UploadResult.INDEPENDENT
    return await _remote_result(
        config, folder, source, path, metadata, transferred=transferred, exact=exact
    )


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
                if result is not _UploadResult.INDEPENDENT:
                    logger.warning(
                        "rclone verified matching contents but cannot confirm a "
                        "separate copy on this backend. Original kept."
                    )
                    return False
                source.unlink()
            drive_config.total_upload_success_file_count += 1
            return True
        except Exception as exc:
            logger.error("Cloud upload failed ({})", type(exc).__name__)
            return False
