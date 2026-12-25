"""A slip opinion's own pages, which a recent Supreme Court case is cited by
until a report has numbered it (Bluebook rule 10.8.1(b)): "Salazar v.
Paramount Glob., No. 25-459, slip op. at 6 (U.S. Dec. 9, 2026)"."""

import tkinter as tk
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import pin_cites
import reader_margins
import reader_window
import slip_opinion
from case_citation import case_citation
from case_facts import read_facts
from citation_fakes import citation
from citation_overrides import edited_citation_parts
from google_scholar import Block, Span
from opinion_citation import OpinionCitation
from opinion_notes import Note
from opinion_writers import OpinionWriters
from scan_places import ScanPlaces
from slip_opinion import SlipPage, SlipSection
from text_places import TextPlaces


def _page(*lines):
    """A page's glyphs, as they are read from a PDF: *lines* from the top."""
    glyphs = []
    for at, line in enumerate(lines):
        for n, ch in enumerate(line):
            left, foot = 100 + 6 * n, 700 - 14 * at
            # A hyphen is a sliver, wherever on the line it stands.
            box = ((left, foot + 4.2, left + 5.5, foot + 5)
                   if ch in "-\ufffe" else (left, foot, left + 5.5, foot + 8))
            glyphs.append((ch, box))
    return glyphs


ODD = "Cite as: 610 U. S. ____ (2026) {}"
EVEN = "{} SALAZAR v. PARAMOUNT GLOBAL"


def _opinion():
    """A syllabus of two pages, the Court's opinion, and a dissent."""
    return [
        _page("(Slip Opinion) OCTOBER TERM, 2026 1", "Syllabus", "Held: Yes."),
        _page(EVEN.format(2), "Syllabus", "Affirmed."),
        _page(ODD.format(1), "Opinion of the Court", "It is so."),
        _page(EVEN.format(2), "Opinion of the Court", "It is still so."),
        _page("a map of the place"),
        _page(EVEN.format(4), "Opinion of the Court", "It is so ordered."),
        _page(ODD.format(1), "ALITO, J., dissenting",
              "JUSTICE ALITO, with whom JUSTICE THOMAS joins, dis\ufffe",
              "senting from the denial of certiorari.", "I would not."),
        _page(EVEN.format(2), "ALITO, J., dissenting", "Not at all."),
    ]


SECTIONS = [SlipSection("Syllabus", "syllabus", 0),
            SlipSection("Opinion of the Court", "majority", 2),
            SlipSection("Alito, J., dissenting", "dissent", 6)]


class PrintedNumbersTests(unittest.TestCase):
    def test_each_writing_is_numbered_from_one(self):
        # The map has no number; it comes after the page before it.
        self.assertEqual(slip_opinion.printed_page_numbers(_opinion()),
                         [1, 2, 1, 2, 3, 4, 1, 2])

    def test_only_a_slip_opinion_has_such_pages(self):
        # A preliminary print is headed with the U.S. Reports' page.
        self.assertEqual(slip_opinion.printed_page_numbers([
            _page("Cite as: 609 U. S. 422 (2026) 423", "Syllabus")]), [])
        self.assertEqual(slip_opinion.slip_pages([], []), ())

    def test_the_pages_say_whose_they_are(self):
        pages = slip_opinion.slip_pages(_opinion(), SECTIONS)
        self.assertEqual([page.run for page in pages],
                         [0, 0, 1, 1, 1, 1, 2, 2])
        self.assertEqual([page.syllabus for page in pages],
                         [True] * 2 + [False] * 6)
        dissent = ("JUSTICE ALITO, with whom JUSTICE THOMAS joins, "
                   "dissenting from the denial of certiorari.")
        self.assertEqual([page.byline for page in pages],
                         [""] * 6 + [dissent] * 2)

    def test_an_order_before_an_opinion_is_nobody_s(self):
        pages = slip_opinion.slip_pages([
            _page(ODD.format(1), "SUPREME COURT OF THE UNITED STATES",
                  "The application is granted."),
            _page(EVEN.format(2), "JACKSON, J., dissenting",
                  "JUSTICE JACKSON, dissenting.", "I dissent."),
            _page(ODD.format(3), "JACKSON, J., dissenting", "Still."),
        ], [SlipSection("Syllabus", "syllabus", 0),
            SlipSection("Jackson, J., dissenting", "dissent", 1)])
        self.assertEqual(pages, (
            SlipPage(1, 0), SlipPage(2, 0, False, "JUSTICE JACKSON, dissenting."),
            SlipPage(3, 0, False, "JUSTICE JACKSON, dissenting.")))


