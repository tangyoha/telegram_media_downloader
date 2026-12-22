"""Recovery for individual YAML bind mounts that reject atomic replacement."""

import hashlib
import io
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

if os.name == "posix":
    import fcntl


class RecoveryError(OSError):
    """Fixed, operator-facing guidance. Never include paths or file contents."""


def _write_all(write, data):
    """FileIO.write may return a short count that copyfileobj would ignore."""
    rest = memoryview(data)
    while rest:
        size = write(rest)
        if not size:
            raise RecoveryError("YAML write made no progress; recovery record retained")
        rest = rest[size:]
    return len(data)


class _MountedFile(io.FileIO):
    def write(self, data):
        return _write_all(super().write, data)


def _marker(path: Path) -> Path:
    path = path.resolve()
    if os.environ.get("TMD_CONTAINER") == "1":
        # /app is disposable. The compose state volume survives recreation.
        name = hashlib.sha256(os.fsencode(path)).hexdigest()
        return Path("/state") / f".yaml-{name}.pending"
    return path.with_name(f".{path.name}.pending")


def _rollback(marker: Path) -> Path:
    return marker.with_suffix(".rollback.pending")


def _pending(marker: Path) -> bool:
    return marker.exists() or _rollback(marker).exists()


def _sync_dir(folder: Path) -> None:
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _lock(file, *, write: bool) -> None:
    if os.name == "posix":
        kind = fcntl.LOCK_EX if write else fcntl.LOCK_SH
        fcntl.flock(file, kind | fcntl.LOCK_NB)


def _identity(file) -> bytes:
    # The path alone cannot distinguish two different bind-mounted files.
    # macOS exposes /private/var as /var. Match both spellings without
    # accepting a different inode at the same path.
    return f"{Path(file.name).resolve()}\n{os.fstat(file.fileno()).st_ino}\n".encode()


def _persistent_state(folder: Path) -> bool:
    if folder.is_mount():
        return True
    # Linux bind mounts may have the same device as the container root.
    with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as lines:
        return any(line.split()[4] == str(folder) for line in lines)


def _prepare(marker: Path, file, old: bytes, new: bytes) -> None:
    if os.environ.get("TMD_CONTAINER") == "1" and not _persistent_state(marker.parent):
        raise RecoveryError("Single-file mounts require a persistent /state volume")
    if _pending(marker):
        raise RecoveryError("Pending YAML recovery must finish before saving")
    payload = len(old).to_bytes(8, "big") + old + new
    digest = hashlib.sha256(_identity(file) + payload).digest()
    with tempfile.NamedTemporaryFile(dir=marker.parent, delete=False) as temp:
        staged = Path(temp.name)
        try:
            temp.write(digest + payload)
            temp.flush()
            os.fsync(temp.fileno())
            # Never overwrite a previous transaction or expose a partial record.
            os.link(staged, marker)
        finally:
            temp.close()
            staged.unlink(missing_ok=True)
    _sync_dir(marker.parent)


def _interrupted(current: bytes, old: bytes, new: bytes, *, rolling=False) -> bool:
    """Only an interrupted rollback may have already restored an old prefix."""
    start = 0
    if rolling:
        limit = min(len(current), len(old))
        start = next((i for i in range(limit) if current[i] != old[i]), limit)
    end = min(len(current), len(new))
    cut = next((i for i in range(start, end) if current[i] != new[i]), end)
    return (
        cut > start
        and len(current) == max(cut, len(old))
        and current[cut:] == old[cut:]
    )


def _commit(file, marker: Path, expected: bytes) -> None:
    file.flush()
    os.fsync(file.fileno())
    file.seek(0)
    if file.read() != expected:
        raise RecoveryError("YAML write verification failed; recovery record retained")
    marker.unlink()
    _sync_dir(marker.parent)


def _recover(file, marker: Path) -> bytes:
    rollback = _rollback(marker)
    rolling = rollback.exists()
    if rolling:
        if marker.exists():
            raise RecoveryError("Conflicting YAML recovery records; check backups")
        marker = rollback
    record = marker.read_bytes()
    payload = record[32:]
    size = int.from_bytes(payload[:8], "big")
    if (
        len(payload) < 8 + size
        or hashlib.sha256(_identity(file) + payload).digest() != record[:32]
    ):
        raise RecoveryError(
            "Invalid YAML recovery record or changed mount; check backups"
        )
    old, new = payload[8 : 8 + size], payload[8 + size :]
    file.seek(0)
    current = file.read()
    if current != old and (rolling or current != new):
        if not _interrupted(current, old, new, rolling=rolling):
            raise RecoveryError("YAML edited during recovery; refusing to overwrite it")
        # Record the direction before touching the file. A second crash can
        # leave an old prefix, a slice of new bytes, and the original tail.
        if not rolling:
            os.replace(marker, rollback)
            marker = rollback
        _sync_dir(marker.parent)
        file.seek(0)
        file.write(old)
        file.truncate(len(old))
        current = old
    _commit(file, marker, current)
    return current


def read_yaml_bytes(path) -> bytes:
    """Do not parse a torn document, even when it happens to be valid YAML."""
    path = Path(path).resolve()
    marker = _marker(path)
    with path.open("rb") as file:
        _lock(file, write=False)
        if not _pending(marker):
            return file.read()
    with _MountedFile(path, "r+") as file:
        _lock(file, write=True)
        return _recover(file, marker) if _pending(marker) else file.read()


@contextmanager
def mounted_write(path: Path, old: bytes, new: bytes):
    path = Path(path).resolve()
    marker = _marker(path)
    with _MountedFile(path, "r+") as file:
        _lock(file, write=True)
        if file.read() != old:
            raise RecoveryError("Mounted YAML changed before saving")
        _prepare(marker, file, old, new)
        try:
            file.seek(0)
            yield file
            file.truncate()
            _commit(file, marker, new)
        except BaseException:
            if marker.exists():
                _recover(file, marker)
            raise


if __name__ == "__main__":
    # The standalone login command also reads YAML, outside Application.load_config.
    folder = Path(os.environ.get("TMD_CONFIG_DIR", ""))
    for name in ("config.yaml", "data.yaml"):
        target = (folder / name).resolve()
        if _pending(_marker(target)):
            read_yaml_bytes(target)
