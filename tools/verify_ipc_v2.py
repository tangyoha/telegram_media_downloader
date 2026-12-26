"""Opt-in network acceptance for an already authorized account. No live writes."""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from loguru import logger
from ruamel.yaml import YAML

PROJECT = Path(__file__).resolve().parents[1]
SAMPLES = {
    457: (
        "photo",
        173089,
        "2248af8123019194c796ea97122903ac55dda91d2c32d01135b5a086a3bbacb2",
    ),
    459: (
        "video",
        5697716,
        "59fc15a81023d16a617b715389e1a6099977b90b82b94d98561f6e013c8c55a1",
    ),
    529: (
        "document",
        81653599,
        "402d44cdf7b73bc93fde403e11b43e0b469e290ae168055067eb8a7c1629b394",
    ),
}


class Failed(Exception):
    """Only labels defined by this script may be included in the report."""


def require(ok, label):
    if not ok:
        raise Failed(label)


def blocked(*args, **kwargs):
    raise Failed("unexpected_login_or_write")


def check_bot(token, port):
    import requests

    require(re.fullmatch(r"[0-9]+:[0-9A-Za-z_-]+", token), "invalid_bot_settings")
    with requests.Session() as session:
        session.trust_env = False
        session.proxies = {"https": f"http://127.0.0.1:{port}"}

        def query(method, **args):
            require(method in ("getMe", "getChat"), "unexpected_bot_method")
            response = session.get(
                "https://api.telegram.org/bot" + token + "/" + method,
                params=args,
                timeout=(10, 25),
                allow_redirects=False,
            )
            require(response.status_code == 200, "bot_http")
            data = response.json()
            require(data["ok"], "bot_query")
            return data["result"]

        me = query("getMe")
        chat = query("getChat", chat_id="@telegram")
        require(me["is_bot"] and str(me["id"]) == token.partition(":")[0], "bot_id")
        require(chat["type"] == "channel", "public_channel")
        return me["id"], chat["id"]


def verify_file(message, repeat):
    media, size, expected = SAMPLES[message.id]
    result = message.receipt
    require(message.media_info.kind == media and result is not None, "download")
    require(
        result.skipped == repeat and result.path.stat().st_size == size, "size_or_skip"
    )
    digest = hashlib.sha256()
    with result.path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    require(digest.hexdigest() == result.sha256 == expected, "digest")
    return dict(bytes=size, sha256=expected)


async def check_forum(c, name, chat):
    """Keep public history transient. Report counts, never names or content."""
    from module.app import TaskNode
    from module.topic_scope import in_source, resolve_topic
    from utils.format import extract_info_from_link

    async def topic(path, *, destination=False):
        link = extract_info_from_link("https://t.me/" + name + path)
        require(link.group_id == name, "topic_link")
        return await resolve_topic(c, chat, link, destination=destination)

    require(await topic("") is None, "whole_forum")
    require(await topic("/1") == 1, "general")
    require(await topic("/1", destination=True) is None, "general_destination")
    rows = [
        row async for row in c.history(chat.id, ascending=False, limit=60)
        if not row.service
    ]
    examples = {}
    for row in rows:
        require(row.chat.is_forum and row.message_thread_id, "forum_metadata")
        examples.setdefault(row.message_thread_id, row)
    others = [t for t in examples if t > 1][:4]
    if not others:
        return None
    roots = await c.get_messages(chat.id, others)
    for root in roots:
        if not root.topic_created:
            continue
        tid = root.id
        require(root.service and tid in others, "topic_creation")
        mid = examples[tid].id
        require(tid != mid, "ordinary_message")
        for path in (f"/{tid}", f"/{mid}", f"/{tid}/{mid}", f"/{mid}?thread={tid}"):
            require(await topic(path) == tid, "inconsistent_topic")
        node = TaskNode(chat.id)
        node.source_topic_id = tid
        chosen = [row for row in rows if in_source(node, row)]
        require(
            examples[tid] in chosen
            and all((row in chosen) == (row.message_thread_id == tid) for row in rows),
            "topic_leak",
        )
        if 1 in examples:
            require(await topic(f"/{examples[1].id}") == 1, "general_message")
        return dict(
            whole_forum=True, general=True, general_message=1 in examples,
            topic_created=True, ordinary=True, path_and_query=True,
            topics_seen=len(examples), rows=len(rows), selected=len(chosen),
            excluded=len(rows) - len(chosen),
        )
    return None


