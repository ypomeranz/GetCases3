"""The scan's places in the opinion on screen, and the text's in the scan."""

import tkinter as tk
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import opinion_location
from citation_fakes import citation
from opinion_notes import Note
from scan_places import ScanPlaces
from text_places import Marks, TextPlaces, find_reading_place, reading_place

LINES = 400


def _at(line):
    """An address: the start of *line* of a text in one piece."""
    return NS(block_id=None, text_offset=sum(
        len(f"Line {n} of it.\n") for n in range(1, line)))


def _map(*, ready=True, us=(), cite="590 U.S. 83", copy_ready=True,
         anchors=(), lands=(3, 420.0), text_line=None):
    """A match: *us* are (page, line) pairs, *anchors* lines of the text."""
    return NS(
        navigation_ready=ready, copy_ready=copy_ready, copy_cite=cite,
        source=NS(runs=()),
        boundaries=[NS(reporter_page=page, address=_at(line))
                    for page, line in us],
        anchors=[NS(address=_at(line)) for line in anchors],
        pdf_location=lambda address: NS(pdf_page=lands[0], y_pt=lands[1],
                                        source=address),
        text_location=lambda page, y: text_line and NS(
            address=_at(text_line)))


class _TextCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("no display") from exc
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.text = tk.Text(self.root, height=10, width=40)
        self.addCleanup(self.text.destroy)
        self.text.pack()
        for n in range(1, LINES + 1):
            self.text.insert("end", f"Line {n} of it.\n")
        self.root.update_idletasks()

    def line(self, index):
        return int(self.text.index(index).split(".")[0])

    def top(self):
        return self.line("@0,0")


