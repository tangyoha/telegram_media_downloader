"""One durable record decides what was read, what is owed and what was sent.

Each case changes something between two runs: the target, the start, the limit,
an album number, an edit or a lost receipt. Real paging and journal, fake RPC.
"""

import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from ruamel.yaml import YAML

import media_downloader as md
from tmd_grammers import UserError
from module.app import TaskNode
from module.scan_state import Work
from module.web_listeners import WebListeners
from module.web_tasks import TaskRegistry
from tests.test_album_evidence import AlbumEvidence, photo, single
from tests.test_user_ipc import DISC, DST, OWNER, SRC


class ScanStateCases(AlbumEvidence):
    # Reuse only the fixture. Inherited cases already run in their own module.
    def edit(self, **changes):
        """Change config.yaml on disk as a user would, then load it again."""
        yaml, path = YAML(), Path(self.app.config_file)
        doc = yaml.load(path)
        doc["chat"][0].update(changes)
        yaml.dump(doc, path)
        self.app.load_config()

    async def interrupted(self, rows, **options):
        """The first run reads a page, then fails on its first album lookup."""
        await self.configure(**options)
        self.world.rows = rows
        self.world.album = lambda mid: TimeoutError()
        result = await self.run_and_reopen()
        self.world.album = None
        return result

    async def test_rows_read_for_one_target_are_never_sent_to_another(self):
        rows = [single(8), photo(9), photo(10), single(11)]
        await self.interrupted(rows, upload_telegram_chat_id=DST)
        self.assertEqual(self.world.sent, [[8]])
        self.edit(upload_telegram_chat_id=DISC)
        self.world.rows = rows[3:]
        rule, _ = await self.run_and_reopen()
        self.assertEqual(rule.ids_to_retry, [])
        self.world.rows = rows
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, self.world.sent), (None, [[8], [11]]))

    async def test_raised_start_drops_rows_that_were_only_read(self):
        rows = [photo(8), photo(9), single(10), photo(11, group="200"), photo(12, group="200"), single(13)]
        await self.interrupted(rows, upload_telegram_chat_id=DST)
        self.edit(limit=1)
        rule, _ = await self.run_and_reopen()
        # Only the album this run actually reached is owed a retry.
        self.assertEqual(rule.ids_to_retry, [8, 9])
        self.edit(limit=0, last_read_message_id=13)
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[8, 9], [13]])

    async def test_conflicting_caption_still_records_the_new_member(self):
        await self.configure(upload_telegram_chat_id=DST)
        first, second, plain = photo(8, "x"), photo(9), single(10)
        self.world.rows = [first, plain]
        self.world.album = lambda mid: [photo(8, "y"), second]
        await self.run_and_reopen()
        self.world.album = None
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.sent, rule.ids_to_retry), ([[10]], [8]))
        self.world.rows = [first, second, plain]
        await self.run_and_reopen()
        self.assertEqual(self.world.sent, [[10], [8, 9]])

    def registry(self):
        tasks = self.app.task_registry = TaskRegistry(
            self.app, self.client, md.add_download_task, md.download_chat_task
        )
        self.addAsyncCleanup(tasks.close)
        return tasks

    async def test_registering_again_leaves_one_web_task_for_the_real_listener(self):
        owner, tasks = self.attach_bot(), self.registry()
        with patch.object(owner, "monitor"):
            for _ in range(3):
                await self.listen()
        node, = owner.listen_forward_chat.values()
        active = [job.node for job in tasks.jobs.values() if job.state == "active"]
        self.assertEqual(active, [node])

    async def test_confirmed_send_needs_no_source_row(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows, self.world.lose_reply = [single(8)], True
        for _ in range(2):
            rule, error = await self.run_and_reopen()
            # A person must check it. It is not a download to retry.
            self.assertEqual((error, rule.ids_to_retry), ("send_unknown", []))
        log = self.client.journal
        key, = [item["operation"] for item in log.unresolved()]
        log.reconcile(key, confirmed=[61])
        self.world.rows = [single(11)]
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.edit(upload_telegram_chat_id=DISC)
        self.world.rows = [single(11), single(12)]
        _, error = await self.run_and_reopen()
        self.assertEqual((error, self.world.sent), (None, [[8], [11], [12]]))

    async def test_verified_absent_send_is_owed_again(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows, self.world.lose_reply = [single(8), single(9)], True
        await self.run_and_reopen()
        log = self.client.journal
        key, = [item["operation"] for item in log.unresolved()]
        log.reconcile(key, verified_absent=True)
        for _ in range(2):
            rule, error = await self.run_and_reopen()
            self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[8], [9], [8]])

    async def test_album_number_shared_by_two_topics_across_a_page(self):
        for prefix in (29, 30, 31):
            with self.subTest(prefix=prefix):
                await self.asyncSetUp()
                await self.configure(upload_telegram_chat_id=DST)
                self.client.engine.forums.add(SRC)
                self.app.forward_limit_call = NS(wait=AsyncMock())
                k = 8 + prefix
                rows = [single(i) for i in range(8, k)]
                rows += [photo(k), single(k + 1), photo(k + 2, topic_id=42), single(k + 3)]
                for item in rows:
                    item.update(chat=dict(item["chat"], forum=True), topic_created=False, service=False)
                self.world.rows = rows
                self.world.album = lambda mid: [m for m in rows if m["id"] == mid]
                rule, error = await self.run_and_reopen()
                self.assertEqual((error, rule.ids_to_retry), (None, []))
                self.assertEqual(self.world.sent, [[m["id"]] for m in rows])

    async def test_contradictory_album_identity_never_lends_a_caption(self):
        await self.configure(download_filter="caption == 'allow'", last_read_message_id=10)
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[8, 9])]})
        self.app.update_config()
        self.world.rows = [photo(8), photo(9, "blocked", group="200"), single(11, "allow")]
        self.world.album = lambda mid: [photo(8), photo(9, "allow")] if mid == 8 else None
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([11], [8]))

    async def test_changed_album_number_does_not_stop_the_task(self):
        rows = [photo(8), photo(9), single(10), single(11)]
        await self.interrupted(rows + [photo(12, group="200"), single(13)], upload_telegram_chat_id=DST)
        self.world.rows = rows + [photo(12, group="300"), single(13)]
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.last_read_message_id, rule.ids_to_retry), (None, 14, []))
        self.assertEqual(self.world.sent, [[8, 9], [10], [11], [12], [13]])

    async def test_edit_found_beside_a_conflict_is_kept(self):
        await self.configure(download_filter="id == 12 && caption == 'allow'")
        first, last = photo(8, "allow"), photo(12)
        edited = photo(9, "blocked", edit_date=1670000100)
        self.world.rows = [first, photo(9), photo(10), last]
        self.world.album = lambda mid: [first, last]
        self.world.by_id = [first, edited, photo(10, "other"), last]
        await self.run_and_reopen()
        self.world.album = self.world.by_id = None
        self.world.rows = [first, last]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], [12]))
        self.world.rows = [first, edited, photo(10), last]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], []))

    async def test_first_unknown_send_does_not_stop_other_messages(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows, self.world.lose_reply = [photo(8), photo(9), single(10)], True
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), ("send_unknown", []))
        self.assertEqual(self.world.sent, [[8, 9], [10]])
        # A narrower rule must not make the open question disappear.
        self.edit(download_filter="id == 10")
        _, error = await self.run_and_reopen()
        self.assertEqual((error, self.world.sent), ("send_unknown", [[8, 9], [10]]))

    async def test_listener_explains_a_wait_when_the_whole_album_is_missing(self):
        self.client.engine.permissions = AsyncMock(return_value=dict(present=True, post=True))
        tasks = self.registry()
        listeners = tasks.listeners = WebListeners(self.client)
        node = TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST)
        node.source_id, node.listener_mode, node.web_origin = SRC, "copy", "web"
        node.upload_user = self.client
        listeners.register(node, 7)
        job = NS(node=node, notice=None, error=None)
        self.world.rows = [photo(8), photo(9), single(10)]
        self.world.album = lambda mid: TimeoutError()
        await tasks._poll(job)
        self.world.album, self.world.rows = None, [single(10)]
        await tasks._poll(job)
        self.assertEqual((node.listener_cursor, self.world.sent), (7, []))
        self.assertEqual((job.notice, node.missing_album_ids), ("album_pending", [8, 9]))

    async def test_album_lookup_cannot_readmit_a_skipped_message(self):
        await self.configure(upload_telegram_chat_id=DST, download_filter="id > 8")
        self.world.rows = [photo(8)]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((rule.last_read_message_id, rule.ids_to_retry), (9, []))
        self.edit(download_filter="id > 0")
        self.world.rows = [photo(8), photo(9), single(10)]
        for _ in range(3):
            rule, error = await self.run_and_reopen()
            self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[9], [10]])
        # Moving the start back is an explicit request to handle it again.
        self.edit(last_read_message_id=8)
        await self.run_and_reopen()
        self.assertEqual(self.world.sent, [[9], [10], [8]])

    async def test_finished_member_records_are_bounded(self):
        await self.configure(upload_telegram_chat_id=DST, download_filter="id < 0")
        self.app.forward_limit_call = NS(wait=AsyncMock())
        self.world.rows = [photo(8 + i, group=str(100 + i // 2)) for i in range(40)]
        with patch("module.scan_state.ScanState.RECENT_DONE", 10):
            await self.run_and_reopen()
            self.assertEqual(sorted(self.recorded()), list(range(38, 48)))
            # What was forgotten falls outside the range. It is never sent.
            self.edit(download_filter="id > 0")
            self.world.rows.append(photo(48, group="100"))
            for _ in range(2):
                await self.run_and_reopen()
        self.assertEqual(self.world.sent, [[48]])

    async def test_preview_with_the_first_scan_tables_is_upgraded(self):
        await self.configure(upload_telegram_chat_id=DST, last_read_message_id=9)
        route = json.dumps([OWNER, "config", "source", SRC, DST], separators=(",", ":"))
        task = json.dumps([OWNER, "config", "source"], separators=(",", ":"))
        self.client.journal.db.executescript(f"""
            CREATE TABLE scan_members(
                route TEXT NOT NULL, mid INTEGER NOT NULL, work INTEGER NOT NULL,
                album TEXT, topic INTEGER NOT NULL, edited INTEGER NOT NULL,
                captioned INTEGER NOT NULL, PRIMARY KEY(route,mid));
            CREATE TABLE scan_tasks(
                task TEXT PRIMARY KEY, route TEXT NOT NULL,
                floor INTEGER NOT NULL, cursor INTEGER NOT NULL,
                exported_cursor INTEGER NOT NULL, exported_ids TEXT NOT NULL) WITHOUT ROWID;
            INSERT INTO scan_members VALUES('{route}',7,2,'70',0,0,0),('{route}',11,1,'',0,0,0);
            INSERT INTO scan_tasks VALUES('{task}','{route}',8,9,9,'[7]');
        """)
        self.app.assign_app_data({"chat": [dict(chat_id="source", ids_to_retry=[7])]})
        self.app.update_config()
        # 8 was skipped before the upgrade, but that version kept no note of it.
        self.world.rows = [photo(7, group="70"), photo(8), photo(9), single(10)]
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertIs(self.recorded()[11], Work.READ)
        self.assertEqual(self.world.sent, [[7], [9], [10]])

    async def preview_reads(self, target):
        """Files as fix/album-page-evidence left them, with 8 and 9 read ahead."""
        await self.configure(upload_telegram_chat_id=target)
        path = Path(self.app.app_data_file)
        YAML().dump({"chat": [dict(
            chat_id="source", ids_to_retry=[7], retry_route=[SRC, DST], pending_reads=[8, 9],
        )]}, path)
        self.app.load_config()
        rows = [single(i) for i in range(7, 12)]
        self.world.rows = [rows[0], *rows[3:]]
        result = await self.run_and_reopen()
        self.world.rows = rows
        return result

    async def test_reads_of_the_previous_preview_are_imported(self):
        rule, error = await self.preview_reads(DST)
        self.assertEqual((error, rule.ids_to_retry), (None, [8, 9]))
        await self.run_and_reopen()
        self.assertCountEqual(self.world.sent, [[7], [8], [9], [10], [11]])
        self.assertNotIn("pending_reads", self.app.app_data["chat"][0])

    async def test_reads_of_the_previous_preview_stay_with_their_route(self):
        _, error = await self.preview_reads(DISC)
        self.assertEqual((error, self.world.sent), ("retry_route_mismatch", []))
        self.assertEqual(self.app.app_data["chat"][0]["pending_reads"], [8, 9])
        self.edit(upload_telegram_chat_id=DST)
        await self.run_and_reopen()
        self.assertCountEqual(self.world.sent, [[7], [8], [9], [10], [11]])

    async def test_imported_album_waits_for_its_member_in_the_plain_chat(self):
        await self.configure(upload_telegram_chat_id=DST, last_read_message_id=10)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[9], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="100", ids=[9])],
        )]})
        self.app.update_config()
        self.world.rows = [photo(10), single(11)]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.sent, rule.ids_to_retry), ([[11]], [9, 10]))
        self.world.rows = [photo(9), photo(10), single(11)]
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[11], [9, 10]])

    async def test_imported_album_of_another_topic_does_not_hold_this_one(self):
        await self.configure(upload_telegram_chat_id=DST, last_read_message_id=10)
        self.client.engine.forums.add(SRC)
        self.app.assign_app_data({"chat": [dict(
            chat_id="source", ids_to_retry=[9], retry_route=[SRC, DST],
            retry_albums=[dict(group_id="100", ids=[9])],
        )]})
        self.app.update_config()
        rows = [photo(9, topic_id=42), photo(10), single(11)]
        for item in rows:
            item.update(chat=dict(item["chat"], forum=True), topic_created=False, service=False)
        # Only this album waits while the topic of 9 is unknown.
        self.world.rows = rows[1:]
        self.world.album = lambda mid: [m for m in rows if m["id"] == mid]
        await self.run_and_reopen()
        self.assertEqual(self.world.sent, [[11]])
        self.world.rows = rows
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertCountEqual(self.world.sent, [[11], [9], [10]])

    async def test_a_filter_cannot_settle_an_unknown_send(self):
        await self.configure(upload_telegram_chat_id=DST)
        self.world.rows, self.world.lose_reply = [photo(8), photo(9), single(10)], True
        await self.run_and_reopen()
        self.edit(last_read_message_id=8, download_filter="id == 10")
        for _ in range(2):
            _, error = await self.run_and_reopen()
            self.assertEqual(error, "send_unknown")
        log = self.client.journal
        key, = [item["operation"] for item in log.unresolved()]
        log.reconcile(key, verified_absent=True)
        self.edit(download_filter="id > 0")
        rule, error = await self.run_and_reopen()
        self.assertEqual((error, rule.ids_to_retry), (None, []))
        self.assertEqual(self.world.sent, [[8, 9], [10], [8, 9]])

    async def test_ids_removed_from_data_yaml_are_given_up(self):
        for kept in ([], [9]):
            with self.subTest(kept=kept):
                await self.asyncSetUp()
                await self.configure(upload_telegram_chat_id=DST)
                self.world.rows = [photo(8), photo(9), single(10)]
                self.world.album = lambda mid: UserError("no_album")
                rule, _ = await self.run_and_reopen()
                self.assertEqual((rule.ids_to_retry, self.world.sent), ([8, 9], [[10]]))
                self.world.album = None
                # Only the ID list is edited, as the documentation allows.
                yaml, path = YAML(), Path(self.app.app_data_file)
                doc = yaml.load(path)
                doc["chat"][0]["ids_to_retry"] = kept
                yaml.dump(doc, path)
                self.app.load_config()
                for _ in range(2):
                    rule, error = await self.run_and_reopen()
                    self.assertEqual((error, rule.ids_to_retry), (None, []))
                self.assertEqual(self.world.sent, [[10], *([kept] if kept else [])])

    async def test_older_copy_after_a_restart_is_not_trusted(self):
        await self.configure(download_filter="id == 12 && caption == 'allow'")
        old, new = photo(8, "allow"), photo(8, "blocked", edit_date=1670000100)
        self.world.rows = [new, photo(10), photo(12)]
        # Read the newer edit, but leave the target itself waiting.
        self.world.album = lambda mid: UserError("no_album")
        rule, _ = await self.run_and_reopen()
        self.assertIn(12, rule.ids_to_retry)
        self.world.album = None
        self.world.rows = [old, photo(12)]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], [10, 12]))
        self.world.rows = [new, photo(10), photo(12)]
        rule, _ = await self.run_and_reopen()
        self.assertEqual((self.world.downloads, rule.ids_to_retry), ([], []))

    async def test_failed_listener_setup_leaves_no_web_task(self):
        owner, tasks = self.attach_bot(), self.registry()
        with patch.object(owner, "monitor"):
            await self.listen()
            real = list(owner.listen_forward_chat.values())
            with patch.object(owner.listeners, "register", side_effect=ValueError("listener_conflict")):
                for _ in range(2):
                    await self.listen()
        self.assertEqual([job.node for job in tasks.jobs.values()], real)


for _name in [n for n in dir(AlbumEvidence) if n.startswith("test_")]:
    setattr(ScanStateCases, _name, None)
del AlbumEvidence, _name
