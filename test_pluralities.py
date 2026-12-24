"""Which Parts of a lead opinion only a plurality joined, by its opening and
its headings, in the brief checker and in what the reader copies."""

import gc
import tkinter as tk
import unittest
from unittest import mock

import brief_check
import pluralities
import quote_match
from brief_quotes import read_brief
from brief_check import Case, Record
from citation_fakes import cited_reader, copies
from google_scholar import Block, OpinionPart, Span
from opinion_notes import OpinionNotes
from pluralities import read_opening

PARTLY = (
    "JUSTICE PLUM announced the judgment of the Court and delivered the "
    "opinion of the Court with respect to Parts I, II-A, and III, and an "
    "opinion with respect to Parts II-B and IV, in which JUSTICE FIG joins.")
WHOLLY = ("Justice Plum announced the judgment of the Court and delivered an "
          "opinion, in which Justice Fig and Justice Pear join.")
_MORE = ("So the statute has it, and so the county has understood it since "
         "the first gate was hung. ") * 12


def _part(kind, *paragraphs, label=""):
    return OpinionPart(label, kind, [
        Block("para", [Span(text)]) for text in paragraphs])


def _copy(opening=PARTLY, headings="I II A B III IV", more=()):
    body = [opening]
    for number in headings.split():
        body += [number, f"The gate question of section {number} is an old "
                 f"one. {_MORE}"]
    return quote_match.copy_of_parts(
        [_part("header", "Plum v. Fig"), _part("majority", *body), *more],
        "a report")


class OpeningTests(unittest.TestCase):

    def _theirs(self, opening, *paths):
        lead = read_opening(opening)
        return [lead.is_courts(path) for path in paths]

    def test_an_opinion_of_the_court(self):
        for opening in (
                "JUSTICE PLUM delivered the opinion of the Court.",
                "JUSTICE PLUM delivered the opinion of the Court, in which "
                "JUSTICE FIG joined except as to Part III.",
                "MR. JUSTICE PLUM announced the judgment of the Court and "
                "delivered the opinion of the Court."):
            with self.subTest(opening=opening):
                self.assertIsNone(read_opening(opening))

    def test_a_pluralitys_throughout(self):
        for opening in (
                WHOLLY,
                "Chief Justice Plum announced the judgment of *681 the Court "
                "and delivered an opinion, in which Justice Fig joins.",
                "MR. JUSTICE PLUM announced the judgment of the Court.",
                "Judgment of the Court, and opinion of Mr. Justice Plum, Mr. "
                "Justice Fig, and Mr. Justice Pear, announced by Mr. Justice "
                "Plum."):
            with self.subTest(opening=opening):
                self.assertTrue(read_opening(opening).whole)

    def test_the_parts_of_each(self):
        self.assertEqual(
            self._theirs(PARTLY, (1,), (2,), (2, 1), (2, 1, 3), (2, 2), (4,)),
            [True, None, True, True, False, False])

    def test_ranges_of_parts_and_a_lost_dash(self):
        # Hamdan v. Rumsfeld, 548 U.S. 557, as static.case.law has it.
        self.assertEqual(self._theirs(
            "announced the judgment of the Court and delivered the opinion of "
            "the Court with respect to Parts I through IV, Parts VI through "
            "VI-D-iii, Part VI-D-v, and Part VII, and an opinion with respect "
            "to Parts V and VI-Div, in which Justice Souter joins.",
            (3,), (5,), (6, 2), (6, 4, 4), (6, 4, 5)),
            [True, False, True, False, True])

    def test_all_but_some(self):
        for opening in (
                "JUSTICE PLUM announced the judgment of the Court and "
                "delivered the opinion of the Court with respect to all but "
                "Part III-A, and an opinion with respect to Part III-A.",
                "JUSTICE PLUM delivered the opinion of the Court, except as "
                "to Part III-A."):
            with self.subTest(opening=opening):
                self.assertEqual(self._theirs(opening, (2,), (3,), (3, 1)),
                                 [True, None, False])

    def test_an_opinion_some_parts_of_which_are_the_courts(self):
        # Utility Air Regulatory Group v. EPA, 573 U.S. 302.
        self.assertEqual(self._theirs(
            "JUSTICE PLUM announced the judgment of the Court and delivered "
            "an opinion, Parts I and II of which were for the Court.",
            (1,), (2, 1), (3,)), [True, True, False])


class PlaceTests(unittest.TestCase):

    def _of(self, copy, number):
        place = copy.text.index(f"section {number} is")
        return pluralities.of(copy).part(place)

    def test_the_part_a_passage_is_in(self):
        copy = _copy()
        self.assertEqual(
            [self._of(copy, n) for n in "I II A B III IV".split()],
            [None, None, None, "II–B", None, "IV"])

    def test_nothing_is_said_where_a_heading_was_lost(self):
        copy = _copy(headings="I II B IV")
        # III's may begin anywhere after B.
        self.assertIsNone(self._of(copy, "B"))
        self.assertEqual(self._of(copy, "IV"), "IV")

    def test_another_writers_words_are_not_a_pluralitys(self):
        copy = _copy(WHOLLY, more=[_part(
            "dissent", "JUSTICE OAK, dissenting.", f"I disagree. {_MORE}")])
        found = pluralities.of(copy)
        self.assertEqual(found.part(copy.text.index("section I is")), "")
        self.assertIsNone(found.part(copy.text.index("I disagree")))

    def test_the_list_of_writings_tells_where_the_opinion_does_not(self):
        copy = quote_match.copy_of_parts([
            _part("header", "Plum v. Fig", "Plum, J., announced the judgment "
                  "of the Court and delivered an opinion, in which Fig, J., "
                  "joined. Oak, J., filed a dissenting opinion."),
            _part("majority", f"The gate was dark. {_MORE}")], "a report")
        self.assertEqual(pluralities.of(copy).part(
            copy.text.index("The gate was")), "")