async def run_topic_reads(md, names, report):
    from module.topic_scope import resolve_topic
    from tmd_grammers import UserError
    from utils.format import extract_info_from_link

    c = md.create_user_client()
    try:
        await c.start()
        worker = c.engine.pid
        channel = await c.get_chat("telegram")
        link = extract_info_from_link("https://t.me/telegram/459")
        require(
            not channel.is_forum and await resolve_topic(c, channel, link) is None,
            "channel_scope",
        )
        message = await c.get_messages(channel.id, link.post_id)
        require(message and not message.topic_created, "channel_message")
        report["channel"] = True
        for name in names:
            try:
                chat = await c.get_chat(name)
                if not chat.is_forum:
                    continue
                sample = await check_forum(c, name, chat)
            except UserError as exc:
                if str(exc) in ("channel_private", "peer_not_resolved"):
                    continue
                raise
            if sample:
                report["forum"] = sample
                break
        require("forum" in report, "no_readable_forum_root")
        state = await c.engine.status(restart=False)
        require(
            worker and worker == c.engine.pid and state["active_downloads"] == 0
            and state["file_requests"] == 0 and state["flood_waits"] == 0,
            "unexpected_activity",
        )
        report.update(
            engine_version=state["engine_version"], shared_worker=True,
            file_requests=state["file_requests"], flood_waits=state["flood_waits"],
        )
    finally:
        await c.stop()


