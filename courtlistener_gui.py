"""
CourtListener GUI
=================
A Tkinter interface for searching US case law via the CourtListener API
and downloading opinion PDFs.

Requires:
    pip install requests

Usage:
    python courtlistener_gui.py

Token lookup order:
  1. COURTLISTENER_TOKEN environment variable
  2. ~/.config/courtlistener/config.json  (saved automatically after first use)
"""

from __future__ import annotations

import gc
import os
import re
import sys

if __name__ == "__main__" and getattr(sys, "frozen", False):
    # Dispatch the embedded browser child before starting Tk or claiming
    # the primary application's single-instance lock.
    from multiprocessing import freeze_support
    freeze_support()

# This program started again to read citations off the window's process (see
# scan_process): it does that and nothing else — no window, no dependency
# check.  Before anything heavier is imported.
if __name__ == "__main__" and sys.argv[1:2] == ["--getcases-scan-worker"]:
    import scan_process
    scan_process.serve()
    sys.exit(0)

import threading
import tkinter as tk
from tkinter import messagebox
from typing import Optional

# A packaged build (PyInstaller) carries what it was built with, and pip
# cannot add to it: sys.executable is the .exe itself, which would only start
# another GetCases.
if (__name__ != "__mp_main__" and not getattr(sys, "frozen", False)
        and not os.environ.get("GETCASES_SKIP_DEPENDENCY_PROMPT")):
    import dependencies
    dependencies.ensure()

import app_files
import app_settings
import app_updates
import case_lookup
import cited_text
import citation_opener
import eng_rep
import eng_rep_pdf
import gc_timer
import installation
import leghist_fetch
import main_menu
import reader_window
import recent_cases
import scan_finder
import scan_process
import scholar_access
import scholar_browser
import old_books
import sec_decisions
import setup_window
import single_instance
import slip_opinion_window
import spotlight_hotkey
import statute_window
import us_reports_pdf
import warm_up
import windows_update
from app_settings import load_saved_token, save_token
from app_tray import AppTray
from bookmarks import Bookmarks
from bookmarks_menu import BookmarksMenu
from brief_files import BriefFiles
from browser_bridge import allow_foreground
from browser_clicks import BrowserClicks
from case_history import CaseHistory
from case_lookup import CaseLookup, CaseWanted
from case_opener import CaseOpener, plain_name
from cited_scan import CitedScan
from cite_forms import pick_citation
from courtlistener import CourtListenerClient
from floating_pdf import FloatingPdfWindow
from load_watch import load_bytes, load_given_up, load_step
from kept_answers import KeptAnswers
from load_window import LoadWatch
from main_window import MainWindow
from open_windows import OpenWindows
from opinion_store import OpinionStore
from saved_documents import SavedDocuments
from scholar_access import ScholarAccess
from scholar_notice import ScholarNotice
from spotlight_window import SpotlightWindow
from typed_citations import case_name_and_year, citation_link_name
from typed_lookup import TypedLookup
from widgets import toplevel_path, ui_toplevel
from window_front import force_foreground


def _stdin_is_tty() -> bool:
    """True when an interactive terminal is attached, so we can read the
    's' (show window) and 'q' (quit) commands the background process offers."""
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False                # it has been closed, or taken away


