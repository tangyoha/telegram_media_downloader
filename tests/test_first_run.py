"""First launch must not assume a trusted LAN or an empty upgrade directory."""

import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from module.app import Application
from module import first_run
from module.web import create_web_app
from module.web_login import Controller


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
        first_run.prepare(self.root, self.root, {})
        app = Application(str(self.cfg), str(self.data), "test", runtime=False)
        app.load_config()
        output = StringIO()
        with (
            patch.dict(os.environ, {}, clear=True),
            redirect_stdout(output),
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


class DesktopSetupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = self.root / "config.yaml"
        self.data = self.root / "data.yaml"
        first_run.prepare(self.root, self.root, {}, desktop=True)
        self.app = self.load()
        self.original = self.cfg.read_bytes()
        self.initial = self.app.web_login_secret
        self.setup = first_run.desktop_setup(self.app, desktop=True)
        self.ticket = self.setup.ticket
        self.origin = first_run.address(self.app, {}).rstrip("/")
        self.server = create_web_app(Controller(self.app), setup=self.setup)
        self.http = self.server.test_client()

    def load(self) -> Application:
        app = Application(str(self.cfg), str(self.data), runtime=False)
        app.load_config()
        return app

    def session(self, http=None):
        return (http or self.http).get("/api/session", base_url=self.origin).json

    def post(self, body, status=200, *, http=None, url="/api/setup"):
        http = http or self.http
        response = http.post(
            url,
            json=body,
            base_url=self.origin,
            headers={"Origin": self.origin, "X-CSRF-Token": self.session(http)["csrf"]},
        )
        self.assertEqual(response.status_code, status)
        self.assertNotIn(self.ticket, response.get_data(as_text=True))
        self.assertNotIn(self.initial, response.get_data(as_text=True))
        return response.json

    def test_only_auto_open_gets_the_ticket_and_only_once(self):
        out = StringIO()
        with redirect_stdout(out), patch("webbrowser.open") as opened:
            first_run.announce(self.app, desktop=True, setup=self.setup)
        opened.assert_called_once_with(self.origin + "/#setup/" + self.ticket, new=2)
        self.assertNotIn(self.ticket, out.getvalue())
        self.assertNotIn(self.initial, out.getvalue())
        self.assertNotIn(self.initial, opened.call_args.args[0])
        self.assertNotIn(self.ticket.encode(), self.original)
        self.assertTrue(self.session()["setupPending"])
        self.assertNotIn("setup", self.session())
        self.post({"password": "not-owner"}, 403)
        self.post({"ticket": "no"}, 403)
        before = self.session()["csrf"]
        claimed = self.post({"ticket": self.ticket})
        self.assertTrue(claimed["setup"])
        self.assertFalse(claimed["authenticated"])
        self.assertNotEqual(before, claimed["csrf"])
        self.assertTrue(self.session()["setup"])
        other = self.server.test_client()
        self.post({"ticket": self.ticket}, 403, http=other)
        self.post({"password": "not-owner"}, 403, http=other)
        self.assertNotIn("setup", self.session(other))
        for endpoint in ("state", "settings", "tasks"):
            r = self.http.get("/api/" + endpoint, base_url=self.origin)
            self.assertEqual(r.status_code, 401)
        self.assertEqual(self.cfg.read_bytes(), self.original)

    def test_password_commits_once_and_works_immediately_and_after_restart(self):
        claimed = self.post({"ticket": self.ticket})
        for bad in (
            "",
            12345678,
            " " * 10,
            "123456🔐",
            "secret\n123",
            "x" * 1025,
            "\ud800" * 8,
        ):
            self.post({"password": bad}, 400)
        self.post({"password": "test-1234", "web_host": "0.0.0.0"}, 403)
        self.assertEqual(self.original, self.cfg.read_bytes())
        password = '12345🔐"密'
        session = self.post({"password": password})
        self.assertTrue(session["authenticated"])
        self.assertNotEqual(session["csrf"], claimed["csrf"])
        self.assertNotIn("setup", self.session())
        self.assertEqual(self.app.web_login_secret, password)
        self.assertNotIn(self.initial.encode(), self.cfg.read_bytes())
        self.assertNotIn("web_setup_pending", self.app.config)
        self.post({"ticket": self.ticket}, 403)
        self.post({"password": "replace-it"}, 403)
        other = self.server.test_client()
        self.post({"password": self.initial}, 401, http=other, url="/api/unlock")
        self.post({"password": password}, http=other, url="/api/unlock")
        fresh = self.load()
        self.assertEqual(fresh.web_login_secret, password)
        self.assertIsNone(first_run.desktop_setup(fresh, desktop=True))
        self.assertEqual(
            set(fresh.config),
            {"chat", "enable_web", "web_host", "web_port", "web_login_secret"},
        )

    def test_expiry_restart_manual_unlock_and_stale_link(self):
        self.post({"ticket": self.ticket})
        self.setup.expires = 0
        self.assertNotIn("setup", self.session())
        self.post({"password": "new-password"}, 403)
        self.post({"ticket": self.ticket}, 403)
        first_run.prepare(self.root, self.root, {}, desktop=True)
        self.assertEqual(self.original, self.cfg.read_bytes())
        restarted = first_run.desktop_setup(self.load(), desktop=True)
        self.assertNotEqual(restarted.ticket, self.ticket)
        self.post({"password": self.initial}, url="/api/unlock")
        self.assertIsNone(first_run.desktop_setup(self.load(), desktop=True))
        self.assertEqual(self.initial, self.load().web_login_secret)

    def test_disk_error_can_retry_without_another_ticket(self):
        self.post({"ticket": self.ticket})
        with patch("module.config_store.atomic_yaml", side_effect=PermissionError):
            response = self.post({"password": "new-password"}, 500)
        self.assertEqual(response["error"], "setup_write_failed")
        self.assertEqual(self.cfg.read_bytes(), self.original)
        self.assertFalse(self.session()["authenticated"])
        self.assertTrue(self.post({"password": "retry-password"})["authenticated"])
        self.assertEqual(self.load().web_login_secret, "retry-password")

    def test_external_edits_win(self):
        self.post({"ticket": self.ticket})
        edited = self.original.replace(self.initial.encode(), b"my-own-password")
        self.cfg.write_bytes(edited)
        self.post({"password": "new-password"}, 409)
        self.assertEqual(self.cfg.read_bytes(), edited)
        self.assertIsNone(first_run.desktop_setup(self.load(), desktop=True))
        self.assertFalse(self.session()["authenticated"])

    def test_two_tabs_cannot_overwrite_each_other(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        session = self.post({"ticket": self.ticket})
        admin = self.server.extensions["tmd_admin"]
        owner = self.setup.owner
        ready = Barrier(2)

        def submit(password: str) -> int:
            tab = self.server.test_client()
            tab.set_cookie(admin.cookie, owner, domain="127.0.0.1")
            ready.wait(timeout=5)
            return tab.post(
                "/api/setup",
                json={"password": password},
                base_url=self.origin,
                headers={"Origin": self.origin, "X-CSRF-Token": session["csrf"]},
            ).status_code

        passwords = ["first-password", "second-password"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, passwords))
        self.assertCountEqual(results, [200, 403])
        self.assertEqual(self.load().web_login_secret, passwords[results.index(200)])

    def test_browser_disabled_installs_keep_existing_generation(self):
        root = self.root / "unattended"
        root.mkdir()
        first_run.prepare(root, root, {"TMD_NO_BROWSER": "1"}, desktop=True)
        config = (root / "config.yaml").read_text(encoding="utf-8")
        self.assertNotIn("web_setup_pending", config)
        self.assertRegex(config, 'web_login_secret: "[a-zA-Z0-9]{8}"')

    def test_no_setup_on_legacy_headless_or_network_installations(self):
        self.assertIsNone(first_run.desktop_setup(self.app, desktop=False))
        for flag in ("TMD_NO_BROWSER", "TMD_CONTAINER"):
            with patch.dict(os.environ, {flag: "1"}):
                self.assertIsNone(first_run.desktop_setup(self.app, desktop=True))
        self.app.web_host = "0.0.0.0"
        self.assertIsNone(first_run.desktop_setup(self.app, desktop=True))
        self.server = create_web_app(Controller(self.app), setup=self.setup)
        self.post({"ticket": self.ticket}, 403, http=self.server.test_client())
        self.cfg.write_bytes(self.original.split(b"web_setup_pending:")[0])
        self.assertIsNone(first_run.desktop_setup(self.load(), desktop=True))

    def test_setup_obeys_origin_and_csrf(self):
        for headers in (
            {"Origin": self.origin},
            {"Origin": "http://other.test", "X-CSRF-Token": self.session()["csrf"]},
            {
                "Origin": self.origin,
                "X-CSRF-Token": self.session()["csrf"],
                "X-Forwarded-For": "127.0.0.1",
            },
        ):
            r = self.http.post(
                "/api/setup",
                json={"ticket": self.ticket},
                base_url=self.origin,
                headers=headers,
            )
            self.assertEqual(r.status_code, 403)
        self.assertTrue(self.post({"ticket": self.ticket})["setup"])