async def run_reads(md, bot, report, resume):
    from module.app import TaskNode

    app = md.app
    c = md.create_user_client()

    async def transfer(message, node=None):
        await md.download_media(
            c,
            message,
            app.media_types,
            app.file_formats,
            node or TaskNode(message.chat.id),
        )

    from module.engine_contract import matches_engine

    async def snapshot():
        s = await c.engine.status(restart=False)
        require(
            matches_engine(s, "priority")
            and s.get("active_downloads") == 0
            and s.get("in_flight_bytes") == 0
            and s.get("flood_waits") == 0
            and s.get("data_errors") == 0,
            "engine_status",
        )
        return {k: s[k] for k in (
            "engine", "engine_version", "network_part_size", "file_requests",
            "links", "media_keys_bound", "media_connections", "normal_connections",
            "part_retries", "session_replays", "socket_reconnects", "flood_waits",
            "active_downloads", "in_flight_bytes", "verified_bytes",
        )}

    try:
        await c.start()
        owner = (await c.get_me()).id
        worker = c.engine.pid
        chat = (await c.get_chat("telegram")).id
        require(owner > 0 and worker and await c.engine.ping(), "user_start")
        report["startup"] = await snapshot()
        if bot:
            require(owner != bot[0] and chat == bot[1], "bot_user_isolation")
            report["bot_get_me_and_get_chat"] = True
        require(isinstance((await c.permissions(chat))["text"], bool), "permissions")
        rows = [m.id async for m in c.history(chat, cursor=454, end=485)]
        batch = await c.get_messages(chat, list(range(454, 486)))
        require(
            rows and rows == sorted(set(rows)) == [m.id for m in batch], "sparse_range"
        )
        report["history_rows"] = len(rows)
        album = await c.get_media_group("contest", 414)
        ids = [m.id for m in album]
        require(414 in ids and ids == sorted(set(ids)) and len(ids) > 1, "album")
        report["album_members"] = len(ids)
        for mid in (457, 459):
            m = await c.get_messages(chat, mid)
            before = await snapshot()
            await transfer(m)
            result = verify_file(m, False)
            after = await snapshot()
            require(
                after["verified_bytes"] - before["verified_bytes"] == result["bytes"]
                and after["file_requests"] > before["file_requests"],
                "wrong_download_path",
            )
            report[SAMPLES[mid][0]] = dict(result, engine_after=after)
        require(worker == c.engine.pid, "worker_replaced")
        report["shared_worker"] = True

        async def parallel_copy(message):
            media = message.media_info
            message.receipt = await c.engine.download(
                message.chat.id, message.id, media.media_id, media.file_size,
                c.engine.root / f"parallel-{message.id}.bin",
            )
            return verify_file(message, False)

        pair = await c.get_messages(chat, [457, 459])
        require([m.id for m in pair] == [457, 459], "parallel_metadata")
        initial = await snapshot()
        tasks = [asyncio.create_task(parallel_copy(m)) for m in pair]
        peak = 0
        try:
            while not all(t.done() for t in tasks):
                await asyncio.wait(tasks, timeout=0.05)
                counts = await c.engine.status(restart=False)
                peak = max(peak, counts["active_downloads"])
            results = await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        final = await snapshot()
        require(
            c.engine.pid == worker
            and final["verified_bytes"] - initial["verified_bytes"] == sum(r["bytes"] for r in results),
            "parallel_receipts",
        )
        report["parallel"] = dict(peak=peak, matched=len(results), engine_after=final)

        if resume:
            peer = (await c.get_chat("TAndroidAPK")).id
            m = await c.get_messages(peer, 529)
            require(
                m and m.media_info.file_size == SAMPLES[529][1], "document_metadata"
            )
            node = TaskNode(peer)

            def stop(current, total, *_):
                if 0 < current < total:
                    node.stop_transmission()

            with patch("module.user_client.record_download_progress", new=stop):
                await transfer(m, node)
            require(
                node.is_stop_transmission and not m.receipt, "cancel_before_publication"
            )
            require(
                not any(
                    p.stat().st_size == SAMPLES[529][1]
                    for p in Path(app.save_path).rglob("*.apk")
                ),
                "partial_final_file",
            )
            report["cancelled"] = await snapshot()
        await c.stop()
        await c.start()
        require((await c.get_me()).id == owner, "account_changed")
        report["same_user_after_restart"] = True
        messages = await c.get_messages(chat, [459, 457, 459])
        require([m.id for m in messages] == [459, 457, 459], "numeric_peer")
        before = await snapshot()
        await transfer(messages[0])
        verify_file(messages[0], True)
        require((await snapshot())["file_requests"] == before["file_requests"], "skip_refetched")
        report["verified_skip_after_restart"] = True

        if resume:
            m = await c.get_messages(peer, 529)
            task = asyncio.create_task(transfer(m))
            try:
                await asyncio.sleep(0.2)
                concurrent = not task.done()
                copy, alive = await asyncio.gather(
                    c.get_messages(peer, 529), c.engine.ping()
                )
                require(copy.id == 529 and alive, "control")
                await task
                report["document"] = verify_file(m, False)
                report["resumed"] = await snapshot()
                report["reused_bytes_after_restart"] = m.receipt.reused_bytes
                require(m.receipt.reused_bytes > 0, "no_checkpoint")
                report["query_during_download"] = concurrent
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    finally:
        await c.stop()


