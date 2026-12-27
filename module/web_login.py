"""First sign-in coordinator. All methods run on the application event loop."""

import asyncio
import math
import re
import secrets
import time
from dataclasses import dataclass, field

from module.config_store import Conflict
from module.config_yaml import ConfigError
from module.mounted_yaml import RecoveryError
from module.user_client import LoginRequired, engine_proxy, user_problem
from module import web_settings


class WebError(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status
        super().__init__(code)


def _pipe():
    from tmd_grammers.login import LoginPipe

    return LoginPipe()


@dataclass
class Attempt:
    owner: str
    pipe: object
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    task: asyncio.Task | None = None
    touched: float = field(default_factory=time.monotonic)
    resend_at: float | None = None
    step: int = 0
    prompt: dict = field(default_factory=lambda: {"phase": "starting"})
    committing: bool = False
    cancelled: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event)


TRANSIENT = {
    "rpc_server",
    "rpc_timeout",
    "rpc_call_fail",
    "rpc_error",
    "login_timeout",
    "start_timeout",
    "startup_timeout",
    "connection_lost",
    "network",
    "transport",
    "transport_flood",
    "flood_wait",
    "io",
    "worker_timeout",
    "connection",
    "timeout",
    "pipe_lost",
    "transport_error",
    "startup_failed",
    "worker_start_failed",
}


# Connecting usually takes a few seconds. Do not alarm anyone before this.
BOT_PATIENCE = 10


