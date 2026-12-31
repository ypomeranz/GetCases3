"""The citations courts give their own opinions (neutral_cites)."""

import unittest

import case_law_files
import neutral_cites
from citations import detect_links, typed_cite
from cite_forms import citation_search_variants, respace_reporter_in_cite
from search_ranking import spotlight_query_kind


def _links(text):
    return [(text[s:e], target) for s, e, target in detect_links(text)]


class NeutralCitesTests(unittest.TestCase):
    def test_each_courts_way_of_writing_them(self):
        for written, cite in {
            "2021 IL 125738": "2021 IL 125738",
            "2023 IL App (1st) 200500-U": "2023 IL App (1st) 200500-U",
            "2015-Ohio-77": "2015 Ohio 77",
            "2011-NMSC-033": "2011 NMSC 33",
            "2003 WI App 28": "2003 WI App 28",
            "2017 OK CIV APP 3": "2017 OK CIV APP 3",
            "2005 S.D. 10": "2005 S.D. 10",
            "2024 NY Slip Op 50285[U]": "2024 NY Slip Op 50285(U)",
        }.items():
            with self.subTest(written):
                found = neutral_cites.iter_cites(f"Doe, {written}, ¶ 5")
                self.assertEqual([f[2] for f in found], [cite])

    def test_prose_and_an_opinions_own_citation_are_left_alone(self):
        for text in ("in 2021 Ohio 12 counties", "since 2019 5 CO",
                     "[Cite as State v. Smith, 2016-Ohio-55.]",
                     "No. 12-2015-Ohio-7", "2019 CO 5% of them"):
            with self.subTest(text):
                self.assertEqual(neutral_cites.iter_cites(text), [])

    def test_they_are_links_with_the_name_before_them(self):
        self.assertEqual(
            _links("See People v. Johnson, 2021 IL 125738, ¶ 28."),
            [("People v. Johnson, 2021 IL 125738",
              ("cite", "2021 IL 125738"))])

    def test_a_reporters_citation_after_one_opens_it(self):
        links = _links("Bruno v. Milwaukee County, 2003 WI 28, ¶ 6, "
                       "260 Wis. 2d 633, 660 N.W.2d 656.")
        self.assertEqual(links[0], (
            "Bruno v. Milwaukee County, 2003 WI 28",
            ("cite", "260 Wis. 2d 633")))
        # …but not one that is another case's.
        links = _links("Doe v. Roe, 2003 WI 28, ¶ 6; Poe v. Coe, "
                       "260 Wis. 2d 633.")
        self.assertEqual(links[0][1], ("cite", "2003 WI 28"))

    def test_they_are_asked_for_in_courtlisteners_ways(self):
        self.assertIn("2011 NMSC 033", citation_search_variants("2011-NMSC-033"))
        self.assertIn("2005 SD 10", citation_search_variants("2005 S.D. 10"))
        self.assertIn("2023 IL App (4th) 210489-U",
                      citation_search_variants("2023 IL App (4th) 210489"))

    def test_one_typed_is_searched_for_as_a_citation(self):
        for query in ("2015-Ohio-77", "2023 IL App (1st) 200500",
                      "State v. Sax, 2015-Ohio-77", "410 U.S. 113"):
            self.assertIsNotNone(typed_cite(query), query)
            self.assertEqual(spotlight_query_kind(query), "name")
        self.assertIsNone(typed_cite("Smith v. Jones"))

    def test_they_are_printed_as_the_court_has_them(self):
        for cite, printed in {
            "2023 IL App (4th) 210489": "2023 IL App (4th) 210489",
            "2025 Ohio 5778": "2025-Ohio-5778",
            "2011 NMSC 33": "2011-NMSC-033",
        }.items():
            self.assertEqual(respace_reporter_in_cite(cite), printed)

    def test_no_volume_is_asked_for_them(self):
        self.assertIsNone(case_law_files.static_case_law_url("2015 Ohio 77"))
        self.assertIsNotNone(case_law_files.static_case_law_url("75 Ohio 77"))


class WithoutPeriodsTests(unittest.TestCase):
    """How the courts of Oregon and New York cite."""

    def test_oregons_reports(self):
        self.assertEqual(
            _links("State v. Smith, 340 Or 551, 555, 135 P3d 305 (2006)"),
            [("State v. Smith, 340 Or 551, 555", ("cite", "340 Or. 551@555")),
             ("135 P3d 305 (2006)", ("cite", "135 P.3d 305"))])
        self.assertEqual(_links("either 5 Or 6 persons, 5 OR 6, 5 or 6"), [])

    def test_a_name_with_no_period_after_its_v(self):
        self.assertEqual(
            _links("(see People v Lee, 5 AD3d 1 [2004], affd 87 NY2d 530)"),
            [("People v Lee, 5 AD3d 1", ("cite", "5 A.D.3d 1")),
             ("87 NY2d 530", ("cite", "87 N.Y.2d 530"))])


if __name__ == "__main__":
    unittest.main()
