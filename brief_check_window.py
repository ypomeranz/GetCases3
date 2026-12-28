"""The brief checker's window: the brief on the left, what was found of its
quotations and citations on the right, in the order they come.
"""

from __future__ import annotations

import bisect
import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Callable, Optional

import brief_check
import brief_later
import brief_library
import brief_quotes
import brief_report
import brief_treatment
import citation_opener
import reader_font
from brief_check import FINE, LOOK, UNSURE, WRONG
from reader_keys import bind_text_scroll_keys
from text_find import TextFinder
from view_hosts import secondary_view_host
from widgets import (
    UI,
    fit_toplevel_geometry,
    install_status_label,
    serif,
    style_ui_button,
    ui_button,
    ui_button_enable,
    ui_frame,
    ui_label,
)
from window_menus import install_window_menubar

#: Each level's color, and what is behind its words in the brief.
COLORS = {WRONG: "#b3261e", LOOK: "#9a6700", UNSURE: "#5f6673",
          FINE: "#1a7a3c"}
TINTS = {WRONG: "#fbd5d2", LOOK: "#fdeab8", UNSURE: "#e6e8ec",
         FINE: "#dcf3e2"}
#: What is shown at a time: (its name, the levels).
VIEWS = (("Problems", (WRONG, LOOK)), ("Not checked", (UNSURE,)),
         ("Matches", (FINE,)), ("Everything", (WRONG, LOOK, UNSURE, FINE)))
#: The view of what became of the cases, after those.
_LATER = len(VIEWS)


