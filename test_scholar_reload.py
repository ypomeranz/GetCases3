"""The floating viewer's reload button keeps the reader's place.

Another source's text (CourtListener's, static.case.law's) goes up while
Google Scholar is slow; Scholar's copy comes later.  Pressed, the reload
button renders Scholar's copy and scrolls it to the passage that was at the
top of the view, found again by its words: the two copies lay out their
headings, notes and page markers each their own way, so no index carries
across.
"""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

from citation_fakes import copies
from opinion_copies import OpinionCopy
from text_places import find_reading_place, reading_place
import courtlistener_gui as gui


FILLER = [f"Filler paragraph number {n} of the opinion text." for n in range(80)]
PASSAGE = ("The Fourth Amendment protects people, not places, and what a "
           "person knowingly exposes to the public is not protected.")
# The same passage as Scholar prints it: curly quotes, a star page and a
# footnote number between its words, and a line break of its own.
SCHOLAR_PASSAGE = ("The Fourth Amendment protects people, *351 not places, "
                   "and what a person knowingly¹ exposes to the "
                   "public is not protected.")


class _TkCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.root.geometry("500x300")
        self.txt = tk.Text(self.root, wrap="word", height=10, width=60)
        self.txt.pack(fill="both", expand=True)
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def fill(self, lines):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", "\n".join(lines))
        self.root.update()

    def scroll_to(self, line: int):
        self.txt.yview(f"{line}.0")
        self.root.update()


class ReadingAnchorTests(_TkCase):
    def test_the_passage_read_is_found_in_the_other_copy(self):
        self.fill(FILLER[:40] + [PASSAGE] + FILLER[40:])
        self.scroll_to(41)
        runs, fraction = reading_place(self.txt)
        self.assertEqual(runs[0][:4], ["The", "Fourth", "Amendment", "protects"])
        # Scholar's copy: a heading more at the top, the passage reworded only
        # by its markers and punctuation.
        self.fill(["SUPREME COURT OF THE UNITED STATES", ""]
                  + FILLER[:40] + [SCHOLAR_PASSAGE] + FILLER[40:])
        index = find_reading_place(self.txt, runs, fraction)
        self.assertEqual(index, "43.0")

    def test_of_two_places_the_one_nearer_where_the_reader_was(self):
        self.fill([PASSAGE] + FILLER + [PASSAGE] + FILLER)
        self.scroll_to(len(FILLER) + 2)
        runs, fraction = reading_place(self.txt)
        index = find_reading_place(self.txt, runs, fraction)
        self.assertEqual(index, f"{len(FILLER) + 2}.0")

    def test_a_line_not_in_the_other_copy_gives_way_to_the_next(self):
        self.fill(FILLER[:40] + ["Headnote words only this source prints",
                                 PASSAGE] + FILLER[40:])
        self.scroll_to(41)
        runs, fraction = reading_place(self.txt)
        self.fill(FILLER[:40] + [SCHOLAR_PASSAGE] + FILLER[40:])
        self.assertEqual(find_reading_place(self.txt, runs, fraction),
                         "41.0")

    def test_nothing_in_common_finds_nothing(self):
        self.fill(FILLER)
        runs, fraction = reading_place(self.txt)
        self.fill(["Entirely different words in every single line here."] * 50)
        self.assertIsNone(find_reading_place(self.txt, runs, fraction))


class ShowScholarInPlaceTests(_TkCase):
    def reader(self, mode="courtlistener", scholar=True):
        txt = self.txt

        def render(copy):
            reader.copies.shown = copy
            txt.configure(state="normal")
            txt.delete("1.0", "end")
            txt.insert("1.0", "\n".join(
                ["SUPREME COURT", ""] + FILLER[:40] + [SCHOLAR_PASSAGE]
                + FILLER[40:]))
            txt.configure(state="disabled")

        reader = SimpleNamespace(
            copies=copies(scholar=mode == "scholar", plain="text"),
            _text=txt, _win=self.root,
            _jumps=mock.Mock(), forgot=[],
            _render=render,
            _margins=SimpleNamespace(text_scrolled=lambda: None))
        if scholar and mode != "scholar":
            reader.copies.add(OpinionCopy("scholar", plain="text"))
        reader.scan_places = SimpleNamespace(
            forget=lambda: reader.forgot.append(1))
        return reader

    def test_scholar_s_text_opens_at_the_passage_being_read(self):
        self.fill(FILLER[:40] + [PASSAGE] + FILLER[40:])
        self.scroll_to(41)
        reader = self.reader()
        self.assertTrue(gui._ScholarTextWindow.show_scholar_in_place(reader))
        self.root.update()
        self.assertTrue(reader.copies.shown.is_scholar)
        self.assertEqual(self.txt.index("@0,0"), "43.0")
        # Nothing left queued for the old text to move the view with.
        reader._jumps.forget.assert_called_once_with()
        self.assertEqual(reader.forgot, [1])

    def test_a_passage_not_found_keeps_the_same_way_down(self):
        self.fill(["Words this copy alone has, line after line of them."]
                  * 120)
        self.scroll_to(61)
        fraction = self.txt.yview()[0]
        reader = self.reader()
        gui._ScholarTextWindow.show_scholar_in_place(reader)
        self.root.update()
        self.assertAlmostEqual(self.txt.yview()[0], fraction, delta=0.05)

    def test_nothing_to_reload_without_scholar_s_text(self):
        reader = self.reader(scholar=False)
        self.assertFalse(gui._ScholarTextWindow.show_scholar_in_place(reader))
        self.assertFalse(reader.copies.shown.is_scholar)

    def test_nor_once_it_is_showing(self):
        reader = self.reader(mode="scholar")
        self.assertFalse(gui._ScholarTextWindow.show_scholar_in_place(reader))


class CitedScanTests(unittest.TestCase):
    """A cited scan's T side, built from another source while Scholar was
    slow, is handed Scholar's page when it comes."""

    def window(self, showing_scholar=False, scholar_waits=False):
        attached = []
        reader = SimpleNamespace(
            copies=copies(scholar=showing_scholar),
            attach_scholar=lambda *a: attached.append(a))
        if scholar_waits:
            reader.copies.add(OpinionCopy("scholar", plain="text"))
        window = SimpleNamespace(_reader=reader, alive=lambda: True)
        return window, attached

    def test_the_page_is_handed_to_the_text_on_another_source(self):
        window, attached = self.window()
        named = {"window": window, "page": ("https://s/1", "<html/>")}
        gui.CourtListenerGUI._offer_cited_scholar_text(None, named)
        self.assertEqual(attached, [("https://s/1", "<html/>",
                                     "Google Scholar's text has arrived")])

    def test_not_to_text_that_is_scholar_s_already(self):
        for kw in ({"showing_scholar": True}, {"scholar_waits": True}):
            with self.subTest(**kw):
                window, attached = self.window(**kw)
                named = {"window": window, "page": ("https://s/1", "<html/>")}
                gui.CourtListenerGUI._offer_cited_scholar_text(None, named)
                self.assertEqual(attached, [])

    def test_nor_before_the_text_is_built(self):
        named = {"window": SimpleNamespace(_reader=None, alive=lambda: True),
                 "page": ("https://s/1", "<html/>")}
        gui.CourtListenerGUI._offer_cited_scholar_text(None, named)


if __name__ == "__main__":
    unittest.main()
