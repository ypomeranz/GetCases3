"""Spotlight's window: opening, closing, its keys and its suggestions."""


import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import appeals_index
import mac_panel
import states_index
import case_suggestions
import scotus_index
import spotlight_window
import widgets
import window_front
from case_suggestions import CaseSuggestions
from key_fakes import press
from scotus_index import Case, Index
from spotlight_window import SpotlightWindow


def _saved(sid, name, cite, court="ca2", year="1947"):
    return {"scholar_id": sid, "name": name, "cites": [cite],
            "court": court, "year": year}


class _NowThread:
    def __init__(self, target, daemon=None):
        self.start = target


class _Patched(unittest.TestCase):

    def patch(self, target, name, new=mock.DEFAULT):
        patcher = mock.patch.object(target, name, new)
        self.addCleanup(patcher.stop)
        return patcher.start()


class ClosingTests(_Patched):

    def setUp(self):
        self.back = self.patch(spotlight_window, "give_focus_back")
        self.app = SimpleNamespace(root="root")
        self.spotlight = SpotlightWindow(self.app, has_scholar=False)

    def test_it_is_withdrawn_before_it_is_destroyed(self):
        # On macOS a borderless window destroyed outright can stay painted.
        popup = self.spotlight.popup = mock.Mock()
        self.spotlight.close()
        self.assertIsNone(self.spotlight.popup)
        self.assertEqual(popup.mock_calls,
                         [mock.call.withdraw(), mock.call.destroy()])
        self.back.assert_not_called()

    def test_a_window_already_gone_is_no_error(self):
        self.spotlight.popup = mock.Mock(**{
            "withdraw.side_effect": tk.TclError("gone"),
            "destroy.side_effect": tk.TclError("gone")})
        self.spotlight.close()
        self.spotlight.close()
        self.assertIsNone(self.spotlight.popup)

    def test_one_press_delivered_twice_is_one_toggle(self):
        first = self.spotlight.popup = mock.Mock()
        self.spotlight.toggle()
        first.destroy.assert_called_once_with()
        self.back.assert_called_once_with("root")
        second = self.spotlight.popup = mock.Mock()
        self.spotlight.toggle()
        second.destroy.assert_not_called()

    def test_a_search_asked_for_is_never_taken_for_a_second_press(self):
        old = self.spotlight.popup = mock.Mock()
        self.spotlight.toggle(pressed_at=1000.0)
        self.spotlight.popup = old
        with mock.patch.object(self.spotlight, "_open") as opened:
            self.spotlight.search("roe")
        opened.assert_called_once_with("roe")


