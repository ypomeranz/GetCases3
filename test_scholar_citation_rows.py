"""Cases Google Scholar knows only by their citation, opened from static.case.law.

Searched for "Palsgraf", Google Scholar's first result is "[CITATION]
Palsgraf Case — 162 NE 99, 248 NY 339, 225 NYS 412 - 1928", cited by 7,377:
Scholar has no text of Palsgraf v. Long Island Railroad, only the citation
other opinions give it.  Such rows used to be dropped, and with CourtListener
not answering, Spotlight read the query as a phrase and said there was no
case of that name.  Now a citation row that is cited often enough to be a
case, in a reporter static.case.law scanned for its year, is listed where
Scholar put it and opens from static.case.law — by 248 N.Y. 339, since
static.case.law has the New York Reports but not the first series of the
North Eastern Reporter.
"""

import ast
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import case_law_reporters
import courtlistener_gui as gui
import scholar_cases
import case_law_files
import search_ranking
import case_matching
import spotlight_search
from google_scholar import GoogleScholarFetcher, ScholarResult
from spotlight_fakes import FakeScholar, make_search

SRC = Path(gui.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SRC)

# Scholar's page for "Palsgraf", cut down: the citation row it leads with,
# one opinion, and a citation row cited too seldom to be a case.
PALSGRAF_ROW = (
    '<div class="gs_r gs_or gs_scl" data-rp="0"><div class="gs_ri">'
    '<h3 class="gs_rt"><span class="gs_ctu"><span class="gs_ct1">[CITATION]'
    '</span><span class="gs_ct2">[C]</span></span> <span id="J4E"><b>'
    'Palsgraf </b>Case</span></h3><div class="gs_a">162 NE 99, 248 NY 339, '
    '225 NYS 412 - 1928</div><div class="gs_rs"></div><div class="gs_fl">'
    '<a class="gs_or_cited" href="/scholar?cites=8468647111215907111&amp;'
    'as_sdt=2005&amp;sciodt=2006&amp;hl=en">Cited by 7377</a></div></div>'
    '</div>')
OPINION_ROW = (
    '<div class="gs_r gs_or gs_scl" data-rp="1"><div class="gs_ri">'
    '<h3 class="gs_rt"><a href="/scholar_case?case=14566679516045549536&amp;'
    'q=Palsgraf">Petition of Kinsman Transit Company</a></h3>'
    '<div class="gs_a">388 F. 2d 821 - Court of Appeals, 2nd Circuit, 1968 '
    '- Google Scholar</div><div class="gs_rs">… Judge Andrews\' frequently '
    'quoted statement in <b>Palsgraf</b> v. Long Island RR …</div>'
    '<div class="gs_fl"><a href="/scholar?cites=14566679516045549536">'
    'Cited by 384</a></div></div></div>')
STRAY_ROW = (
    '<div class="gs_r gs_or gs_scl" data-rp="2"><div class="gs_ri">'
    '<h3 class="gs_rt"><span class="gs_ctu"><span class="gs_ct1">[CITATION]'
    '</span></span> Palsgraff v. Long Is. R.</h3><div class="gs_a">248 NY '
    '393 - 1928</div><div class="gs_fl"><a href="/scholar?cites=77">'
    'Cited by 2</a></div></div></div>')


def _page(*rows: str) -> str:
    return ('<html><body><div id="gs_res_ccl_mid">' + "".join(rows)
            + '</div></body></html>')


def _row(**kw) -> SimpleNamespace:
    base = {"title": "Palsgraf Case", "url": "", "snippet": "",
            "source": "162 NE 99, 248 NY 339, 225 NYS 412 - 1928",
            "cited_by": 7377, "cites_id": "8468647111215907111"}
    base.update(kw)
    return SimpleNamespace(**base)


class _Scholar:
    def __init__(self, page: str):
        self.page = page
        self.asked = []

    def __call__(self, url, *a, **kw):
        self.asked.append(parse_qs(urlparse(url).query).get("q", [""])[0])
        return SimpleNamespace(text=self.page, status_code=200)


