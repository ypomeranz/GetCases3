"""The Court's latest opinions at the foot of every History menu.

Under a line below the cases viewed last, each History menu — the main
window's, a case window's, the viewer strip's icon and its right-click
"Recent" — lists the Court's latest opinions and then its latest opinions
relating to orders (the Recent SCOTUS side panel's two lists), each by case
name and date, opening in the viewer every Supreme Court opinion opens in.
The list is read off the Tk thread and kept on the app: a menu never waits
for supremecourt.gov.
"""

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app_settings
import case_history
import latest_opinions_menu
import scotus_recent
from case_history import CaseHistory
from latest_opinions_menu import menu_rows, row_label
from saved_documents import SavedDocuments
from window_menus import menu_window


class FakeMenu(tk.Menu):
    """A menu that records its entries instead of drawing them (no display
    needed): ("separator",) or (label, state, command)."""

    def __init__(self, master=None):  # noqa: D401 - no Tk underneath
        self.master = master
        self.entries = []
        self.posted = []

    def delete(self, *_args):
        self.entries.clear()

    def add_separator(self, **_kw):
        self.entries.append(("separator",))

    def add_command(self, label="", command=None, state="normal", **_kw):
        self.entries.append((label, state, command))

    def tk_popup(self, x, y, *_args):
        self.posted.append((x, y))

    def grab_release(self):
        pass

    def labels(self):
        return [e[0] for e in self.entries]


class FakeWindow:
    def __init__(self):
        self.alive = True

    def winfo_exists(self):
        return self.alive


def decision(name, date="June 30, 2026", url="https://x/op.pdf", docket="24-1"):
    return scotus_recent.RecentDecision(
        name=name, docket=docket, date=date, description="", opinion_url=url)


def merits(name, date="2026-06-29", url="https://x/m.pdf", citation="609/2"):
    return scotus_recent.TermOpinion(
        term="25", date=date, docket="25-332", name=name, author="R",
        opinion_url=url, citation=citation)


def order(name, date="2026-09-14", url="https://x/o.pdf#page=2"):
    return scotus_recent.OrderOpinion(
        name=name, docket="26A305", date=date, authors=["BK"],
        opinion_url=url, citation="609/2")


def app(rows=None, history=()):
    """What the History menu asks of the app, with its history."""
    gui = SimpleNamespace(
        root=SimpleNamespace(after_idle=Mock()), bookmarks=Mock(),
        open_supreme_court_pdf=Mock(), _status_var=Mock(),
        post_root=lambda fn, *args: fn(*args))
    gui.saved_documents = SavedDocuments(gui)
    with patch.object(case_history, "load_config", return_value={}):
        gui.history = CaseHistory(gui)
    gui.history.entries = [
        {"key": k, "label": k, "reopen": Mock()} for k in history]
    gui.history.latest_opinions.rows = rows
    return gui


class Now:
    """threading.Thread, run at once."""

    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class MenuRowsTests(unittest.TestCase):
    def test_the_homepages_decisions_lead_when_there_are_any(self):
        opinions, orders = menu_rows(
            [decision("NRSC v. FEC"), decision("No PDF v. Yet", url="")],
            [merits("Trump v. Slaughter")], [order("Postal Service v. California")])

        # …and the Term's opinions that fill out the list follow them.
        self.assertEqual([(r["name"], r["date"]) for r in opinions],
                         [("NRSC v. FEC", "June 30, 2026"),
                          ("Trump v. Slaughter", "June 29, 2026")])
        self.assertEqual(opinions[0]["decided"], "2026-06-30")
        self.assertEqual(opinions[0]["writing"], "merits")
        self.assertEqual([(r["name"], r["date"], r["writing"]) for r in orders],
                         [("Postal Service v. California", "September 14, 2026",
                           "order")])
        self.assertEqual(orders[0]["url"], "https://x/o.pdf#page=2")

    def test_otherwise_the_terms_latest_opinions(self):
        opinions, _orders = menu_rows(
            [], [merits("Trump v. Slaughter"),
                 merits("People Not Politicians v. Onder", url="")], [])

        self.assertEqual(opinions, [{
            "name": "Trump v. Slaughter", "date": "June 29, 2026",
            "url": "https://x/m.pdf", "docket": "25-332",
            "decided": "2026-06-29", "citation": "609/2", "writing": "merits"}])

    def test_ten_opinions_and_five_orders_at_most(self):
        opinions, orders = menu_rows(
            [], [merits(f"Case {i}") for i in range(14)],
            [order(f"Order {i}") for i in range(8)])
        self.assertEqual((len(opinions), len(orders)), (10, 5))
        self.assertEqual(opinions[0]["name"], "Case 0")


