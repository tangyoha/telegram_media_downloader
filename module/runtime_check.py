"""Offline checks of the installed wheel, bundle files, IPC and private storage."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from module.app import Application
from module.engine_contract import ENGINE_VERSION, matches_engine
from module.user_client import _sdk
from module.web import create_web_app
from module.web_login import Controller


def check(volumes=False):
    Journal = _sdk()[0]
    from tmd_grammers.client import _EXECUTABLE
    from tmd_grammers.protocol import VERSION, LIMIT, CAPS

    package = Path(__file__).resolve().parent
    example = package / "examples"
    if not example.is_dir():
        example = package.parent / "examples"
    app = Application(
        str(example / "config.example.yaml"),
        str(example / "data.example.yaml"),
        "offline",
    )
    app.load_config()
    if app.telegram_backend != "rust_ipc" or app.enable_web or app.bot_token:
        raise RuntimeError("invalid bundled template")
    # Validate the actual packaged UI, including URL mapping and the admin gate.
    app.enable_web = True
    app.web_login_secret = secrets.token_urlsafe(32)
    app.web_port = 80
    web = create_web_app(Controller(app))
    with web.test_client() as browser:
        for url in (
            "/",
            "/assets/app.js",
            "/assets/app.css",
            "/assets/art/telegram-logo.svg",
            "/assets/art/monkey.svg",
            "/assets/art/cover.svg",
            "/assets/art/peek.svg",
            "/assets/art/LICENSE",
            "/assets/notices.txt",
        ):
            with browser.get(url) as page:
                if page.status_code != 200 or not page.get_data():
                    raise RuntimeError("missing management asset: " + url)
        if browser.get("/api/state").status_code != 401:
            raise RuntimeError("management endpoint is not locked")

    with tempfile.TemporaryDirectory(prefix="tmd-check-") as scratch:
        base = Path(scratch).resolve()
        if volumes and os.environ.get("TMD_CONTAINER") != "1":
            raise RuntimeError("--volumes is only for an isolated test container")

        def target(name):
            dirs = {
                "state": "/state",
                "keys": "/keys",
                "db": "/app/sessions",
                "out": "/app/downloads",
            }
            parent = Path(dirs[name]) if volumes else base / name
            return parent / "tmd-runtime-check"

        profile, key = target("state"), target("keys") / "probe.key"
        database = target("db") / "probe.db"
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        journal = Journal(database)
        try:
            reused = journal.account is not None
            journal.bind(1, "0" * 64)
        finally:
            journal.close()

        env = dict(os.environ, TMD_PROFILE_DIR=str(profile), TMD_KEY_FILE=str(key))

        def probe(root, expected=None):
            epoch = secrets.token_hex(16)
            hello = dict(
                v=VERSION,
                epoch=epoch,
                root=str(root),
                require=sorted(CAPS),
                expected_user_id="1",
                api_id=1,
                max_bytes=LIMIT,
            )
            done = subprocess.run(
                [str(_EXECUTABLE), "--check-runtime"],
                env=env,
                timeout=45,
                input=json.dumps(hello).encode("ascii") + b"\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            reply = json.loads(done.stdout)
            if expected:
                if not done.returncode or reply.get("error") != expected:
                    raise RuntimeError("unexpected root validation result")
                return
            if (
                done.returncode
                or not reply.get("ok")
                or reply.get("epoch") != epoch
                or reply.get("v") != VERSION
                or not matches_engine(reply, "priority")
            ):
                raise RuntimeError("runtime handshake failed")
            return reply["storage"]

        root = target("out") / "Unicode 测试"
        first = probe(root)
        if first != ("reused" if reused else "created") or probe(root) != "reused":
            raise RuntimeError("persistent storage mismatch")
        probe(profile, "unsafe_root")
        with tempfile.NamedTemporaryFile(dir=root, prefix="write-") as sample:
            sample.write(b"offline")
            sample.flush()
            os.fsync(sample.fileno())
        print(
            json.dumps(
                {
                    "ok": True,
                    "engine": ENGINE_VERSION,
                    "ipc": VERSION,
                    "storage": first,
                    "reopen": True,
                    "network": False,
                }
            )
        )