class Controller:
    def __init__(self, app, *, pipe_factory=_pipe):
        self.app = app
        self.factory = pipe_factory
        self.alive = lambda _: False
        self.attempt = None
        self.phase = "checking"
        self.error = None
        self.account = None
        self.flood_until = 0.0
        self.next_phone = 0.0
        self.wake = asyncio.Event()
        self.restart = False
        self.stopping = False
        self.registry = None
        self.watch = None
        self.commit_error = None
        self.bot_since = None
        self.bot_error = None

    def bot_status(self):
        if self.bot_error:
            return "failed"
        if self.bot_since is not None and time.monotonic() - self.bot_since > BOT_PATIENCE:
            return "connecting"
        return None

    async def connect(self, client):
        """Open the bound journal and probe the profile before allowing an attempt."""
        self.watch = asyncio.create_task(self._expire())
        while not self.stopping:
            self.phase = "checking"
            self.error = None
            self.wake.clear()
            pending, self.commit_error = self.commit_error, None
            try:
                await client.start()
            except LoginRequired:
                self.error = pending
                self.phase = (
                    "required" if self.app.api_id and self.app.api_hash else "setup"
                )
            except Exception as exc:
                reason = user_problem(exc)
                if reason not in TRANSIENT and not reason.startswith("proxy_"):
                    raise
                self.phase = "unavailable"
                self.error = reason
            else:
                if self.app.bot_token and (
                    not self.app.api_id or not self.app.api_hash
                ):
                    await client.stop()
                    self.phase = "setup"
                else:
                    me = client.me
                    self.account = {
                        "id": str(me.id),
                        "name": getattr(me, "title", "")
                        or getattr(me, "username", "")
                        or str(me.id),
                    }
                    self.phase = "preparing"
                    return
            await self.wake.wait()
        raise asyncio.CancelledError

    def ready(self, registry):
        self.registry = registry
        self.phase = "connected"

    def snapshot(self, owner):
        now = time.monotonic()
        a = self.attempt
        result = {
            "phase": self.phase,
            "serverTime": time.time(),
            "error": self.error,
            "account": self.account,
            "restart": self.restart,
            "bot": self.bot_status(),
            "botError": self.bot_error,
            "retryAfter": max(0, math.ceil(self.flood_until - now)),
            "phoneAfter": max(0, math.ceil(self.next_phone - now)),
        }
        if a:
            if owner != a.owner:
                return {"phase": "busy"}
            a.touched = now
            result.update(a.prompt, attempt=a.id, step=a.step)
            if a.prompt.get("phase") == "code" and a.resend_at is not None:
                result["resendAt"] = result["serverTime"] + max(0, a.resend_at - now)
            if a.cancelled:
                result = {"phase": "cancelling"}
        return result

    async def _expire(self):
        while not self.stopping:
            await asyncio.sleep(3)
            a = self.attempt
            if (
                a
                and not a.committing
                and (time.monotonic() - a.touched > 75 or not self.alive(a.owner))
            ):
                await self.cancel(a.owner)

    async def close(self):
        self.stopping = True
        self.wake.set()
        if self.watch:
            self.watch.cancel()
            await asyncio.gather(self.watch, return_exceptions=True)
        if self.attempt:
            await self.cancel(self.attempt.owner)
        if self.registry:
            await self.registry.close()

    async def cancel(self, owner):
        a = self.attempt
        if not a or a.owner != owner:
            return
        if not a.committing and not a.cancelled:
            a.cancelled = True
            if a.task:
                a.task.cancel()
        # Cover cancellation before create_task first schedules _drive().
        if a.task:
            await asyncio.shield(asyncio.gather(a.task, return_exceptions=True))
        if self.attempt is a and not a.pipe.process:
            self.attempt = None

    def _reconnect(self):
        self.phase = "checking"
        self.error = None
        self.wake.set()

    def _launch(self, owner, packet):
        if self.stopping or self.attempt or self.phase != "required":
            raise WebError("login_unavailable", 409)
        method = packet.get("method")
        phone = packet.get("phone", "")
        if (
            method not in ("phone", "qr")
            or not isinstance(phone, str)
            or (method == "phone" and not re.fullmatch(r"\+[1-9][0-9]{4,14}", phone))
            or (method == "qr" and phone)
        ):
            raise WebError("phone_invalid")
        now = time.monotonic()
        if now < self.flood_until or (method == "phone" and now < self.next_phone):
            raise WebError("flood_wait", 429)
        if set(packet) - {"action", "method", "phone"}:
            raise WebError("invalid_login")
        if method == "phone":
            self.next_phone = now + 30
        self.error = None
        a = Attempt(owner, self.factory())
        self.attempt = a
        a.task = asyncio.create_task(self._drive(a, method, phone))

    async def action(self, owner, packet):
        action = packet.get("action")
        if action == "retry" and self.phase == "unavailable" and not self.attempt:
            self._reconnect()
        elif action == "start":
            self._launch(owner, packet)
        else:
            a = self.attempt
            if (
                not a
                or owner != a.owner
                or a.id != packet.get("attempt")
                or a.committing
                or a.cancelled
            ):
                raise WebError("stale_attempt", 409)
            phase = a.prompt["phase"]
            step = packet.get("step")
            # Explicit cancellation can overlap the acknowledgement of the
            # user's own code/resend. Never carry it into another challenge.
            submitting = action == "cancel" and phase == "checking" and not packet.get("qrOnly")
            if type(step) is not int or (
                step != a.step and not (submitting and step == a.step - 1)
            ):
                raise WebError("stale_attempt", 409)
            if action == "cancel":
                if packet.get("qrOnly") and phase not in ("starting", "qr"):
                    raise WebError("stale_attempt", 409)
                await self.cancel(owner)
                return self.snapshot(owner)
            if action == "resend" and phase == "code":
                if a.resend_at is None or time.monotonic() < a.resend_at:
                    raise WebError("resend_unavailable", 409)
                reply = {"action": "resend"}
            elif action in ("password", "code") and action == phase:
                value = packet.get("value")
                if action == "code" and isinstance(value, str):
                    value = value.strip()
                if (
                    not isinstance(value, str)
                    or not value
                    or len(value.encode()) > (1024 if action == "password" else 256)
                ):
                    raise WebError("invalid_login")
                reply = {"action": action, "value": value}
            else:
                raise WebError("stale_attempt", 409)
            a.step += 1
            a.prompt = {"phase": "checking"}
            try:
                await a.pipe.send(reply)
            except Exception:
                if self.attempt is a:
                    await self.cancel(owner)
                raise WebError("stale_attempt", 409) from None
        return self.snapshot(owner)

    async def _drive(self, a, method, phone):
        saved = False
        try:
            async with asyncio.timeout(630):
                await a.pipe.open(
                    api_id=int(self.app.api_id),
                    api_hash=self.app.api_hash,
                    method=method,
                    phone=phone,
                    expected_user_id=self.app.telegram_user_id,
                    proxy=engine_proxy(self.app.proxy),
                )
                del phone
                while True:
                    event = await a.pipe.receive()
                    kind = event.get("event")
                    if kind == "flood":
                        self.flood_until = max(
                            self.flood_until,
                            time.monotonic() + max(1, int(event["seconds"])),
                        )
                        self.error = "flood_wait"
                        return
                    if a.cancelled or (not a.committing and not self.alive(a.owner)):
                        return
                    if kind == "authorized" and not a.committing and not self.stopping:
                        a.committing = True
                        a.prompt = {"phase": "saving"}
                        await a.pipe.send({"action": "commit"})
                    elif kind == "saved" and a.committing:
                        saved = True
                        break
                    elif kind in ("code", "qr", "password") and not a.committing:
                        prompt = {"phase": kind, "error": event.get("error")}
                        if kind == "qr":
                            prompt.update(
                                token=event["token"], expires=event["expires"]
                            )
                        if kind == "code":
                            delay = event.get("resend")
                            a.resend_at = (
                                None if delay is None else time.monotonic() + delay
                            )
                            prompt.update(
                                channel=event["channel"],
                                length=event.get("length"),
                                resendAt=None if delay is None else time.time() + delay,
                            )
                        a.prompt = prompt
                        a.step += 1
                    else:
                        raise WebError("protocol")
        except asyncio.CancelledError:
            pass
        except TimeoutError:
            self.error = "login_timeout"
        except Exception as exc:
            self.error = user_problem(exc)
            if self.error in ("phone_flood", "flood_wait", "transport_flood"):
                self.flood_until = max(self.flood_until, time.monotonic() + 60)
        finally:
            try:
                await a.pipe.close()
            except Exception:
                self.phase = "unavailable"
                self.error = "worker_not_reaped"
                self.app.download_failed = True
                self.app.is_running = False
                self.stopping = True
                self.wake.set()
            if self.attempt is a:
                self.attempt = None
            if not self.stopping and (
                saved
                or a.committing
                or self.error in ("profile_exists", "profile_in_use")
            ):
                if a.committing and not saved:
                    self.commit_error = self.error
                self._reconnect()
            a.closed.set()

    def configuration(self):
        return {**web_settings.settings(self.app), "restart": self.restart}

    def change(self, body):
        if self.attempt or self.phase in ("checking", "preparing"):
            raise WebError("login_busy", 409)
        if not isinstance(body.get("patch"), dict):
            raise WebError("invalid_settings")
        patch = body["patch"]
        fields = set()

        def effective(keys):
            if self.account and keys & {"appId", "apiHash", "bind"}:
                raise WebError("account_locked", 409)
            fields.update(keys)

        before_login = self.phase in ("setup", "required", "unavailable")
        doc, _, changed = self.app.store.change(
            self.app.config_file,
            body.get("revision"),
            lambda d: web_settings.apply_patch(d, patch, effective=effective),
        )
        if changed:
            if before_login:
                # Credentials and routes must be live before a first login.
                # The server binding and administrator password are restart-only.
                original = {
                    k: getattr(self.app, k)
                    for k in (
                        "web_host",
                        "web_port",
                        "enable_web",
                        "web_login_secret",
                        "web_public_origin",
                        "web_trusted_proxies",
                    )
                }
                self.app.load_config()
                for k, v in original.items():
                    setattr(self.app, k, v)
                self._reconnect()
            if not before_login or fields & {"web", "host", "webPort", "webSecret"}:
                self.restart = True
        return self.configuration()

    async def dispatch(self, operation, owner, data):
        if self.stopping:
            raise WebError("stopping", 503)
        if operation == "logout":
            await self.cancel(owner)
            return {}
        if not self.alive(owner):
            raise WebError("unlock_required", 401)
        if operation == "state":
            return self.snapshot(owner)
        if operation == "login":
            return await self.action(owner, data)
        try:
            if operation == "settings":
                return self.configuration()
            if operation == "save":
                return self.change(data)
        except (Conflict, BlockingIOError):
            raise WebError("config_conflict", 409) from None
        except RecoveryError:
            raise WebError("yaml_recovery_required", 409) from None
        except ConfigError as exc:
            reason = str(exc)
            if not re.fullmatch(r"[a-z_]{1,60}", reason):
                reason = "invalid_settings"
            raise WebError(reason) from None
        if not self.registry:
            raise WebError("not_ready", 409)
        return await self.registry.dispatch(operation, data)