class _InBothLooks(_Patched):
    """The window itself, which nobody sees."""

    modern = False

    @classmethod
    def setUpClass(cls):
        if cls is _InBothLooks:
            raise unittest.SkipTest("the base of the two below")
        if cls.modern and not widgets.CTK_AVAILABLE:
            raise unittest.SkipTest("needs customtkinter")
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"no display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.patch(widgets, "CTK_AVAILABLE", self.modern)
        self.patch(spotlight_window, "force_foreground")
        self.patch(spotlight_window, "give_focus_back")
        self.keyboard = self.patch(SpotlightWindow, "_take_keyboard")
        real = tk.Toplevel.__init__

        def unseen(window, *args, **kw):
            real(window, *args, **kw)
            window.attributes("-alpha", 0.0)

        self.patch(tk.Toplevel, "__init__", unseen)
        self.searches = []
        self.patch(spotlight_window, "SpotlightSearch", self._search)
        self.read = {}
        self.app = mock.Mock(root=self.root)
        self.app.typed_lookup.open.side_effect = self._lookup
        self.spotlight = SpotlightWindow(self.app, has_scholar=True)
        self.patch(self.spotlight, "suggestions")
        self.spotlight.suggestions.for_text.return_value = []
        self.spotlight.suggestions.row.side_effect = lambda case: {
            "court": "SCOTUS", "color": widgets.UI["badge"], "name": case.name,
            "detail": case.cite, "snippet": "", "year": "1973"}
        self.spotlight.toggle()
        self.addCleanup(self.spotlight.close)

    def _lookup(self, query, before_open=lambda: None):
        if not query[0].isdigit():
            return False
        before_open()
        return True

    def _search(self, app, query, *, current, has_scholar):
        """A search that lists nothing, and takes the keys as one does."""
        def show(popup, card, entry, *, keys, open_row, submit):
            frame = tk.Frame(card)
            self.searches.append(SimpleNamespace(
                query=query, current=current, open_row=open_row, frame=frame))
            keys["<Return>"] = lambda _e: submit()
            return SimpleNamespace(frame=frame)
        return SimpleNamespace(show=show)

    @property
    def field(self):
        def entries(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Entry):
                    yield child
                yield from entries(child)
        return next(entries(self.spotlight.popup))

    def type(self, text):
        self.field.delete(0, "end")
        self.field.insert(0, text)

    def wait(self, ms=80):
        done = tk.BooleanVar(self.root, False)
        self.root.after(ms, done.set, True)
        self.root.wait_variable(done)

    def press(self, key):
        press(self.field, key)

    def test_a_citation_opens_and_the_window_is_gone(self):
        self.type("410 U.S. 113")
        self.press("Return")
        self.assertEqual(self.app.typed_lookup.open.call_args.args,
                         ("410 U.S. 113",))
        self.assertIsNone(self.spotlight.popup)
        self.assertEqual(self.searches, [])

    def test_a_name_is_searched_for_with_the_window_still_up(self):
        self.type("roe v wade")
        self.press("Return")
        self.assertEqual([s.query for s in self.searches], ["roe v wade"])
        self.assertIsNotNone(self.spotlight.popup)

    def test_a_query_edited_over_results_runs_once_and_drops_the_last(self):
        for text in ("roe", "doe", "poe"):
            self.type(text)
            self.press("Return")
        self.assertEqual([s.query for s in self.searches],
                         ["roe", "doe", "poe"])
        self.assertEqual([s.current() for s in self.searches],
                         [False, False, True])
        self.assertEqual([s.frame.winfo_exists() for s in self.searches],
                         [0, 0, 1])
        self.type("410 U.S. 113")       # read as a fresh one is
        self.press("Return")
        self.assertIsNone(self.spotlight.popup)

    def test_a_result_picked_closes_the_window_before_it_opens(self):
        self.type("roe")
        self.press("Return")
        up = []
        self.searches[0].open_row(
            {"open_fn": lambda: up.append(self.spotlight.popup)})
        self.assertEqual(up, [None])

    def test_return_twice_on_nothing_opens_the_main_window(self):
        self.press("Return")
        self.app.show_main_window.assert_not_called()
        self.press("Return")
        self.app.show_main_window.assert_called_once_with()
        self.assertIsNone(self.spotlight.popup)

    def test_escape_closes_it(self):
        self.press("Escape")
        self.assertIsNone(self.spotlight.popup)

    def test_a_suggestion_is_picked_with_the_arrows_and_opened(self):
        cases = [SimpleNamespace(name=f"Roe {n}", cite=f"{n} U.S. 1")
                 for n in range(2)]
        self.spotlight.suggestions.for_text.return_value = cases
        height = self.spotlight.popup.winfo_reqheight
        self.type("roe")
        self.wait()
        self.spotlight.popup.update_idletasks()
        self.assertGreater(height(), 90)
        self.press("Down")
        self.press("Down")
        self.press("Return")
        self.spotlight.suggestions.open.assert_called_once_with(cases[1])
        self.assertIsNone(self.spotlight.popup)

    def test_nothing_is_suggested_over_results(self):
        self.type("roe")
        self.press("Return")
        self.wait()
        asked = self.spotlight.suggestions.for_text.call_count
        self.type("roe v")
        self.wait()
        self.assertEqual(self.spotlight.suggestions.for_text.call_count,
                         asked)

    def test_a_query_given_is_run(self):
        self.spotlight.search("roe v wade")
        self.wait()
        self.assertEqual([s.query for s in self.searches], ["roe v wade"])

    def test_a_notice_is_put_away_by_itself(self):
        before = set(self.root.winfo_children())
        self.spotlight.notify("No case found.", duration_ms=40)
        self.app._status_var.set.assert_called_once_with("No case found.")
        self.assertEqual(len(set(self.root.winfo_children()) - before), 1)
        self.wait(120)
        self.assertEqual(set(self.root.winfo_children()) - before, set())


