"""Delivery explanations are for people. Web and IPC still need the exact code."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import media_downloader as md
from tmd_grammers import UserError

from module import bot, language
from module.app import TaskNode, TaskType
from module.user_client import user_problem

CONFLICT = "operation_payload_mismatch"


class DeliveryFeedbackTests(unittest.IsolatedAsyncioTestCase):
    def test_display_is_localized_and_only_matches_a_safe_exact_code(self):
        from module.user_client import delivery_feedback

        for locale, term in (
            (language.Language.EN, "existing delivery"),
            (language.Language.ZH, "投递记录"),
            (language.Language.RU, "отправк"),
            (language.Language.UA, "надсил"),
        ):
            with (
                self.subTest(locale=locale),
                patch.object(language, "_language", locale),
            ):
                error = UserError(CONFLICT)
                self.assertEqual(user_problem(error), CONFLICT)
                text = delivery_feedback(error)
                self.assertTrue(text.startswith(f"({CONFLICT}) "))
                self.assertIn(term, text.lower())
                self.assertNotRegex(text[len(CONFLICT) + 2 :], r"[<>*_]")
        self.assertEqual(
            delivery_feedback(UserError("other_problem")), "(other_problem)"
        )
        self.assertEqual(
            delivery_feedback(ValueError(CONFLICT + "_extra")), f"({CONFLICT}_extra)"
        )
        self.assertEqual(
            delivery_feedback(RuntimeError(CONFLICT + " /private/secret")),
            "(RuntimeError)",
        )

    def test_only_the_exact_sdk_checksum_code_can_contain_digits(self):
        self.assertEqual(user_problem(UserError("sha256_mismatch")), "sha256_mismatch")
        for code in (
            "sha256_mismatch_more", "sha256_mismatch 12345",
            "sha256_mismatch:/private/file", "sha256_mismatch\n",
            "account_12345", "token_123abc", "sha512_mismatch",
        ):
            with self.subTest(code=code):
                self.assertEqual(user_problem(UserError(code)), "UserError")
        self.assertEqual(user_problem(ValueError("sha256_mismatch")), "ValueError")

    def test_review_remains_a_code_for_web_and_has_localized_advice_for_people(self):
        from module.user_client import delivery_feedback

        for locale, term in (
            (language.Language.EN, "paused"),
            (language.Language.ZH, "逐条核对"),
            (language.Language.RU, "приостановлена"),
            (language.Language.UA, "призупинено"),
        ):
            with self.subTest(locale=locale), patch.object(language, "_language", locale):
                error = UserError("send_review")
                self.assertEqual(user_problem(error), "send_review")
                self.assertIn(term, delivery_feedback(error))
        self.assertEqual(delivery_feedback(UserError("send_review_more")), "(send_review_more)")

    async def test_config_failure_keeps_code_and_cursor(self):
        cfg = NS(
            upload_telegram_chat_id=-100002,
            last_read_message_id=3,
            end_message_id=3,
            limit=0,
            follow=False,
        )
        app = NS(
            is_running=True,
            download_failed=False,
            chat_download_config={-100001: cfg},
            task_registry=NS(attach=lambda node, _: setattr(node, "web_job", NS(history=None))),
        )
        with (
            patch.object(md, "app", app),
            patch.object(md, "download_chat_task", side_effect=UserError(CONFLICT)),
            patch.object(md.logger, "warning") as log,
            patch.object(language, "_language", language.Language.ZH),
        ):
            await md.download_all_chat(NS())
        self.assertEqual(cfg.node.web_job.error, CONFLICT)
        self.assertEqual(cfg.last_read_message_id, 3)
        self.assertTrue(app.download_failed)
        self.assertIn("投递记录", log.call_args.args[-1])

    async def test_bot_edits_only_the_existing_failure_reply(self):
        async def rows(*args, **kwargs):
            yield NS(id=3, media_group_id=None)

        instance = bot.DownloadBot()
        instance.is_running = True
        instance.client = NS(history=rows, get_chat=AsyncMock())
        instance.app = NS(telegram_forward_mode="copy")
        node = TaskNode(12, task_type=TaskType.Forward, task_id=5, from_user_id=11)
        node.source_id = 12
        node.reply_message_id = 123
        node.web_job = NS()
        instance.add_task_node(node)
        message = NS(text="/forward src dst 3 3", from_user=NS(id=11))
        client = NS(edit_message_text=AsyncMock(), send_message=AsyncMock())
        node.pending_retry_ids = set(range(8, 40))
        with (
            patch.object(bot, "_bot", instance),
            patch.object(bot.logger, "warning") as log,
            patch.object(bot, "get_forward_task_node", return_value=node),
            patch.object(bot, "forward_range", side_effect=UserError(CONFLICT)),
            patch.object(language, "_language", language.Language.ZH),
        ):
            await bot.forward_message_impl(client, message, False)
        client.edit_message_text.assert_awaited_once()
        client.send_message.assert_not_awaited()
        self.assertEqual(node.web_job.error, CONFLICT)
        chat, reply, text = client.edit_message_text.await_args.args
        self.assertEqual((chat, reply), (11, 123))
        # The reply may not arrive. This task has no other record of them.
        self.assertEqual(log.call_args.args[-1], list(range(8, 40)))
        self.assertIn("#8, #9", text)
        self.assertIn("+12", text)
        self.assertIn(CONFLICT, text)
        self.assertIn("投递记录", text)
