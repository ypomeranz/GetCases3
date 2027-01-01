"""The main window (main_window), its menus and its Download PDF: the real
widgets, out of sight."""

import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import case_download
import main_menu
import main_window
from google_scholar import ScholarResult
from main_window import MainWindow

PAGE = {"count": 3, "results": [
    {"caseName": "<mark>Roe</mark> v. Wade", "court_id": "scotus",
     "dateFiled": "1973-01-22", "citation": ["<mark>410</mark> U.S. 113"],
     "status": "Published", "cluster_id": 1},
    {"caseName": "Allen v. Roe", "court_id": "ca2",
     "dateFiled": "1980-01-01", "citation": ["600 F.2d 1"],
     "status": "Published", "cluster_id": 2},
    {"caseName": "Roe v. Smith", "court_id": "scotus",
     "dateFiled": "1990-01-01", "citation": [], "cluster_id": 3}]}


class _NowThread:
    """threading.Thread, run where it is started."""

    def __init__(self, target=None, args=(), daemon=None):
        self._run = lambda: target(*args)

    def start(self):
        self._run()

    @staticmethod
    def is_alive():
        return False


class _Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - no display
            raise unittest.SkipTest(f"no display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.app = mock.Mock(root=self.root)
        self.app._status_var = tk.StringVar(self.root)
        self.app.say_status.side_effect = self.app._status_var.set
        self.app.post_root.side_effect = lambda fn, *args: fn(*args)
        self.app.scholar_fetcher.return_value.search_cases.return_value = []
        for what, new in (
                ("threading.Thread", _NowThread),
                ("main_window.courtlistener_search_pages",
                 mock.Mock(return_value=[(PAGE, True, True)])),
                ("main_window.main_view_scotus_order",
                 lambda item: item["cluster_id"] == 3),
                ("main_window.case_law_row_details",
                 lambda cite, title: {"name": "Palsgraf v. Long Island"}),
                ("main_window.messagebox", mock.Mock())):
            patcher = mock.patch(what, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def window(self):
        made = MainWindow(self.app)
        self.addCleanup(lambda: [w.destroy()
                                 for w in self.root.winfo_children()])
        return made

    def searched(self, query="roe"):
        win = self.window()
        win._query_var.set(query)
        win.search()
        return win

    @staticmethod
    def rows(tree):
        return [tree.item(row, "values") for row in tree.get_children()]

    def select(self, tree, row):
        tree.selection_set(row)
        self.root.update()


class SearchTests(_Case):
    def test_the_results_are_listed_with_minor_orders_apart(self):
        win = self.searched()
        self.assertEqual(self.rows(win._tree)[0], (
            "Roe v. Wade", "SCOTUS", "1973-01-22", "410 U.S. 113",
            "Published"))
        self.assertEqual([r[0] for r in self.rows(win._orders_tree)],
                         ["Roe v. Smith"])
        self.assertIn("Loaded all 3 results.", self.app._status_var.get())

    def test_what_is_asked_for(self):
        win = self.window()
        win._query_var.set(" roe ")
        win._date_from_var.set("1973-01-01")
        win._limit_var.set("All")
        win._courts_picked({"scotus", "ca2"})
        win.search()
        asked = main_window.courtlistener_search_pages.call_args
        self.assertEqual(asked.args[1], "roe")
        self.assertEqual(
            {k: asked.kwargs[k] for k in ("court", "date_filed_min",
                                          "date_filed_max", "max_results")},
            {"court": "ca2 scotus", "date_filed_min": "1973-01-01",
             "date_filed_max": None, "max_results": None})
        scholar = self.app.scholar_fetcher.return_value.search_cases
        self.assertEqual(scholar.call_args.kwargs["courts"],
                         {"scotus", "ca2"})

    def test_by_meaning_unless_it_is_a_case_s_name(self):
        for query, ticked, asked in (
                ("can a tenant's dog bite make a landlord liable", True,
                 True),
                ("can a tenant's dog bite make a landlord liable", False,
                 False),
                ("when does Terry v. Ohio allow a frisk", True, True),
                ("Terry v. Ohio", True, False), ("392 U.S. 1", True, False)):
            with self.subTest(query=query, ticked=ticked):
                win = self.window()
                win._query_var.set(query)
                win._by_meaning_var.set(ticked)
                win.search()
                self.assertIs(main_window.courtlistener_search_pages
                              .call_args.kwargs["semantic"], asked)

    def test_a_count_that_is_no_number_is_asked_about(self):
        for typed in ("0", "-3", "many", ""):
            with self.subTest(typed=typed):
                win = self.window()
                win._query_var.set("roe")
                win._limit_var.set(typed)
                main_window.messagebox.showwarning.reset_mock()
                win.search()
                main_window.messagebox.showwarning.assert_called_once()
        main_window.courtlistener_search_pages.assert_not_called()

    def test_without_a_token_only_scholar_is_searched(self):
        self.app._token_var.get.return_value = ""
        main_window.messagebox.askyesno.return_value = False
        win = self.searched()
        main_window.courtlistener_search_pages.assert_not_called()
        self.app.scholar_fetcher.return_value.search_cases \
            .assert_called_once()
        self.assertEqual(str(win._search_btn.cget("state")), "normal")

    def test_a_search_that_fails_can_be_made_again(self):
        main_window.courtlistener_search_pages.side_effect = OSError("down")
        win = self.searched()
        self.assertEqual(str(win._search_btn.cget("state")), "normal")
        main_window.messagebox.showerror.assert_called_once_with(
            "API Error", "Unexpected error: down")

    def test_an_earlier_search_s_results_are_not_listed(self):
        win = self.searched()
        late = main_window.Search(win._number - 1, "old", frozenset(), None,
                                  None, 20)
        win._page_came(late, PAGE, True, True)
        win._scholar_came(late, [ScholarResult("Old", "u")])
        win._search_failed(late, "late")
        self.assertEqual(len(self.rows(win._tree)), 2)
        self.assertEqual(self.rows(win._scholar_tree), [])
        main_window.messagebox.showerror.assert_not_called()

    def test_how_far_it_has_come(self):
        said = main_window._progress
        self.assertEqual(said(0, 0, 20, True, True), "No results found.")
        self.assertIn("Loaded 20 of 50 ", said(20, 90, 50, False, False))
        self.assertIn("Loaded requested 20 of 90 ",
                      said(20, 90, 20, True, False))
        self.assertIn("Loaded all 9 ", said(9, 9, 20, True, True))

    def test_a_heading_sorts_and_again_the_other_way(self):
        win = self.searched()
        for names in (["Allen v. Roe", "Roe v. Wade"],
                      ["Roe v. Wade", "Allen v. Roe"]):
            win._sort(win._tree, "case_name")
            self.assertEqual([r[0] for r in self.rows(win._tree)], names)
        self.assertEqual(win._tree.heading("case_name", "text"),
                         "Case Name  ▼")

    def test_the_courts_button_says_which(self):
        win = self.window()
        for courts, says in (({"scotus"}, "Courts: SCOTUS ▾"),
                             ({"scotus", "ca2"}, "Courts: 2 selected ▾"),
                             (main_window.all_court_ids(), "Courts: All ▾")):
            win._courts_picked(courts)
            self.assertEqual(win._courts_btn_var.get(), says)
        self.assertEqual(win._courts, set())


class ScholarColumnTests(_Case):
    def test_cases_scholar_has_only_the_citation_of(self):
        found = [
            ScholarResult("Palsgraf Case", "", "248 NY 339 - 1928 - Google "
                          "Scholar", cited_by=900),
            ScholarResult("Palsgraff v. Long Is. R.", "", "248 NY 339 - 1928",
                          cited_by=2),
            ScholarResult("Kinsman", "u", "388 F. 2d 821 - 2nd Cir., 1968")]
        self.app.scholar_fetcher.return_value.search_cases.return_value = found
        win = self.searched()
        listed = self.rows(win._scholar_tree)
        self.assertEqual([r[0] for r in listed],
                         ["Palsgraf v. Long Island", "Kinsman"])
        self.assertIn("static.case.law", listed[0][1])
        self.assertEqual(win._scholar_status_var.get(), "2 results")
        # Opened from static.case.law, by the name it gave.
        self.select(win._scholar_tree, "0")
        win.read()
        cite, facts, year = self.app.case_opener.case_law_citation \
            .call_args.args
        self.assertEqual((cite.replace(".", "").replace(" ", ""), year),
                         ("248NY339", "1928"))
        self.assertEqual(facts, {"name": "Palsgraf v. Long Island"})
        # The other by its own page.
        self.select(win._scholar_tree, "1")
        win.read()
        self.assertEqual(self.app.case_opener.scholar_page.call_args.args[0],
                         "u")


class SelectionTests(_Case):
    def test_one_row_in_all_and_what_can_be_done_with_it(self):
        self.app.scholar_fetcher.return_value.search_cases.return_value = [
            ScholarResult("Kinsman", "u", "388 F. 2d 821", snippet="A ship.")]
        win = self.searched()
        self.select(win._tree, "1")
        self.assertEqual(str(win._download_btn.cget("state")), "normal")
        win.read()
        opened = self.app.case_opener.courtlistener_result.call_args
        self.assertEqual(opened.args[0]["cluster_id"], 2)
        self.select(win._scholar_tree, "0")
        self.assertEqual(win._tree.selection(), ())
        self.assertEqual(str(win._download_btn.cget("state")), "disabled")
        self.assertEqual(win._preview_text.get("1.0", "end").strip(),
                         "A ship.")

    def test_a_case_from_the_orders_list_opens_too(self):
        win = self.searched()
        self.select(win._orders_tree, "2")
        win.read()
        self.assertEqual(self.app.case_opener.courtlistener_result
                         .call_args.args[0]["cluster_id"], 3)

    def test_with_nothing_selected(self):
        win = self.window()
        win.read()
        win.download()
        self.assertEqual(main_window.messagebox.showinfo.call_count, 2)
        self.app.case_opener.courtlistener_result.assert_not_called()


def paged(*markers) -> list:
    """An opinion's blocks, with these page markers in it."""
    from google_scholar import Block, Span
    return [Block("para", [Span("Words.")])] + [
        Block("para", [Span("More "), Span(marker, pagenum=True),
                       Span(" words.")]) for marker in markers]


class DownloadTests(_Case):
    ITEM = {"cluster_id": 1, "caseName": "Roe v. Wade"}

    def download(self, *, scan="", pdf=None, text="", blocks=(),
                 item=None):
        """Save a case that has these; returns the file's bytes, or None, and
        what the buttons were told."""
        busy = mock.Mock()
        self.app.find_scan.return_value = scan
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(case_download, "filedialog") as dialog, \
                mock.patch.object(case_download, "messagebox") as self.box, \
                mock.patch("pdf_fetch.fetch_pdf_bytes", return_value=pdf), \
                mock.patch("case_text.assemble_case_text",
                           return_value=text), \
                mock.patch("case_text.assemble_case_parts",
                           return_value=([], blocks, text, {})), \
                mock.patch("builtins.print"):
            self.box.askyesno.return_value = False
            dialog.asksaveasfilename.return_value = os.path.join(
                folder, "roe.pdf" if scan else "roe.txt")
            case_download.download(self.app, item or self.ITEM, busy)
            saved = {path.name: path.read_bytes()
                     for path in Path(folder).iterdir()}
        self.assertEqual(busy.call_args_list,
                         [mock.call(True), mock.call(False)])
        asked = dialog.asksaveasfilename.call_args
        self.offered = asked and asked.kwargs["initialfile"]
        return saved

    def test_its_scan(self):
        self.assertEqual(self.download(scan="u", pdf=(b"%PDF-1", "u")),
                         {"roe.pdf": b"%PDF-1"})

    def test_its_text_where_it_has_no_scan(self):
        self.assertEqual(self.download(text="Opinion"),
                         {"roe.txt": b"Opinion"})

    def test_it_is_named_by_the_report_it_is_of_or_follows(self):
        case = {"cluster_id": 1, "caseName": "Doe v. Roe", "court_id": "nj",
                "citation": ["105 N.J. 95", "519 A.2d 820"],
                "dateFiled": "1987-01-07"}
        static = "https://static.case.law/%s/case-pdfs/%s-01.pdf"
        for of, name in (
                ({"scan": static % ("nj/105", "0095")},
                 "105 N.J. 95 (1987).pdf"),
                ({"scan": static % ("a2d/519", "0820")},
                 "519 A.2d 820 (N.J. 1987).pdf"),
                ({"text": "Opinion", "blocks": paged("*97", "*98")},
                 "105 N.J. 95 (1987).txt"),
                ({"text": "Opinion", "blocks": paged("*822", "**97", "*823")},
                 "519 A.2d 820 (N.J. 1987).txt"),
                ({"text": "Opinion", "blocks": paged()},
                 "519 A.2d 820 (N.J. 1987).txt")):
            with self.subTest(name, **of):
                self.download(pdf=(b"%PDF-1", "u"), item=dict(case), **of)
                self.assertEqual(self.offered, f"Doe v. Roe, {name}")

    def test_neither(self):
        self.assertEqual(self.download(), {})
        self.assertIn("No downloadable PDF or text",
                      self.box.showerror.call_args.args[1])

    def test_a_scan_that_is_no_pdf(self):
        self.assertEqual(self.download(scan="u"), {})
        self.assertIn("isn't a PDF", self.box.showerror.call_args.args[1])


class MenuTests(_Case):
    def bar(self):
        with mock.patch.object(main_menu, "add_bookmarks_cascade"), \
                mock.patch.object(main_menu, "add_window_cascade"), \
                mock.patch.object(main_menu.browser_clicks, "turned_on",
                                  return_value=True), \
                mock.patch.object(main_menu.scholar_access,
                                  "searches_at_startup", return_value=False):
            bar = main_menu.add_main_menu(self.app)
        self.addCleanup(bar.destroy)
        return bar

    def menu(self, bar, label):
        return bar.nametowidget(bar.entrycget(label, "menu"))

    def test_its_menus(self):
        bar = self.bar()
        self.assertEqual(
            [bar.entrycget(i, "label") for i in range(bar.index("end") + 1)
             if bar.type(i) == "cascade"],
            ["History", "Settings", "Look Up", "Brief", "Database"])

    def test_a_setting_shows_how_it_stands_and_turns(self):
        settings = self.menu(self.bar(), "Settings")
        label = "Open Citations Clicked in Chrome Here"
        name = settings.entrycget(label, "variable")
        self.assertEqual(str(settings.getvar(str(name))), "1")
        settings.invoke(settings.index(label))
        self.app.browser_clicks.turn.assert_called_once_with(False)
        label = "Warm Up Google Scholar at Startup"
        with mock.patch.object(main_menu.scholar_access, "save_config"), \
                mock.patch.object(main_menu.scholar_access, "load_config",
                                  return_value={}):
            settings.invoke(settings.index(label))
        name = settings.entrycget(label, "variable")
        self.assertEqual(str(settings.getvar(str(name))), "1")

    def test_a_brief_is_opened(self):
        briefs = self.menu(self.bar(), "Brief")
        briefs.invoke(0)
        self.app.briefs.open.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
