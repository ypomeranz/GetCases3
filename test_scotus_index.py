"""The Supreme Court cases at hand offline (scotus_index)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import decision_year
import scotus_index
from scotus_index import Case, Index


def _names(cases):
    return [c.name for c in cases]


class ShippedIndexTests(unittest.TestCase):
    """The index as shipped: the cases, and how they are named and dated."""

    def _at(self, cite):
        return scotus_index.by_cite(cite)[0]

    def test_it_reaches_from_the_first_term_to_the_last(self):
        cases = scotus_index.index().cases
        self.assertGreater(len(cases), 31_000)
        self.assertLessEqual(cases[0].year, "1793")
        self.assertGreaterEqual(cases[-1].year, "2026")

    def test_names_are_the_bluebooks(self):
        for cite, name in {
            "410 U.S. 113": "Roe v. Wade",
            "347 U.S. 483": "Brown v. Bd. of Educ.",
            # static.case.law: "Calder v. Wife", "Dakota v. United States",
            # "M'Culloch", "Butchers' Benevolent Ass'n v. …", "Savage".
            "3 U.S. 386": "Calder v. Bull",
            "460 U.S. 300": "North Dakota v. United States",
            "17 U.S. 316": "McCulloch v. Maryland",
            "83 U.S. 36": "Slaughter-House Cases",
            "134 U.S. 176": "In re Savage",
            "573 U.S. 513": "NLRB v. Noel Canning",
            "59 U.S. 272":
                "Murray's Lessee v. Hoboken Land & Improvement Co.",
        }.items():
            with self.subTest(cite=cite):
                self.assertEqual(self._at(cite).name, name)

    def test_early_cases_are_dated_by_decision_not_term(self):
        # December Term, 1856; decided March 6, 1857.
        self.assertEqual(self._at("60 U.S. 393").date, "1857-03-06")
        self.assertEqual(scotus_index.decision_year("19 How. 393"), "1857")

    def test_an_early_case_is_cited_by_its_reporter_too(self):
        case = self._at("1 Cranch 137")
        self.assertEqual(case.full_cite, "5 U.S. (1 Cranch) 137")
        self.assertEqual(self._at("5 U.S. (1 Cranch) 137"), case)

    def test_a_case_is_found_at_its_cited_page(self):
        # static.case.law has it beginning at 71, a reprint's page.
        self.assertEqual(self._at("6 U.S. 127").name,
                         "Capron v. Van Noorden")

    def test_parallel_citations_lead_to_the_us_reports(self):
        self.assertEqual(scotus_index.us_cite("93 S. Ct. 705"),
                         "410 U.S. 113")
        self.assertEqual(scotus_index.us_cite("35 L. Ed. 2d 147"),
                         "410 U.S. 113")
        self.assertEqual(scotus_index.us_cite("410 U.S. 113"), "")
        self.assertEqual(scotus_index.us_cite("93 F.2d 705"), "")

    def test_suggestions_as_a_reader_types(self):
        for typed, name in {
            "roe v w": "Roe v. Wade",
            "marb": "Marbury v. Madison",
            "brown v. board": "Brown v. Bd. of Educ.",
            "bell atlantic v two": "Bell Atl. Corp. v. Twombly",
            "national labor relations board v jones":
                "NLRB v. Jones & Laughlin Steel Corp.",
            "heller": "District of Columbia v. Heller",
            "dred sc": "Scott v. Sandford",
            "410 us 113": "Roe v. Wade",
            "in re gau": "In re Gault",
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(scotus_index.suggest(typed)[0].name, name)

    def test_a_whole_name_of_another_court_s_case_finds_none(self):
        for name in ("Pierson v. Post", "Palsgraf v. Long Island R.R.",
                     "Commonwealth v. Carter", "qualified immunity"):
            with self.subTest(name=name):
                self.assertEqual(scotus_index.named(name), [])


class IndexTests(unittest.TestCase):

    CASES = [
        Case(10, 1, "1900-01-08", "o", 500, "Smith v. Jones",
             ("20 S. Ct. 5",), "7", "SMITH v. JONES"),
        Case(10, 9, "1900-01-08", "s", 990, "Smith v. Jones", (), "9", ""),
        Case(10, 30, "1900-02", "o", 900, "Jones v. Smith",
             ("20 S. Ct. 40",), "8", ""),
        Case(10, 44, "1901-02-01", "o", 10, "Doe v. Roe",
             ("20 S. Ct. 40",), "10", ""),
    ]

    def setUp(self):
        self.index = Index(self.CASES)
        patch = mock.patch.object(scotus_index, "_index", self.index)
        patch.start()
        self.addCleanup(patch.stop)
        scotus_index.us_cite.cache_clear()
        self.addCleanup(scotus_index.us_cite.cache_clear)

    def test_the_caption_as_typed_leads_a_better_known_reversal(self):
        found = self.index.suggest("smith v jones")
        self.assertEqual([c.page for c in found], [1, 30, 9])

    def test_a_year_picks_among_cases_of_a_name(self):
        self.assertEqual([c.page for c in self.index.suggest("roe 1901")],
                         [44])

    def test_a_page_two_cases_share_names_neither(self):
        self.assertEqual(scotus_index.us_cite("20 S. Ct. 5"), "10 U.S. 1")
        self.assertEqual(scotus_index.us_cite("20 S. Ct. 40"), "")

    def test_a_year_known_only_by_term_is_not_given(self):
        self.assertEqual(scotus_index.decision_year("10 U.S. 30"), "")

    def test_the_terms_new_cases_are_put_in_once(self):
        row = SimpleNamespace(citation="610 U.S. 12", date="2026-11-04",
                              name="Doe v. Department of Education",
                              docket="25-1")
        slip = SimpleNamespace(citation="", date="2026-12-01",
                               name="Not Yet v. Paged", docket="25-2")
        self.assertEqual(scotus_index.add_recent([row, slip]), 1)
        self.assertEqual(scotus_index.add_recent([row, slip]), 0)
        self.assertEqual(_names(scotus_index.by_cite("610 U.S. 12")),
                         ["Doe v. Dep't of Educ."])


class DecisionYearTests(unittest.TestCase):

    def test_the_courts_record_settles_a_terms_year(self):
        self.assertEqual(
            decision_year.known_decision_year("1856", "60 U.S. 393"), "1857")


if __name__ == "__main__":
    unittest.main()
