"""The menu bar of the main window: the settings, the lookups, the briefs, the
database, and the menus every window has (History, Bookmarks, Window)."""

from __future__ import annotations

import tkinter as tk
from functools import partial

import allowance_dialog
import app_settings
import app_updates
import browser_clicks
import installation
import lookup_dialogs
import scholar_access
import settings_dialogs
import setup_window
import stored_opinions
from reader_keys import accel_sequences
from widgets import ACCEL
from window_menus import add_bookmarks_cascade, add_window_cascade


#: Brings back the notice that Google is blocking this network, while it is.
_BLOCKED = "Google Scholar Blocked…"


def add_main_menu(app) -> tk.Menu:
    """Give *app*'s main window its menu bar, and the keys for what is on
    it."""
    bar = tk.Menu(app.root)
    app.root.config(menu=bar)

    def menu(label: str, **kwargs) -> tk.Menu:
        made = tk.Menu(bar, tearoff=0, **kwargs)
        bar.add_cascade(label=label, menu=made)
        return made

    # First, at the far left, as in the case windows; filled afresh each time
    # it opens.
    history = menu("History")
    history.configure(postcommand=partial(app.history.fill, history))
    app.history.fill(history)
    _fill_settings(app, menu("Settings"))
    _fill_lookups(app, menu("Look Up"))
    _fill_briefs(app, menu("Brief"))
    _fill_database(app, menu("Database"))
    # The root window is no document, so this lists the saved bookmarks
    # without the "Bookmark This …" the readers show first.
    add_bookmarks_cascade(bar, app, app.root)
    # At the far right, as on every other window.
    add_window_cascade(bar, app, app.root)

    # The Mac modifier is Cmd, and Tk keeps the two apart — the same reason
    # Ctrl-F alone never opened the find bar there (bind_find_keys).
    for key, command in (("l", partial(lookup_dialogs.statute_lookup, app)),
                         ("b", app.briefs.open)):
        for seq in accel_sequences(key):
            app.root.bind(seq, lambda _e, c=command: c())
    return bar


def _switch(menu: tk.Menu, label: str, on: bool, turned, **kwargs) -> None:
    """Add a setting that is on or off, *turned* told which it becomes."""
    var = tk.BooleanVar(menu, value=on)
    menu.add_checkbutton(label=label, variable=var,
                         command=lambda: turned(bool(var.get())), **kwargs)


def _fill_settings(app, menu: tk.Menu) -> None:
    with_scholar = "normal" if scholar_access.AVAILABLE else "disabled"
    menu.add_command(label="Set Up GetCases…",
                     command=partial(setup_window.show, app))
    menu.add_command(label="API Token…",
                     command=partial(settings_dialogs.edit_token, app))
    menu.add_command(label="CourtListener Allowance…",
                     command=partial(allowance_dialog.show, app))
    menu.add_command(
        label="Google Scholar Browsers…", state=with_scholar,
        command=partial(settings_dialogs.choose_scholar_browsers, app))
    menu.add_command(label=_BLOCKED, command=app.scholar_notice.show)

    def as_it_opens() -> None:
        menu.entryconfigure(_BLOCKED, state=(
            "normal" if app.scholar.block() is not None else "disabled"))

    menu.configure(postcommand=as_it_opens)
    menu.add_command(
        label="English Reports Browsers…",
        command=partial(settings_dialogs.choose_eng_rep_browsers, app))
    _switch(menu, "Warm Up Google Scholar at Startup",
            scholar_access.searches_at_startup(),
            scholar_access.search_at_startup, state=with_scholar)
    menu.add_command(label="Spotlight Shortcut…",
                     command=partial(settings_dialogs.choose_shortcut, app))
    menu.add_command(label="Print & Download Margins…",
                     command=partial(settings_dialogs.choose_margins, app))
    _switch(menu, "Cite State Cases by the State’s Own Number",
            app_settings.cites_by_state_numbers(),
            app_settings.cite_by_state_numbers)
    _switch(menu, "Open Citations Clicked in Chrome Here",
            browser_clicks.turned_on(), app.browser_clicks.turn)
    if installation.possible():
        _switch(menu, "Start GetCases with Windows",
                installation.starts_with_windows(),
                installation.start_with_windows)
    menu.add_separator()
    menu.add_command(label="Check for Updates…",
                     command=partial(app_updates.check, app))


def _fill_lookups(app, menu: tk.Menu) -> None:
    menu.add_command(label="U.S. Code / C.F.R. Section…",
                     accelerator=f"{ACCEL}+L",
                     command=partial(lookup_dialogs.statute_lookup, app))
    menu.add_command(label="Open Citation List…",
                     command=partial(lookup_dialogs.open_citation_list, app))
    # No accelerator: Ctrl/Cmd+S is the save key wherever a case is open, and
    # a lookup box is not what that key should reach for.
    menu.add_command(label="Quick Look Up (case or statute)…",
                     command=partial(lookup_dialogs.quick_lookup, app))
    menu.add_command(label="Search English Reports (case name)…",
                     command=partial(lookup_dialogs.search_eng_rep, app))


def _fill_briefs(app, menu: tk.Menu) -> None:
    menu.add_command(label="Open Brief (highlight citations)…",
                     accelerator=f"{ACCEL}+B", command=app.briefs.open)
    menu.add_command(label="Import PDF & Link Citations (on the page)…",
                     command=app.briefs.open_pages)
    menu.add_command(label="Check a Brief’s Quotations and Citations…",
                     command=app.briefs.check)
    recent = tk.Menu(menu, tearoff=0)
    recent.configure(postcommand=partial(app.briefs.fill_recent, recent))
    menu.add_cascade(label="Recent Briefs", menu=recent)


def _fill_database(app, menu: tk.Menu) -> None:
    menu.add_command(label="Find Opinion in Database…",
                     command=partial(stored_opinions.find, app))
    menu.add_separator()
    menu.add_command(label="Merge In Database File…",
                     command=partial(stored_opinions.merge, app))
    menu.add_command(label="Rebuild Search Index",
                     command=partial(stored_opinions.rebuild, app))
