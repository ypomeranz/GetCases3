"""The side panel beside an opinion: its selector and text size, the views
looked up once and kept, the outline, and what the reader puts on offer."""

import os
import pathlib
import tempfile
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")

from citation_fakes import citation, copies
from PIL import Image

import justice_faces
import reader_window
import outline_view
import oyez
import side_panel
from court_hints import SCOTUS_COURT_ID
from panel_fakes import FakePanel, Now, app_with_token, window_around
from panel_lines import oyez_lines
from panel_views import CaseDetailsView, LookedUpView, OpenCase
import scotus_docket
from scotus_docket import COVER_COLORS
from side_panel import SidePanel


class TkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("no display")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()


def click(text, words):
    """Click the link in *text* that begins with *words*."""
    at = text.search(words, "1.0")
    target = next(t for t in text.tag_names(at) if t.startswith("target"))
    script = text.tk.call(text, "tag", "bind", target, "<Button-1>")
    command = script.split("[", 1)[1].split()[0]
    text.tk.call(command, *["0"] * len(text._subst_format))


class PanelTests(TkTest):
    def setUp(self):
        self.status = Mock()
        self.refreshed = Mock()
        self.panel = SidePanel(self.root, 300, self.status, self.refreshed)
        self.addCleanup(self.panel.frame.destroy)

    def view(self, name, **more):
        return SimpleNamespace(
            show=lambda: self.panel.show(name, [("", name + " text")]),
            **more)

    def choose(self, name):
        self.panel._selector.set(name)
        self.panel._selector.event_generate("<<ComboboxSelected>>")

    def test_it_opens_on_the_first_view_offered(self):
        first, second = self.view("One"), self.view("Two")
        self.panel.offer({"One": first, "Two": second})
        self.assertIs(self.panel.view, first)
        self.panel.refresh()
        self.assertEqual(self.panel._title.get(), "One")
        self.refreshed.assert_called_once_with()

    def test_choosing_another_shows_it(self):
        self.panel.offer({"One": self.view("One"), "Two": self.view("Two")})
        self.root.update_idletasks()
        with patch.object(self.panel, "refresh") as refresh:
            self.panel._selector.set("Two")
        refresh.assert_not_called()
        self.panel.refresh()
        self.assertEqual(self.panel.text.get("1.0", "end").strip(),
                         "Two text")

    def test_a_view_offered_later_leaves_the_choice_alone(self):
        one, two = self.view("One"), self.view("Two")
        self.panel.offer({"One": one, "Two": two})
        self.panel._selector.set("Two")
        self.panel.offer({"One": one, "Docket": self.view("Docket"),
                          "Two": two})
        self.assertIs(self.panel.view, two)
        self.assertEqual(self.panel._selector.cget("values"),
                         ("One", "Docket", "Two"))

    def test_one_view_needs_no_selector(self):
        self.panel.offer({"One": self.view("One")})
        self.assertFalse(self.panel._selector_row.winfo_manager())
        self.panel.offer({"One": self.view("One"), "Two": self.view("Two")})
        self.assertTrue(self.panel._selector_row.winfo_manager())

    def test_a_view_s_controls_stand_only_while_it_is_up(self):
        bar = tk.Frame(self.panel.frame)
        self.panel.offer({"One": self.view("One"),
                          "Two": self.view("Two", controls=lambda _p: bar)})
        self.panel._selector.set("Two")
        self.panel.refresh()
        self.assertTrue(bar.winfo_manager())
        self.panel._selector.set("One")
        self.panel.refresh()
        self.assertFalse(bar.winfo_manager())

    def test_its_width_is_fixed_and_its_text_wraps(self):
        # A long docket filing's name must wrap in the panel rather than its
        # requested width enlarging it.
        self.assertFalse(self.panel.frame.pack_propagate())
        self.assertEqual(int(self.panel.frame.cget("width")), 300)
        self.assertEqual(int(self.panel.text.cget("width")), 1)
        self.assertEqual(self.panel.text.cget("wrap"), "word")

    def test_a_link_is_a_page_to_open_or_something_to_call(self):
        called = Mock()
        self.panel.show("T", [("lbl", "plain"), ("h", "a page", "https://x"),
                              ("h", "a thing", called)])
        with patch("side_panel.webbrowser.open") as browser:
            click(self.panel.text, "a page")
            click(self.panel.text, "a thing")
        browser.assert_called_once_with("https://x")
        self.status.assert_called_once_with("Opened in your browser.")
        called.assert_called_once_with()

    def test_each_filling_starts_afresh(self):
        self.panel.write([("", "old", "https://old"), ("", "b", "https://b")])
        self.panel.write([("", "new", "https://new")])
        self.assertEqual([t for t in self.panel.text.tag_names()
                          if t.startswith("target")], ["target0"])
        self.assertEqual(self.panel.text.cget("state"), "disabled")

    def test_the_briefs_are_shaded_by_their_covers(self):
        for cover, color in COVER_COLORS.items():
            self.assertEqual(str(self.panel.text.tag_cget(
                f"docket_{cover}", "background")), color)

    def test_the_text_size_is_kept_within_bounds(self):
        saved = {}
        with patch.object(side_panel, "_zoom", 0), \
                patch.object(side_panel, "load_config", lambda: dict(saved)), \
                patch.object(side_panel, "save_config", saved.update):
            size = self.panel._fonts["body"].cget("size")
            self.panel.zoom(+1)
            self.assertEqual(self.panel._fonts["body"].cget("size"), size + 1)
            self.assertEqual(saved, {"details_font_delta": 1})
            for _ in range(40):
                self.panel.zoom(-1)
            self.assertEqual(saved, {"details_font_delta": -4})


