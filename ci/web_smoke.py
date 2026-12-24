"""Exercise the production web server and genuine Rust worker with no Telegram access."""

import argparse
import contextlib
import http.client
import http.cookies
import json
import os
import platform
from pathlib import Path
import queue
import secrets
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time


# Allow for cold interpreter startup under ARM emulation on a shared runner.
SLOW_START = platform.machine().lower() in ("arm64", "aarch64")


class Reject(socketserver.StreamRequestHandler):
    """Local-only sink. Never establish an upstream connection."""

    def handle(self):
        self.connection.settimeout(8)
        first = self.rfile.readline(2048)
        if not first.startswith(b"CONNECT "):
            return
        for _ in range(32):
            line = self.rfile.readline(2048)
            if line in (b"", b"\r\n"):
                break
        self.server.requests.put(True)
        self.wfile.write(
            b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n"
        )


class Browser:
    def __init__(self, port):
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.cookies = http.cookies.SimpleCookie()
        self.csrf = ""

    def call(self, path, data=None, expected=200):
        h = {
            "Origin": self.origin,
            "Cookie": self.cookies.output(attrs=[], header="", sep="; ").strip(),
        }
        if data is not None:
            h.update({"Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        with contextlib.closing(
            http.client.HTTPConnection("127.0.0.1", self.port, timeout=12)
        ) as conn:
            conn.request(
                "GET" if data is None else "POST",
                path,
                None if data is None else json.dumps(data),
                h,
            )
            r = conn.getresponse()
            for cookie in r.headers.get_all("Set-Cookie") or ():
                self.cookies.load(cookie)
            content = r.read()
            if r.status not in (
                expected if isinstance(expected, tuple) else (expected,)
            ):
                raise RuntimeError(f"unexpected {r.status} for {path}")
            if path.startswith("/api/"):
                obj = json.loads(content)
                self.csrf = obj.get("csrf", self.csrf)
                return obj
            return content

    def wait(self, proc=None, phase=None, seconds=120 if SLOW_START else 45):
        deadline = time.monotonic() + seconds
        state = {}
        while time.monotonic() < deadline:
            if proc is not None and proc.poll() is not None:
                raise RuntimeError(f"app exited {proc.returncode}")
            try:
                state = self.call("/api/state" if phase else "/api/health")
                if not phase or (state["phase"] == phase and not state.get("attempt")):
                    return state
            except OSError:
                pass
            time.sleep(0.15)
        if phase is None:
            raise RuntimeError(f"/api/health did not respond within {seconds}s")
        raise RuntimeError(
            f"expected {phase}, observed {state.get('phase')}, error {state.get('error')}"
        )


def exercise(root, cmd, proxy, *, windows_profile=None):
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0))
        port = local.getsockname()[1]
    b = Browser(port)
    password = secrets.token_urlsafe(30)
    cfg = root / "config.yaml"
    cfg.write_text(
        f"# isolated\nenable_web: true\nweb_port: {port}\nweb_login_secret: {password}\n",
        encoding="utf8",
    )
    initial = cfg.read_bytes()
    # Windows reads USERPROFILE, Unix reads TMD_PROFILE_DIR or HOME.
    env = dict(
        os.environ,
        USERPROFILE=str(root),
        HOME=str(root),
        TMD_PROFILE_DIR=str(root / ".telegram_media_downloader" / "default"),
        TMD_KEY_FILE=str(root / "keys" / "profile.key"),
        TMD_BOT_CONFIG=str(root / "bot.yaml"),
        TMD_CONFIG_DIR=str(root),
        TMD_NO_BROWSER="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    phone = "+12025550199"
    api_hash = secrets.token_hex(16)
    fake_proxy_pw = secrets.token_hex(16)
    log = root / "service.log"
    with log.open("wb") as out:
        proc = subprocess.Popen(
            cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env
        )
        try:
            started = time.monotonic()
            b.wait(proc)
            print(f"Web ready in {time.monotonic() - started:.2f}s", flush=True)
            assert b"/assets/app.js" in b.call("/")
            assert len(b.call("/assets/app.js")) > 10000
            assert b.call("/api/state", expected=401)["error"] == "unlock_required"
            b.call("/api/session")
            b.call("/api/unlock", {"password": password})
            b.wait(proc, "setup")
            assert initial == cfg.read_bytes()
            current = b.call("/api/settings")
            assert current["settings"]["host"] == "0.0.0.0"
            saved = b.call(
                "/api/settings",
                {
                    "revision": current["revision"],
                    "patch": {
                        "appId": "42",
                        "apiHash": api_hash,
                        "proxy": {
                            "scheme": "http",
                            "hostname": "127.0.0.1",
                            "port": str(proxy.server_address[1]),
                            "auth": True,
                            "username": "local",
                            "password": fake_proxy_pw,
                        },
                    },
                },
            )
            for secret in (password, api_hash, fake_proxy_pw):
                assert secret not in json.dumps(saved)
            assert set(saved["settings"]["proxy"]) == {
                "scheme",
                "hostname",
                "port",
                "auth",
            }
            b.wait(proc, "required")
            for method in ["qr", "phone"]:
                while not proxy.requests.empty():
                    proxy.requests.get_nowait()
                packet = dict(action="start", method=method)
                if method == "phone":
                    packet["phone"] = phone
                result = b.call("/api/login", packet)
                assert result.get("attempt")
                try:
                    proxy.requests.get(timeout=60 if SLOW_START else 18)
                except queue.Empty:
                    current = b.call("/api/state")
                    raise RuntimeError(
                        f"No local CONNECT for {method}: {current.get('error')}"
                    ) from None
                curr = b.call("/api/state")
                if curr.get("attempt"):
                    b.call(
                        "/api/login",
                        dict(
                            action="cancel", attempt=curr["attempt"], step=curr["step"]
                        ),
                        expected=(200, 409),
                    )
                b.wait(proc, "required")
                print(
                    "Rust",
                    method,
                    "via local rejecting proxy; worker returned to idle",
                    flush=True,
                )
            b.call("/api/logout", {})
            b.call("/api/settings", expected=401)
            if os.name == "nt" and windows_profile:
                profiles = root / ".telegram_media_downloader"
                assert (profiles / windows_profile / "client.lock").is_file()
                assert {p.name for p in profiles.iterdir()} == {windows_profile}
                print(f"Verified isolated Windows profile: {windows_profile}", flush=True)
            raw = cfg.read_bytes()
            for k in [
                b"max_download_task",
                b"language:",
                b"media_types:",
                b"telegram_backend:",
            ]:
                assert k not in raw
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(30 if SLOW_START else 10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    if os.name == "posix" and proc.returncode:
        raise RuntimeError(f"SIGTERM shutdown exited with {proc.returncode}")
    for secret in (password, api_hash, phone, fake_proxy_pw):
        assert secret.encode() not in log.read_bytes()
    print(
        "Locked UI, setup, real IPC, proxy, redaction, no default backfill and logout passed",
        flush=True,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", type=Path)
    ap.add_argument("--script", type=Path)
    ap.add_argument("--windows-profile", choices=("default", "topic-edition"))
    args = ap.parse_args()
    cmd = (
        [str(args.exe.resolve())]
        if args.exe
        else [
            sys.executable,
            str(
                args.script.resolve()
                if args.script
                else Path(__file__).resolve().parents[1] / "media_downloader.py"
            ),
        ]
    )
    with (
        tempfile.TemporaryDirectory() as tmp,
        socketserver.ThreadingTCPServer(("127.0.0.1", 0), Reject) as sink,
    ):
        sink.requests = queue.Queue()
        thread = threading.Thread(target=sink.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(Path(tmp), cmd, sink, windows_profile=args.windows_profile)
        finally:
            sink.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    main()
