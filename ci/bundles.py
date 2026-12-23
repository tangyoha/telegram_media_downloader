"""Build and check the five native archives before they reach the release job."""

import hashlib
from pathlib import Path
import platform
import posixpath
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile

TARGETS = ("windows-x64", "linux-x64", "linux-arm64", "macos-x64", "macos-arm64")
EXAMPLES = ("config.example.yaml", "config.full.example.yaml", "data.example.yaml")


def native_target() -> str:
    system = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}
    machine = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}
    target = (
        f"{system.get(platform.system())}-{machine.get(platform.machine().lower())}"
    )
    if target not in TARGETS:
        raise RuntimeError(
            f"Unsupported build host: {platform.system()} {platform.machine()}"
        )
    return target


def artifact_name(target: str) -> str:
    # Preserve the Windows artifact name used by existing CI consumers.
    return "windows-app" if target == "windows-x64" else target + "-app"


def archive_name(version: str, target: str) -> str:
    if target not in TARGETS or not re.fullmatch(
        r"[0-9]+(?:\.[0-9]+){2}(?:-(?:alpha|beta|rc)\.[0-9]+)?", version
    ):
        raise ValueError("Unexpected bundle version or target")
    suffix = ".zip" if target == "windows-x64" else ".tar.gz"
    return f"telegram-media-downloader-{version}-{target}{suffix}"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksum_line(path: Path) -> str:
    return f"{sha256(path)}  {path.name}\n"


def private_name(p: Path) -> bool:
    name = p.name.lower()
    return (
        name in {"config.yaml", "data.yaml", "bot.yaml", ".env", "parsetab.py"}
        or name.startswith(".env.")
        or any(
            token in name
            for token in (
                ".session",
                ".dpapi",
                ".vault",
                ".sqlite",
                ".db-",
                ".key.",
                ".log.",
            )
        )
        or name.endswith((".key", ".db", ".log", ".pem", ".pfx", ".p12", ".env"))
    )


def verify_checksum(archive: Path) -> None:
    if (archive.parent / "SHA256SUMS").read_bytes() != checksum_line(archive).encode(
        "ascii"
    ):
        raise ValueError(f"Invalid checksum for {archive.name}")


def _check_member(name: str, seen: set[str], link: str | None = None) -> None:
    path = name.removesuffix("/")
    parts = path.split("/")
    if (
        parts[0] != "tdl"
        or any(part in ("", ".", "..") or private_name(Path(part)) for part in parts)
        or "\\" in path
        or ":" in path
        or path in seen
    ):
        raise ValueError(f"Unexpected or duplicate archive entry: {name}")
    seen.add(path)
    if link is not None:
        dest = posixpath.normpath(posixpath.join(posixpath.dirname(path), link))
        if not link or "\\" in link or ":" in link or not dest.startswith("tdl/"):
            raise ValueError(f"Unsafe symbolic link: {name} -> {link}")


def pack(bundle: Path, out: Path, version: str, target: str) -> Path:
    """Archive the complete directory, preserving POSIX modes and relative links."""
    if bundle.name != "tdl" or not bundle.is_dir() or bundle.is_symlink():
        raise ValueError("Expected the PyInstaller tdl directory")
    out.mkdir(parents=True, exist_ok=True)
    archive = out / archive_name(version, target)
    if target == "windows-x64":
        if any(p.is_symlink() for p in bundle.rglob("*")):
            raise ValueError("Unexpected symbolic link in Windows bundle")
        shutil.make_archive(
            str(archive.with_suffix("")), "zip", bundle.parent, bundle.name
        )
    else:
        with tarfile.open(archive, "w:gz", dereference=False) as tar:
            tar.add(bundle, arcname=bundle.name)
    (out / "SHA256SUMS").write_bytes(checksum_line(archive).encode("ascii"))
    return archive