class ScanPlacesTests(_TextCase):
    def setUp(self):
        super().setUp()
        self.maps, self.saved, self.part = {}, None, None
        self.places = TextPlaces(self.text)
        self.notes = NS(notes=[], marker=lambda side, fid: None)
        self.citation = citation({"cite": "140 S. Ct. 1390"})
        self.jumps = mock.Mock()
        self.scan = ScanPlaces(
            self.text, self.places, self.notes, self.citation,
            map_for=self.maps.get, saved=lambda: self.saved,
            part=lambda: self.part, justifier=mock.Mock(),
            margins=mock.Mock(), jumps=self.jumps)

    def install(self, found=None):
        self.maps[""] = self.maps["u"] = found
        self.scan.install()

    # -- the pages --------------------------------------------------------------

    def pages(self):
        return {page: self.line(mark)
                for page, mark in self.scan.pages.items()}

    def test_the_scan_s_pages_are_marked_in_the_text(self):
        self.install(_map(us=[(83, 1), (84, 30)]))
        self.assertEqual(self.pages(), {83: 1, 84: 30})
        self.assertEqual(self.scan.tracks().mapped_cite, "590 U.S. 83")
        self.jumps.retry.assert_called_once_with()

    def test_saved_pages_serve_until_the_scan_is_matched(self):
        self.saved = _map(us=[(9, 5)])
        self.install()
        self.assertEqual(self.pages(), {9: 5})
        self.install(_map(us=[(83, 1)]))
        self.assertEqual(self.pages(), {83: 1})

    def test_a_coarse_match_leaves_the_saved_pages_in_charge(self):
        self.saved = _map(us=[(9, 5)])
        self.install(_map(us=[(83, 1)], cite="", copy_ready=False))
        self.assertEqual(self.pages(), {9: 5})

    def test_no_pages_anywhere_marks_none(self):
        self.install(_map(cite="", copy_ready=False, us=[(83, 1)]))
        self.assertEqual(self.pages(), {})
        self.assertIsNone(self.scan.cited_pages())

    def test_a_text_that_prints_u_s_pages_needs_none(self):
        self.places.begin_page(83)
        self.citation.facts["cite"] = "590 U.S. 83"
        self.install(_map(us=[(83, 1)]))
        self.assertEqual(self.pages(), {})

    def test_a_note_is_on_the_page_that_calls_it(self):
        self.notes.notes = [Note("50.0", "51.0", "1", None, "f1")]
        self.notes.marker = lambda side, fid: "35.0"
        self.install(_map(us=[(83, 1), (84, 30)]))
        self.assertEqual(self.scan.tracks().mapped_notes, {"f1": 84})

    def test_one_part_alone_begins_on_a_page_of_its_own(self):
        self.part = 1
        block = object()
        self.places.begin_block(block)
        found = _map(us=[])
        found.source.runs = [NS(address=NS(
            part_index=1, footnote=False, block_id=id(block),
            block_offset=0))]
        found.reporter_page = lambda address: 91
        self.install(found)
        self.assertEqual(self.pages(), {91: LINES + 1})

    def test_clearing_leaves_no_mark_behind(self):
        before = set(self.text.mark_names())
        self.install(_map(us=[(83, 1)], anchors=[1, 2, 3]))
        self.scan.clear()
        self.assertEqual(set(self.text.mark_names()), before)

    # -- which pages a passage is cited to --------------------------------------

    def cited(self, edited=""):
        self.citation.edited = edited
        self.install(_map(us=[(83, 1), (84, 30)]))
        return self.scan.cited_pages()

    def test_a_passage_is_cited_to_the_pages_beside_it(self):
        self.assertEqual(self.cited().pin("29.0", "31.0"), "83-84")

    def test_a_citation_edited_to_the_s_ct_keeps_its_own_pins(self):
        self.assertIsNone(
            self.cited("Ramos v. Louisiana, 140 S. Ct. 1390 (2020)"))
        self.assertEqual(self.pages(), {83: 1, 84: 30})  # still shown

    def test_one_edited_to_the_same_u_s_report_takes_these(self):
        self.assertIsNotNone(
            self.cited("Ramos v. Louisiana, 590 U.S. 83 (2020)"))

    def test_one_edited_to_another_case_does_not(self):
        self.assertIsNone(self.cited("Different Case, 590 U.S. 100 (2020)"))

    # -- from the text to the scan ----------------------------------------------

    def test_the_scan_opens_at_the_passage_being_read(self):
        found = _map(anchors=[2, 100, 300], lands=(3, 420.0))
        asked = []
        found.pdf_location = lambda address: (
            asked.append(address.text_offset) or NS(pdf_page=3, y_pt=420.0))
        self.install(found)
        self.text.yview("150.0")
        self.assertEqual(self.scan.left_at("u"), (3, 420.0))
        self.assertEqual(asked, [_at(100).text_offset])

    def test_without_a_match_it_opens_at_the_top(self):
        self.install()
        self.assertIsNone(self.scan.left_at("u"))

    def test_too_poor_a_match_is_not_gone_by(self):
        self.install(_map(ready=False, anchors=[1], text_line=200))
        self.assertIsNone(self.scan.left_at("u"))
        self.assertIsNone(self.scan.text_at("u", (2, 420.0)))

    def test_a_match_that_comes_after_the_click_does_not_move_it(self):
        self.install()
        self.scan.leave("u")
        self.install(_map(anchors=[1]))
        self.assertIsNone(self.scan.left_at("u"))
        self.assertEqual(self.scan.left_at("u"), (3, 420.0))  # the next one

    # -- from the scan to the text ----------------------------------------------

    def show(self, viewport=(6, 200.0)):
        self.scan.show_text_at("u", viewport)
        self.root.update()

    def test_the_text_opens_at_the_scan_s_place(self):
        self.install(_map(text_line=200))
        self.show()
        self.assertEqual(self.top(), 200)

    def test_it_waits_for_the_two_to_be_matched(self):
        self.show()
        self.assertEqual(self.top(), 1)
        self.install()
        self.assertEqual(self.top(), 1)
        self.install(_map(text_line=200))
        self.root.update()
        self.assertEqual(self.top(), 200)

    def test_but_not_once_the_reader_has_scrolled(self):
        self.show()
        self.text.yview("90.0")
        self.install(_map(text_line=200))
        self.root.update()
        self.assertEqual(self.top(), 90)

    def test_nor_once_the_scan_is_back(self):
        self.show()
        self.scan.forget()
        self.install(_map(text_line=200))
        self.root.update()
        self.assertEqual(self.top(), 1)

    def test_a_scan_open_nowhere_asks_for_nothing(self):
        self.install(_map(text_line=200))
        self.show(viewport=None)
        self.assertEqual(self.top(), 1)

    def test_the_place_survives_the_pages_being_found_afresh(self):
        self.install(_map(text_line=200))
        before = set(self.text.mark_names())
        self.scan.show_text_at("u", (6, 200.0))
        self.scan.clear()
        self.root.update()
        self.assertEqual(self.top(), 200)
        self.assertLessEqual(set(self.text.mark_names()), before)


