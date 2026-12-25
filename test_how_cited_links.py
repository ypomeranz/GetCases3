"""Following a Google Scholar link to a case Scholar holds no text of.

Nash v. United States, 229 U.S. 373 (1913), cites "Commonwealth v. Pierce, 138
Massachusetts, 165, 178" and "Commonwealth v. Chance, 174 Massachusetts, 245,
252".  Scholar links each to its "How cited" page (``scholar_case?about=``) —
the citing passages, never an opinion — because it matched neither citation to
an opinion it holds.  Two things went wrong following them:

* The comma the U.S. Reports then set between reporter and page ("138
  Massachusetts, 165") kept the citation from being read at all, so the link
  had only its case name to go on, and CourtListener's name search opened
  whichever "Commonwealth v. Pierce" it ranked first.
* An empty answer from Scholar was taken for a busy Scholar: the "How cited"
  page was asked for again and again, as if the opinion might yet appear on
  it, and so was every search that had already found nothing.

Now the older comma form reads as a citation, and the fetcher tells an answer
("no copy of that here") from a failure to ask (a block, a timeout), so only
the second is retried.  Scholar itself is stubbed: every URL asked of it is
recorded.
"""

import contextlib
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

import link_follower
from link_fakes import follower, links, one_link
from link_follower import Cited
from citation_reader import CitationReader, url_action
import copy_finder
import case_law_files
import citations
from google_scholar import (
    GoogleScholarFetcher,
    ScholarError,
    Span,
    is_how_cited_url,
    parse_opinion_blocks,
)

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")
try:  # the app itself needs tkinter, which a headless run may not have
    import courtlistener_gui as gui
    import source_texts
except Exception:  # pragma: no cover - depends on the machine
    gui = None


WAKELY_URL = ("https://scholar.google.com/scholar_case?about=2798076343637491245"
              "&q=California+v+Acevedo&hl=en&as_sdt=2006")
PIERCE_URL = ("https://scholar.google.com/scholar_case?about=8429242000591666836"
              "&q=%22496+U.S.+310%22&hl=en&as_sdt=2006")

# The passage of Nash v. United States as Scholar serves it.
NASH = (
    '<div id="gs_opinion"><p>"The very meaning of the fiction of implied '
    "malice in such cases at common law was, that a man might have to answer "
    "with his life for consequences which he neither intended nor foresaw.\" "
    '<a class="gsl_co_link" href="/scholar_case?about=8429242000591666836'
    '&amp;q=%22496+U.S.+310%22&amp;hl=en&amp;as_sdt=2006"><i>Commonwealth</i>'
    " v. <i>Pierce,</i> 138 Massachusetts, 165, 178</a>. "
    '<a class="gsl_co_link" href="/scholar_case?about=14711276049707085020'
    '&amp;q=%22496+U.S.+310%22&amp;hl=en&amp;as_sdt=2006"><i>Commonwealth</i>'
    " v. <i>Chance,</i> 174 Massachusetts, 245, 252</a>. \"The criterion in "
    "such cases is to examine whether common social duty would, under the "
    "circumstances, have suggested a more circumspect conduct.\"</p></div>"
)

# Scholar's "How cited" page: the case as Scholar records it, and the
# passages citing it — no #gs_opinion.
HOW_CITED = (
    "<html><head><title>Commonwealth v. Pierce, 138 Mass. 165 - 1884 - Google "
    'Scholar</title></head><body><div id="gs_ab_md"><h1 dir="ltr">'
    "Commonwealth v. Pierce, 138 Mass. 165 - 1884</h1></div>"
    '<div id="gs_bdy_ccl"><div id="gs_howcited_ccl"><h3 class="gs_section_title">'
    'How this document has been cited</h3><div class="gs_result">'
    '<div class="gs_citation">- in <a href="/scholar_case?case=4663763378165729878">'
    "Stoianoff v. State of Montana, 1981</a></div></div></div></div></body></html>"
)

