"""A case is cited to the reporter whose pages the text on screen gives.

The citation is read off the copy of the opinion a window opens on.  Shown
CourtListener's copy of State v. Novembrino while Google Scholar was slow,
the window was cited to 105 N.J. 95 — the pages CourtListener's stars
follow.  Reloaded with Scholar's copy, whose stars follow the Atlantic
Reporter, the title and Copy with citation still said 105 N.J. 95, and a
pin read off Scholar's "*821" came out as "105 N.J. 95, 821".

Now, whenever another source's copy goes on screen — the reload button, the
Scholar switch, and back — the reporter is read again from that copy's own
pages, with what goes with a reporter (the court the date parenthetical
names, rule 10.4).  What was worked out about the case itself stays: its
name, its year, the court looked up since, a citation the reader edited.  A
copy without pages of its own, or with pages that follow none of the case's
reporters, leaves the citation as it was.  Each copy is also aligned with a
scan against its own reporter.

A passage with no star page before it is pinned to the first page of the
report the citation names.  A Scholar copy without star pages is cited to
the official reports its header prints — "105 N.J. 95" — though read against
the regional one, and its passages were pinned to that one's first page:
"105 N.J. 95, 820", a page of another book.
"""

import inspect
import os
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["GETCASES_SKIP_DEPENDENCY_PROMPT"] = "1"

from citation_fakes import copies, writers
from citation_lookup import Learned
from opinion_copies import OpinionCopy
from opinion_citation import OpinionCitation
import courtlistener_gui as g
import reader_window
import pin_cites
import scan_reading
from opinion_notes import Note, OpinionNotes
from google_scholar import Block, Span


ITEM = {"caseName": "State v. Novembrino", "court_id": "nj",
        "dateFiled": "1987-01-14",
        "citation": ["105 N.J. 95", "519 A.2d 820"]}
CAPTION = ("STATE OF NEW JERSEY, PLAINTIFF-RESPONDENT, v. ROBERT "
           "NOVEMBRINO, DEFENDANT-APPELLANT.")


def copy(*header, stars=()):
    """A copy of the opinion: centred header lines, then a paragraph with
    a star page for each of *stars*."""
    spans = [Span("Words on the first page. ")]
    for page in stars:
        spans += [Span(f"*{page}", pagenum=True),
                  Span(f" Words on page {page}. ")]
    return ([Block("center", [Span(line)]) for line in header]
            + [Block("para", [Span("The opinion of the Court was "
                                   "delivered by CLIFFORD, J.")]),
               Block("para", spans)])


# CourtListener's copy prints no parallel cites; its stars are the New
# Jersey Reports'.  Scholar's prints both, and its stars are the A.2d's.
COURTLISTENER = copy(CAPTION, stars=(96, 97))
SCHOLAR = copy("105 N.J. 95 (1987)", "519 A.2d 820", CAPTION,
               "Supreme Court of New Jersey.", stars=(821, 822))


def reader(opened_on=COURTLISTENER, item=ITEM):
    """A window opened on CourtListener's copy, as ReaderWindow's
    constructor leaves one."""
    win = object.__new__(reader_window.ReaderWindow)
    win._item = dict(item)
    win.copies = copies(opened_on, scholar=False)
    with patch("opinion_citation.load_config", return_value={}):
        win.citation = OpinionCitation(opened_on, win._item)
    win._writers = writers()
    win._win = Mock()
    win._app = None
    win._history_key = Mock(return_value="history-key")
    win.scan_view = Mock()
    return win


def show(win, mode, saved=None):
    """Put *mode*'s copy on screen, as its render does."""
    win.copies.shown = (win.copies.scholar if mode == "scholar"
                        else win.copies.other)
    with patch("opinion_citation.load_config",
               return_value={"citation_overrides": saved or {}}):
        win._cite_to_text_on_screen()


def scholar_arrives(win, blocks=SCHOLAR):
    """Scholar's copy handed to the window (see attach_scholar)."""
    win.copies.add(OpinionCopy(
        "scholar", url="https://scholar.google.com/scholar_case?case=99",
        blocks=blocks))