class CourtListenerGUI:
    """The app: its parts, each of which it hands itself to, and what they ask
    of it — the windows documents open in, and the opening of a case."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("CourtListener Case Law Search")
        root.geometry("1300x720")
        root.minsize(900, 600)
        #: Whether the main window is out of sight, the app running on.
        self.root_hidden = False
        #: Set Up GetCases, while it is open.
        self.setup_window: "Optional[setup_window.SetupWindow]" = None
        #: What a newer GetCases reaches this one by (see single_instance).
        self.instance: "Optional[single_instance.InstanceChannel]" = None

        self._status_var = tk.StringVar(value="Enter a query and click Search.")
        self._token_var = tk.StringVar(
            value=os.environ.get("COURTLISTENER_TOKEN") or load_saved_token())
        self._client: Optional[CourtListenerClient] = None
        self.opinions = OpinionStore(
            opened=lambda db: self.scholar.opinions_opened(db))
        self.scholar = ScholarAccess(self.opinions)
        self.scholar_notice = ScholarNotice(self)
        self.scholar.on_blocked = lambda: self.post_root(
            self.scholar_notice.show)

        self.spotlight = SpotlightWindow(
            self, has_scholar=scholar_access.AVAILABLE)
        self.hotkey = spotlight_hotkey.SpotlightHotkey(
            root, on_press=lambda at: self.spotlight.toggle(pressed_at=at),
            on_give_up=self._step_back_for_newer_instance)
        self.tray = AppTray(self)
        self.browser_clicks = BrowserClicks(self)
        self.typed_lookup = TypedLookup(self)
        self.case_opener = CaseOpener(self)
        self.briefs = BriefFiles(self)
        self.warm_up = warm_up.WarmUp(self)

        self.windows = OpenWindows(self)
        self.saved_documents = SavedDocuments(self)
        self.bookmarks = Bookmarks()
        self.bookmarks_menu = BookmarksMenu(self)
        self.history = CaseHistory(self)
        self.recent_cases = recent_cases.RecentCases(
            lambda: app_settings.CONFIG_PATH.with_name("recent_cases.json"))
        #: Viewers opened by following a citation inside a PDF: they belong to
        #: no reader, so the app holds them until they are closed.
        self.cited_pdf_windows: set = set()
        #: Documents the reader asked for that are still on their way, oldest
        #: first (see watch_load and LoadWatch).
        self.load_watches: list = []

        main_menu.add_main_menu(self)
        self.main_window = MainWindow(self)
        self.hotkey.listen()
        if sys.platform == "darwin":
            import mac_awake
            mac_awake.stay_awake(root)
        root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self._get_ready()

    def _get_ready(self) -> None:
        """What is done as the app starts, each a moment after the window has
        come up."""
        after = self.root.after
        # Just restarted from an update: the opinions saved before it.
        after(100, app_updates.merge_saved_opinions, self)
        # Before the first lookup, which would wait for its index.
        after(200, self.opinions.open_soon)
        after(1500, warm_up.read_citation_indexes)
        after(2000, self.warm_up.read_names)

    # -- the windows documents open in -------------------------------------------

    def open_text_reader(self, host: tk.Misc, url: str = "", html: str = "",
                         **source) -> "reader_window.ReaderWindow":
        """Open the reader, on *host*, for a case's text already in hand:
        Google Scholar's page, or another *source*'s text."""
        return reader_window.ReaderWindow(host, self, url, html, **source)

    def open_slip_opinion(self, url: str, title: str,
                          description: str = "") -> None:
        slip_opinion_window.SlipOpinionWindow(self.root, url, title, app=self,
                                              description=description)

    def open_statute(self, doc) -> None:
        """Open the statute, regulation or rule *doc*, already read."""
        statute_window.StatuteWindow(self.root, doc, app=self)

    def follow_citation(self, parent: tk.Misc, action: tuple,
                        status=lambda _s: None, snippet: str = "") -> None:
        """Open what a citation clicked in a PDF names."""
        citation_opener.follow_citation(self, parent, action, status, snippet=snippet)

    def new_case_view_host(self, parent: tk.Misc):
        """Where a new opinion's text goes: a floating viewer of its own, on
        the text side — the same window, in the same place and at the same
        size, that the case would have opened in had a scan of it been found.
        A case with no PDF should not look like a different kind of thing."""
        host = self._reporter_text_host(parent)
        if host is not None:
            return host
        return self.new_secondary_view_host(parent)

    def _reporter_text_host(self, parent: tk.Misc):
        """A text-only reporter window's body, or None if one cannot open.

        A case whose scan could not be found opens here on its text — where
        the status window of its load stands, if it was slow enough to have
        one (see _take_text_watch)."""
        watch = self._take_text_watch(parent)
        geometry = (watch.hand_off() if watch is not None else None) or ""
        try:
            viewer = FloatingPdfWindow(
                self.root, None, "", "", app=self,
                on_close=self.cited_pdf_window_closed,
                anchor=parent if parent is not self.root else None,
                geometry=geometry)
        except Exception as exc:
            print(f"[reporter] could not open a text window: {exc}")
            return None
        self.cited_pdf_windows.add(viewer)   # nothing else holds it
        return viewer.text_host()

    def cited_pdf_window_closed(self, window) -> None:
        self.cited_pdf_windows.discard(window)

    def window_master(self, parent: tk.Misc) -> tk.Misc:
        """What a new window's lifetime hangs on.

        Tk destroys a top-level along with its master, so a window opened out
        of another would be closed with it.  Here every window stands on its
        own — close the scan you came from and the case, the statute and the
        second scan you opened out of it all stay exactly where they are.  So
        the application's own root owns them instead, and only quitting the
        app closes them.
        """
        try:
            root = self.root
            if root is not None and root.winfo_exists():
                return root
        except (AttributeError, tk.TclError):
            pass
        return parent

    def new_secondary_view_host(self, parent: tk.Misc):
        """Host a new non-modal view: a window of its own, owned by the app."""
        return ui_toplevel(self.window_master(parent))

    # -- documents on their way (see LoadWatch) ----------------------------------

    def watch_load(self, parent, label: str, *, cite: str = "") -> LoadWatch:
        """Start watching a document the reader asked for from *parent*'s
        window — one that is slow to come gets a window of its own, saying
        what is being tried, where the document will open."""
        watch = LoadWatch(self, parent, label, cite=cite)
        self.load_watches.append(watch)
        return watch

    def load_watch_ended(self, watch) -> None:
        """A load is over — arrived, given up, or come to nothing."""
        try:
            self.load_watches.remove(watch)
        except ValueError:
            pass

    def claim_text_load(self, parent, cite: str) -> "Optional[LoadWatch]":
        """The load from *parent*'s window waiting on the text of *cite* —
        its scan could not be found (see LoadWatch.to_text) — taken up by
        the lookup now starting to find that text, which says how it ends
        (end_text_load).  None when no load is waiting on it."""
        path = toplevel_path(parent)
        for watch in self.load_watches:
            if (watch.phase == "text" and not watch.done
                    and not watch.claimed and watch.cite == cite
                    and watch.anchor_path == path):
                watch.claimed = True
                return watch
        return None

    @staticmethod
    def end_text_load(watch, failure: str = "") -> None:
        """How a text lookup that took up a load (claim_text_load) ended:
        *failure* says why nothing opened; without one it opened — in the
        load's own window, usually, which has already gone."""
        if watch is None:
            return
        if failure:
            watch.fail(failure)
        else:
            watch.finish()

    def _take_text_watch(self, parent) -> "Optional[LoadWatch]":
        """The load a text window now opening from *parent*'s window answers:
        the oldest of those from there still waiting on text."""
        path = toplevel_path(parent)
        for watch in self.load_watches:
            if (watch.phase == "text" and not watch.done
                    and watch.anchor_path == path):
                return watch
        return None

    # -- opening a case ----------------------------------------------------------

    def open_cited_case_pdf(self, parent: tk.Misc, action: tuple,
                            snippet: str = "",
                            status=lambda _s: None, fallback=None,
                            name: str = "", context_name: str = "",
                            ask_orders: bool = False, *,
                            race: bool = False, year: str = "",
                            scholar_url: str = "",
                            known_item: "Optional[dict]" = None,
                            race_fallback=None,
                            prefer_scan: bool = False,
                            context_year: str = "",
                            scholar: bool = True) -> bool:
        """Open the case a citation names on its scan, or at once on whichever
        of its scan and its text comes first (see case_lookup, whose
        CaseWanted says what each of these means).

        *action* is a citation link's, ``("cite", "410 U.S. 113@115")``; the
        name is read from *snippet*, the words of the link, unless it is
        given.  *fallback* runs where there is no scan, and *race_fallback*
        in its place where a race finds no text either.  Returns whether it
        is a case that can be looked for; the rest comes later."""
        kind, value = action if isinstance(action, tuple) else ("", "")
        cite, _, pin = str(value).partition("@")
        cite = cite.strip()
        if kind != "cite" or not cite:
            return False
        # A search result's caption has the words searched for marked in it.
        name = (re.sub(r"<[^>]+>", "", name or "").strip()
                or citation_link_name(snippet, cite))
        CaseLookup(
            self, parent, CaseWanted(
                cite, pin, name, year, context_name=context_name,
                context_year=context_year, ask_orders=ask_orders, race=race,
                prefer_scan=prefer_scan, scholar_url=scholar_url,
                known_item=known_item, scholar=scholar),
            status, fallback, race_fallback).start()
        return True

    def reporter_open_case(self, parent, item: Optional[dict] = None,
                           cite: str = "", name: str = "",
                           fallback=None, scholar_url: str = "",
                           year: str = "", scholar: bool = True) -> bool:
        """Open a case clicked in a list of search results: its scan and its
        text looked for at once, and whichever of the scan and Google
        Scholar's text comes first opened (see CaseOpenRace).

        The one place search results — the main window's and Spotlight's —
        ask, so all of them mean the same thing by Reporter View.  What the
        row already knows goes along: a CourtListener result's cluster
        (*item*), a Google Scholar result's own page (*scholar_url*), the
        year it was decided.  ``scholar=False``: a case Scholar has said it
        has no copy of, which is not asked for it.
        Returns whether the lookup took the click; False leaves the caller to
        open the case however it normally would."""
        if item is not None:
            cite = cite or pick_citation(item.get("citation") or [])
            name = plain_name({"caseName": name or plain_name(item)})
            _name, item_year = case_name_and_year(item, name)
            year = year or item_year
        if not str(cite or "").strip():
            return False
        return self.open_cited_case_pdf(
            parent if parent is not None else self.root, ("cite", cite),
            name, self.say_status, fallback=fallback, name=name,
            race=True, year=year, scholar_url=scholar_url, known_item=item,
            scholar=scholar)

    def show_cited_case(self, parent, data: bytes, url: str, cite: str,
                        name: str, *, status, watch=None, page_meta=None,
                        race=None, **known) -> None:
        """Show a case's scan, its text on the way behind it (see
        cited_scan.CitedScan, which takes what else is *known*).  *watch* is
        the load that brought it: a case the reader has stopped waiting for is
        let go, and one slow enough to have had a status window opens in that
        window's place."""
        if watch is not None and watch.cancelled:
            return
        geometry = watch.hand_off() if watch is not None else None
        CitedScan(self, data, url, cite, name, status=status, **known).show(
            parent, geometry=geometry or "", page_meta=page_meta, race=race)

    def open_cited_text(self, name: str, cite: str, pin: str, fetcher, client,
                        prefetch_pdf: bool = True,
                        view_parent: Optional[tk.Misc] = None,
                        year: str = "", choose: bool = True) -> bool:
        """Find the text of the case at *cite* and open its window (worker
        thread): see :class:`cited_text.CitedText`."""
        return cited_text.CitedText(
            self, name, cite, pin, fetcher, client, prefetch_pdf=prefetch_pdf,
            parent=view_parent, year=year, choose=choose).open()

    def ask_which_case(self, parent, cite: str, pin: str, cases: list,
                       fetcher, client, prefetch_pdf: bool = True,
                       name: str = "") -> None:
        """Ask which of *cases* a citation means, and open that one (see
        cited_text.ask_which)."""
        cited_text.ask_which(self, parent, cite, pin, cases, fetcher, client,
                             prefetch_pdf, name)

    def ask_which_scholar_case(self, parent, cite: str, pin: str,
                               mates: list, fetcher, client,
                               prefetch_pdf: bool = True) -> None:
        """Ask which of the cases Google Scholar lists at *cite* is meant (see
        GoogleScholarFetcher.take_page_mates), then open that one — by its
        name and year, which pick it from the same results."""
        self.ask_which_case(parent, cite, pin,
                            cited_text.scholar_cases_at(mates), fetcher,
                            client, prefetch_pdf)

    def open_case_law_scan(self, url: str, cite: str, pin: str = "",
                           name: str = "", expected_name: str = "",
                           parent: Optional[tk.Misc] = None) -> None:
        """Open static.case.law's scan of a case (from any thread)."""
        cited_text.open_case_law_scan(self, url, cite, pin, name,
                                      expected_name, parent)

    def open_supreme_court_pdf(self, parent, url: str, name: str, *,
                               citation: str = "", docket: str = "",
                               decided: str = "", writing: str = "merits",
                               status=None) -> None:
        """Open an opinion from the Supreme Court's own site (see
        case_lookup.open_from_court)."""
        case_lookup.open_from_court(
            self, parent, url, name, citation=citation, docket=docket,
            decided=decided, writing=writing,
            status=status or self.say_status)

    def find_scan(self, client: Optional[CourtListenerClient],
                  item: dict) -> Optional[str]:
        """The address of the PDF of the case *item* records, or None (see
        scan_finder)."""
        return scan_finder.find_scan(
            client, item, opinions=self.opinions.get,
            scholar=self.scholar_fetcher)

    # -- what its parts share ----------------------------------------------------

    def scholar_fetcher(self, explain: bool = False):
        """Google Scholar's fetcher, or None without its libraries (see
        ScholarAccess.fetcher)."""
        return self.scholar.fetcher(explain)

    def get_client(self) -> Optional[CourtListenerClient]:
        token = self._token_var.get().strip()
        if not token:
            # Offer the entry dialog rather than only naming the menu it hides
            # behind.  The dialog opens on the main thread (this runs from
            # worker threads too) and this call still returns None — the token
            # arrives too late for it, but the next lookup will have it.
            if messagebox.askyesno(
                "Missing Token",
                "This needs a CourtListener API token.\n\n"
                "Enter one now?",
            ):
                try:
                    self.root.after(0, setup_window.show, self, "token")
                except tk.TclError:
                    pass
            return None
        if self._client is None or self._client._session.headers.get(
            "Authorization"
        ) != f"Token {token}":
            self._client = CourtListenerClient(
                api_token=token, kept=KeptAnswers())
            save_token(token)
        return self._client

    def post_root(self, fn, *args) -> None:
        try:
            self.root.after(0, fn, *args)
        except tk.TclError:
            pass

    def say_status(self, text: str) -> None:
        try:
            self._status_var.set(text)
        except (AttributeError, tk.TclError):
            pass

    def tell_not_found(self, message: str, parent=None) -> None:
        """Tell the reader that a citation they typed found nothing — "No
        case found for 145 S. Ct. 9999.", "No such provision found: 42 U.S.C.
        § 99999." — rather than leaving the lookup to end in silence.

        Asked from a window still on screen (Quick Look Up, the statute
        dialog), a message box over it.  Asked from Spotlight, whose popup is
        long closed and whose main window is often hidden, a box would have
        nothing to sit on — so the toast in Spotlight's place, held long
        enough to read."""
        self._status_var.set(message)
        try:
            shown = parent is not None and bool(parent.winfo_exists()) \
                and bool(parent.winfo_viewable())
        except (tk.TclError, AttributeError):
            shown = False
        if shown:
            try:
                messagebox.showinfo("Not Found", message, parent=parent)
                return
            except tk.TclError:
                pass
        self.spotlight.notify(message, duration_ms=8000)

    # -- running with no window showing ------------------------------------------

    def _can_run_headless(self) -> bool:
        """True when the process can keep running without a visible window:
        the global hotkey is live (Ctrl+Space opens search), the scales in
        the taskbar's notification area bring it back (Windows), or there's
        a terminal to read 's'/'q' from."""
        if _stdin_is_tty() or self.tray.showing:
            return True
        return self.hotkey.live

    def _on_close_window(self) -> None:
        """Hide the main window instead of destroying it so the process keeps
        running in the background — the global hotkey stays live and the
        window can be reopened from the scales in the taskbar or with 's' in
        the terminal.  Only quit outright when there's no way to bring it
        back."""
        if self._can_run_headless():
            self.root.withdraw()
            self.root_hidden = True
            self._print_background_help(closed=True)
        else:
            self.root.destroy()

    def show_main_window(self) -> None:
        """Bring the full search window to the front (the 's' command and the
        quick-search 'open the main window' path both land here)."""
        try:
            self.root_hidden = False
            self.root.deiconify()
            self.root.lift()
            force_foreground(self.root)
            self.root.focus_force()
            self.main_window.focus()
        except tk.TclError:
            pass

    def _print_background_help(self, closed: bool = False) -> None:
        """Tell the user how to drive the background process — Ctrl+Space to
        search, 's' to open the full window, 'q' to quit."""
        intro = (
            "Window closed — GetCases is still running in the background."
            if closed
            else "GetCases is running in the background."
        )
        tips = []
        if self.hotkey.live:
            tips.append(f"Press {self.hotkey.label} anywhere to search.")
        if self.tray.showing:
            tips.append(
                "Click the scales at the right of the taskbar to search; "
                "right-click them for the full window or to quit."
            )
        if _stdin_is_tty():
            tips.append(
                "Type 's' + Enter to open the full search window, "
                "'q' + Enter to quit."
            )
        if tips:
            print("\n" + intro + "\n  " + "\n  ".join(tips))

    def greet(self) -> None:
        """Started by hand: put something on screen.  With an older GetCases
        installed, that is whether this one should take its place."""
        if app_files.packaged():
            threading.Thread(target=self._renew_extension,
                             daemon=True).start()
            if installation.possible():
                threading.Thread(target=windows_update.clear_away,
                                 daemon=True).start()
        if installation.possible() and installation.replaces_installed():
            app_updates.offer_to_replace(self)
            return
        app_updates.say_if_update_failed(self)
        self.open_first_window()

    def open_first_window(self) -> None:
        """Set Up GetCases, until that is done with; then, for the packaged
        program, which has no terminal to say that it is running, Spotlight."""
        if (not setup_window.offer(self) and app_files.packaged()
                and self.tray.showing and self.spotlight.popup is None):
            self.spotlight.toggle()

    @staticmethod
    def _renew_extension() -> None:
        """Bring the browser extension's folder up to this build, for whoever
        has it."""
        try:
            app_files.put_extension_in_place(only_refresh=True)
        except OSError as exc:
            print(f"[install] the extension's folder: {exc}")

    def go_on_installed(self) -> None:
        """GetCases has just been installed from this copy of it: go on as the
        installed one, unless there is something open here."""
        if self._anything_on_screen():
            return
        if self.instance is not None:
            # Or the one started would only ask this one to show itself.
            self.instance.close()
        try:
            installation.start_installed()
        except OSError as exc:
            print(f"[install] the installed GetCases did not start: {exc}")
            return
        self.root.destroy()

    def _claim_instance(self, build: str = ""):
        """Take the hotkey over from any GetCases already running — only
        when this one has a hotkey to take it with, or is a packaged one, by
        its *build*.  Returns the channel, for :func:`main` to close on the
        way out, or None."""
        if not self.hotkey.live and not build:
            return None
        channel = single_instance.InstanceChannel(
            app_settings.INSTANCE_PATH, self.hotkey.give_up, build=build,
            on_show=self.tray.ask_spotlight)
        try:
            if channel.claim():
                print("[instance] an older GetCases was running; it has "
                      "handed over the hotkey.")
        except Exception as exc:
            print(f"[instance] could not check for another GetCases: {exc}")
        return channel

    def _step_back_for_newer_instance(self) -> bool:
        """A newer GetCases answers the hotkey now: give it up here.  With
        nothing of this one on screen — the usual case, a copy left running
        in the background — quit too, rather than linger out of reach; with
        windows open, keep them, and go when the last of them is closed.
        Returns whether it quits."""
        self.hotkey.let_go()
        # The browser extension's clicks are the newer one's too: it takes
        # the port as soon as this one lets it go.
        self.browser_clicks.stop()
        # And the taskbar has the newer one's scales.
        self.tray.close()
        self.spotlight.close()
        if self._anything_on_screen():
            print("\nA newer GetCases has started and taken over the "
                  "hotkey; this one closes with its last window.")
            return False
        print("\nA newer GetCases has started; this one is closing.")
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        return True

    def _anything_on_screen(self) -> bool:
        """Whether any window of this app is showing (or minimized)."""
        stack: list = [self.root]
        while stack:
            w = stack.pop()
            try:
                if (isinstance(w, (tk.Tk, tk.Toplevel))
                        and w.state() in ("normal", "iconic", "zoomed")):
                    return True
                stack.extend(w.winfo_children())
            except tk.TclError:
                continue
        return False


