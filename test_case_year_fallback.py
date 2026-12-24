"""A case's year when its opinion prints none, and Spotlight's citations.

Ex parte Milligan's page on Google Scholar prints "71 U.S. 2 (____)" and no
term line, so the window bar and the copied citation went without a year.
Scholar's own results give it — the byline "71 US 2, 18 L. Ed. 281 - Supreme
Court, 1866" — so they are asked first, then CourtListener, then the
Caselaw Access Project.

And a citation typed into Spotlight ("Ex parte Merryman, 17 F. Cas. 144")
opens the case's pages at once, as a search result does, with the text
coming in behind them — also when typed over an earlier search's results.
"""

import unittest
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock, patch

import source_texts
import opinion_db
from text_ahead import TextAhead, page_record
from cite_forms import (
    bluebook_display_name,
)
from source_texts import fallback_decision_year
from citation_fakes import cited_reader
from citation_lookup import Learned
from google_scholar import GoogleScholarFetcher, ScholarResult
from typed_lookup import TypedLookup

MILLIGAN = "https://scholar.google.com/scholar_case?case=111"
OTHER = "https://scholar.google.com/scholar_case?case=222"


def result(title, url, source):
    return ScholarResult(title=title, url=url, source=source, snippet="",
                         cited_by=0)


class Now:
    def __init__(self, target=None, daemon=None, **_kw):
        self.target = target

    def start(self):
        self.target()


class ScholarBylineYearTests(unittest.TestCase):
    def fetcher(self, cached=None):
        f = object.__new__(GoogleScholarFetcher)
        f._cited_search_cache = {} if cached is None else dict(cached)
        f._name_scorer = None           # the fetcher's own party matching
        return f

    BEARING = [
        result("ex parte Milligan", MILLIGAN,
               "71 US 2, 18 L. Ed. 281 - Supreme Court, 1866"),
        result("Other v. Case", OTHER, "71 US 2 - Supreme Court, 1867"),
    ]

    def test_the_byline_of_the_very_page_the_text_came_from(self):
        f = self.fetcher({"71 U.S. 2": self.BEARING})
        self.assertEqual(f.decision_year("71 U.S. 2", case_url=MILLIGAN),
                         "1866")
        self.assertEqual(f.decision_year("71 U.S. 2", case_url=OTHER),
                         "1867")

    def test_no_neighbors_year_for_a_page_scholar_does_not_list(self):
        f = self.fetcher({"71 U.S. 2": self.BEARING})
        self.assertEqual(
            f.decision_year("71 U.S. 2", case_url=MILLIGAN[:-3] + "999"), "")

    def test_by_name_where_the_page_is_not_known(self):
        f = self.fetcher({"71 U.S. 2": self.BEARING})
        self.assertEqual(
            f.decision_year("71 U.S. 2", case_name="Ex parte Milligan"),
            "1866")

    def test_one_search_when_the_lookup_had_none(self):
        f = self.fetcher()
        f._get = Mock(return_value=SimpleNamespace(
            text='<div id="gs_res_ccl">results</div>'))
        f._cited_results = Mock(return_value=self.BEARING)
        self.assertEqual(f.decision_year("71 U.S. 2", case_url=MILLIGAN),
                         "1866")
        self.assertEqual(f.decision_year("71 U.S. 2", case_url=OTHER),
                         "1867")
        f._get.assert_called_once()
        self.assertIn("%2271+U.S.+2%22", f._get.call_args.args[0])

    def test_a_blocked_search_is_no_answer_and_is_not_kept(self):
        f = self.fetcher()
        f._get = Mock(return_value=SimpleNamespace(text="<p>unusual traffic"))
        self.assertEqual(f.decision_year("71 U.S. 2", case_url=MILLIGAN), "")
        self.assertNotIn("71 U.S. 2", f._cited_search_cache)


class FallbackOrderTests(unittest.TestCase):
    def fallback(self, scholar="", courtlistener="", cap=""):
        fetcher = Mock()
        fetcher.decision_year.return_value = scholar
        with patch.object(source_texts, "cl_court_and_year",
                          return_value=("scotus", courtlistener)) as cl, \
                patch("source_texts.case_law_decision_year",
                      return_value=cap) as case_law:
            year = fallback_decision_year(
                ["71 U.S. 2", "4 Wall. 2"], "Ex parte Milligan", MILLIGAN,
                fetcher=fetcher, client=object())
        return year, fetcher, cl, case_law

    def test_scholar_first(self):
        year, fetcher, cl, case_law = self.fallback(scholar="1866")
        self.assertEqual(year, "1866")
        fetcher.decision_year.assert_called_once_with(
            "71 U.S. 2", case_name="Ex parte Milligan", case_url=MILLIGAN)
        cl.assert_not_called()
        case_law.assert_not_called()

    def test_then_courtlistener(self):
        year, _f, cl, case_law = self.fallback(courtlistener="1866")
        self.assertEqual(year, "1866")
        cl.assert_called_once()
        case_law.assert_not_called()

    def test_then_the_caselaw_access_project(self):
        year, _f, _cl, case_law = self.fallback(cap="1866")
        self.assertEqual(year, "1866")
        case_law.assert_called_once()