class TextPlacesTests(_TextCase):
    def setUp(self):
        super().setUp()
        self.places = TextPlaces(self.text)

    def test_places_move_with_the_text(self):
        block = object()
        self.places.begin_block(block)
        self.places.begin_page(12)
        self.text.insert("end", "A paragraph.")
        self.text.insert("1.0", "\n\n")
        address = NS(block_id=id(block), block_offset=2)
        self.assertEqual(self.places.index(address), f"{LINES + 3}.2")
        self.assertEqual(self.line(self.places.pages[12]), LINES + 3)
        self.assertTrue(self.places.shows(address))

    def test_a_paragraph_not_on_screen_is_nowhere(self):
        self.places.begin_block(object())
        self.assertIsNone(self.places.index(NS(block_id=1, block_offset=0)))
        self.assertIsNone(self.places.index(None))

    def test_a_text_in_one_piece_is_block_nought(self):
        address = opinion_location.TextAddress(0, False, 0, 14)
        self.assertEqual(self.places.index(address), "2.0")

    def test_a_page_is_where_it_was_first_seen(self):
        self.places.begin_page(12)
        self.text.insert("end", "More.\nMore.\n")
        self.places.begin_page(12)
        self.assertEqual(self.line(self.places.pages[12]), LINES + 1)

    def test_a_part_does_not_grow_into_the_next(self):
        for which in (0, 1):
            start = self.text.index("end-1c")
            self.text.insert("end", "A writing.\n")
            self.places.add_part(start, which)
        self.assertEqual(self.places.parts(), [
            (f"{LINES + 1}.0", f"{LINES + 2}.0", 0),
            (f"{LINES + 2}.0", f"{LINES + 3}.0", 1)])

    def test_a_part_with_nothing_in_it_is_left_out(self):
        self.places.add_part("end-1c", 0)
        self.assertEqual(self.places.parts(), [])

    def test_clearing_forgets_all(self):
        before = set(self.text.mark_names())
        self.places.begin_block(object())
        self.places.begin_page(1)
        self.places.add_part("1.0", 0)
        self.places.clear()
        self.assertEqual(set(self.text.mark_names()), before)
        self.assertEqual((self.places.pages, self.places.parts()), ({}, []))

    def test_two_sets_of_marks_do_not_share_names(self):
        one, two = Marks(self.text), Marks(self.text)
        kept = one.set("1.0")
        two.set("2.0")
        two.drop()
        self.assertEqual(self.text.index(kept), "1.0")

    def test_the_place_being_read_is_found_again(self):
        self.text.delete("1.0", "end")
        words = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")
        for n in range(200):
            self.text.insert("end", " ".join(
                words[n // 6 ** k % 6] for k in range(4)) + "\n")
        self.text.yview("120.0")
        self.root.update_idletasks()
        runs, fraction = reading_place(self.text)
        self.assertEqual(find_reading_place(self.text, runs, fraction),
                         "120.0")


if __name__ == "__main__":
    unittest.main()
