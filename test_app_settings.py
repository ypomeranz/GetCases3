"""The settings file: saved whole or not at all."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app_settings


class SavingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / "settings" / "config.json"
        patcher = patch.object(app_settings, "CONFIG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def files(self):
        return [p.name for p in self.path.parent.iterdir()]

    def test_what_is_saved_is_read_back_and_nothing_else_is_left(self):
        self.assertEqual(app_settings.load_config(), {})
        app_settings.save_config({"bookmarks": ["§"]})
        app_settings.save_config({"bookmarks": ["§", "¶"]})
        self.assertEqual(app_settings.load_config(), {"bookmarks": ["§", "¶"]})
        self.assertEqual(self.files(), ["config.json"])

    def test_a_save_cut_short_leaves_what_was_there(self):
        app_settings.save_config({"api_token": "t"})
        with patch("app_settings.os.replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                app_settings.save_config({"api_token": "u"})
        self.assertEqual(app_settings.load_config(), {"api_token": "t"})

    def test_a_broken_file_is_kept_before_anything_replaces_it(self):
        app_settings.save_config({"api_token": "t"})
        self.path.write_text('{"api_token": "t", "bookm', "utf-8")
        with patch("builtins.print"):
            self.assertEqual(app_settings.load_config(), {})
            app_settings.save_token("u")
        self.assertEqual(app_settings.load_config(), {"api_token": "u"})
        kept = self.path.with_name("config.unreadable.json")
        self.assertEqual(kept.read_text("utf-8"), '{"api_token": "t", "bookm')

    def test_what_cannot_be_written_as_json_leaves_it_too(self):
        app_settings.save_config({"api_token": "t"})
        app_settings.save_config({"api_token": object()})
        self.assertEqual(app_settings.load_config(), {"api_token": "t"})

    def test_a_file_that_cannot_be_replaced_is_written_over(self):
        # Windows: another program has it open.
        app_settings.save_config({"api_token": "t"})
        with patch("app_settings.os.replace", side_effect=PermissionError):
            app_settings.save_config({"api_token": "u"})
        self.assertEqual(json.loads(self.path.read_text("utf-8")),
                         {"api_token": "u"})
        self.assertEqual(self.files(), ["config.json"])


if __name__ == "__main__":
    unittest.main()
