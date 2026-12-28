"""The dialogs of the Look Up menu.

A case or a statute by its citation, a list of citations at once, and the
English Reports by name.
"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

import citation_opener
import eng_rep
from eng_rep_window import eng_rep_name_search, open_eng_rep_case
from typed_citations import (
    citation_line_year,
    parse_citation_line,
    parse_statute_query,
)
import widgets
from widgets import (
    UI,
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    ui_button,
    ui_button_enable,
    ui_entry,
    ui_frame,
    ui_listbox,
    ui_toplevel,
)

_NO_SOURCE = "Neither Google Scholar nor CourtListener is available."
#: The most English Reports cases one search lists.
_MOST_MATCHES = 250


class LineBox:
    """A dialog with one line to type in, a button that acts on it, and what
    it has to say underneath."""

    def __init__(self, app, title: str, button: str,
                 go: Callable[["LineBox", str], None], *, hint: str,
                 prompt: str = "Citation:", width: int = 46) -> None:
        self.app = app
        self.window = tk.Toplevel(app.root)
        self.window.title(title)
        self.window.resizable(False, False)
        frame = ttk.Frame(self.window, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=prompt).grid(row=0, column=0, sticky="w")
        self._typed = tk.StringVar()
        entry = ui_entry(frame, textvariable=self._typed)
        entry.configure(width=width * 8 if widgets.CTK_AVAILABLE else width)
        entry.grid(row=0, column=1, padx=6, sticky="we")
        entry.focus_set()
        self._button = ui_button(frame, button, command=self._go,
                                 primary=True, width=84)
        self._button.grid(row=0, column=2)
        self._said = tk.StringVar(value=hint)
        ttk.Label(frame, textvariable=self._said, foreground=UI["muted"]).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))
        entry.bind("<Return>", lambda _e: self._go())
        self._act = go

    def _go(self) -> None:
        typed = self._typed.get().strip()
        if typed:
            self._act(self, typed)

    def say(self, text: str) -> None:
        try:
            self._said.set(text)
        except tk.TclError:
            pass                    # closed meanwhile

    def busy(self, on: bool) -> bool:
        """Grey the button out, or bring it back; False once closed."""
        try:
            ui_button_enable(self._button, not on)
        except tk.TclError:
            return False
        return True

    def open_statute(self, action) -> None:
        """Open the provision *action* names.  Over the main window, so that
        it outlives this one."""
        citation_opener.open_statute_action(
            self.app.root, action, self.say, app=self.app,
            on_missing=lambda m: self.app.tell_not_found(m, self.window))


def _case_sources(app) -> tuple:
    """Google Scholar's fetcher and CourtListener's client, either of them
    None where it cannot be asked.  Asked for on the Tk thread."""
    return (app.scholar_fetcher(),
            app.get_client() if app._token_var.get().strip() else None)


# -- by citation ---------------------------------------------------------------


def quick_lookup(app) -> None:
    """Quick Look Up…: a case or a statute by its citation."""
    LineBox(app, "Quick Look Up", "Open", _open_typed,
            hint="e.g.  Monroe v. Pape, 365 U.S. 167, 171   ·   "
                 "42 USC 1983(b)   ·   29 CFR 1614.105(a)")


def _open_typed(box: LineBox, typed: str) -> None:
    app = box.app
    # A statute first: "42 USC 1983" would otherwise read as volume 42 of a
    # reporter "USC", page 1983.
    statute = parse_statute_query(typed)
    if statute:
        box.open_statute(statute)
        return
    parsed = parse_citation_line(typed)
    if not parsed:
        box.say("Couldn't read that — try a reporter citation "
                "or '42 USC 1983'.")
        return
    name, cite, pin = parsed
    sources = _case_sources(app)
    if sources == (None, None):
        box.say(_NO_SOURCE)
        return
    box.busy(True)
    box.say(f"Searching {cite}…")

    def run() -> None:
        opened = app.open_cited_text(name, cite, pin, *sources,
                                        year=citation_line_year(typed))
        app.post_root(finish, opened)

    def finish(opened: bool) -> None:
        if not box.busy(False):
            return
        box.say(f"Opened {cite}." if opened else f"Not found: {cite}")
        if not opened:
            label = f"{name}, {cite}" if name else cite
            app.tell_not_found(f"No case found for {label}.", box.window)

    threading.Thread(target=run, daemon=True).start()


def statute_lookup(app) -> None:
    """Look Up Statute / Regulation / Rule…: one by its citation."""
    def go(box: LineBox, typed: str) -> None:
        statute = parse_statute_query(typed)
        if statute:
            box.open_statute(statute)
        else:
            box.say("Couldn't read that — try '42 USC 1983', "
                    "'29 CFR 1614.105(a)', 'Fed. R. Evid. 404(b)' or "
                    "'Cal. Penal Code 187'.")

    LineBox(app, "Look Up Statute / Regulation / Rule", "Look Up", go,
            width=38,
            hint="e.g.  42 USC 1983(b)   ·   Fed. R. Evid. 404(b)   ·   "
                 "Cal. Penal Code 187   ·   Fla. Stat. 776.012")


def open_citation_list(app) -> None:
    """Open Citation List…: many cases at once, one citation a line
    ("Monroe v. Pape, 365 U.S. 167, 171 (1961)"), each opened at its pin cite
    where the text shows the reporter's pages.  The lines nothing was found
    for are listed."""
    dialog = tk.Toplevel(app.root)
    dialog.title("Open Citation List")
    dialog.geometry("560x420")
    dialog.minsize(440, 320)
    frame = ttk.Frame(dialog, padding=10)
    frame.pack(fill="both", expand=True)
    ttk.Label(
        frame,
        text="One citation per line — case name optional, pin cite "
             "(page, or page and footnote) after the page number:",
        wraplength=530,
    ).pack(anchor="w")
    ttk.Label(
        frame, foreground=UI["muted"],
        text="e.g.  Monroe v. Pape, 365 U.S. 167, 171 (1961)"
             "\n       Monroe v. Pape, 365 U.S. 167, 171 n.4 (1961)",
    ).pack(anchor="w", pady=(4, 8))
    typed = tk.Text(frame, height=9, wrap="none", undo=True, relief="flat",
                    padx=8, pady=6, highlightthickness=1,
                    highlightbackground=UI["border"],
                    highlightcolor=UI["float_border"])
    typed.pack(fill="both", expand=True)
    row = ttk.Frame(frame)
    row.pack(fill="x", pady=(6, 0))
    button = ui_button(row, "Open All", lambda: go(), primary=True, width=92)
    button.pack(side="left")
    said = tk.StringVar()
    ttk.Label(row, textvariable=said, foreground=UI["muted"]).pack(
        side="left", padx=8, fill="x", expand=True)
    missed = tk.Text(frame, height=4, foreground=UI["danger"], state="disabled")

    def go() -> None:
        lines = [line.strip() for line in typed.get("1.0", "end").splitlines()
                 if line.strip()]
        if not lines:
            said.set("Nothing to open.")
            return
        sources = _case_sources(app)
        if sources == (None, None):
            said.set(_NO_SOURCE)
            return
        ui_button_enable(button, False)
        threading.Thread(target=run, args=(lines, sources),
                         daemon=True).start()

    def run(lines: list, sources: tuple) -> None:
        cited = {line: parse_citation_line(line) for line in lines}
        failures = [f"{line}   (no citation recognized)" for line in lines
                    if not cited[line]]
        lines = [line for line in lines if cited[line]]
        opened = 0
        for i, line in enumerate(lines, 1):
            name, cite, pin = cited[line]
            app.post_root(say, f"({i}/{len(lines)}) Searching {cite}…")
            if app.open_cited_text(name, cite, pin, *sources,
                                      year=citation_line_year(line)):
                opened += 1
            else:
                failures.append(line)
        app.post_root(finish, opened, failures)

    def say(text: str) -> None:
        try:
            said.set(text)
        except tk.TclError:
            pass                    # closed meanwhile

    def finish(opened: int, failures: list) -> None:
        try:
            ui_button_enable(button, True)
            missed.config(state="normal")
            missed.delete("1.0", "end")
            missed.insert("1.0", "\n".join(failures))
            missed.config(state="disabled")
            if failures:
                missed.pack(fill="x", pady=(6, 0))
            else:
                missed.pack_forget()
        except tk.TclError:
            return
        say(f"Opened {opened} of {opened + len(failures)}; "
            f"{len(failures)} not found:" if failures
            else f"Opened all {opened} citation(s).")


# -- the English Reports by name ---------------------------------------------------


def find_eng_rep(query: str) -> tuple[list, str]:
    """The English Reports cases answering *query*, a name or an E.R.
    citation, and what to say of them."""
    cited = eng_rep.ER_CITE_RE.search(query)
    if cited:
        vol, page = int(cited.group(1)), int(cited.group(2))
        cases = eng_rep.lookup(vol, page)
        return cases, (f"{len(cases)} case(s) at {vol} E.R. {page}." if cases
                       else f"{vol} Eng. Rep. {page} isn't in the index.")
    cases = eng_rep_name_search(query, _MOST_MATCHES)
    if not cases:
        note = ("No matching English Reports case."
                if eng_rep.is_available() else
                "The English Reports index isn't available.")
    elif len(cases) == _MOST_MATCHES:
        note = (f"Showing the best {_MOST_MATCHES} matches — add a word to "
                "narrow.")
    else:
        note = f"{len(cases)} matches." if len(cases) > 1 else "1 match."
    return cases, note


def search_eng_rep(app) -> None:
    """Search English Reports…: every decent match, where Spotlight shows
    its one sure one.  It stays up when a case is opened, for the next
    search."""
    dialog = ui_toplevel(app.root)
    ensure_modern_ttk_styles(dialog)
    dialog.title("Search English Reports")
    dialog.geometry(fit_toplevel_geometry(dialog, 720, 460,
                                          min_width=520, min_height=300))
    dialog.minsize(520, 300)

    top = ui_frame(dialog)
    top.pack(fill="x", padx=14, pady=(12, 0))
    typed = tk.StringVar()
    entry = ui_entry(top, textvariable=typed)
    entry.pack(side="left", fill="x", expand=True)
    search_button = ui_button(top, "Search", primary=True, width=92)
    search_button.pack(side="left", padx=(8, 0))

    listing = ui_listbox(dialog, pady=(10, 8))
    row = ui_frame(dialog)
    row.pack(fill="x", padx=14, pady=(0, 12))
    open_button = ui_button(row, "Open", primary=True, width=92)
    open_button.pack(side="right")
    said = tk.StringVar(
        value="Case name (e.g. Hadley v Baxendale) or citation "
              "(156 Eng. Rep. 145).")
    install_status_label(row, said, padx=(0, 10))

    listed: "list[eng_rep.ERCase]" = []
    asked = 0                       # a search a later one overtook is dropped

    def search(_event=None) -> None:
        nonlocal asked
        query = typed.get().strip()
        if not query:
            return
        asked += 1
        said.set("Searching…")
        threading.Thread(target=run, args=(query, asked), daemon=True).start()

    def run(query: str, number: int) -> None:
        try:
            cases, note = find_eng_rep(query)
        except Exception as exc:
            cases, note = [], f"Search failed: {exc}"
        app.post_root(show, cases, note, number)

    def show(cases: list, note: str, number: int) -> None:
        if number != asked or not listing.winfo_exists():
            return
        listed[:] = cases
        listing.delete(0, "end")
        for case in cases:
            listing.insert(
                "end", f"{case.name}  ·  {case.er_cite}  ·  {case.neutral}")
        if cases:
            listing.selection_set(0)
        said.set(note)

    def open_selected(_event=None) -> None:
        chosen = listing.curselection()
        if chosen and listed:
            # Over the main window, so that it outlives this one.
            open_eng_rep_case(app.root, listed[chosen[0]],
                              app._status_var.set, app=app)

    search_button.configure(command=search)
    open_button.configure(command=open_selected)
    entry.bind("<Return>", search)
    listing.bind("<Double-Button-1>", open_selected)
    listing.bind("<Return>", open_selected)
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    entry.focus_set()
