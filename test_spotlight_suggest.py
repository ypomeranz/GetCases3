"""Spotlight's suggestions while a query is typed (spotlight_suggest)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import spotlight_suggest
from spotlight_suggest import SuggestionPanel


class _List:
    def __init__(self):
        self.canvas = mock.Mock()
        self.rows, self.selected = [], -1

    def add(self, **row):
        self.rows.append(row["name"])

    def clear(self):
        self.rows.clear()
        self.selected = -1

    def select(self, idx):
        self.selected = idx

    def content_height(self):
        return 76 * len(self.rows)

    def index_at(self, y):
        return y // 76


class SuggestionPanelTests(unittest.TestCase):

    CASES = {"roe": ["Roe v. Wade", "Whalen v. Roe"], "wha": ["Whalen v. Roe"]}

    def setUp(self):
        frame = mock.patch.object(spotlight_suggest.tk, "Frame")
        self.frame = frame.start()
        self.addCleanup(frame.stop)
        self.list = _List()
        self.opened, self.filled, self.heights = [], [], []
        self.panel = SuggestionPanel(
            None, suggest=lambda text: self.CASES.get(text, []),
            open_case=self.opened.append, fill=self.filled.append,
            row=lambda case: {"name": case},
            make_list=lambda _frame: self.list, resize=self.heights.append)

    def test_the_list_follows_what_is_typed(self):
        self.panel.show_for("roe")
        self.assertEqual(self.list.rows, ["Roe v. Wade", "Whalen v. Roe"])
        self.panel.show_for("wha")
        self.assertEqual(self.list.rows, ["Whalen v. Roe"])
        self.panel.show_for("nothing")
        self.assertEqual(self.heights, [152, 76, 0])

    def test_return_is_the_typed_words_until_one_is_picked(self):
        self.panel.show_for("roe")
        self.assertFalse(self.panel.open_picked())
        self.panel.move(1)
        self.panel.move(1)
        self.panel.move(1)              # there is no third
        self.assertTrue(self.panel.open_picked())
        self.assertEqual(self.opened, ["Whalen v. Roe"])

    def test_up_past_the_first_goes_back_to_the_words(self):
        self.panel.show_for("roe")
        self.panel.move(1)
        self.panel.move(-1)
        self.assertFalse(self.panel.open_picked())

    def test_typing_on_unpicks(self):
        self.panel.show_for("roe")
        self.panel.move(1)
        self.panel.show_for("wha")
        self.assertFalse(self.panel.open_picked())

    def test_the_pointer_resting_on_a_row_does_not_pick_it(self):
        self.panel.show_for("roe")
        bound = {c.args[0]: c.args[1]
                 for c in self.list.canvas.bind.call_args_list}
        bound["<Motion>"](SimpleNamespace(y=80))
        self.assertEqual(self.list.selected, 1)
        self.assertFalse(self.panel.open_picked())
        bound["<Button-1>"](SimpleNamespace(y=80))
        self.assertEqual(self.opened, ["Whalen v. Roe"])

    def test_tab_fills_in_the_first(self):
        self.assertFalse(self.panel.fill_in())
        self.panel.show_for("roe")
        self.assertTrue(self.panel.fill_in())
        self.assertEqual(self.filled, ["Roe v. Wade"])


if __name__ == "__main__":
    unittest.main()