class BrokenWordTests(unittest.TestCase):
    def text(self, *lines):
        return slip_opinion.to_clean_text([
            _page(*(f"{line:<60}" for line in lines))])

    def test_a_word_broken_at_a_line_s_end_is_whole(self):
        self.assertIn("the defendant was",
                      self.text("He said that the defend\ufffe", "ant was."))

    def test_a_hyphen_has_no_gap_before_it(self):
        self.assertIn("so-called rule", self.text("The so-called rule."))

    def test_a_compound_keeps_its_hyphen(self):
        text = self.text("An implicit-bias rule, or implicit\ufffe",
                         "bias training, for a majority\ufffe", "Black town.")
        self.assertIn("or implicit-bias training", text)
        self.assertIn("majority-Black", text)


class BylineTests(unittest.TestCase):
    def test_whose_the_opinion_is(self):
        said = OpinionWriters(lambda: [], True).by_byline
        for byline, writer in (
                ("JUSTICE ALITO, with whom JUSTICE THOMAS joins, dissenting "
                 "from the denial of certiorari.",
                 "Alito, J., dissenting from the denial of certiorari"),
                ("Statement of JUSTICE GORSUCH respecting the denial of "
                 "certiorari.", "statement of Gorsuch, J., respecting the "
                 "denial of certiorari"),
                ("Statement of GORSUCH, J.", "statement of Gorsuch, J."),
                ("KAGAN, J., dissenting", "Kagan, J., dissenting"),
                ("Per Curiam", "per curiam"), ("", "")):
            self.assertEqual(said(byline), writer)


FACTS = {"name": "Salazar v. Paramount Glob.", "cite": "", "display_cite": "",
         "court": "", "year": "2026", "docket_cite": "No. 25-459",
         "docket_paren": "U.S. Dec. 9, 2026", "omit_parenthetical": "",
         "pin_kind": "page"}


class WordingTests(unittest.TestCase):
    def test_a_page_of_the_slip_opinion(self):
        self.assertEqual(
            case_citation(FACTS, "6 n.2", writer="Barrett, J., concurring",
                          slip=True)[0],
            "Salazar v. Paramount Glob., No. 25-459, slip op. at 6 n.2 "
            "(U.S. Dec. 9, 2026) (Barrett, J., concurring).")

    def test_a_report_with_no_pages_yet_is_passed_over_for_it(self):
        reported = {**FACTS, "cite": "147 S. Ct. 123"}
        self.assertEqual(
            case_citation(reported, "6", slip=True)[0],
            "Salazar v. Paramount Glob., No. 25-459, slip op. at 6 "
            "(U.S. Dec. 9, 2026).")
        self.assertEqual(case_citation(reported)[0],
                         "Salazar v. Paramount Glob., 147 S. Ct. 123 (2026).")

    def test_in_a_citation_the_reader_has_edited(self):
        for base, before, after in (
                ("Salazar v. Paramount, No. 25-459 (U.S. Dec. 9, 2026)",
                 ", No. 25-459", " (U.S. Dec. 9, 2026)"),
                ("Salazar v. Paramount, 610 U.S. ___ (2026)",
                 ", 610 U.S. ___", " (2026)")):
            self.assertEqual(
                edited_citation_parts(base, "slip op. at 6", ("syllabus",)),
                ("Salazar v. Paramount",
                 f"{before}, slip op. at 6{after} (syllabus)", ""))


ITEM = {"caseName": "Salazar v. Paramount Global", "court_id": "scotus",
        "court": "scotus", "citation": ["610 U.S. ___"],
        "dateFiled": "2026-12-09", "docketNumber": "25-459"}
TITLE = "Salazar v. Paramount Glob., No. 25-459 (U.S. Dec. 9, 2026)"


class UnreportedCaseTests(unittest.TestCase):
    def test_a_volume_without_a_page_is_no_citation(self):
        facts = read_facts([], ITEM)
        self.assertEqual((facts["cite"], facts["docket_cite"],
                          facts["docket_paren"]),
                         ("", "No. 25-459", "U.S. Dec. 9, 2026"))
        self.assertEqual(OpinionCitation([], ITEM).title(), TITLE)

    def test_it_is_better_than_nothing(self):
        item = {key: value for key, value in ITEM.items()
                if key != "docketNumber"}
        self.assertEqual(OpinionCitation([], item).automatic(),
                         "Salazar v. Paramount Glob., 610 U.S. ___ (2026)")

    def test_the_syllabus_s_own_line_gives_the_docket_and_the_day(self):
        # CourtListener's text sets it as a paragraph like any other.
        blocks = [Block("para", [Span(line)]) for line in (
            "SALAZAR v. PARAMOUNT GLOBAL",
            "No. 25–459. Argued October 14, 2026—Decided December 9, 2026",
            "This case is about No. 24-1, decided January 2, 2025.")]
        facts = read_facts(blocks, {
            "caseName": "Salazar v. Paramount Global", "court_id": "scotus",
            "citation": []})
        self.assertEqual((facts["docket_cite"], facts["docket_paren"]),
                         ("No. 25-459", "U.S. Dec. 9, 2026"))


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
        self.text = tk.Text(self.root)
        self.addCleanup(self.text.destroy)
        for n in range(1, 101):
            self.text.insert("end", f"Line {n} of it.\n")