class LookedUpViewTests(unittest.TestCase):
    def setUp(self):
        self.answers = []
        test = self

        class View(LookedUpView):
            TITLE = "A Title"

            def prepare(self):
                def look_up():
                    answer = test.answers.pop(0)
                    if isinstance(answer, Exception):
                        raise answer
                    return "Found", [("", answer)]
                return look_up

        self.panel = FakePanel()
        self.view = self.panel.view = View(self.panel, window_around())
        patcher = patch("panel_views.threading.Thread", Now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_is_looked_up_once(self):
        self.answers = ["one"]
        self.view.show()
        self.view.show()
        self.assertEqual(self.panel.shown, [
            ("A Title", [("lbl", "Loading…")]), ("Found", [("", "one")]),
            ("Found", [("", "one")])])

    def test_one_that_fails_is_looked_up_again(self):
        self.answers = [OSError("offline"), "one"]
        self.view.show()
        self.assertEqual(self.panel.lines,
                         [("lbl", "Could not load this: offline")])
        self.view.show()
        self.assertEqual(self.panel.lines, [("", "one")])

    def test_the_answer_waits_when_another_view_is_up(self):
        self.answers = ["one"]
        self.panel.view = "another"
        self.view.show()
        self.assertEqual(self.panel.lines, [("lbl", "Loading…")])
        self.panel.view = self.view
        self.view.show()
        self.assertEqual(self.panel.lines, [("", "one")])

    def test_one_under_way_is_not_started_again(self):
        started = Mock()
        with patch("panel_views.threading.Thread", started):
            self.view.show()
            self.view.show()
        started.assert_called_once()


class JusticeFacesTests(TkTest):
    """The Justices of a vote, by their pictures."""

    KAGAN = oyez.Justice("Elena Kagan", "majority", "majority",
                         oyez.API_HOST + "/kagan.png")
    ALITO = oyez.Justice("Samuel A. Alito, Jr.", "minority",
                         "coauthored dissent")

    def setUp(self):
        self.panel = SidePanel(self.root, 300, Mock())
        self.addCleanup(self.panel.frame.destroy)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.picture = os.path.join(folder.name, "kagan.png")
        Image.new("RGBA", (300, 200), "red").save(self.picture)

    def write(self):
        self.panel.write([
            ("h", "Majority (1)"),
            ("faces", "Kagan (opinion)", [self.KAGAN], "majority"),
            ("h", "Dissent (1)"),
            ("faces", "Alito (coauthored dissent)", [self.ALITO],
             "dissent")])

    def words(self):
        return [[w.cget("text") for w in self.root.nametowidget(face)
                 .winfo_children()[1:]]
                for face in self.panel.text.window_names()]

    def test_each_is_named_with_what_was_written(self):
        self.write()
        self.assertCountEqual(self.words(),
                              [["Kagan", "opinion"], ["Alito", "dissent"]])

    def test_the_pictures_come_in_the_letters_place(self):
        with patch("justice_faces.oyez.portrait_file",
                   return_value=self.picture) as fetched, \
                patch("justice_faces.face_image",
                      wraps=justice_faces.face_image) as drawn:
            self.write()
            until = time.monotonic() + 5
            while (drawn.call_count < 3 and time.monotonic() < until):
                self.root.update()
                time.sleep(.01)
        # Alito's record has no picture to ask for.
        fetched.assert_called_once_with(self.KAGAN.portrait)
        self.assertEqual([call.args[:2] for call in drawn.call_args_list],
                         [("", "K"), ("", "A"), (self.picture, "K")])

    def test_another_view_takes_them_away(self):
        self.write()
        self.panel.write([("", "Something else")])
        self.assertEqual(self.panel.text.window_names(), ())
        self.assertFalse(self.panel._faces._photos)

    def test_without_pillow_they_are_listed(self):
        with patch.dict("sys.modules", {"PIL.ImageTk": None}):
            self.write()
        self.assertIn("Kagan (opinion)", self.panel.text.get("1.0", "end"))


class OyezLinesTests(unittest.TestCase):
    def test_the_vote_is_above_the_summary(self):
        case = oyez.OyezCase(
            "A v. B", "576 U.S. 644 (2015)", "2014", "14-556", "https://o/1",
            description="Held.", conclusion="Yes.",
            decisions=[oyez.Decision(majority_count=1, minority_count=0,
                                     justices=[JusticeFacesTests.KAGAN])],
            oral_arguments=[oyez.OralArgument("Argued", "https://o/1")])
        self.assertEqual(
            [line[1] for line in oyez_lines(case) if line[0] == "h"],
            ["Decision: 1–0", "Majority (1)", "What it's about", "Answer",
             "Oral argument"])


class CaseDetailsTests(unittest.TestCase):
    def show(self, case, app):
        panel = FakePanel()
        view = panel.view = CaseDetailsView(panel,
                                            window_around(case, app=app))
        with patch("panel_views.threading.Thread", Now):
            view.show()
        return panel

    def test_no_token_dialog_is_put_up(self):
        app = app_with_token("  ")
        with patch("panel_views.oyez.lookup", return_value=None):
            panel = self.show(OpenCase(cite="1 U.S. 1", is_scotus=True), app)
        app.get_client.assert_not_called()
        self.assertEqual(panel.title, "Opinions & Joins")

    def test_courtlistener_s_record_stands_in_for_oyez(self):
        with patch("panel_views.oyez.lookup",
                   side_effect=OSError("down")), \
                patch("panel_views.courtlistener_lines",
                      return_value=[("title", "Roe v. Wade")]):
            panel = self.show(OpenCase(cite="410 U.S. 113", is_scotus=True),
                              app_with_token())
        self.assertEqual(panel.title, "Case details · CourtListener")

    def test_oyez_is_not_asked_of_a_lower_court_s_case(self):
        with patch("panel_views.oyez.lookup") as lookup, \
                patch("panel_views.courtlistener_lines", return_value=[]):
            self.show(OpenCase(cite="1 F.3d 1"), app_with_token())
        lookup.assert_not_called()


class DocketSourcesTests(unittest.TestCase):
    def test_the_docket_comes_from_the_court_and_scotusblog(self):
        module = pathlib.Path(__file__).with_name(
            "scotus_docket.py").read_text(encoding="utf-8")
        self.assertIn("supremecourt.gov", module)
        self.assertIn("scotusblog.com", module)


class OutlineTests(TkTest):
    def setUp(self):
        self.text = text = tk.Text(self.root)
        self.addCleanup(text.destroy)
        for tag, words in (("part", "Opinion of the Court\n"), ("", "Text.\n"),
                           ("center", "* * *\nII\n"), ("", "More.\n"),
                           ("heading", "*12 A. The statute\n"),
                           ("center", "1\n"), ("", "End.\n")):
            text.insert("end", words, (tag,))

    def test_parts_and_headings_nest_in_document_order(self):
        entries = outline_view.outline_of(
            self.text, [("1.0", "majority", "Opinion  of the\nCourt")])
        self.assertEqual(
            [(level, style, words) for level, style, words, _at in entries],
            [(0, "olmaj", "Opinion of the Court"), (1, "", "II"),
             (2, "", "A. The statute"), (3, "", "1")])
        self.assertEqual([entry[3] for entry in entries],
                         ["1.0", "4.0", "6.0", "7.0"])

    def test_an_entry_goes_to_its_place(self):
        panel, jump = FakePanel(), Mock()
        outline_view.OutlineView(panel, self.text, list, jump).show()
        style, words, go = panel.lines[1]
        self.assertEqual(words, "   II")
        go()
        jump.assert_called_once_with("4.0")

    def test_none(self):
        self.text.delete("1.0", "end")
        panel = FakePanel()
        outline_view.OutlineView(panel, self.text, list, Mock()).show()
        self.assertEqual(panel.lines, [
            ("lbl", "No outline detected in this opinion.")])


COURT_S = scotus_docket.DocketPages((("08-205", "https://court/08-205"),))


class OfferedTests(TkTest):
    """What the reader puts on offer."""

    def panel(self, court, beside_scan=False, found=None, pages=None,
              docket="08-205"):
        reader = object.__new__(reader_window.ReaderWindow)
        reader._app = app_with_token("secret" if found else "")
        reader._win = self.root
        reader._panel = None
        reader._text = Mock()
        reader._status_var = Mock()
        reader.side_panel_width = 300
        reader.citation = citation(
            {"name": "A v. B", "cite": "1 X 1", "year": "2010",
             "court_id": court}, is_scotus=court == SCOTUS_COURT_ID)
        reader._item = {}
        reader.copies = copies()
        reader.scan = Mock()
        reader.scan.record.return_value = {"docketNumber": docket}
        reader._post = lambda fn, *args: fn(*args)
        panel = reader._make_side_panel(self.root, beside_scan)
        self.addCleanup(panel.frame.destroy)
        if pages is not None:
            with patch("panel_views.threading.Thread", Now), \
                    patch("panel_views.scotus_docket.find_docket_pages",
                          return_value=pages) as self.looked, \
                    patch("panel_views.CaseDetailsView.show"):
                panel.refresh()
                panel.refresh()
        if found:
            with patch("panel_views.threading.Thread", Now), \
                    patch("panel_views.recap_docket_for_case",
                          return_value=found), \
                    patch("panel_views.CaseDetailsView.show"):
                panel.refresh()
        return list(panel._views)

    def test_the_supreme_court_s_briefs_are_on_offer(self):
        self.assertEqual(self.panel("scotus", pages=COURT_S), [
            "Case details", "Citing cases", "Docket", "Recent SCOTUS",
            "Related cases", "Outline"])

    def test_not_where_no_site_has_them(self):
        none = scotus_docket.DocketPages()
        self.assertNotIn("Docket", self.panel("scotus", pages=none))
        self.looked.assert_called_once()
        # Its number is of a Term before any is online.
        self.assertNotIn("Docket", self.panel("scotus", pages=none,
                                              docket="98-1"))
        self.looked.assert_not_called()

    def test_a_site_that_did_not_answer_is_asked_again(self):
        self.assertNotIn("Docket", self.panel(
            "scotus", pages=scotus_docket.DocketPages(certain=False)))
        self.assertEqual(self.looked.call_count, 2)

    def test_no_docket_until_one_is_found(self):
        self.assertNotIn("Docket", self.panel("nysd"))
        self.assertEqual(self.panel("nysd", found={"docket_number": "1"}), [
            "Case details", "Citing cases", "Docket", "Recent SCOTUS",
            "Related cases", "Outline"])

    def test_beside_a_scan(self):
        self.assertEqual(self.panel("scotus", beside_scan=True,
                                    pages=COURT_S), [
            "Case details", "Citing cases", "Docket", "Recent SCOTUS"])


if __name__ == "__main__":
    unittest.main()