# The volume downloads and the legislative-history fetches say what they are
# doing through hooks of their own (they know nothing of the GUI); these read
# the calling thread's watch, so a download reports to the load it is part
# of, and to nothing when no load is being watched.
us_reports_pdf.on_step = leghist_fetch.on_step = load_step
scholar_browser.on_step = load_step
us_reports_pdf.on_bytes = leghist_fetch.on_bytes = load_bytes
leghist_fetch.stopped = load_given_up
# The English Reports scans' built-in browser says so too when its window
# comes forward for CloudFlare's check, and closes it when the reader stops
# waiting (see eng_rep_pdf.fetch_builtin).
eng_rep_pdf.on_step = load_step
eng_rep_pdf.stopped = load_given_up


#: How long a thread waits for the GIL before asking whoever holds it to let
#: go (sys.setswitchinterval).  Every Tk call gives the GIL up and must win it
#: back; while a worker computes in Python — reading a scan, ranking search
#: results, parsing a page — each call waits out this interval first, and a
#: long opinion's window makes some ten thousand of them.  Under a
#: millisecond, because Windows waits in whole milliseconds, until the system
#: timer next ticks — every 15.6 ms unless some program running has asked for
#: a finer timer — so at 1 ms (or the default 5) the same opening took a
#: second one time and ten the next.  At 15.6 ms, 3,000 Tk calls beside one
#: busy worker took 45 s, and a Spotlight click on Dobbs v. Jackson Women's
#: Health, its text in hand in 0.3 s, took 14 s to 96 s to show it.  A wait
#: under 1 ms is not waited at all: the same calls take 1 s and the click
#: 3.4 s, and the text scrolls in 5 ms while its scan is read behind it,
#: where a scroll took 44 ms and one in ten half a second.  A download waits
#: the same way at each read of its socket while the Tk thread computes: that
#: scan reached the window in 7–8 s, not 15.  Two workers computing at once
#: get through about a third less between them.
_GIL_SWITCH_INTERVAL_S = 0.0005


