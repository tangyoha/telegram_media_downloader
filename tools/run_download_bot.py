"""Start one owner-only IPC v2 Bot without running legacy jobs or sending startup messages."""

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys
import time

from loguru import logger
from ruamel.yaml import YAML

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
from module.engine_contract import ENGINE_VERSION, matches_engine  # noqa: E402

STATUS = Path("bot-status.json")
STOP = Path("stop.request")
MAX_AGE = 16
COUNTERS = (
    "slots",
    "workers",
    "part_size",
    "network_part_size",
    "connections",
    "active_downloads",
    "links",
    "rps",
    "window_bytes",
    "in_flight_bytes",
    "tail_requeues",
    "stall_requeues",
    "connect_errors",
    "primary_fallbacks",
    "slow_replies",
    "auth_errors",
    "protocol_errors",
    "peak_in_flight_bytes",
    "file_requests",
    "file_frames",
    "peak_grants_1s",
    "peak_frames_1s",
    "peak_dc_slots",
    "peak_in_flight",
    "part_retries",
    "job_retries",
    "part_timeouts",
    "disconnects",
    "active_sessions",
    "connect_timeouts",
    "receive_timeouts",
    "socket_reconnects",
    "session_replays",
    "session_rehomes",
    "idle_closes",
    "media_keys_bound",
    "media_connections",
    "normal_connections",
    "cdn_connections",
    "data_errors",
    "pressure_cuts",
    "flood_waits",
    "wait_ms",
    "cooldown_ms",
    "cleanup_pending",
)


def process_stamp(pid):
    """Process creation time plus a liveness check, including after PID reuse."""
    if os.name != "nt" or type(pid) is not int or not 0 < pid < 2**32:
        return None
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.GetProcessTimes.argtypes = (w.HANDLE,) + (c.POINTER(w.FILETIME),) * 4
    kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    handle = kernel.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
    if not handle:
        return None
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(c.byref(t) for t in times)):
            return None
        if kernel.WaitForSingleObject(handle, 0) != 0x102:  # WAIT_TIMEOUT
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def counters(raw):
    values = {k: raw[k] for k in COUNTERS if type(raw.get(k)) is int and raw[k] >= 0}
    if raw.get("engine") == "desktop-download":
        values["engine"] = raw["engine"]
    if raw.get("engine_version") == ENGINE_VERSION:
        values["engine_version"] = raw["engine_version"]
    return values


def health(directory):
    """Only emit a small allowlist, even if an old status file contains more."""
    try:
        path = directory / STATUS
        if path.stat().st_size > 16384:
            return {"state": "invalid"}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "unavailable"}
    if not isinstance(data, dict) or type(data.get("updated")) is not int:
        return {"state": "invalid"}
    age = int(time.time()) - data["updated"]
    if age < 0 or age > MAX_AGE:
        return {"state": "stale", "age_s": age}
    if data.get("state") != "ready" or data.get("owner_only") is not True:
        return {"state": "not_ready"}
    for key in ("pid", "worker"):
        stamp = process_stamp(data.get(key))
        if stamp is None or data.get(key + "_start") != stamp:
            return {"state": "process_changed"}
    if not matches_engine(data, data.get("schedule")):
        return {"state": "invalid"}
    if type(data.get("active_downloads")) is not int or data["active_downloads"] < 0:
        return {"state": "invalid"}
    return dict(
        state="ready",
        age_s=age,
        owner_only=True,
        schedule=data["schedule"],
        **counters(data),
    )


async def heartbeat(engine):
    # A successful IPC response is required on every heartbeat. The SDK has
    # its own 10 s control timeout. Allow a cold restart to finish separately.
    try:
        raw = await asyncio.wait_for(engine.status(restart=False), 11)
        pid = engine.pid
        stamp = process_stamp(pid)
        if (
            not stamp
            or not matches_engine(raw, engine.schedule)
            or type(raw.get("active_downloads")) is not int
            or raw["active_downloads"] < 0
        ):
            return None
        return dict(
            worker=pid, worker_start=stamp, schedule=engine.schedule, **counters(raw)
        )
    except Exception as exc:
        if not transient(exc, engine):
            raise
        return None


