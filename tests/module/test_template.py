"""Test the web UI template."""

import unittest
from pathlib import Path

TEMPLATE = (
    Path(__file__).parents[2] / "module" / "templates" / "index.html"
).read_text(encoding="utf-8")

DOWNLOADED_TABLE_ELEM = TEMPLATE.index("elem: '#already_download_list'")
DOWNLOADED_TABLE_START = TEMPLATE.rindex("table.render({", 0, DOWNLOADED_TABLE_ELEM)
DOWNLOADED_TABLE = TEMPLATE[
    DOWNLOADED_TABLE_START : TEMPLATE.index(
        "function update_download_list()", DOWNLOADED_TABLE_START
    )
]

DOWNLOADED_UPDATE_START = TEMPLATE.index("function update_already_download_list()")
DOWNLOADED_UPDATE = TEMPLATE[
    DOWNLOADED_UPDATE_START : TEMPLATE.index(
        "element.on('tab(telegram_media_downloader)'", DOWNLOADED_UPDATE_START
    )
]


class TemplateTestCase(unittest.TestCase):
    """Protect the Downloaded table refresh behavior."""

    def test_downloaded_table_uses_client_side_pagination(self):
        self.assertNotIn("elem: '#download_list'", DOWNLOADED_TABLE)
        self.assertIn(", id: 'already_download_list'", DOWNLOADED_TABLE)
        self.assertIn(", page: true", DOWNLOADED_TABLE)
        self.assertIn(", limit: 10", DOWNLOADED_TABLE)
        self.assertIn(", limits: [10, 20, 50, 100]", DOWNLOADED_TABLE)
        self.assertIn("already_download_list_page = curr", DOWNLOADED_TABLE)

    def test_completed_refresh_uses_completed_data_and_one_reload(self):
        self.assertNotIn("download_list_table_data", DOWNLOADED_UPDATE)
        self.assertIn(
            "result[i].chat == already_download_list_data[j].chat",
            DOWNLOADED_UPDATE,
        )
        self.assertIn(
            "result[i].id == already_download_list_data[j].id",
            DOWNLOADED_UPDATE,
        )
        self.assertIn("if (already_download_list_changed)", DOWNLOADED_UPDATE)
        self.assertEqual(
            DOWNLOADED_UPDATE.count("table.reload('already_download_list'"), 1
        )
        self.assertIn("page: { curr: already_download_list_page }", DOWNLOADED_UPDATE)
        self.assertNotIn("obj.append(tr)", DOWNLOADED_UPDATE)
