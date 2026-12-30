"""Isolated HTTP fixture for frontend/test.cjs, never imported by the application."""

import asyncio
import json
import socket
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from tmd_grammers import Journal
from module import first_run
from module.app import Application, TaskNode, TaskType
from module.web import WebServer
from module.web_tasks import TaskRegistry
from module.download_stat import DownloadProgress
from module.user_client import LoginRequired, RustUserClient


class Client:
    def __init__(self, root):
        self.me = NS(id=123, title="Test User")
        self.journal = Journal(root / "test.sqlite3")
        self.journal.bind(self.me.id)
        self.signed = False
        self.engine = self
        self.app = NS(telegram_forward_mode="forward")

    async def start(self):
        if not self.signed:
            raise LoginRequired()

    configured_chat = RustUserClient.configured_chat

    async def forum_topics(self, chat, *, ids=None, query="", cursor=None, **kwargs):
        topics = [
            dict(id=topic, title=title)
            for topic, title in [(42, "风光摄影"), (18, "航拍与延时")]
            if (not ids or topic in ids) and query in title
        ]
        if ids or query:
            return dict(topics=topics, next=None)
        if cursor:
            return dict(topics=topics[1:], next=None)
        return dict(topics=topics[:1], next="next-page")

    async def get_chat(self, peer):
        pid = {"minios_news": -1001122, "archive": -1002233, "nature_archive": -1003344}.get(
            str(peer).removeprefix("@").lower(), peer
        )
        pid = int(pid)
        return NS(
            id=pid,
            username=None,
            title={-1001122: "MiniOS News", -1003344: "自然影像馆"}.get(pid, str(pid)),
            is_forum=pid == -1003344,
            is_bot=False,
            has_protected_content=False,
        )

    async def permissions(self, target):
        return {"present": True, "post": True}

    async def get_messages(self, chat, mid):
        if mid == 355 and chat == -1001122:
            # Real message metadata for the filter → results → original flow.
            from module.user_message import UserMessage
            from tests.test_user_ipc import row

            message = row(mid, "audio", chat, text="Fixture audio description")
            message["media"]["name"] = "sample.mp3"
            return UserMessage(message)
        return NS(id=mid, empty=(mid == 404), chat=NS(id=chat, username=None))

    async def history(self, chat, **kwargs):
        if chat == -1003344:
            from module.user_message import UserMessage
            from tests.test_topics import forum_row

            rows = []
            for mid, tid, name in [(301, 42, "山谷晨雾.mp4"), (302, 18, "日落延时.mp4")]:
                dto = forum_row(mid, tid, chat=chat)
                dto["chat"]["title"] = "自然影像馆"
                dto["media"]["name"] = name
                rows.append(UserMessage(dto))
            if observe := kwargs.get("observe"):
                observe(rows, None)
            for message in rows:
                yield message
            return
        if kwargs.get("limit") == 1:
            yield NS(id=123)


async def enqueue(message, node):
    node.total_task = 1
    item = DownloadProgress(
        node.chat_id,
        message.id,
        node.task_id,
        file_name="minios-test.iso",
        total_size=1024**3,
        down_byte=376 * 1024**2,
        status="downloading",
    )
    node.web_job.track(message.id, item)
    return True


class Pipe:
    process = None

    def __init__(self, client):
        self.client = client
        self.events = asyncio.Queue()

    async def open(self, method, **kw):
        self.process = True
        if method == "phone":
            await self.prompt()
        else:
            self.events.put_nowait(
                {
                    "event": "qr",
                    "token": "not-a-real-login",
                    "expires": int(time.time()) + 60,
                }
            )

    async def prompt(self, error=None):
        self.events.put_nowait(
            dict(event="code", error=error, channel="app", length=5, resend=0)
        )

    async def receive(self):
        return await self.events.get()

    async def send(self, data):
        action = data["action"]
        if action == "commit":
            self.client.signed = True
            self.events.put_nowait({"event": "saved"})
        elif action == "code":
            if data["value"] == "00000":
                await self.prompt("wrong_code")
            else:
                self.events.put_nowait({"event": "password"})
        elif action == "resend":
            await self.prompt()
        elif action == "password":
            if data["value"] == "wrong":
                self.events.put_nowait({"event": "password", "error": "wrong_password"})
            else:
                self.events.put_nowait({"event": "authorized"})
        else:
            raise AssertionError("unexpected action")

    async def close(self):
        self.process = None


