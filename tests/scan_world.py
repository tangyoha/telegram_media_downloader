"""One simulated channel for every kind of task.

The SDK paging, delivery and journal are real. Only the RPC answers are simulated.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import media_downloader as md
from tmd_grammers import Journal, UserClient, UserError

from module import bot
from module.app import TaskNode, TaskType
from module.pipeline import RoundOver, Scan
from module.user_delivery import forward_range
from module.web_listeners import WebListeners
from tests.test_user_ipc import DST, OWNER, SRC, Engine, IpcFixture, row, settings


class Killed(BaseException):
    """The process ends here. Nothing after this point runs."""


def photo(mid: int, text: str = "", group: str | None = "100", **extra) -> dict:
    return row(mid, "photo", text=text, **({"group_id": group} if group else {}), **extra)


def single(mid: int, text: str = "", **extra) -> dict:
    return photo(mid, text, None, **extra)


class World:
    """What Telegram answers, and what reached the target or the disk."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.read: list[int] = []
        # Overrides of one kind of read. None means: answer from rows.
        self.album: Callable[[int], object] | None = None
        self.by_id: list[dict] | None = None
        self.sent: list[list[int]] = []
        self.modes: list[str] = []
        self.downloads: list[int] = []
        self.targets: set[int] = set()
        # The worker retains status across a client restart, never the send body.
        self.tickets: dict[str, dict] = {}
        self.status_error: Exception | None = None
        self.prepared: Callable[[list[int]], None] = lambda ids: None
        self.receipt: Callable[[list[int]], list[int | None]] = lambda ids: [5000 + mid for mid in ids]
        self.recorded: Callable[[list[int]], None] = lambda ids: None
        self.pages = self.fail_page = 0
        # Called with the IDs of a send, before and after Telegram accepts it.
        # A task without a target calls them for each file instead.
        self.files = False
        self.before: Callable[[list[int]], None] = lambda ids: None
        self.after: Callable[[list[int]], None] = lambda ids: None

    def hide(self, *ids: int) -> None:
        self.hidden = [m for m in self.rows if m["id"] in ids]
        self.rows = [m for m in self.rows if m["id"] not in ids]

    def show(self) -> None:
        self.rows = sorted(self.rows + self.hidden, key=lambda m: m["id"])
        self.hidden = []


class PagedEngine(Engine):
    world: World
    history = UserClient.history
    real_deliver = UserClient.deliver
    recover_tickets = UserClient.recover_tickets

    def __init__(self, root, **options) -> None:
        super().__init__(root, **options)
        self.identity = {"id": str(OWNER)}
        self._connection = SimpleNamespace(binding=self.binding, epoch=secrets.token_hex(16), publish_serial=0)
        self._closed = asyncio.Event()
        self._writes = asyncio.Lock()
        self._pipe = asyncio.Lock()
        self._jobs: dict[str, dict] = {}
        self.album = AsyncMock(side_effect=self.read_album)
        self.messages = AsyncMock(side_effect=self.read_ids)
        self.permissions = AsyncMock(return_value=dict(present=True, post=True))
        self.deliver = self.real_deliver

    async def _get(self) -> SimpleNamespace:
        return self._connection

    async def _query(self, method: str, *, peer: int, page: dict) -> dict:
        world = self.world
        world.pages += 1
        if world.fail_page == world.pages:
            raise TimeoutError
        rows = [
            m for m in world.rows
            if m["id"] >= page["cursor"]
            and (not page["end"] or m["id"] <= page["end"])
            and ("topic" not in page or m.get("topic_id") == page["topic"])
        ]
        if not page["ascending"]:
            rows.reverse()
        items = rows[: page["limit"]]
        more = len(rows) > len(items)
        if page["ascending"]:
            world.read += [m["id"] for m in items]
        return dict(items=items, next_cursor=items[-1]["id"] + page["ascending"] if more else None)

    async def read_album(self, chat: int, mid: int) -> list[dict]:
        result = self.world.album(mid) if self.world.album else None
        if isinstance(result, BaseException):
            raise result
        if result is not None:
            return result
        item = next((m for m in self.world.rows if m["id"] == mid), None)
        if not item or not item.get("group_id"):
            raise UserError("no_album")
        return [m for m in self.world.rows if m.get("group_id") == item["group_id"]]

    async def read_ids(self, chat: int, ids: list[int]) -> list[dict | None]:
        rows = self.world.rows if self.world.by_id is None else self.world.by_id
        index = {m["id"]: m for m in rows}
        return [index.get(mid) for mid in ids]

    async def save(self, chat, mid, *args, **kwargs):
        if self.world.files:
            self.world.before([mid])
        self.world.downloads.append(mid)
        result = await super().save(chat, mid, *args, **kwargs)
        if self.world.files:
            self.world.after([mid])
        return result

    async def _call(self, request: dict, *, prepare=None, before_write=None, **kwargs) -> dict | bool | None:
        async with self._pipe:
            if prepare is not None:
                request = prepare(lambda req: req)
                if request is None:
                    return None
            if before_write:
                before_write()
        op, args = request["op"], request["args"]
        ticket = args["ticket"]
        if op == "send_prepare":
            job = self._jobs[ticket] = args["job"]
            # The worker rejects unknown fields.
            fields = {"message_id", "random_id", "media_id", "size", "group_id", "edit_date", "text", "entities", "file"}
            assert all(m.keys() == fields for m in job["members"])
            self.world.tickets[ticket] = dict(
                ticket=ticket, operation_id=job["operation_id"], state="prepared", started=False
            )
            self.world.prepared([m["message_id"] for m in job["members"]])
            return True
        status = self.world.tickets.get(ticket, dict(**args, state="absent", started=False))
        assert status["operation_id"] == args["operation_id"]
        if op == "send_status":
            if self.world.status_error:
                raise self.world.status_error
            return dict(status)
        if op == "send_ack":
            self.world.tickets.pop(ticket, None)
            self._jobs.pop(ticket, None)
            return True
        assert op == "send" and status["state"] == "prepared"
        job = self._jobs.pop(ticket)
        ids = [m["message_id"] for m in job["members"]]
        try:
            self.world.before(ids)
        except UserError as exc:
            status.update(state="error", error=str(exc))
            raise
        status.update(state="armed", started=True)
        self.world.sent.append(ids)
        self.world.modes.append(job["mode"])
        self.world.targets.add(int(job["target"]))
        try:
            self.world.after(ids)
        except UserError as exc:
            status.update(state="error", error=str(exc))
            raise
        result = self.world.receipt(ids)
        status.update(state="result", ids=result)
        self.world.recorded(ids)
        return {"ids": result}


