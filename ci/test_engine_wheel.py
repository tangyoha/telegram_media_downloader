"""Exercise PyPI propagation and CI source policy without talking to the registry."""

import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import engine_wheel as engine


class Response(io.BytesIO):
    status = 200

    def __init__(self, obj):
        super().__init__(json.dumps(obj).encode())


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.version = "1.2.3"
        self.files = [
            dict(filename=f"tmd_grammers-{self.version}-py3-none-{tag}.whl", yanked=False)
            for tag in engine.PLATFORMS
        ]
        self.assertEqual(len(self.files), 5)
        self.open = self.enterContext(patch.object(engine, "build_opener")).return_value.open
        self.sleep = self.enterContext(patch.object(engine.time, "sleep"))
        self.enterContext(patch.object(engine, "print", create=True))

    def release(self, limit=5):
        return Response(dict(
            info=dict(name="tmd-grammers", version=self.version),
            urls=[dict(f, digests={"sha256": "a" * 64}) for f in self.files[:limit]],
        ))

    def index(self, limit=5, digest="a" * 64):
        return Response(dict(
            name="tmd-grammers",
            versions=["1.2.2"] + ([self.version] if limit else []),
            files=[dict(f, hashes={"sha256": digest}) for f in self.files[:limit]],
        ))

    @staticmethod
    def error(status):
        return HTTPError("https://pypi.org/", status, "test", {}, None)

    def select(self, responses, *, pr=True):
        self.open.side_effect = responses
        return engine.select_source(self.version, pull_request=pr)

    def test_docker_context_includes_the_pinned_linux_wheels(self):
        rules = (engine.ROOT / ".dockerignore").read_text("utf-8").splitlines()
        version = engine.pinned_version()
        for tag in engine.PLATFORMS:
            if tag.startswith("manylinux"):
                self.assertIn(f"!wheelhouse/tmd_grammers-{version}-py3-none-{tag}.whl", rules)

    def test_only_an_unpublished_pr_can_select_a_candidate(self):
        self.assertEqual(self.select([self.error(404), self.index(0)]), "candidate")
        self.sleep.assert_not_called()
        self.assertEqual(self.select([
            self.error(404), self.index(0), self.release(), self.index(),
        ], pr=False), "pypi")
        self.sleep.assert_called_once()

    def test_both_endpoints_must_be_ready_in_the_same_attempt(self):
        responses = [
            self.release(1), self.index(), self.release(), self.index(4),
            self.error(404), self.index(0), self.release(), self.index(),
        ]
        self.assertEqual(self.select(responses), "pypi")
        self.assertEqual(self.sleep.call_count, 3)

    def test_index_visibility_prevents_subsequent_fallback(self):
        responses = [
            self.error(404), self.index(1), self.error(404), self.index(0),
            self.release(), self.index(),
        ]
        self.assertEqual(self.select(responses), "pypi")
        self.assertEqual(self.sleep.call_count, 2)

    def test_transient_errors_recover_but_missing_project_is_not_evidence(self):
        responses = [
            self.error(429), self.error(503), TimeoutError(),
            self.error(404), self.error(404), self.release(), self.index(),
        ]
        self.assertEqual(self.select(responses), "pypi")
        self.assertEqual(self.sleep.call_count, 4)

    def test_missing_target_is_reported_after_bounded_retries(self):
        responses = [r for _ in range(10) for r in (self.release(), self.index(4))]
        with self.assertRaisesRegex(RuntimeError, self.files[-1]["filename"]):
            self.select(responses)
        self.assertGreater(self.sleep.call_count, 0)
        self.assertLess(self.sleep.call_count, 10)

    def test_no_retry_or_fallback_for_invalid_release_or_metadata(self):
        self.assertIsNone(engine._NoRedirects().redirect_request())
        for responses in (
            [self.error(302)],
            [self.error(403)],
            [Response(None)],
            [self.error(404), Response({})],
            [self.release(), self.index(digest="0" * 64)],
            [self.release(), self.index(digest="bad")],
            [self.release(), Response({"name": "other", "files": []})],
        ):
            with self.assertRaises(RuntimeError):
                self.select(responses)
        self.files[0]["yanked"] = True
        with self.assertRaisesRegex(RuntimeError, "withdrawn"):
            self.select([self.release()])
        self.files[0] = self.files[1]
        with self.assertRaisesRegex(RuntimeError, "Duplicate"):
            self.select([self.error(404), self.index()])
        self.sleep.assert_not_called()

    def test_invalid_or_ambiguous_version_pin_is_rejected_before_network(self):
        for pin in ("tmd-grammers>=1.2.3", "tmd-grammers==1.2.3\nother==1.0", ""):
            with patch.object(engine.Path, "read_text", return_value=pin):
                with self.assertRaisesRegex(RuntimeError, "exact engine pin"):
                    engine.pinned_version()
        self.open.assert_not_called()

    def test_matrix_never_reselects_or_builds_a_candidate_on_a_non_pr(self):
        with patch.object(engine, "build") as build, patch.dict(os.environ):
            for event in ("push", "workflow_dispatch", "workflow_call", "pull_request"):
                os.environ["GITHUB_EVENT_NAME"] = event
                os.environ["ENGINE_SOURCE"] = "pypi"
                engine.prepare()
                os.environ["ENGINE_SOURCE"] = ""
                with self.assertRaises(SystemExit):
                    engine.prepare()
                os.environ["ENGINE_SOURCE"] = "candidate"
                if event != "pull_request":
                    with self.assertRaises(SystemExit):
                        engine.prepare()
            build.assert_not_called()
            engine.prepare()
            build.assert_called_once()
        self.open.assert_not_called()
