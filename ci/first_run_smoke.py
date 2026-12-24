"""Start a fresh, offline app twice in a disposable directory."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from ruamel.yaml import YAML

from web_smoke import Browser


def check(folder, command, cwd):
    env = {k: v for k, v in os.environ.items() if not k.startswith("TMD_")}
    env.update(
        HOME=str(folder),
        USERPROFILE=str(folder),
        TMD_NO_BROWSER="1",
        TMD_PROFILE_DIR=str(folder / "profile"),
        TMD_KEY_FILE=str(folder / "keys" / "profile.key"),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    cfg = folder / "config.yaml"
    data = folder / "data.yaml"
    assert not cfg.exists() and not data.exists()
    topic_dir = ["chat_title", "topic", "media_type"]
    before = None
    for run in range(2):
        log = folder / f"output-{run}.log"
        with log.open("wb") as out:
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
            )
            try:
                deadline = time.monotonic() + 90
                while not data.is_file():
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("First launch did not create the YAML files")
                    time.sleep(0.15)
                settings = YAML(typ="safe").load(cfg)
                assert settings["web_host"] == "127.0.0.1" and settings["chat"] == []
                secret = settings["web_login_secret"]
                assert isinstance(secret, str) and len(secret) == 8
                b = Browser(settings["web_port"])
                b.wait(proc)
                b.call("/api/state", expected=401)
                b.call("/api/session")
                b.call("/api/unlock", {"password": secret})
                b.wait(proc, "setup")
                current = b.call("/api/settings")
                if run == 0:
                    assert "topic" not in current["settings"]["dir"]
                    saved = b.call("/api/settings", {
                        "revision": current["revision"], "patch": {"dir": topic_dir},
                    })
                    assert saved["settings"]["dir"] == topic_dir
                else:
                    assert current["settings"]["dir"] == topic_dir
                    assert settings["file_path_prefix"] == topic_dir
                snapshot = (cfg.read_bytes(), data.read_bytes())
                if before is not None:
                    assert snapshot == before
                before = snapshot
            finally:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        output = log.read_bytes()
        assert b.origin.encode() in output and b"web_login_secret" in output
        assert secret.encode() not in output
        assert all(
            secret.encode() not in p.read_bytes()
            for p in (folder / "log").glob("*.log")
        )
        if cwd != folder:
            assert not (cwd / "config.yaml").exists()
    print("Fresh install, private configuration, unlock, restart and redaction passed")
    print("Topic folder setting saved via HTTP and survived restart")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--exe", type=Path)
    group.add_argument("--script", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if args.exe:
            exe = args.exe.resolve()
            check(exe.parent, [str(exe)], root)
        else:
            folder = root / "TMD 测试 (local) & 100%!"
            folder.mkdir()
            check(folder, [sys.executable, str(args.script.resolve())], folder)
