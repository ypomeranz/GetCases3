"""The Look Up and Database menus' dialogs, on real widgets never shown."""

import os
import tkinter as tk
import unittest
from tkinter import ttk
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")

import citation_opener
import eng_rep
import lookup_dialogs
import stored_opinions
import widgets
from key_fakes import press

BUTTONS = (ttk.Button, *((widgets.ctk.CTkButton,)
                         if widgets.CTK_AVAILABLE else ()))


def _root():
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    root.withdraw()
    return root


class Now:
    """A thread whose work is done by the time it has started."""

    def __init__(self, target, args=(), daemon=None):
        self.start = lambda: target(*args)


class _App:
    def __init__(self, root):
        self.root = root
        self._status_var = mock.Mock()
        self._token_var = SimpleNamespace(get=lambda: "token")
        self.get_client = lambda: "client"
        self.scholar_fetcher = lambda: "fetcher"
        self.open_cited_text = mock.Mock(return_value=True)
        self.tell_not_found = mock.Mock()

    def post_root(self, fn, *args):
        fn(*args)


class DialogTests(unittest.TestCase):
    def setUp(self):
        self.root = _root()
        if self.root is None:
            self.skipTest("no display")
        self.addCleanup(self.root.destroy)
        self.app = _App(self.root)
        for module in (lookup_dialogs, stored_opinions):
            patcher = mock.patch.object(module.threading, "Thread", Now)
            patcher.start()
            self.addCleanup(patcher.stop)

    def widgets(self, kind, widget=None):
        for child in (widget or self.root).winfo_children():
            if isinstance(child, kind):
                yield child
            yield from self.widgets(kind, child)

    def look_up(self, typed):
        """Type a line in the dialog open, and press Return."""
        entry = next(self.widgets(tk.Entry))
        entry.delete(0, "end")
        entry.insert(0, typed)
        press(entry, "Return")

    def said(self):
        return [str(label.getvar(str(label.cget("textvariable"))))
                for label in self.widgets(ttk.Label)
                if str(label.cget("textvariable"))][-1]


class QuickLookupTests(DialogTests):
    def setUp(self):
        super().setUp()
        lookup_dialogs.quick_lookup(self.app)

    def test_a_case_opens_at_its_pin(self):
        self.look_up("Monroe v. Pape, 365 U.S. 167, 171 (1961)")
        self.app.open_cited_text.assert_called_once_with(
            "Monroe v. Pape", "365 U.S. 167", "171", "fetcher", "client",
            year="1961")
        self.assertEqual(self.said(), "Opened 365 U.S. 167.")
        self.assertEqual(
            str(next(self.widgets(BUTTONS)).cget("state")), "normal")

    def test_one_not_found_is_told_over_the_dialog(self):
        self.app.open_cited_text.return_value = False
        self.look_up("145 S. Ct. 9999")
        self.assertEqual(self.said(), "Not found: 145 S. Ct. 9999")
        message, over = self.app.tell_not_found.call_args.args
        self.assertEqual(message, "No case found for 145 S. Ct. 9999.")
        self.assertIs(over, next(self.widgets(tk.Toplevel)))

    def test_a_statute_is_read_as_one(self):
        with mock.patch.object(citation_opener, "open_statute_action") as opened:
            self.look_up("42 USC 1983(b)")
        self.assertEqual(opened.call_args.args[1][0], "usc")
        self.app.open_cited_text.assert_not_called()
        opened.call_args.kwargs["on_missing"]("No such provision.")
        self.app.tell_not_found.assert_called_once_with(
            "No such provision.", next(self.widgets(tk.Toplevel)))

    def test_words_that_are_neither_are_said_to_be(self):
        self.look_up("hello")
        self.assertIn("Couldn't read that", self.said())

    def test_with_nowhere_to_ask_it_says_so(self):
        self.app.scholar_fetcher = lambda: None
        self.app._token_var = SimpleNamespace(get=lambda: " ")
        self.look_up("365 U.S. 167")
        self.assertIn("Neither Google Scholar nor", self.said())

    def test_closed_while_it_looks_it_ends_quietly(self):
        def closes(*_args, **_known):
            next(self.widgets(tk.Toplevel)).destroy()
            return False
        self.app.open_cited_text.side_effect = closes
        self.look_up("365 U.S. 167")
        self.app.tell_not_found.assert_not_called()


class CitationListTests(DialogTests):
    def test_each_line_is_opened_and_those_not_found_listed(self):
        self.app.open_cited_text.side_effect = [True, False, True]
        lookup_dialogs.open_citation_list(self.app)
        typed, missed = self.widgets(tk.Text)
        typed.insert("1.0", "Roe v. Wade, 410 U.S. 113 (1973)\nnonsense\n\n"
                            "1 U.S. 999\n")
        button = next(self.widgets(BUTTONS))
        button.invoke()
        self.assertEqual(self.said(), "Opened 1 of 3; 2 not found:")
        self.assertEqual(missed.get("1.0", "end-1c").splitlines(), [
            "nonsense   (no citation recognized)", "1 U.S. 999"])
        self.assertEqual(missed.winfo_manager(), "pack")
        typed.delete("1.0", "end")
        typed.insert("1.0", "410 U.S. 113")
        button.invoke()
        self.assertEqual(self.said(), "Opened all 1 citation(s).")
        self.assertEqual(missed.winfo_manager(), "")


