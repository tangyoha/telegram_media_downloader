"""Exercise the authenticated history endpoint without a real Telegram account."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from module.app import TaskNode
from module.download_results import begin_history
from module.web import create_web_app
from module.web_login import Controller
from module.web_tasks import TaskRegistry
from tests.web_fixture import Client, enqueue


URL = "/api/tasks/history"
CHAT = -1000000001122


class HistoryAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = NS(
            is_running=True,
            skipped_ids=lambda *peers: set(),
            loop=asyncio.get_running_loop(),
            enable_web=True,
            web_host="127.0.0.1",
            web_port=80,
            web_login_secret="fixture-only",
            web_public_origin="",
            web_trusted_proxies=[],
        )
        self.client = Client(root)
        self.addCleanup(self.client.journal.close)
        self.registry = TaskRegistry(app, self.client, enqueue, None)
        self.addAsyncCleanup(self.registry.close)
        self.store = self.registry.ledger
        self.job = self.registry.attach(TaskNode("minios_news"), "config")
        self.hid = self.job.id
        begin_history(
            self.job.node, NS(id=CHAT, title="MiniOS"), "file_size <= 10MB", "channel"
        )
        self.store.record(
            self.hid,
            7,
            "filtered",
            "size",
            "one.zip",
            20_000_000,
            1,
            "file_size <= 10MB",
        )
        self.store.record(self.hid, 8, "filtered", "type", "two.mp3")
        self.store.record(self.hid, 9, "saved", "saved")
        self.store.record(self.hid, 10, "failed", "failed")
        self.store.record(self.hid, 11, "existing", "exists")
        controller = Controller(app)
        controller.ready(self.registry)
        self.server = create_web_app(controller)
        self.http = self.server.test_client()
        self.headers = {
            "Origin": "http://localhost",
            "X-CSRF-Token": self.http.get("/api/session").json["csrf"],
        }
        unlocked = self.http.post(
            "/api/unlock", json={"password": app.web_login_secret}, headers=self.headers
        )
        self.headers["X-CSRF-Token"] = unlocked.json["csrf"]

    async def post(self, action, *, expected=200, **fields):
        if action != "list":
            fields.setdefault("history", self.hid)
        # Flask's synchronous request delegates to the running task loop.
        response = await asyncio.to_thread(
            self.http.post, URL, json={"action": action, **fields}, headers=self.headers
        )
        self.assertEqual(response.status_code, expected, response.json)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return response.json

    async def test_only_authenticated_same_origin_json_posts(self):
        self.assertEqual(self.server.test_client().post(URL, json={}).status_code, 401)
        self.assertEqual(self.http.get(URL).status_code, 405)
        for change in ({"X-CSRF-Token": ""}, {"Origin": "https://example.test"}):
            response = self.http.post(
                URL, headers=self.headers | change, json={"action": "list"}
            )
            self.assertEqual(response.status_code, 403)
        data = await self.post("list")
        self.assertEqual(data["total"], 1)
        task = data["items"][0]
        self.assertEqual(task["history"], self.hid)
        self.assertEqual(
            task["results"], dict(saved=1, filtered=2, existing=1, failed=1)
        )
        self.assertEqual(task["chatId"], CHAT)
        self.assertNotIn("one.zip", str(task))

    async def test_filter_search_and_pagination_validation(self):
        page = await self.post("page", status="filtered", limit=1, offset=1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(page["reasons"], {"size": 1, "type": 1})
        self.assertEqual(page["items"][0], self.store.lookup(self.hid, 7))
        for selector in ({"reason": "type"}, {"query": "#8"}, {"query": "TWO."}):
            result = await self.post("page", status="filtered", **selector)
            self.assertEqual([r["id"] for r in result["items"]], [8])
        for field in (
            {"status": "bogus"},
            {"query": 1},
            {"query": "x" * 513},
            {"limit": 101},
            {"offset": -1},
            {"limit": True},
            {"history": "../other"},
        ):
            result = await self.post(
                "page", expected=400, **({"status": "saved"} | field)
            )
            self.assertEqual(result["error"], "invalid_history")
        await self.post("page", expected=404, history=uuid4().hex, status="saved")

    async def test_message_fetch_only_uses_pinned_source_and_known_rows(self):
        chat = NS(id=CHAT, username="minios_news")
        msg = NS(id=7, chat=chat, empty=False, original_text="synthetic message")
        with patch.object(
            self.client, "get_messages", AsyncMock(return_value=msg)
        ) as read:
            await self.post("message", id=99, expected=404)
            read.assert_not_awaited()
            data = await self.post("message", id=7)
            read.assert_awaited_once_with(CHAT, 7)
            self.assertEqual(
                data, {"text": msg.original_text, "link": "https://t.me/minios_news/7"}
            )
            chat.username = None
            self.assertEqual(
                (await self.post("message", id=7))["link"], "https://t.me/c/1122/7"
            )
            for change in ({"id": 8}, {"empty": True}, {"chat": NS(id=-1004433)}):
                read.return_value = NS(**(vars(msg) | change))
                data = await self.post("message", id=7, expected=404)
                self.assertEqual(data["error"], "message_unavailable")
            self.assertNotIn(
                msg.original_text, str(await self.post("page", status="filtered"))
            )

    async def test_session_and_history_checked_again_after_network_wait(self):
        async def read(chat, mid):
            self.store.clear(self.hid)
            return NS(
                id=mid,
                chat=NS(id=chat),
                empty=False,
                original_text="no longer available",
            )

        self.client.me.id += 1
        try:
            await self.post("list", expected=503)
        finally:
            self.client.me.id -= 1
        with patch.object(self.client, "get_messages", read):
            result = await self.post("message", id=7, expected=404)
            self.assertEqual(result["error"], "history_not_found")

    async def test_unbound_and_login_chats_never_fetch_or_enqueue(self):
        hid = uuid4().hex
        self.store.start(hid, "unknown", "No source", "web", "", "one", chat_id=777000)
        # Simulate the legacy gap between creating a run and binding the source.
        with self.store._access(write=True) as db:
            db.execute("UPDATE download_runs SET chat_id=NULL WHERE history=?", (hid,))
        self.store.record(hid, 7, "filtered", "size")
        with patch.object(self.client, "get_messages", AsyncMock()) as read:
            for chat_id in (None, 777000):
                if chat_id:
                    self.store.start(hid, "unknown", "Telegram", "web", "", "one", chat_id=chat_id)
                await self.post("message", history=hid, id=7, expected=404)
                await self.post(
                    "retry",
                    history=hid,
                    ids=[7],
                    key=uuid4().hex,
                    confirm=True,
                    expected=404,
                )
            read.assert_not_awaited()
            self.assertEqual(list(self.registry.jobs), [self.hid])

    async def test_clear_does_not_stop_active_task_or_remove_others(self):
        result = await self.post("clear", expected=409)
        self.assertEqual(result["error"], "history_active")
        another = uuid4().hex
        self.store.start(another, "other", "Other", "bot", "", "one", chat_id=CHAT)
        self.job.node.web_done = True
        self.assertEqual(await self.post("clear"), {"ok": True})
        self.assertIsNone(self.job.history)
        self.assertIn(self.hid, self.registry.jobs)
        await self.post("page", status="filtered", expected=404)
        data = await self.post("list")
        self.assertEqual([task["history"] for task in data["items"]], [another])

    async def test_retry_validates_whole_set_before_creating_then_replays_once(self):
        req = {"confirm": True, "key": uuid4().hex, "ids": [7, 10]}
        for change in (
            {"confirm": False},
            {"confirm": 1},
            {"key": ""},
            {"ids": []},
            {"ids": [7, 7]},
            {"ids": [7, True]},
            {"ids": [7, 9]},
            {"ids": [7, 11]},
            {"ids": list(range(1, 22))},
        ):
            await self.post("retry", expected=400, **(req | change))
        await self.post("retry", expected=404, **(req | {"ids": [7, 123]}))
        self.assertEqual(list(self.registry.jobs), [self.hid])
        result = await self.post("retry", **req)
        self.assertEqual(result["failed"], [])
        self.assertEqual(len(result["ids"]), 2)
        for jid, mid in zip(result["ids"], req["ids"]):
            job = self.registry.jobs[jid]
            await job.runner
            self.assertEqual(job.request["peer"], CHAT)
            self.assertEqual(job.request["msg"], mid)
            self.assertFalse(job.request.get("filter"))
        self.assertEqual(await self.post("retry", **req), result)
        self.assertEqual(len(self.registry.jobs), 3)
        self.assertEqual(self.store.lookup(self.hid, 7)["status"], "filtered")

    async def test_partial_queue_admission_can_resume_without_duplicate_downloads(self):
        req = {"confirm": True, "key": uuid4().hex, "ids": [7, 10]}
        with patch("module.web_tasks.MAX_WEB_TASKS", 1):
            first = await self.post("retry", **req)
            self.assertEqual(first["failed"], [10])
            self.assertEqual(len(first["ids"]), 1)
        again = await self.post("retry", **req)
        self.assertEqual(again["failed"], [])
        self.assertEqual(again["ids"][0], first["ids"][0])
        self.assertEqual(len(self.registry.jobs), 3)