class ReporterViewRecordTests(unittest.TestCase):
    def describe(self, record, year_for):
        with patch.object(opinion_db, "extract_record",
                          lambda url, html: dict(record)):
            return page_record((MILLIGAN, "<html></html>"),
                               "Ex parte Milligan", year_for)

    def test_a_page_with_no_year_gets_one_from_elsewhere(self):
        asked = []

        def year_for(cites, name):
            asked.append((cites, name))
            return "1866"

        record = self.describe({"name": "Ex parte Milligan",
                                "cites": ["71 U.S. 2", "4 Wall. 2"],
                                "court": "scotus", "year": "",
                                "date_filed": ""}, year_for)
        self.assertEqual(record["year"], "1866")
        self.assertEqual(asked, [(["71 U.S. 2", "4 Wall. 2"],
                                  "Ex parte Milligan")])

    def test_a_page_with_its_own_year_asks_nobody(self):
        record = self.describe(
            {"name": "Roe v. Wade", "cites": ["410 U.S. 113"],
             "court": "scotus", "year": "1973", "date_filed": "1973-01-22"},
            lambda *_a: self.fail("asked elsewhere"))
        self.assertEqual(record["year"], "1973")

    def test_the_title_the_viewer_gets(self):
        self.assertEqual(
            bluebook_display_name({
                "caseName": "Ex parte Milligan",
                "citation": ["71 U.S. 2", "4 Wall. 2"],
                "dateFiled": "1866-01-01", "court_id": "scotus"}),
            "Ex parte Milligan, 71 U.S. (4 Wall.) 2 (1866)")


class TextWindowTests(unittest.TestCase):
    def test_the_text_window_asks_scholar_first_for_the_year(self):
        fetcher = Mock()
        fetcher.decision_year.return_value = "1866"
        win = cited_reader(
            {"name": "Ex parte Milligan", "cite": "71 U.S. 2", "court": "",
             "year": ""}, header_cites=["4 Wall. 2"], is_scotus=True,
            url=MILLIGAN)
        win._app = SimpleNamespace(
            _token_var=SimpleNamespace(get=lambda: ""),
            scholar_fetcher=lambda: fetcher)
        win._post = Mock()
        with patch("courtlistener_gui.threading.Thread", Now):
            win._look_up_citation()
        fetcher.decision_year.assert_called_once_with(
            "71 U.S. 2", case_name="Ex parte Milligan", case_url=MILLIGAN)
        win._post.assert_called_once_with(
            win._citation_learned,
            Learned("", "1866", "Ex parte Milligan"))

    def test_federal_cases_text_comes_from_static_case_law(self):
        # Scholar finds hardly any Federal Cases by citation.
        scholar = Mock()
        kept = []
        with patch("threading.Thread", Now), \
                patch("source_texts.case_law_text_for_scan",
                      return_value="the report's text"):
            TextAhead(
                "17 F. Cas. 144", "Ex parte Merryman", fetcher=scholar,
                client=None, on_page=Mock(), on_record=Mock(),
                on_source=kept.append,
                scan_url="https://static.case.law/f-cas/17/case-pdfs/"
                         "0144-02.pdf").start()
        scholar.fetch_by_citation.assert_not_called()
        self.assertEqual(kept, ["the report's text"])


class _NowThread:
    """threading.Thread, run where it is started."""

    def __init__(self, target=None, daemon=None, args=()):
        self._run = lambda: target(*args)

    def start(self):
        self._run()


class SpotlightCitationTests(unittest.TestCase):
    def test_a_typed_citation_opens_its_pages_with_the_text_behind(self):
        app = mock.Mock()
        self.assertTrue(TypedLookup(app).open(
            "Monroe v. Pape, 365 U.S. 167, 171 (1961)"))
        asked = app.open_cited_case_pdf.call_args
        self.assertEqual(asked.args[:3], (
            app.root, ("cite", "365 U.S. 167@171"),
            "Monroe v. Pape, 365 U.S. 167, 171 (1961)"))
        self.assertEqual((asked.kwargs["name"], asked.kwargs["year"]),
                         ("Monroe v. Pape", "1961"))
        app.open_cited_text.assert_not_called()
        # No scan anywhere: its text.
        with mock.patch("threading.Thread", _NowThread):
            asked.kwargs["fallback"]()
        app.open_cited_text.assert_called_once()


if __name__ == "__main__":
    unittest.main()
