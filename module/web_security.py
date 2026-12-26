"""Origin policy and revocable, process-local administrator sessions."""

import hashlib
import hmac
import ipaddress
import os
import secrets
import sys
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from flask import g, jsonify, request

from module.config_store import Conflict
from module.config_yaml import ConfigError


# ipaddress.is_private also includes link-local and reserved addresses.
_LAN = tuple(
    ipaddress.ip_network(block)
    for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def lan_address(address):
    return any(address in network for network in _LAN)


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def published_port(app):
    """Only the local bridge Compose deployment opts into port translation."""
    raw = os.environ.get("TMD_WEB_PUBLISHED_PORT")
    if raw is None:
        return None
    if (
        os.environ.get("TMD_CONTAINER") != "1"
        or not 1 <= len(raw) <= 5
        or not raw.isascii()
        or not raw.isdecimal()
        or not 1 <= int(raw) <= 65535
        or raw != str(int(raw))
    ):
        raise ConfigError("TMD_WEB_PUBLISHED_PORT needs a Docker port from 1 to 65535")
    if app.web_host != "0.0.0.0" or app.web_public_origin or app.web_trusted_proxies:
        raise ConfigError(
            "Local Docker publishing requires web_host: 0.0.0.0 without HTTPS proxy settings"
        )
    target = os.environ.get("TMD_WEB_INTERNAL_PORT")
    if target is not None and target != str(app.web_port):
        raise ConfigError("web_port must match TMD_WEB_INTERNAL_PORT in Compose")
    return int(raw)


_ROUTES = Path("/proc/net/route")


def bridge_gateway():
    """Discover the single active IPv4 default route in this network namespace."""
    error = ConfigError(
        "Local Docker publishing requires one private IPv4 bridge gateway"
    )
    gateways = set()
    try:
        for line in _ROUTES.read_text(encoding="ascii").splitlines()[1:]:
            fields = line.split()
            if len(fields) < 8 or fields[1] != "00000000" or fields[7] != "00000000":
                continue
            if int(fields[3], 16) & 3 != 3:  # RTF_UP | RTF_GATEWAY
                continue
            raw = bytes.fromhex(fields[2])
            address = ipaddress.IPv4Address(int.from_bytes(raw, sys.byteorder))
            if len(raw) != 4 or not lan_address(address):
                raise error
            gateways.add(address)
    except (OSError, ValueError):
        raise error from None
    if len(gateways) != 1:
        raise error
    return gateways.pop()


def policy(app):
    """A proxy must overwrite Host and X-Forwarded-Proto. Ignore forwarded client IPs."""
    if (
        not app.enable_web
        or not isinstance(app.web_login_secret, str)
        or not app.web_login_secret.strip()
    ):
        raise ConfigError("Set web_login_secret before enabling the Web UI")
    if (
        type(app.web_port) is not int
        or not 1 <= app.web_port <= 65535
        or not isinstance(app.web_host, str)
    ):
        raise ConfigError("Invalid Web bind address or port")
    if (
        (app.web_host == "0.0.0.0" or loopback(app.web_host))
        and app.web_trusted_proxies == []
        and app.web_public_origin == ""
    ):
        return None, ()
    try:
        if not isinstance(app.web_public_origin, str) or not isinstance(
            app.web_trusted_proxies, list
        ):
            raise ValueError()
        url = urlsplit(app.web_public_origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or app.web_public_origin != f"https://{url.netloc}"
            or "*" in url.netloc
            or "%" in url.netloc
            or "\\" in url.netloc
            or url.netloc.endswith(":")
            or url.port == 0
            or any(c.isspace() for c in url.netloc)
        ):
            raise ValueError()
        networks = tuple(
            ipaddress.ip_network(p)
            for p in app.web_trusted_proxies
            if isinstance(p, str)
        )
        if (
            not networks
            or len(networks) != len(app.web_trusted_proxies)
            or any(n.prefixlen < (24 if n.version == 4 else 64) for n in networks)
        ):
            raise ValueError()
    except (ValueError, TypeError):
        raise ConfigError(
            "Use 0.0.0.0 or loopback for direct HTTP, or configure web_public_origin and narrow web_trusted_proxies for HTTPS"
        ) from None
    return app.web_public_origin, networks


def fail(error, status=400, **extra):
    return jsonify(error=error, **extra), status


class Admin:
    lifetime = 3600

    def __init__(self, app, published=None, *, setup=None):
        self.origin, self.trusted = policy(app)
        self.password = app.web_login_secret.encode()
        self.gateway = bridge_gateway() if published is not None else None
        self.port = published if published is not None else app.web_port
        self.allow_lan = app.web_host == "0.0.0.0" and not self.origin
        self.cookie = ("__Host-" if self.origin else "") + f"tmd_admin_{self.port}"
        self.key = secrets.token_bytes(32)
        self.sessions = {}
        self.failures = deque(maxlen=8)
        self.lock = threading.Lock()
        self.setup = (
            setup
            if published is None and not self.origin and app.web_host == "127.0.0.1"
            else None
        )

    def _csrf(self, token):
        return hmac.new(self.key, token.encode(), hashlib.sha256).hexdigest()

    def alive(self, token):
        with self.lock:
            return self.sessions.get(token, 0) > time.monotonic()

    def _direct_allowed(self, remote, host):
        if self.gateway is not None:
            # Docker must also bind the host side to loopback. Never trust a
            # forwarded client address or fall through to LAN policy here.
            return host in ("127.0.0.1", "localhost") and (
                remote.is_loopback or remote == self.gateway
            )
        if loopback(host):
            return remote.is_loopback
        # Only numeric LAN hosts. Never use DNS or trust a forwarded client IP.
        return (
            self.allow_lan
            and (remote.is_loopback or lan_address(remote))
            and lan_address(ipaddress.ip_address(host))
        )

    def _origin(self):
        try:
            remote = ipaddress.ip_address(request.remote_addr)
            if self.origin:
                if (
                    not any(remote in n for n in self.trusted)
                    or request.headers.get("X-Forwarded-Proto") != "https"
                    or "https://" + request.environ.get("HTTP_HOST", "") != self.origin
                ):
                    return None
                return self.origin
            host = request.environ.get("HTTP_HOST", "")
            if (
                not host
                or not host.isascii()
                or any(c.isspace() or ord(c) < 33 or ord(c) == 127 for c in host)
            ):
                return None
            dest = urlsplit("http://" + host)
            if (
                host != dest.netloc
                or host.endswith(":")
                or dest.port == 0
                or any(c in host for c in "/?#\\%")
                or dest.username is not None
                or dest.password is not None
                or not self._direct_allowed(remote, dest.hostname)
                or dest.scheme != "http"
                or (dest.port or 80) != self.port
                or any(
                    name.lower().startswith("x-forwarded-")
                    or name.lower() == "forwarded"
                    for name in request.headers.keys()
                )
            ):
                return None
            return "http://" + request.host
        except (ValueError, TypeError):
            return None

    def before(self):
        origin = self._origin()
        if origin is None:
            return fail("invalid_origin", 403)
        if request.headers.get("Sec-Fetch-Site") in ("same-site", "cross-site"):
            return fail("cross_site", 403)
        token = request.cookies.get(self.cookie, "")
        if not token.isascii() or len(token) != 43:
            token = ""
        g.admin = token if self.alive(token) else ""
        public = request.endpoint in {
            "index", "static", "health", "session", "unlock", "setup_password"
        }
        if not public and not g.admin:
            return fail("unlock_required", 401)
        if request.method not in {"GET", "HEAD"}:
            if request.method != "POST" or request.headers.get("Origin") != origin:
                return fail("invalid_origin", 403)
            candidate = request.headers.get("X-CSRF-Token", "")
            if (
                not token
                or not candidate.isascii()
                or not hmac.compare_digest(self._csrf(token), candidate)
            ):
                return fail("csrf", 403)
            if not request.is_json or not isinstance(
                request.get_json(silent=True), dict
            ):
                return fail("json_required")
        if request.method == "GET" and request.headers.get("Origin") not in (
            None,
            origin,
        ):
            return fail("invalid_origin", 403)
        return None

    @staticmethod
    def after(response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            }
        )
        return response

    def _session(self, token, active, **extra):
        response = jsonify(authenticated=active, csrf=self._csrf(token), **extra)
        response.set_cookie(
            self.cookie,
            token,
            httponly=True,
            secure=bool(self.origin),
            samesite="Strict",
            path="/",
            max_age=self.lifetime,
        )
        return response

    def bootstrap(self):
        token = g.admin or request.cookies.get(self.cookie, "")
        if len(token) != 43 or not token.isascii():
            token = secrets.token_urlsafe(32)
        with self.lock:
            if self._owns_setup(token):
                return self._session(token, False, setup=True)
            if self.setup:
                return self._session(token, False, setupPending=True)
        return self._session(token, bool(g.admin))

    def _owns_setup(self, token: str) -> bool:
        return bool(
            self.setup
            and time.monotonic() < self.setup.expires
            and self.setup.owner
            and hmac.compare_digest(self.setup.owner, token)
        )

    def setup_password(self):
        """Redeem the launch ticket for a setup-only cookie, then set the password."""
        body = request.get_json()
        with self.lock:
            setup = self.setup
            if not setup or time.monotonic() >= setup.expires:
                return fail("setup_expired", 403)
            if set(body) == {"ticket"}:
                ticket = body["ticket"]
                if (
                    setup.owner
                    or not isinstance(ticket, str)
                    or not ticket.isascii()
                    or not hmac.compare_digest(setup.ticket, ticket)
                ):
                    return fail("setup_expired", 403)
                setup.ticket = ""
                setup.owner = secrets.token_urlsafe(32)
                return self._session(setup.owner, False, setup=True)
            if set(body) != {"password"} or not self._owns_setup(
                request.cookies[self.cookie]
            ):
                return fail("setup_expired", 403)
            return self._finish_setup(body["password"])

    def _finish_setup(self, password: str):
        try:
            self.setup.finish(password)
        except (Conflict, BlockingIOError):
            return fail("setup_changed", 409)
        except ConfigError as exc:
            return fail(
                "short_web_secret" if str(exc) == "short_web_secret" else "setup_invalid"
            )
        except OSError:
            return fail("setup_write_failed", 500)
        self.password = password.encode()
        self.setup = None
        return self._sign_in(time.monotonic())

    def unlock(self):
        if g.admin:
            return self._session(g.admin, True)
        password = request.get_json().get("password")
        with self.lock:
            now = time.monotonic()
            while self.failures and self.failures[0] + 60 <= now:
                self.failures.popleft()
            if len(self.failures) >= self.failures.maxlen:
                return fail(
                    "too_many_attempts",
                    429,
                    retryAfter=int(self.failures[0] + 61 - now),
                )
            if not isinstance(password, str) or not hmac.compare_digest(
                password.encode(), self.password
            ):
                self.failures.append(now)
                return fail("wrong_secret", 401)
            # A manual unlock with the fallback secret also closes setup.
            if self.setup:
                return self._finish_setup(password)
            return self._sign_in(now)

    def _sign_in(self, now: float):
        self.failures.clear()
        self.sessions = {k: v for k, v in self.sessions.items() if v > now}
        if len(self.sessions) >= 64:
            return fail("session_limit", 429)
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + self.lifetime
        return self._session(token, True)

    def logout(self):
        with self.lock:
            self.sessions.pop(g.admin, None)
        return self._session(secrets.token_urlsafe(32), False)
