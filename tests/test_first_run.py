"""First launch must not assume a trusted LAN or an empty upgrade directory."""

import os
from pathlib import Path
import tempfile
import unittest

from module.app import Application
from module import first_run


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = self.root / "config.yaml"
        self.data = self.root / "data.yaml"

    def test_empty_install_is_ready_for_local_web(self):
        first_run.prepare(self.root, self.root, {})
        app = Application(str(self.cfg), str(self.data), "test", runtime=False)
        app.load_config()
        self.assertEqual(app.web_host, "127.0.0.1")
        self.assertTrue(app.enable_web)
        self.assertRegex(app.web_login_secret, r"^[A-Za-z0-9]{8}$")
        self.assertFalse(app.chat_download_config)
        self.assertEqual(self.data.read_text(encoding="utf-8"), "ids_to_retry: []\n")
        if os.name == "posix":
            self.assertEqual(self.cfg.stat().st_mode & 0o077, 0)
        before = (self.cfg.read_bytes(), self.data.read_bytes())
        first_run.prepare(self.root, self.root, {})
        self.assertEqual((self.cfg.read_bytes(), self.data.read_bytes()), before)

    def test_do_not_reinitialize_incomplete_upgrade_or_invalid_config(self):
        from module.config_yaml import ConfigError

        for name in (
            "sessions/media_downloader.session",
            "sessions/user-v2.db",
            "data.yaml",
            "bot.yaml",
        ):
            with self.subTest(name=name):
                file = self.root / name
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"keep me")
                with self.assertRaises(ConfigError):
                    first_run.prepare(self.root, self.root, {})
                self.assertFalse(self.cfg.exists())
                self.assertEqual(file.read_bytes(), b"keep me")
                file.unlink()
        for raw in (b"", b"broken: [", b"enable_web: false\n"):
            self.cfg.write_bytes(raw)
            first_run.prepare(self.root, self.root, {})
            self.assertEqual(self.cfg.read_bytes(), raw)
            self.assertFalse(self.data.exists())

    def test_bridge_uses_the_container_port_and_reports_the_browser_port(self):
        folder = self.root / "settings"
        folder.mkdir()
        env = dict(
            TMD_WEB_INTERNAL_PORT="8050",
            TMD_WEB_PUBLISHED_PORT="15000",
            TMD_CONTAINER="1",
        )
        first_run.prepare(self.root, folder, env)
        app = Application(
            str(folder / self.cfg.name),
            str(folder / self.data.name),
            "test",
            runtime=False,
        )
        app.load_config()
        self.assertEqual(("0.0.0.0", 8050), (app.web_host, app.web_port))
        self.assertEqual(first_run.address(app, env), "http://127.0.0.1:15000/")
        self.assertFalse(self.cfg.exists())
        self.assertFalse(self.data.exists())

    def test_windows_shortcut_never_adopts_a_foreign_working_directory(self):
        from tools.windows_entry import working_directory

        target = self.root / "下载工具 & TMD" / "tdl.exe"
        target.parent.mkdir()
        self.assertEqual(
            working_directory(target, self.root, {}), target.parent.resolve()
        )
        self.cfg.write_bytes(b"old")
        with self.assertRaises(SystemExit):
            working_directory(target, self.root, {})
        self.assertEqual(self.cfg.read_bytes(), b"old")
        self.assertEqual(
            working_directory(target, self.root, {"TMD_CONFIG_DIR": str(self.root)}),
            self.root,
        )

    def test_windows_opens_only_local_address_with_no_credentials(self):
        import contextlib
        import io
        from unittest.mock import patch

        first_run.prepare(self.root, self.root, {})
        app = Application(str(self.cfg), str(self.data), "test", runtime=False)
        app.load_config()
        output = io.StringIO()
        with (
            patch.dict(os.environ, {}, clear=True),
            contextlib.redirect_stdout(output),
            patch("webbrowser.open") as open_tab,
        ):
            first_run.announce(app, desktop=True)
            expected = f"http://127.0.0.1:{app.web_port}/"
            open_tab.assert_called_once_with(expected, new=2)
            self.assertIn(expected, output.getvalue())
            self.assertIn("web_login_secret", output.getvalue())
            self.assertNotIn(app.web_login_secret, output.getvalue())
            open_tab.reset_mock()
            for host, target in (
                ("::1", "[::1]"),
                ("127.0.0.2", "127.0.0.2"),
                ("localhost", "localhost"),
                ("0.0.0.0", "127.0.0.1"),
            ):
                with self.subTest(host=host):
                    app.web_host = host
                    first_run.announce(app, desktop=True)
                    url = f"http://{target}:{app.web_port}/"
                    self.assertIn(url, output.getvalue())
                    open_tab.assert_called_once_with(url, new=2)
                    open_tab.reset_mock()
            first_run.announce(app, desktop=False)
            app.web_public_origin = "https://example.org"
            first_run.announce(app, desktop=True)
            open_tab.assert_not_called()
