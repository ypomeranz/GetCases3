"""The Supreme Court's recent cases, which others do not have by their pages of
the U.S. Reports, found by the day they were decided.

Noem v. Vasquez Perdomo is 606 U.S. 1126 in the app's index.  Google Scholar
has it as 146 S. Ct. 1, and CourtListener with no citation at all.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import case_records
import case_search
import recent_scotus
import scholar_cases
import scotus_index
import scotus_recent
from google_scholar import GoogleScholarFetcher
from opinion_db import OpinionDB

NAME, CITE = "Noem v. Vasquez Perdomo", "606 U.S. 1126"
CASE = scotus_index.Case(606, 1126, "2025-09-08", "s", 500, NAME, (),
                         "25A169", "")
KNOWN = CASE._replace(cites=("146 S. Ct. 1",))
#: An opinion of the Court's at a page Google Scholar does not have.
BARBARA = scotus_index.Case(609, 719, "2026-06-30", "o", 500,
                            "Trump v. Barbara", (), "25-365", "")


def _page(cite, caption, docket, day):
    return (f'<html><body><div id="gs_opinion"><center><b>{cite}</b></center>'
            f'<center><h3 id="gsl_case_name">{caption}</h3></center>'
            f'<center><a href="/scholar?scidkt=1">{docket}</a></center>'
            "<center><p><b>Supreme Court of United States.</b></p></center>"
            f"<center><p>{day}.</p></center><p>The application is granted."
            "</p></div></body></html>")


def _row(number, title, byline):
    return (f'<div class="gs_r gs_or gs_scl"><h3 class="gs_rt"><a href='
            f'"/scholar_case?case={number}&amp;hl=en">{title}</a></h3>'
            f'<div class="gs_a">{byline}</div><div class="gs_rs">…</div></div>')


STAY = _page("146 S.Ct. 1 (2025)",
             "Kristi NOEM, Secretary, Department of Homeland Security, et "
             "al.<br/>v.<br/>Pedro VASQUEZ PERDOMO, et al.", "No. 25A169.",
             "September 8, 2025")
PAGES = {
    "11": STAY,
    "21": _page("146 S.Ct. 1524 (2026)", "Donald J. TRUMP v. BARBARA",
                "No. 25-365.", "January 12, 2026"),
    "22": _page("146 S.Ct. 2438 (2026)", "Donald J. TRUMP v. BARBARA",
                "No. 25-365.", "June 30, 2026")}
CITING = _row("90", "Doe v. Roe", "150 F. 4th 1 - Court of Appeals, 2025")
BELOW = _row("91", "Vasquez Perdomo v. Noem",
             "148 F. 4th 656 - Court of Appeals, 9th Circuit 2025")
LISTED = _row("11", NAME, "146 S. Ct. 1 - Supreme Court, 2025")


class _Scholar:
    """Google Scholar's answers: to a search, the first of *lists* whose words
    are in it."""

    def __init__(self, lists):
        self.lists, self.asked = lists, []

    def __call__(self, url, referer="", **_kw):
        asked = parse_qs(urlparse(url).query)
        words = (asked.get("case") or asked["q"])[0]
        self.asked.append(words)
        text = PAGES.get(words) or next(
            (f'<div id="gs_res_ccl">{rows}</div>'
             for key, rows in self.lists if key in words), "")
        if not text:
            raise OSError("no answer")
        return SimpleNamespace(status_code=200, url=url, text=text)


class _Fixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.listing(CASE, BARBARA)

    def listing(self, *cases):
        held = patch.object(scotus_index, "_index", scotus_index.Index(cases))
        held.start()
        self.addCleanup(held.stop)

    def scholar(self, *lists, db=None):
        fetcher = GoogleScholarFetcher(cache_path=self.dir / "cache.db",
                                       delay=0.0, db=db)
        self.addCleanup(fetcher.close_cache)
        fetcher._browser_dead = True
        fetcher._get = self.web = _Scholar(lists)
        return fetcher

    def library(self):
        db = OpinionDB(jsonl_path=self.dir / "opinions.jsonl",
                       index_path=self.dir / "opinions.db")
        self.addCleanup(db.close)
        return db


class ScholarTests(_Fixture):
    def test_found_by_its_name_and_known_by_its_day(self):
        fetcher = self.scholar((NAME, BELOW + LISTED), ("1126", CITING))
        got = fetcher.fetch_by_citation(CITE, NAME, "2025")
        self.assertIn("case=11", got[0])
        self.assertEqual(self.web.asked, [NAME, "11"])
        # And had from then on.
        fetcher.fetch_by_citation(CITE, NAME)
        self.assertEqual(len(self.web.asked), 2)

    def test_the_list_already_on_screen_is_not_asked_for_again(self):
        fetcher = self.scholar(("noem v vasquez", LISTED))
        fetcher.search_cases("noem v vasquez perdomo")
        self.assertTrue(fetcher.fetch_by_citation(CITE, NAME))
        self.assertEqual(self.web.asked, ["noem v vasquez perdomo", "11"])

    def test_by_its_other_citation_where_the_index_has_it(self):
        self.listing(KNOWN)
        fetcher = self.scholar(("146 S. Ct. 1", CITING + LISTED))
        self.assertTrue(fetcher.fetch_by_citation(CITE, NAME))
        self.assertEqual(self.web.asked, ['"146 S. Ct. 1"', "11"])

    def test_an_order_of_the_same_year_is_not_the_opinion(self):
        rows = "".join(_row(n, "Trump v. Barbara",
                            f"146 S. Ct. {p} - Supreme Court, 2026")
                       for n, p in (("21", 1524), ("22", 2438)))
        fetcher = self.scholar(("Trump v. Barbara", rows))
        # An opinion of the Court needs no name.
        self.assertIn("case=22", fetcher.fetch_by_citation("609 U.S. 719")[0])

    def test_none_of_that_day_is_none(self):
        fetcher = self.scholar((NAME, BELOW))
        self.assertIsNone(fetcher.fetch_by_citation(CITE, NAME))
        self.assertTrue(fetcher.last_fetch_absent())
        # And it is not searched for by its name yet again.
        self.assertIsNone(scholar_cases.scholar_named_hit(
            fetcher, NAME, CITE, "2025", lambda: ([], "", "")))
        self.assertEqual(self.web.asked, [NAME])

    def test_no_answer_is_not_none(self):
        fetcher = self.scholar()
        self.assertIsNone(fetcher.fetch_by_citation(CITE, NAME))
        self.assertFalse(fetcher.last_fetch_absent())

    def test_a_saved_copy_is_found_whatever_it_was_saved_under(self):
        db = self.library()
        db.add_opinion("https://scholar.google.com/scholar_case?case=11",
                       STAY)
        fetcher = self.scholar(db=db)
        self.assertTrue(fetcher.fetch_by_citation(CITE, NAME))
        self.assertTrue(fetcher.kept_copy(CITE, NAME))
        self.assertEqual(self.web.asked, [])

    def test_another_case_on_the_page_of_orders(self):
        fetcher = self.scholar(("1126", CITING))
        self.assertIsNone(fetcher.fetch_by_citation(CITE, "Smith v. Jones"))
        self.assertEqual(self.web.asked, [f'"{CITE}"'])


class CourtListenerTests(_Fixture):
    ITEM = {"cluster_id": 10667749, "caseName": NAME, "citation": [],
            "dateFiled": "2025-09-08", "court_id": "scotus",
            "docketNumber": "25A169"}

    def client(self, *items):
        searches = self.searches = []

        def search(query, **asked):
            searches.append((query, asked))
            return {"results": list(items)}
        return SimpleNamespace(search=search, lookup_citation=lambda c: [])

    def test_a_writing_on_an_order_it_has_no_citation_for(self):
        found = case_search.cl_item_for_citation(
            self.client(self.ITEM), CITE, NAME)
        self.assertEqual(found["cluster_id"], 10667749)
        self.assertEqual(found["citation"], [CITE])
        (query, asked), = self.searches
        self.assertIn('docketNumber:"25A169"', query)
        self.assertEqual(asked["court"], "scotus")
        # Unasked, its search leaves these out.
        self.assertEqual(asked["extra"]["stat_Relating-to"], "on")
        self.assertEqual(asked["extra"]["stat_Published"], "on")

    def test_not_one_of_another_day_or_docket(self):
        for other in ({"dateFiled": "2025-08-01"},
                      {"docketNumber": "25A170"}):
            self.assertIsNone(case_search.cl_recent_scotus_item(
                self.client({**self.ITEM, **other}), CASE))

    def test_what_the_index_knows_serves_where_nobody_has_it(self):
        for client in (None, self.client()):
            item = case_records.cited_case_item(client, CITE, NAME)
            self.assertEqual(
                (item["dateFiled"], item["docketNumber"], item["court_id"]),
                ("2025-09-08", "25A169", "scotus"))


class CourtsOwnTests(unittest.TestCase):
    def test_a_writing_on_an_order_is_in_a_table_of_its_own(self):
        writings = [scotus_recent.TermOpinion(
            "24", "2025-09-08", "25A169", NAME, by,
            f"https://www.supremecourt.gov/opinions/24pdf/x.pdf#page={page}",
            "", CITE, "") for by, page in (("BK", 1), ("SS", 11))]
        tables = []

        def table(term, kind="", **_kw):
            tables.append((str(term), kind))
            return writings if (str(term), kind) == (
                "2024", scotus_recent.RELATING_TO_ORDERS) else []
        with patch.object(scotus_recent, "fetch_slip_opinions",
                          return_value=[]), \
                patch.object(scotus_recent, "fetch_term_opinions", table), \
                patch.object(scotus_recent, "_candidate_terms",
                             return_value=["2024"]):
            found = scotus_recent.find_slip_opinion(
                name=NAME, docket="25A169", date_filed="2025-09-08")
        self.assertTrue(found.opinion_url.endswith("x.pdf#page=1"))
        self.assertEqual(found.citation, CITE)


class IndexTests(_Fixture):
    def test_a_page_of_orders_needs_a_name(self):
        self.assertIsNone(recent_scotus.case_cited(CITE))
        self.assertEqual(recent_scotus.case_cited(CITE, NAME), CASE)
        self.assertIsNone(recent_scotus.case_cited(CITE, "Smith v. Jones"))

    def test_initials_are_a_name(self):
        case = BARBARA._replace(name="District of Columbia v. R.W.")
        self.assertTrue(recent_scotus.is_called(
            case, "District of Columbia, v. R.W."))
        self.assertFalse(recent_scotus.is_called(
            case, "District of Columbia v. Heller"))


if __name__ == "__main__":
    unittest.main()
