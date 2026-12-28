"""The app's look (widgets): its colors and faces, in each Tk application."""

import os
import unittest

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")

import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest import mock

import reader_window
import widgets
from widgets import UI


class FaceTests(unittest.TestCase):
    """Tk sets a face that is not installed in the system's sans-serif,
    without a word: one asked for has to be one there is."""

    def face(self, scotus: bool, *installed: str) -> str:
        reader = SimpleNamespace(
            _win=None, citation=SimpleNamespace(is_scotus=scotus),
            _SCOTUS_FONT_FAMILIES=(
                reader_window.ReaderWindow._SCOTUS_FONT_FAMILIES),
            _NON_SCOTUS_FONT_FAMILIES=(
                reader_window.ReaderWindow._NON_SCOTUS_FONT_FAMILIES))
        with mock.patch.object(widgets.tkfont, "families",
                               return_value=("Arial", *installed)):
            return reader_window.ReaderWindow._opinion_font_family(reader)

    def test_the_supreme_courts_own_where_it_is_installed(self):
        self.assertEqual(self.face(True, "Charter", "Century Schoolbook"),
                         "Century Schoolbook")

    def test_a_serif_where_it_is_not(self):
        self.assertEqual(self.face(True, "Georgia", "Charter"), "Charter")
        self.assertEqual(self.face(True, "Georgia", "Palatino Linotype"),
                         "Palatino Linotype")
        self.assertEqual(self.face(True, "Georgia"), "Georgia")

    def test_other_courts_are_as_they_were(self):
        self.assertEqual(self.face(False, "Charter", "Georgia", "Palatino"),
                         "Palatino")


class PaletteTests(unittest.TestCase):
    def test_every_tk_application_is_put_in_it(self):
        for _again in range(2):
            try:
                root = tk.Tk()
            except tk.TclError as exc:  # pragma: no cover - no display
                raise unittest.SkipTest(f"no display: {exc}")
            root.withdraw()
            try:
                widgets.ensure_modern_ttk_styles(tk.Frame(root))
                style = ttk.Style(root)
                for name, color in (("TLabel", "text"),
                                    ("ModernMuted.TLabel", "muted"),
                                    ("Link.TLabel", "accent")):
                    self.assertEqual(style.lookup(name, "background"),
                                     UI["window"])
                    # macOS's own color for a window not in front is not used.
                    self.assertEqual(
                        style.lookup(name, "foreground", ["background"]),
                        UI[color])
                self.assertIn("Paper.Vertical.Scrollbar.thumb",
                              str(style.layout("Vertical.TScrollbar")))
                self.assertEqual(str(tk.Text(root).cget("background")),
                                 UI["window"])
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
