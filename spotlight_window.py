"""Spotlight: the search field the hotkey brings up over whatever is on
screen.

:class:`SpotlightWindow` is the window and its field.  While a query is typed
it lists the cases it may mean (:mod:`case_suggestions`); on Return a citation
opens, and anything else is searched for (:mod:`spotlight_search`), the results
taking the list's place.  When a lookup ends with nothing to open, by which
time the window is gone, a notice says so where it was.
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from contextlib import nullcontext
from typing import Optional

import mac_panel
import widgets
from case_suggestions import CaseSuggestions
from spotlight_list import SpotlightList
from spotlight_search import SpotlightSearch
from spotlight_suggest import SuggestionPanel
from widgets import UI, bind_recursive, ctk, ensure_modern_theme, ui_font
from window_front import activate_app, force_foreground, give_focus_back

#: How long typing pauses before cases are suggested for what is typed.
_SUGGEST_AFTER_MS = 30
#: A second press of the hotkey sooner than this is the first one again.
_SAME_PRESS_S = 0.3
#: The keyboard is asked for this many times, this far apart.
_FOCUS_TRIES = 25
_FOCUS_EVERY_MS = 20
#: On a Mac, how many of them it is asked for with the app left in the back,
#: before the whole app is brought up to get it.
_PANEL_TRIES = 10


def _borderless(window: tk.Toplevel, width: int, height: int) -> None:
    """Make *window* a bare box above all others, where Spotlight goes."""
    window.attributes("-topmost", True)
    left = (window.winfo_screenwidth() - width) // 2
    window.geometry(f"{width}x{height}+{left}+"
                    f"{window.winfo_screenheight() // 3}")


def _rounded_card(window: tk.Toplevel):
    """The rounded card that fills *window*, in the app's theme."""
    ensure_modern_theme()
    window.configure(bg=UI["window"])
    if sys.platform == "win32":
        # The window's own square corners are punched out, so that what is
        # behind shows around the card's.  Elsewhere they have its colour.
        key = "#010203"         # one the UI never uses
        try:
            window.configure(bg=key)
            window.wm_attributes("-transparentcolor", key)
        except tk.TclError:
            pass
    card = ctk.CTkFrame(window, corner_radius=16, fg_color=UI["window"],
                        border_width=2, border_color=UI["float_border"])
    card.pack(fill="both", expand=True)
    return card


