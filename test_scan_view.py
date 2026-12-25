"""Showing a case's scan, and saving and printing it."""

import unittest
from types import SimpleNamespace as NS
from unittest import mock

import output_fakes
import output_jobs
import print_dialog
import scan_view
from case_law_files import CaseLawPdfChoice
from case_scan import CaseScan
from citation_fakes import citation, copies
from pdf_pane import PdfPane
from scan_view import ScanView

URL = "https://court.test/opinion.pdf"
US_SCAN = ("https://tile.loc.gov/storage-services/service/ll/usrep/usrep590/"
           "usrep590083/usrep590083.pdf")
REDACTED = "https://static.case.law/f2d/754/case-pdfs/0898-01.pdf"
#: What CourtListener's search result calls it, and what the reports print.
DOCKET_ITEM = {"caseName": "Manuel v. City of Joliet, Illinois",
               "citation": ["137 S. Ct. 911"],
               "dateFiled": "2017-03-21", "court_id": "scotus"}
CAPTION = "Manuel v. City of Joliet"


class _Viewer:
    """The floating viewer."""

    opened: list = []

    def __init__(self, parent, data, url, title, **given):
        self.parent, self.url, self.given = parent, url, given
        self.data, self.titles = data, [title]
        self.surfaced, self.scrolled, self.readings = 0, [], []
        self.told = []
        self.tell = self.told.append
        self.open = True
        _Viewer.opened.append(self)

    def alive(self):
        return self.open

    def showing(self, url):
        return url == self.url

    def set_pdf(self, data, url, title, margin=None):
        self.data, self.url = data, url
        self.titles.append(title)

    def set_title(self, title):
        self.titles.append(title)

    def surface(self):
        self.surfaced += 1

    def scroll_to_page(self, page, y_pt):
        self.scrolled.append((page, y_pt))

    def apply_analysis(self, reading):
        self.readings.append(reading)