# A results page on which nothing is the case searched for: Scholar lists
# the citation-only record without a link, then opinions citing it.
NO_MATCH = (
    '<html><body><div id="gs_res_ccl"><div id="gs_res_ccl_mid">'
    '<div class="gs_r gs_or gs_scl"><h3 class="gs_rt">'
    '<span class="gs_ctu">[CITATION]</span> Commonwealth v. Pierce</h3>'
    '<div class="gs_a">138 Mass. 165 - 1884</div></div>'
    '<div class="gs_r gs_or gs_scl"><h3 class="gs_rt">'
    '<a href="/scholar_case?case=18172200469031796162">Commonwealth v. Burke'
    '</a></h3><div class="gs_a">457 NE 2d 622, 390 Mass. 480 - Mass: Supreme '
    "Judicial Court, 1983</div></div></div></div></body></html>"
)

# Not a results page at all: a bot check served with a 200.
INTERSTITIAL = ('<html><body><form id="gs_captcha_f">Please show you\'re not '
                "a robot</form></body></html>")


class LinksToWhatIsNoCaseTests(unittest.TestCase):
    """Scholar gives a "How cited" page to an agency's order and a foreign
    case as well.  No opinion is behind it anywhere, so it is no link."""

    @staticmethod
    def _linked(passage: str) -> list:
        block, = parse_opinion_blocks(
            f'<div id="gs_opinion"><p>{passage}</p></div>')
        made = links()
        made.start([SimpleNamespace(blocks=[block], footnotes=[])],
                   block.text())
        return [span.text for span, tag in made.pieces(block) if tag]

    @staticmethod
    def _anchor(kind: str, text: str) -> str:
        return f'<a href="/scholar_case?{kind}=8429242000591666836">{text}</a>'

    def test_an_agency_s_order_and_a_foreign_case_are_not_linked(self):
        for text, after in (
                ("Gale Products, 142 N. L. R. B. 1246", ""),
                ("Rex v. Bourne, [1939] 1 K. B. 687", ""),
                # Scholar ends this one in the middle.
                ("Matter of Joseph, 22 I. &amp; N.", " Dec. 799 (BIA 1999)")):
            with self.subTest(text=text):
                self.assertEqual(self._linked(
                    f"See {self._anchor('about', text)}{after}."), [])

    def test_an_opinion_scholar_has_stays_linked_however_it_is_cited(self):
        self.assertEqual("".join(self._linked(
            "See " + self._anchor("case", "Gale, 142 N. L. R. B. 1246"))),
            "Gale, 142 N. L. R. B. 1246")

    def test_a_case_it_has_only_cited_stays_linked(self):
        self.assertEqual("".join(self._linked(
            "See " + self._anchor("about", "Ex parte Bollman, 4 Id. 75"))),
            "Ex parte Bollman, 4 Id. 75")


class _FakeScholar:
    """Stands in for ``GoogleScholarFetcher._get``: a page per URL (a
    callable page raises instead), recording every URL asked for."""

    def __init__(self, page=NO_MATCH):
        self.page = page
        self.urls: list[str] = []

    def __call__(self, url, referer=""):
        self.urls.append(url)
        page = self.page(url) if callable(self.page) else self.page
        return SimpleNamespace(status_code=200, url=url, text=page)


def _raise(exc):
    def page(_url):
        raise exc
    return page


class _Inline:
    """``threading.Thread`` run in place, so a worker's posts are made
    before the test looks."""

    def __init__(self, target=None, daemon=None):
        self.target = target

    def start(self):
        self.target()


# ---------------------------------------------------------------------------
# Reading the citation
# ---------------------------------------------------------------------------