class PinTests(_TextCase):
    STARTS = [("5.0", SlipPage(1, 0, True)), ("20.0", SlipPage(1, 1)),
              ("40.0", SlipPage(2, 1)), ("60.0", SlipPage(3, 1)),
              ("80.0", SlipPage(1, 2)), ("90.0", SlipPage(2, 2))]

    def setUp(self):
        super().setUp()
        self.pages = pin_cites.SlipPages(
            self.text, self.STARTS, lambda note: note.fid and "61.0")

    def test_the_page_or_pages_of_a_passage(self):
        self.assertEqual(self.pages.pin("41.0", "41.9"), "2")
        self.assertEqual(self.pages.pin("41.0", "61.0"), "2-3")
        self.assertEqual(self.pages.pin("91.0", "92.0"), "2")

    def test_what_comes_before_the_first_is_on_it(self):
        self.assertEqual(self.pages.pin("1.0", "2.0"), "1")

    def test_a_passage_into_the_next_writing_stops_at_its_own(self):
        # Its page 1 does not follow page 3.
        self.assertEqual(self.pages.pin("61.0", "91.0"), "3")

    def test_a_note_is_on_the_page_that_calls_it(self):
        note = Note("95.0", "96.0", "4", None, "f")
        self.assertEqual(self.pages.note_page(note), 3)
        self.assertIsNone(
            self.pages.note_page(Note("95.0", "96.0", "4", None, "")))


class PlacesTests(_TextCase):
    def places(self, cite="", edited="", **known):
        def at(line):
            return NS(block_id=None, text_offset=sum(
                len(f"Line {n} of it.\n") for n in range(1, line)))

        found = NS(**{
            "navigation_ready": True, "copy_ready": False, "copy_cite": "",
            "pages_ready": True, "source": NS(runs=()), "anchors": (),
            "slip_pages": (SlipPage(1, 0), SlipPage(2, 0), SlipPage(1, 1)),
            "boundaries": [NS(pdf_page=page, address=at(line))
                           for page, line in ((0, 1), (1, 30), (2, 60))],
            **known})
        case = citation({**FACTS, "cite": cite})
        case.edited = edited
        scan = ScanPlaces(
            self.text, TextPlaces(self.text),
            NS(notes=[], marker=lambda side, fid: None), case,
            map_for=lambda mode: found, saved=lambda: None, part=lambda: None,
            justifier=mock.Mock(), margins=mock.Mock(), jumps=mock.Mock())
        scan.install()
        return scan

    def test_the_slip_opinion_s_pages_are_marked_in_the_text(self):
        scan = self.places()
        self.assertEqual([(number, self.text.index(mark))
                          for number, mark in scan.numbered()],
                         [(1, "1.0"), (2, "30.0"), (1, "60.0")])
        self.assertEqual(scan.cited_slip_pages().pin("31.0", "32.0"), "2")
        self.assertIsNone(scan.cited_pages())
        scan.clear()
        self.assertIsNone(scan.cited_slip_pages())
        self.assertEqual(scan.numbered(), [])

    def test_they_are_not_shown_beside_a_report_s_own(self):
        # The text and the scan are matched all the same, to go between them.
        scan = self.places(cite="147 S. Ct. 123")
        self.assertEqual(scan.numbered(reported=True), [])
        self.assertEqual(len(scan.slip_pages), 3)

    def test_the_u_s_reports_pages_are_shown_beside_a_report_s_own(self):
        scan = self.places(cite="147 S. Ct. 123")
        scan.pages = {593: "1.0"}
        self.assertEqual(scan.numbered(reported=True), [(593, "1.0")])

    def test_not_where_a_report_s_pages_are_the_ones_to_cite(self):
        self.assertIsNone(
            self.places(cite="603 U.S. 593").cited_slip_pages())
        self.assertIsNone(self.places(
            edited="Salazar v. Paramount, 147 S. Ct. 123 (2026)"
        ).cited_slip_pages())
        self.assertIsNotNone(
            self.places(cite="147 S. Ct. 123").cited_slip_pages())
        self.assertIsNotNone(self.places(
            edited="Salazar v. Paramount, No. 25-459 (U.S. Dec. 9, 2026)"
        ).cited_slip_pages())

    def test_not_where_the_text_was_matched_too_loosely(self):
        self.assertIsNone(self.places(pages_ready=False).cited_slip_pages())