class FetcherTests(unittest.TestCase):
    """GoogleScholarFetcher.search_cases keeps the citation rows for a
    caller that asks for them, and only for one that does."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fetcher = GoogleScholarFetcher(
            cache_path=Path(self._tmp.name) / "cache.db", delay=0.0)
        self.fetcher._browser_dead = True   # never launch a real Firefox

    def tearDown(self):
        self.fetcher.close_cache()
        self._tmp.cleanup()

    def scholar(self, *rows: str) -> _Scholar:
        scholar = _Scholar(_page(*rows))
        self.fetcher._get = scholar  # type: ignore[assignment]
        return scholar

    def test_the_citation_row_where_scholar_put_it(self):
        self.scholar(PALSGRAF_ROW, OPINION_ROW)
        rows = self.fetcher.search_cases("Palsgraf", citations=True,
                                         allow_db_fallback=False)
        self.assertEqual([r.title for r in rows],
                         ["Palsgraf Case",
                          "Petition of Kinsman Transit Company"])
        self.assertEqual(rows[0].url, "")
        self.assertEqual(rows[0].cited_by, 7377)
        self.assertEqual(rows[0].source,
                         "162 NE 99, 248 NY 339, 225 NYS 412 - 1928")

    def test_other_callers_see_only_opinions(self):
        self.scholar(PALSGRAF_ROW, OPINION_ROW)
        rows = self.fetcher.search_cases("Palsgraf", allow_db_fallback=False)
        self.assertEqual([r.title for r in rows],
                         ["Petition of Kinsman Transit Company"])
        # …the same page, cached, answering either way.
        again = self.fetcher.search_cases("Palsgraf", citations=True)
        self.assertEqual(len(again), 2)

    def test_a_page_of_citations_alone_is_no_answer_for_the_others(self):
        scholar = self.scholar(PALSGRAF_ROW)
        with patch.object(self.fetcher, "_db_search_results",
                          return_value=[]) as db:
            self.assertEqual(self.fetcher.search_cases("Palsgraf"), [])
        db.assert_called_once()
        rows = self.fetcher.search_cases("Palsgraf", citations=True,
                                         allow_db_fallback=False)
        self.assertEqual([r.title for r in rows], ["Palsgraf Case"])
        # Not kept: searched again, the words may find an opinion.
        self.assertEqual(scholar.asked, ["Palsgraf", "Palsgraf"])


class WhichRowsTests(unittest.TestCase):
    """scholar_citation_case_law_cite: which citation rows are listed, and
    the citation each opens by."""

    def test_palsgraf_opens_by_the_new_york_reports(self):
        # static.case.law has 248 N.Y. but no first-series N.E. at all.
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(_row()),
                         "248 N.Y. 339")

    def test_a_row_with_an_opinion_is_scholars_own(self):
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(url="https://scholar.google.com/scholar_case?case=1")), "")

    def test_a_citation_seldom_cited_is_left_out(self):
        floor = scholar_cases.SCHOLAR_CITATION_ROW_MIN_CITED_BY
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(cited_by=floor - 1)), "")
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(cited_by=floor)), "248 N.Y. 339")

    def test_a_decision_after_caps_scans_is_left_out(self):
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(source="900 F. 3d 1 - Court of Appeals, 2nd Circuit, 2021")),
            "")

    def test_a_reporter_static_case_law_lacks_is_left_out(self):
        # The North Eastern Reporter's first series alone, or a neutral cite.
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(source="162 NE 99 - 1928")), "")
        self.assertEqual(scholar_cases.scholar_citation_case_law_cite(
            _row(source="2015 NY Slip Op 1234 - 2015")), "")

    def test_the_same_rule_from_a_parsed_page(self):
        rows = GoogleScholarFetcher._parse_results(
            _page(PALSGRAF_ROW, OPINION_ROW, STRAY_ROW), bare=True)
        self.assertEqual([scholar_cases.scholar_citation_case_law_cite(r)
                          for r in rows], ["248 N.Y. 339", "", ""])


class LikelyCitesTests(unittest.TestCase):
    def test_a_states_own_reports_before_wests(self):
        self.assertEqual(
            scholar_cases.case_law_likely_cites(
                ["550 N.E.2d 1", "135 Ill. 2d 1"],
                "1990"),
            ["135 Ill. 2d 1", "550 N.E.2d 1"])

    def test_years_a_reporter_was_not_scanned_for(self):
        # static.case.law's N.E.2d begins with the volumes of 1978.
        self.assertEqual(
            scholar_cases.case_law_likely_cites(
                ["123 N.E.2d 456", "5 Ill. 2d 789"],
                "1960"),
            ["5 Ill. 2d 789"])

    def test_the_table(self):
        self.assertEqual(len(case_law_reporters.YEARS), 401)
        self.assertTrue(case_law_reporters.covers("ny", 1928))
        self.assertFalse(case_law_reporters.covers("ne", 1928))
        self.assertTrue(case_law_reporters.covers("ny"))
        self.assertFalse(case_law_reporters.covers("ne2d", 1960))
        self.assertTrue(case_law_reporters.covers("ne2d", 1979))


class DetailsTests(unittest.TestCase):
    """case_law_row_details: the row's name and preview from
    static.case.law's record of the case."""

    RECORD = {
        "name_abbreviation": "Palsgraf v. Long Island Railroad",
        "casebody": {"opinions": [{
            "type": "majority", "author": "Cardozo, Ch. J.",
            "text": "Cardozo, Ch. J.\nPlaintiff was standing on a platform "
                    "of defendant's railroad after buying a ticket to go to "
                    "Rockaway Beach.\nA train stopped at the station."}]},
    }

    def details(self, title: str) -> dict:
        with patch.object(case_law_files, "case_law_metadata",
                          return_value=self.RECORD):
            return scholar_cases.case_law_row_details("248 N.Y. 339", title)

    def test_named_and_previewed(self):
        found = self.details("Palsgraf Case")
        self.assertEqual(found["name"], "Palsgraf v. Long Island Railroad")
        self.assertTrue(found["snippet"].startswith(
            "Plaintiff was standing on a platform"), found["snippet"])

    def test_another_case_at_the_page_names_nothing(self):
        self.assertEqual(self.details("Smith v. Jones"), {})

    def test_no_record_no_details(self):
        with patch.object(case_law_files, "case_law_metadata", return_value=None):
            self.assertEqual(
                scholar_cases.case_law_row_details("248 N.Y. 339", "Palsgraf Case"),
                {})