class BriefCheckWindow:
    """Checks the brief that *read* gives the text of (on another thread),
    called *name*."""

    def __init__(self, parent: tk.Misc, app, name: str,
                 read: Callable[[], str], again: bool = False) -> None:
        """*again*: the file may be changed and checked again."""
        self._app, self._name, self._read = app, name, read
        self._again = again
        self._closed = False
        self._stop = threading.Event()
        self._text_of_brief = ""
        self._line_starts = [0]
        self._report: Optional[brief_check.Report] = None
        #: What the check found, and after it what became of the cases.
        self._entries: list = []
        self._checked = 0           # how many of them are the check's
        self._view = 0

        self._win = secondary_view_host(parent, app)
        self._win.title(f"Check of {name}")
        self._win.geometry(fit_toplevel_geometry(
            self._win, 1180, 820, min_width=720, min_height=420,
            bottom_gap=72))
        self._win.minsize(720, 420)
        self._win.bind("<Destroy>", self._on_destroy)
        self._window_menubar = install_window_menubar(app, self._win)
        self._build()
        self._start()

    # -- the window ----------------------------------------------------------

    def _build(self) -> None:
        top = ui_frame(self._win)
        top.pack(fill="x", padx=12, pady=(12, 4))
        self._summary = tk.StringVar(master=self._win, value="Reading…")
        ui_label(top, size=14, weight="bold", anchor="w",
                 textvariable=self._summary).pack(side="left")
        self._views = []
        for i, (label, _levels) in reversed(list(enumerate(VIEWS))):
            button = ui_button(top, label, width=104,
                               command=lambda i=i: self._show_view(i))
            button.pack(side="right", padx=(6, 0))
            ui_button_enable(button, False)
            self._views.insert(0, button)
        # Shown once that has been looked for.
        self._views.append(ui_button(
            top, "Overruled?", width=104,
            command=lambda: self._show_view(_LATER)))

        self._bar = ttk.Progressbar(self._win, mode="indeterminate")
        self._bar.pack(fill="x", padx=12, pady=(4, 4))
        self._bar.start(30)

        bottom = ui_frame(self._win)
        bottom.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        self._save = ui_button(bottom, "Save Report…", primary=True,
                               width=128, command=self._save_report)
        self._save.pack(side="right", padx=(8, 0))
        self._run = ui_button(bottom, "Stop", width=112, command=self._halt)
        self._run.pack(side="right", padx=(8, 0))
        look = ui_button(bottom, f"{brief_later.TITLE}…", width=196)
        look.pack(side="right", padx=(8, 0))
        self._later = brief_later.LaterSearch(
            self._win, look, self._client, self._app.post_root, self._say,
            self._later_progress, self._later_changed)
        self._status = tk.StringVar(master=self._win, value="")
        install_status_label(bottom, self._status, padx=(0, 0))

        panes = tk.PanedWindow(self._win, orient="horizontal", sashwidth=7,
                               borderwidth=0, background=UI["border"])
        panes.pack(fill="both", expand=True, padx=12, pady=(4, 8))
        self._brief = self._text(panes, serif(self._win), 14)
        self._found = self._text(panes, "Segoe UI" if os.name == "nt"
                                 else "Helvetica", 16)
        self._panes = panes
        for level in (FINE, UNSURE, LOOK, WRONG):
            self._brief.tag_configure(level, background=TINTS[level])
        self._brief.tag_configure("chosen", underline=True)
        self._brief.tag_raise("chosen")
        self._finder = TextFinder(self._win, self._brief, self._brief.master)
        bind_text_scroll_keys(self._win, self._brief)
        self._style_found()

    def _text(self, panes: tk.PanedWindow, family: str, pad: int) -> tk.Text:
        """A pane of text that is read and not written in."""
        frame = ui_frame(panes)
        text = tk.Text(frame, wrap="word", padx=pad, pady=10, borderwidth=0,
                       highlightthickness=0, width=20, background=UI["window"],
                       foreground=UI["text"], state="disabled",
                       font=tkfont.Font(root=self._win, family=family,
                                        size=reader_font.size()))
        bar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        panes.add(frame, stretch="always", minsize=260, width=560)
        return text

    def _style_found(self) -> None:
        text = self._found
        base = tkfont.Font(root=self._win, font=text.cget("font"))
        family, size = base.actual("family"), reader_font.size()

        def font(points: int, *styles: str) -> tuple:
            return (family, points, *styles)

        text.configure(font=font(size - 1))
        text.tag_configure("cite", font=font(size, "bold"), spacing1=2)
        for level, color in COLORS.items():
            text.tag_configure(level, foreground=color,
                               font=font(size - 2, "bold"), spacing1=12)
            text.tag_configure(f"{level}-words", background=TINTS[level],
                               font=font(size - 1, "bold"))
        text.tag_configure("says", spacing1=3, spacing3=3)
        text.tag_configure("label", foreground=UI["muted"],
                           font=font(size - 2), spacing1=4)
        text.tag_configure("words", lmargin1=14, lmargin2=14, spacing3=3)
        text.tag_configure("link", foreground=UI["accent"],
                           font=font(size - 1), spacing1=3, spacing3=8)
        text.tag_configure("rule", font=font(3), background=UI["border"])
        text.tag_configure("chosen", background=UI["selection"])
        text.tag_lower("chosen")
        for tag, pointer in (("<Enter>", "hand2"), ("<Leave>", "")):
            text.tag_bind("link", tag,
                          lambda _e, p=pointer: text.configure(cursor=p))

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._win:
            self._closed = True
            self._stop.set()
            self._later.close()

    # -- checking ------------------------------------------------------------

    def _start(self) -> None:
        """Read the brief and check it, on a thread of its own."""
        self._stop = stop = threading.Event()
        self._save_enabled(False)
        client = self._client()
        fetcher = None
        try:
            fetcher = self._app.scholar_fetcher()
        except Exception as exc:
            print(f"[brief-check] where to look: {exc}")
        self._no_client = client is None
        threading.Thread(target=self._work, args=(stop, client, fetcher),
                         daemon=True, name="brief-check").start()

    def _client(self):
        """CourtListener's client, or None without an account.  It reads the
        settings, which is for the Tk thread to do."""
        try:
            if self._app._token_var.get().strip():
                return self._app.get_client()
        except Exception as exc:
            print(f"[brief-check] CourtListener: {exc}")
        return None

    def _work(self, stop: threading.Event, client, fetcher) -> None:
        def tell(fn: Callable, *args) -> None:
            if not stop.is_set():
                self._app.post_root(self._if_open, stop, fn, *args)

        try:
            text = self._read()
            if not text.strip():
                raise ValueError(
                    "No text was found in this file. If it is a scan, its "
                    "words must be recognized first.")
            tell(self._show_brief, text)
            brief = brief_quotes.read_brief(text)
            library = brief_library.Library(
                client, fetcher, stop.is_set,
                say=lambda said: tell(self._status.set, said))
            report = brief_check.check(
                brief, library, stopped=stop.is_set,
                progress=lambda done, total, _found: tell(
                    self._progress, done, total))
        except Exception as exc:
            tell(self._failed, exc)
            return
        # What was found by the time it was stopped is shown too.
        self._app.post_root(self._if_open, stop, self._done, report)

    def _if_open(self, stop: threading.Event, fn: Callable, *args) -> None:
        if not self._closed and stop is self._stop:
            fn(*args)

    def _show_brief(self, text: str) -> None:
        self._text_of_brief = text
        self._line_starts = [0, *(m.end() for m in re.finditer("\n", text))]
        self._fill(self._brief, lambda pane: pane.insert("end", text))
        self._summary.set("Checking the quotations and citations…")
        self._status.set("Finding the cases it cites…")

    def _progress(self, done: int, total: int) -> None:
        if str(self._bar.cget("mode")) != "determinate":
            self._bar.stop()
            self._bar.configure(mode="determinate")
        self._bar.configure(maximum=max(1, total), value=done)
        self._status.set(f"Checked {done} of {total} sources…")

    def _failed(self, exc: Exception) -> None:
        self._finished()
        self._summary.set("This brief could not be checked.")
        messagebox.showerror("Check a Brief", str(exc), parent=self._win)

    def _halt(self) -> None:
        self._stop.set()
        ui_button_enable(self._run, False)
        self._status.set("Stopping…")

    def _finished(self) -> None:
        self._bar.stop()
        self._bar.pack_forget()
        if self._again:
            self._run.configure(text="Check Again", command=self._recheck)
            ui_button_enable(self._run, True)
        else:
            self._run.pack_forget()

    def _recheck(self) -> None:
        """Read the file once more, as it may have been changed."""
        self._run.configure(text="Stop", command=self._halt)
        for button in self._views:
            ui_button_enable(button, False)
        self._later.forget()
        self._views[_LATER].pack_forget()
        self._entries, self._checked = [], 0
        self._fill(self._found, lambda _pane: None)
        self._bar.configure(mode="indeterminate", value=0)
        self._show_bar()
        self._bar.start(30)
        self._summary.set("Reading…")
        self._start()

    def _show_bar(self) -> None:
        self._bar.pack(fill="x", padx=12, pady=(4, 4), before=self._panes)

    # -- what was found ------------------------------------------------------

    def _done(self, report: brief_check.Report) -> None:
        self._report = report
        self._entries = brief_report.entries(report)
        self._checked = len(self._entries)
        self._finished()
        self._summary.set(("Stopped early. " if report.stopped else "")
                          + brief_report.summary(report))
        self._mark_brief(0)
        counts = brief_report.counts(report)
        for button, (label, levels) in zip(self._views, VIEWS):
            number = sum(counts[level] for level in levels)
            button.configure(text=f"{label} ({number})")
            ui_button_enable(button, True)
        said = [brief_report.left_out(report)]
        if self._no_client:
            said.insert(0, "Without a CourtListener account, only cases to "
                           "about 2018 can be looked up.")
        self._status.set(" ".join(filter(None, said)))
        self._save_enabled(bool(self._entries))
        self._later.take(report)
        self._show_view(0 if counts[WRONG] + counts[LOOK] else
                        1 if counts[UNSURE] else 3)

    def _mark_brief(self, first: int) -> None:
        """Color the brief where the entries from the *first* on are, and
        have a click there choose them."""
        for i, entry in enumerate(self._entries[first:], first):
            tag = f"at{i}"
            self._brief.tag_add(entry.level, *self._lines(entry))
            self._brief.tag_add(tag, *self._span(entry))
            self._brief.tag_bind(tag, "<Button-1>",
                                 lambda _e, i=i: self._choose(i, True))

    # -- what became of the cases --------------------------------------------

    def _later_progress(self, done: Optional[int], total: int) -> None:
        self._bar.pack_forget()
        if done is not None:
            self._bar.configure(mode="determinate", maximum=max(1, total),
                                value=done)
            self._show_bar()

    def _later_changed(self) -> None:
        """More is known of what became of the cases: show it."""
        for i in range(self._checked, len(self._entries)):
            self._brief.tag_delete(f"at{i}")
        del self._entries[self._checked:]
        self._entries += brief_report.later_entries(
            self._later.cases, self._later.text_of_brief)
        self._mark_brief(self._checked)
        self._save_enabled(True)
        button = self._views[_LATER]
        button.configure(
            text=f"Overruled? ({len(self._entries) - self._checked})")
        if not button.winfo_manager():
            button.pack(side="right", padx=(6, 0))
            self._show_view(_LATER)
        elif self._view == _LATER:
            top = self._found.yview()[0]
            self._show_view(_LATER)
            self._found.yview_moveto(top)

    def _write_later(self, pane: tk.Text) -> None:
        """What is said below the cases with warnings."""
        pane.insert("end", "\n" + brief_treatment.CAUTION + "\n", "says")
        for heading, names in brief_treatment.listed(self._later.cases):
            pane.insert("end", f"{heading}\n", "label")
            pane.insert("end", "".join(f"{name}\n" for name in names),
                        "words")

    # -- the two panes -------------------------------------------------------

    def _span(self, entry: brief_report.Entry) -> tuple:
        return self._place(entry.start), self._place(entry.end)

    def _lines(self, entry: brief_report.Entry) -> list:
        """What *entry* covers of each line, not the ends of the lines, whose
        color would run to the edge of the pane."""
        text, at, places = self._text_of_brief, entry.start, []
        while at < entry.end:
            stop = text.find("\n", at, entry.end)
            stop = entry.end if stop < 0 else stop
            if stop > at:
                places += [self._place(at), self._place(stop)]
            at = stop + 1
        return places

    def _place(self, at: int) -> str:
        """Where the brief's character *at* is, as the pane counts."""
        line = bisect.bisect_right(self._line_starts, at) - 1
        return f"{line + 1}.{at - self._line_starts[line]}"

    def _show_view(self, view: int) -> None:
        self._view = view
        for i, button in enumerate(self._views):
            style_ui_button(button, primary=i == view)
        shown = [(i, e) for i, e in enumerate(self._entries)
                 if self._is_in(i, view)]
        self._fill(self._found, lambda pane: self._write(pane, shown))
        self._found.yview_moveto(0)

    def _is_in(self, i: int, view: int) -> bool:
        """Whether the entry *i* is among what *view* shows."""
        if view == _LATER or i >= self._checked:
            return view == _LATER and i >= self._checked
        return self._entries[i].level in VIEWS[view][1]

    def _write(self, pane: tk.Text, shown: list) -> None:
        if not shown:
            pane.insert("end", "\nNo warnings so far.\n"
                        if self._view == _LATER and self._later.running else
                        "\nNo warnings were found.\n"
                        if self._view == _LATER else "\nNothing here.\n",
                        "label")
        for i, entry in shown:
            start = pane.index("end-1c")
            pane.insert("end", entry.title + "\n", entry.level)
            pane.insert("end", entry.cite + "\n", "cite")
            for said in entry.says:
                pane.insert("end", said + "\n", "says")
            for label, runs in (("The brief", entry.brief),
                                (f"The original, from {entry.source}",
                                 entry.original)):
                if not runs:
                    continue
                pane.insert("end", label + "\n", "label")
                for words, marked in runs:
                    pane.insert("end", words, (
                        "words", f"{entry.level}-words") if marked
                        else "words")
                pane.insert("end", "\n", "words")
            for k, citing in enumerate(entry.citing):
                self._link(pane, f"citing{i}-{k}", citing.name,
                           lambda c=citing: self._open_citing(c))
                pane.insert("end", f"\n{citing.says}\n", "label")
                for words, marked in citing.passage:
                    pane.insert("end", words, (
                        "words", f"{entry.level}-words") if marked
                        else "words")
                pane.insert("end", "\n", "words")
            self._link(pane, f"show{i}", "Show in the brief",
                       lambda i=i: self._choose(i, False))
            pane.insert("end", "      ", "link")
            self._link(pane, f"open{i}", "Open the case" if entry.citing
                       else "Open the source",
                       lambda e=entry: self._open(e))
            pane.insert("end", "\n", "link")
            pane.tag_add(f"card{i}", start, "end-1c")
            pane.insert("end", "\n", "rule")
        if self._view == _LATER:
            self._write_later(pane)
        else:
            pane.insert("end", "\n" + brief_report.CAUTION + "\n", "label")

    @staticmethod
    def _link(pane: tk.Text, tag: str, label: str,
              command: Callable[[], None]) -> None:
        pane.insert("end", label, ("link", tag))
        pane.tag_bind(tag, "<Button-1>", lambda _e: command())

    def _choose(self, i: int, in_brief: bool) -> None:
        """Bring the two sides together at one finding: chosen in the brief,
        or among the findings."""
        entry = self._entries[i]
        self._brief.tag_remove("chosen", "1.0", "end")
        self._brief.tag_add("chosen", *self._lines(entry))
        if in_brief:
            if not self._is_in(i, self._view):
                self._show_view(_LATER if i >= self._checked
                                else _LATER - 1)
            places = self._found.tag_ranges(f"card{i}")
            if places:
                # At the top, and not only just in view.
                self._found.yview(places[0])
        else:
            start, end = self._span(entry)
            self._brief.see(end)
            self._brief.see(start)
        self._found.tag_remove("chosen", "1.0", "end")
        places = self._found.tag_ranges(f"card{i}")
        if places:
            self._found.tag_add("chosen", places[0], places[1])

    def _open(self, entry: brief_report.Entry) -> None:
        citation_opener.follow_citation(
            self._app, self._win, entry.action, self._say,
            snippet=entry.cite)

    def _open_citing(self, citing: brief_report.Citing) -> None:
        self._say(f"Opening {citing.name}…")
        self._app.case_opener.courtlistener_result(citing.result,
                                                   status=self._say)

    def _say(self, text: str) -> None:
        if not self._closed:
            self._status.set(text)

    @staticmethod
    def _fill(pane: tk.Text, write: Callable[[tk.Text], None]) -> None:
        pane.configure(state="normal")
        pane.delete("1.0", "end")
        write(pane)
        pane.configure(state="disabled")

    # -- the report ----------------------------------------------------------

    def _save_enabled(self, enabled: bool) -> None:
        ui_button_enable(self._save, enabled)

    def _save_report(self) -> None:
        if self._report is None:
            return
        stem = os.path.splitext(self._name)[0]
        path = filedialog.asksaveasfilename(
            parent=self._win, title="Save Report", defaultextension=".rtf",
            filetypes=[("Rich Text (Word)", "*.rtf")],
            initialfile=f"{stem} - citation check.rtf")
        if not path:
            return
        try:
            with open(path, "w", encoding="ascii") as file:
                file.write(brief_report.to_rtf(
                    self._report, self._name, self._later.cases))
        except OSError as exc:
            messagebox.showerror("Save Report", str(exc), parent=self._win)
            return
        self._status.set(f"Saved the report to {path}")