def unpack(archive: Path, dest: Path) -> Path:
    """Extract into a new directory only. Never follow a link outside the bundle."""
    dest.mkdir()
    seen = set()
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for item in z.infolist():
                _check_member(item.filename, seen)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("Unexpected symbolic link in Windows archive")
            z.extractall(dest)
    else:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar.getmembers():
                if not (member.isfile() or member.isdir() or member.issym()):
                    raise ValueError(f"Unexpected archive entry type: {member.name}")
                _check_member(
                    member.name, seen, member.linkname if member.issym() else None
                )
            tar.extractall(dest, filter="data")
    root = dest / "tdl"
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Missing tdl directory")
    for path in root.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(
            root.resolve()
        ):
            raise ValueError(f"Link leaves the application bundle: {path}")
    return root


def _check_executable(path: Path, target: str) -> None:
    """Check actual PE, ELF or thin Mach-O headers, independent of the runner label."""
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Missing executable: {path}")
    with path.open("rb") as stream:
        header = stream.read(64)
        arm = target.endswith("-arm64")
        if target == "windows-x64":
            stream.seek(int.from_bytes(header[60:64], "little"))
            valid = header[:2] == b"MZ" and stream.read(6) == b"PE\0\0\x64\x86"
        elif target.startswith("linux-"):
            valid = header[:6] == b"\x7fELF\x02\x01" and int.from_bytes(
                header[18:20], "little"
            ) == (183 if arm else 62)
        else:
            valid = header[:4] == b"\xcf\xfa\xed\xfe" and int.from_bytes(
                header[4:8], "little"
            ) == (0x0100000C if arm else 0x01000007)
    if not valid or (
        target != "windows-x64" and not path.stat().st_mode & stat.S_IXUSR
    ):
        raise ValueError(
            f"Wrong architecture or missing execute permission for {target}: {path}"
        )


def check_tree(root: Path, target: str, worker_sha: str | None = None) -> Path:
    suffix = ".exe" if target == "windows-x64" else ""
    exe = root / ("tdl" + suffix)
    internal = root / "_internal"
    worker = internal / "tmd_grammers/_bin" / ("tdl-rust" + suffix)
    for path in (exe, worker):
        _check_executable(path, target)
    if worker_sha is not None and sha256(worker) != worker_sha:
        raise ValueError("Bundled worker differs from the verified installation")
    for path in [root / name for name in EXAMPLES] + [internal / "LICENSE"]:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing bundle resource: {path}")
    web = Path(__file__).resolve().parents[1] / "module/static/app"
    for src in web.rglob("*"):
        if src.is_file():
            packaged = internal / "module/static/app" / src.relative_to(web)
            if not packaged.is_file() or sha256(packaged) != sha256(src):
                raise ValueError(f"Missing or stale web asset: {packaged}")
    return exe


def _require_entries(directory: Path, names: set[str]) -> None:
    entries = list(directory.iterdir())
    if (
        any(entry.is_symlink() for entry in entries)
        or {p.name for p in entries} != names
    ):
        raise ValueError(f"Unexpected artifact contents: {directory}")


def collect(artifacts: Path, out: Path, version: str) -> None:
    """Validate each artifact separately so equal filenames cannot overwrite one another."""
    _require_entries(artifacts, {artifact_name(t) for t in TARGETS})
    out.mkdir(parents=True, exist_ok=True)
    _require_entries(out, set())
    files = []
    for target in TARGETS:
        folder = artifacts / artifact_name(target)
        archive = folder / archive_name(version, target)
        _require_entries(folder, {archive.name, "SHA256SUMS"})
        verify_checksum(archive)
        with tempfile.TemporaryDirectory() as scratch:
            check_tree(unpack(archive, Path(scratch) / "unpacked"), target)
        files.append(archive)
    for archive in files:
        shutil.copyfile(archive, out / archive.name)
    sums = "".join(
        checksum_line(out / p.name) for p in sorted(files, key=lambda p: p.name)
    )
    (out / "SHA256SUMS").write_bytes(sums.encode("ascii"))
