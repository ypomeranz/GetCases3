"""The brief checker's window, the real widgets out of sight, and what it is
given to read: a brief's text with its footnotes set apart."""

import gc
import os
import tempfile
import time
import tkinter as tk
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import brief_files
import brief_reader
import case_treatment
import quote_match
import treatment_search
from brief_check import Case, Record
from brief_check_window import BriefCheckWindow
from google_scholar import Block, OpinionPart, Span

_OPINION = ("The keeper of a gate must light it after dark, whatever the "
            "hour or the weather. " + "So the statute has it. " * 60)
BRIEF = (
    "ARGUMENT\nThe rule is old. “The keeper of a gate must light\nit after "
    "dark.” Plum v. Gatekeepers, 410 U.S. 100, 101 (1973). It has no\n"
    "exception: “whatever the day or the weather.” Id. at 101.\n")


class _Shelf:
    """A library with one case on it."""

    def __init__(self, _client, _fetcher, _stopped, say=None):
        pass

    def look_up(self, _cites):
        pass

    def case(self, cited):
        copy = quote_match.copy_of_parts(
            [OpinionPart("", "majority", [Block("para", [
                Span("*101", pagenum=True), Span(_OPINION),
                Span("*102", pagenum=True), Span(_OPINION[80:])])])],
            "a report", "410 U.S. 100")
        return Case(cited, lambda: Record(
            names=["Plum v. Gatekeepers"], years=["1973"], first=100,
            last=105, state="found"), [copy])


class WindowTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - no display
            raise unittest.SkipTest(f"no display: {exc}")
        cls.root.withdraw()
        # A window is cleared away between the tests, on this thread, and
        # not while a worker of the next one's happens to run.
        gc.disable()
        cls.addClassCleanup(gc.enable)

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        gc.collect()

    def setUp(self):
        self.posted = []
        self.app = mock.Mock(root=self.root)
        self.app._token_var.get.return_value = "token"
        self.app.post_root.side_effect = (
            lambda fn, *args: self.posted.append((fn, args)))
        self.errors = mock.Mock()
        for what, new in (
                ("brief_library.Library", _Shelf),
                ("brief_check_window.messagebox", self.errors),
                ("brief_check_window.install_window_menubar", mock.Mock()),
                ("brief_check_window.secondary_view_host", self._hidden)):
            patcher = mock.patch(what, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self._let_go)

    def _let_go(self):
        """Leave nothing of the windows for a worker thread to clear away:
        the application keeps what it was called with."""
        self.errors.reset_mock()    # still in the module's place
        self.app = None
        self.posted.clear()
        gc.collect()

    def _hidden(self, parent, _app):
        window = tk.Toplevel(parent)
        window.withdraw()
        self.addCleanup(window.destroy)
        return window

    def _finish(self, window):
        """Let the check run to its end."""
        until = time.monotonic() + 20
        while time.monotonic() < until:
            while self.posted:
                fn, args = self.posted.pop(0)
                fn(*args)
            if window._run.cget("text") != "Stop" \
                    or not window._run.winfo_manager():
                return window
            time.sleep(0.01)
        self.fail("the check did not end")

    def open(self, text=BRIEF, **more):
        read = text if callable(text) else lambda: text
        return self._finish(BriefCheckWindow(
            self.root, self.app, "brief.docx", read, **more))

    def _shown(self, window):
        return window._found.get("1.0", "end")

    def test_the_problems_are_shown_first_with_both_wordings(self):
        window = self.open()
        self.assertEqual(window._summary.get(),
                         "1 does not match, 1 quotation matches.")
        shown = self._shown(window)
        self.assertIn("Does not match", shown)
        self.assertIn("Plum v. Gatekeepers, 410 U.S. 100, at 101", shown)
        self.assertNotIn("The quotation matches", shown)
        marked = window._found.tag_ranges("wrong-words")
        self.assertEqual([window._found.get(a, b) for a, b in
                          zip(marked[::2], marked[1::2])], ["day", "hour"])

    def test_the_brief_is_marked_where_the_words_are(self):
        window = self.open()

        def marked(level):
            places = window._brief.tag_ranges(level)
            return [window._brief.get(a, b)
                    for a, b in zip(places[::2], places[1::2])]

        self.assertIn("whatever the day or the weather", marked("wrong")[0])
        # Not across the end of the line, whose color would fill the pane.
        self.assertEqual(len(marked("fine")), 2)
        self.assertNotIn("\n", "".join(marked("fine")))

    def test_choosing_a_passage_in_the_brief_finds_it_among_the_findings(self):
        window = self.open()
        fine = next(i for i, e in enumerate(window._entries)
                    if e.level == "fine")
        window._choose(fine, True)
        self.assertIn("The quotation matches on page 101",
                      self._shown(window))
        self.assertTrue(window._found.tag_ranges("chosen"))

    # -- the cases that were overruled ---------------------------------------

    def _look(self, window, answer=True, ended="", found=None):
        """Press the button, and say *answer* to the warning."""
        overruled = treatment_search.Found([treatment_search.Warned(
            {"caseName": "Quince v. Lime", "citation": ["500 U.S. 1"],
             "dateFiled": "1991-01-01", "court_id": "scotus"},
            case_treatment.Sign(case_treatment.OVERRULED),
            [("so ", False), ("Plum is overruled", True)])])

        def look(_client, cases, progress=None, **_options):
            for i, case in enumerate(cases, 1):
                if not ended:
                    case.found = found or overruled
                    progress(i, len(cases), case)
            return ended

        self.app.get_client.return_value.api_usage.return_value = {}
        with mock.patch("brief_later.messagebox") as box, \
                mock.patch("brief_treatment.look", side_effect=look) as asked:
            box.askokcancel.return_value = answer
            window._later._clicked()
            until = time.monotonic() + 10
            while time.monotonic() < until and not (
                    box.askokcancel.called and not window._later.running
                    and not self.posted):
                while self.posted:
                    fn, args = self.posted.pop(0)
                    fn(*args)
                time.sleep(0.01)
        return box, asked

    def test_overruled_cases_are_looked_for_after_a_warning(self):
        window = self.open()
        self.assertFalse(window._views[-1].winfo_manager())
        box, _asked = self._look(window)
        self.assertIn("can take a long time",
                      box.askokcancel.call_args.args[1])
        self.assertEqual(window._views[-1].cget("text"), "Overruled? (1)")
        shown = self._shown(window)
        self.assertIn("May no longer be good law", shown)
        self.assertIn("Quince v. Lime, 500 U.S. 1 (1991)", shown)
        self.assertIn("this is not a citator", shown)
        self.assertNotIn("Does not match", shown)
        # The check's own findings are where they were.
        window._show_view(0)
        self.assertIn("Does not match", self._shown(window))
        self.assertNotIn("May no longer", self._shown(window))

    def test_nothing_is_asked_if_the_reader_thinks_better_of_it(self):
        window = self.open()
        _box, asked = self._look(window, answer=False)
        self.assertFalse(asked.called)
        self.assertFalse(window._views[-1].winfo_manager())
        self.assertEqual(str(window._later._button.cget("state")), "normal")

    def test_a_limit_leaves_the_rest_for_later(self):
        window = self.open()
        self._look(window, ended="CourtListener limit reached; try in 40 "
                                 "minutes")
        self.assertIn("try in 40 minutes. What was found is kept",
                      window._status.get())
        self.assertEqual(window._later._button.cget("text"),
                         "Look for the Rest…")
        self._look(window)
        self.assertIn("May no longer be good law", self._shown(window))

    def test_what_was_found_is_kept_when_the_brief_is_checked_again(self):
        window = self.open(again=True)
        self._look(window)
        window._recheck()
        self.assertFalse(window._views[-1].winfo_manager())
        self._finish(window)
        self.app.get_client.return_value.api_usage.return_value = {}
        window._later._clicked()
        until = time.monotonic() + 10
        while time.monotonic() < until and not window._later.cases:
            while self.posted:
                fn, args = self.posted.pop(0)
                fn(*args)
            time.sleep(0.01)
        self.assertIn("May no longer be good law", self._shown(window))

    def test_without_an_account_it_says_what_is_needed(self):
        self.app._token_var.get.return_value = ""
        window = self.open()
        with mock.patch("brief_later.messagebox") as box:
            window._later._clicked()
        self.assertIn("CourtListener account", box.showinfo.call_args.args[1])

    def test_the_source_opens_at_the_page(self):
        window = self.open()
        with mock.patch("citation_opener.follow_citation") as follow:
            window._open(window._entries[0])
        self.assertEqual(follow.call_args.args[2], ("cite",
                                                    "410 U.S. 100@101"))

    def test_checked_again_it_is_read_again(self):
        texts = [BRIEF, BRIEF.replace("the day or", "the hour or")]
        window = self.open(lambda: texts.pop(0), again=True)
        self.assertEqual(str(window._run.cget("text")), "Check Again")
        window._recheck()
        self._finish(window)
        self.assertEqual(window._summary.get(), "2 quotations match.")

    def test_a_file_with_no_text(self):
        window = self.open("  \n")
        self.assertIn("No text was found",
                      self.errors.showerror.call_args.args[1])
        self.assertIn("could not be checked", window._summary.get())

    def test_the_report_is_saved(self):
        window = self.open()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "report.rtf")
            with mock.patch("brief_check_window.filedialog."
                            "asksaveasfilename", return_value=path) as ask:
                window._save_report()
            self.assertIn("brief - citation check",
                          ask.call_args.kwargs["initialfile"])
            self.assertIn("{\\b\\ul day}", Path(path).read_text("ascii"))

    def test_closing_stops_it(self):
        window = self.open()
        window._win.destroy()
        self.assertTrue(window._stop.is_set())
        window._if_open(window._stop, self.fail)

    def test_the_menu_checks_the_file_picked(self):
        briefs = brief_files.BriefFiles(self.app)
        with mock.patch("brief_files.filedialog.askopenfilename",
                        return_value="C:/drafts/brief.docx"), \
                mock.patch("brief_check_window.BriefCheckWindow") as made, \
                mock.patch("brief_reader.text_in_order") as read:
            briefs.check()
            _root, _app, name, text = made.call_args.args
            text()
        self.assertEqual(name, "brief.docx")
        read.assert_called_once_with("C:/drafts/brief.docx")

    def test_an_open_briefs_own_pages_are_read(self):
        briefs = brief_files.BriefFiles(self.app)
        with mock.patch("brief_check_window.BriefCheckWindow") as made, \
                mock.patch("brief_reader.text_in_order",
                           return_value="pages") as read:
            briefs.check_open(self.root, "a", "text", b"%PDF")
            self.assertEqual(made.call_args.args[3](), "pages")
            briefs.check_open(self.root, "a", "text")
            self.assertEqual(made.call_args.args[3](), "text")
        read.assert_called_once_with(b"%PDF")


