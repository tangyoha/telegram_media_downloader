"""Published Docker ports must not widen the direct HTTP or HTTPS policy."""

import os
import unittest
from unittest.mock import patch

from module.app import Application
from module.config_yaml import ConfigError
from module.web import create_web_app
from module.web_login import Controller
from module import web_security, web_settings

GATEWAY = "172.24.0.1"
ROUTES = (
    "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
    "eth0 000018AC 00000000 0001 0 0 0 0000FFFF\n"
    "eth0 00000000 010018AC 0003 0 0 0 00000000\n"
)


class PublishedPortTests(unittest.TestCase):
    def setUp(self):
        self.app = Application("", "", runtime=False)
        self.app.assign_config(
            dict(enable_web=True, web_login_secret="local-only-secret")
        )
        self.enterContext(
            patch.dict(
                os.environ,
                TMD_CONTAINER="1",
                TMD_WEB_PUBLISHED_PORT="15000",
                TMD_WEB_INTERNAL_PORT="5000",
            )
        )
        self.routes = self.enterContext(patch.object(web_security, "_ROUTES")).read_text
        self.routes.return_value = ROUTES

    def browser(self):
        return create_web_app(
            Controller(self.app), published=web_security.published_port(self.app)
        ).test_client()

    def test_gateway_login_uses_external_origin(self):
        http = self.browser()
        base = "http://127.0.0.1:15000"
        request = dict(base_url=base, environ_overrides={"REMOTE_ADDR": GATEWAY})
        self.assertEqual(http.get("/api/state", **request).status_code, 401)
        start = http.get("/api/session", **request)
        self.assertEqual(start.status_code, 200)
        self.assertIn("tmd_admin_15000=", start.headers["Set-Cookie"])
        headers = {"Origin": base, "X-CSRF-Token": start.json["csrf"]}
        for change, status in (
            ({"Origin": "http://127.0.0.1:5000"}, 403),
            ({"Origin": "http://localhost:15000"}, 403),
            ({"X-CSRF-Token": ""}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({}, 200),
        ):
            response = http.post(
                "/api/unlock",
                headers={**headers, **change},
                json={"password": "local-only-secret"},
                **request,
            )
            self.assertEqual(response.status_code, status)
        self.assertTrue(http.get("/api/session", **request).json["authenticated"])

    def test_no_fallback_to_lan_or_arbitrary_ports(self):
        http = self.browser()
        for peer, host, expected in (
            (GATEWAY, "localhost:15000", 200),
            ("127.0.0.1", "127.0.0.1:15000", 200),
            (GATEWAY, "localhost:5000", 403),
            (GATEWAY, "localhost", 403),
            (GATEWAY, "localhost.invalid:15000", 403),
            (GATEWAY, "127.0.0.2:15000", 403),
            (GATEWAY, "192.168.1.3:15000", 403),
            ("172.24.0.2", "127.0.0.1:15000", 403),
            ("10.0.0.2", "10.0.0.3:15000", 403),
            ("203.0.113.2", "localhost:15000", 403),
        ):
            with self.subTest(peer=peer, host=host):
                self.assertEqual(
                    http.get(
                        "/api/health",
                        headers={"Host": host},
                        environ_overrides={"REMOTE_ADDR": peer},
                    ).status_code,
                    expected,
                )
        for key in ("Forwarded", "X-Forwarded-Host", "X-Forwarded-For"):
            self.assertEqual(
                http.get(
                    "/api/health",
                    base_url="http://localhost:15000",
                    headers={key: "127.0.0.1"},
                    environ_overrides={"REMOTE_ADDR": GATEWAY},
                ).status_code,
                403,
            )

    def test_container_marker_alone_keeps_host_network_policy(self):
        del os.environ["TMD_WEB_PUBLISHED_PORT"]
        http = self.browser()
        self.assertEqual(
            http.get(
                "/api/health",
                base_url="http://localhost:5000",
                environ_overrides={"REMOTE_ADDR": GATEWAY},
            ).status_code,
            403,
        )
        self.routes.assert_not_called()

    def test_settings_cannot_break_the_published_binding(self):
        config = dict(enable_web=True, web_login_secret="local-only-secret")
        web_settings.validate(config)
        for patch_data in ({"web_host": "127.0.0.1"}, {"web_port": 6001}):
            with self.subTest(patch_data=patch_data), self.assertRaises(ConfigError):
                web_settings.validate({**config, **patch_data})

    def test_bad_routes_and_configuration_fail_closed(self):
        for routes in (
            "",
            ROUTES.replace("0003", "0001"),
            ROUTES.replace("010018AC", "invalid"),
            ROUTES.replace("010018AC", "0100007F"),
            ROUTES.replace("010018AC", "01000001"),
            ROUTES + ROUTES.replace("010018AC", "010019AC"),
        ):
            with self.subTest(routes=routes), self.assertRaises(ConfigError):
                self.routes.return_value = routes
                self.browser()
        self.routes.side_effect = OSError
        with self.assertRaises(ConfigError):
            self.browser()
        self.routes.side_effect = None
        self.routes.return_value = ROUTES
        for bad in ("", "0", "65536", "5000:5000", " 5000", "5" * 5000):
            with (
                patch.dict(os.environ, TMD_WEB_PUBLISHED_PORT=bad),
                self.assertRaises(ConfigError),
            ):
                self.browser()
        with patch.dict(os.environ, TMD_CONTAINER="0"), self.assertRaises(ConfigError):
            self.browser()
        with patch.dict(os.environ, TMD_WEB_INTERNAL_PORT="5001"):
            with self.assertRaises(ConfigError):
                self.browser()
            self.app.web_port = 5001
            self.browser()
        self.app.web_host = "127.0.0.1"
        with self.assertRaises(ConfigError):
            self.browser()
        self.app.web_host = "0.0.0.0"
        self.app.web_public_origin = "https://downloader.test"
        self.app.web_trusted_proxies = ["10.0.0.1"]
        with self.assertRaises(ConfigError):
            self.browser()