def _splash_away() -> None:
    """Take down the picture a packaged GetCases shows while it unpacks."""
    try:
        import pyi_splash
        pyi_splash.close()
    except Exception:
        pass                        # there is none


def _wear_icon(root: tk.Tk) -> None:
    """The app's own icon on its windows, in place of Tk's feather."""
    try:
        icons = app_files.bundled(app_files.EXTENSION) / "icons"
        root.iconphoto(True, *(tk.PhotoImage(
            master=root, file=str(icons / f"icon{size}.png"))
            for size in (48, 32, 16)))
    except tk.TclError as exc:
        print(f"[window] no icon: {exc}")


def main() -> None:
    old = windows_update.place_to_take(sys.argv)
    if old:
        windows_update.take_place(old)
        return
    by_hand = installation.OUT_OF_SIGHT not in sys.argv[1:]
    build = str(app_files.build_info().get("built") or "")
    # Double-clicked again while it runs in the background: that one shows
    # itself, rather than this one taking its place.
    allow_foreground()
    if single_instance.show_running(app_settings.INSTANCE_PATH, build,
                                    show=by_hand):
        _splash_away()
        return
    root = tk.Tk()

    # Run every cyclic-GC collection on the main thread.  Automatic GC fires
    # on whichever thread crosses the allocation threshold, and tkinter
    # finalizers (PhotoImage, Variable, Font, …) call into Tcl — which is only
    # safe on the main thread; a worker-thread collection can therefore
    # deadlock or abort the process (see the Tk-image lifecycle note above
    # PdfPane).  Reference counting still frees non-cyclic objects instantly;
    # only cycle collection is deferred to the timer (gc_timer.start_gc_timer).
    gc.disable()

    # Hand the GIL back to the Tk thread at once (see _GIL_SWITCH_INTERVAL_S).
    sys.setswitchinterval(_GIL_SWITCH_INTERVAL_S)

    _wear_icon(root)
    app = CourtListenerGUI(root)
    # A GetCases already running — in the background, from another checkout —
    # would answer the hotkey too, and the two spotlights fall out of step.
    app.instance = app._claim_instance(build)
    # The browser extension's citations open here while it runs.
    app.browser_clicks.start()
    # Google Scholar searched once, to find a browser that gets its pages.
    root.after(1000, app.scholar.at_startup)
    # Windows: the scales in the taskbar, to reach it when nothing is open.
    app.tray.start()
    warmers = (
        eng_rep.warm(),  # load the English Reports index in the background
        sec_decisions.warm(),  # and the SEC Decisions and Reports' page index
        old_books.warm(),  # and the old treatises' and trials'
    )
    gc_timer.start_gc_timer(root, warmers)
    # The process that reads opinions' citations off this one's GIL (see
    # scan_process), started once the window has had a moment to come up.
    root.after(1000, scan_process.start)

    # Run in the background by default: rather than greeting the user with the
    # full search window, GetCases starts hidden and waits.  Ctrl+Space opens
    # the quick-search popup; so does a click on the scales in the taskbar
    # (Windows), whose right-click menu opens the full window or quits; and
    # from a terminal, 's' + Enter opens the full window and 'q' + Enter
    # quits.  With neither the scales nor a terminal to bring it back — a
    # Mac or Linux start from the desktop — fall back to showing the window
    # so the app stays discoverable.
    if _stdin_is_tty() or app.tray.showing:
        root.withdraw()
        app.root_hidden = True
        app._print_background_help()
    _splash_away()
    # Once the main window is out of the way.
    if by_hand:
        root.after(300, app.greet)

    if _stdin_is_tty():
        # A background thread watches stdin so the user can open the window
        # ('s') or quit ('q') even while it is hidden.
        def _watch_stdin() -> None:
            try:
                for line in sys.stdin:
                    cmd = line.strip().lower()
                    if cmd == "q":
                        try:
                            root.after(0, root.destroy)
                        except Exception:
                            pass
                        return
                    if cmd == "s":
                        try:
                            root.after(0, app.show_main_window)
                        except Exception:
                            pass
            except Exception:
                pass

        threading.Thread(target=_watch_stdin, daemon=True).start()

    try:
        root.mainloop()
    finally:
        app.tray.close()
        app.scholar.close()
        if app.instance is not None:
            app.instance.close()
        app.browser_clicks.close()


if __name__ == "__main__":
    main()