def transient(exc, engine=None):
    # A read failure can recover. Account and protocol errors must surface.
    return isinstance(exc, (OSError, asyncio.TimeoutError)) or (
        type(exc).__module__.startswith("tmd_grammers.")
        and (
            type(exc).__name__ == "PipeLost"
            or (
                str(exc) in {"flood_wait", "transport_flood"}
                and getattr(engine, "cooldown_seconds", 0) > 0
            )
            or str(exc) in {
                "network", "rpc_timeout", "sender_dropped", "dc_timeout",
                "login_timeout", "startup_timeout", "restart_budget", "timeout",
            }
        )
    )


class EngineMismatch(RuntimeError):
    """A recovered process is running an incompatible engine."""


async def restart_worker(engine):
    await engine.start()
    if not matches_engine(await engine.status(restart=False), engine.schedule):
        raise EngineMismatch()


def finish_restart(task, engine=None):
    if not task.cancelled():
        exc = task.exception()
        if exc is not None and not transient(exc, engine):
            raise exc


def status(state, **values):
    data = dict(state=state, pid=os.getpid(), updated=int(time.time()), **values)
    tmp = STATUS.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, STATUS)
                return
            except PermissionError:
                # A concurrent Windows reader briefly held the old heartbeat.
                if attempt < 3:
                    time.sleep(0.02)
    except OSError:
        # Health becomes stale on a persistent disk problem. Neither startup
        # nor an active transfer should depend on the status file.
        return


def configure(app, source, output, port, schedule=None):
    # The original account configuration remains read-only. Never copy credentials
    # or inherit upload targets, other operators, configured jobs or Web settings.
    if source.resolve() == Path(app.config_file).resolve() or not 0 < port <= 65535:
        raise ValueError("invalid_runtime_settings")
    fields = YAML(typ="safe").load(source.read_text(encoding="utf-8-sig"))
    if not isinstance(fields, dict):
        raise ValueError("invalid_bot_settings")
    api_id = str(fields.get("api_id", ""))
    if not re.fullmatch(r"[0-9]{1,10}", api_id) or not 0 < int(api_id) < 2**31:
        raise ValueError("invalid_api_id")
    if not isinstance(fields.get("api_hash"), str) or not fields["api_hash"].strip():
        raise ValueError("invalid_api_hash")
    for key in ("max_concurrent_transmissions", "max_download_task"):
        if key in fields and (type(fields[key]) is not int or fields[key] < 1):
            raise ValueError("invalid_runtime_settings")
    expected = fields.get("telegram_user_id")
    if expected is not None and (
        type(expected) is not int or not 0 < expected < 2**63
    ):
        raise ValueError("invalid_user_id")
    if "download_engine" in fields or fields.get("telegram_backend","rust_ipc")!="rust_ipc":
        raise ValueError("legacy_user_config")
    schedule = schedule or fields.get("telegram_schedule") or "priority"
    app.config = dict(
        telegram_backend="rust_ipc",
        telegram_schedule=schedule,
        proxy=dict(scheme="socks5", hostname="127.0.0.1", port=port),
        media_types=["photo", "video", "document", "audio", "voice", "video_note"],
        file_formats=dict(video=["all"], document=["all"], audio=["all"]),
        file_path_prefix=["chat_title", "media_datetime"],
        language="ZH",
        hide_file_name=True,
        save_path=str(output),
        max_download_task=min(3, fields.get("max_download_task", 3)),
        start_timeout=90,
    )
    if "max_concurrent_transmissions" in fields:
        app.config["max_concurrent_transmissions"] = min(
            8, fields["max_concurrent_transmissions"]
        )
    app.assign_config(app.config)
    app.api_id = int(fields["api_id"])
    app.api_hash = str(fields["api_hash"]).strip()
    app.bot_token = str(fields["bot_token"]).strip()
    app.telegram_user_id = expected
    if not re.fullmatch(r"[0-9]+:[0-9A-Za-z_-]+", app.bot_token):
        raise ValueError("invalid_bot_settings")
    app.temp_save_path = str(output.parent / "temp")


def keep_replies(current):
    """Restart a failed UI task independently of the active download workers."""
    task = current.reply_task
    if task is not None and not task.done():
        return
    if task is not None and not task.cancelled():
        task.exception()
    if current.is_running:
        current.reply_task = asyncio.create_task(current.update_reply_message())