class MenuLabelTests(unittest.TestCase):
    def test_case_name_and_date(self):
        self.assertEqual(row_label("Trump v. Slaughter",
                                                   "June 29, 2026"),
                         "Trump v. Slaughter — June 29, 2026")

    def test_a_long_name_gives_way_the_date_does_not(self):
        name = "National Republican Senatorial Committee v. Federal Election Commission et al."
        label = row_label(name, "June 30, 2026")
        self.assertLessEqual(len(label), 72)
        self.assertTrue(label.endswith("… — June 30, 2026"))
        self.assertTrue(label.startswith("National Republican Senatorial"))


class MenuWindowTests(unittest.TestCase):
    def test_a_cascade_belongs_to_the_window_its_bar_hangs_from(self):
        window = FakeWindow()
        bar = FakeMenu(window)
        self.assertIs(menu_window(FakeMenu(bar)), window)
        self.assertIs(menu_window(FakeMenu(window)), window)


class HistoryMenuTests(unittest.TestCase):
    ROWS = menu_rows(
        [], [merits("Trump v. Slaughter")], [order("Postal Service v. California")])

    def test_under_a_line_below_the_cases_viewed_last(self):
        gui = app(self.ROWS, history=["Roe v. Wade, 410 U.S. 113 (1973)"])
        menu = FakeMenu(FakeWindow())
        gui.history.fill(menu)

        self.assertEqual(menu.labels(), [
            "Roe v. Wade, 410 U.S. 113 (1973)",
            "separator",
            "Recent Supreme Court opinions",
            "Trump v. Slaughter — June 29, 2026",
            "Opinions relating to orders",
            "Postal Service v. California — September 14, 2026",
        ])
        # The headings are headings, not things to click.
        states = {e[0]: e[1] for e in menu.entries if len(e) == 3}
        self.assertEqual(states["Recent Supreme Court opinions"], "disabled")
        self.assertEqual(states["Opinions relating to orders"], "disabled")
        self.assertEqual(states["Trump v. Slaughter — June 29, 2026"], "normal")

    def test_an_entry_opens_in_the_supreme_court_viewer_beside_its_window(self):
        gui = app(self.ROWS)
        window = FakeWindow()
        menu = FakeMenu(FakeMenu(window))       # a cascade of a menu bar
        gui.history.fill(menu)
        command = next(e[2] for e in menu.entries
                       if e[0].startswith("Postal Service"))
        command()

        gui.open_supreme_court_pdf.assert_called_once_with(
            window, "https://x/o.pdf#page=2", "Postal Service v. California",
            citation="609/2", docket="26A305", decided="2026-09-14",
            writing="order")

    def test_a_window_closed_since_opens_it_from_the_main_window(self):
        gui = app(self.ROWS)
        window = FakeWindow()
        menu = FakeMenu(window)
        gui.history.fill(menu)
        window.alive = False
        next(e[2] for e in menu.entries if e[0].startswith("Trump"))()
        self.assertIs(gui.open_supreme_court_pdf.call_args.args[0], gui.root)

    def test_before_the_first_read_it_says_it_is_loading(self):
        gui = app(None)
        menu = FakeMenu(FakeWindow())
        gui.history.fill(menu)
        self.assertEqual(menu.labels()[-2:], [
            "separator", "Loading recent Supreme Court opinions…"])
        # The read is started from the event loop, never from the menu.
        gui.root.after_idle.assert_called_once_with(
            gui.history.latest_opinions.refresh)

    def test_nothing_found_says_so(self):
        gui = app(([], []))
        menu = FakeMenu(FakeWindow())
        gui.history.fill(menu)
        self.assertEqual(menu.labels()[-1],
                         "No recent Supreme Court opinions could be loaded")

    def test_the_history_button_drops_the_same_menu(self):
        gui = app(self.ROWS, history=["Roe v. Wade"])
        button = SimpleNamespace(winfo_rootx=lambda: 10, winfo_rooty=lambda: 20,
                                 winfo_height=lambda: 5)
        made = []

        def menu(master, tearoff=0):
            made.append(FakeMenu(master))
            return made[-1]

        with patch.object(case_history.tk, "Menu", side_effect=menu):
            gui.history.drop_below(button)
        self.assertEqual(made[0].posted, [(10, 25)])
        self.assertIn("Recent Supreme Court opinions", made[0].labels())


