"""Exercise the application in a disposable tree. No production state is read."""

import argparse
import hashlib
import os
from email.parser import Parser
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

import bundles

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
    requirements = ["-r", "requirements/runtime.txt"]
    if not bundle:
        requirements.extend(["-r", "requirements/dev.txt"])
    run(*install, *requirements)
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


def check_release_notes():
    """Fail in the pull request, because a pushed version tag cannot be deleted."""
    notes = ROOT / f"docs/releases/v{APP}.md"
    text = notes.read_text("utf-8") if notes.is_file() else ""
    files = [bundles.archive_name(APP, target) for target in bundles.TARGETS]
    links = [f"/releases/download/v{APP}/{name})" for name in (*files, "SHA256SUMS")]
    sections = ("\n## 中文更新说明\n", "\n## English release notes\n")
    if any(part not in text for part in (*sections, *links)):
        raise SystemExit(
            f"docs/releases/v{APP}.md needs a Chinese section, an English section "
            "and links to this version's archives and SHA256SUMS"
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


def source_install(folder, python, tree):
    # Install the app wheel in the same environment as its tested dependencies,
    # then run its console script from outside the source tree.
    wheels = folder / "packages"
    run("uv", "build", "--wheel", "--out-dir", wheels, cwd=tree)
    (artifact,) = wheels.glob("*.whl")
    with zipfile.ZipFile(artifact) as z:
        if any(bundles.private_name(Path(name)) for name in z.namelist()):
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


def build_bundle(folder, python, out, target, worker_sha):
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
    for name in bundles.EXAMPLES:
        shutil.copyfile(tree / "examples" / name, bundle / name)
    archive = bundles.pack(bundle, out, APP, target)
    test_bundle(folder, python, archive, target, worker_sha)


def test_bundle(folder, python, archive, target, worker_sha=None):
    bundles.verify_checksum(archive)
    root = bundles.unpack(archive, folder / "TMD 测试 (local) & 100%!")
    exe = bundles.check_tree(root, target, worker_sha)
    run(exe, "--check-runtime", cwd=folder)
    run(python, ROOT / "ci/web_smoke.py", "--exe", exe, cwd=folder)
    run(python, ROOT / "ci/first_run_smoke.py", "--exe", exe, cwd=folder)
    print(f"Verified {archive.name} ({bundles.sha256(archive)})", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase",
        choices=["test", "windows", "bundle", "test-bundle", "collect", "check-tag"],
    )
    parser.add_argument("--versions", nargs="+", choices=VERSIONS, default=VERSIONS)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--target", choices=bundles.TARGETS)
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--tag")
    args = parser.parse_args()
    if (ROOT / "requirements/engine.txt").read_text(
        "utf-8"
    ).strip() != "tmd-grammers==" + ENGINE:
        raise SystemExit("Mismatched engine pin")
    if args.phase in ("check-tag", "collect"):
        check_release_notes()
    if args.phase == "check-tag":
        if args.tag != "v" + APP:
            raise SystemExit("Mismatched release tag")
        return
    if args.phase == "collect":
        if not args.artifacts:
            parser.error("collect requires --artifacts")
        bundles.collect(args.artifacts, args.out, APP)
        return
    if args.phase == "windows":
        args.phase = "bundle"
        args.target = "windows-x64"
    if args.phase != "test":
        target = bundles.native_target()
        if args.target and args.target != target:
            parser.error(f"Expected {args.target}, got {target}")
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONUTF8"] = "1"
    for minor in args.versions if args.phase == "test" else ["3.12"]:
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
            if args.phase == "test-bundle":
                archive = args.out.resolve() / bundles.archive_name(APP, target)
                test_bundle(folder, sys.executable, archive, target)
                return
            python, worker_sha = prepare(
                folder, minor, args.wheelhouse, args.phase == "bundle"
            )
            if args.phase == "test":
                test(folder, minor, python, minor == args.versions[0])
            else:
                build_bundle(folder, python, args.out.resolve(), target, worker_sha)


if __name__ == "__main__":
    main()