class _Case(unittest.TestCase):
    def setUp(self):
        _Viewer.opened = []
        self.app = mock.Mock(cited_pdf_windows=set())
        self.said, self.buttons, self.asked = [], [], []
        self.place = None
        self.left = []
        for name, value in (("FloatingPdfWindow", _Viewer),
                            ("pages_can_be_shown", lambda: True),
                            ("messagebox", mock.Mock()),
                            ("webbrowser", mock.Mock()),
                            ("open_citation_in_browser", mock.Mock())):
            patcher = mock.patch.object(scan_view, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.opened_on()

    def opened_on(self, item=None, name=CAPTION, **facts):
        self.item = DOCKET_ITEM if item is None else item
        self.citation = citation({"name": name, "cite": "137 S. Ct. 911",
                                  "year": "2017", "court": "", **facts})
        self.scan = CaseScan(
            self.app, self.item, self.citation, copies(),
            lambda fn, *args: fn(*args), printed_cite=lambda: "",
            changed=lambda: None, looked=lambda found: None)
        # What it would do on other threads.
        self.scan.look_after_all = lambda: self.asked.append("look")
        self.scan.fetch = lambda url, got, failed: self.asked.append(
            (url, got, failed))
        self.readings = NS(show=mock.Mock(), read=mock.Mock())
        win = mock.Mock()
        win.title.return_value = "The window"
        self.view = ScanView(
            self.app, win, NS(set=self.said.append), self.scan, self.item,
            self.citation, self.readings,
            NS(leave=self.left.append, left_at=lambda url: self.place),
            parent=lambda: "a window", say=self.said.append,
            busy=lambda: self.buttons.append("busy"),
            refresh=lambda: self.buttons.append("refresh"),
            build_text="build", bookmarks="reader")

    def show(self, url=URL, data=b"%PDF-1"):
        self.view.show(data, url)
        return _Viewer.opened[-1]


class AskingTests(_Case):
    def test_a_scan_that_is_here_opens_at_once(self):
        self.scan.start_from(b"%PDF-1", URL)
        self.view.view()
        self.assertEqual(_Viewer.opened[0].url, URL)
        self.assertEqual(self.left, [URL])

    def test_one_found_but_not_here_is_downloaded(self):
        self.scan.expect(URL)
        self.view.view()
        ((url, got, failed),) = self.asked
        self.assertEqual((url, self.buttons), (URL, ["busy"]))
        self.assertEqual(failed, self.view.failed)
        got(b"%PDF-1", URL)
        self.assertEqual(len(_Viewer.opened), 1)

    def test_one_being_looked_for_opens_when_it_comes(self):
        self.scan.looking = True
        self.view.view()
        self.assertEqual((self.asked, _Viewer.opened), ([], []))
        self.scan.start_from(b"%PDF-1", URL)
        self.view.looked(True)
        self.view.looked(True)
        self.assertEqual(_Viewer.opened[0].surfaced, 1)

    def test_one_not_looked_for_yet_is(self):
        self.view.view()
        self.assertEqual(self.asked, ["look"])
        self.view.looked(False)
        self.messagebox.showinfo.assert_called_once()
        self.assertEqual(self.buttons, ["busy", "refresh"])
        self.assertEqual(self.said[-1],
                         "PDF: No PDF is available for this opinion.")

    def test_a_scan_that_comes_unasked_is_read_but_not_shown(self):
        self.scan.start_from(b"%PDF-1", URL)
        self.view.looked(True)
        self.readings.show.assert_called_once_with(b"%PDF-1", URL)
        self.assertEqual(_Viewer.opened, [])

    def test_another_report_s_is_chosen(self):
        choice = CaseLawPdfChoice("754 F.2d 898", REDACTED)
        self.view.choose(choice)
        self.assertEqual(self.asked[0][0], REDACTED)
        self.scan.start_from(b"%PDF-1", REDACTED)
        self.view.choose(choice)
        self.assertEqual(_Viewer.opened[0].url, REDACTED)

    def test_a_download_that_fails_offers_the_browser(self):
        self.scan.expect(URL)
        self.view.failed("refused")
        self.webbrowser.open.assert_called_once_with(URL)

    def test_so_does_an_app_that_cannot_draw_pages(self):
        self.scan.expect(URL)
        with mock.patch.object(scan_view, "pages_can_be_shown",
                               lambda: False):
            self.view.view()
        self.webbrowser.open.assert_called_once_with(URL)
        self.assertEqual((self.asked, _Viewer.opened), ([], []))


class ViewerTests(_Case):
    def test_it_can_do_all_that_the_reader_can(self):
        viewer = self.show()
        given = viewer.given
        self.assertEqual(
            (given["on_save"], given["on_print"], given["on_cite"]),
            (self.view.save, self.view.print_pages, self.view.follow))
        self.assertEqual((given["on_build_text"], given["bookmarks"]),
                         ("build", "reader"))
        self.assertEqual(self.buttons, ["refresh"])
        self.assertEqual((self.scan.shown, self.scan.found),
                         ((b"%PDF-1", URL), True))

    def test_the_app_owns_it_so_it_outlives_the_reader(self):
        viewer = self.show()
        self.assertIs(viewer.parent, self.app.root)
        self.assertIn(viewer, self.app.cited_pdf_windows)
        viewer.given["on_close"](viewer)
        self.assertNotIn(viewer, self.app.cited_pdf_windows)

    def test_the_u_s_reports_get_more_room(self):
        self.assertIsNone(self.show().given["margin"])
        _Viewer.opened[0].open = False
        self.assertEqual(self.show(US_SCAN).given["margin"],
                         PdfPane._MARGIN * 3)

    def test_the_pages_open_where_the_text_was(self):
        self.assertEqual(self.show().scrolled, [])
        self.place = (4, 288.0)
        self.assertEqual(self.show().scrolled, [(4, 288.0)])

    def test_one_viewer_serves_for_all(self):
        self.show()
        viewer = self.show()
        self.assertEqual((viewer.surfaced, len(viewer.titles)), (2, 1))
        self.show(REDACTED, b"%PDF-2")
        self.assertEqual((viewer.url, viewer.data), (REDACTED, b"%PDF-2"))
        self.assertEqual(len(_Viewer.opened), 1)

    def test_until_it_is_closed(self):
        first = self.show()
        first.open = False
        self.assertIsNot(self.show(), first)
        first.given["on_close"](first)      # late word of the old one
        self.show()
        self.assertEqual(len(_Viewer.opened), 2)

    def test_it_is_given_the_reading_of_its_pages(self):
        viewer = self.show()
        data, url, then = self.readings.show.call_args.args
        self.assertEqual((data, url), (b"%PDF-1", URL))
        then("the reading")
        self.assertEqual(viewer.readings, ["the reading"])
        self.assertEqual(len(viewer.titles), 2)

    def test_pages_that_cannot_be_drawn_are_an_error(self):
        with mock.patch.object(scan_view, "FloatingPdfWindow",
                               side_effect=RuntimeError("no pypdfium2")):
            self.view.show(b"%PDF-1", URL)
        self.assertEqual(self.said, ["PDF: no pypdfium2"])


class ReporterWindowTests(_Case):
    """The window that opened on the text, for want of a scan."""

    def test_the_scan_goes_into_it(self):
        window = mock.Mock()
        self.scan.start_from(b"%PDF-1", URL)
        self.scan.page_meta = "sizes"
        self.view.show_in(window)
        (data, url, title), given = window.attach_scan.call_args
        self.assertEqual((data, url, title),
                         (b"%PDF-1", URL, self.view.title(URL)))
        self.assertEqual(given["page_meta"], "sizes")
        self.assertEqual(given["on_cite"], self.view.follow)
        self.readings.read.assert_called_once_with(
            b"%PDF-1", URL, window.apply_analysis)

    def test_or_word_that_there_is_none(self):
        window = mock.Mock()
        self.view.show_in(window)
        window.no_scan_to_find.assert_called_once_with()
        window.attach_scan.assert_not_called()

    def test_one_with_pages_already_keeps_them(self):
        window = mock.Mock()
        window.attach_scan.return_value = False
        self.scan.ready = b"%PDF-1", URL
        self.view.show_in(window)
        self.readings.read.assert_not_called()
        self.assertIsNone(self.scan.shown)


class NamingTests(_Case):
    """A search result carries the caption the court docketed the case under;
    the opinion carries the one the reports print."""

    def test_the_opinion_s_caption_names_the_window_and_the_file(self):
        viewer = self.show()
        self.assertTrue(viewer.titles[0].startswith(CAPTION + ","))
        self.assertTrue(self.view._file_name().startswith(CAPTION))
        self.assertIn("2017", viewer.titles[0])
        self.assertEqual(DOCKET_ITEM["caseName"],
                         "Manuel v. City of Joliet, Illinois")

    def test_one_with_no_caption_goes_by_the_result(self):
        self.opened_on(name="")
        self.assertIn("Joliet", self.view.title(URL))

    def test_one_with_no_result_goes_by_the_caption(self):
        self.opened_on({})
        self.assertTrue(self.view.title(URL).startswith(CAPTION + ","))

    def test_a_scan_is_named_by_the_report_it_is_of(self):
        self.opened_on(dict(DOCKET_ITEM, citation=["137 S. Ct. 911",
                                                   "580 U.S. 357"]))
        self.assertIn("580 U.S. 357", self.view.title(US_SCAN))
        self.assertIn("754 F.2d 898", self.view.title(REDACTED))
        self.show(REDACTED)
        self.assertIn("754 F.2d 898", self.view._file_name())

    def test_the_reader_s_own_citation_is_taken_as_written(self):
        viewer = self.show()
        automatic = viewer.titles[0]
        self.citation.edited = "Manuel v. Joliet, 580 U.S. 357"
        viewer.given["on_citation_edited"]()
        self.assertEqual(viewer.titles[-1], "Manuel v. Joliet, 580 U.S. 357")
        self.citation.edited = ""
        self.view.retitle()
        self.assertEqual(viewer.titles[-1], automatic)

    def test_there_may_be_no_window_to_rename(self):
        self.view.retitle()
        self.show().open = False
        self.view.retitle()
        self.assertEqual(len(_Viewer.opened[0].titles), 1)


class SavingTests(_Case):
    def setUp(self):
        super().setUp()
        for module, name, value in (
                (scan_view.pdf_printing, "write_output_pdf", mock.Mock()),
                (scan_view.print_citation, "case_law_print_citation",
                 mock.Mock(return_value="754 F.2d 898")),
                (output_jobs.filedialog, "asksaveasfilename",
                 mock.Mock(return_value="C:/out.pdf")),
                (output_jobs, "start", output_fakes.at_once),
                (output_jobs, "show_error", mock.Mock()),
                (print_dialog, "print_pdf_file", mock.Mock()),
                (output_jobs, "still_open", lambda parent: parent)):
            patcher = mock.patch.object(module, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_saving_and_printing_write_the_same_pages(self):
        self.show(REDACTED)
        pane = mock.Mock()
        self.view.save(pane)
        self.view.print_pages(pane)
        saved, printed = self.write_output_pdf.call_args_list
        self.assertEqual(saved.args, (
            "C:/out.pdf", b"%PDF-1", pane.shown_pages()))
        self.assertEqual(saved.args[1:], printed.args[1:])
        self.assertEqual(saved.kwargs, printed.kwargs)
        self.assertEqual(saved.kwargs, {
            "whiten": True, "header": "754 F.2d 898", "clean_borders": True})
        path = printed.args[0]
        self.print_pdf_file.assert_called_once_with(
            "a window", path, self.view._tell)

    def test_the_reader_is_told_how_it_goes_where_the_pages_are(self):
        self.show()
        self.view.save()
        said = ["Saving the PDF…", "Saved PDF to C:/out.pdf"]
        self.assertEqual(self.said[-2:], said)
        self.assertEqual(_Viewer.opened[0].told, said)

    def test_only_a_redacted_scan_is_whitened(self):
        self.show(US_SCAN)
        self.view.save()
        self.assertEqual(self.write_output_pdf.call_args.kwargs, {
            "whiten": False, "header": "", "clean_borders": False})
        self.case_law_print_citation.assert_not_called()

    def test_the_heading_says_which_report_was_chosen(self):
        self.scan.choices = [CaseLawPdfChoice("754 F.2d 898", REDACTED)]
        self.show(REDACTED)
        self.view.print_pages()
        self.assertEqual(
            self.case_law_print_citation.call_args.kwargs["cite_hint"],
            "754 F.2d 898")

    def test_the_heading_names_the_case_as_the_window_does(self):
        self.citation.edited = "My Case, 754 F.2d 898 (6th Cir. 1985)"
        self.show(REDACTED)
        self.view.save()
        known = self.case_law_print_citation.call_args.kwargs
        self.assertEqual(known["item"], self.view._named(REDACTED))
        self.assertEqual(known["edited"], self.citation.edited)

    def test_it_is_the_scan_on_show_that_is_saved(self):
        self.show()
        self.scan.fetch(REDACTED, None, None)
        self.scan.url = REDACTED        # another is on its way
        self.view.save()
        self.assertIs(self.write_output_pdf.call_args.kwargs["whiten"], False)

    def test_a_save_thought_better_of(self):
        self.show()
        self.asksaveasfilename.return_value = ""
        self.view.save()
        self.write_output_pdf.assert_not_called()

    def test_with_no_scan_there_is_nothing_to_save(self):
        self.view.save()
        self.view.print_pages()
        self.asksaveasfilename.assert_not_called()
        self.write_output_pdf.assert_not_called()

    def test_a_save_that_fails_says_so(self):
        self.show()
        self.write_output_pdf.side_effect = OSError("disk full")
        self.view.save()
        self.show_error.assert_called_once_with(
            "a window", "Download PDF", "disk full")


class CitationTests(_Case):
    """A citation clicked on a page of the scan."""

    def follow(self, action, *, opens=True):
        self.app.open_cited_case_pdf.return_value = opens
        self.view.follow(action, "the words")

    def test_a_case_opens_on_its_scan(self):
        self.follow(("cite", "410 U.S. 113@115"))
        args, given = self.app.open_cited_case_pdf.call_args
        self.assertEqual(args[:3], ("a window", ("cite", "410 U.S. 113@115"),
                                    "the words"))
        self.assertEqual((given["context_name"], given["context_year"]),
                         (CAPTION, "2017"))
        self.app.follow_citation.assert_not_called()
        given["fallback"]()     # …or its text, where there is no scan
        self.app.follow_citation.assert_called_once()

    def test_what_is_no_case_opens_as_it_would_from_the_text(self):
        self.follow(("statute", "42 U.S.C. 1983"), opens=False)
        self.app.follow_citation.assert_called_once_with(
            "a window", ("statute", "42 U.S.C. 1983"), self.said.append,
            "the words")

    def test_the_opinion_s_year_says_which_report_a_name_means(self):
        self.opened_on(year="1873")
        self.follow(("cite", "4 Washington, 380"))
        cited = self.app.open_cited_case_pdf.call_args.args[1][1]
        self.assertEqual(cited, scan_view.cite_for_era("4 Washington, 380",
                                                       "1873"))


if __name__ == "__main__":
    unittest.main()
