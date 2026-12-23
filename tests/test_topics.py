"""Offline IPC v2 topic selection. No account, network, downloads or real writes."""

import asyncio
import unittest
from unittest.mock import patch

import media_downloader as md
from module import bot
from module.app import DownloadStatus, TaskNode
from module.filter import Filter
from module.topic_scope import resolve_topic
from module.user_message import UserMessage
from module.user_delivery import selected
from tests.test_user_ipc import BOT, DISC, DST, OWNER, SRC, IpcFixture, peer, row
from utils.format import Link, extract_info_from_link
from utils.meta_data import MetaData


def forum_row(mid, topic, *, chat=SRC, created=False, service=False, **values):
    result = row(mid, chat=chat, topic_id=topic, service=service or created,
                 topic_created=created, **values)
    result["chat"] = peer(chat, kind="supergroup", forum=True)
    return result


def queue_ids():
    result = []
    while not md.queue.empty():
        msg, _ = md.queue.get_nowait()
        result.append(msg.id)
        md.queue.task_done()
    return result


class TopicInputs(unittest.TestCase):
    def test_public_and_private_equivalent_thread_forms(self):
        for base, key in [("source", "source"), ("c/1234567890", -1001234567890)]:
            for tail in ("41/88", "88?thread=41", "88?single&thread=41&t=3"):
                self.assertEqual(
                    extract_info_from_link(f"https://t.me/{base}/{tail}"),
                    Link(group_id=key, post_id=88, topic_id=41),
                )
        for path in (
            "?thread=41", "/8?thread", "/8?thread=0", "/8?thread=-1",
            "/8?thread=2147483648", "/8?thread=41&thread=41",
            "/8?thread=41&thread=9", "/41/8?thread=42", "/8?thread=4x",
        ):
            self.assertEqual(extract_info_from_link("https://t.me/source" + path), Link())

    def test_forum_dto_requires_authoritative_typed_metadata(self):
        for field, value in (
            ("topic_id", None), ("topic_id", True), ("topic_id", 0),
            ("topic_id", 2**31), ("topic_created", 1), ("topic_created", True),
            ("service", "yes"),
        ):
            dto = forum_row(88, 41)
            dto[field] = value
            with self.assertRaisesRegex(ValueError, "invalid_topic"):
                UserMessage(dto)
        dto = forum_row(88, 1)
        del dto["topic_created"]
        with self.assertRaises(ValueError):
            UserMessage(dto)
        for bad in (1, "false", None):
            dto = forum_row(88, 1)
            dto["chat"]["forum"] = bad
            with self.assertRaisesRegex(ValueError, "invalid_forum"):
                UserMessage(dto)
        del dto["chat"]["forum"]
        with self.assertRaisesRegex(ValueError, "invalid_forum"):
            UserMessage(dto)

    def test_preflight_is_typed_and_does_not_change_runtime_values(self):
        f = Filter()
        f.set_meta_data(MetaData(message_thread_id=None, message_id=88))
        for expr in (
            "topic_id", "3", "topic_id == '41'", "topic_id = 41",
            "id > 4 and 8", "topic_id == 2 or id", "id == (id > 4)",
            "topic_id == 4#1", 'topic_id == "41"', "topic_id == 41 @",
            "sender_id == '3'", "reply_to_message_id == '5'",
            "topic_id / 1 == '41'", "r'41' == topic_id == 0", "r'41' != topic_id == 0",
            "(id > 4) + (id > 5) == 2", "-(id > 4) == -1",
            "(id > 4) > (id > 5)", "(id > 4) >= (id > 5)", "(id > 4) <= (id > 5)",
        ):
            self.assertFalse(f.validate_rule(expr)[0], expr)
        for expr in (
            "topic_id == 41", "message_thread_id != 2", "file_size > 1MB",
            "topic_id / 1 == 41", "1 == topic_id / 2", "r'.*hello.*' == caption",
            "r'other' != caption", "(id > 4) == (id > 5)",
            "message_date >= 2022-12-01 00:00:00 and id >= 8",
            "caption == r'.*hello.*' || (media_width > 300 && media_height > 30)",
        ):
            self.assertTrue(f.validate_rule(expr)[0], expr)
        self.assertTrue(f.exec("id == 88"))
        self.assertFalse(f.exec("topic_id != 41"))