def verify(args, settings):
    # Import after entering the sandbox. The application resolves defaults from cwd.
    sys.path.insert(0, str(PROJECT))
    import media_downloader as md
    from tmd_grammers import UserClient
    from tmd_grammers.client import _EXECUTABLE

    from module.engine_contract import ENGINE_VERSION
    require(version("tmd-grammers") == ENGINE_VERSION, "wheel_version")
    report = {"worker_sha256": hashlib.sha256(_EXECUTABLE.read_bytes()).hexdigest()}
    proxy = dict(scheme="socks5", hostname="127.0.0.1", port=args.proxy_port)
    config = dict(
        telegram_backend="rust_ipc",
        proxy=proxy,
        media_types=["photo", "document", "video"],
        file_formats=dict(video=["all"], document=["all"], audio=["all"]),
        chat=[dict(chat_id="telegram", last_read_message_id=459, end_message_id=459)],
        hide_file_name=True,
        file_path_prefix=["chat_title"],
    )
    # Copy no production paths, tasks, tokens or secrets to the temporary YAML.
    YAML().dump(config, Path("config.yaml"))
    app = md.app
    try:
        app.load_config()
        app.api_id = settings.get("api_id")
        app.telegram_user_id = settings.get("telegram_user_id")
        app.pre_run()
        bot = (
            check_bot(str(settings.get("bot_token", "")).strip(), args.proxy_port)
            if args.bot_reads
            else None
        )
        with patch.object(md.pyrogram.Client, "__init__", new=blocked), patch.object(
            md, "start_download_bot", new=blocked
        ), patch.object(md, "init_web"), patch.object(
            UserClient, "deliver", new=blocked
        ), patch(
            "tmd_grammers.login.login", new=blocked
        ):
            if args.forum:
                with patch.object(UserClient, "download", new=blocked):
                    app.loop.run_until_complete(
                        asyncio.wait_for(run_topic_reads(md, args.forum, report), 90)
                    )
                return report
            app.loop.run_until_complete(
                asyncio.wait_for(run_reads(md, bot, report, args.resume), 480)
            )
            require(md.main(), "configuration_run")
        with closing(sqlite3.connect("sessions/user-v2.db")) as db:
            following = db.execute("SELECT next FROM scan_progress").fetchall()
            unfinished = db.execute("SELECT mid FROM scan_pending").fetchall()
        require(following == [(460,)] and not unfinished, "cursor_or_retry")
        require(not list(Path("sessions").glob("*.session*")), "python_session_created")
        report["next_cursor"] = 460
        report["python_user_sessions"] = 0
        return report
    finally:
        app.loop.close()
        app.executor.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, help="Read optional identity pins and Bot token only"
    )
    parser.add_argument(
        "--proxy-port",
        type=int,
        required=True,
        help="Local SOCKS5 port, mixed HTTP/SOCKS for --bot-reads",
    )
    parser.add_argument(
        "--bot-reads",
        action="store_true",
        help="Also check getMe and getChat, requires --config",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Cancel, restart and verify an extra 81,653,599 byte public document",
    )
    parser.add_argument(
        "--workdir", type=Path, help="Parent for a new temporary directory"
    )
    parser.add_argument(
        "--forum", action="append", metavar="NAME",
        help="Only read topics from a public forum. Up to five names in order.",
    )
    args = parser.parse_args()
    if args.forum and (
        args.bot_reads or args.resume or len(args.forum) > 5
        or any(not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,31}", n) for n in args.forum)
        or any(n.lower() in ("me", "self") for n in args.forum)
    ):
        parser.error("Use public forum usernames and omit --bot-reads and --resume")
    if not 0 < args.proxy_port <= 65535 or (args.bot_reads and not args.config):
        parser.error("Pass a valid proxy port, and --config for --bot-reads")
    original = Path.cwd()
    logging.disable(logging.CRITICAL)
    logger.remove()
    try:
        settings = (
            YAML(typ="safe").load(args.config.read_text(encoding="utf-8-sig"))
            if args.config
            else {}
        )
        with tempfile.TemporaryDirectory(prefix="tmd-verify-", dir=args.workdir) as tmp:
            os.chdir(tmp)
            try:
                result = verify(args, settings)
            finally:
                os.chdir(original)
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        # Library exceptions may include a full Bot API URL or Telegram data.
        print(
            json.dumps(
                {"failed": str(exc) if isinstance(exc, Failed) else type(exc).__name__}
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
