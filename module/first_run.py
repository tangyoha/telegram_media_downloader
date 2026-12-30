"""Bootstrap only fresh installations. Never repair or replace user files."""

import hashlib
import os
import secrets
import socket
import string
import time
from pathlib import Path

from module.config_store import Conflict
from module.config_yaml import ConfigError
from module.web_security import loopback


def _create(path, text):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())


def _local_port():
    # macOS AirPlay and other desktop services may already use port 5000.
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", 5000))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _interactive(desktop: bool, env) -> bool:
    return (
        desktop and env.get("TMD_NO_BROWSER") != "1" and env.get("TMD_CONTAINER") != "1"
    )


def _initial(host: str, port: int, password: str, pending: bool) -> str:
    text = (
        "chat: []\nenable_web: true\n"
        f"web_host: {host}\nweb_port: {port}\n"
        f'web_login_secret: "{password}"\n'
    )
    if pending:
        # Allow retry after an interrupted first launch only for this exact
        # generated document. A manual edit (including a new password) opts out.
        text += f'web_setup_pending: "{hashlib.sha256(text.encode()).hexdigest()}"\n'
    return text


def prepare(root: Path, folder: Path, env, *, desktop: bool = False):
    config = folder / "config.yaml"
    if os.path.lexists(config):
        return
    sessions = root / "sessions"
    existing = [folder / "data.yaml", root / "bot.yaml", root / "data.yaml"]
    if env.get("TMD_BOT_CONFIG"):
        existing.append(Path(env["TMD_BOT_CONFIG"]))
    if any(os.path.lexists(p) for p in existing) or (
        os.path.lexists(sessions) and (not sessions.is_dir() or any(sessions.iterdir()))
    ):
        raise ConfigError(
            "Found existing data without config.yaml. Restore your original configuration before starting."
        )
    bridge = env.get("TMD_CONTAINER") == "1" and "TMD_WEB_PUBLISHED_PORT" in env
    if bridge:
        raw = env.get("TMD_WEB_INTERNAL_PORT", "5000")
        if not (
            raw.isascii()
            and raw.isdecimal()
            and len(raw) <= 5
            and 1 <= int(raw) <= 65535
        ):
            raise ConfigError("Invalid Docker Web port")
        host, port = "0.0.0.0", int(raw)
    else:
        host, port = "127.0.0.1", _local_port()
    pending = _interactive(desktop, env)
    password = (
        secrets.token_urlsafe(24)
        if pending
        else "".join(
            secrets.choice(string.ascii_letters + string.digits) for _ in range(8)
        )
    )
    _create(config, _initial(host, port, password, pending))
    _create(folder / "data.yaml", "ids_to_retry: []\n")


class DesktopSetup:
    """One short-lived launch ticket. Only Admin uses it, under its session lock."""

    def __init__(self, app, revision: str):
        self.app = app
        self.revision = revision
        self.ticket = secrets.token_urlsafe(32)
        self.expires = time.monotonic() + 600
        self.owner = ""

    def finish(self, password: str) -> None:
        from module.web_settings import apply_patch

        if (
            not isinstance(password, str)
            or not password.strip()
            or any(0xD800 <= ord(c) <= 0xDFFF for c in password)
        ):
            raise ConfigError("invalid_settings")

        def update(doc: dict) -> None:
            apply_patch(doc, {"webSecret": password})
            del doc["web_setup_pending"]

        app = self.app
        doc, _, _ = app.store.change(app.config_file, self.revision, update)
        if doc.get("web_login_secret") != password or "web_setup_pending" in doc:
            raise Conflict("Configuration was changed on disk")
        app.config = doc
        app.store.bind(app.config_file, doc)
        app.web_login_secret = password


def desktop_setup(app, *, desktop: bool) -> DesktopSetup | None:
    if (
        not _interactive(desktop, os.environ)
        or app.web_host != "127.0.0.1"
        or app.web_public_origin
        or app.web_trusted_proxies
        or not app.config.get("web_setup_pending")
    ):
        return None
    expected = _initial(app.web_host, app.web_port, app.web_login_secret, True)
    doc, revision = app.store.read(app.config_file)
    if doc != app.config or revision != hashlib.sha256(expected.encode()).hexdigest():
        return None
    return DesktopSetup(app, revision)


def address(app, env):
    if app.web_public_origin:
        return app.web_public_origin
    port = env.get("TMD_WEB_PUBLISHED_PORT", app.web_port)
    host = app.web_host if loopback(app.web_host) else "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}/"


def announce(app, *, desktop, setup: DesktopSetup | None = None):
    """Print only the location of the password, even on first launch."""
    url = address(app, os.environ)
    config = Path(app.config_file).absolute()
    opening_setup = setup and app.web_host == "127.0.0.1" and not app.web_public_origin
    if opening_setup:
        print(
            "Set your web password in the browser. Restart tdl.exe to reopen setup.",
            flush=True,
        )
    label = "Fallback password" if opening_setup else "Web password"
    try:
        print(f"Web: {url}\n{label}: see web_login_secret in {config}", flush=True)
    except UnicodeEncodeError:
        print(f"Web: {url}\n{label}: see web_login_secret in config.yaml", flush=True)
    if (
        _interactive(desktop, os.environ)
        and not app.web_public_origin
        and (app.web_host == "0.0.0.0" or loopback(app.web_host))
    ):
        import webbrowser

        try:
            if opening_setup:
                url += "#setup/" + setup.ticket
            webbrowser.open(url, new=2)
        except (OSError, webbrowser.Error):
            pass
