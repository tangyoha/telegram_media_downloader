"""Rebuild the local topic edition with a matching, separately staged SDK and worker."""
from __future__ import annotations

import argparse
import difflib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))
import bundles  # noqa: E402
import engine_wheel  # noqa: E402
import verify  # noqa: E402

CACHE = ROOT / ".cache" / "topic-engine"
PATCH = ROOT / "tools" / "topic-engine.patch"
VERSION = f"{verify.APP}-topic.3"
TARGET = "windows-x64"
WINDOWS_PROFILE = "topic-edition"
PIN = "3af9f4113ddbdf36b68f7b5b08ba999a089813c5"


def git(folder: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "credential.helper=", *args], cwd=folder, text=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).strip()


def prepare() -> Path:
    if engine_wheel.ENGINE != PIN:
        raise RuntimeError("Rebase the topic patch before changing the engine pin")
    path = CACHE / "pinned-topic-worker"
    path.mkdir(exist_ok=True, parents=True)
    if not (path / ".git").exists():
        if any(path.iterdir()):
            raise RuntimeError("Unexpected worker build directory")
        git(path, "init", "-q")
        url = re.search(r'https://github.com/[\w.-]+/tmd-grammers\.git',
                        (ROOT / 'ci/engine_wheel.py').read_text('utf-8'))
        if not url:
            raise RuntimeError("Missing reviewed upstream engine URL")
        git(path, "remote", "add", "origin", url[0])
    if not (path / 'Cargo.toml').exists():
        git(path, "fetch", "--no-tags", "--depth=1", "origin", PIN)
        git(path, "-c", "core.autocrlf=false", "checkout", "--detach", "FETCH_HEAD")
    if (git(path, "rev-parse", "HEAD") != PIN
            or git(path, "rev-parse", "HEAD:.gitmodules") != engine_wheel.MODULES
            or git(path, "rev-parse", "HEAD:third_party/grammers") != engine_wheel.GRAMMERS
            or git(path, "diff", "HEAD", "--", ".gitmodules")):
        raise RuntimeError("Unexpected engine checkout")
    sub = path / 'third_party/grammers'
    if not (sub / '.git').exists():
        git(path, "submodule", "update", "--init", "--depth=1", "--", "third_party/grammers")
    if git(sub, "rev-parse", "HEAD") != engine_wheel.GRAMMERS or git(sub, "status", "--porcelain"):
        raise RuntimeError("Unexpected Grammers checkout")
    applied = git(path, "diff", "HEAD", "--name-only")
    if not applied:
        git(path, "apply", "--check", str(PATCH))
        git(path, "apply", str(PATCH))
    else:
        git(path, "apply", "--reverse", "--check", str(PATCH))
    check_changes(path)
    return path


def check_changes(path: Path) -> None:
    files = git(path, "diff", "HEAD", "--name-only").splitlines()
    changed = []
    for file in sorted(files):
        before = subprocess.check_output(["git", "show", "HEAD:" + file], cwd=path).decode("utf-8")
        after = (path / file).read_text("utf-8")
        changed.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                            "a/" + file, "b/" + file))
    if ''.join(changed) != PATCH.read_text('utf-8'):
        raise RuntimeError("Unexpected worker changes in build directory")


def build_worker(path: Path) -> Path:
    binary = path / "target/release/tdl-rust.exe"
    home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()
    flags = [f"--remap-path-prefix={path}=/tmd", f"--remap-path-prefix={home}=/cargo"]
    opts = ["--config", "build.rustflags=" + json.dumps(flags), "--locked", "--release"]
    subprocess.run(["cargo", "test", *opts, "--bin", "tdl-rust", "topic_title"], check=True, cwd=path)
    subprocess.run(["cargo", "rustc", *opts, "--bin", "tdl-rust", "--", "-Clink-arg=/Brepro"],
                   cwd=path, check=True)
    return binary