class FootnoteTests(unittest.TestCase):

    def test_a_pages_smaller_type_is_its_footnotes(self):
        lines, at = [], 0
        for line in ("The court erred when it\n", "held as it did.4 And\n",
                     "again on the merits, as\n", "we show in Part II.\n",
                     "4 The court cited no case,\n", "and none is known.\n"):
            lines.append((at, line))
            at += len(line)
        start = brief_reader._notes_start(lines, [14, 14, 14, 14, 11, 11])
        self.assertEqual(start, lines[4][0])
        # A block quotation in smaller type that ends the page is no note.
        lines[4] = (lines[4][0], "The keeper of a gate must\n")
        self.assertIsNone(
            brief_reader._notes_start(lines, [14, 14, 14, 14, 11, 11]))

    def test_the_footnotes_of_a_pdf_come_after_it(self):
        with mock.patch("brief_reader._pdf_pages", return_value=[
                "The court erred when it\n" + brief_reader._NOTES_BELOW
                + "4 It cited no case.\n", "held as it did.\n"]):
            text = brief_reader.text_in_order(b"%PDF")
        self.assertIn("when it\nheld as it did", text)
        self.assertLess(text.index(brief_reader.NOTES_HEADING),
                        text.index("It cited no case."))

    def test_the_footnotes_of_a_word_brief_are_read(self):
        space = ('xmlns:w="http://schemas.openxmlformats.org/'
                 'wordprocessingml/2006/main"')
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "brief.docx")
            with zipfile.ZipFile(path, "w") as made:
                made.writestr("word/document.xml", (
                    f"<w:document {space}><w:body><w:p><w:r><w:t>The court "
                    "erred.</w:t></w:r></w:p></w:body></w:document>"))
                made.writestr("word/footnotes.xml", (
                    f'<w:footnotes {space}><w:footnote w:id="2"><w:p><w:r>'
                    "<w:t>See Plum, 410 U.S. at 101.</w:t></w:r></w:p>"
                    "</w:footnote></w:footnotes>"))
            text = brief_reader.text_in_order(path)
        self.assertIn("The court erred.", text)
        self.assertIn("See Plum, 410 U.S. at 101.", text)


if __name__ == "__main__":
    unittest.main()