class SpotlightTests(unittest.TestCase):
    def test_it_takes_over_a_courtlistener_row(self):
        for bucket in ("exact", "ranked", "scotus", "juris", "cl"):
            self.assertTrue(search_ranking.prefer_source("caselaw", bucket), bucket)
        for bucket in ("scholar", "opiniondb", "caselaw", "phrase"):
            self.assertFalse(search_ranking.prefer_source("caselaw", bucket), bucket)
        # Scholar's own text, or a saved copy of it, takes over from it.
        self.assertTrue(search_ranking.prefer_source("scholar", "caselaw"))
        self.assertTrue(search_ranking.prefer_source("opiniondb", "caselaw"))

    def test_it_is_one_case_with_courtlisteners_row_of_it(self):
        mine = case_matching.case_signature("Palsgraf Case",
                                   "248 N.Y. 339, 162 N.E. 99", "1928")
        theirs = case_matching.case_signature("Palsgraf v. Long Island R.R. Co.",
                                     "162 N.E. 99", "1928", "ny")
        below = case_matching.case_signature("Palsgraf v. Long Island Railroad",
                                    "222 A.D. 166", "1927", "nyappdiv")
        self.assertTrue(case_matching.same_case(mine, theirs))
        self.assertFalse(case_matching.same_case(mine, below))

    def test_scholars_first_result_is_no_stray(self):
        page = [_row(url="u1"), _row(url="u2")]
        self.assertEqual(search_ranking.spotlight_phrase_page(page, 1, False, True), [])
        self.assertEqual(search_ranking.spotlight_phrase_page(page, 1, False, False),
                         page)
        self.assertEqual(search_ranking.spotlight_phrase_page(page, 0, False, True),
                         page)

    def test_the_search_asks_for_the_citation_rows(self):
        cited = ScholarResult("Palsgraf Case", "",
                              "162 NE 99, 248 NY 339, 225 NYS 412 - 1928",
                              cited_by=7377)
        opinion = ScholarResult(
            "Petition of Kinsman Transit Company",
            "https://scholar.google.com/scholar_case?case=1",
            "388 F. 2d 821 - Court of Appeals, 2nd Circuit, 1968")
        scholar = FakeScholar([cited, opinion])
        search = make_search("Palsgraf", scholar=scholar)
        with patch.object(spotlight_search, "case_law_row_details",
                          return_value={}):
            search._ask_scholar()
            search.root.run()
        self.assertEqual(scholar.asked, [("Palsgraf", True)])
        row, = search.view.rows
        self.assertEqual((row["name"], row["bucket"], row["open_fn"]),
                         ("Palsgraf Case", "caselaw",
                          ("caselaw", "248 N.Y. 339")))
        # The phrase fallback reads opinions only.
        self.assertEqual(search._rows.scholar_page, [opinion])