class RefreshTests(unittest.TestCase):
    def read(self, gui, found):
        with patch("latest_opinions_menu.threading.Thread", Now), \
                patch("scotus_recent.latest_opinions",
                      return_value=found) as fetch:
            gui.history.latest_opinions.refresh()
        return fetch

    def test_a_read_is_kept_and_not_repeated_while_fresh(self):
        gui = app(None)
        fetch = self.read(gui, ([decision("NRSC v. FEC")], [], []))
        fetch.assert_called_once()
        self.assertEqual(gui.history.latest_opinions.rows[0][0]["name"], "NRSC v. FEC")
        self.assertFalse(gui.history.latest_opinions._reading)
        self.read(gui, ([], [], [])).assert_not_called()

    def test_a_stale_list_is_read_again(self):
        gui = app(None)
        self.read(gui, ([decision("NRSC v. FEC")], [], []))
        gui.history.latest_opinions._read_at -= latest_opinions_menu.READ_AGAIN_S + 1
        self.read(gui, ([decision("Trump v. Barbara")], [], [])).assert_called_once()
        self.assertEqual(gui.history.latest_opinions.rows[0][0]["name"], "Trump v. Barbara")

    def test_finding_nothing_keeps_the_last_list(self):
        gui = app(None)
        self.read(gui, ([decision("NRSC v. FEC")], [], []))
        gui.history.latest_opinions._read_at -= 1e6
        self.read(gui, ([], [], []))
        self.assertEqual(gui.history.latest_opinions.rows[0][0]["name"], "NRSC v. FEC")

    def test_after_finding_nothing_it_tries_again_sooner(self):
        gui = app(None)
        self.read(gui, ([], [], []))
        self.assertEqual(gui.history.latest_opinions.rows, ([], []))
        gui.history.latest_opinions._read_at -= latest_opinions_menu.RETRY_S + 1
        self.read(gui, ([], [], [])).assert_called_once()

    def test_a_read_under_way_is_not_started_twice(self):
        gui = app(None)
        gui.history.latest_opinions._reading = True
        self.read(gui, ([], [], [])).assert_not_called()

    def test_a_failed_read_is_nothing_found(self):
        gui = app(None)
        with patch("latest_opinions_menu.threading.Thread", Now), \
                patch("scotus_recent.latest_opinions",
                      side_effect=OSError("offline")):
            gui.history.latest_opinions.refresh()
        self.assertEqual(gui.history.latest_opinions.rows, ([], []))
        self.assertFalse(gui.history.latest_opinions._reading)


