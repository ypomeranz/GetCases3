"""Spotlight's result rows, drawn on one canvas.

The rows were built of CustomTkinter widgets — a rounded frame, a badge, five
labels and the frames between them, each its own canvas — and a highlight
re-coloured every widget of every row whenever the pointer crossed any of
them.  The dropdown lagged under the mouse and the arrow keys, and took a
moment to fill.  The rows are now a few items on a single canvas
(SpotlightList): a highlight touches the two rows it moves between, and the
popup is fitted to its rows by arithmetic rather than a layout pass per row.
"""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import widgets
from spotlight_list import SpotlightList
from spotlight_view import ResultsView

class _InBothLooks:
    """Tests run once with CustomTkinter's look and once with plain Tk's, all
    of a class in one window kept out of sight."""

    modern = False

    @classmethod
    def setUpClass(cls):
        if cls.modern and not widgets.CTK_AVAILABLE:
            raise unittest.SkipTest("customtkinter is not installed")
        try:
            cls.root = tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("no display")
        cls.root.withdraw()
        cls.addClassCleanup(cls.root.destroy)
        look = mock.patch.object(widgets, "CTK_AVAILABLE", cls.modern)
        look.start()
        cls.addClassCleanup(look.stop)


class _ListTest(_InBothLooks):
    def setUp(self):
        self.spot = SpotlightList(self.root, width=596)
        self.spot.canvas.pack()

    def tearDown(self):
        self.spot.canvas.destroy()

    def add(self, name="Smith v. Jones", detail="1 U.S. 1  ·  Scholar",
            snippet="The question presented"):
        return self.spot.add("SCOTUS", widgets.UI["badge"], name, detail,
                             snippet=snippet, year="1990")

    def test_a_row_is_a_few_canvas_items_not_widgets(self):
        for _ in range(3):
            self.add()
        self.assertEqual(self.spot.canvas.winfo_children(), [])
        self.assertEqual(len(self.spot.canvas.find_all()), 3 * 7)

    def test_the_pointer_finds_its_row_and_not_the_gap_between(self):
        for _ in range(3):
            self.add()
        for idx in range(3):
            top, bottom = self.spot.row_bounds(idx)
            self.assertEqual(self.spot.index_at(top), idx)
            self.assertEqual(self.spot.index_at(bottom - 1), idx)
        self.assertEqual(self.spot.index_at(self.spot.row_bounds(1)[0] - 1),
                         -1)
        self.assertEqual(self.spot.index_at(self.spot.content_height() + 5),
                         -1)

    def test_a_highlight_redraws_only_the_rows_it_moves_between(self):
        for _ in range(5):
            self.add()
        redrawn = []
        place = self.spot._place_bg
        self.spot._place_bg = lambda i: (redrawn.append(i), place(i))
        self.spot.select(2)
        self.assertEqual(redrawn, [2])
        del redrawn[:]
        self.spot.select(3)
        self.assertEqual(sorted(redrawn), [2, 3])
        del redrawn[:]
        self.spot.select(3)
        self.assertEqual(redrawn, [])

    def test_a_long_name_is_cut_short_of_the_citation(self):
        r = self.add(name="Smith v. Jones Holding Company of America, "
                          "Incorporated, and Its Several Subsidiaries " * 2)
        c = self.spot.canvas
        items = r["spot"]["items"]
        self.assertTrue(c.itemcget(items["name"], "text").endswith("…"))
        self.assertEqual(c.itemcget(items["detail"], "text"),
                         "1 U.S. 1  ·  Scholar")
        self.root.update_idletasks()
        self.assertLess(c.bbox(items["name"])[2], c.bbox(items["detail"])[0])

    def test_a_snippet_is_kept_to_one_line(self):
        r = self.add()
        self.spot.update(r, snippet="The question\n  presented\tis")
        text = self.spot.canvas.itemcget(r["spot"]["items"]["snippet"], "text")
        self.assertEqual(text, "The question presented is")

    def test_a_badge_is_filled_in_later(self):
        r = self.add()
        self.spot.update(r, court="9th Cir.", color=widgets.UI["badge_alt"])
        self.assertEqual(
            self.spot.canvas.itemcget(r["spot"]["items"]["court"], "text"),
            "9th Cir.")

    def test_a_row_taken_down_with_the_list_is_left_be(self):
        r = self.add()
        self.spot.canvas.destroy()
        self.spot.update(r, court="9th Cir.")     # no TclError
        self.assertEqual(self.spot._images, {})


class ModernListTests(_ListTest, unittest.TestCase):
    modern = True


class PlainListTests(_ListTest, unittest.TestCase):
    modern = False


class _Keys:
    """The popup's entry and its one set of key handlers, as the popup keeps
    them (see CourtListenerGUI._toggle_quick_search_popup)."""

    def __init__(self, popup):
        self.popup = popup
        self.text = ""
        popup._spotlight_keys = {}

    def get(self):
        return self.text

    def press(self, key):
        self.popup._spotlight_keys[f"<{key}>"](None)