class TopicCommands(IpcFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.e = await self.connected()
        self.b = self.attach_bot()
        self.e.forums.add(SRC)
        self.e.content = [
            forum_row(41, 41, created=True),
            forum_row(77, 41), forum_row(78, 42), forum_row(79, 1),
            forum_row(80, 1, service=True),
        ]

    async def download(self, path, expr=""):
        await bot.download_from_bot(
            self.bot, self.command(f"/download https://t.me/{path} 77 80 {expr}"),
        )
        await asyncio.gather(*self.b.producers)
        return queue_ids()

    async def test_forum_root_general_anchor_and_explicit_range(self):
        for path, ids in [
            ("source/41", [77]), ("source/77", [77]), ("source/78", [78]),
            ("source/1", [79]), ("source/79", [79]), ("source/41/77", [77]),
            ("source/77?thread=41", [77]), ("c/1234567890/77?thread=41", [77]),
            ("source", [77, 78, 79]),
        ]:
            self.assertEqual(await self.download(path), ids, path)
        self.assertEqual(self.e.messages.await_count, 4)
        self.e.download.assert_not_awaited()

    async def test_or_cannot_escape_a_topic_or_leak_to_another_task(self):
        self.assertEqual(await self.download("source/41", "id == 77 or id == 78"), [77])
        self.assertEqual(await self.download("source/41", "id == 78"), [])
        self.assertEqual(await self.download("source/78"), [78])
        self.assertEqual(await self.download("source/1"), [79])

    async def test_no_batch_for_unknown_anchors_comments_conflicts_and_private_users(self):
        for path in ("source/41/77?thread=42", "source/77?comment=8", "source/77?thread="):
            self.assertEqual(await self.download(path), [])
        self.e.resolve_chat.assert_not_awaited()
        for path in ("source/80", "source/99999", "target/6/77"):
            self.assertEqual(await self.download(path), [])
        for target in ("target/6/25", "target/11?comment=42"):
            await bot.forward_messages(
                self.bot, self.command(f"/forward https://t.me/source https://t.me/{target} 77 79")
            )
        self.assertFalse(self.e.cursors)
        self.e.deliver.assert_not_awaited()
        self.b.allowed_user_ids.append(OWNER + 1)
        cmd = self.command("/download https://t.me/388/88 77 80")
        cmd.from_user.id = OWNER + 1
        self.e.resolve_chat.reset_mock()
        await bot.download_from_bot(self.bot, cmd)
        self.e.resolve_chat.assert_not_awaited()
        self.assertFalse(self.b.task_node)

    async def test_invalid_commands_never_resolve_a_peer(self):
        self.b.allowed_user_ids.append(OWNER + 1)
        for name in ("ME", "Self", "@sElF"):
            cmd = self.command(f"/download https://t.me/{name}/1 77 80")
            cmd.from_user.id = OWNER + 1
            await bot.download_from_bot(self.bot, cmd)
        for tail in ("-1 0", "0 2147483648", "77 80 topic_id == '41'"):
            await bot.forward_messages(
                self.bot,
                self.command(f"/forward https://t.me/source https://t.me/target {tail}"),
            )
        self.e.resolve_chat.assert_not_awaited()
        self.e.messages.assert_not_awaited()
        self.assertFalse(self.b.task_node)

    async def test_single_link_cannot_drop_a_mismatched_thread(self):
        for link in ("source/41/78", "source/78?thread=41", "c/1234567890/41/78"):
            with self.subTest(link=link):
                await bot.download_from_link(self.bot, self.command("https://t.me/" + link))
                self.assertEqual(queue_ids(), [])

    async def test_single_thread_requires_matching_message_forum_metadata(self):
        self.e.content = [row(89, topic_id=42)]
        await bot.download_from_link(self.bot, self.command("https://t.me/source/42/89"))
        self.assertEqual(queue_ids(), [])

    async def test_single_anchor_keeps_the_precise_message(self):
        await bot.download_from_link(self.bot, self.command("https://t.me/source/41/77"))
        self.assertEqual(queue_ids(), [77])
        self.assertFalse(self.e.cursors)

    async def test_add_filter_checks_without_leaving_implicit_state(self):
        await bot.add_filter(self.bot, self.command("/add_filter topic_id == 41"))
        self.assertIn("/download", self.bot.send_message.await_args.args[1])
        self.assertFalse(hasattr(self.app, "down"))
        self.assertEqual(await self.download("source"), [77, 78, 79])
        self.assertEqual(await self.download("source", "topic_id == 41"), [77])
        before = len(self.e.cursors)
        self.assertEqual(await self.download("source", "topic_id == '41'"), [])
        self.assertEqual(len(self.e.cursors), before)
        with self.assertRaisesRegex(ValueError, "download_filter"):
            self.rule(download_filter="topic_id == '41'")

    async def test_source_target_and_discussion_are_independent(self):
        self.e.forums.add(DST)
        await bot.forward_messages(
            self.bot, self.command("/forward https://t.me/source/41 https://t.me/target/6/25 77 80")
        )
        request = self.e.deliver.await_args
        self.assertEqual([m["message_id"] for m in request.args[3]], [77])
        self.assertEqual(request.kwargs["source_topic"], 41)
        self.assertEqual(request.kwargs["topic"], 6)
        self.e.deliver.reset_mock()
        self.e.discussion.return_value = forum_row(32, 1, chat=DISC)
        await bot.forward_to_comments(
            self.bot, self.command("/forward_to_comments https://t.me/source/41 https://t.me/target/11 77 80")
        )
        self.e.deliver.assert_awaited_once()
        req = self.e.deliver.await_args
        self.assertEqual((req.args[2], req.kwargs["reply"], req.kwargs["topic"]), (DISC, 32, None))
        self.assertEqual(req.kwargs["source_topic"], 41)
        self.assertEqual([m["message_id"] for m in req.args[3]], [77])

    async def test_read_only_forum_acceptance_excludes_unrelated_rows(self):
        from tools.verify_ipc_v2 import check_forum

        c = self.b.client
        sample = await check_forum(c, "source", await c.get_chat("source"))
        self.assertEqual((sample["rows"], sample["selected"], sample["excluded"]), (3, 1, 2))
        self.assertTrue(sample["general_message"])
        self.e.download.assert_not_awaited()
        self.e.deliver.assert_not_awaited()

    async def test_general_target_normalizes_to_the_same_destination(self):
        self.e.forums.add(DST)
        for suffix in ("", "/1", "/1/45", "/45?thread=1"):
            await bot.forward_messages(
                self.bot, self.command(f"/forward https://t.me/source/1 https://t.me/target{suffix} 77 79")
            )
        self.assertEqual(self.e.deliver.await_count, 4)
        for req in self.e.deliver.await_args_list:
            self.assertEqual(req.kwargs["source_topic"], 1)
            self.assertIsNone(req.kwargs["topic"])
            self.assertIsNone(req.kwargs["reply"])

    async def test_album_caption_never_crosses_the_scope(self):
        self.e.content = [
            forum_row(77, 42, text="other", group_id="444"),
            forum_row(78, 41, text="", group_id="444"),
        ]
        expr = "caption == 'other'"
        self.assertEqual(await self.download("source/41/78", expr), [])
        await bot.forward_messages(
            self.bot, self.command(f"/forward https://t.me/source/41/78 https://t.me/target 77 78 {expr}")
        )
        self.e.deliver.assert_not_awaited()
        self.assertIsNone(self.app.get_caption_name((SRC, 41), "444"))
        self.e.content.append(forum_row(81, 41, text="selected", group_id="444"))
        await bot.forward_messages(
            self.bot, self.command("/forward https://t.me/source/41/78 https://t.me/target 77 78 caption == 'selected'")
        )
        self.e.deliver.assert_awaited_once()
        self.assertEqual([m["message_id"] for m in self.e.deliver.await_args.args[3]], [78])

    async def test_album_retry_after_restart_uses_only_a_verified_sibling(self):
        rule = self.rule(last_read_message_id=12, download_filter="caption == 'hello'")
        self.app.app_data = {"chat": [{"chat_id": "source", "ids_to_retry": [11]}]}
        self.app.assign_app_data(self.app.app_data)
        self.e.content = [
            forum_row(10, 41, text="hello", group_id="123"),
            forum_row(11, 41, text="", group_id="123"),
        ]
        self.app.set_caption_name((SRC, 41), "123", "stale")
        await md.download_all_chat(self.client)
        self.assertEqual(queue_ids(), [11])
        self.e.album.assert_awaited_once_with(SRC, 11)
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [11])
        self.assertEqual(rule.last_read_message_id, 12)

    async def test_local_album_caption_and_retry_keep_existing_read_permissions(self):
        self.e.content = [
            forum_row(77, 41, text="hello", group_id="123", protected=True),
            forum_row(78, 41, text="", group_id="123", protected=True),
        ]
        expr = "caption == 'hello'"
        self.assertEqual(await self.download("source/41/77", expr), [77, 78])
        self.e.album.assert_not_awaited()
        self.rule(last_read_message_id=79, end_message_id=0, download_filter=expr)
        self.app.app_data = {"chat": [{"chat_id": "source", "ids_to_retry": [78]}]}
        self.app.assign_app_data(self.app.app_data)
        self.app.update_config()
        self.app.load_config()
        self.app.caption_name_dict.clear()
        await md.download_all_chat(self.client)
        self.assertEqual(queue_ids(), [78])
        self.e.album.assert_awaited_once_with(SRC, 78)
        self.app.update_config()
        self.app.load_config()
        self.assertEqual(self.app.chat_download_config["source"].ids_to_retry, [78])
        self.e.deliver.assert_not_awaited()

    async def test_protected_caption_never_selects_an_outbound_member(self):
        self.e.content = [
            forum_row(77, 41, text="other", group_id="928", protected=True),
            forum_row(78, 41, text="", group_id="928"),
        ]
        await bot.forward_messages(
            self.bot,
            self.command(
                "/forward https://t.me/source/41/78 https://t.me/target 78 78 caption == 'other'"
            ),
        )
        self.e.album.assert_awaited_once_with(SRC, 78)
        self.e.deliver.assert_not_awaited()
        self.assertIsNone(self.app.get_caption_name((SRC, 41), "928"))

    async def test_lookup_failure_does_not_discard_an_album_retry(self):
        self.rule(last_read_message_id=12, download_filter="caption == 'hello'")
        self.app.app_data = {"chat": [{"chat_id": "source", "ids_to_retry": [11]}]}
        self.app.assign_app_data(self.app.app_data)
        self.e.content = [forum_row(11, 41, text="", group_id="123"), forum_row(12, 41)]
        self.e.album.side_effect = ValueError("invalid_album")
        await md.download_all_chat(self.client)
        self.assertTrue(self.app.download_failed)
        self.assertFalse(queue_ids())
        self.app.update_config()
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [11])
        self.assertEqual(rule.last_read_message_id, 12)

    async def test_late_album_caption_is_shared_without_expanding_the_range(self):
        self.e.content = [
            forum_row(76, 42, text="other", group_id="123"),
            forum_row(77, 41, text="", group_id="123"),
            forum_row(78, 41, text="", group_id="123"),
            forum_row(81, 41, text="hello", group_id="123"),
        ]
        self.assertEqual(
            await self.download("source/41/77", "caption == 'hello'"), [77, 78]
        )
        self.e.album.assert_awaited_once_with(SRC, 77)
        self.assertEqual(self.app.get_caption_name((SRC, 41), "123"), "hello")
        self.e.content[-1]["text"] = "edited"
        self.assertEqual(await self.download("source/41/77", "caption == 'hello'"), [])

    async def test_unsupported_members_never_supply_album_metadata(self):
        expr = "caption == 'other'"
        for index, attrs in enumerate(
            ({"unsupported": True}, {"service": True}, {"kind": "sticker"})
        ):
            group = str(800 + index)
            self.e.content = [
                forum_row(77, 41, text="other", group_id=group, **attrs),
                forum_row(78, 41, text="", group_id=group),
            ]
            self.assertEqual(await self.download("source/41/78", expr), [])
            await bot.forward_messages(
                self.bot,
                self.command(
                    f"/forward https://t.me/source/41/78 https://t.me/target 78 78 {expr}"
                ),
            )
            self.e.deliver.assert_not_awaited()
            self.assertIsNone(self.app.get_caption_name((SRC, 41), group))

    async def test_selection_checks_all_sources_before_caching_a_caption(self):
        node = TaskNode(SRC, download_filter="caption == 'bad'")
        node.source_topic_id = 41
        current = UserMessage(forum_row(78, 41, text="", group_id="455"))
        for args in ({"topic": 42}, {"topic": 41, "unsupported": True}):
            bad = UserMessage(forum_row(77, text="bad", group_id="455", **args))
            self.assertEqual(selected(self.app, node, [current, bad]), [])
            self.assertIsNone(self.app.get_caption_name((SRC, 41), "455"))
        foreign = UserMessage(forum_row(79, 41, chat=DST, text="bad", group_id="455"))
        with self.assertRaisesRegex(ValueError, "wrong_peer"):
            selected(self.app, node, [current, foreign])
        self.assertIsNone(self.app.get_caption_name((SRC, 41), "455"))

    async def test_checkpoint_reload_rechecks_pending_members_without_double_queueing(self):
        rule = self.rule(download_filter="topic_id == 41", end_message_id=0)
        self.app.app_data = {
            "chat": [{"chat_id": "source", "ids_to_retry": [2, 3, 5, 11, 11]}]
        }
        self.app.assign_app_data(self.app.app_data)
        self.e.content = [
            forum_row(2, 42), forum_row(3, 41), forum_row(8, 41),
            *(forum_row(k, 42) for k in range(9, 115)), forum_row(115, 41),
        ]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(queue_ids(), [3, 8, 115])
        self.assertEqual(rule.ids_to_retry, [3, 5, 8])
        for mid, state in (
            (115, DownloadStatus.SuccessDownload),
            (8, DownloadStatus.FailedDownload),
            (3, DownloadStatus.SuccessDownload),
        ):
            rule.node.download_status[mid] = state
            self.app.set_download_id(rule.node, mid, state)
        self.app.update_config()
        self.app.load_config()
        reloaded = self.app.chat_download_config["source"]
        self.assertEqual(reloaded.ids_to_retry, [5, 8])
        self.assertEqual(reloaded.last_read_message_id, 116)
        self.e.content = [
            forum_row(5, 42), forum_row(8, 41), forum_row(116, 42), forum_row(117, 41)
        ]
        await md.download_all_chat(self.client)
        self.assertEqual(queue_ids(), [8, 117])
        self.assertFalse(self.app.download_failed)

    async def test_upload_retries_keep_missing_ids_and_apply_the_same_rule(self):
        self.rule(download_filter="topic_id == 41", upload_telegram_chat_id="target")
        self.app.app_data = {"chat": [{"chat_id": "source", "ids_to_retry": [2, 3, 5, 9]}]}
        self.app.assign_app_data(self.app.app_data)
        self.e.content = [
            forum_row(2, 42), forum_row(3, 41), forum_row(8, 41), forum_row(9, 42)
        ]
        await md.download_all_chat(self.client)
        self.assertFalse(self.app.download_failed)
        self.assertEqual(
            [call.args[3][0]["message_id"] for call in self.e.deliver.await_args_list],
            [3, 8],
        )
        self.app.load_config()
        rule = self.app.chat_download_config["source"]
        self.assertEqual(rule.ids_to_retry, [5])
        self.assertEqual(rule.last_read_message_id, 10)

    async def test_config_retries_filter_before_cursor_without_dropping_missing_ids(self):
        rule = self.rule(download_filter="topic_id == 41")
        self.app.assign_app_data({"chat": [{"chat_id": "source", "ids_to_retry": [3, 5, 11]}]})
        self.e.content = [forum_row(mid, topic) for mid, topic in [(3, 42), (8, 41), (11, 42), (12, 41)]]
        await md.download_all_chat(self.client)
        self.assertEqual(queue_ids(), [8, 12])
        self.assertIs(rule.node.download_status[3], DownloadStatus.SkipDownload)
        self.app.update_config(False)
        self.assertEqual(rule.ids_to_retry, [5, 8, 12])

    async def test_retry_metadata_error_preserves_position(self):
        rule = self.rule(download_filter="topic_id == 41")
        self.app.assign_app_data({"chat": [{"chat_id": "source", "ids_to_retry": [3]}]})
        self.e.content = [forum_row(3, None), forum_row(8, 41)]
        await md.download_all_chat(self.client)
        self.app.update_config(False)
        self.assertEqual(rule.ids_to_retry, [3])
        self.assertEqual(rule.last_read_message_id, 8)
        self.assertTrue(self.app.download_failed)
        self.assertFalse(queue_ids())

    async def test_forum_listener_needs_explicit_reconfirmation_without_cursor_reset(self):
        self.b.listeners.db.execute(
            "INSERT INTO listeners VALUES(?,?,?,?,?,?,?,?,?)",
            (BOT, OWNER, SRC, DST, 0, "", "copy", 76, 123),
        )
        node = next(self.b.listeners.restore(self.b))
        for _ in range(2):
            self.assertEqual(await bot.check_new_messages(self.client, SRC, node), 76)
        self.bot.edit_message_text.assert_awaited_once()
        self.assertTrue(node.listener_blocked)
        self.e.deliver.assert_not_awaited()
        self.assertFalse(self.e.cursors)
        with patch.object(self.b, "monitor"):
            await bot.set_listen_forward_msg(
                self.bot, self.command("/listen_forward https://t.me/source/41 https://t.me/target")
            )
            self.assertFalse(self.b.listen_forward_chat)
            await bot.set_listen_forward_msg(
                self.bot, self.command("/listen_forward https://t.me/source https://t.me/target")
            )
        resumed = next(iter(self.b.listen_forward_chat.values()))
        self.assertEqual(resumed.listener_cursor, 76)
        self.assertFalse(resumed.listener_blocked)
        self.assertEqual(next(self.b.listeners.restore(self.b)).listener_cursor, 76)

    async def test_old_general_alias_and_invalid_filter_stay_paused(self):
        self.e.forums.clear()
        for topic, expr in [(1, ""), (0, "topic_id == '41'")]:
            self.b.listeners.db.execute(
                "INSERT INTO listeners VALUES(?,?,?,?,?,?,?,?,?)",
                (BOT, OWNER, SRC, DST, topic, expr, "copy", 7, 10),
            )
        records = list(self.b.listeners.restore(self.b))
        self.assertTrue(all(r.listener_blocked for r in records))
        with self.assertRaisesRegex(ValueError, "stop_existing"):
            self.b.listeners.register(TaskNode(SRC, from_user_id=OWNER, upload_telegram_chat_id=DST), 90)
        for record in records:
            self.b.listeners.remove(record)
        self.assertFalse(list(self.b.listeners.restore(self.b)))

    async def test_legacy_backend_cannot_widen_forum_links(self):
        forum = UserMessage(forum_row(77, 41)).chat
        for link in (Link("source", 77), Link("source", 77, topic_id=41)):
            with self.assertRaisesRegex(ValueError, "rust_user_required"):
                await resolve_topic(object(), forum, link)
