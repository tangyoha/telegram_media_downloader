"""The first Pyrogram import must also work before the application starts."""

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


class PyrogramLoopTests(unittest.TestCase):
    def check_import(self, script):
        result = subprocess.run(
            [
                sys.executable,
                "-Werror::DeprecationWarning",
                "-c",
                textwrap.dedent(script),
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Exception ignored in atexit", result.stderr)

    def test_import_with_no_loop_and_after_explicit_clear(self):
        self.check_import(
            """
            import asyncio
            import warnings
            from unittest.mock import patch
            from module import pyrogram_compat as compat

            assert not asyncio.get_event_loop().is_closed()
            asyncio.set_event_loop(None)
            with patch("atexit.register") as register:
                compat._prepare_loop()
                owned = asyncio.get_event_loop()
                callback, *args = register.call_args.args
                async def during_run():
                    callback(*args)
                    assert asyncio.get_running_loop() is owned
                owned.run_until_complete(during_run())
                callback(*args)
                assert owned.is_closed()
                callback(*args)

            def unexpected():
                warnings.warn("unrelated deprecation", DeprecationWarning)

            with patch("asyncio.get_event_loop", unexpected):
                try:
                    compat._prepare_loop()
                except DeprecationWarning as warning:
                    assert str(warning) == "unrelated deprecation"
                else:
                    raise AssertionError("lost an unrelated warning")
            """
        )

    def test_import_preserves_idle_and_running_loops(self):
        self.check_import(
            """
            import asyncio
            from unittest.mock import patch

            caller = asyncio.new_event_loop()
            asyncio.set_event_loop(caller)
            try:
                with patch("asyncio.new_event_loop", side_effect=AssertionError):
                    from module import pyrogram_compat as compat
                assert asyncio.get_event_loop() is caller
                async def check():
                    with patch("asyncio.get_event_loop", side_effect=AssertionError):
                        compat._prepare_loop()
                    assert asyncio.get_running_loop() is caller
                caller.run_until_complete(check())
            finally:
                caller.close()
            """
        )

    def test_import_on_a_worker_thread(self):
        self.check_import(
            """
            import asyncio
            from concurrent.futures import ThreadPoolExecutor

            def load():
                from module.pyrogram_compat import pyrogram
                return asyncio.get_event_loop()

            with ThreadPoolExecutor(1) as executor:
                assert not executor.submit(load).result().is_closed()
            """
        )