class ScanWorld(IpcFixture):
    """Runs one kind of task. A subclass chooses which."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        cm = patch.object(Scan, "PAUSE", 0)
        cm.start()
        self.addCleanup(cm.stop)
        await self.fresh()

    async def fresh(self) -> None:
        """An empty channel, journal, folder and configuration."""
        self.world = World()

        class Current(PagedEngine):
            world = self.world

        self.factory.side_effect = Current
        sdk = patch("module.user_client._sdk", return_value=(Journal, self.factory, UserError, self.login))
        sdk.start()
        self.addCleanup(sdk.stop)
        await self.connected()

    async def reopen(self) -> None:
        """Close the client and the database, then start again like a new process."""
        await self.client.stop()
        while not md.queue.empty():
            md.queue.get_nowait()
        self.app.is_running, self.app.download_failed = True, False
        await self.connected()


class Route:
    """How one entry point is started, repeated and measured."""

    persistent = True

    def __init__(self, test: ScanWorld, **options) -> None:
        self.test, self.options = test, options

    def got(self) -> list[int]:
        return [mid for ids in self.test.world.sent for mid in ids]

    async def begin(self) -> None:
        raise NotImplementedError

    async def turn(self) -> None:
        raise NotImplementedError

    async def restart(self) -> None:
        await self.test.reopen()


class ConfigRoute(Route):
    async def begin(self) -> None:
        rule = {k: v for k, v in self.options.items() if k in ("download_filter", "skip_message_ids", "limit")}
        self.test.rule(**{"end_message_id": 0, **self.target, **rule})
        self.test.app.update_config()

    target: dict = {}

    async def turn(self) -> None:
        await self.test.run_config()

    async def restart(self) -> None:
        await super().restart()
        self.test.app.load_config()


class DownloadRoute(ConfigRoute):
    async def begin(self) -> None:
        self.test.world.files = True
        await super().begin()

    def got(self) -> list[int]:
        return self.test.world.downloads


class UploadRoute(ConfigRoute):
    target = {"upload_telegram_chat_id": DST}


class WebListenRoute(Route):
    def give_up(self) -> None:
        if ids := self.options.get("skip_message_ids"):
            self.test.app.assign_config(settings(chat=[dict(chat_id=SRC, skip_message_ids=ids)]))

    async def begin(self) -> None:
        node = self.node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST, task_type=TaskType.ListenForward)
        node.source_id, node.upload_user = SRC, self.test.client
        node.listener_mode = self.options.get("listener_mode", "copy")
        self.stores = WebListeners(self.test.client)
        self.stores.register(node, 7)

    async def turn(self) -> None:
        self.give_up()
        try:
            await self.poll()
        except (RoundOver, OSError):
            pass  # The monitor reports it and polls again.

    async def poll(self) -> None:
        await self.stores.poll(self.node, self.test.app)

    async def restart(self) -> None:
        await super().restart()
        self.stores = WebListeners(self.test.client)
        self.node, = self.stores.restore()


class BotListenRoute(WebListenRoute):
    async def begin(self) -> None:
        self.owner = self.test.attach_bot()
        command = "/listen_forward https://t.me/source https://t.me/target"
        rows, self.test.world.rows = self.test.world.rows, [single(7)]
        with patch.object(self.owner, "monitor"), patch("module.bot.report_bot_status", AsyncMock()):
            await bot.set_listen_forward_msg(
                self.test.bot, self.test.command(f"{command} {self.options.get('download_filter', '')}".strip())
            )
        self.test.world.rows = rows
        self.node, = self.owner.listen_forward_chat.values()

    async def poll(self) -> None:
        with patch("module.bot.report_bot_status", AsyncMock()), patch(
            "module.user_delivery.report_bot_status", AsyncMock()
        ):
            await bot.check_new_messages(self.test.client, self.node)

    async def restart(self) -> None:
        await self.test.reopen()
        self.owner = self.test.attach_bot()
        self.node = next(self.owner.listeners.restore(self.owner))


class ManualRoute(Route):
    persistent = False

    async def begin(self) -> None:
        node = self.node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.source_id, node.upload_user = SRC, self.test.client
        node.start_offset_id, node.end_offset_id = 8, 99
        node.download_filter = self.options.get("download_filter", "")
        if ids := self.options.get("skip_message_ids"):
            self.test.app.assign_config(settings(chat=[dict(chat_id=SRC, skip_message_ids=ids)]))

    async def turn(self) -> None:
        source = await self.test.client.get_chat(SRC)
        try:
            await forward_range(self.test.client, self.test.app, self.node, source, "copy")
        except ValueError:
            pass


ROUTES = dict(
    download=DownloadRoute, upload=UploadRoute, web=WebListenRoute, bot=BotListenRoute, manual=ManualRoute
)
