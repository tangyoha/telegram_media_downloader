"""Exercise the application in a disposable tree. No production state is read."""

import argparse
import hashlib
import os
from email.parser import Parser
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP = runpy.run_path(str(ROOT / "utils" / "__init__.py"))["__version__"]
ENGINE = runpy.run_path(str(ROOT / "module" / "engine_contract.py"))["ENGINE_VERSION"]
VERSIONS = ("3.11", "3.12", "3.13", "3.14", "3.15")


def run(*cmd, cwd=ROOT):
    print("+", *map(str, cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def worker_fingerprint(env, wheels):
    """Prove which wheel supplied the worker, even across same-version rebuilds."""
    (metadata,) = env.rglob(f"tmd_grammers-{ENGINE}.dist-info/WHEEL")
    member = "tmd_grammers/_bin/tdl-rust" + (".exe" if os.name == "nt" else "")
    worker = metadata.parent.parent / member
    digest = hashlib.sha256(worker.read_bytes()).hexdigest()
    if wheels is not None:
        (tag,) = Parser().parsestr(metadata.read_text("utf-8")).get_all("Tag")
        name = f"tmd_grammers-{ENGINE}-{tag}.whl"
        if Path(name).name != name:
            raise RuntimeError("Invalid engine wheel tag")
        with zipfile.ZipFile(wheels / name) as archive:
            if digest != hashlib.sha256(archive.read(member)).hexdigest():
                raise RuntimeError("Installed worker differs from the candidate wheel")
    print("Worker SHA-256", digest, flush=True)
    return digest


def prepare(folder, minor, wheels, bundle):
    env = folder / "venv"
    run("uv", "venv", "--python", minor, env)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    install = ("uv", "pip", "install", "--python", python)
    run(*install, "-r", "requirements/runtime.txt", "-r", "requirements/dev.txt")
    flags = ["--only-binary", ":all:"]
    if wheels is not None:
        # uv can reuse an older wheel by name/version from --find-links.
        flags.extend(["--no-cache", "--no-index", "--find-links", wheels.resolve()])
    run(*install, *flags, "-r", "requirements/engine.txt")
    if bundle:
        run(*install, "pyinstaller==6.22.3")
    run("uv", "pip", "check", "--python", python)
    run(
        python,
        "-I",
        "-c",
        f"import sys,importlib.metadata as m; "
        f"assert sys.version_info[:2]=={tuple(map(int, minor.split('.')))}; "
        f"assert m.version('tmd-grammers')=={ENGINE!r}",
    )
    return python, worker_fingerprint(env, wheels)


def check_docker_modules():
    """Report omissions before spending time building a platform image."""
    rules = set((ROOT / ".dockerignore").read_text("utf-8").splitlines())
    missing = []
    for package in ("module", "utils"):
        for source in (ROOT / package).rglob("*.py"):
            if source.name == "parsetab.py" or "__pycache__" in source.parts:
                continue
            path = source.relative_to(ROOT).as_posix()
            if f"!{path}" not in rules:
                missing.append(path)
    if missing:
        raise RuntimeError(
            "Docker context excludes Python sources: " + ", ".join(sorted(missing))
        )


def stage(folder):
    tree = folder / "app"
    tree.mkdir()
    for name in ("module", "utils", "tests", "tools", "examples"):
        shutil.copytree(
            ROOT / name,
            tree / name,
            ignore=shutil.ignore_patterns(
                "__pycache__",
                "parsetab.py",
                "parser.out",
                "*.db*",
                "*.key",
                "*.log",
                "*.session*",
                "*.dpapi",
                "*.vault",
                ".env*",
                "*.pyc",
            ),
        )
    for name in (
        "media_downloader.py",
        "LICENSE",
        "pyproject.toml",
        "setup.py",
        "MANIFEST.in",
        "requirements/runtime.txt",
        "requirements/engine.txt",
    ):
        target = tree / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    for name in ("config", "data"):
        shutil.copyfile(
            tree / "examples" / (name + ".example.yaml"), tree / (name + ".yaml")
        )
    return tree


def private_name(p):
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


def source_install(folder, python, tree):
    # Install the app wheel in the same environment as its tested dependencies,
    # then run its console script from outside the source tree.
    wheels = folder / "packages"
    run("uv", "build", "--wheel", "--out-dir", wheels, cwd=tree)
    (artifact,) = wheels.glob("*.whl")
    with zipfile.ZipFile(artifact) as z:
        if any(private_name(Path(name)) for name in z.namelist()):
            raise RuntimeError("Unexpected private file in the application wheel")
    run("uv", "pip", "install", "--python", python, "--no-deps", artifact)
    run("uv", "pip", "check", "--python", python)
    command = "telegram-media-downloader" + (".exe" if os.name == "nt" else "")
    run(python.parent / command, "--check-runtime", cwd=folder)
    run(python, ROOT / "ci/web_smoke.py", "--exe", python.parent / command, cwd=folder)


def test(folder, minor, python, lint):
    if lint:
        check_docker_modules()
        run(
            python,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "module",
            "utils",
            "tests",
            "tools",
            "ci",
            "media_downloader.py",
            "setup.py",
        )
    tree = stage(folder)
    run(python, "media_downloader.py", "--check-runtime", cwd=tree)
    run(python, "-m", "pytest", "-q", "tests", "--tb=short", "-rs", cwd=tree)
    if minor == "3.12":
        run(
            python,
            ROOT / "ci/web_smoke.py",
            "--script",
            tree / "media_downloader.py",
            cwd=tree,
        )
        run(
            python,
            ROOT / "ci/first_run_smoke.py",
            "--script",
            tree / "media_downloader.py",
            cwd=tree,
        )
        if os.environ.get("TMD_TEST_UI") == "1":
            subprocess.run(
                ["node", "test.cjs"],
                cwd=ROOT / "frontend",
                check=True,
                env={**os.environ, "PYTHON": str(python)},
            )
        source_install(folder, python, tree)
    print(f"Application {APP} with {ENGINE} verified on CPython {minor}", flush=True)


def windows(folder, python, out, worker_sha):
    if os.name != "nt":
        raise SystemExit("The Windows bundle requires a Windows runner")
    tree = stage(folder)
    run(
        python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "tools/media_downloader.spec",
        cwd=tree,
    )
    bundle = tree / "dist/tdl"
    for name in ("config", "config.full", "data"):
        shutil.copyfile(
            tree / "examples" / (name + ".example.yaml"),
            bundle / (name + ".example.yaml"),
        )
    for p in bundle.rglob("*"):
        if p.is_symlink() or private_name(p):
            raise RuntimeError("Unexpected private file in the bundle")
    out.mkdir(exist_ok=True, parents=True)
    target = out / f"telegram-media-downloader-{APP}-windows-x64.zip"
    shutil.make_archive(
        str(target.with_suffix("")), "zip", root_dir=bundle.parent, base_dir="tdl"
    )
    unpacked = folder / "TMD 测试 (local) & 100%!"
    with zipfile.ZipFile(target) as z:
        z.extractall(unpacked)
    worker = unpacked / "tdl/_internal/tmd_grammers/_bin/tdl-rust.exe"
    if hashlib.sha256(worker.read_bytes()).hexdigest() != worker_sha:
        raise RuntimeError("Bundled worker differs from the verified installation")
    exe = unpacked / "tdl/tdl.exe"
    run(exe, "--check-runtime", cwd=folder)
    run(python, ROOT / "ci/web_smoke.py", "--exe", exe, cwd=folder)
    run(python, ROOT / "ci/first_run_smoke.py", "--exe", exe, cwd=folder)
    (out / "SHA256SUMS").write_text(
        hashlib.sha256(target.read_bytes()).hexdigest() + "  " + target.name + "\n",
        encoding="ascii",
        newline="\n",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["test", "windows", "check-tag"])
    parser.add_argument("--versions", nargs="+", choices=VERSIONS, default=VERSIONS)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--tag")
    args = parser.parse_args()
    if (ROOT / "requirements/engine.txt").read_text(
        "utf-8"
    ).strip() != "tmd-grammers==" + ENGINE:
        raise SystemExit("Mismatched engine pin")
    if args.phase == "check-tag":
        if args.tag != "v" + APP:
            raise SystemExit("Mismatched release tag")
        return
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONUTF8"] = "1"
    for minor in ["3.12"] if args.phase == "windows" else args.versions:
        with tempfile.TemporaryDirectory(prefix="tmd-") as scratch:
            folder = Path(scratch)
            for k in (
                "TMD_BOT_CONFIG",
                "PYTHONPATH",
                "TELEGRAM_API_ID",
                "TELEGRAM_API_HASH",
                "BOT_TOKEN",
            ):
                os.environ.pop(k, None)
            os.environ["TMD_PROFILE_DIR"] = str(folder / "absent")
            os.environ["TMD_KEY_FILE"] = str(folder / "absent" / "key")
            python, worker_sha = prepare(
                folder, minor, args.wheelhouse, args.phase == "windows"
            )
            if args.phase == "test":
                test(folder, minor, python, minor == args.versions[0])
            else:
                windows(folder, python, args.out.resolve(), worker_sha)


if __name__ == "__main__":
    main()
