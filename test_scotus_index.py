"""The Supreme Court cases at hand offline (scotus_index)."""

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from case_facts import read_facts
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
            # … and "Coppage v. State", "Weedin v. Bow", "Riley v. Cal. U.S.",
            # "Stevens", and Husky's record under another case's name.
            "236 U.S. 1": "Coppage v. Kansas",
            "274 U.S. 657": "Weedin v. Chin Bow",
            "573 U.S. 373": "Riley v. California",
            "170 U.S. 113": "The John G. Stevens",
            "578 U.S. 355": "Husky Int'l Elecs. Inc. v. Ritz",
            "594 U.S. 69": "NCAA v. Alston",
            "489 U.S. 189":
                "DeShaney v. Winnebago Cnty. Dep't of Soc. Servs.",
            "36 U.S. 420": "Proprietors of Charles River Bridge v. "
                           "Proprietors of Warren Bridge",
            "59 U.S. 272":
                "Murray's Lessee v. Hoboken Land & Improvement Co.",
        }.items():
            with self.subTest(cite=cite):
                self.assertEqual(self._at(cite).name, name)

    def test_no_volume_is_without_its_cases(self):
        # The Court's table had dropped volume 583 before it was read.
        volumes = {case.vol for case in scotus_index.index().cases}
        self.assertEqual(set(range(2, max(volumes) + 1)) - volumes, set())
        self.assertEqual(self._at("583 U.S. 281").date, "2018-02-27")
        self.assertEqual(
            scotus_index.suggest("jennings v. rod")[0].name,
            "Jennings v. Rodriguez")

    def test_the_latest_cases_all_have_a_date(self):
        self.assertEqual([c for c in scotus_index.index().cases
                          if c.vol > 500 and not c.dated_to_the_day], [])

    def test_a_citation_as_the_courts_table_prints_it(self):
        for listed, cite in {"585 U.S. 803": (585, 803),
                             "585 U.S.803": (585, 803),
                             "608 U.S 278": (608, 278),
                             "610/1": None, "": None}.items():
            with self.subTest(listed=listed):
                self.assertEqual(scotus_index.listed_cite(listed), cite)

    def test_separate_writings_on_orders_are_in_it(self):
        case = scotus_index.index().at(590, 966)
        self.assertEqual([c.kind for c in case], [scotus_index.SEPARATE])

    def test_names_the_sources_have_wrong(self):
        """Misprinted, cut short, or left in a caption's capitals there."""
        for cite, name in {
            "39 U.S. 56": "Commonwealth Bank of Ky. v. Griffith",
            "187 U.S. 553": "Lone Wolf v. Hitchcock",
            "216 U.S. 531": "ICC v. Del., Lackawanna & W. R.R. Co.",
            "274 U.S. 713": "Oklahoma v. Texas",
            "309 U.S. 543": "Puerto Rico v. Rubert Hermanos, Inc.",
            "352 U.S. 232": "Delli Paoli v. United States",
            "470 U.S. 856": "Ball v. United States",
            "552 U.S. 117": "Arave v. Hoffman",
            "573 U.S. 149": "Susan B. Anthony List v. Driehaus",
        }.items():
            with self.subTest(cite=cite):
                self.assertEqual(self._at(cite).name, name)

    def test_no_name_is_visibly_broken(self):
        """What a slip in the sources or the builder looks like."""
        broken = re.compile(
            r"\b(?:Co|Corp|Inc|Bros|Ltd)(?= v\. |$)"      # a lost period
            r"|^Same v\.| v\. Same$|\bet al\b|;|  |R\. R\.R\."
            r"|(?:^| v\. )(?:[^\w'\"]|v\.)|(?: v\.|,)$|[a-z]States\b")
        allowed = {(330, 518)}      # Koster v. (Am.) Lumbermens
        self.assertEqual(
            [(c.vol, c.page, c.name) for c in scotus_index.index().cases
             if broken.search(c.name) and (c.vol, c.page) not in allowed],
            [])

    def test_the_builder_s_corrections_are_in_it(self):
        """The list as shipped is the list its builder makes."""
        sys.path.insert(0, str(Path(__file__).parent / "tools"))
        self.addCleanup(sys.path.pop, 0)
        import build_scotus_index as builder

        names: dict = {}
        for case in scotus_index.index().cases:
            names.setdefault((case.vol, case.page), set()).add(case.name)
        # Those the courts cite at another page have been moved to it.
        moved = {(int(row[1]), int(row[0])): (int(row[1]), int(row[2]))
                 for row in (line.split("\t") for line in
                             builder.MENDED.read_text("utf-8").splitlines())
                 if row[0]}
        self.assertEqual(
            {page: name for page, name in builder.CORRECTIONS.items()
             if name not in names.get(moved.get(page, page), ())}, {})
        self.assertEqual(builder._closed("Bank of Ky v. Collins Co"),
                         "Bank of Ky. v. Collins Co.")
        self.assertEqual(
            builder._units_restored("Gelpcke v. Dubuque",
                                    "Gelpcke v. City of Dubuque"),
            "Gelpcke v. City of Dubuque")
        self.assertEqual(
            builder.bluebook_name("SAS Institute Inc. v. Iancu",
                                  "SAS Institute Inc. v. Iancu",
                                  spelled=True), "SAS Inst. Inc. v. Iancu")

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
        self.assertEqual(self._at("6 U.S. 126").name,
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
            # What a case is popularly called comes before a like name.
            "amistad": "United States v. Libellants & Claimants of the "
                       "Schooner Amistad",
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(scotus_index.suggest(typed)[0].name, name)

    def test_a_citation_that_is_not_the_case_named(self):
        """Both are suggested, so the slip shows."""
        found = _names(scotus_index.suggest("Roe v. Wade, 410 U.S. 179"))
        self.assertEqual(found[0], "Doe v. Bolton")
        self.assertIn("Roe v. Wade", found)
        self.assertEqual(
            _names(scotus_index.suggest("Roe v. Wade, 410 U.S. 113")),
            ["Roe v. Wade"])

    def test_a_volume_number_suggests_nothing_yet(self):
        self.assertEqual(scotus_index.suggest("70"), [])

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
        self.assertFalse(scotus_index.is_shipped(
            scotus_index.opinion_at("610 U.S. 12")))
        self.assertEqual(_names(scotus_index.by_cite("610 U.S. 12")),
                         ["Doe v. Dep't of Educ."])


class ReaderCitationTests(unittest.TestCase):
    """The reader's citation of a case whose page leaves something out."""

    def _parts(self, name, cite):
        return read_facts([], {
            "caseName": name, "citation": [cite], "court_id": "scotus"})

    def test_the_year_an_early_report_does_not_give(self):
        parts = self._parts("Marbury v. Madison", "5 U.S. 137")
        self.assertEqual((parts["year"], parts["_term_year"]), ("1803", ""))

    def test_the_year_where_two_cases_share_the_page(self):
        for name, year in (("Ex parte Milligan", "1866"),
                           ("Brobst v. Brobst", "1867")):
            self.assertEqual(self._parts(name, "71 U.S. 2")["year"], year)

    def test_a_name_for_a_page_headed_by_its_citation_alone(self):
        for name in ("67 U.S. 635 (____)", "Ex parte"):
            self.assertEqual(self._parts(name, "67 U.S. 635")["name"],
                             "Prize Cases")

    def test_the_captions_name_is_otherwise_kept(self):
        self.assertEqual(self._parts("Marbury v. Madison", "410 U.S. 113")
                         ["name"], "Marbury v. Madison")


class DecisionYearTests(unittest.TestCase):

    def test_the_courts_record_settles_a_terms_year(self):
        self.assertEqual(
            decision_year.known_decision_year("1856", "60 U.S. 393"), "1857")

    def test_of_two_cases_on_a_page_the_name_says_which(self):
        known = decision_year.known_decision_year
        for name, year in (("Ex parte Milligan", "1866"),
                           ("Brobst v. Brobst", "1867"), ("", ""),
                           ("Smith v. Jones", "")):
            with self.subTest(name=name):
                self.assertEqual(known("", "71 U.S. 2", name=name), year)
        # …and CourtListener's date can be the other one's.
        self.assertEqual(
            known("1867", "71 U.S. 2", name="Ex parte Milligan"), "1866")
        self.assertEqual(
            scotus_index.opinion_at("71 U.S. 2", name="Milligan").name,
            "Ex parte Milligan")
        self.assertIsNone(scotus_index.opinion_at("71 U.S. 2"))

    def test_a_source_that_gives_no_year_gets_the_courts(self):
        self.assertEqual(decision_year.known_decision_year(
            "", "5 U.S. 137", name="Marbury v. Madison"), "1803")

    def test_another_courts_case_keeps_its_own(self):
        # 2 How. is Mississippi's too.
        self.assertEqual(decision_year.known_decision_year(
            "1837", "2 How. 210", name="Smith v. Jones"), "")


if __name__ == "__main__":
    unittest.main()
