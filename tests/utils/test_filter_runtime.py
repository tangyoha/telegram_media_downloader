"""Runtime guards and independent validation of download rules."""

import unittest
from unittest.mock import patch

from module.filter import Filter
from utils.meta_data import MetaData


class FilterRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = Filter()

    def test_landscape_rule_keeps_scanning_after_text_and_missing_dimensions(
        self,
    ) -> None:
        rule = "media_type == 'video' && media_height > 0 && media_width / media_height > 1"
        self.assertEqual(self.rules.validate_rule(rule), (True, None))
        for message, failed_clause in (
            (MetaData(message_id=8), "media_type == 'video'"),
            (MetaData(media_type="video", media_height=0), "media_height > 0"),
            (
                MetaData(media_type="video", media_height=480),
                "media_width / media_height > 1",
            ),
            (MetaData(media_type="video", media_width=640, media_height=480), ""),
        ):
            with self.subTest(clause=failed_clause):
                self.rules.set_meta_data(message)
                self.assertEqual(self.rules.exec(rule), not failed_clause)
                self.assertEqual(self.rules.filter.failed_clause, failed_clause)

    def test_topics_are_only_narrowed_when_no_other_can_match(self) -> None:
        for rule, topics in (
            ("topic_id == 5", {5}),
            ("(topic_id == 5 or message_thread_id == 7) and file_size > 1GB", {5, 7}),
            ("topic_id == 5 and message_date >= 2024-01-02 03:04:05", {5}),
            ("topic_id == 5 or file_size > 1GB", set()),
            ("topic_id != 5", set()),
            ("topic_id >= 5 and topic_id <= 7", set()),
            ("topic_id == 3 or topic_id / 2 == 5", set()),
            ("topic_id == 5 == file_size > 1", set()),
            ("file_size > 1", set()),
            ("", set()),
        ):
            with self.subTest(rule=rule):
                self.assertEqual(self.rules.topics(rule), topics)

    def test_short_circuit_skips_nested_matches_and_resumes_at_next_operator(
        self,
    ) -> None:
        self.rules.set_meta_data(MetaData(message_id=9, message_caption="private"))
        for disjunction, conjunction in (("||", "&&"), ("or", "and")):
            with self.subTest(operator=disjunction):
                match = "caption == r'.*'"
                with patch("module.filter.re.fullmatch") as fullmatch:
                    self.assertTrue(
                        self.rules.exec(
                            f"id == 8 {conjunction} ({match} {disjunction} {match}) "
                            f"{disjunction} id == 9"
                        )
                    )
                    self.assertFalse(
                        self.rules.exec(
                            f"(id == 9 {disjunction} {match} {conjunction} {match}) "
                            f"{conjunction} id == 8"
                        )
                    )
                    self.assertEqual(self.rules.filter.failed_clause, "id == 8")
                    fullmatch.assert_not_called()

    def test_missing_arithmetic_and_zero_denominators_only_fail_their_clause(
        self,
    ) -> None:
        self.rules.set_meta_data(
            MetaData(message_id=9, media_width=640, media_height=0)
        )
        for clause in (
            "media_width / media_height != 1",
            "1 + media_width / (id - 9) > 0",
            "-media_duration < 0",
            "media_duration * 2 == 0",
            "caption + '!' == '!'",
        ):
            with self.subTest(clause=clause):
                self.assertEqual(self.rules.validate_rule(clause), (True, None))
                self.assertFalse(self.rules.exec(clause))
                self.assertEqual(self.rules.filter.failed_clause, clause)
                self.assertTrue(self.rules.exec(f"{clause} || id == 9"))
                self.assertEqual(self.rules.filter.failed_clause, "")

    def test_preflight_still_checks_skipped_branches_without_touching_message(
        self,
    ) -> None:
        self.rules.set_meta_data(MetaData(message_id=9, message_caption="private"))
        failed = "(caption == 'public' || id == 8)"
        self.assertFalse(self.rules.exec(f"id > 0 && {failed} && id > 10"))
        for rule in (
            "id == 8 || 1 / 0 > 0",
            "id != 8 && unknown == 1",
            "id == 8 or caption == r'['",
            "id != 8 and caption > 0",
            "id != 8 && media_height",
        ):
            with self.subTest(rule=rule):
                self.assertFalse(self.rules.validate_rule(rule)[0])
        self.assertEqual(self.rules.filter.failed_clause, failed)
        self.assertTrue(self.rules.exec("id == 9 && caption == 'private'"))

    def test_syntax_error_in_skipped_branch_does_not_affect_next_rule(self) -> None:
        self.rules.set_meta_data(MetaData(message_id=9))
        with self.assertRaises(ValueError):
            self.rules.exec("id == 9 || (id == 8")
        self.assertTrue(self.rules.exec("id == 9"))