class EnglishReportsTests(unittest.TestCase):
    def test_what_is_said_of_a_search(self):
        with mock.patch.object(lookup_dialogs, "eng_rep_name_search") as named, \
                mock.patch.object(eng_rep, "is_available", return_value=True):
            for count, said in ((0, "No matching English Reports case."),
                                (1, "1 match."), (7, "7 matches."),
                                (250, "Showing the best 250 matches — add a "
                                      "word to narrow.")):
                named.return_value = [object()] * count
                self.assertEqual(lookup_dialogs.find_eng_rep("Hadley")[1], said)
        with mock.patch.object(eng_rep, "lookup", return_value=[]) as at:
            self.assertEqual(
                lookup_dialogs.find_eng_rep("156 Eng. Rep. 9999")[1],
                "156 Eng. Rep. 9999 isn't in the index.")
        at.assert_called_once_with(156, 9999)


class StoredOpinionTests(DialogTests):
    ROE = {"scholar_id": "1", "name": "Roe v. Wade", "cite": "410 U.S. 113",
           "court": "scotus", "year": "1973"}

    def setUp(self):
        super().setUp()
        self.db = mock.Mock()
        self.db.count.return_value = 2
        self.db.get_by_scholar_id.return_value = {
            "url": "u", "html": "<p>old</p>"}
        self.app.opinions = SimpleNamespace(get=lambda: self.db)
        self.fetcher = mock.Mock()
        self.app.scholar_fetcher = lambda: self.fetcher
        self.app.case_opener = mock.Mock()

    def found(self):
        window = stored_opinions.FoundOpinions(self.app, [dict(self.ROE)])
        return window, next(self.widgets(ttk.Treeview))

    def test_a_search_lists_what_it_found(self):
        stored_opinions.find(self.app)
        self.db.find.return_value = []
        self.look_up("nothing")
        self.assertIn("No opinion in the database for 'nothing'", self.said())
        self.db.find.return_value = [self.ROE]
        self.look_up("roe")
        tree = next(self.widgets(ttk.Treeview))
        self.assertEqual(tree.item("0", "values"),
                         ("Roe v. Wade", "410 U.S. 113", "scotus", "1973"))

    def test_one_opened_is_scholar_s_newest(self):
        window, _tree = self.found()
        self.fetcher.current.return_value = ("u", "<p>new</p>")
        window._open()
        self.app.case_opener.show_scholar.assert_called_once_with(
            "u", "<p>new</p>", None, None,
            "from Google Scholar (newer than the database's)", True)

    def test_or_the_stored_copy_where_scholar_fails(self):
        self.fetcher.current.side_effect = RuntimeError("offline")
        stored_opinions.open_stored(self.app, "1")
        self.assertEqual(self.app.case_opener.show_scholar.call_args.args,
                         ("u", "<p>old</p>", None, None, "from database",
                          True))

    def test_one_deleted_leaves_the_cache_too(self):
        window, _tree = self.found()
        self.db.delete.return_value = True
        with mock.patch.object(stored_opinions.messagebox, "askyesno",
                               return_value=True):
            window._delete()
        self.fetcher.purge_cached_opinion.assert_called_once_with("u")
        self.assertFalse(window._win.winfo_exists())    # none is left

    def test_one_that_would_not_go_stays_listed(self):
        window, tree = self.found()
        self.db.delete.side_effect = OSError("in use")
        with mock.patch.object(stored_opinions.messagebox, "askyesno",
                               return_value=True):
            window._delete()
        self.assertEqual(window._said.get(), "Delete failed: in use")
        self.assertEqual(tree.get_children(), ("0",))

    def test_one_fetched_again_shows_what_it_has_become(self):
        window, tree = self.found()
        self.fetcher.refetch_by_url.return_value = ("u", "<p>longer</p>")
        self.db.update_opinion.return_value = {
            "scholar_id": "1", "name": "Roe v. Wade",
            "cites": ["410 U.S. 113", "93 S. Ct. 705"], "court": "scotus",
            "year": "1973"}
        window._refresh()
        self.assertIn("(+3 characters)", window._said.get())
        self.assertEqual(tree.item("0", "values")[1], "410 U.S. 113")

    def test_or_keeps_the_copy_it_has(self):
        window, _tree = self.found()
        self.fetcher.refetch_by_url.return_value = None
        window._refresh()
        self.assertIn("kept the stored copy", window._said.get())
        self.db.update_opinion.assert_not_called()

    def test_a_merge_that_fails_is_told(self):
        self.db.jsonl_path = "a.jsonl"
        self.db.merge_from.side_effect = OSError("no such file")
        with mock.patch.object(stored_opinions.filedialog, "askopenfilename",
                               return_value="b.jsonl"), \
                mock.patch.object(stored_opinions, "messagebox") as box:
            stored_opinions.merge(self.app)
        box.showerror.assert_called_once_with("Merge Failed", "no such file")


if __name__ == "__main__":
    unittest.main()
