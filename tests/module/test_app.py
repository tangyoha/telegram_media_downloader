"""test app"""

import os
import unittest
from unittest import mock

import module.app
from module.app import Application, ChatDownloadConfig


class AppTestCase(unittest.TestCase):
    def test_app(self):
        app = Application("", "")
        self.assertEqual(app.save_path, os.path.join(os.path.abspath("."), "downloads"))
        self.assertEqual(app.proxy, {})
        self.assertEqual(app.restart_program, False)

        app.chat_download_config[123] = ChatDownloadConfig()
        app.chat_download_config[123].last_read_message_id = 13
        app.config["chat"] = [{"chat_id": 123, "last_read_message_id": 5}]
        app.update_config(False)
        self.assertEqual(app.config["chat"], [{"chat_id": 123, "last_read_message_id": 5}])

    @mock.patch("module.app.atomic_yaml")
    def test_update_config(self, persist):
        app = Application("", "")
        app.config_file = "config_test.yaml"
        app.app_data_file = "data_test.yaml"
        app.config["chat"] = [{"chat_id": 123, "last_read_message_id": 0}]
        app.update_config()
        persist.assert_called_once_with(module.app._yaml, app.config, "config_test.yaml")