class _ViewTest(_InBothLooks):
    """The dropdown itself, in a popup nobody sees."""

    QUERY = "smith v. jones"

    def setUp(self):
        self.popup = tk.Toplevel(self.root)
        self.popup.withdraw()
        self.border = tk.Frame(self.popup)
        self.border.pack(fill="both", expand=True)
        self.entry = _Keys(self.popup)
        self.entry.text = self.QUERY
        self.opened, self.submitted, self.rested = [], [], []
        self.view = self.make()

    def tearDown(self):
        self.popup.destroy()

    def make(self):
        return ResultsView(
            self.popup, self.border, self.entry, self.QUERY, "Searching…",
            open_row=lambda row: self.opened.append(row["n"]),
            submit=lambda: self.submitted.append(self.entry.text),
            rested=lambda row: self.rested.append(row["n"]))

    def fill(self, count):
        for n in range(count):
            self.view.add("SCOTUS", widgets.UI["badge"], f"Smith v. Jones {n}",
                          f"{n} U.S. 1  ·  Scholar", year="1990")["n"] = n

    def move_to(self, index):
        top, _bottom = self.view._list.row_bounds(index)
        self.view._on_motion(SimpleNamespace(y=top + 5))

    def test_a_row_streaming_in_costs_no_layout_pass(self):
        with mock.patch.object(tk.Misc, "update_idletasks") as layout:
            self.fill(12)
            self.view._fit()
            self.entry.press("Down")
        layout.assert_not_called()

    def test_a_burst_of_rows_fits_the_popup_once(self):
        with mock.patch.object(self.view, "_fit") as fit:
            self.fill(6)
            self.root.after(60, self.root.quit)
            self.root.mainloop()
        fit.assert_called_once_with()

    def test_the_popup_stops_at_the_bottom_of_the_screen_and_scrolls(self):
        self.fill(2)
        self.view._fit()
        self.assertEqual(self.view._scrollbar.winfo_manager(), "")
        self.view._max_height = self.view._chrome_height + 100
        self.fill(4)
        self.view._fit()
        self.assertEqual(self.view._scrollbar.winfo_manager(), "pack")
        self.assertEqual(int(self.view._canvas.cget("height")), 100)

    def test_return_opens_the_row_picked_with_the_arrow_keys(self):
        self.fill(3)
        self.entry.press("Down")
        self.entry.press("Down")
        self.entry.press("Return")
        self.assertEqual((self.opened, self.submitted), ([1], []))

    def test_the_arrow_keys_stop_at_either_end(self):
        self.fill(2)
        for _ in range(5):
            self.entry.press("Down")
        self.assertEqual(self.view._selected, 1)
        for _ in range(5):
            self.entry.press("Up")
        self.assertEqual(self.view._selected, 0)

    def test_return_on_an_edited_query_searches_again(self):
        # …though the pointer has passed over a row and picked it.
        self.fill(3)
        self.move_to(1)
        self.entry.text = "smith v. jonas"
        self.entry.press("Return")
        self.assertEqual((self.opened, self.submitted),
                         ([], ["smith v. jonas"]))

    def test_unless_the_arrow_keys_have_been_used_since(self):
        self.fill(3)
        self.entry.text = "smith v. jonas"
        self.entry.press("Down")
        self.entry.press("Return")
        self.assertEqual((self.opened, self.submitted), ([0], []))

    def test_return_with_nothing_picked_is_the_popups_to_answer(self):
        self.entry.text = ""
        self.entry.press("Return")
        self.assertEqual(self.submitted, [""])

    def test_return_runs_one_search_however_many_came_before(self):
        # CTkEntry.bind adds to the bindings before it: a dropdown binding
        # Return on each search ran every earlier dropdown's handler too
        # (one Scholar search, then two, then four).  The keys are bound
        # once, with the popup, and the dropdown takes them over: it binds
        # nothing on the entry, which has no ``bind`` here to call.
        self.make()
        self.make()
        self.entry.text = "another query"
        self.entry.press("Return")
        self.assertEqual(self.submitted, ["another query"])

    def test_the_pointer_nudged_within_a_row_leaves_the_keys_row_alone(self):
        self.fill(3)
        self.move_to(0)
        self.entry.press("Down")
        self.move_to(0)
        self.assertEqual(self.view._selected, 1)
        self.view._on_leave()
        self.move_to(0)
        self.assertEqual(self.view._selected, 0)

    def test_a_click_opens_the_row_under_it(self):
        self.fill(3)
        top, _bottom = self.view._list.row_bounds(2)
        self.view._on_click(SimpleNamespace(y=top + 5))
        self.assertEqual(self.opened, [2])

    def test_only_a_row_rested_on_is_reported(self):
        self.fill(3)
        with mock.patch("spotlight_view.DWELL_MS", 30):
            for index in (0, 1, 2):         # passing over the first two
                self.move_to(index)
            self.root.after(150, self.root.quit)
            self.root.mainloop()
        self.assertEqual(self.rested, [2])


class ModernViewTests(_ViewTest, unittest.TestCase):
    modern = True


class PlainViewTests(_ViewTest, unittest.TestCase):
    modern = False


if __name__ == "__main__":
    unittest.main()
