"""The app's smaller parts: the saved opinions' database opened in the
background (opinion_store), its Google Scholar (scholar_access), what is got
ready before a lookup (warm_up), the briefs it opens (brief_files), the
packages it needs (dependencies), and a line typed into Spotlight
(typed_lookup)."""

import importlib.util
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import brief_files
import dependencies
import scholar_access
import warm_up
from opinion_store import OpinionStore
from typed_lookup import TypedLookup


class OpinionStoreTests(unittest.TestCase):
    def store(self, **kwargs):
        opened = mock.Mock()
        patches = (mock.patch("opinion_db.OpinionDB", **kwargs),
                   mock.patch("builtins.print"))
        self.made, _ = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        return OpinionStore(opened=opened), opened

    def test_opened_once_and_told_of(self):
        store, opened = self.store()
        store.open_soon()
        db = store.get()
        self.assertIs(db, self.made.return_value)
        self.assertIs(store.get(wait=False), db)
        self.made.assert_called_once_with()
        opened.assert_called_once_with(db)

    def test_a_lookup_goes_on_without_it(self):
        store, _opened = self.store()
        with mock.patch("opinion_store.threading.Thread"):
            self.assertIsNone(store.get(wait=False))

    def test_one_that_cannot_be_opened_is_done_without(self):
        store, opened = self.store(side_effect=OSError("locked"))
        self.assertIsNone(store.get())
        self.assertIsNone(store.get())
        self.made.assert_called_once_with()
        opened.assert_not_called()


class ScholarAccessTests(unittest.TestCase):
    def test_without_its_library_it_says_why_only_when_asked(self):
        scholar = scholar_access.ScholarAccess(mock.Mock())
        with mock.patch.object(scholar_access, "AVAILABLE", False), \
                mock.patch.object(scholar_access, "messagebox") as box:
            self.assertIsNone(scholar.fetcher())
            box.showerror.assert_not_called()
            self.assertIsNone(scholar.fetcher(explain=True))
            box.showerror.assert_called_once()

    def test_one_fetcher_given_the_database_when_it_is_read(self):
        opinions = mock.Mock()
        opinions.get.return_value = None
        scholar = scholar_access.ScholarAccess(opinions)
        with mock.patch.object(scholar_access, "GoogleScholarFetcher") as made:
            fetcher = scholar.fetcher()
            self.assertIs(scholar.fetcher(), fetcher)
        made.assert_called_once()
        scholar._numbers, db = mock.Mock(), mock.Mock()
        scholar.opinions_opened(db)
        fetcher.set_opinion_db.assert_called_once_with(db)
        scholar._numbers.learn_saved.assert_called_once_with(db.jsonl_path)

    def test_nothing_is_made_only_to_be_closed(self):
        scholar = scholar_access.ScholarAccess(mock.Mock())
        with mock.patch.object(scholar_access, "GoogleScholarFetcher") as made:
            scholar.new_request()
            scholar._numbers = mock.Mock()
            scholar.opinions_opened(mock.Mock())
            scholar.close()
        made.assert_not_called()


class WarmUpTests(unittest.TestCase):
    def test_connections_are_opened_once_a_minute(self):
        app = mock.Mock()
        ready = warm_up.WarmUp(app)
        with mock.patch.object(warm_up, "_in_background") as background, \
                mock.patch.object(warm_up, "_open_connection") as connect, \
                mock.patch.object(warm_up.web_session, "anon_session"), \
                mock.patch.object(warm_up, "in_parallel",
                                  lambda *all_: [do() for do in all_]):
            ready.for_lookup()
            ready.for_lookup()
            self.assertEqual(background.call_count, 2)  # and the names, once
            background.call_args_list[0].args[0]()
        app.scholar.warm.assert_called_once_with()
        urls = [call.args[1] for call in connect.call_args_list]
        self.assertEqual(urls.count(warm_up.API), warm_up.API_CONNECTIONS)
        self.assertEqual(urls[:len(warm_up.HOSTS)], list(warm_up.HOSTS))