def setup_server(root: Path) -> WebServer:
    """Serve an independent, disposable Windows first run without opening a browser."""
    root.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with patch.object(first_run, "_local_port", return_value=port):
        first_run.prepare(root, root, {}, desktop=True)
    app = Application(str(root / "config.yaml"), str(root / "data.yaml"), runtime=False)
    app.load_config()
    app.loop = asyncio.get_running_loop()
    grant = first_run.desktop_setup(app, desktop=True)
    grant.ticket = "a" * 43
    server = WebServer(app, setup=grant)
    server.controller.phase = "setup"
    return server


async def run(root):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    path = root / "config.yaml"
    path.write_text(
        "# kept\nenable_web: true\nweb_host: 127.0.0.1\nweb_port: "
        + str(port)
        + "\nweb_login_secret: local-only-secret\n",
        encoding="utf-8",
    )
    app = Application(str(path), str(root / "data.yaml"), runtime=False)
    app.load_config()
    app.loop = asyncio.get_running_loop()
    app.is_running = True
    client = Client(root)
    client.app = app
    service = WebServer(app)
    controller = service.controller
    controller.factory = lambda: Pipe(client)

    async def boot():
        await controller.connect(client)
        if controller.stopping:
            return
        async def scan(client, rule, node, *, source, progress):
            # Use the real producer, naming logic and result ledger, with an
            # isolated fake transfer receipt in place of Telegram and the disk.
            import media_downloader as md
            from module.app import DownloadStatus
            from module.download_results import receipt

            async def worker():
                while True:
                    msg, task_node = await md.queue.get()
                    try:
                        media = msg.media_info
                        msg.download_target, _, _ = await md._get_media_meta(
                            task_node.chat_id, msg, media, media.kind)
                        receipt(app, task_node, msg, DownloadStatus.SuccessDownload)
                    finally:
                        md.queue.task_done()

            md.app = app
            # A scan waits for the receipts of the files it queued.
            async with asyncio.TaskGroup() as group:
                consumer = group.create_task(worker())
                await md.download_chat_task(client, rule, node, source=source, progress=progress)
                consumer.cancel()

        registry = TaskRegistry(app, client, enqueue, scan)
        await registry.start()
        registry.attach(
            TaskNode(
                "release_notes",
                task_type=TaskType.Forward,
                upload_telegram_chat_id=-1002233,
            ),
            "bot",
        )
        registry.attach(TaskNode("channel_archive", start_offset_id=30), "config")
        controller.ready(registry)

    task = asyncio.create_task(boot())
    desktop = setup_server(root / "desktop")
    print(
        json.dumps(dict(
            url="http://127.0.0.1:" + str(port),
            config=str(path),
            desktop=first_run.address(desktop.controller.app, {}).rstrip("/"),
        )),
        flush=True,
    )
    try:
        while True:
            msg = await asyncio.to_thread(sys.stdin.readline)
            if not msg or msg.strip() == "close":
                break
            command = msg.strip()
            if command == "feedback" and controller.registry:
                for n, origin, end in [(1, "web", 1), (2, "web", 2), (3, "web", 4), (4, "config", 4)]:
                    node = TaskNode("resume_check", start_offset_id=n, end_offset_id=end)
                    node.pause(True)
                    node.total_task = int(n != 1)
                    controller.registry.attach(node, origin)
                upload = TaskNode("sent_before", upload_telegram_chat_id=-1002233)
                controller.registry.attach(upload, "config").error = "operation_payload_mismatch"
                held = TaskNode("check_delivery", upload_telegram_chat_id=-1002233)
                controller.registry.attach(held, "config").error = "send_review"
                continue
            attempt = controller.attempt
            if not attempt:
                continue
            if command == "scan":
                attempt.pipe.events.put_nowait({"event": "password"})
            elif command in ("expire", "rotate"):
                attempt.pipe.events.put_nowait(
                    {
                        "event": "qr",
                        "token": (
                            "not-a-real-login"
                            if command == "expire"
                            else "rotated-sample"
                        ),
                        "expires": int(time.time())
                        + (-1 if command == "expire" else 60),
                    }
                )
            elif command == "reap":
                await controller.cancel(attempt.owner)
            elif command in ("qr_expired", "login_timeout"):
                await controller.cancel(attempt.owner)
                controller.error = command
            elif command == "throttle":
                attempt.pipe.events.put_nowait({"event": "flood", "seconds": 2})
    finally:
        await asyncio.to_thread(desktop.close)
        await controller.close()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.to_thread(service.close)
        client.journal.close()
        if not task.cancelled():
            task.result()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as folder,
        patch("module.web_settings.aligo_available", return_value=False),
    ):
        asyncio.run(run(Path(folder)))