class OpenTests(unittest.TestCase):
    def test_opened_from_static_case_law_without_asking_scholar(self):
        calls = []
        stub = SimpleNamespace(
            root=object(),
            reporter_open_case=lambda parent, **kw: calls.append(kw) or True,
            _status_var=SimpleNamespace(set=lambda _t: None))
        facts = {"name": "Palsgraf Case"}
        open_it = gui.CourtListenerGUI._case_law_citation_opener(
            stub, "248 N.Y. 339", facts, "1928")
        # Renamed from static.case.law's record before the click.
        facts["name"] = "Palsgraf v. Long Island Railroad"
        open_it()
        self.assertEqual(calls, [{
            "cite": "248 N.Y. 339",
            "name": "Palsgraf v. Long Island Railroad",
            "year": "1928", "scholar": False}])

    def test_the_race_is_not_given_scholar(self):
        cls = next(n for n in TREE.body if isinstance(n, ast.ClassDef)
                   and n.name == "CourtListenerGUI")
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef)
                      and n.name == "open_cited_case_pdf")
        src = ast.get_source_segment(SRC, method)
        self.assertIn("if _SCHOLAR_AVAILABLE and scholar else None", src)
        self.assertIn("scholar=scholar)", src)   # …and the lookup goes on

    def test_the_main_windows_column_lists_them_too(self):
        inserted = []
        renamed = []
        stub = SimpleNamespace(
            _search_generation=1,
            _scholar_tree=SimpleNamespace(
                get_children=lambda: [],
                insert=lambda _p, _i, iid, values: inserted.append(values)),
            _scholar_status_var=SimpleNamespace(set=lambda _t: None),
            _rename_case_law_row=lambda *a: renamed.append(a[1]))
        rows = [_row(), _row(title="Palsgraff v. Long Is. R.", cited_by=2),
                _row(title="Petition of Kinsman Transit Company", url="u",
                     source="388 F. 2d 821 - Court of Appeals, 2nd Circuit, "
                            "1968 - Google Scholar")]
        gui.CourtListenerGUI._on_scholar_search_results(stub, rows, 1)
        self.assertEqual([v[0] for v in inserted],
                         ["Palsgraf Case",
                          "Petition of Kinsman Transit Company"])
        self.assertIn("static.case.law", inserted[0][1])
        self.assertEqual(renamed, ["248 N.Y. 339"])


if __name__ == "__main__":
    unittest.main()
