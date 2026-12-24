"""Opening a case out of a list of results (case_opener), and what stands in
for a page Google Scholar will not serve.  Which text is shown is
test_case_law_text_preference's."""

import unittest
from types import SimpleNamespace
from unittest import mock

import case_opener
from case_opener import CaseOpener
from google_scholar import ScholarResult

URL = "https://scholar.google.com/scholar_case?case=77"
ROE = {"cluster_id": 1, "citation": ["410 U.S. 113"],
       "caseName": "<mark>Roe</mark> v. Wade"}


class _NowThread:
    """threading.Thread, run where it is started."""

    def __init__(self, target=None, args=(), daemon=None):
        self._run = lambda: target(*args)

    def start(self):
        self._run()


class _Case(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock()
        self.app.post_root.side_effect = lambda fn, *args: fn(*args)
        self.app.reporter_open_case.return_value = False    # no scan
        self.fetcher = self.app.scholar_fetcher.return_value
        self.fetcher.last_fetch_absent.return_value = False
        self.opener = CaseOpener(self.app)
        self.reader = self._patch("reader_window.ReaderWindow")
        self.source = self._patch("source_texts.case_law_text_source",
                                  return_value=None)
        self.scan = self._patch("case_law_files.case_law_pdf_for_cite",
                                return_value=None)
        self.item = self._patch("case_opener.cl_item_for_citation",
                                return_value=None)
        self.sleep = self._patch("time.sleep")
        self._patch("threading.Thread", _NowThread)
        self._patch("builtins.print")

    def _patch(self, what, *new, **kwargs):
        patcher = mock.patch(what, *new, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def said(self):
        return [call.args[0] for call in self.app.say_status.call_args_list]


class ResultTests(_Case):
    def test_a_result_opens_on_its_scan(self):
        self.app.reporter_open_case.return_value = True
        busy = mock.Mock()
        with mock.patch.object(self.opener, "best_text") as text:
            self.opener.courtlistener_result(ROE, busy=busy)
        text.assert_not_called()
        # The main window's buttons, greyed here, stayed so: Search with them.
        busy.assert_not_called()

    def test_without_a_scan_the_buttons_are_grey_until_its_text_opens(self):
        busy = mock.Mock()
        for error in (None, OSError("down")):
            busy.reset_mock()
            with self.subTest(error=error), mock.patch.object(
                    self.opener, "best_text", side_effect=error):
                try:
                    self.opener.courtlistener_result(ROE, busy=busy)
                except OSError:
                    pass
                self.assertEqual(busy.call_args_list,
                                 [mock.call(True), mock.call(False)])

    def test_the_federal_appendix_opens_at_its_own_address(self):
        item = {"citation": ["93 F. App'x 1"], "caseName": "Doe v. Roe",
                "cluster_id": 3}
        with mock.patch("pdf_window.open_case_law_pdf") as opened:
            self.opener.courtlistener_result(item)
        self.fetcher.fetch_by_citation.assert_not_called()
        self.assertEqual(opened.call_args.args[2], "Doe v. Roe — 93 F. App'x 1")
        self.assertIn("/f-appx/93/", opened.call_args.args[1])

    def test_a_scholar_hit_is_raced_and_else_opens_its_own_page(self):
        self.fetcher.fetch_by_url.return_value = (URL, "<p>opinion</p>")
        hit = ScholarResult("Roe v. Wade", URL)
        self.opener.scholar_result(hit, "410 U.S. 113")()
        asked = self.app.reporter_open_case.call_args.kwargs
        self.assertEqual((asked["scholar_url"], asked["name"]),
                         (URL, "Roe v. Wade"))
        self.fetcher.fetch_by_url.assert_called_once_with(URL)
        self.assertEqual(self.reader.call_args.args[2:],
                         (URL, "<p>opinion</p>"))

    def test_a_case_known_by_its_citation_alone_that_will_not_open(self):
        self.opener.case_law_citation("248 N.Y. 339", {"name": "Palsgraf"})()
        self.assertEqual(self.said(), ["Could not open Palsgraf."])

    def test_a_saved_opinion_is_read_from_the_database(self):
        db = mock.Mock()
        db.get_by_scholar_id.return_value = {"html": "<p>saved</p>"}
        self.opener.saved_opinion(db, "77", "410 U.S. 113", ROE)
        self.assertEqual(self.reader.call_args.args[2:],
                         (URL, "<p>saved</p>"))
        db.get_by_scholar_id.side_effect = OSError("busy")
        self.opener.saved_opinion(db, "77", "410 U.S. 113", ROE)
        self.app.spotlight.notify.assert_called_once_with(
            "That saved opinion could not be read.")

    def test_a_reader_that_cannot_open_is_no_crash(self):
        self.reader.side_effect = case_opener.tk.TclError("closing")
        self.opener.show_scholar(URL, "<p>x</p>", None, None, "")
        self.opener.show_courtlistener(
            ROE, case_opener.OtherText([], [], "text"), search=True)


class ScholarBusyTests(_Case):
    """Google Scholar would not serve the page."""

    def setUp(self):
        super().setUp()
        self.fetcher.fetch_by_url.return_value = None

    def open(self, cite="410 U.S. 113"):
        self.opener.scholar_page(URL, cite, "Roe v. Wade")

    def test_static_case_law_s_text_opens_and_scholar_is_asked_again(self):
        self.source.return_value = SimpleNamespace(
            item={"caseName": "Roe v. Wade"}, text="t", parts=[], blocks=[],
            source_label="static.case.law", source_url="", kind="case_law")
        self.open()
        self.assertEqual(self.reader.call_args.kwargs["primary_source_kind"],
                         "case_law")
        self.reader.return_value.retry_scholar.assert_called_once_with(
            "410 U.S. 113", URL, attempts=case_opener.RETRIES)

    def test_then_courtlistener_s(self):
        self.item.return_value = ROE
        with mock.patch("case_text.assemble_case_parts",
                        return_value=(["p"], [], "text", {})):
            self.open()
        self.assertEqual(self.reader.call_args.kwargs["cl_text"], "text")
        self.reader.return_value.retry_scholar.assert_called_once()

    def test_a_page_scholar_does_not_have_is_not_asked_for_again(self):
        self.fetcher.last_fetch_absent.return_value = True
        self.item.return_value = ROE
        with mock.patch("case_text.assemble_case_parts",
                        return_value=(["p"], [], "text", {})):
            self.open()
        self.reader.return_value.retry_scholar.assert_called_once_with(
            "410 U.S. 113", URL, attempts=0)

    def test_then_the_scan_alone(self):
        self.scan.return_value = "scan.pdf"
        self.open()
        self.app.open_case_law_scan.assert_called_once_with(
            "scan.pdf", "410 U.S. 113", expected_name="Roe v. Wade")

    def test_nothing_anywhere_is_said(self):
        self.open()
        self.assertEqual(self.said()[-1],
                         "No CourtListener match for 410 U.S. 113.")

    def test_with_no_citation_scholar_is_asked_again_until_it_answers(self):
        self.fetcher.fetch_by_url.side_effect = [
            None, None, OSError("reset"), (URL, "<p>opinion</p>")]
        self.open(cite="")
        self.assertEqual(self.sleep.call_count, 3)
        self.assertEqual(self.reader.call_args.args[3], "<p>opinion</p>")

    def test_and_given_up_on(self):
        self.open(cite="")
        self.assertEqual(
            self.said(), ["Google Scholar busy — retrying…",
                          "Google Scholar still unavailable for this case."])
        self.reader.assert_not_called()

    def test_with_no_token_static_case_law_s_scan_is_looked_for(self):
        self.app._token_var.get.return_value = ""
        self.scan.return_value = "scan.pdf"
        self.open()
        self.app.open_case_law_scan.assert_called_once()
        self.item.assert_not_called()


if __name__ == "__main__":
    unittest.main()