def package(path: Path, worker: Path, out: Path) -> None:
    if importlib.metadata.version('tmd-grammers') != '0.7.0':
        raise RuntimeError('Install the project dependencies first')
    if out.exists() and any(out.iterdir()):
        raise RuntimeError('Choose an empty output directory')
    with tempfile.TemporaryDirectory(dir=CACHE, prefix='topic-') as tmp:
        stage = Path(tmp)
        sdk = stage / 'sdk/tmd_grammers'
        shutil.copytree(path / 'python/tmd_grammers', sdk,
                        ignore=shutil.ignore_patterns('_bin', '__pycache__', '*.pyc'))
        (sdk / '_bin').mkdir(exist_ok=True)
        shutil.copyfile(worker, sdk / '_bin/tdl-rust.exe')
        env = {**os.environ, 'PYTHONPATH': str(sdk.parent), 'PYTHONNOUSERSITE': '1'}
        probe = '''import asyncio
from unittest.mock import AsyncMock
from tmd_grammers import UserClient
from tmd_grammers.protocol import CAPS
from tmd_grammers.client import _EXECUTABLE
from pathlib import Path
import sys
assert Path(_EXECUTABLE).resolve() == Path(sys.argv[1]).resolve()
assert 'forum_title' in CAPS
async def check():
    c=object.__new__(UserClient)
    c._query=AsyncMock(return_value={'chat':'-1001234567890','topic_id':41,'title':'Sample'})
    result=await c.forum_title(-1001234567890,41)
    assert result['title']=='Sample'
    c._query.assert_awaited_once_with('forum_title',peer='-1001234567890',topic_id=41)
asyncio.run(check())
print('Paired SDK path and forum_title request verified')'''
        subprocess.run([sys.executable, '-c', probe, str(sdk / '_bin/tdl-rust.exe')],
                       cwd=stage, env=env, check=True)
        dist = stage / 'dist'
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN',
                        '--distpath', str(dist), '--workpath', str(stage / 'build'),
                        'tools/media_downloader.spec'], cwd=ROOT, env=env, check=True)
        root = dist / 'tdl'
        for name in bundles.EXAMPLES:
            shutil.copyfile(ROOT / 'examples' / name, root / name)
        (root / 'TOPIC-EDITION.txt').write_text(
            'Local topic edition ' + VERSION + '\nSettings > Naming > Topic name_ID\n'
            '本地话题版。设置的目录层级中添加话题名_编号，保存后重启。\n'
            '首次使用本版时需要单独登录 Telegram。\n', encoding='utf-8-sig')
        archive = bundles.pack(root, stage / 'packed', verify.APP, TARGET)
        archive = archive.rename(archive.with_name(f'telegram-media-downloader-{VERSION}-{TARGET}.zip'))
        (archive.parent / 'SHA256SUMS').write_bytes(bundles.checksum_line(archive).encode('ascii'))
        verify.test_bundle(stage, Path(sys.executable), archive, TARGET, bundles.sha256(worker),
                           windows_profile=WINDOWS_PROFILE)
        out.mkdir(parents=True, exist_ok=True)
        for name in [archive.name, 'SHA256SUMS']:
            with (out / name).open('xb') as dst, (archive.parent / name).open('rb') as src:
                shutil.copyfileobj(src, dst)
        bundles.verify_checksum(out / archive.name)
        print(out / archive.name, bundles.sha256(out / archive.name))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / VERSION)
    args = parser.parse_args()
    if os.name != 'nt' or bundles.native_target() != TARGET:
        parser.error('Build the Windows x64 edition on Windows x64')
    for key in list(os.environ):
        if key.startswith('TMD_') or key in ('TELEGRAM_API_ID', 'TELEGRAM_API_HASH', 'BOT_TOKEN'):
            os.environ.pop(key)
    os.environ.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', TMD_NO_BROWSER='1')
    if not (ROOT / 'frontend/node_modules/esbuild').is_dir():
        subprocess.run(['npm.cmd', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'],
                       cwd=ROOT / 'frontend', check=True)
    subprocess.run(['npm.cmd', 'run', 'build'], cwd=ROOT / 'frontend', check=True)
    path = prepare()
    package(path, build_worker(path), args.out.resolve())


if __name__ == '__main__':
    main()