class PlainTests(_InBothLooks):
    modern = False


class ModernTests(_InBothLooks):
    modern = True


class SuggestionsTests(_Patched):

    ROE = Case(410, 113, "1973-01-22", "o", 990, "Roe v. Wade", (), "", "")
    CLARK = Case(410, 500, "1973-01-22", "o", 10, "Roe v. Clark", (), "",
                 "ROE, ADMINISTRATRIX v. CLARK")

    def setUp(self):
        self.patch(scotus_index, "_index", Index([self.ROE, self.CLARK]))
        self.patch(appeals_index.FILE, "loaded", None)
        self.patch(states_index.FILE, "loaded", None)
        self.patch(case_suggestions.threading, "Thread", _NowThread)
        self.app = mock.Mock()
        self.app.recent_cases.by_court.return_value = ([], [])
        self.app.opinions.get().saved_cases.return_value = [
            _saved("7", "Roe v. Smith", "159 F.2d 169")]
        self.cases = CaseSuggestions(self.app)

    def names(self, text):
        return [c.name for c in self.cases.for_text(text)]

    def test_the_court_s_first_and_then_those_read_before(self):
        self.assertEqual(self.names("roe"), ["Roe v. Wade", "Roe v. Clark"])
        self.cases.read()
        self.assertEqual(self.names("roe"),
                         ["Roe v. Wade", "Roe v. Clark", "Roe v. Smith"])

    def test_one_opened_lately_leads_and_says_so(self):
        self.app.recent_cases.by_court.return_value = (
            [self.CLARK], [_saved("", "Roe v. Doe", "9 P.2d 9", "cal")])
        self.cases.read()
        found = self.cases.for_text("roe")
        self.assertEqual([c.name for c in found], [
            "Roe v. Clark", "Roe v. Wade", "Roe v. Doe", "Roe v. Smith"])
        self.assertEqual([self.cases.row(c)["snippet"] for c in found],
                         ["Opened before", "", "Opened before",
                          "Opened before"])

    def test_the_courts_of_appeals_come_last_and_once(self):
        self.patch(appeals_index.FILE, "loaded", appeals_index.Index(
            "Roe v. Smith\t159\tf2d\t169\tca2\t1947\n"
            + "".join(f"Roe v. Doe\t{n}\tf3d\t1\tca9\t2001\n"
                      for n in range(1, 9))))
        self.cases.read()
        found = self.cases.for_text("roe")
        self.assertEqual([c.cite for c in found], [
            "410 U.S. 113", "410 U.S. 500", "159 F.2d 169", "1 F.3d 1",
            "2 F.3d 1", "3 F.3d 1"])
        self.assertEqual(self.cases.row(found[3]) | {"color": ""}, {
            "court": case_suggestions.badge_text("ca9"), "color": "",
            "name": "Roe v. Doe", "detail": "1 F.3d 1", "snippet": "",
            "year": "2001"})
        self.cases.open(found[3])
        self.app.typed_lookup.open.assert_called_once_with(
            "Roe v. Doe, 1 F.3d 1")

    def test_the_court_s_leave_the_others_a_line(self):
        self.patch(scotus_index, "_index", Index([
            self.ROE._replace(page=page) for page in range(1, 9)]))
        self.assertEqual(len(self.names("roe")), 6)
        self.patch(appeals_index.FILE, "loaded", appeals_index.Index(
            "Roe v. Doe\t1\tf3d\t1\tca9\t2001\n"))
        self.assertEqual(self.names("roe"),
                         5 * ["Roe v. Wade"] + ["Roe v. Doe"])

    def test_the_states_and_the_courts_of_appeals_take_turns(self):
        self.patch(appeals_index.FILE, "loaded", appeals_index.Index("".join(
            f"Roe v. Doe\t{n}\tf3d\t1\tca9\t2001\n" for n in range(1, 9))))
        self.patch(states_index.FILE, "loaded", states_index.Index(
            "Cal.\tP.\nRoe v. Hoe\t7 Cal. 9;8 P. 1\tcal\t1883\n"
            "Monroe v. Roehm\t9 Cal. 9\tcal\t1884\n"))
        found = self.cases.for_text("roe")
        # Roehm is not the name typed, only one that starts as it does.
        self.assertEqual([c.cite for c in found], [
            "410 U.S. 113", "410 U.S. 500", "1 F.3d 1", "7 Cal. 9",
            "2 F.3d 1", "3 F.3d 1"])
        self.assertEqual(self.cases.row(found[3])["court"], "Cal.")
        self.cases.open(found[3])
        self.app.typed_lookup.open_known.assert_called_once_with(
            "Roe v. Hoe", "7 Cal. 9", "1883")

    def test_a_database_that_cannot_be_read_loses_only_its_own(self):
        self.app.recent_cases.by_court.return_value = (
            [], [_saved("", "Roe v. Doe", "9 P.2d 9", "cal")])
        self.app.opinions.get.side_effect = OSError("busy")
        with mock.patch("builtins.print"):
            self.cases.read()
        self.assertEqual(self.names("roe v. d"), ["Roe v. Doe"])

    def test_nothing_waits_for_the_index_to_be_read(self):
        with mock.patch.object(scotus_index, "_index", None), \
                mock.patch.object(scotus_index, "_read") as read:
            self.assertEqual(self.names("roe"), [])
        read.assert_not_called()

    def test_a_case_with_its_text_saved_opens_from_it(self):
        self.cases.read()
        self.assertTrue(self.cases.open(self.cases.for_text("roe v. sm")[0]))
        args = self.app.case_opener.saved_opinion.call_args.args
        self.assertEqual(args[1:3], ("7", "159 F.2d 169"))
        self.assertEqual(args[3]["dateFiled"], "1947-01-01")

    def test_any_other_opens_as_its_citation_would(self):
        self.app.typed_lookup.open.return_value = False
        self.assertFalse(self.cases.open(self.ROE))
        self.app.typed_lookup.open.assert_called_once_with(
            "Roe v. Wade, 410 U.S. 113")