async def serve(md, bot):
    app = md.app
    client = md.create_user_client()
    workers = []
    restart = None
    retry_at = 0
    try:
        status("user_starting")
        # A saved Telegram cooldown can outlast a normal startup by hours.
        restart = asyncio.create_task(md.start_server(client))
        while not restart.done():
            done, _ = await asyncio.wait((restart,), timeout=1)
            if not done and STOP.exists():
                return
        await restart
        restart = None
        status("bot_starting", worker=client.engine.pid)
        await asyncio.wait_for(
            md.start_download_bot(
                app, client, md.add_download_task, md.download_chat_task
            ),
            timeout=120,
        )
        current = bot._bot
        name = current.bot_info.username or ""
        if (
            not re.fullmatch("[A-Za-z0-9_]{3,32}", name)
            or current.admin_id != client.me.id
        ):
            raise RuntimeError("unexpected_bot_identity")
        workers.extend(
            asyncio.create_task(md.worker(client)) for _ in range(app.max_download_task)
        )
        await asyncio.sleep(0.2)
        started = process_stamp(os.getpid())
        if not started:
            raise RuntimeError("process_unavailable")
        while app.is_running and not STOP.exists():
            if any(t.done() for t in workers) or not current.is_running:
                raise RuntimeError("worker_stopped")
            keep_replies(current)
            if current.allowed_user_ids != [client.me.id]:
                raise RuntimeError("unexpected_bot_permissions")
            # A cold restart can take longer than the heartbeat. Keep serving
            # stop requests while the SDK restores the existing authorization.
            if restart is not None and restart.done():
                finish_restart(restart, client.engine)
                restart = None
                retry_at = time.monotonic() + 30
            snapshot = await heartbeat(client.engine)
            if (
                not client.engine.pid
                and not getattr(client.engine, "cooldown_seconds", 0)
                and restart is None
                and time.monotonic() >= retry_at
            ):
                restart = asyncio.create_task(restart_worker(client.engine))
            state = "ready" if current.bot.is_connected else "disconnected"
            status(
                state if snapshot else "worker_unavailable",
                bot=name,
                pid_start=started,
                owner_only=True,
                completed=current.completed_commands,
                failed=current.failed_commands,
                active=len(current.task_node),
                handlers=len(current.producers),
                queued=md.queue.qsize(),
                **(snapshot or {}),
            )
            await asyncio.sleep(2)
    finally:
        app.is_running = False
        if restart is not None:
            restart.cancel()
            await asyncio.gather(restart, return_exceptions=True)
        await md._shutdown(client, [], workers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--schedule", choices=("priority", "single"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--proxy-port", type=int)
    args = parser.parse_args()
    if args.status:
        result = health(args.workdir)
        print(json.dumps(result))
        return 0 if result["state"] == "ready" else 1
    if None in (args.config, args.output, args.proxy_port):
        parser.error("--config, --output and --proxy-port are required to serve")
    import msvcrt

    source = args.config.resolve(strict=True)
    output = args.output.resolve()
    args.workdir.mkdir(parents=True, exist_ok=True)
    os.chdir(args.workdir)
    logging.disable(logging.CRITICAL)
    logger.remove()
    with Path("bot.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return 2
        STOP.unlink(missing_ok=True)
        status("starting")
        try:
            import media_downloader as md
            import module.bot as bot

            bot._bot = bot.DownloadBot(downloads_only=True)
            configure(md.app, source, output, args.proxy_port, args.schedule)
            md.app.pre_run()
            logger.remove()
            serving = md.app.loop.create_task(serve(md, bot))
            try:
                md.app.loop.run_until_complete(serving)
            except KeyboardInterrupt:
                serving.cancel()
                md.app.loop.run_until_complete(
                    asyncio.gather(serving, return_exceptions=True)
                )
            finally:
                md.app.loop.close()
                md.app.executor.shutdown()
        except Exception as exc:
            error = type(exc).__name__
            if type(exc).__module__.startswith("tmd_grammers.") and re.fullmatch(
                "[a-z_]{1,60}", str(exc)
            ):
                error = str(exc)
            status("failed", error=error)
            return 1
        status("stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