class OlderCommaFormTests(unittest.TestCase):
    """"138 Massachusetts, 165" — a comma between reporter and page."""

    def test_nash_s_citations_are_read(self):
        for text, cite, pin in (
            ("Commonwealth v. Pierce, 138 Massachusetts, 165, 178",
             "138 Massachusetts 165", "178"),
            ("Commonwealth v. Chance, 174 Massachusetts, 245, 252",
             "174 Massachusetts 245", "252"),
        ):
            with self.subTest(text=text):
                self.assertEqual(citations.cite_target_from_text(text, {}),
                                 (cite, pin))

    def test_in_every_kind_of_reporter_it_was_used_with(self):
        for text, cite in (
            ("Marbury v. Madison, 1 Cranch, 137", "1 Cranch 137"),
            ("Johnson v. McIntosh, (8 Wheat., 595,)", "8 Wheat. 595"),
            ("Ex parte Crouch, 112 U.S., 178, 180", "112 U.S. 178"),
            ("Commonwealth v. Savings Bank, 5 Allen, 431", "5 Allen 431"),
            ("Winney v. Whitesides, 1 Mo., 473", "1 Mo. 473"),
            ("Cochran v. McCleary, 22 Iowa, 75", "22 Iowa 75"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    citations.cite_target_from_text(text, {})[0], cite)

    def test_it_links_in_running_text(self):
        text = ('"… which he neither intended nor foresaw." Commonwealth v. '
                "Pierce, 138 Massachusetts, 165, 178. Commonwealth v. Chance, "
                "174 Massachusetts, 245, 252.")
        self.assertEqual(
            [action for _s, _e, action in citations.detect_links(text)],
            [("cite", "138 Massachusetts 165@178"),
             ("cite", "174 Massachusetts 245@252")])

    def test_after_a_signal(self):
        # The old reports cite Gibbons v. Ogden by the page drawn on, after
        # a signal as often as after the case's name.
        for text, cite in (
            ("See 9 Wheaton, 204.", "9 Wheaton 204"),
            ("Cf. 4 Cranch, 75.", "4 Cranch 75"),
            ("See, e.g., 22 Iowa, 75.", "22 Iowa 75"),
            ("But see 1 Pet., 100.", "1 Pet. 100"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    [a for _s, _e, a in citations.detect_links(text)],
                    [("cite", cite)])

    def test_prose_of_the_same_shape_is_left_alone(self):
        for text in (
            "In 1990, 3 Bush, 5 Clinton appointees sat on the court.",
            "We see 3 Bush, 5 Clinton appointees on the court.",
            "the jury of 1 Black, 2 Hispanic and 9 white jurors",
            "the venire: 12 white, 1 Black, 2 Hispanic",
            "notice given on 1 Jan., 1990",
            "(2 Cir., 1940)",
            "In 1990 Congress, 12 States objected",
        ):
            with self.subTest(text=text):
                self.assertEqual(citations.iter_case_citations(text), ())

    def test_only_a_reporter_known_by_name(self):
        # A treatise is cited in the same shape, but is no reporter.
        self.assertEqual(
            citations.cite_target_from_text(
                "Mitchel v. Reynolds, 1 Smith's Leading Cases, 705", {}),
            ("", ""))

    def test_each_nominative_cite_is_found_once(self):
        text = "Marbury v. Madison, 1 Cranch 137; Smith v. Jones, 19 Pick. 234"
        self.assertEqual(
            [citations.case_match_text(m)
             for m in citations.iter_case_citations(text)],
            ["1 Cranch 137", "19 Pick. 234"])


class ShortFormWithoutAtTests(unittest.TestCase):
    """A modern short form that drops its "at" takes the same shape — "131
    S.Ct., 1157" — and is a pin into the case the text cites in full."""

    TEXT = ("Michigan v. Bryant, 562 U.S. 344, 131 S.Ct. 1143 (2011). Later: "
            "id., at 358-359, 131 S.Ct., 1157-1158. And Bryant, supra, at 379, "
            "131 S.Ct., at 1167.")

    def test_it_is_no_case_of_its_own(self):
        self.assertEqual(citations.build_short_cite_index(self.TEXT),
                         {("562", "us"): [344], ("131", "sct"): [1143]})

    def test_later_short_forms_still_find_the_case(self):
        actions = [action for _s, _e, action in citations.detect_links(self.TEXT)]
        self.assertIn(("cite", "131 S.Ct. 1143@1167"), actions)
        self.assertNotIn(("cite", "131 S.Ct. 1157"), actions)

    def test_a_link_reading_it_pins_the_case(self):
        index = citations.build_short_cite_index(
            "Wilson v. Seiter, 501 U. S. 294 (1991).")
        self.assertEqual(
            citations.cite_target_from_text(
                "Wilson, 501 U. S., 306-309", index),
            ("501 U.S. 294", "306"))

    def test_a_whole_case_name_makes_a_case_of_its_own(self):
        # Brown v. Keene, 8 Pet. 112, and Jackson v. Ashton, 8 Pet. 148, are
        # two cases in one volume, 36 pages apart.
        index = citations.build_short_cite_index(
            "Brown v. Keene, 8 Peters 112; Ex parte Watkins, 3 Peters 193.")
        for text, cite in (
            ("Jackson v. Ashton, (8 Peters, 148;)", "8 Peters 148"),
            ("Ex parte Kearney, 3 Peters, 201", "3 Peters 201"),
            ("Ashton, 8 Peters, 148", "8 Peters 112"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    citations.cite_target_from_text(text, index)[0], cite)


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class NashLinkActionTests(unittest.TestCase):
    """What clicking the Pierce and Chance links in Nash sets off."""

    def _actions(self):
        reader = CitationReader({}, {})
        links: dict[str, str] = {}
        for block in parse_opinion_blocks(NASH):
            for span in block.spans:
                if span.link:
                    links[span.link] = links.get(span.link, "") + span.text
        return [reader.scholar_link(text, href)
                for href, text in links.items()]

    def test_each_link_carries_its_citation_pin_and_name(self):
        (kind1, pierce), (kind2, chance) = self._actions()
        self.assertEqual((kind1, kind2), ("url", "url"))
        self.assertTrue(is_how_cited_url(pierce.split("\t")[0]))
        self.assertEqual(pierce.split("\t")[1:], [
            "pin=178", "cite=138 Massachusetts 165",
            "name=Commonwealth v. Pierce"])
        self.assertEqual(chance.split("\t")[1:], [
            "pin=252", "cite=174 Massachusetts 245",
            "name=Commonwealth v. Chance"])


# ---------------------------------------------------------------------------
# Telling Scholar's answer from a failure to ask it
# ---------------------------------------------------------------------------

class _FetcherFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.scholar = _FakeScholar()
        self.fetcher = GoogleScholarFetcher(
            cache_path=Path(self._tmp.name) / "cache.db", delay=0.0)
        self.fetcher._browser_dead = True   # never launch a real Firefox
        self.fetcher._get = self.scholar    # type: ignore[assignment]

    def tearDown(self):
        self.fetcher.close_cache()  # so Windows lets the directory go
        self._tmp.cleanup()


class AbsentOrUnreachableTests(_FetcherFixture):

    def test_a_how_cited_link_is_never_fetched_as_an_opinion(self):
        self.assertIsNone(self.fetcher.fetch_by_url(PIERCE_URL))
        self.assertTrue(self.fetcher.last_fetch_absent())
        self.assertEqual(self.scholar.urls, [])

    def test_a_how_cited_page_is_an_answer(self):
        # A case= link that turns out to be one all the same.
        self.scholar.page = HOW_CITED
        url = "https://scholar.google.com/scholar_case?case=1"
        self.assertIsNone(self.fetcher.fetch_by_url(url))
        self.assertTrue(self.fetcher.last_fetch_absent())

    def test_a_page_not_found_is_an_answer(self):
        self.scholar.page = _raise(requests.HTTPError(
            "404", response=SimpleNamespace(status_code=404)))
        url = "https://scholar.google.com/scholar_case?case=2"
        self.assertIsNone(self.fetcher.fetch_by_url(url))
        self.assertTrue(self.fetcher.last_fetch_absent())

    def test_a_block_or_a_timeout_is_not(self):
        for exc in (ScholarError("HTTP 429 blocked"),
                    requests.Timeout("timed out"),
                    requests.HTTPError(
                        "503", response=SimpleNamespace(status_code=503))):
            with self.subTest(exc=exc):
                self.scholar.page = _raise(exc)
                url = "https://scholar.google.com/scholar_case?case=3"
                self.assertIsNone(self.fetcher.fetch_by_url(url))
                self.assertFalse(self.fetcher.last_fetch_absent())
                self.assertIsNone(
                    self.fetcher.fetch_by_citation("138 Mass. 165"))
                self.assertFalse(self.fetcher.last_fetch_absent())

    def test_a_results_page_with_nothing_bearing_the_cite_is_an_answer(self):
        self.assertIsNone(self.fetcher.fetch_by_citation(
            "138 Mass. 165", case_name="Commonwealth v. Pierce"))
        self.assertTrue(self.fetcher.last_fetch_absent())
        self.assertIsNone(self.fetcher.take_post_search_failure())

    def test_a_page_that_is_no_results_page_is_not(self):
        self.scholar.page = INTERSTITIAL
        self.assertIsNone(self.fetcher.fetch_by_citation("138 Mass. 165"))
        self.assertFalse(self.fetcher.last_fetch_absent())

    def test_a_case_found_whose_page_answers_nothing_is_not_retried(self):
        results = NO_MATCH.replace(
            "457 NE 2d 622, 390 Mass. 480", "138 Mass. 165")
        self.scholar.page = lambda url: (
            HOW_CITED if "scholar_case" in url else results)
        self.assertIsNone(self.fetcher.fetch_by_citation("138 Mass. 165"))
        self.assertTrue(self.fetcher.last_fetch_absent())
        self.assertIsNone(self.fetcher.take_post_search_failure())

    def test_each_thread_hears_its_own_answer(self):
        self.assertIsNone(self.fetcher.fetch_by_url(PIERCE_URL))
        seen = []
        self.scholar.page = _raise(ScholarError("blocked"))

        def other() -> None:
            self.fetcher.fetch_by_url(
                "https://scholar.google.com/scholar_case?case=4")
            seen.append(self.fetcher.last_fetch_absent())

        worker = threading.Thread(target=other)
        worker.start()
        worker.join()
        self.assertEqual(seen, [False])
        self.assertTrue(self.fetcher.last_fetch_absent())

    def test_the_how_cited_heading_is_read_once(self):
        self.scholar.page = HOW_CITED
        for _ in range(2):
            self.assertEqual(self.fetcher.how_cited_heading(PIERCE_URL),
                             "Commonwealth v. Pierce, 138 Mass. 165 - 1884")
        self.assertEqual(len(self.scholar.urls), 1)

    def test_a_heading_is_only_read_off_a_how_cited_page(self):
        self.scholar.page = INTERSTITIAL
        self.assertEqual(self.fetcher.how_cited_heading(PIERCE_URL), "")
        self.scholar.page = _raise(ScholarError("blocked"))
        self.assertEqual(self.fetcher.how_cited_heading(PIERCE_URL), "")


# ---------------------------------------------------------------------------
# Following the link
# ---------------------------------------------------------------------------

@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class FollowingHowCitedLinksTests(unittest.TestCase):

    CASE = Cited("138 Mass. 165", name="Commonwealth v. Pierce")

    def _follow(self, following, links):
        with mock.patch.object(link_follower.threading, "Thread", _Inline):
            following.follow(links, "lnk1")

    def _scholar(self, absent=True):
        fetcher = mock.Mock()
        fetcher.fetch_by_url.return_value = None
        fetcher.fetch_by_citation.return_value = None
        fetcher.last_fetch_absent.return_value = absent
        return fetcher

    def test_the_link_is_looked_up_by_its_citation(self):
        fetcher = self._scholar()
        following = follower(scholar=fetcher)
        self._follow(following, one_link(url_action(
            PIERCE_URL, pin="178", cite="138 Massachusetts 165",
            name="Commonwealth v. Pierce")))
        # The scan first, by the citation …
        self.assertEqual(
            following._app.open_cited_case_pdf.call_args.args[1],
            ("cite", "138 Massachusetts 165@178"))
        # … then Scholar, searched by it — never the "How cited" page.
        fetcher.fetch_by_url.assert_not_called()
        fetcher.fetch_by_citation.assert_called_once_with(
            "138 Massachusetts 165", case_name="Commonwealth v. Pierce")
        following._post.assert_called_once_with(
            following._scholar_answered, None,
            Cited("138 Massachusetts 165", "178", "Commonwealth v. Pierce"),
            True)

    def test_scholar_s_citation_is_read_when_the_link_gives_none(self):
        fetcher = self._scholar()
        fetcher.how_cited_heading.return_value = (
            "Commonwealth v. Pierce, 138 Mass. 165 - 1884")
        following = follower(scholar=fetcher, at_once=True)
        following._scholar_failed = mock.Mock()
        links = one_link(("url", PIERCE_URL))
        self._follow(following, links)
        fetcher.how_cited_heading.assert_called_once_with(PIERCE_URL)
        self.assertEqual(links.actions["lnk1"], url_action(
            PIERCE_URL, cite="138 Mass. 165", name="Commonwealth v. Pierce"))
        fetcher.fetch_by_url.assert_not_called()
        fetcher.fetch_by_citation.assert_called_once_with(
            "138 Mass. 165", case_name="Commonwealth v. Pierce")

    def test_a_pin_the_link_sets_after_the_page_rides_along(self):
        # Acevedo, 500 U.S. at 581 (Scalia, J.): "Wakely v. Hart, 6 Binney
        # 316, 318" — a reporter name the reader doesn't know, so only
        # Scholar's page says where the case begins, and 318 is the pin.
        fetcher = self._scholar()
        fetcher.how_cited_heading.return_value = (
            "Wakely v. Hart, 6 Binn. 316 - Pa: Supreme Court 1814")
        following = follower(scholar=fetcher, at_once=True)
        following._scholar_failed = mock.Mock()
        links = one_link(("url", WAKELY_URL),
                         "Wakely v. Hart, 6 Binney 316, 318 (Pa. 1814)")
        self._follow(following, links)
        self.assertEqual(links.actions["lnk1"], url_action(
            WAKELY_URL, pin="318", cite="6 Binn. 316",
            name="Wakely v. Hart"))

    def test_an_answer_opens_the_next_best_copy_without_retrying(self):
        following = follower(scholar=self._scholar(), client=object())
        following.seek_elsewhere = mock.Mock()
        following._ask_scholar_again = mock.Mock()
        following._scholar_failed(self.CASE, absent=True)
        following.seek_elsewhere.assert_called_once_with(
            self.CASE, retry=0, scholar_absent=True)
        # With nothing to look the case up by, it is left at that.
        following._scholar_failed(Cited(url=PIERCE_URL), absent=True)
        following._ask_scholar_again.assert_not_called()

    def test_a_failure_to_ask_still_retries(self):
        following = follower(scholar=self._scholar(False), client=object())
        following.seek_elsewhere = mock.Mock()
        following._scholar_failed(self.CASE, absent=False)
        self.assertEqual(
            following.seek_elsewhere.call_args.kwargs["retry"], 3)

    def test_nothing_found_elsewhere_does_not_send_it_back_to_scholar(self):
        following = follower(scholar=self._scholar(), at_once=True)
        following._ask_scholar_again = mock.Mock()
        with mock.patch.object(source_texts, "case_law_text_source",
                               return_value=None), \
                mock.patch.object(case_law_files, "case_law_pdf_for_cite",
                                  return_value=""), \
                mock.patch.object(link_follower.threading, "Thread",
                                  _Inline):
            following.seek_elsewhere(self.CASE, retry=0, scholar_absent=True)
        following._ask_scholar_again.assert_not_called()
        self.assertIn("nor has Google Scholar a copy",
                      following._status.set.call_args.args[0])

    def test_retrying_stops_at_scholar_s_answer(self):
        fetcher = self._scholar()
        following = follower(scholar=fetcher, at_once=True)
        self._ask_again(following)
        self.assertEqual(fetcher.fetch_by_citation.call_count, 1)
        following._status.set.assert_called_with(
            "Google Scholar has no copy of the cited case.")

    def _ask_again(self, following, *attempts):
        """The waits left out; how many there were."""
        with mock.patch.object(link_follower.threading, "Thread", _Inline), \
                mock.patch.object(link_follower.time, "sleep") as sleep:
            following._ask_scholar_again(self.CASE, *attempts)
        return sleep.call_count

    # Every browser failed the link's request: its follow-ups give up, and a
    # new request of the reader's tries the browsers again.

    def _recording_scholar(self, gave_up=False):
        fetcher = self._scholar(absent=False)
        fetcher.browsers_gave_up.return_value = gave_up
        scope = {"on": False, "seen": []}

        @contextlib.contextmanager
        def following_up():
            scope["on"] = True
            try:
                yield
            finally:
                scope["on"] = False

        fetcher.following_up = following_up
        fetcher.fetch_by_citation.side_effect = (
            lambda *a, **k: scope["seen"].append(scope["on"]))
        return fetcher, scope

    def test_a_clicked_link_is_a_new_request(self):
        fetcher, scope = self._recording_scholar()
        following = follower(scholar=fetcher)
        self._follow(following, one_link(("cite", "138 Mass. 165")))
        following._app.scholar.new_request.assert_called_once_with()
        self.assertEqual(scope["seen"], [False])

    def test_its_text_sought_after_the_scan_is_a_follow_up(self):
        fetcher, scope = self._recording_scholar()
        following = follower(scholar=fetcher)
        app = following._app
        # Its scan is looked for, and in the end not found.
        app.open_cited_case_pdf.return_value = True
        self._follow(following, one_link(("cite", "138 Mass. 165")))
        fetcher.fetch_by_citation.assert_not_called()
        fetcher.new_request.reset_mock()
        with mock.patch.object(link_follower.threading, "Thread", _Inline):
            app.open_cited_case_pdf.call_args.kwargs["fallback"]()
        fetcher.new_request.assert_not_called()
        self.assertEqual(scope["seen"], [True])
        # The load waiting on the text is taken up, and the scan not looked
        # for again.
        app.claim_text_load.assert_called_once()
        app.open_cited_case_pdf.assert_called_once()

    def _retry_behind(self, fetcher, *attempts):
        """A reader open on another copy goes on asking for Scholar's."""
        app = mock.Mock()
        app.scholar_fetcher.return_value = fetcher
        finder = copy_finder.CopyFinder(app, {}, lambda fn, *args: fn(*args))
        with mock.patch.object(copy_finder.threading, "Thread", _Inline), \
                mock.patch.object(copy_finder.time, "sleep") as sleep, \
                mock.patch.object(copy_finder, "scholar_parallel_cites",
                                  return_value=["16 Mass. 1"]):
            finder.scholar_again("138 Mass. 165", "", "Pierce", mock.Mock(),
                                 *attempts)
        return sleep.call_count

    def test_retries_are_follow_ups(self):
        fetcher, scope = self._recording_scholar()
        self._retry_behind(fetcher, 2)
        self._ask_again(follower(scholar=fetcher), 1)
        self.assertEqual(scope["seen"], [True, True, True, True])

    def test_retries_give_up_once_every_browser_failed(self):
        fetcher, _scope = self._recording_scholar(gave_up=True)
        following = follower(scholar=fetcher, at_once=True)
        waits = self._retry_behind(fetcher) + self._ask_again(following)
        fetcher.fetch_by_citation.assert_not_called()
        self.assertEqual(waits, 0)
        self.assertIn("could not be reached in any browser",
                      following._status.set.call_args.args[0])


# ---------------------------------------------------------------------------
# One Scholar link, however it was set
# ---------------------------------------------------------------------------

@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class ScholarLinkPiecesTests(unittest.TestCase):
    """Scholar sets one case link in several styled pieces.  Each piece
    used to be a link of its own, read off its own few words: "v." named
    nobody, and "(concurring opinion)" opened its case at the first page."""

    @staticmethod
    def _links(spans, ranges):
        """(text, tag, action) for each piece rendered as a link, where our
        own reading of the block found the citations *ranges*."""
        block, made = SimpleNamespace(spans=spans), links()
        made._ranges = {id(block): ranges}
        return [(piece.text, tag, made.actions[tag])
                for piece, tag in made.pieces(block) if tag]

    def test_what_is_left_of_a_link_goes_where_its_citation_goes(self):
        # Manuel v. City of Joliet, 903 F.3d 667, 669 (7th Cir. 2018).
        href = "https://scholar.google.com/scholar_case?case=4716794293588309059"
        cite = "Turley v. Rednour, 729 F.3d 645, 654-55 (7th Cir. 2013)"
        links = self._links([
            Span("Turley v. Rednour", italic=True, link=href),
            Span(", 729 F.3d 645, 654-55 (7th Cir. 2013) (concurring opinion)",
                 link=href),
        ], [(0, len(cite), ("cite", "729 F.3d 645@654"))])
        self.assertEqual("".join(t for t, _g, _a in links),
                         cite + " (concurring opinion)")
        self.assertEqual({(g, a) for _t, g, a in links},
                         {(links[0][1], ("cite", "729 F.3d 645@654"))})

    def test_a_link_set_in_pieces_is_one_link_read_whole(self):
        about = "https://scholar.google.com/scholar_case?about=2798076343637491245"
        spans = [
            Span("See "),
            Span("Wakely", italic=True, link=about),
            Span(" v. ", link=about),
            Span("Hart,", italic=True, link=about),
            Span(" 6 Binney 316, 318 (Pa. 1814)", link=about),
            Span(". See 10 Johns. 263."),
        ]
        text = "".join(s.text for s in spans)
        start = text.index("10 Johns. 263")
        found = self._links(spans, [
            (start, start + len("10 Johns. 263"), ("cite", "10 Johns. 263"))])
        wakely = [(t, g, a) for t, g, a in found if a[0] == "url"]
        self.assertEqual("".join(t for t, _g, _a in wakely),
                         "Wakely v. Hart, 6 Binney 316, 318 (Pa. 1814)")
        self.assertEqual(len({g for _t, g, _a in wakely}), 1)
        self.assertIn("name=Wakely v. Hart", wakely[0][2][1])

    def test_a_star_page_inside_a_link_does_not_split_it(self):
        href = ("https://scholar.google.com/scholar_case?"
                "case=15820223925611411971")
        spans = [Span("California v. Carney, 471 ", link=href),
                 Span("*583", pagenum=True),
                 Span(" U. S. 386 (1985)", link=href)]
        links = self._links(spans, [])
        self.assertEqual([t for t, _g, _a in links],
                         ["California v. Carney, 471 ", " U. S. 386 (1985)"])
        self.assertEqual(len({g for _t, g, _a in links}), 1)
        self.assertIn("cite=471 U.S. 386", links[0][2][1])


if __name__ == "__main__":
    unittest.main()