class BriefTests(unittest.TestCase):

    def _codes(self, text, copy):
        class Shelf:
            def look_up(self, _cites):
                pass

            def case(self, cited):
                return Case(cited, lambda: Record(
                    names=["Plum v. Fig"], years=["1973"], courts=["scotus"],
                    first=100, last=140), [copy])

        report = brief_check.check(read_brief(f"ARGUMENT\n{text}\n"), Shelf())
        return [(f.level, f.text) for c in report.checked for f in c.findings
                if f.code == "plurality"]

    CITE = "Plum v. Fig, 410 U.S. 100, 120 (1973)"
    B = "“The gate question of section B is an old one.” "

    def test_a_quotation_from_a_part_that_is_a_pluralitys(self):
        said = self._codes(f"{self.B}{self.CITE}.", _copy())
        self.assertEqual(len(said), 1)
        self.assertEqual(said[0][0], "look")
        self.assertIn("Part II–B", said[0][1])

    def test_a_quotation_from_a_part_that_is_the_courts(self):
        self.assertEqual(self._codes(
            f"“The gate question of section A is an old one.” {self.CITE}.",
            _copy()), [])

    def test_a_brief_that_says_so(self):
        for says in (f"{self.B}{self.CITE} (plurality opinion).",
                     f"{self.B}{self.CITE} (opinion of Plum, J.).",
                     f"A plurality of the Court wrote: {self.B}{self.CITE}."):
            with self.subTest(says=says):
                self.assertEqual(self._codes(says, _copy()), [])

    def test_a_plurality_cited_and_not_quoted(self):
        said = self._codes(f"Gates must be lit. {self.CITE}. See also "
                           f"{self.CITE}.", _copy(WHOLLY))
        self.assertEqual(len(said), 1)
        self.assertIn("This is a plurality opinion", said[0][1])
        # Only some of it: which Part is cited is not known without pages.
        self.assertEqual(
            self._codes(f"Gates must be lit. {self.CITE}.", _copy()), [])


class CopyingTests(unittest.TestCase):
    """What a passage copied from the reader is cited as."""

    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        root.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        self.text = tk.Text(root)

    def _cited(self, words, note=""):
        lead = _part("majority", PARTLY, *(
            text for number in "I,II,A,*745 B,III,IV".split(",")
            for text in (number, f"Section {number[-1]} of it. {_MORE}")))
        dissent = _part("dissent", "JUSTICE OAK, dissenting.", "I disagree.",
                        label="Justice Oak, dissenting")
        facts = {"name": "Plum v. Fig", "cite": "410 U.S. 100",
                 "year": "1973", "court": ""}
        win = cited_reader(facts, lead, dissent, is_scotus=True)
        win.copies = copies([], parts=[lead, dissent])
        win._text, win._current_part = self.text, None
        win._notes = OpinionNotes(self.text, {})
        spans = []
        for which, part in enumerate((lead, dissent)):
            start = self.text.index("end-1c")
            for block in part.blocks:
                if note and block.text().startswith(note):
                    win._notes.called("f1", None)
                self.text.insert("end", block.text() + "\n")
            if note and not which:
                win._notes.begin("1", "f1")
                self.text.insert("end", "1 A note of the opinion's.\n")
                win._notes.finish()
            spans.append((start, self.text.index("end-1c"), which))
        win._places = mock.Mock(parts=lambda: spans)
        at = self.text.search(words, "1.0")
        with mock.patch.object(type(win), "_pages_on_screen",
                               return_value=None):
            return win._cite_passage((at, f"{at}+9c"))[0]

    def test_a_part_that_only_a_plurality_joined(self):
        self.assertEqual(self._cited("Section B"), "Plum v. Fig, 410 U.S. "
                         "100 (1973) (plurality opinion).")

    def test_a_part_that_is_the_courts(self):
        self.assertEqual(self._cited("Section A"),
                         "Plum v. Fig, 410 U.S. 100 (1973).")

    def test_a_note_is_of_the_part_that_calls_it(self):
        self.assertIn("(plurality opinion)",
                      self._cited("A note", note="Section V"))
        self.text.delete("1.0", "end")
        self.assertNotIn("plurality", self._cited("A note", note="Section A"))

    def test_a_dissent_is_its_writers(self):
        self.assertIn("(Oak, J., dissenting)", self._cited("I disagree"))


if __name__ == "__main__":
    unittest.main()