class ShownNumbersTests(unittest.TestCase):
    """Which page numbers the reader shows beside the text."""
    SLIP = [("1.0", SlipPage(1, 0))]

    def shown(self, printed, part=None, begins_on=None):
        scan = ScanPlaces.__new__(ScanPlaces)
        scan.pages, scan.slip_pages = {}, self.SLIP
        win = reader_window.ReaderWindow.__new__(reader_window.ReaderWindow)
        win._places, win._current_part = NS(pages=printed), part
        win.scan_places = scan
        win.copies = NS(shown=NS(page_at=lambda which: begins_on))
        return win._page_numbers()

    def test_the_slip_opinion_s_only_where_the_text_has_none(self):
        self.assertEqual(self.shown({}), ({}, [(1, "1.0")]))
        self.assertEqual(self.shown({123: "2.0"}), ({123: "2.0"}, []))

    def test_a_part_by_itself_with_no_star_in_it(self):
        self.assertEqual(self.shown({}, part=2, begins_on=131), ({}, []))
        self.assertEqual(self.shown({}, part=2), ({}, [(1, "1.0")]))


class CitedPagesTests(_TextCase):
    """Which pages a passage of a part shown by itself, with no star in it,
    is cited to."""

    def pages(self, part, begins_on, scholar):
        win = reader_window.ReaderWindow.__new__(reader_window.ReaderWindow)
        win._text, win._current_part = self.text, part
        win.citation = citation({**FACTS, "cite": "147 S. Ct. 123"})
        win.scan_places = NS(cited_pages=lambda: None,
                             cited_slip_pages=lambda: "the slip opinion's")
        win.copies = NS(shown=NS(page_at=lambda which: begins_on,
                                 is_scholar=scholar))
        return win._pages_on_screen()

    def test_the_report_s_page_it_is_on(self):
        for scholar in (True, False):
            pages = self.pages(2, 131, scholar)
            self.assertEqual(pages.pin("3.0", "4.0"), "131")
        self.assertEqual(
            case_citation({**FACTS, "cite": "147 S. Ct. 123"}, "131",
                          writer="Thomas, J., concurring")[0],
            "Salazar v. Paramount Glob., 147 S. Ct. 123, 131 (2026) "
            "(Thomas, J., concurring).")

    def test_the_slip_opinion_s_where_no_report_s_is_known(self):
        self.assertEqual(self.pages(2, None, True), "the slip opinion's")
        self.assertEqual(self.pages(None, 131, True), "the slip opinion's")


class MarginTests(_TextCase):
    def margins(self, **known):
        made = reader_margins.ReaderMargins(
            self.root, self.text, narrow=True, size=12, background="white",
            on_width=lambda: None, **{
                "pages": lambda: ({}, [(1, "1.0"), (2, "3.0"), (1, "5.0")]),
                "parts": lambda: [], **known})
        self.addCleanup(made.pages.canvas.destroy)
        self.addCleanup(made.parts.canvas.destroy)
        return made

    def test_a_text_not_laid_out_yet_is_not_measured(self):
        # One pixel wide, it takes Tk half a minute.
        margins = self.margins()
        self.assertEqual(self.text.winfo_width(), 1)
        with mock.patch.object(margins.parts, "draw") as parts, \
                mock.patch.object(margins.pages, "draw") as pages:
            margins.redraw_soon()
            self.root.update_idletasks()
            margins._text_measured()
            parts.assert_not_called()
            pages.assert_not_called()
            with mock.patch.object(self.text, "winfo_width",
                                   return_value=600):
                margins.redraw_soon()
                self.root.update_idletasks()
            parts.assert_called_once_with()
            pages.assert_called_once_with()

    def test_numbers_that_start_again_are_each_shown(self):
        margins = self.margins()
        lines = {"1.0": 10, "3.0": 40, "5.0": 70}
        with mock.patch.object(
                self.text, "dlineinfos", create=True,
                side_effect=lambda marks: [
                    (0, lines[mark], 100, 14, 10) for mark in marks]):
            rows = margins.pages._rows([(1, "1.0"), (2, "3.0"), (1, "5.0")])
        self.assertEqual({y: page for y, (page, _h) in rows.items()},
                         {17: 1, 47: 2, 77: 1})


if __name__ == "__main__":
    unittest.main()
