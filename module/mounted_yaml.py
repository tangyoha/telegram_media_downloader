"""Recovery for individual YAML bind mounts that reject atomic replacement."""

import hashlib
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

if os.name == "posix":
    import fcntl


def _marker(path: Path) -> Path:
    if os.environ.get("TMD_CONTAINER") == "1":
        # /app is disposable. The compose state volume survives recreation.
        name = hashlib.sha256(os.fsencode(path)).hexdigest()
        return Path("/state") / f".yaml-{name}.pending"
    return path.with_name(f".{path.name}.pending")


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
    return f"{file.name}\n{os.fstat(file.fileno()).st_ino}\n".encode()


def _persistent_state(folder: Path) -> bool:
    if folder.is_mount():
        return True
    # Linux bind mounts may have the same device as the container root.
    with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as lines:
        return any(line.split()[4] == str(folder) for line in lines)


def _prepare(marker: Path, file, old: bytes, new: bytes) -> None:
    if os.environ.get("TMD_CONTAINER") == "1" and not _persistent_state(marker.parent):
        raise OSError("Single-file mounts require a persistent /state volume")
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


def _interrupted(current: bytes, old: bytes, new: bytes) -> bool:
    """A sequential overwrite leaves a new prefix followed by the old tail."""
    end = min(len(current), len(new))
    cut = next((i for i in range(end) if current[i] != new[i]), end)
    return cut > 0 and len(current) == max(cut, len(old)) and current[cut:] == old[cut:]


def _commit(file, marker: Path, expected: bytes) -> None:
    file.flush()
    os.fsync(file.fileno())
    file.seek(0)
    if file.read() != expected:
        raise OSError("YAML write verification failed; recovery record retained")
    marker.unlink()
    _sync_dir(marker.parent)


def _recover(file, marker: Path) -> bytes:
    record = marker.read_bytes()
    payload = record[32:]
    size = int.from_bytes(payload[:8], "big")
    if (
        len(payload) < 8 + size
        or hashlib.sha256(_identity(file) + payload).digest() != record[:32]
    ):
        raise OSError("Invalid YAML recovery record or changed mount; check backups")
    old, new = payload[8 : 8 + size], payload[8 + size :]
    file.seek(0)
    current = file.read()
    if current not in (old, new):
        if not _interrupted(current, old, new):
            raise OSError("YAML edited during recovery; refusing to overwrite it")
        # The write never committed. Roll back without first truncating.
        file.seek(0)
        if file.write(old) != len(old):
            raise OSError("Short YAML rollback; recovery record retained")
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
        if not marker.exists():
            return file.read()
    with path.open("r+b", buffering=0) as file:
        _lock(file, write=True)
        return _recover(file, marker) if marker.exists() else file.read()


@contextmanager
def mounted_write(path: Path, old: bytes, new: bytes):
    marker = _marker(path)
    with path.open("r+b", buffering=0) as file:
        _lock(file, write=True)
        if file.read() != old:
            raise OSError("Mounted YAML changed before saving")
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
        if _marker(target).exists():
            read_yaml_bytes(target)