class ViewedCasesTests(unittest.TestCase):
    """The cases viewed last, kept from one run to the next."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(app_settings, "CONFIG_PATH",
                               Path(folder.name) / "config.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gui = app()
        self.history = self.gui.history

    def view(self, key, label, **known):
        self.history.record(key, label, {"type": "scholar", "url": key},
                            **known)

    def labels(self, history=None):
        return [e["label"] for e in (history or self.history).entries]

    def test_the_last_one_viewed_is_first_and_listed_once(self):
        self.view("a", "Roe v. Wade")
        self.view("b", "Marbury  v.\nMadison")
        self.view("a", "Roe v. Wade")
        self.assertEqual(self.labels(), ["Roe v. Wade", "Marbury v. Madison"])
        # And its bookmark, if it has one, comes first on that menu.
        self.gui.bookmarks.touch.assert_called_with("a")

    def test_a_case_s_scan_and_its_text_are_not_both_listed(self):
        self.view("scholar:1", "Roe v. Wade")
        self.view("pdf:2", "Roe v. Wade")
        self.assertEqual([e["key"] for e in self.history.entries], ["pdf:2"])

    def test_fifteen_are_kept(self):
        for i in range(20):
            self.view(str(i), f"Case {i}")
        self.assertEqual(len(self.history.entries), 15)
        self.assertEqual(self.labels()[0], "Case 19")

    def test_they_are_there_the_next_time_the_app_runs(self):
        self.view("a", "Roe v. Wade")
        self.view("b", "Marbury v. Madison")
        again = CaseHistory(self.gui)
        self.assertEqual(self.labels(again),
                         ["Marbury v. Madison", "Roe v. Wade"])
        self.assertTrue(all(callable(e["reopen"]) for e in again.entries))

    def test_one_that_cannot_be_opened_again_is_left_out(self):
        app_settings.save_config({"case_history": [
            {"key": "a", "label": "Roe v. Wade", "payload": {"type": "?"}},
            {"key": "b", "label": "", "payload": {"type": "scholar"}},
            "nonsense"]})
        self.assertEqual(CaseHistory(self.gui).entries, [])

    def test_a_better_name_takes_the_place_of_the_first(self):
        self.view("a", "347 U.S. 483")
        self.view("b", "Roe v. Wade")
        self.history.retitle("a", "Brown v. Bd. of Educ., 347 U.S. 483 (1954)")
        self.assertEqual(self.labels(CaseHistory(self.gui)), [
            "Roe v. Wade", "Brown v. Bd. of Educ., 347 U.S. 483 (1954)"])
        self.gui.bookmarks.retitle.assert_called_once()

    def test_what_a_window_has_in_hand_opens_it_until_the_app_quits(self):
        reopen = Mock()
        self.view("a", "Roe v. Wade", reopen=reopen)
        self.assertIs(self.history.entries[0]["reopen"], reopen)

    def test_an_opinion_opened_from_the_court_s_site_is_kept_too(self):
        # So is an English report: both used to be gone the next time.
        self.gui.open_slip_opinion = Mock()
        self.history.record("slip:u", "Trump v. Slaughter (slip op.)", {
            "type": "slip", "url": "https://x/op.pdf",
            "title": "Trump v. Slaughter", "description": "d"})
        self.history.record("engrep:1", "Donoghue", {
            "type": "engrep", "case": {"vol": 1, "page": 2, "year": 1700,
                                       "num": 3}})
        report, slip = CaseHistory(self.gui).entries
        self.assertEqual(report["key"], "engrep:1")
        slip["reopen"]()
        self.gui.open_slip_opinion.assert_called_once_with(
            "https://x/op.pdf", "Trump v. Slaughter", "d")


class SharedFetchTests(unittest.TestCase):
    def test_the_side_panel_and_the_menus_read_the_same_lists(self):
        with patch("scotus_recent.fetch_recent_decisions", return_value=[]), \
                patch("scotus_recent.recent_merits_opinions",
                      return_value=["m"]) as merits_fetch, \
                patch("scotus_recent.recent_order_opinions",
                      return_value=["o"]) as orders_fetch:
            self.assertEqual(scotus_recent.latest_opinions(),
                             ([], ["m"], ["o"]))
        merits_fetch.assert_called_once_with(10)
        orders_fetch.assert_called_once_with(5)


HOMEPAGE = """<div id="opinionsbyday">
<span class="soday">November 09, 2026</span>
<div class="buttonrow"><a href="opinions/26pdf/26a560_onkq.pdf">Opinion</a></div>
<div class="casenamerow"><span>Mullin v. Friends of the Church (26A560)</span></div>
<div class="casedetail">A stay is granted.</div>
<span class="soday">October 14, 2026</span>
<div class="buttonrow"><a href="opinions/26pdf/26a476_k537.pdf">Opinion</a></div>
<div class="casenamerow"><span>FCC v. Brown (26A476)</span> (<i>Per Curiam</i>)</div>
<div class="casedetail">A stay is granted.</div>
</div>"""


class HomepageDocketTests(unittest.TestCase):
    """An application's docket number, "26A560", is set after the name as a
    case's is."""

    def test_it_is_read_apart_from_the_name(self):
        found = scotus_recent.parse_recent_decisions(HOMEPAGE)
        self.assertEqual([(d.name, d.docket) for d in found], [
            ("Mullin v. Friends of the Church", "26A560"),
            ("FCC v. Brown", "26A476")])

    def test_other_dockets_and_other_parentheses(self):
        for printed, name, docket in (
                ("NRSC v. FEC (24-621)", "NRSC v. FEC", "24-621"),
                ("Doe v. Roe (24–38, 24–43)", "Doe v. Roe", "24-38, 24-43"),
                ("Texas v. New Mexico (141, Orig.)", "Texas v. New Mexico",
                 "141, Orig."),
                ("In re Smith (Per Curiam)", "In re Smith (Per Curiam)", "")):
            with self.subTest(printed):
                got, = scotus_recent.parse_recent_decisions(
                    '<div id="opinionsbyday"><span class="soday">June 30, '
                    '2026</span><div class="buttonrow"><a href="opinions/'
                    '25pdf/a.pdf">x</a></div><div class="casenamerow">'
                    f"{printed}</div></div>")
                self.assertEqual((got.name, got.docket), (name, docket))

    def test_a_case_in_the_terms_table_too_is_listed_once(self):
        def row(name, docket, date):
            return scotus_recent.TermOpinion(
                term="26", date=date, docket=docket, name=name, author="PC",
                opinion_url=f"https://x/{docket}.pdf")

        table = [row("Mullin v. Friends of the Ruidosa Church", "26A560",
                     "2026-11-09"),
                 row("Federal Communications Commission v. Brown", "26A476",
                     "2026-10-14"),
                 row("Trump v. California", "26A124", "2026-08-24")]
        with patch("scotus_recent.fetch_recent_decisions",
                   lambda: scotus_recent.parse_recent_decisions(HOMEPAGE)), \
                patch("scotus_recent.recent_merits_opinions",
                      lambda _n: table), \
                patch("scotus_recent.recent_order_opinions", lambda _n: []):
            opinions, _orders = menu_rows(*scotus_recent.latest_opinions())
        self.assertEqual([r["docket"] for r in opinions],
                         ["26A560", "26A476", "26A124"])


if __name__ == "__main__":
    unittest.main()
