"""Which text the app opens when Google Scholar has no copy of a case.

Google Scholar is asked first for every case and, where it answers, nothing
else is consulted.  Where it does not, the next thing asked is
**static.case.law** — the Caselaw Access Project's own text of the printed
report, filed under the citation and paginated to the reporter that citation
names — and only after that CourtListener, whose transcription need not be
paginated to any reporter at all and which is what answers for every decision
since CAP's scans stop.

These tests drive the three places that make the choice — opening a case from
a search result, opening one after a Google Scholar error, and resolving a
citation out of a list or a brief — plus the window each opens.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import link_follower
from case_opener import CaseOpener
from cited_text import CitedText
from link_fakes import follower
from link_follower import Cited
import source_texts
import case_search
import case_law_files



class _Source:
    """A text source shaped the way the real ones come back."""

    def __init__(self, kind, label, url="", text="text", item=None,
                 parts=("part",), blocks=("block",)):
        self.kind, self.source_label, self.source_url = kind, label, url
        self.text, self.item = text, dict(item or {})
        self.parts, self.blocks = list(parts), list(blocks)
        self.button_label = "Text"


CAP = _Source(
    "case_law", "static.case.law",
    "https://static.case.law/f2d/410/cases/0701-01.json",
    text="The static.case.law report",
    item={"caseName": "Pearson v. Dodd", "citation": ["410 F.2d 701"],
          "court": "D.C. Cir.", "dateFiled": "1969-02-24"},
    parts=["cap part"], blocks=["PEARSON v. DODD"])

CLUSTER = {
    "cluster_id": 99,
    "caseName": "Pearson v. Dodd",
    "citation": ["410 F.2d 701"],
    "dateFiled": "1969-02-24",
    "court_id": "cadc",
}


class _Reader:
    """A ``ReaderWindow`` the app opened."""

    built: list = []

    def __init__(self, parent, app, url, html, **kw):
        self.parent, self.url, self.html, self.kw = parent, url, html, kw
        self.searched = False
        self.retried = self.jumped = None
        _Reader.built.append(self)

    def search_scholar(self):
        self.searched = True

    def retry_scholar(self, *args):
        self.retried = args

    def jump_to_cite_page(self, cite, pin):
        self.jumped = (cite, pin)


class _Fetcher:
    """Google Scholar, with or without a copy of the case."""

    def __init__(self, result=None, error=False, failed=""):
        self.result, self.error, self.failed = result, error, failed
        self.asked: list = []
        self.named: list = []   # (case_name, year) each lookup was given
        self.kept: dict = {}

    def get_cached(self, key):
        return self.kept.get(key)

    def put_cached(self, key, url, html):
        self.kept[key] = (url, html)

    def take_post_search_failure(self):
        return self.failed

    def fetch_by_citation(self, cite, case_name="", year=""):
        self.asked.append(cite)
        self.named.append((case_name, year))
        if self.error:
            raise RuntimeError("blocked")
        return self.result


class SourcePreferenceTests(unittest.TestCase):
    """What opens for a case CourtListener lists."""

    def setUp(self):
        _Reader.built.clear()
        self.app = mock.Mock()
        self.app.post_root.side_effect = lambda fn, *args: fn(*args)
        self.opener = CaseOpener(self.app)
        self.cap = self._patch("source_texts.case_law_text_source")
        self.cap.return_value = None        # static.case.law has nothing
        self.cl = self._patch("case_text.assemble_case_parts")
        self.cl.return_value = (["cl part"], ["cl block"],
                                "The CourtListener text", {})
        self.similarity = self._patch("google_scholar.text_similarity")
        self.similarity.return_value = 0.0
        self.anywhere = self._patch("case_opener.find_scholar_for_item")
        self.anywhere.return_value = (None, None, "")
        self.warned = self._patch("case_opener.messagebox.showwarning")
        self._patch("reader_window.ReaderWindow", _Reader)
        self._patch("builtins.print")

    def _patch(self, *what):
        patcher = mock.patch(*what)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _open(self, fetcher=None, client="client", **fields):
        self.opener.best_text({**CLUSTER, **fields}, fetcher or _Fetcher(),
                              client)
        return _Reader.built[-1] if _Reader.built else None

    # --- opening a case from a search result -------------------------
    def test_static_case_law_is_preferred_to_courtlistener(self):
        self.cap.return_value = CAP
        reader = self._open()
        self.assertEqual(reader.kw["primary_source_kind"], "case_law")
        self.assertEqual(reader.kw["primary_source_label"], "static.case.law")
        self.assertEqual(reader.kw["cl_text"], "The static.case.law report")
        self.assertEqual(reader.kw["cl_parts"], ["cap part"])
        self.assertEqual(
            reader.kw["primary_source_url"],
            "https://static.case.law/f2d/410/cases/0701-01.json")

    def test_courtlistener_answers_for_a_case_cap_does_not_hold(self):
        reader = self._open()
        self.assertEqual(reader.kw["cl_text"], "The CourtListener text")
        self.assertNotIn("primary_source_kind", reader.kw)

    def test_the_lookup_carries_the_cites_the_name_and_the_date(self):
        self._open()
        self.cap.assert_called_once_with(
            ["410 F.2d 701"], "Pearson v. Dodd", "1969-02-24")

    def test_scholar_s_own_copy_is_still_what_opens(self):
        fetcher = _Fetcher(result=("https://scholar.test/x", "<p>same</p>"))
        self.similarity.return_value = 1.0
        reader = self._open(fetcher)
        self.assertEqual((reader.url, reader.html), fetcher.result)
        self.assertEqual(reader.kw["cl_text"], "The CourtListener text")
        self.cap.assert_not_called()
        # Known to be this case, it opens without being compared again.
        self.assertEqual(fetcher.kept, {"verified:cluster:99": fetcher.result})
        self.cl.reset_mock()
        again = self._open(fetcher)
        self.assertEqual(again.html, fetcher.result[1])
        self.assertEqual(len(fetcher.asked), 1)
        self.cl.assert_not_called()

    def test_another_case_scholar_has_at_the_citation_is_passed_over(self):
        reader = self._open(_Fetcher(result=("https://s.test/y", "<p>x</p>")))
        self.assertEqual((reader.html, reader.kw["cl_text"]),
                         ("", "The CourtListener text"))

    def test_scholar_s_opens_unverified_with_nothing_to_compare(self):
        self.cl.side_effect = OSError("down")
        reader = self._open(_Fetcher(result=("https://s.test/y", "<p>x</p>")))
        self.assertEqual(reader.html, "<p>x</p>")
        self.assertIn("unverified", reader.kw["note"])

    def test_with_no_other_text_scholar_is_searched_every_way(self):
        self.cl.return_value = ([], [], "", {})
        self.anywhere.return_value = (("https://s.test/z", "<p>z</p>"), "",
                                      "by name")
        self.assertEqual(self._open().html, "<p>z</p>")

    def test_scholar_is_told_which_case_at_the_page_is_meant(self):
        # Another case can begin on the same reporter page; the cluster's own
        # caption and year are what pick this one out of Scholar's results.
        fetcher = _Fetcher()
        self._open(fetcher=fetcher)
        self.assertEqual(fetcher.asked, ["410 F.2d 701"])
        self.assertEqual(fetcher.named, [("Pearson v. Dodd", "1969")])

    def test_a_scholar_error_still_reaches_static_case_law(self):
        self.cap.return_value = CAP
        reader = self._open(fetcher=_Fetcher(error=True))
        self.assertEqual(reader.kw["primary_source_kind"], "case_law")

    def test_and_courtlistener_after_a_scholar_error_when_cap_has_nothing(self):
        reader = self._open(fetcher=_Fetcher(error=True))
        self.assertEqual(reader.kw["cl_text"], "The CourtListener text")

    def test_a_case_no_source_has_reports_the_failure(self):
        self.cl.return_value = ([], [], "", {})
        self.opener.other_text(dict(CLUSTER), "client", note="n")
        self.assertEqual(_Reader.built, [])
        self.assertIn("(n)", self.warned.call_args.args[1])
        self._open()
        self.assertEqual(_Reader.built, [])
        self.assertEqual(self.warned.call_count, 2)

    def test_static_case_law_answers_with_no_courtlistener_token(self):
        self.cap.return_value = CAP
        self.opener.other_text(dict(CLUSTER), None)
        self.assertEqual(_Reader.built[-1].kw["primary_source_kind"],
                         "case_law")

    # --- and the window it opens -------------------------------------
    def test_the_search_result_still_identifies_the_case(self):
        # The cluster id the PDF button and the background Scholar hunt both
        # need survives; CAP fills in only what the result left blank.
        self.cap.return_value = _Source(
            "case_law", "static.case.law",
            item={"caseName": "Drew Pearson v. Dodd", "court": "D.C. Cir."})
        reader = self._open()
        item = reader.kw["item"]
        self.assertEqual(item["cluster_id"], 99)
        self.assertEqual(item["caseName"], "Pearson v. Dodd")  # not overwritten
        self.assertEqual(item["court"], "D.C. Cir.")           # filled in

    def test_the_hunt_for_a_scholar_copy_carries_on_behind_it(self):
        self.cap.return_value = CAP
        reader = self._open()
        self.assertTrue(reader.searched)

    def test_with_no_scholar_at_all_there_is_no_hunt(self):
        self.cap.return_value = CAP
        self.opener.best_text(dict(CLUSTER), None, "client")
        self.assertFalse(_Reader.built[-1].searched)

    def test_the_status_line_names_the_source(self):
        self.cap.return_value = CAP
        self._open()
        self.app.say_status.assert_called_with(
            "Loaded static.case.law text — searching Google Scholar…")

    # --- and the scan the PDF button will find ------------------------
    def test_the_reporter_the_text_came_from_leads_the_citations(self):
        # The PDF resolver walks a case's citations in order and stops at the
        # first reporter static.case.law has a scan of.  A window showing the
        # F.2d text must therefore ask for the F.2d scan, not the parallel
        # reporter CourtListener happened to list first.
        self.cap.return_value = _Source(
            "case_law", "static.case.law",
            "https://static.case.law/f2d/410/cases/0701-01.json",
            item={"citation": ["410 F.2d 701"]})
        reader = self._open(citation=["93 S. Ct. 705", "410 F.2d 701"])
        self.assertEqual(reader.kw["item"]["citation"],
                         ["410 F.2d 701", "93 S. Ct. 705"])

    def test_a_reporter_the_result_never_listed_is_added_at_the_front(self):
        self.cap.return_value = _Source(
            "case_law", "static.case.law",
            "https://static.case.law/p2d/506/cases/0020-01.json",
            item={"citation": ["506 P.2d 20"]})
        reader = self._open(citation=["81 Wash. 2d 886"])
        self.assertEqual(reader.kw["item"]["citation"],
                         ["506 P.2d 20", "81 Wash. 2d 886"])

    def test_a_source_that_names_no_cap_file_leaves_the_order_alone(self):
        self.cap.return_value = _Source("case_law", "static.case.law", "",
                                item={"citation": ["410 F.2d 701"]})
        reader = self._open(citation=["93 S. Ct. 705", "410 F.2d 701"])
        self.assertEqual(reader.kw["item"]["citation"],
                         ["93 S. Ct. 705", "410 F.2d 701"])


class CitationListTests(unittest.TestCase):
    """A citation resolved out of a list or a brief takes the same order."""

    def _find(self, *, cap=None, scholar=None, **known):
        """Find 5 Johns. 37 at page 40, where these are to be had."""
        app = mock.Mock()
        app.post_root.side_effect = lambda fn, *args: fn(*args)
        _Reader.built.clear()
        with mock.patch("reader_window.ReaderWindow", _Reader), \
                mock.patch("source_texts.case_law_text_source",
                           return_value=cap), \
                mock.patch("case_text.assemble_case_parts", return_value=(
                    ["cl part"], [], "The CourtListener text", {})), \
                mock.patch("cited_text.cl_item_for_citation",
                           return_value=dict(CLUSTER)) as self.asked, \
                mock.patch("cited_text.scholar_named_hit",
                           return_value=None), \
                mock.patch("cited_text.take_page_mates", return_value=[]):
            self.assertTrue(CitedText(
                app, "Kilburn v. Woodworth", "5 Johns. 37", "40", scholar,
                "client", **known).open())
        return _Reader.built[-1]

    def test_static_case_law_comes_before_the_courtlistener_lookup(self):
        reader = self._find(cap=CAP)
        self.assertEqual(reader.kw["primary_source_kind"], "case_law")
        self.asked.assert_not_called()

    def test_a_pin_cite_still_jumps_in_the_case_law_text(self):
        self.assertEqual(self._find(cap=CAP).jumped, ("5 Johns. 37", "40"))

    def test_then_courtlistener_s_whose_pages_may_not_be_the_reporter_s(self):
        reader = self._find()
        self.assertEqual(reader.kw["cl_text"], "The CourtListener text")
        self.assertIsNone(reader.jumped)

    def test_scholar_comes_before_both(self):
        reader = self._find(cap=CAP, scholar=_Fetcher(
            result=("https://s.test/x", "<p>x</p>")))
        self.assertEqual(reader.html, "<p>x</p>")
        self.assertEqual(reader.jumped, ("5 Johns. 37", "40"))

    def test_scholar_s_page_that_would_not_load_is_asked_for_again(self):
        reader = self._find(cap=CAP, scholar=_Fetcher(failed="https://s/1"))
        self.assertEqual(reader.retried, ("5 Johns. 37", "https://s/1"))

    def test_a_pdf_viewer_s_text_opens_without_its_scan(self):
        self.assertFalse(
            self._find(prefetch_pdf=False).kw["prefetch_pdf"])


class FollowedCitationTests(unittest.TestCase):
    """And so does a citation followed out of the opinion text."""

    CASE = Cited("5 Johns. 37", "40", "Kilburn v. Woodworth")

    def _seek(self, *, report=None, scan="", client=None, **known):
        """Seek the case where only these are to be had; the CourtListener
        lookup is kept as ``self.asked``."""
        following = follower(client=client, at_once=True)
        self.asked = mock.Mock(return_value=None)
        with mock.patch.object(source_texts, "case_law_text_source",
                               return_value=report), \
                mock.patch.object(case_law_files, "case_law_pdf_for_cite",
                                  return_value=scan), \
                mock.patch.object(case_search, "cl_item_for_citation",
                                  self.asked), \
                mock.patch.object(link_follower, "open_case_law_pdf"
                                  ) as opened, \
                mock.patch.object(link_follower.threading, "Thread",
                                  _AtOnce):
            following.seek_elsewhere(self.CASE, **known)
        self.scan_opened = opened
        return following

    REPORT = SimpleNamespace(
        item={"caseName": "Kilburn v. Woodworth"}, text="text", parts=[],
        blocks=[], source_label="static.case.law", source_url="u",
        kind="caselaw")

    def test_static_case_law_is_asked_before_courtlistener(self):
        following = self._seek(report=self.REPORT, client=object())
        self.asked.assert_not_called()
        following._open_reader.assert_called_once()

    def test_without_a_token_the_case_law_scan_is_still_reachable(self):
        self._seek(scan="https://static.case.law/x.pdf")
        self.assertEqual(self.scan_opened.call_args.args[1:3],
                         ("https://static.case.law/x.pdf",
                          "5 Johns. 37 at 40"))

    def test_the_window_says_where_the_text_came_from(self):
        reader = self._seek(report=self.REPORT, retry=3)._open_reader
        known = reader.call_args.kwargs
        self.assertEqual(known["primary_source_kind"], "caselaw")
        self.assertEqual(known["primary_source_label"], "static.case.law")
        # … opened at its page, and Google Scholar asked again behind it.
        reader.return_value.jump_to_cite_page.assert_called_once_with(
            "5 Johns. 37", "40")
        reader.return_value.retry_scholar.assert_called_once_with(
            "5 Johns. 37", "", "Kilburn v. Woodworth", 3)


class _AtOnce:
    """A thread whose work is done when it is started."""

    def __init__(self, *, target, daemon=None):
        self.start = target


if __name__ == "__main__":
    unittest.main()
