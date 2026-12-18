"""Unittest module for media downloader."""
import os
import tempfile
import unittest
from pathlib import Path

from utils.file_management import get_next_name, manage_duplicate_file


class FileManagementTestCase(unittest.TestCase):
    def setUp(self):
        self.this_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.test_file = os.path.join(self.this_dir, "file-test.txt")
        self.test_file_copy_1 = os.path.join(self.this_dir, "file-test-copy1.txt")
        self.test_file_copy_2 = os.path.join(self.this_dir, "file-test-copy2.txt")
        Path(self.test_file).write_text("dummy file", encoding="utf-8")
        Path(self.test_file_copy_1).touch()
        Path(self.test_file_copy_2).touch()

    def test_get_next_name(self):
        result = get_next_name(self.test_file)
        excepted_result = os.path.join(self.this_dir, "file-test-copy3.txt")
        self.assertEqual(result, excepted_result)

    def test_manage_duplicate_file(self):
        result = manage_duplicate_file(self.test_file_copy_2)
        self.assertEqual(result, self.test_file_copy_1)

        result1 = manage_duplicate_file(self.test_file_copy_1)
        self.assertEqual(result1, self.test_file_copy_1)