class ReloadedWithScholarTests(unittest.TestCase):
    def test_the_window_opened_cited_to_courtlistener_s_pages(self):
        win = reader()
        self.assertEqual(win.citation.cite, "105 N.J. 95")
        self.assertEqual(win._case_citation("96")[0],
                         "State v. Novembrino, 105 N.J. 95, 96 (1987).")

    def test_scholar_s_pages_give_the_title_and_the_copied_citation(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar")
        self.assertEqual(win.citation.cite, "519 A.2d 820")
        win._win.title.assert_called_with(
            "State v. Novembrino, 519 A.2d 820, 105 N.J. 95 (N.J. 1987)")
        # The regional reporter names no court: the parenthetical does.
        self.assertEqual(win._case_citation("821")[0],
                         "State v. Novembrino, 519 A.2d 820, 821 "
                         "(N.J. 1987).")

    def test_and_back_to_courtlistener_s_copy_its_own_pages_again(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar")
        show(win, "courtlistener")
        self.assertEqual(win.citation.cite, "105 N.J. 95")
        self.assertEqual(win.citation.facts["court"], "")
        win._win.title.assert_called_with(
            "State v. Novembrino, 105 N.J. 95, 519 A.2d 820 (1987)")

    def test_the_history_entry_and_the_scan_windows_are_told(self):
        win = reader()
        win._app = Mock()
        win.scan_view = Mock()
        scholar_arrives(win)
        show(win, "scholar")
        win._app.history.retitle.assert_called_once_with(
            "history-key",
            "State v. Novembrino, 519 A.2d 820, 105 N.J. 95 (N.J. 1987)")
        win.scan_view.retitle.assert_called_once()

    def test_the_same_copy_shown_again_is_not_read_again(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar")
        win._win.title.reset_mock()
        with patch("opinion_citation.read_facts") as read:
            show(win, "scholar")
        read.assert_not_called()
        win._win.title.assert_not_called()

    def test_pages_of_the_same_reporter_change_nothing(self):
        win = reader()
        scholar_arrives(win, copy("105 N.J. 95 (1987)", "519 A.2d 820",
                                  CAPTION, stars=(96, 97)))
        show(win, "scholar")
        self.assertEqual(win.citation.cite, "105 N.J. 95")
        win._win.title.assert_not_called()
        # …though Scholar's parallel cites are known from now on.
        self.assertIn("519 A.2d 820", win.citation.header_cites)


class WhatStaysTests(unittest.TestCase):
    def test_a_copy_without_pages_leaves_the_citation_alone(self):
        win = reader()
        scholar_arrives(win, copy("105 N.J. 95 (1987)", "519 A.2d 820",
                                  CAPTION))
        show(win, "scholar")
        self.assertEqual(win.citation.cite, "105 N.J. 95")
        win._win.title.assert_not_called()

    def test_nor_pages_that_follow_none_of_the_case_s_reporters(self):
        win = reader()
        scholar_arrives(win, copy(CAPTION, stars=(4402, 4403)))
        show(win, "scholar")
        self.assertEqual(win.citation.cite, "105 N.J. 95")

    def test_back_on_the_copy_it_opened_on_the_window_s_own_citation(self):
        # Opened on a Scholar copy without pages: cited as its header and
        # the case's cites allow.  CourtListener's copy, with New Jersey
        # pages, is cited to them; back on Scholar's, the citation it had.
        win = reader(opened_on=copy("105 N.J. 95 (1987)", "519 A.2d 820",
                                    CAPTION))
        opened_on = win.copies.other.blocks
        win.copies = copies(opened_on)
        win.copies.add(OpinionCopy("courtlistener", blocks=COURTLISTENER))
        opened = (win.citation.cite, win.citation.facts["display_cite"], win.citation.facts["court"])
        show(win, "courtlistener")
        self.assertEqual(win.citation.cite, "105 N.J. 95")
        show(win, "scholar")
        self.assertEqual(
            (win.citation.cite, win.citation.facts["display_cite"], win.citation.facts["court"]),
            opened)

    def test_the_case_s_name_and_year_stay(self):
        win = reader()
        win.citation.facts["name"] = "State v. Novembrino (looked up)"
        win.citation.facts["year"] = "1987"
        scholar_arrives(win, copy("519 A.2d 820 (1986)", "105 N.J. 95",
                                  "STATE v. SOMEONE ELSE.", stars=(821,)))
        show(win, "scholar")
        self.assertEqual(win.citation.cite, "519 A.2d 820")
        self.assertEqual(win.citation.facts["name"], "State v. Novembrino (looked up)")
        self.assertEqual(win.citation.facts["year"], "1987")

    def test_a_year_only_the_new_copy_gives_is_taken(self):
        win = reader(item=dict(ITEM, dateFiled=""))
        self.assertEqual(win.citation.facts["year"], "")
        scholar_arrives(win)
        show(win, "scholar")
        self.assertEqual(win.citation.facts["year"], "1987")

    def test_a_court_looked_up_since_is_named_for_the_new_reporter(self):
        win = reader(item={k: v for k, v in ITEM.items() if k != "court_id"})
        # What CourtListener was asked for.
        win._citation_learned(Learned("", "1987", "", "nj"))
        self.assertEqual((win.citation.facts["court"], win.citation.facts["court_id"]), ("", "nj"))
        scholar_arrives(win, copy("519 A.2d 820", "105 N.J. 95", CAPTION,
                                  stars=(821,)))
        show(win, "scholar")
        self.assertEqual(win.citation.facts["court"], "N.J.")

    def test_a_lookup_answered_after_the_switch_names_the_new_reporter_s(self):
        win = reader(item={k: v for k, v in ITEM.items() if k != "court_id"})
        scholar_arrives(win, copy("519 A.2d 820", "105 N.J. 95", CAPTION,
                                  stars=(821,)))
        show(win, "scholar")
        # Asked about 105 N.J. 95, which needs no court; answered for the
        # A.2d now cited, which does.
        win._citation_learned(Learned("", "1987", "", "nj"))
        self.assertEqual(win.citation.facts["court"], "N.J.")
        self.assertTrue(win._case_citation("821")[0].endswith(
            ", 519 A.2d 820, 821 (N.J. 1987)."))

    def test_a_citation_the_reader_edited_still_names_the_window(self):
        win = reader()
        win.citation.edited = "State v. Novembrino, 105 N.J. 95 (1987)"
        scholar_arrives(win)
        show(win, "scholar")
        win._win.title.assert_called_with(
            "State v. Novembrino, 105 N.J. 95 (1987)")

    def test_one_saved_under_scholar_s_page_is_found(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar", saved={"scholar:99": "Novembrino, 519 A.2d 820"})
        self.assertEqual(win.citation.edited,
                         "Novembrino, 519 A.2d 820")
        self.assertIn("scholar:99", win.citation.keys)


class AlignedAgainstEachCopysReporterTests(unittest.TestCase):
    """A scan is matched to each copy by that copy's own star pages."""

    def windows_sources(self, win):
        for held in win.copies:
            held.parts = [SimpleNamespace(blocks=held.blocks, footnotes=[])]
        return win._texts_to_align()

    def test_each_copy_s_own_reporter_while_courtlistener_s_is_shown(self):
        win = reader()
        scholar_arrives(win)
        sources = self.windows_sources(win)
        self.assertEqual(sources["scholar"].native_cite, "519 A.2d 820")
        self.assertEqual(sources["courtlistener"].native_cite, "105 N.J. 95")

    def test_and_while_scholar_s_is(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar")
        sources = self.windows_sources(win)
        self.assertEqual(sources["scholar"].native_cite, "519 A.2d 820")
        self.assertEqual(sources["courtlistener"].native_cite, "105 N.J. 95")

    def test_the_alignment_takes_the_source_s_own(self):
        source = SimpleNamespace(native_cite="519 A.2d 820")
        with patch.object(reader_window.opinion_location, "align_opinion_locations",
                          return_value="map") as align:
            maps = scan_reading.align(
                {"scholar": source}, {"pages": [], "pdf_cite": "105 N.J. 95"})
        self.assertEqual(maps, {"scholar": "map"})
        self.assertEqual(align.call_args.kwargs["native_cite"],
                         "519 A.2d 820")


class PinBeforeAnyStarPageTests(unittest.TestCase):
    """A passage no star page comes before is on the first page — of the
    report the citation names."""

    PASSAGE = "A passage to quote from the opinion."

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def pin(self, win, before="", note=False):
        """Pin the passage, set after *before* in the window's text — in a
        footnote of its own, with *note*."""
        txt = tk.Text(self.root)
        txt.insert("end", "Words of the opinion. ")
        if before:
            txt.insert("end", before, ("pagenum",))
        txt.insert("end", " " + self.PASSAGE)
        start = txt.search(self.PASSAGE, "1.0")
        end = f"{start}+{len(self.PASSAGE)}c"
        win._text = txt
        win._current_part = None
        # No scan is matched to it.
        win.scan_places = SimpleNamespace(
            cited_pages=lambda: None, cited_slip_pages=lambda: None)
        win._notes = OpinionNotes(txt, {})
        if note:
            win._notes.notes.append(Note(start, end, "1", None))
        return pin_cites.pin_cite(txt, win._notes, win._pages_on_screen(),
                                  start, end)

    def starless(self):
        win = reader(opened_on=copy("105 N.J. 95 (1987)", "519 A.2d 820",
                                    CAPTION))
        win.copies = copies(win.copies.other.blocks)
        self.assertEqual((win.citation.cite, win.citation.facts["display_cite"]),
                         ("519 A.2d 820", "519 A.2d 820"))
        return win

    def test_a_copy_all_on_a_page_of_another_report_pins_none(self):
        # It is headed by the New Jersey Reports, whose page it would be.
        win = self.starless()
        with patch.object(pin_cites, "pin_cite") as pinned:
            self.pin(win)
        self.assertIsNone(pinned.call_args.args[2])
        self.assertEqual(win._case_citation(None)[0],
                         "State v. Novembrino, 519 A.2d 820 (N.J. 1987).")

    def test_one_of_the_report_it_is_cited_to_pins_its_page(self):
        for note, pin in ((False, "820"), (True, "820 n.1")):
            win = reader(opened_on=copy("519 A.2d 820 (1987)", "105 N.J. 95",
                                        CAPTION))
            win.copies = copies(win.copies.other.blocks)
            self.assertEqual(self.pin(win, note=note), pin)

    def test_with_star_pages_the_first_page_of_those_they_follow(self):
        win = reader()
        scholar_arrives(win)
        show(win, "scholar")
        self.assertEqual(self.pin(win), "820")
        self.assertEqual(self.pin(win, before="*821"), "821")
        # Not a second report's, which the copy gives with another star.
        self.assertEqual(self.pin(win, before="**97"), "820")

    def test_a_citation_of_several_reports_leaves_it_to_the_one_paginated(self):
        win = reader()
        win.citation.facts.update(cite="622 N.W.2d 449",
                       display_cite="2001 WI 1, 240 Wis. 2d 1, 622 N.W.2d 449")
        self.assertEqual(pin_cites.first_page_cited(win.citation.facts), 449)


class EveryCopyGoesThroughItTests(unittest.TestCase):
    """The reload button, the Scholar switch and the switch back all render
    through one method, which reads the citation from the copy it shows."""

    def test_the_render_cites_to_the_copy_it_puts_up(self):
        source = inspect.getsource(reader_window.ReaderWindow._render)
        self.assertLess(source.index("self.copies.shown = copy"),
                        source.index("self._cite_to_text_on_screen()"))


if __name__ == "__main__":
    unittest.main()