class SpotlightWindow:

    def __init__(self, app, *, has_scholar: bool) -> None:
        """*has_scholar* is whether Google Scholar can be read at all (its
        libraries are installed)."""
        self._app = app
        self._has_scholar = has_scholar
        self.suggestions = CaseSuggestions(app)
        #: The window, while it is up.
        self.popup: Optional[tk.Toplevel] = None
        self._toggled_at = 0.0
        # On a Mac: whether it is up with the app itself left in the back.
        self._panel = False
        # Return pressed on an empty field, so many times running.
        self._empty_returns = 0
        # Which search the results on screen are of, and their frame.
        self._searches = 0
        self._results: Optional[tk.Misc] = None

    # -- opening and closing ------------------------------------------------

    def toggle(self, pressed_at: "Optional[float]" = None,
               query: str = "") -> None:
        """Put the window up, or take it down.  *query* is typed in and run.

        One press is one toggle: the hotkey can be delivered twice for one
        chord (macOS event taps do), which would close the window and open it
        again.  *pressed_at* is when the key was pressed, where that is known,
        not when the Tk thread got to it."""
        now = time.monotonic() if pressed_at is None else pressed_at
        if now - self._toggled_at < _SAME_PRESS_S:
            return
        self._toggled_at = now
        if self.popup is not None:
            self.dismiss()
        else:
            self._open(query)

    def search(self, query: str) -> None:
        """Put the window up with *query* typed in, and run it."""
        self.close()
        self._toggled_at = 0.0      # not a second press of the key
        self.toggle(query=query)

    def close(self) -> None:
        """Take the window down, if it is up.  It is withdrawn first: on
        macOS a borderless window destroyed outright can stay painted on
        screen, so that the next press seems to close and reopen it."""
        popup, self.popup = self.popup, None
        if popup is None:
            return
        with mac_panel.closing():
            for step in (popup.withdraw, popup.destroy):
                try:
                    step()
                except tk.TclError:
                    pass

    def dismiss(self, _event=None) -> None:
        """Close with nothing opened: back to the program it came up over."""
        self.close()
        if not mac_panel.app_in_back():
            give_focus_back(self._app.root)

    def open_case(self, case) -> None:
        """Open a case that was suggested."""
        self.close()
        if not self.suggestions.open(case):
            self.notify(f"Could not open {case.cite}.")

    # -- the window ---------------------------------------------------------

    def _open(self, query: str) -> None:
        popup = self.popup = tk.Toplevel(self._app.root)
        self._app.warm_up.for_lookup()
        self.suggestions.read()
        self._empty_returns = self._searches = 0
        self._results = None
        # On macOS an overrideredirect window never has the keyboard: its
        # cursor blinks while the keystrokes go to the program before.  The
        # "plain" window style, unsupported but stable, is as bare and does.
        # As a panel it does so without the app's other windows coming up.
        bare = self._panel = mac_panel.make_panel(popup)
        if sys.platform == "darwin" and not bare:
            try:
                popup.tk.call("::tk::unsupported::MacWindowStyle",
                              "style", popup._w, "plain", "none")
                bare = True
            except tk.TclError:
                pass
        if not bare:
            popup.overrideredirect(True)

        typed = tk.StringVar()
        if widgets.CTK_AVAILABLE:
            size = (600, 66)
            card, entry, field = self._modern_field(popup, typed)
        else:
            size = (520, 48)
            card, entry, field = self._plain_field(popup, typed)
        _borderless(popup, *size)
        run = self._bind_keys(popup, card, entry, typed, size)
        if self._panel:
            with mac_panel.showing():
                popup.update_idletasks()        # puts it on screen
        popup.after(10, lambda: self._take_keyboard(popup, field))
        if query:
            typed.set(query)
            popup.after(30, run)

    @staticmethod
    def _modern_field(popup, typed: tk.StringVar) -> tuple:
        """The card, the field in it, and the Tk entry that has the focus."""
        card = _rounded_card(popup)
        bar = ctk.CTkFrame(card, corner_radius=12, fg_color=UI["surface"])
        bar.pack(fill="x", padx=12, pady=12)
        ctk.CTkLabel(
            bar, text="⚖", font=ui_font(20), text_color=UI["muted"], width=26,
        ).pack(side="left", padx=(12, 0))
        entry = ctk.CTkEntry(
            bar, textvariable=typed, font=ui_font(17),
            placeholder_text="Search cases, citations, statutes…",
            border_width=0, fg_color="transparent",
            text_color=UI["text"], height=42,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(4, 12), pady=6)
        return card, entry, entry._entry

    @staticmethod
    def _plain_field(popup, typed: tk.StringVar) -> tuple:
        popup.configure(bg="#888888")
        card = tk.Frame(popup, bg="#888888")
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg="#ffffff", padx=10, pady=6)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Label(
            inner, text="Search CourtListener:", bg="#ffffff",
            fg="#555555", font=("TkDefaultFont", 11),
        ).pack(side="left", padx=(0, 6))
        entry = tk.Entry(
            inner, textvariable=typed, font=("TkDefaultFont", 13),
            relief="flat", bg="#ffffff",
        )
        entry.pack(side="left", fill="x", expand=True)
        return card, entry, entry

    def _bind_keys(self, popup, card, entry, typed: tk.StringVar, size):
        """Have the field's keys work it, and answer what Return does."""
        panel = self._suggestion_panel(popup, card, entry, typed, size)

        def submit(_event=None) -> None:
            query = typed.get().strip()
            if not query:
                self._return_on_nothing()
                return
            self._empty_returns = 0
            if panel.open_picked():
                return
            panel.hide()
            # A citation, of any kind the app reads, opens at once; anything
            # else is searched for, and the window grows to list the results.
            if not self._app.typed_lookup.open(query,
                                                before_open=self.close):
                self._show_results(popup, card, entry, query, keys, submit)

        # What each key does just now: the results take them over (see
        # ResultsView).  Each is bound once, here, since CTkEntry.bind adds a
        # binding and never replaces one: with a new one for each search,
        # Return ran the search again from every list shown before.
        keys = {
            "<Return>": submit,
            "<Down>": lambda _e: panel.move(1) and "break",
            "<Up>": lambda _e: panel.move(-1) and "break",
        }
        for sequence in tuple(keys):
            entry.bind(sequence,
                       lambda event, key=sequence: keys[key](event))
        entry.bind("<Tab>", lambda _e: panel.fill_in() and "break")
        entry.bind("<Escape>", self.dismiss)
        return submit

    def _return_on_nothing(self) -> None:
        """Return on an empty field, twice running, opens the main window."""
        self._empty_returns += 1
        if self._empty_returns >= 2:
            self.close()
            self._app.show_main_window()

    def _take_keyboard(self, popup, field, attempt: int = 0) -> None:
        """Bring the window forward with the cursor in its field, trying again
        until the field has the keyboard."""
        if self._panel and attempt >= _PANEL_TRIES:
            self._panel = False
        with (mac_panel.showing() if self._panel else nullcontext()):
            self._ask_for_keyboard(popup, field, attempt)

    def _ask_for_keyboard(self, popup, field, attempt: int) -> None:
        def again() -> None:
            if attempt < _FOCUS_TRIES:
                popup.after(_FOCUS_EVERY_MS, lambda: self._take_keyboard(
                    popup, field, attempt + 1))

        try:
            popup.deiconify()
            popup.lift()
            if not popup.winfo_viewable():
                again()
                return
            # Tk moves the focus only among the app's own windows, and another
            # program is in front.
            force_foreground(popup)
            if sys.platform == "darwin" and not self._panel:
                activate_app(allow_osascript=(attempt in (0, _PANEL_TRIES)))
            popup.focus_force()
            field.focus_force()
            field.icursor(tk.END)
            try:
                field.select_range(0, tk.END)
            except tk.TclError:
                pass
            if (popup.focus_get() is not field
                    or self._panel and not mac_panel.has_keyboard()):
                again()
        except tk.TclError:
            pass

    # -- under the field ----------------------------------------------------

    def _suggestion_panel(self, popup, card, entry, typed: tk.StringVar,
                          size: "tuple[int, int]") -> SuggestionPanel:
        """The cases suggested under the field while a query is typed, until
        it is searched for."""
        width, height = size
        left = (popup.winfo_screenwidth() - width) // 2
        top = popup.winfo_screenheight() // 3

        def fill(case) -> None:
            typed.set(case.name)
            entry.icursor(tk.END)

        def resize(rows_height: int) -> None:
            below = rows_height + 10 if rows_height else 0
            popup.geometry(f"{width}x{height + below}+{left}+{top}")

        panel = SuggestionPanel(
            card, suggest=self.suggestions.for_text,
            open_case=self.open_case, fill=fill, row=self.suggestions.row,
            resize=resize,
            make_list=lambda frame: SpotlightList(frame, width=width - 4),
            background=UI["window"] if widgets.CTK_AVAILABLE else "#f0f0f0",
            pack={"fill": "both", "expand": True, "padx": 2, "pady": (0, 8)})

        pending = [None]

        def refresh() -> None:
            pending[0] = None
            if self._results is None:
                panel.show_for(typed.get())

        def changed(*_args) -> None:
            # Once for a burst of keystrokes, when they pause.
            if pending[0] is not None:
                popup.after_cancel(pending[0])
            pending[0] = popup.after(_SUGGEST_AFTER_MS, refresh)

        typed.trace_add("write", changed)
        return panel

    def _show_results(self, popup, card, entry, query: str, keys: dict,
                      submit) -> None:
        """List *query*'s results under the field, as they come in from each
        source searched.  Return on a query edited over them reads it as it
        reads a fresh one."""
        self._app.scholar.new_request()
        # What an earlier search still finds is let go by its number.
        self._searches += 1
        number = self._searches
        if self._results is not None:
            try:
                self._results.destroy()
            except tk.TclError:
                pass

        def open_row(row: dict) -> None:
            self.close()
            row["open_fn"]()

        search = SpotlightSearch(
            self._app, query, current=lambda: number == self._searches,
            has_scholar=self._has_scholar)
        self._results = search.show(popup, card, entry, keys=keys,
                                    open_row=open_row, submit=submit).frame

    # -- when there is nothing to open --------------------------------------

    def notify(self, message: str, duration_ms: int = 4000) -> None:
        """Say *message* for a few seconds where the window was.  By now that
        is closed, and the main one often hidden, so a line in its status bar
        would go unseen.  The notice never takes the keyboard; a click puts it
        away."""
        self._app._status_var.set(message)
        try:
            notice = tk.Toplevel(self._app.root)
            notice.overrideredirect(True)
            if widgets.CTK_AVAILABLE:
                _borderless(notice, 600, 64)
                ctk.CTkLabel(
                    _rounded_card(notice), text=message, font=ui_font(14),
                    text_color=UI["muted"], anchor="center",
                ).pack(fill="both", expand=True, padx=16, pady=12)
            else:
                _borderless(notice, 520, 48)
                notice.configure(bg="#888888")
                inner = tk.Frame(notice, bg="#ffffff", padx=12, pady=8)
                inner.pack(fill="both", expand=True, padx=2, pady=2)
                tk.Label(
                    inner, text=message, bg="#ffffff", fg="#555555",
                    font=("TkDefaultFont", 12), anchor="center",
                ).pack(fill="both", expand=True)

            with mac_panel.showing():
                notice.update_idletasks()       # puts it on screen

            def put_away(_event=None) -> None:
                try:
                    with mac_panel.closing():
                        notice.withdraw()
                        notice.destroy()
                except tk.TclError:
                    pass
                if not mac_panel.app_in_back():
                    give_focus_back(self._app.root)

            bind_recursive(notice, "<Button-1>", put_away)
            notice.after(duration_ms, put_away)
        except tk.TclError:
            pass
