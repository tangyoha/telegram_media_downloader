"""Exercise Flask, the real controller and YAML store without a Telegram account."""

import asyncio
import json
import time
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock

from module.app import Application
from module.web import _WebHTTPServer, create_web_app
from module.web_login import Controller, WebError
from module.web_security import policy
from module.web_settings import apply_patch, settings
from module.config_store import Conflict
from module.config_yaml import ConfigError, config_yaml, configured_proxy
from module.user_client import LoginRequired

BASE = """# keep this
enable_web: true
web_port: 80
web_login_secret: local-only-secret
"""
AUTH = "api_id: 18\napi_hash: " + "b" * 32 + "\n"


class Files:
    def make(self, src=BASE):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "config.yaml"
        path.write_bytes(src.encode())
        app = Application(str(path), str(root / "data.yaml"), runtime=False)
        app.load_config()
        return app, path


class WebConfigTests(Files, unittest.TestCase):
    def test_eight_character_minimum_only_applies_when_changing_web_password(self):
        app, path = self.make(BASE.replace("local-only-secret", "short"))
        controller = Controller(app)
        controller.phase = "connected"
        http = create_web_app(controller).test_client()
        csrf = http.get("/api/session").json["csrf"]
        response = http.post(
            "/api/unlock",
            json={"password": "short"},
            headers={"Origin": "http://localhost", "X-CSRF-Token": csrf},
        )
        self.assertTrue(response.json["authenticated"])

        def change(password):
            return controller.change(
                {"revision": settings(app)["revision"], "patch": {"webSecret": password}}
            )

        before = path.read_bytes()
        change("")
        for password in ("1234567", "123456🔐"):
            with self.subTest(password=password), self.assertRaisesRegex(
                ConfigError, "short_web_secret"
            ):
                change(password)
        self.assertEqual(path.read_bytes(), before)
        for password in ("12345678", "1234567🔐"):
            with self.subTest(password=password):
                saved = change(password)
                self.assertTrue(saved["restart"])
                self.assertNotIn(password, json.dumps(saved, ensure_ascii=False))
                self.assertEqual(config_yaml().load(path)["web_login_secret"], password)
                self.assertEqual(app.web_login_secret, "short")

    def test_legacy_silent_video_flag_is_preserved_but_not_offered(self):
        for flag in ("", "true", "false"):
            with self.subTest(flag=flag):
                line = f"drop_no_audio_video: {flag}  # legacy\n" if flag else ""
                app, path = self.make(BASE + line)
                self.assertEqual(app.drop_no_audio_video, flag == "true")
                data = settings(app)
                self.assertNotIn("dropSilent", data["settings"])
                self.assertNotIn("drop_no_audio_video", data["yaml"])
                with self.assertRaises(ConfigError):
                    app.store.change(
                        path, data["revision"], lambda doc: apply_patch(doc, {"dropSilent": True})
                    )
                self.assertEqual(path.read_text(), BASE + line)
                app.store.change(
                    path, data["revision"], lambda doc: apply_patch(doc, {"txt": True})
                )
                saved = path.read_text()
                self.assertIn("enable_download_txt: true", saved)
                self.assertEqual(
                    [s for s in saved.splitlines() if s.startswith("drop_no_audio_video:")],
                    line.splitlines(),
                )

    def test_telegram_cleanup_is_opt_in_and_independent_of_cloud(self):
        app, path = self.make()
        doc, _ = app.store.read(path)
        self.assertTrue(settings(app)["settings"]["keep"])
        self.assertNotIn("after_upload_telegram_delete", path.read_text())
        apply_patch(doc, {"keep": True, "txt": True})
        self.assertNotIn("after_upload_telegram_delete", doc)
        app.update_config()
        self.assertNotIn("after_upload_telegram_delete", path.read_text())
        apply_patch(doc, {"keep": False})
        self.assertIs(doc["after_upload_telegram_delete"], True)
        self.assertNotIn("upload_drive", doc)
        apply_patch(doc, {"keep": True})
        self.assertIs(doc["after_upload_telegram_delete"], False)
        self.assertNotIn("upload_drive", doc)

    def test_cli_login_matches_application_routes(self):
        import sys
        from tmd_grammers import login

        _, path = self.make()
        for proxy in (
            "py_proxy: {scheme: socks5, hostname: 127.0.0.1, port: 7897}",
            "proxy: {}",
            "proxy: {proxy_type: 2, addr: localhost, port: '7897'}",
            "proxy: null",
            "proxy: {scheme: http, hostname: '[::1]', port: 80}",
        ):
            path.write_text(proxy, encoding="utf-8")
            route = configured_proxy(config_yaml().load(proxy)) or None
            with patch.object(sys, "argv", ["login", "--config", str(path)]), patch.object(
                login, "login"
            ) as actual, patch("builtins.print"):
                login.main()
                actual.assert_called_once_with(None, path, proxy=route)
        path.write_text(
            "proxy: {}\npy_proxy: {proxy_type: 2, addr: localhost, port: 1234}",
            encoding="utf-8",
        )
        with patch.object(sys, "argv", ["login", "--config", str(path)]), patch.object(
            login, "login"
        ) as actual, self.assertRaises(SystemExit):
            login.main()
        actual.assert_not_called()

    @patch("module.web_settings.aligo_available", return_value=False)
    def test_aligo_unavailable_keeps_existing_settings_repairable(self, _):
        app, path = self.make()
        controller = Controller(app)
        controller.phase = "connected"
        snapshot = controller.configuration()
        self.assertFalse(snapshot["settings"]["aligoAvailable"])
        with self.assertRaisesRegex(ConfigError, "aligo_unavailable"):
            controller.change(
                dict(
                    revision=snapshot["revision"],
                    patch=dict(drive=True, adapter="aligo", remote="/files"),
                )
            )
        self.assertEqual(path.read_text(), BASE)

        old = BASE + (
            "upload_drive:\n  upload_adapter: aligo\n  enable_upload_file: true\n"
            "  remote_dir: /files\n  after_upload_file_delete: true\n"
        )
        path.write_text(old, encoding="utf8")
        app.load_config()
        doc, _ = app.store.read(path)
        apply_patch(doc, {"txt": True})
        self.assertEqual(doc["upload_drive"]["upload_adapter"], "aligo")
        apply_patch(doc, {"drive": False})
        with self.assertRaisesRegex(ConfigError, "aligo_unavailable"):
            apply_patch(doc, {"drive": True})
        apply_patch(doc, {"drive": True, "adapter": "rclone", "remote": "test:/ok"})
        self.assertEqual(doc["upload_drive"]["upload_adapter"], "rclone")

    @patch("module.web_settings.aligo_available", return_value=True)
    def test_installed_aligo_can_be_selected(self, _):
        doc = {}
        apply_patch(doc, dict(drive=True, adapter="aligo", remote="/files"))
        self.assertTrue(doc["upload_drive"]["enable_upload_file"])

    def test_unknown_media_is_rejected_before_a_checkpoint(self):
        app, path = self.make()
        raw = "chat: [{chat_id: 123, last_read_message_id: 8}]\nmedia_types: [videos]\n"
        path.write_text(raw, encoding="utf8")
        with self.assertRaisesRegex(ConfigError, "media_types"):
            app.load_config()
        self.assertEqual(path.read_text(encoding="utf8"), raw)
        self.assertFalse(Path(app.app_data_file).exists())
        app.assign_config(dict(chat=[], media_types=[]))
        self.assertEqual(app.media_types, [])

    def test_legacy_and_auto_limits(self):
        for schedule, maximum, wanted in (
            ("priority", None, 4),
            ("priority", 9, 4),
            ("priority", 2, 2),
            ("single", 4, 1),
        ):
            app, _ = self.make()
            old = dict(
                telegram_backend="pyrogram",
                download_engine="python",
                telegram_schedule=schedule,
                max_concurrent_transmissions=18,
            )
            if maximum:
                old["max_download_task"] = maximum
            app.assign_config(old)
            self.assertEqual(
                (app.max_download_task, app.max_concurrent_transmissions), (wanted, 8)
            )
            self.assertNotIn("media_types", app.config)
            self.assertEqual(app.telegram_backend, "rust_ipc")
        proxy = {
            "hostname": "gateway.internal",
            "scheme": "http",
            "port": 80,
            "username": "a",
            "password": "b",
        }
        alias = dict(
            proxy_type=3, addr="gateway.internal", port="80", username="a", password="b"
        )
        self.assertEqual(configured_proxy(dict(proxy=proxy, py_proxy=alias)), proxy)
        for bad in [
            dict(proxy=proxy, py_proxy={**alias, "port": 88}),
            dict(proxy={**proxy, "scheme": "socks4"}),
            dict(proxy={**alias, "hostname": "other"}),
            dict(proxy={**proxy, "password": "b\r\n"}),
        ]:
            with self.assertRaises(ConfigError):
                configured_proxy(bad)

    def test_schedule_shows_lookahead_and_connection_limits(self):
        for values, expected, automatic in (
            ("", 4, True),
            ("telegram_schedule: single\nmax_download_task: 6\n", 1, False),
            ("max_download_task: 2\n", 2, False),
        ):
            app, path = self.make(BASE + values)
            view = settings(app)["settings"]
            self.assertEqual(view["autoSchedule"], automatic)
            self.assertEqual(view["prefetchLimit"], expected)
            self.assertEqual(view["connectionLimit"], 8)
            for key in ("prefetchLimit", "connectionLimit"):
                with self.assertRaises(ConfigError):
                    apply_patch({}, {key: 64})
            self.assertIn("同时下载 1 个文件", view["limits"])
            self.assertIn(f"最多预取 {expected} 个文件", view["limits"])
            self.assertIn("连接上限 8", view["limits"])
            self.assertEqual(path.read_text(encoding="utf-8"), BASE + values)

    def test_cursor_updates_across_source_aliases_and_reopens_with_retries(self):
        for source, alias in (("@ChannelA", "channela"), ("MiXeD", "@mixed"), ("self", "ME")):
            for legacy in (False, True):
                with self.subTest(source=source, legacy=legacy):
                    prefix, indent = ("", "") if legacy else ("chat:\n- ", "  ")
                    raw = (
                        f"{prefix}chat_id: '{source}' # keep spelling\n"
                        f"{indent}last_read_message_id: 4\n{indent}ids_to_retry: [2]\n"
                    )
                    app, path = self.make(raw)
                    rule = app.chat_download_config[source]
                    rule.finish_task = 1
                    for spelling, offset in ((source, 7), (alias, 9)):
                        if spelling == alias:
                            path.write_bytes(path.read_bytes().replace(source.encode(), alias.encode()))
                        rule.last_read_message_id = offset
                        app.update_config()
                        doc = config_yaml().load(path)
                        row = doc if legacy else doc["chat"][0]
                        self.assertEqual(row["last_read_message_id"], offset + 1)
                        self.assertIn(f"'{spelling}' # keep spelling", path.read_text())
                    app.load_config()
                    self.assertEqual(app.chat_download_config[alias].ids_to_retry, [2])
                    self.assertEqual(app.chat_download_config[alias].last_read_message_id, 10)

    def test_old_single_chat_retries_survive_manual_rewind_or_scope_change(self):
        for edit in ("last_read_message_id: 1", "last_read_message_id: 8\nlimit: 5"):
            with self.subTest(edit=edit):
                original = "chat_id: '@ChannelA'\nids_to_retry: [2]\nlast_read_message_id: 8\n"
                app, path = self.make(original)
                rule = app.chat_download_config["@ChannelA"]
                rule.finish_task = 1
                rule.last_read_message_id = 10
                path.write_text(original.replace("last_read_message_id: 8", edit), encoding="utf8")
                before = path.read_bytes()
                app.update_config()
                self.assertEqual(path.read_bytes(), before)

    def test_channel_alias_edit_keeps_original_yaml_and_retries(self):
        for source, alias in [("ME", "self"), ("ChannelA", "@channela")]:
            original = (
                f"chat:\n- chat_id: '{source}' # keep source\n"
                "  custom_tag: keep_me # keep field\n  ids_to_retry: [8]\n"
                "  last_read_message_id: 8\n  end_message_id: 11\n"
            )
            app, path = self.make(original)
            before = settings(app)
            rows = before["settings"]["chats"]
            rows[0].update(id=alias, limit="2")
            app.store.change(path, before["revision"], lambda doc: apply_patch(doc, {"chats": rows}))
            raw = path.read_text(encoding="utf8")
            self.assertIn(f"'{source}' # keep source", raw)
            self.assertIn("custom_tag: keep_me # keep field", raw)
            stored = config_yaml().load(raw)["chat"][0]
            self.assertEqual(stored["ids_to_retry"], [8])
            self.assertEqual(stored["limit"], 2)
            with self.assertRaisesRegex(ConfigError, "duplicate_channel"):
                apply_patch(config_yaml().load(raw), {"chats": [*rows, dict(rows[0], id=source)]})

    def test_no_changes_no_byte_or_mtime_change_and_only_changed_keys_merged(self):
        app, path = self.make(BASE + "future_key: preserve # untouched\n")
        initial = path.stat().st_mtime_ns, path.read_bytes()
        app.update_config()
        one = settings(app)
        app.store.change(
            path,
            one["revision"],
            lambda d: apply_patch(
                d, {"appId": "", "webSecret": "", "types": one["settings"]["types"]}
            ),
        )
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), initial)
        app.store.change(
            path, one["revision"], lambda d: apply_patch(d, {"lang": "ZH"})
        )
        with self.assertRaises(Conflict):
            app.store.change(path, one["revision"], lambda d: d.clear())
        app.update_config()
        self.assertEqual(config_yaml().load(path)["language"], "ZH")
        self.assertNotIn("file_path_prefix", path.read_text())
        self.assertIn("# untouched", path.read_text())
        self.assertEqual(
            set(config_yaml().load(path)),
            {"enable_web", "web_port", "web_login_secret", "future_key", "language"},
        )

    def test_cursor_mapped_by_id_after_reorder_and_legacy_shape_retained(self):
        app, path = self.make(
            BASE + "chat:\n- chat_id: 9\n  custom: keep\n- chat_id: 10\n"
        )
        rule = app.chat_download_config[9]
        rule.last_read_message_id = 36
        rule.finish_task = 1
        current = settings(app)
        app.store.change(
            path,
            current["revision"],
            lambda d: apply_patch(d, {"chats": current["settings"]["chats"][::-1]}),
        )
        app.update_config()
        rows = config_yaml().load(path)["chat"]
        self.assertEqual(
            rows,
            [
                {"chat_id": 10},
                {"chat_id": 9, "custom": "keep", "last_read_message_id": 37},
            ],
        )
        current = settings(app)
        path.write_bytes(path.read_bytes().replace(b": 37", b": 4"))
        with self.assertRaises(Conflict):
            app.store.change(path, current["revision"], lambda d: d.clear())
        app.update_config()
        self.assertEqual(config_yaml().load(path)["chat"][1]["last_read_message_id"], 4)
        app, path = self.make(BASE + "chat_id: 9\nlimit: 7\n")
        rule = app.chat_download_config[9]
        rule.finish_task = 1
        rule.last_read_message_id = 6
        app.update_config()
        self.assertNotIn("chat", config_yaml().load(path))
        self.assertEqual(config_yaml().load(path)["last_read_message_id"], 7)

    def test_secret_free_settings_and_no_forwarding_secret_on_host_change(self):
        app, path = self.make(
            BASE
            + AUTH
            + "py_proxy:\n  addr: gateway.test\n  proxy_type: socks5\n  port: 7080\n  username: proxy-user\n  password: proxy-pass\nfuture_key: do-not-display\n"
        )
        cfg = settings(app)
        for private in (
            "proxy-user",
            "proxy-pass",
            "do-not-display",
            "local-only-secret",
            "b" * 32,
        ):
            self.assertNotIn(private, json.dumps(cfg))
        for bad in [
            {"rclone": "any"},
            {"rclone_path": "foo"},
            {"web_trusted_proxies": []},
            {"proxy": {**cfg["settings"]["proxy"], "hostname": "other.test"}},
            {"save": "../"},
            {"types": ["unsafe"]},
            {"apiHash": "abc"},
        ]:
            with self.subTest(change=list(bad)), self.assertRaises(ConfigError):
                app.store.change(path, cfg["revision"], lambda d: apply_patch(d, bad))
        app.store.change(
            path,
            cfg["revision"],
            lambda d: apply_patch(d, {"apiHash": "", "proxy": {"scheme": "direct"}}),
        )
        self.assertNotIn("py_proxy", config_yaml().load(path))
        self.assertEqual(config_yaml().load(path)["api_hash"], "b" * 32)

    def test_crlf_and_bom_survive_successive_config_edits(self):
        app, path = self.make()
        path.write_bytes(BASE.replace("\n", "\r\n").encode("utf-8-sig"))
        for lang in ["ZH", "EN", "RU"]:
            rev = settings(app)["revision"]
            app.store.change(path, rev, lambda d: apply_patch(d, {"lang": lang}))
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf# keep this\r\n"))
            self.assertNotIn(b"\r\r", raw)
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_topic_folders_survive_web_reload(self):
        app, path = self.make(BASE + "chat: []\n")
        for mode in ("topic", "topic_title", "topic_id", None):
            value = ["chat_title", *([mode] if mode else []), "media_type"]
            view = settings(app)
            app.store.change(path, view["revision"], lambda doc: apply_patch(doc, {"dir": value}))
            app.load_config()
            self.assertEqual(settings(app)["settings"]["dir"], value)
            self.assertEqual(config_yaml().load(path)["file_path_prefix"], value)
        before = path.read_bytes()
        with self.assertRaises(ConfigError):
            app.store.change(path, settings(app)["revision"],
                             lambda doc: apply_patch(doc, {"dir": ["topic", "topic_id"]}))
        self.assertEqual(before, path.read_bytes())

    def test_flat_folder_and_trailing_format_separator_survive_reload(self):
        app, path = self.make(BASE + "chat: []\n")
        view = settings(app)
        app.store.change(
            path,
            view["revision"],
            lambda doc: apply_patch(doc, {"dir": [], "formats": {"video": "mp4, "}}),
        )
        app.load_config()
        saved = settings(app)["settings"]
        self.assertEqual(saved["dir"], [])
        self.assertEqual(app.file_path_prefix, [])
        self.assertEqual(app.file_formats["video"], ["mp4"])
        with self.assertRaises(ConfigError):
            apply_patch({}, {"name": []})
        with self.assertRaises(ConfigError):
            apply_patch({}, {"types": []})

    def test_sparse_formats_and_legacy_inactive_rule(self):
        doc = config_yaml().load(BASE)
        apply_patch(doc, {"formats": {"video": "mp4"}})
        self.assertEqual(doc["file_formats"], {"video": ["mp4"]})
        self.assertNotIn("media_types", doc)
        apply_patch(doc, {"types": ["photo", "voice"]})
        doc["file_formats"]["audio"] = []
        apply_patch(doc, {"types": ["photo", "audio"]})
        self.assertEqual(doc["file_formats"], {"video": ["mp4"]})
        app = Application("", "", runtime=False)
        app.assign_config(doc)
        self.assertEqual(app.file_formats["audio"], ["all"])
        self.assertNotIn("audio", doc["file_formats"])

    def test_completed_range_null_legacy_id_and_row_comment(self):
        app, path = self.make(
            BASE
            + "chat_id: null\nchat:\n  # start\n  - chat_id: -1001122   # keep\n    end_message_id: 30\n    last_read_message_id: 31\n    custom: yes\n"
        )
        first = settings(app)
        rows = first["settings"]["chats"] + [
            dict(id="-1003344", to="", **{"from": ""}, limit="", filter="", dest="")
        ]
        app.store.change(
            path, first["revision"], lambda doc: apply_patch(doc, {"chats": rows})
        )
        raw = path.read_text()
        self.assertIn("# start", raw)
        self.assertIn("# keep", raw)
        self.assertIn("custom", raw)
        self.assertEqual(config_yaml().load(raw)["chat"][0]["last_read_message_id"], 31)
        app.load_config()
        app.store.checkpoint(
            path,
            app.config,
            {"-1003344": 5},
            None,
            True,
            lambda doc: config_yaml().dump(doc, path),
        )
        self.assertEqual(config_yaml().load(path)["chat"][1]["last_read_message_id"], 5)
        rows[0]["from"] = "32"
        with self.assertRaisesRegex(ConfigError, "invalid_range"):
            apply_patch(config_yaml().load(path), {"chats": rows})

    def test_normalized_credential_scope_and_safe_remote(self):
        doc = config_yaml().load(BASE)
        original = dict(
            scheme="socks5",
            hostname="127.0.0.1",
            port=1080,
            username="who",
            password="one",
        )
        doc["proxy"] = original
        same = dict(scheme="SOCKS5", hostname="LOCALHOST", port="1080", auth=True)
        apply_patch(doc, {"proxy": same})
        self.assertEqual(doc["proxy"], original)
        for p in (
            dict(same, hostname="other", username="new"),
            dict(same, username="new"),
        ):
            with self.assertRaises(ConfigError):
                apply_patch(doc, {"proxy": p})
        apply_patch(
            doc, {"proxy": dict(same, scheme="HTTP", hostname="other", username="new")}
        )
        self.assertNotIn("password", doc["proxy"])
        for remote in (
            " --config=foo",
            " :local:/x",
            " drive:foo/../bar",
            "remote:../bad",
            "local,copy_links:/etc",
            "C:/Temp",
            "/tmp/out",
            "remote:..",
        ):
            with self.assertRaises(ConfigError):
                apply_patch(doc, {"remote": remote})
        with self.assertRaises(ConfigError):
            apply_patch(doc, {"name": ["media_type"]})
        for key, val in [
            ("language", None),
            ("web_port", True),
            ("web_port", 65536),
            ("save_path", " "),
        ]:
            with self.assertRaises(ConfigError):
                Application("", "", runtime=False).assign_config({key: val})

    def test_checkpoint_does_not_reconsume_manual_retry(self):
        app, path = self.make(
            BASE + "chat:\n  - chat_id: -1005566\n    ids_to_retry: [5]\n"
        )

        def save():
            app.store.checkpoint(
                path, app.config, {}, None, True, lambda d: config_yaml().dump(d, path)
            )

        save()
        self.assertNotIn("ids_to_retry", path.read_text())
        doc = config_yaml().load(path)
        doc["chat"][0]["ids_to_retry"] = [5]
        config_yaml().dump(doc, path)
        save()
        self.assertEqual(config_yaml().load(path)["chat"][0]["ids_to_retry"], [5])

    def test_default_web_server_starts_without_reverse_dns(self):
        app, _ = self.make()
        flask = create_web_app(Controller(app))
        with (
            patch("socket.getfqdn", side_effect=AssertionError("reverse DNS")),
            _WebHTTPServer(app.web_host, 0, flask) as server,
        ):
            self.assertEqual(server.server_name, "0.0.0.0")
            self.assertGreater(server.server_port, 0)
            self.assertEqual(server.server_address, ("0.0.0.0", server.server_port))

    def test_default_bind_and_private_http_login(self):
        app, path = self.make(BASE.replace("web_port: 80\n", ""))
        self.assertEqual((app.web_host, app.web_port), ("0.0.0.0", 5000))
        self.assertEqual(settings(app)["settings"]["host"], "0.0.0.0")
        app.update_config()
        self.assertNotIn("web_host", path.read_text())
        http = create_web_app(Controller(app)).test_client()
        origin = "http://192.168.1.7:5000"
        lan = dict(base_url=origin, environ_overrides={"REMOTE_ADDR": "192.168.1.20"})
        self.assertEqual(http.get("/api/tasks", **lan).status_code, 401)
        start = http.get("/api/session", **lan)
        self.assertEqual(start.status_code, 200)
        self.assertIn("HttpOnly", start.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", start.headers["Set-Cookie"])
        headers = {"Origin": origin, "X-CSRF-Token": start.json["csrf"]}
        for changes, status in (
            ({"Origin": "http://192.168.1.8:5000"}, 403),
            ({"X-CSRF-Token": ""}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({}, 200),
        ):
            response = http.post(
                "/api/unlock",
                headers={**headers, **changes},
                json={"password": "local-only-secret"},
                **lan,
            )
            self.assertEqual(response.status_code, status)
        self.assertTrue(http.get("/api/session", **lan).json["authenticated"])

    def test_direct_http_requires_a_known_host_and_peer(self):
        app, _ = self.make(BASE + "web_host: 0.0.0.0\n")
        http = create_web_app(Controller(app)).test_client()
        for client, host, status in [
            ("127.0.0.1", "localhost", 200),
            ("10.1.2.3", "10.1.2.4", 200),
            ("172.16.0.1", "172.31.255.254", 200),
            ("172.32.0.1", "172.31.255.254", 403),
            ("203.0.113.2", "192.168.1.7", 403),
            ("10.1.2.3", "localhost", 403),
            ("10.1.2.3", "127.0.0.1", 403),
            ("10.1.2.3", "10.1.2.4:5000", 403),
            ("10.1.2.3", "10.1.2.4.example.com", 403),
            ("10.1.2.3", "0.0.0.0", 403),
            ("10.1.2.3", "203.0.113.2", 403),
            ("10.1.2.3", "169.254.1.1", 403),
        ]:
            with self.subTest(client=client, host=host):
                self.assertEqual(
                    http.get(
                        "/api/health",
                        headers={"Host": host},
                        environ_overrides={"REMOTE_ADDR": client},
                    ).status_code,
                    status,
                )
        for name in ["X-Forwarded-Host", "X-Forwarded-For", "Forwarded"]:
            self.assertEqual(
                http.get(
                    "/api/session",
                    headers={"Host": "192.168.1.7", name: "10.0.0.8"},
                    environ_overrides={"REMOTE_ADDR": "10.0.0.9"},
                ).status_code,
                403,
            )
        local, _ = self.make(BASE + "web_host: 127.0.0.1\n")
        local_http = create_web_app(Controller(local)).test_client()
        self.assertEqual(local_http.get("/api/health").status_code, 200)
        self.assertEqual(
            local_http.get(
                "/api/session",
                headers={"Host": "192.168.1.7"},
                environ_overrides={"REMOTE_ADDR": "192.168.1.8"},
            ).status_code,
            403,
        )

    def test_proxy_configuration_never_falls_back_to_direct_http(self):
        app, _ = self.make()
        app.web_public_origin = "https://downloader.test"
        with self.assertRaises(ConfigError):
            policy(app)
        app.web_public_origin = ""
        app.web_trusted_proxies = ["10.0.0.1"]
        with self.assertRaises(ConfigError):
            policy(app)
        app.web_public_origin = "https://*.downloader.test"
        app.web_trusted_proxies = ["10.0.0.1"]
        with self.assertRaises(ConfigError):
            policy(app)
        app.web_public_origin = "https://downloader.test"
        app.web_trusted_proxies = ["0.0.0.0/0"]
        with self.assertRaises(ConfigError):
            policy(app)
        app.web_trusted_proxies = ["10.0.0.1"]
        http = create_web_app(Controller(app)).test_client()

        self.assertEqual(
            http.get(
                "/api/session",
                headers={"Host": "10.0.0.1"},
                environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
            ).status_code,
            403,
        )

        def get(ip, proto):
            return http.get(
                "/api/session",
                base_url="https://downloader.test",
                headers={"X-Forwarded-Proto": proto},
                environ_overrides={"REMOTE_ADDR": ip},
            )

        for host in ["downloader.test:80", ""]:
            self.assertEqual(
                http.get(
                    "/api/session",
                    headers={"X-Forwarded-Proto": "https"},
                    environ_overrides={"REMOTE_ADDR": "10.0.0.1", "HTTP_HOST": host},
                ).status_code,
                403,
            )
        self.assertEqual(get("10.0.0.2", "https").status_code, 403)
        self.assertEqual(get("10.0.0.1", "http").status_code, 403)
        self.assertIn("Secure", get("10.0.0.1", "https").headers["Set-Cookie"])

    def test_authentication_same_origin_rate_limit_and_revocation(self):
        app, _ = self.make()
        http = create_web_app(Controller(app)).test_client()
        for invalid in (
            "localhost:",
            "localhost:0",
            "localhost?x",
            "localhost#x",
            "localhost/evil",
            "local\thost",
        ):
            self.assertEqual(
                http.get("/api/session", headers={"Host": invalid}).status_code, 403
            )
        for header in [
            {"Host": "x@127.0.0.1"},
            {"X-Forwarded-Host": ""},
            {"Forwarded": "proto=http"},
        ]:
            self.assertEqual(http.get("/api/session", headers=header).status_code, 403)
        for url in (
            "/get_download_status",
            "/get_download_list",
            "/get_app_version",
            "/api/state",
            "/api/settings",
            "/api/tasks",
        ):
            self.assertEqual(http.get(url).status_code, 401)
        self.assertEqual(
            http.get("/api/session", base_url="http://evil.test").status_code, 403
        )
        self.assertEqual(
            http.get(
                "/api/session", headers={"X-Forwarded-Proto": "https"}
            ).status_code,
            403,
        )
        start = http.get("/api/session")
        headers = {"Origin": "http://localhost", "X-CSRF-Token": start.json["csrf"]}
        self.assertIn("HttpOnly", start.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", start.headers["Set-Cookie"])
        self.assertIn("no-store", start.headers["Cache-Control"])
        self.assertIn(
            "frame-ancestors 'none'", start.headers["Content-Security-Policy"]
        )
        for modified in ({"Origin": "http://evil.test"}, {"X-CSRF-Token": ""}):
            self.assertEqual(
                http.post(
                    "/api/unlock",
                    headers={**headers, **modified},
                    json={"password": "local-only-secret"},
                ).status_code,
                403,
            )
        for _ in range(8):
            self.assertEqual(
                http.post(
                    "/api/unlock", headers=headers, json={"password": "bad"}
                ).status_code,
                401,
            )
        self.assertEqual(
            http.post(
                "/api/unlock", headers=headers, json={"password": "local-only-secret"}
            ).status_code,
            429,
        )
        with patch(
            "module.web_security.time.monotonic", return_value=time.monotonic() + 65
        ):
            signed = http.post(
                "/api/unlock", headers=headers, json={"password": "local-only-secret"}
            )
            self.assertTrue(signed.json["authenticated"])
            self.assertNotEqual(signed.json["csrf"], headers["X-CSRF-Token"])
            self.assertEqual(
                http.post("/api/tasks", headers=headers, json={}).status_code, 403
            )
            self.assertEqual(http.get("/get_app_version").status_code, 200)
            old = http.get_cookie("tmd_admin_80").value
            with patch("module.web.asyncio.run_coroutine_threadsafe") as submit:
                app.loop = None
                submit.side_effect = lambda coro, loop: (
                    coro.close(),
                    SimpleNamespace(result=lambda timeout: {}),
                )[1]
                result = http.post(
                    "/api/logout",
                    headers={**headers, "X-CSRF-Token": signed.json["csrf"]},
                    json={},
                )
            self.assertFalse(result.json["authenticated"])
            http.set_cookie("tmd_admin_80", old)
            self.assertEqual(http.get("/get_app_version").status_code, 401)


class Pipe:
    def __init__(self):
        self.process = None
        self.events = asyncio.Queue()
        self.sent = []

    async def open(self, **kw):
        self.process = True
        self.kw = kw

    async def receive(self):
        return await self.events.get()

    async def send(self, data):
        self.sent.append(data["action"])

    async def close(self):
        self.process = None


class LoginTests(Files, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app, _ = self.make(BASE + AUTH)
        self.client = SimpleNamespace(
            start=AsyncMock(side_effect=[LoginRequired(), None]),
            me=SimpleNamespace(id=7, title="fixture"),
        )
        self.c = Controller(self.app, pipe_factory=Pipe)
        self.c.alive = lambda session: session in ("a", "b")
        self.task = asyncio.create_task(self.c.connect(self.client))
        self.addAsyncCleanup(self.stop)
        await asyncio.sleep(0)

    async def stop(self):
        await self.c.close()
        await asyncio.gather(self.task, return_exceptions=True)

    async def begin(self, mode="qr"):
        body = {"action": "start", "method": mode}
        if mode == "phone":
            body["phone"] = "+12025550123"
        await self.c.action("a", body)
        await asyncio.sleep(0)
        self.pipe = self.c.attempt.pipe

    async def event(self, kind, **fields):
        self.pipe.events.put_nowait(dict(event=kind, **fields))
        await asyncio.sleep(0)
        return self.c.snapshot("a")

    @staticmethod
    def cmd(state, action):
        return {
            **{k: state[k] for k in ("attempt", "step")},
            "action": action,
            "value": "fixture",
        }

    async def test_qr_is_owned_and_only_committed_before_worker_exit_and_ipc_reopen(
        self,
    ):
        await self.begin()
        q = await self.event("qr", token="test", expires=time.time() + 30)
        self.assertEqual(q["phase"], "qr")
        self.assertEqual(self.c.snapshot("b"), {"phase": "busy"})
        with self.assertRaises(WebError):
            await self.c.action("b", self.cmd(q, "cancel"))
        with self.assertRaises(WebError):
            await self.c.action("a", {"action": "start", "method": "qr"})
        with self.assertRaises(WebError):
            self.c.change({"patch": {}})
        p = await self.event("password")
        await self.c.action("a", self.cmd(p, "password"))
        again = await self.event("password", error="wrong_password")
        with self.assertRaises(WebError):
            await self.c.action("a", self.cmd(p, "password"))
        await self.c.action("a", self.cmd(again, "password"))
        await self.event("authorized")
        self.assertTrue(self.pipe.process)
        self.assertEqual(self.client.start.await_count, 1)
        await self.event("saved")
        await self.task
        self.assertEqual(self.client.start.await_count, 2)
        self.assertIsNone(self.pipe.process)
        self.assertEqual(self.pipe.sent, ["password", "password", "commit"])

    async def test_phone_cancellation_stale_request_and_flood_across_modes(self):
        await self.begin("phone")
        first = await self.event("code", channel="app", length=5, resend=20)
        with self.assertRaises(WebError):
            await self.c.action("a", self.cmd(first, "resend"))
        await self.c.action("a", self.cmd(first, "code"))
        retry = await self.event(
            "code", channel="app", length=5, resend=0, error="wrong_code"
        )
        await self.c.action("a", self.cmd(retry, "resend"))
        await self.c.action("a", self.cmd(retry, "cancel"))
        self.assertIsNone(self.pipe.process)
        with self.assertRaises(WebError):
            await self.c.action("a", self.cmd(retry, "code"))
        await self.begin()
        await self.event("flood", seconds=3600)
        for method in ["qr", "phone"]:
            with self.assertRaises(WebError) as ctx:
                await self.begin(method)
            self.assertEqual(ctx.exception.status, 429)
        self.assertGreater(self.c.snapshot("a")["retryAfter"], 3500)

    async def test_invalid_fields_do_not_consume_phone_or_advance_step(self):
        with self.assertRaises(WebError):
            await self.c.action(
                "a",
                {
                    "action": "start",
                    "method": "phone",
                    "phone": "+12025550123",
                    "unknown": 1,
                },
            )
        await self.begin("phone")
        first = await self.event("code", channel="app", length=5, resend=30)
        with self.assertRaises(WebError):
            await self.c.action("a", {**self.cmd(first, "code"), "value": "  "})
        self.assertEqual(self.c.snapshot("a")["step"], first["step"])
        with (
            patch("module.web_login.time.time", return_value=time.time() + 3600),
            self.assertRaises(WebError),
        ):
            await self.c.action("a", self.cmd(first, "resend"))
        self.pipe.send = AsyncMock(side_effect=RuntimeError("login_worker_exited"))
        with self.assertRaisesRegex(WebError, "stale_attempt"):
            await self.c.action("a", self.cmd(first, "code"))
        self.assertIsNone(self.pipe.process)

    async def test_editor_cannot_cancel_a_new_password_step(self):
        await self.begin()
        old = await self.event("qr", token="a", expires=time.time() + 30)
        current = await self.event("password")
        for command in (
            self.cmd(old, "cancel"),
            {**self.cmd(old, "cancel"), "qrOnly": True},
            {**self.cmd(current, "cancel"), "qrOnly": True},
        ):
            with self.assertRaisesRegex(WebError, "stale_attempt"):
                await self.c.action("a", command)
            self.assertEqual(self.c.snapshot("a")["phase"], "password")
        await self.c.action("a", self.cmd(current, "cancel"))
        self.assertIsNone(self.c.attempt)

    async def test_commit_error_survives_safe_reprobe(self):
        self.client.start.side_effect = [LoginRequired()]
        await self.begin()
        self.pipe.send = AsyncMock(side_effect=ValueError("write_session"))
        await self.event("authorized")
        await asyncio.sleep(0)
        self.assertEqual(self.c.phase, "required")
        self.assertEqual(self.c.error, "write_session")

    async def test_logout_cannot_race_commit(self):
        await self.begin()
        self.c.alive = lambda _: False
        await self.event("authorized")
        self.assertFalse(self.pipe.sent)
        self.assertIsNone(self.pipe.process)