class LeftInTheBackTests(_Patched):
    """On a Mac: Spotlight up with the app's other windows left behind."""

    def setUp(self):
        self.patch(spotlight_window.sys, "platform", "darwin")
        self.patch(spotlight_window, "force_foreground")
        self.activate = self.patch(spotlight_window, "activate_app")
        self.back = self.patch(spotlight_window, "give_focus_back")
        self.has = self.patch(mac_panel, "has_keyboard")
        self.in_back = self.patch(mac_panel, "app_in_back")
        self.spotlight = SpotlightWindow(SimpleNamespace(root="root"),
                                         has_scholar=False)
        self.spotlight._panel = True
        self.field = mock.Mock()
        self.popup = self.spotlight.popup = mock.Mock(**{
            "focus_get.return_value": self.field})
        self.asked = 0

    def ask_until_quiet(self):
        """Run each try the window puts off, up to the last."""
        self.spotlight._take_keyboard(self.popup, self.field)
        while self.popup.after.called and self.asked < 100:
            self.asked += 1
            (_ms, again), _ = self.popup.after.call_args
            self.popup.after.reset_mock()
            again()

    def test_with_the_keyboard_it_leaves_the_app_where_it_is(self):
        self.has.side_effect = [False, True]
        self.ask_until_quiet()
        self.assertEqual(self.asked, 1)
        self.activate.assert_not_called()

    def test_without_it_the_app_is_brought_up_as_before(self):
        self.has.return_value = False
        self.ask_until_quiet()
        self.assertEqual(self.asked, spotlight_window._PANEL_TRIES)
        self.activate.assert_called_once_with(allow_osascript=True)

    def test_dismissed_the_app_is_hidden_only_if_it_came_up(self):
        self.in_back.return_value = True
        self.spotlight.dismiss()
        self.back.assert_not_called()
        self.in_back.return_value = False
        self.spotlight.dismiss()
        self.back.assert_called_once_with("root")


class InFrontTests(unittest.TestCase):

    def test_a_window_closed_meanwhile_is_left_alone(self):
        window = mock.Mock(**{"winfo_exists.return_value": 0})
        window_front.bring_to_front(window)
        window.lift.assert_not_called()

    def test_only_a_mac_hides_the_app(self):
        root = mock.Mock()
        with mock.patch.object(window_front.sys, "platform", "win32"):
            window_front.give_focus_back(root)
        root.state.assert_not_called()


if __name__ == "__main__":
    unittest.main()