class BriefFilesTests(unittest.TestCase):
    def setUp(self):
        self.briefs = brief_files.BriefFiles(mock.Mock())
        for name in ("messagebox", "brief_windows", "brief_cache_record",
                     "brief_reader"):
            patcher = mock.patch.object(brief_files, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_text_that_is_there_opens(self):
        self.brief_reader.extract_text.return_value = "See 410 U.S. 113."
        self.briefs.open_as_text(b"%PDF", "b.pdf")
        self.assertEqual(self.brief_windows.BriefTextWindow.call_args.args[2:],
                         ("b.pdf", "See 410 U.S. 113.", b"%PDF"))

    def test_a_scan_or_a_broken_file_says_why_not(self):
        self.brief_reader.extract_text.return_value = " \n"
        self.briefs.open_as_text(b"%PDF", "b.pdf")
        self.messagebox.showwarning.assert_called_once()
        self.brief_reader.extract_text.side_effect = ValueError("bad xref")
        self.briefs.open_as_text(b"%PDF", "b.pdf")
        self.assertIn("bad xref", self.messagebox.showerror.call_args.args[1])
        self.brief_windows.BriefTextWindow.assert_not_called()

    def test_the_recent_ones(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - no display
            self.skipTest(f"no display: {exc}")
        self.addCleanup(root.destroy)
        root.withdraw()
        menu = tk.Menu(root, tearoff=0)
        entry = {"name": "b.pdf", "last_opened": 0, "mode": "linked"}
        with mock.patch.object(brief_files, "brief_cache_entries",
                               side_effect=[[], [entry]]), \
                mock.patch.object(brief_files, "brief_cache_read",
                                  return_value=b"%PDF"):
            self.briefs.fill_recent(menu)
            self.assertEqual(menu.entrycget(0, "state"), "disabled")
            self.briefs.fill_recent(menu)
            self.assertEqual(menu.index("end"), 0)
            menu.invoke(0)
        self.assertEqual(self.brief_windows.LinkedPdfWindow.call_args.args[2:],
                         (b"%PDF", "b.pdf"))


class DependenciesTests(unittest.TestCase):
    def missing(self, *absent):
        with mock.patch.object(dependencies, "_has",
                               lambda module: module not in absent):
            return dependencies.missing()

    def test_what_is_missing_by_the_name_pip_has_for_it(self):
        self.assertEqual(self.missing(), [])
        self.assertEqual(self.missing("bs4", "PIL"),
                         ["beautifulsoup4", "Pillow"])

    def test_either_of_the_browser_s_will_do(self):
        self.assertEqual(self.missing("PySide6"), [])
        self.assertEqual(self.missing("PySide6", "selenium"), ["PySide6"])


class TypedLookupTests(unittest.TestCase):
    """What each kind of citation typed opens with."""

    OPENS = (
        ("88 Fed. Reg. 382", "citation_opener.open_statute_action"),
        ("116 Cong. Rec. 36481", "leghist_window.open_leghist"),
        ("8 S.E.C. 893, 915", "open_links.open_sec"),
        ("42 USC 1983(b)", "citation_opener.open_statute_action"),
        ("Fed. R. Civ. P. 56", "citation_opener.open_statute_action"),
        ("156 Eng. Rep. 145", "eng_rep_window.open_eng_rep"),
        ("9 Exch. 341", "eng_rep_window.open_eng_rep"),
        ("35 Fed. Rep. 665", None),
        ("Monroe v. Pape, 365 U.S. 167, 171", None),
    )

    def test_each_opens_its_own_way(self):
        openers = {opener for _text, opener in self.OPENS if opener}
        for text, opener in self.OPENS:
            app, before = mock.Mock(), mock.Mock()
            patches = {name: mock.patch(name) for name in openers}
            with self.subTest(text=text):
                made = {name: p.start() for name, p in patches.items()}
                try:
                    self.assertTrue(TypedLookup(app).open(text, before))
                finally:
                    for p in patches.values():
                        p.stop()
                before.assert_called_once_with()
                self.assertEqual([n for n, m in made.items() if m.called],
                                 [opener] if opener else [])
                self.assertEqual(app.open_cited_case_pdf.called,
                                 opener is None)

    def test_a_name_is_left_to_the_caller(self):
        app, before = mock.Mock(), mock.Mock()
        self.assertFalse(TypedLookup(app).open("Monroe v. Pape", before))
        before.assert_not_called()

    def test_the_federal_appendix_is_not_looked_for_as_a_scan(self):
        app = mock.Mock()
        with mock.patch("threading.Thread") as thread:
            self.assertTrue(TypedLookup(app).open("93 F. App'x 1"))
        app.open_cited_case_pdf.assert_not_called()
        thread.assert_called_once()


class PackagedBuildTests(unittest.TestCase):
    here = Path(__file__).parent

    def test_every_command_that_builds_it_uses_the_one_recipe(self):
        for name in ("README.md", "makedist.txt",
                     "updatedMacBinaryCommand.txt"):
            with self.subTest(name=name):
                self.assertIn("-m PyInstaller --noconfirm GetCases.spec",
                              (self.here / name).read_text(encoding="utf-8"))

    def recipe(self) -> dict:
        """GetCases.spec, gone through with nothing built."""
        text = (self.here / "GetCases.spec").read_text(encoding="utf-8")
        made = {name: mock.MagicMock(name=name) for name in
                ("Analysis", "PYZ", "Splash", "EXE", "BUNDLE")}
        with tempfile.TemporaryDirectory() as work:
            found = {**made, "SPECPATH": str(self.here), "workpath": work}
            exec(compile(text, "GetCases.spec", "exec"), found)
        return found

    def test_the_recipe_carries_all_the_program_reads(self):
        for package in ("PyInstaller", "PySide6", "selenium", "curl_cffi"):
            if importlib.util.find_spec(package) is None:
                self.skipTest(f"{package} is not installed")
        carried = {(Path(source).name, where) for source, where in
                   self.recipe()["Analysis"].call_args.kwargs["datas"]}
        indexes = [path.name for path in self.here.glob("*.tsv.gz")]
        self.assertIn("scotus_index.tsv.gz", indexes)
        for needed in (*((name, ".") for name in indexes),
                       ("firefox_handoff.js", "."),
                       ("build_info.json", "."), ("opinions.jsonl", "data"),
                       ("browser_extension", "browser_extension")):
            with self.subTest(needed=needed):
                self.assertIn(needed, carried)

    def test_no_package_is_left_out_without_a_word(self):
        """What the app offers to install where it is missing is asked for by
        the recipe and by requirements.txt too."""
        recipe = (self.here / "GetCases.spec").read_text(encoding="utf-8")
        listed = {line.strip().lower() for line in
                  (self.here / "requirements.txt").read_text(
                      encoding="utf-8").splitlines()}
        for module, package in {**dependencies.PACKAGES,
                                **dependencies.BROWSER}.items():
            with self.subTest(package=package):
                self.assertIn(f'"{module}": "{package}"', recipe)
                self.assertIn(package.lower(), listed)


if __name__ == "__main__":
    unittest.main()
