"""The courts of appeals' cases at hand offline (appeals_index)."""

import unittest
from unittest import mock

import appeals_index
import scotus_index
import spotlight_search
from appeals_index import Case, Index
from spotlight_fakes import make_search

#: The most cited first, as in the file.
LINES = """\
United States v. Smith\t440\tf3d\t704\tca5\t2006
United States v. Carroll Towing Co.\t159\tf2d\t169\tca2\t1947
Smith v. Jones\t256\tf3d\t1135\tca11\t2001
Int'l Shoe Co. v. Lewine\t68\tf2d\t517\tca5\t1934
ACLU v. Clapper\t785\tf3d\t787\tca2\t2015
Carroll v. Moran Towing & Transp. Co.\t88\tf2d\t144\tca9\t1937
United States v. Carroll Towing Co.\t160\tf2d\t482\tca2\t1947
Env't Def. Fund v. EPA\t159\tf2d\t16\tcadc\t1996
Peña v. Travis\t159\tf\t169\tca2\t1908
"""


def _names(cases):
    return [case.name for case in cases]


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.index = Index(LINES)

    def cites(self, text, **options):
        return [case.cite for case in self.index.suggest(text, **options)]

    def test_a_case_is_made_of_its_line(self):
        self.assertEqual(len(self.index), 9)
        self.assertEqual(self.index.suggest("moran")[0], Case(
            "Carroll v. Moran Towing & Transp. Co.", 88, "F.2d", 144, "ca9",
            "1937"))
        self.assertEqual(_names(self.index.suggest("pena")),
                         ["Peña v. Travis"])

    def test_the_closest_name_first_and_then_the_most_cited(self):
        self.assertEqual(self.cites("united states v. c"),
                         ["159 F.2d 169", "160 F.2d 482"])
        self.assertEqual(self.cites("carroll towing"),
                         ["159 F.2d 169", "160 F.2d 482", "88 F.2d 144"])
        self.assertEqual(self.cites("smith", limit=1), ["440 F.3d 704"])

    def test_us_v_is_united_states_v(self):
        for text in ("us v. carroll", "U.S. v. Carroll"):
            self.assertEqual(self.cites(text),
                             ["159 F.2d 169", "160 F.2d 482"])

    def test_words_the_index_abbreviates(self):
        for text, cite in (
                ("international shoe", "68 F.2d 517"),
                ("international shoe comp", "68 F.2d 517"),
                ("environmental defense fund v. epa", "159 F.2d 16"),
                ("American Civil Liberties Union v. Cl", "785 F.3d 787")):
            with self.subTest(text=text):
                self.assertEqual(self.cites(text)[:1], [cite])

    def test_by_citation_whole_or_not(self):
        for text, cites in (
                ("159 F.2d 169", ["159 F.2d 169"]),
                ("159 f2d 16", ["159 F.2d 16", "159 F.2d 169"]),
                ("159 F.", ["159 F.2d 169", "159 F.2d 16", "159 F. 169"]),
                ("159 F.3d", []), ("159", []), ("410 U.S. 113", [])):
            with self.subTest(text=text):
                self.assertEqual(self.cites(text), cites)

    def test_a_name_with_its_citation_or_year(self):
        self.assertEqual(
            self.cites("United States v. Carroll Towing Co., 159 F.2d 169"),
            ["159 F.2d 169", "160 F.2d 482"])
        self.assertEqual(self.cites("smith 2001"), ["256 F.3d 1135"])

    def test_too_little_to_go_on(self):
        for text in ("", "s", "of the", "v."):
            self.assertEqual(self.cites(text), [])

    def test_a_whole_name(self):
        self.assertEqual(_names(self.index.named("ACLU v. Clapper")),
                         ["ACLU v. Clapper"])
        self.assertEqual(self.index.named("ACLU v. Clap"), [])

    def test_an_index_that_is_not_there(self):
        self.assertEqual(Index("").suggest("smith"), [])
        self.assertEqual(Index("").suggest("159 F.2d"), [])


class ReadingTests(unittest.TestCase):
    def test_nothing_waits_for_it(self):
        with mock.patch.object(appeals_index.FILE, "loaded", None), \
                mock.patch.object(appeals_index.FILE, "text") as read:
            self.assertEqual(appeals_index.suggest("smith"), [])
            self.assertEqual(appeals_index.named("smith"), [])
        read.assert_not_called()

    def test_a_file_that_cannot_be_read(self):
        with mock.patch.object(appeals_index.FILE, "filename", "none.gz"), \
                mock.patch("builtins.print"):
            self.assertEqual(appeals_index.FILE.text(), "")


class ShippedIndexTests(unittest.TestCase):
    """The index as shipped."""

    @classmethod
    def setUpClass(cls):
        cls.index = appeals_index.index()

    def test_well_known_cases_as_they_are_typed(self):
        for text, cite, court, year in (
                ("us v carroll tow", "159 F.2d 169", "ca2", "1947"),
                ("newman v. piggie", "377 F.2d 433", "ca4", "1967"),
                ("frye v. united", "293 F. 1013", "cadc", "1923"),
                ("sec v. texas gulf", "401 F.2d 833", "ca2", "1968"),
                ("john wiley & sons v. kirtsaeng", "654 F.3d 210", "ca2",
                 "2011")):
            with self.subTest(text=text):
                found = self.index.suggest(text)
                self.assertEqual(
                    (found[0].cite, found[0].court, found[0].year),
                    (cite, court, year))

    def test_every_series_is_in_it(self):
        for cite in ("100 F. 1", "999 F.2d", "935 F.3d", "950 F.3d",
                     "1 F.4th", "180 F.4th"):
            self.assertTrue(self.index.suggest(cite), cite)

    def test_every_line_can_be_shown(self):
        for i in range(0, len(self.index), 997):
            case = self.index._case(i)
            self.assertTrue(case.name)
            self.assertRegex(case.year, r"^(18[89]|19\d|20\d)\d$")
            self.assertRegex(case.court, r"^(ca\d+|cadc|cafc|ccpa|tecoa)$")


class SearchRowsTests(unittest.TestCase):
    """The rows a search shows at once from the index."""

    def rows(self, query):
        search = make_search(query)
        with mock.patch.object(appeals_index.FILE, "loaded", Index(LINES + "".join(
                f"Doe v. Roe\t{n}\tf3d\t1\tca9\t2001\n" for n in range(4)))), \
                mock.patch.object(scotus_index, "_index",
                                  scotus_index.Index([])):
            search._add_indexed_cases()
        return [row["case"][0] for row in search.view.rows]

    def test_a_name_that_settles_the_case(self):
        self.assertEqual(self.rows("Smith v. Jones"), ["256 F.3d 1135"])

    def test_a_name_many_cases_have_is_left_to_the_sources(self):
        self.assertEqual(spotlight_search.INDEXED_CASES, 3)
        self.assertEqual(self.rows("Doe v. Roe"), [])


if __name__ == "__main__":
    unittest.main()
