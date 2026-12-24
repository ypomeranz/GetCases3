"""The cases opened lately (recent_cases), and their place among the
suggestions."""

import pathlib
import tempfile
import unittest
from unittest import mock

import recent_cases
import scotus_index
from opinion_citation import OpinionCitation
from recent_cases import RecentCases
from saved_cases import SavedCases
from scotus_index import Case, Index


def item(name, *cites, court="", year="1947"):
    return {"caseName": name, "citation": list(cites), "court_id": court,
            "dateFiled": f"{year}-01-01" if year else ""}


CARROLL = item("United States v. Carroll Towing Co.", "159 F.2d 169",
               court="ca2")
HELLER = item("Heller v. District of Columbia", "670 F.3d 1244",
              court="cadc", year="2011")
MILLER = item("Miller v. California", "413 U.S. 15", "93 S. Ct. 2607",
              court="scotus", year="1973")


class _WithAList(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "settings" / "recent.json"
        self.recent = RecentCases(lambda: self.path)

    def names(self, recent=None):
        return [r["name"] for r in (recent or self.recent).records]


class ListTests(_WithAList):

    def test_the_latest_opened_is_first_and_each_is_there_once(self):
        for case in (CARROLL, HELLER, CARROLL):
            self.recent.opened(case)
        self.assertEqual(self.names(), [CARROLL["caseName"],
                                        HELLER["caseName"]])

    def test_it_lasts_from_one_day_to_the_next(self):
        self.recent.opened(CARROLL)
        self.recent.opened(HELLER)
        self.assertEqual(RecentCases(lambda: self.path).records,
                         self.recent.records)
        self.assertEqual([p.name for p in self.path.parent.iterdir()],
                         ["recent.json"])

    def test_what_is_learned_later_leaves_it_in_its_place(self):
        self.recent.opened(item("Carroll Towing", "159 F. 2d 169", year=""))
        self.recent.opened(HELLER)
        self.recent.learned({**CARROLL, "citation": ["159 F.2d 169",
                                                     "1947 A.M.C. 1"]})
        self.assertEqual(self.names(), [HELLER["caseName"],
                                        CARROLL["caseName"]])
        self.assertEqual(self.recent.records[1], {
            "scholar_id": "", "name": CARROLL["caseName"], "court": "ca2",
            "cites": ["159 F.2d 169", "1947 A.M.C. 1"], "year": "1947"})

    def test_opened_again_by_a_poorer_link_it_loses_nothing(self):
        self.recent.opened(MILLER)
        self.recent.opened(item("Miller", "413 U.S. 15", year=""))
        self.assertEqual(self.recent.records, [{
            "scholar_id": "", "name": "Miller v. California",
            "cites": ["413 U.S. 15", "93 S. Ct. 2607"], "court": "scotus",
            "year": "1973"}])

    def test_a_citation_spaced_two_ways_is_one(self):
        self.recent.opened(item("Aiello v. Hansen", "359 F. Supp. 792",
                                "359 F.Supp. 792"))
        self.assertEqual(self.recent.records[0]["cites"],
                         ["359 F. Supp. 792"])

    def test_two_cases_on_a_page_are_two(self):
        self.recent.opened(item("United States v. Smith", "300 F.2d 1"))
        self.recent.opened(item("United States v. Jones", "300 F.2d 1"))
        self.assertEqual(len(self.names()), 2)

    def test_not_what_could_not_be_suggested(self):
        for case in ({}, item("", "1 F.2d 2"), item("opinion", "1 F.2d 2"),
                     item("Doe v. Roe"), item("Doe v. Roe", "609 U.S. ___")):
            self.recent.opened(case)
        self.assertEqual(self.names(), [])
        self.assertFalse(self.path.exists())

    def test_the_oldest_go(self):
        with mock.patch.object(recent_cases, "MOST", 3):
            for page in range(5):
                self.recent.opened(item(f"Doe{page} v. Roe", f"9 F.2d {page}"))
        self.assertEqual(self.names(), ["Doe4 v. Roe", "Doe3 v. Roe",
                                        "Doe2 v. Roe"])

    def test_a_file_that_cannot_be_read_is_an_empty_list(self):
        self.path.parent.mkdir()
        for text in ("", "{", '[{"name": "x"}]', "5"):
            self.path.write_text(text, encoding="utf-8")
            with mock.patch("builtins.print"):
                self.assertEqual(RecentCases(lambda: self.path).records, [])


class SuggestedTests(_WithAList):

    def test_the_court_s_own_are_told_from_the_rest(self):
        for case in (CARROLL, item("Roe v. Wade", "93 S. Ct. 705"), MILLER,
                     item("Nobody v. Knows", "413 U.S. 15")):
            self.recent.opened(case)
        court, others = self.recent.by_court()
        self.assertEqual([c.cite for c in court],
                         ["413 U.S. 15", "410 U.S. 113"])
        self.assertEqual([r["name"] for r in others],
                         ["Nobody v. Knows", CARROLL["caseName"]])

    def test_an_opened_case_of_another_court_leads_the_saved_ones(self):
        saved = [{"scholar_id": sid, "name": name, "cites": [cite],
                  "court": "ca9", "year": "1990"}
                 for sid, name, cite in (
                     ("1", "Adams v. Baker", "900 F.2d 1"),
                     ("2", "Adams v. Clark", "900 F.2d 200"))]
        self.recent.opened(item("Adams v. Clark", "900 F. 2d 200"))
        self.recent.opened(item("Adams v. Dunn", "10 P.2d 5", court="cal"))
        found = SavedCases(saved, self.recent.by_court()[1]).suggest(
            "adams", limit=9)
        self.assertEqual([(c.name, c.scholar_id) for c in found], [
            ("Adams v. Dunn", ""), ("Adams v. Clark", "2"),
            ("Adams v. Baker", "1")])


class OpenedAsTextTests(unittest.TestCase):

    def test_the_text_s_citation_describes_the_case(self):
        case = OpinionCitation([], item(
            "United States v. Carroll Towing Co.", "159 F.2d 169",
            court="ca2")).as_item()
        self.assertEqual((case["caseName"], case["citation"],
                          case["court_id"], case["dateFiled"][:4]),
                         ("United States v. Carroll Towing Co.",
                          ["159 F.2d 169"], "ca2", "1947"))


class IndexOrderTests(unittest.TestCase):

    CASES = [Case(20, page, "1900-01-08", "o", rank, name, (), "", caption)
             for page, rank, name, caption in (
                 (1, 900, "Miller v. Johnson", ""),
                 (10, 500, "Miller v. California", ""),
                 (100, 300, "Doe v. Millerton", ""),
                 (200, 200, "Doe v. Roe", "DOE v. ROE AND MILLER"),
                 (300, 100, "Miller v. Alabama", ""))]

    def pages(self, text, *opened, **kw):
        cases = [c for page in opened for c in self.CASES if c.page == page]
        return [c.page for c in Index(self.CASES).suggest(
            text, opened=cases, **kw)]

    def test_an_opened_case_leads_those_as_close_a_match(self):
        self.assertEqual(self.pages("miller"), [1, 10, 300, 100, 200])
        self.assertEqual(self.pages("miller", 300, 10),
                         [300, 10, 1, 100, 200])

    def test_one_less_close_comes_after_the_best(self):
        self.assertEqual(self.pages("miller", 100, limit=3), [1, 100, 10])

    def test_the_name_typed_whole_is_first_whatever_was_opened(self):
        self.assertEqual(self.pages("miller v. johnson", 300, 10)[0], 1)

    def test_one_matched_by_its_caption_alone_is_not_moved(self):
        self.assertEqual(self.pages("miller", 200), [1, 10, 300, 100, 200])

    def test_a_citation_being_typed(self):
        self.assertEqual(self.pages("20 US 1"), [1, 10, 100])
        self.assertEqual(self.pages("20 US 1", 100), [1, 100, 10])
        self.assertEqual(self.pages("20 US 10", 100), [10, 100])


class ShippedIndexTests(unittest.TestCase):

    def test_an_opened_case_leads_a_better_known_one(self):
        opened = scotus_index.by_cite("413 U.S. 15")
        self.assertNotEqual(scotus_index.suggest("miller")[0], opened[0])
        self.assertEqual(scotus_index.suggest("miller", opened=opened)[0],
                         opened[0])


if __name__ == "__main__":
    unittest.main()
