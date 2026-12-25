"""Album decisions use every row Telegram already returned.

The SDK paging, delivery and journal are real. Only the RPC answers are simulated.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import media_downloader as md
from tmd_grammers import Journal, UserClient, UserError
from module import bot
from module.albums import ManualHistory
from module.app import TaskNode
from module.scan_state import Work
from module.user_delivery import batches, forward_batch
from module.user_message import UserMessage
from module.web_listeners import WebListeners
from tests.test_user_ipc import DISC, DST, OWNER, SRC, Engine, IpcFixture, row


def photo(mid, text="", group="100", **extra):
    return row(mid, "photo", group_id=group, text=text, **extra)


def single(mid, text=""):
    return row(mid, "photo", text=text)


class PagedEngine(Engine):
    world = None
    history = UserClient.history

    def __init__(self, root, **options):
        super().__init__(root, **options)
        self.identity = {"id": str(OWNER)}
        self._writes = asyncio.Lock()
        self.album = AsyncMock(side_effect=self.read_album)
        self.messages = AsyncMock(side_effect=self.read_ids)
        self.deliver = self.real_deliver

    async def _get(self):
        return None

    async def _query(self, method, *, peer, page):
        world = self.world
        world.pages += 1
        if world.fail_page == world.pages:
            raise TimeoutError
        rows = [
            m for m in world.rows
            if m["id"] >= page["cursor"] and (not page["end"] or m["id"] <= page["end"])
        ]
        items = rows[: page["limit"]]
        more = len(rows) > len(items)
        return dict(items=items, next_cursor=items[-1]["id"] + 1 if more else None)

    async def read_album(self, chat, mid):
        if self.world.album:
            result = self.world.album(mid)
            if isinstance(result, Exception):
                raise result
            if result is not None:
                return result
        item = next((m for m in self.world.rows if m["id"] == mid), None)
        if not item or not item.get("group_id"):
            raise UserError("no_album")
        return [m for m in self.world.rows if m.get("group_id") == item["group_id"]]

    async def read_ids(self, chat, ids):
        rows = self.world.rows if self.world.by_id is None else self.world.by_id
        index = {m["id"]: m for m in rows}
        return [index.get(mid) for mid in ids]

    async def save(self, chat, mid, *args, **kwargs):
        self.world.downloads.append(mid)
        return await super().save(chat, mid, *args, **kwargs)

    async def _call(self, request, *, before_write=None, **kwargs):
        before_write()
        ids = [m["message_id"] for m in request["args"]["members"]]
        self.world.sent.append(ids)
        if self.world.lose_reply:
            self.world.lose_reply = False
            raise ConnectionError
        return {"ids": [5000 + mid for mid in ids]}

    async def real_deliver(self, *args, **kwargs):
        return await UserClient.deliver(self, *args, **kwargs)


class World:
    def __init__(self):
        self.rows, self.by_id, self.album = [], None, None
        self.sent, self.downloads = [], []
        self.pages = self.fail_page = 0
        self.lose_reply = False


class AlbumEvidence(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.fresh()

    async def fresh(self):
        """Start one scenario with an empty journal, folder and configuration."""
        world = self.world = World()

        class Current(PagedEngine):
            pass

        Current.world = world
        self.factory.side_effect = Current
        sdk = patch("module.user_client._sdk", return_value=(Journal, self.factory, UserError, self.login))
        sdk.start()
        self.addCleanup(sdk.stop)
        await self.connected()

    async def configure(self, **options):
        self.rule(**{"end_message_id": 0, **options})
        self.app.update_config()

    async def run_and_reopen(self):
        """Run once, save, then reopen the client, database and configuration."""
        self.app.is_running = True
        self.app.download_failed = False
        task = asyncio.create_task(md.download_all_chat(self.client))
        while not task.done() or not md.queue.empty():
            try:
                message, node = await asyncio.wait_for(md.queue.get(), 0.01)
            except asyncio.TimeoutError:
                continue
            await md.consume_download(self.client, message, node)
            md.queue.task_done()
        await task
        error = self.app.chat_download_config["source"].node.scan_error
        self.app.update_config()
        await self.client.stop()
        await self.connected()
        self.app.load_config()
        return self.app.chat_download_config["source"], error

    def recorded(self):
        """What the durable record says about every message, whoever owns it."""
        return {
            mid: Work(work) for mid, work in self.client.journal.db.execute(
                "SELECT mid,work FROM scan_members ORDER BY mid"
            )
        }

    def short_once(self):
        """The first album lookup omits all siblings. History stays complete."""
        calls = []

        def album(mid):
            calls.append(mid)
            return [m for m in self.world.rows if m["id"] == mid] if len(calls) == 1 else None

        self.world.album = album

    async def test_short_lookup_cannot_override_the_same_history_page(self):
        for size in (2, 3, 4):
            for position in range(size):
                for wanted in ("allow", ""):
                    for short in (False, True):
                        with self.subTest(size=size, position=position, wanted=wanted, short=short):
                            await self.asyncSetUp()
                            await self.configure(download_filter=f"caption == '{wanted}'")
                            self.world.rows = [
                                photo(8 + i, "allow" if i == position else "") for i in range(size)
                            ]
                            if short:
                                self.short_once()
                            _, first = await self.run_and_reopen()
                            _, second = await self.run_and_reopen()
                            self.assertEqual((first, second), (None, None))
                            expected = [m["id"] for m in self.world.rows] if wanted else []
                            self.assertEqual(self.world.downloads, expected)

    async def test_album_across_a_page_boundary_waits_for_the_next_page(self):
        self.world.rows = [single(i, "x") for i in range(8, 38)] + [
            photo(38), photo(39), photo(40, "allow"), single(41, "allow"),
        ]
        await self.configure(download_filter="caption == 'allow'")
        self.short_once()
        self.world.fail_page = 2
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, self.world.downloads), ("TimeoutError", []))
        self.assertEqual(rule.last_read_message_id, 38)
        await self.run_and_reopen()
        self.assertEqual(self.world.downloads, [38, 39, 40, 41])

    async def test_configured_forward_waits_for_a_member_later_on_the_page(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows = [photo(8), single(9), photo(10), single(11)]
        self.world.album = lambda mid: self.world.rows[:1] if mid == 8 else None
        for _ in range(3):
            rule, error = await self.run_and_reopen()
            self.assertIsNone(error)
            self.assertEqual(rule.ids_to_retry, [])
        self.assertCountEqual(self.world.sent, [[8, 10], [9], [11]])

    async def test_remaining_member_of_a_split_album_is_sent_alone_once(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows = [photo(8), single(9)]
        await self.run_and_reopen()
        self.assertEqual(self.world.sent, [[8], [9]])
        # Member 10 appears later and is owed, while 8 is already confirmed.
        self.world.rows = [photo(8), single(9), photo(10), single(11)]
        for _ in range(3):
            rule, error = await self.run_and_reopen()
            self.assertIsNone(error)
        self.assertEqual(self.world.sent, [[8], [9], [10], [11]])
        self.assertEqual(rule.ids_to_retry, [])

    async def test_pending_member_from_an_older_split_is_recovered(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows = [photo(8), single(9)]
        await self.run_and_reopen()
        # State written by the affected version: 8 sent, 10 owed, next start 11.
        self.rule(upload_telegram_chat_id=DST, last_read_message_id=11, end_message_id=0)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[10], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="100", ids=[10])],
        )]})
        self.app.update_config()
        self.world.rows = [photo(8), single(9), photo(10), single(11)]
        for _ in range(2):
            rule, error = await self.run_and_reopen()
            self.assertIsNone(error)
        self.assertEqual(self.world.sent, [[8], [9], [10], [11]])
        self.assertEqual(rule.ids_to_retry, [])

    async def test_unknown_result_holds_one_album_without_blocking_others(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows = [photo(8), photo(9), single(10)]
        self.world.lose_reply = True
        _, error = await self.run_and_reopen()
        self.assertEqual((error, self.world.sent), ("send_unknown", [[8, 9], [10]]))
        for _ in range(3):
            rule, error = await self.run_and_reopen()
            self.assertEqual(error, "send_unknown")
        self.assertEqual(self.world.sent, [[8, 9], [10]])
        self.assertEqual(rule.ids_to_retry, [])
        # A person confirms the result. Nothing is sent again.
        log = self.client.journal
        key, = [item["operation"] for item in log.unresolved()]
        log.reconcile(key, confirmed=[61, 62])
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[8, 9], [10]])

    async def test_interrupted_scan_remembers_rows_it_already_received(self):
        full = [photo(8, "allow"), photo(10), single(11)]
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                await self.asyncSetUp()
                await self.configure(download_filter="id == 10 && caption == 'allow'")

                def interrupt(mid):
                    if not stopped:
                        return TimeoutError()
                    self.app.chat_download_config["source"].node.stop_transmission()

                self.world.rows, self.world.album = full, interrupt
                rule, _ = await self.run_and_reopen()
                self.assertEqual((rule.last_read_message_id, self.recorded()), (9, {8: Work.KNOWN, 10: Work.READ, 11: Work.READ}))
                self.world.album = None
                self.world.rows = [full[0], full[2]]
                rule, _ = await self.run_and_reopen()
                self.assertEqual(rule.ids_to_retry, [10])
                self.assertEqual(self.recorded()[10], Work.OWED)
                self.world.rows = full
                rule, _ = await self.run_and_reopen()
                self.assertEqual((self.world.downloads, rule.ids_to_retry), ([10], []))

    async def test_changed_start_or_target_discards_unreached_rows(self):
        self.world.rows = [single(8), photo(9), photo(10), single(11)]
        for change, sent in (
            (dict(last_read_message_id=11), [[8], [11]]),
            (dict(last_read_message_id=9, upload_telegram_chat_id=DISC), [[8], [9, 10], [11]]),
        ):
            with self.subTest(change=change):
                rows = self.world.rows
                await self.asyncSetUp()
                self.world.rows = rows
                await self.configure(upload_telegram_chat_id=DST)
                self.world.album = lambda mid: TimeoutError()
                rule, _ = await self.run_and_reopen()
                self.assertEqual(self.recorded(), dict.fromkeys((9, 10, 11), Work.READ))
                self.world.album = None
                data = self.app.app_data
                self.rule(**{"end_message_id": 0, "upload_telegram_chat_id": DST, **change})
                self.app.assign_app_data(data)
                self.app.update_config()
                rule, error = await self.run_and_reopen()
                self.assertIsNone(error)
                self.assertEqual((self.world.sent, rule.ids_to_retry), (sent, []))

    async def test_edit_found_beside_a_missing_row_is_kept(self):
        await self.configure(download_filter="id == 12 && caption == 'allow'")
        first, last = photo(8, "allow"), photo(12)
        edited = photo(9, "blocked", edit_date=1670000100)
        self.world.rows = [first, photo(9), photo(10), last]
        self.world.album = lambda mid: [first, last]
        self.world.by_id = [first, edited, last]
        rule, _ = await self.run_and_reopen()
        self.assertEqual(rule.ids_to_retry, [12])
        self.world.album = self.world.by_id = None
        self.world.rows = [first, last]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], [12]))
        self.world.rows = [first, edited, photo(10), last]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], []))

    async def test_short_retry_lookup_does_not_block_a_member_with_its_own_caption(self):
        await self.configure(download_filter="caption == 'allow'")
        self.world.rows = [photo(8), photo(9)]
        self.world.album = lambda mid: UserError("no_album")
        rule, _ = await self.run_and_reopen()
        self.assertEqual(rule.ids_to_retry, [8, 9])
        self.world.rows = [photo(8), photo(9, "allow"), single(11, "allow")]
        self.world.album = lambda mid: self.world.rows[:1] if mid == 8 else None
        rule, error = await self.run_and_reopen()
        self.assertIsNone(error)
        self.assertEqual(self.world.downloads, [8, 9, 11])
        self.assertEqual((rule.last_read_message_id, rule.ids_to_retry), (12, []))

    async def test_contradictory_album_only_holds_itself(self):
        await self.configure(download_filter="caption == 'allow'")
        self.world.rows = [photo(8), photo(9, "allow"), single(11, "allow")]
        self.world.album = lambda mid: [photo(8), photo(9, "blocked")]
        rule, error = await self.run_and_reopen()
        self.assertIsNone(error)
        self.assertNotIn(8, self.world.downloads)
        self.assertIn(11, self.world.downloads)
        self.assertIn(8, rule.ids_to_retry)

    async def test_same_album_number_in_another_topic_is_not_a_missing_member(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.client.engine.forums.add(SRC)
        rows = [photo(8), single(9), photo(10, topic_id=42)]
        for item in rows:
            item.update(chat=dict(item["chat"], forum=True), topic_created=False, service=False)
        self.world.rows = rows
        self.world.album = lambda mid: [m for m in rows if m["id"] == mid]
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[8], [9], [10]])

    async def test_captions_are_not_required_when_no_rule_uses_them(self):
        await self.configure(download_filter="id > 0")
        self.world.rows = [photo(8), photo(9), single(10)]
        self.world.album = lambda mid: UserError("no_album")
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([8, 9, 10], []))

    async def test_manual_forward_names_the_missing_member(self):
        first, second, third = photo(8), photo(9), photo(10)
        self.world.rows = [first, third, single(11)]
        self.world.album = lambda mid: [first, second]
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.source_id, node.upload_user, node.listener_mode = SRC, self.client, "copy"
        node.start_offset_id, node.end_offset_id = 8, 11
        manual = ManualHistory(self.client.history(SRC, cursor=8, end=11))
        with self.assertRaisesRegex(ValueError, "album_incomplete"):
            async for rows in batches(manual):
                await forward_batch(self.client, self.app, node, rows, manual=manual)
        self.assertEqual((node.missing_album_ids, self.world.sent), ([9], []))

    def listen(self):
        return bot.set_listen_forward_msg(
            self.bot, self.command("/listen_forward https://t.me/source https://t.me/target")
        )

    async def test_registering_again_keeps_the_read_in_progress(self):
        owner = self.attach_bot()
        first, second = photo(8), photo(9)
        with patch.object(owner, "monitor"), patch("module.bot.report_bot_status", AsyncMock()):
            await self.listen()
            node, = owner.listen_forward_chat.values()
            self.world.rows = [first, single(10)]
            entered, release = asyncio.Event(), asyncio.Event()

            async def slow(chat, mid):
                entered.set()
                await release.wait()
                return [first, second]

            self.client.engine.album.side_effect = slow
            poll = asyncio.create_task(bot.check_new_messages(self.client, SRC, node))
            await entered.wait()
            await self.listen()
            release.set()
            await poll
            self.assertEqual(list(owner.listen_forward_chat.values()), [node])
            self.assertEqual(node.missing_album_ids, [9])
            await self.client.stop()
            await self.connected()
            owner = self.attach_bot()
            node = next(owner.listeners.restore(owner))
            await bot.check_new_messages(self.client, SRC, node)
            self.assertEqual(self.world.sent, [])
            self.world.rows = [first, second, single(10)]
            await bot.check_new_messages(self.client, SRC, node)
        self.assertEqual(self.world.sent, [[8, 9], [10]])
        self.assertEqual((node.listener_cursor, node.missing_album_ids), (10, []))

    async def test_removed_listener_ignores_a_late_read(self):
        listeners = WebListeners(self.client)
        node = TaskNode(SRC, upload_telegram_chat_id=DST)
        node.source_id, node.listener_mode = SRC, "copy"
        listeners.register(node, 7)
        listeners.remove(node)
        node.listener_albums.observe([UserMessage(photo(8)), UserMessage(photo(9))])
        self.assertFalse(self.recorded())
