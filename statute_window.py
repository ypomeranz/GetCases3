"""The window a statute, regulation, federal rule or constitutional provision
is read in."""

from __future__ import annotations

import re
import threading
import tkinter as tk
import webbrowser
from tkinter import font as tkfont, ttk
from typing import Optional

import citation_opener
import constitution
import ecfr
import fed_rules
import federal_register
import reader_font
import rtf_output
import state_statutes
import statutes_at_large
import us_code
import widgets
from bookmarks import toggle_bookmark
from export_dialogs import save_rtf
from reader_keys import accel_sequences, bind_text_scroll_keys
from reading_cache import json_ready
from rtf_output import dump_statute_rtf, rtf_escape
from smart_quotes import educate_quotes
from statute_sources import STATUTE_SOURCES
from statute_tables import (
    COLUMNS_SHARE,
    long_heading,
    table_limits,
    table_lines,
    table_stops,
)
from text_find import TextFinder
from view_hosts import secondary_view_host
from widgets import (
    UI,
    ensure_modern_ttk_styles,
    install_status_label,
    serif,
    ui_button,
    ui_checkbox,
    ui_frame,
)
from window_menus import install_window_menubar


# Cross-references in the U.S. Code's own style: "section 3142(f) of
# title 18", "section 102 of this title" (resolved against the open doc).
_USC_XREF_RE = re.compile(
    r"\bsections?\s+(\d+[a-zA-Z0-9]*(?:[-–—]\d+[a-zA-Z0-9]*)?)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
    r"\s+of\s+(?:[Tt]itle\s+(\d{1,2})|this\s+title)",
    re.IGNORECASE,
)
# Bare section references inside a C.F.R. provision ("§ 1614.106(a)"),
# resolved against the open title.
_CFR_SECREF_RE = re.compile(
    r"§§?\s*(\d+[a-zA-Z]?\.\d+[a-zA-Z0-9]*)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
)


class StatuteWindow:
    """
    Reader for a statute or regulation section — U.S. Code from the
    Office of the Law Revision Counsel (uscode.house.gov) or C.F.R. from
    the eCFR (www.ecfr.gov).  Both sources are parsed into the same
    (kind, indent, text) stream, so one window serves both.

    C.F.R. formatting follows eCFR's own ``indent-N`` and inline emphasis
    markup.  Other sources use the shared statutory hierarchy: subdivision
    headings and inline enumerators are bold, and every nesting level has a
    hanging indent so wrapped lines align under their text.  When the citation
    that opened the window pin-cites a subdivision ("§ 922(g)(1)"), the view
    scrolls there and flashes it.  Source credit is shown small below the text;
    long editorial/statutory notes sit behind a toggle.
    """

    def __init__(
        self, parent: tk.Misc, doc, highlight: tuple = (), *, app=None,
    ) -> None:
        self._app = app
        self._doc = doc
        self._highlight = tuple(highlight)
        self._has_notes = any(
            entry and str(entry[0]).startswith("note")
            for entry in doc.paras
        )
        self._neighbors: tuple = (None, None)
        self._link_actions: dict[str, tuple[str, str]] = {}
        self._link_n = 0
        # Each table on show: its tag → its lines, margin, font and cell
        # limits, and how it is set out now: its column stops, and whether
        # they fit the window.
        self._tables: dict[str, tuple] = {}
        self._table_fit: dict[str, tuple[list[int], bool]] = {}
        # A U.S. Code unit's table of contents shown in place of the section
        # (us_code.UscUnit), and the section it was reached from.
        self._unit = None
        self._unit_from = ""
        self._win = secondary_view_host(parent, app)
        ensure_modern_ttk_styles(self._win)
        self._win.title(f"{doc.label} — {doc.source_name}")
        self._win.geometry("760x640")
        self._win.minsize(440, 280)
        self._base_size = reader_font.size()
        self._window_menubar = install_window_menubar(app, self._win)
        self._build_ui()
        self._render()
        self._refresh_neighbors()
        self._win.document_viewer = self
        self._touch_bookmark()

    # ------------------------------------------------------------------
    # Bookmarks
    # ------------------------------------------------------------------

    def _bookmark_noun(self) -> str:
        kind = getattr(self._doc, "kind", "")
        if kind == "rule":
            return "rule"
        if kind == "const":
            return "provision"
        return "statute"

    def bookmark_descriptor(self) -> Optional[dict]:
        """This section's bookmark record, with a local copy of the parsed
        text so it reopens offline (section navigation is disabled there)."""
        if self._app is None:
            return None
        doc = self._doc
        try:
            local = {
                "paras": json_ready([list(p) for p in doc.paras]),
                "para_styles": json_ready(
                    getattr(doc, "para_styles", []),
                ),
                "site_formatting": bool(
                    getattr(doc, "site_formatting", False),
                ),
                "url": doc.url,
                "key_url": getattr(doc, "key_url", ""),
                "kind": doc.kind,
                "title": getattr(doc, "title", ""),
                "set_key": getattr(doc, "set_key", None),
                "label": doc.label,
                "source_name": doc.source_name,
                "source_note": doc.source_note,
                "bluebook_cite": doc.bluebook_cite(),
                # where a U.S. Code section sits, for its breadcrumb bar
                "crumbs": [list(c) for c in getattr(doc, "crumbs", [])],
            }
        except Exception as exc:
            print(f"[statute] keeping the section: {exc}")
            return None
        # A U.S. Code section is filed under its OLRC address even when its
        # text came from Cornell's copy, so it is one bookmark either way.
        return {
            "key": f"statute:{getattr(doc, 'key_url', '') or doc.url}",
            "label": doc.label,
            "noun": self._bookmark_noun(),
            "payload": {"type": "statute", "doc": local},
        }

    def toggle_bookmark(self) -> None:
        toggle_bookmark(self)

    def _touch_bookmark(self) -> None:
        if hasattr(self._app, "bookmarks"):
            doc = self._doc
            self._app.bookmarks.touch(
                f"statute:{getattr(doc, 'key_url', '') or doc.url}")

    def _toggle_source_bar_from_menu(self) -> None:
        """Apply the Window menu's "Show Source Bar" checkbutton, which Tk has
        already flipped in _source_bar_var by the time this runs."""
        self._apply_source_bar_visibility()

    def _apply_source_bar_visibility(self) -> None:
        """Show or hide the source display to match _source_bar_var, leaving
        the § navigation buttons on the right in place."""
        bar = getattr(self, "_source_bar", None)
        if bar is None:
            return
        try:
            if self._source_bar_var.get():
                bar.pack(side="left", fill="x", expand=True)
            else:
                bar.pack_forget()
        except tk.TclError:
            pass

    def _build_ui(self) -> None:
        win = self._win
        muted_style = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        entry_style = "Modern.TEntry" if widgets.CTK_AVAILABLE else "TEntry"
        top = ui_frame(win)
        top.pack(fill="x", padx=12, pady=(12, 0))
        # The source display (label + read-only URL) sits in its own frame so
        # the Window menu's "Show Source Bar" toggle can hide it while leaving
        # the § navigation buttons in place.  Hidden by default.
        self._source_bar = ui_frame(top)
        self._source_bar_var = tk.BooleanVar(value=False)
        self._win._source_bar_control = self
        ttk.Label(self._source_bar, text="Source",
                  style=muted_style).pack(side="left")
        self._src_var = tk.StringVar(value=self._doc.url)
        ttk.Entry(self._source_bar, textvariable=self._src_var,
                  state="readonly", style=entry_style).pack(
            side="left", fill="x", expand=True, padx=(8, 8)
        )
        ui_button(
            top, "Open in Browser",
            command=lambda: webbrowser.open(self._current_url()), width=132,
        ).pack(side="right")
        self._next_btn = ui_button(
            top, "Next § ▶", width=88, command=lambda: self._go_neighbor(1),
        )
        self._next_btn.pack(side="right", padx=(6, 8))
        self._prev_btn = ui_button(
            top, "◀ Prev §", width=88, command=lambda: self._go_neighbor(0),
        )
        self._prev_btn.pack(side="right")
        for b in (self._next_btn, self._prev_btn):
            try:
                b.configure(state="disabled")
            except tk.TclError:
                pass

        # Where a U.S. Code section sits in the Code — "Title 42 › Chapter 21
        # › Subchapter I › § 1983" — each unit above it opening its table of
        # contents here (_show_unit).  Packed by _update_crumbs when there
        # is a trail to show.
        self._crumb_bar = ui_frame(win)
        win.bind("<Alt-Up>", lambda _e: self._go_up() or "break")

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=(12, 4), pady=4)
        self._text_frame = frame
        s = self._base_size
        fam = serif(win)
        self._fonts = {
            "base": tkfont.Font(family=fam, size=s),
            "bold": tkfont.Font(family=fam, size=s, weight="bold"),
            "italic": tkfont.Font(family=fam, size=s, slant="italic"),
            "bolditalic": tkfont.Font(
                family=fam, size=s, weight="bold", slant="italic",
            ),
            "sechead": tkfont.Font(family=fam, size=s + 2, weight="bold"),
            "small": tkfont.Font(family=fam, size=max(s - 2, 8)),
            "smallbold": tkfont.Font(family=fam, size=max(s - 2, 8),
                                     weight="bold"),
        }
        txt = tk.Text(frame, wrap="word", font=self._fonts["base"],
                      padx=14, pady=10, relief="flat", borderwidth=0,
                      highlightthickness=0, background=UI["window"],
                      foreground=UI["text"],
                      selectbackground=UI["selection"],
                      selectforeground=UI["text"])
        self._text = txt
        self._apply_leading()
        txt.bind("<Configure>", lambda _e: self._fit_tables(), add="+")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        self._hsb = ttk.Scrollbar(frame, orient="horizontal",
                                  command=txt.xview)
        txt.configure(xscrollcommand=self._on_xscroll)

        txt.tag_configure("sechead", font=self._fonts["sechead"],
                          spacing1=4, spacing3=12)
        txt.tag_configure("headline", font=self._fonts["bold"], spacing1=8)
        txt.tag_configure("enum", font=self._fonts["bold"])
        txt.tag_configure("inline-bold", font=self._fonts["bold"])
        txt.tag_configure("inline-italic", font=self._fonts["italic"])
        txt.tag_configure(
            "inline-bolditalic", font=self._fonts["bolditalic"],
        )
        txt.tag_configure("credit", font=self._fonts["small"],
                          foreground=UI["muted"], spacing1=14)
        txt.tag_configure("notehead", font=self._fonts["bold"],
                          foreground=UI["muted"], spacing1=14)
        txt.tag_configure("notebody", font=self._fonts["small"],
                          foreground=UI["muted"])
        txt.tag_configure("tablehead", font=self._fonts["bold"])
        txt.tag_configure("notetablehead", font=self._fonts["smallbold"])
        for i in range(7):
            is_cfr = self._doc.kind == "cfr"
            if is_cfr:
                # Match eCFR's .indent-N rule: each level adds 32 px, with
                # the marker hanging 40 px left of wrapped paragraph text.
                txt.tag_configure(
                    f"ind{i}", lmargin1=22 + 32 * i,
                    lmargin2=62 + 32 * i, spacing3=6,
                )
            else:
                margin = 10 + 26 * i
                txt.tag_configure(
                    f"ind{i}", lmargin1=margin,
                    lmargin2=margin + 22, spacing3=6,
                )
        txt.tag_configure("jumpflash", background="#ffe58a")
        # the section a table of contents was opened from
        txt.tag_configure("herebg", background=UI["here"])
        txt.tag_configure("citelink", foreground=UI["accent"])
        txt.tag_bind("citelink", "<Enter>",
                     lambda _e: txt.config(cursor="hand2"))
        txt.tag_bind("citelink", "<Leave>",
                     lambda _e: txt.config(cursor=""))
        self._finder = TextFinder(win, txt, frame)
        bind_text_scroll_keys(win, txt)

        btns = ui_frame(win)
        btns.pack(fill="x", padx=12, pady=(2, 10))
        ui_button(btns, "A−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(
            btns, "A+", width=42,
            command=lambda: self._zoom(+1)).pack(side="left", padx=(6, 10))
        self._notes_var = tk.BooleanVar(value=False)
        self._notes_btn = ui_checkbox(
            btns, "Show notes", self._notes_var, self._render,
        )
        self._notes_btn.pack(side="left", padx=(0, 8))
        if not self._has_notes:
            self._notes_btn.configure(state="disabled")
        ui_button(btns, "Copy + Cite", primary=True, width=110,
                  command=self._copy_cite).pack(side="right", padx=(6, 0))
        ui_button(btns, "Export RTF…", width=120,
                  command=self._export_rtf).pack(side="right")
        # Status doubles as the provenance note until an action overwrites it
        self._status_var = tk.StringVar(value=self._doc.source_note)
        install_status_label(btns, self._status_var)
        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            win.bind(seq, lambda _e: self._zoom(-1))
        txt.bind(
            "<Control-MouseWheel>",
            lambda e: self._zoom(+1 if e.delta > 0 else -1) or "break",
        )
        txt.bind("<Control-Button-4>", lambda _e: self._zoom(+1) or "break")
        txt.bind("<Control-Button-5>", lambda _e: self._zoom(-1) or "break")
        # Ctrl-C copies with the Bluebook citation appended, pin-cited to
        # the selection's subdivision (the plain default copy is
        # suppressed); the find bar's entry keeps native copy since this
        # is bound to the text widget only.
        for seq in accel_sequences("c"):
            try:
                txt.bind(seq, lambda _e: self._copy_cite() or "break")
            except tk.TclError:
                pass  # modifier not supported on this platform

    _ENUM_LEAD_RE = re.compile(
        r"((?:\((?:\d{1,3}[A-Za-z]{0,2}|[a-zA-Z]{1,4})\)\s*)+)")

    def _render(self) -> None:
        for tag in self._tables:
            self._text.tag_delete(tag)
        self._tables = {}
        self._table_fit = {}
        if self._unit is not None:
            self._render_unit()
            return
        txt = self._text
        txt.config(state="normal")
        txt.delete("1.0", "end")
        table_tag = ""      # the table the paragraphs are running through
        show_notes = self._notes_var.get()
        path: list[str] = []
        target = list(self._highlight)
        target_pos: Optional[str] = None
        # (position, enumerator path) per enumerated paragraph, for the
        # pin-cite jump and for citing a selection in _copy_cite
        self._anchors: list[tuple[str, tuple]] = []
        # Provisions of the Constitution linked already: each only once.
        self._const_linked: set[str] = set()
        # The U.S. Code keeps the OLRC page's own indentation, which follows
        # the printed Code ("(2)" flush with "(d)(1)"), so an indent is not a
        # depth there: each paragraph's subdivision is read from the page's
        # layout instead — flush text included, so a selection in it cites
        # the subdivision it belongs to.
        usc_paths = (
            us_code.statute_paths(self._doc.paras)
            if self._doc.kind == "usc" else None
        )
        para_styles = getattr(self._doc, "para_styles", [])
        site_formatting = bool(
            self._doc.kind == "cfr"
            and getattr(self._doc, "site_formatting", False)
        )
        for para_index, (kind, ind, text) in enumerate(self._doc.paras):
            if kind not in us_code.TABLE_KINDS:
                table_tag = ""
            if kind.startswith("note") and not show_notes:
                continue
            styles = (
                para_styles[para_index]
                if para_index < len(para_styles) else []
            )
            if not site_formatting:
                text = educate_quotes(text)
            indtag = f"ind{min(ind, 6)}"
            # Track the enumerator path: a paragraph at indent level N
            # replaces the path from depth N down.
            m = self._ENUM_LEAD_RE.match(text) if kind in ("body", "head") \
                else None
            lead = m.group(1) if m else ""
            if usc_paths is not None:
                if kind in ("body", "head", "table", "table-head"):
                    para_path = usc_paths[para_index]
                    self._anchors.append((txt.index("end-1c"), para_path))
                    if (target and target_pos is None and para_path
                            and list(para_path[:len(target)]) == target):
                        target_pos = txt.index("end-1c")
            elif lead:
                # One eCFR <P> can open several nested levels separated by
                # heading dashes, e.g. "(b) ...—(1) ..." or
                # "(v) ...—(A) ...—(1) ...".  Use the same structural reading
                # as the parser so pin-cite jumps and Copy + Cite retain the
                # complete subdivision path, not just the first marker.
                enums = (
                    ecfr._structural_enums(text)
                    if self._doc.kind == "cfr"
                    else re.findall(r"\(([^)]+)\)", lead)
                )
                path[ind:] = enums
                self._anchors.append((txt.index("end-1c"), tuple(path)))
                if (target and target_pos is None
                        and path[:len(target)] == target):
                    target_pos = txt.index("end-1c")
            if kind == "sechead":
                txt.insert("end", text + "\n", ("sechead",))
            elif kind == "head":
                # Constitution citations pin a section of an article/amendment
                # ("art. I, § 8"); jump to and flash that "Section N." heading.
                if (self._doc.kind == "const" and target and target_pos is None):
                    mh = re.match(r"Section\s+(\d+)", text)
                    if mh and mh.group(1) == target[0]:
                        target_pos = txt.index("end-1c")
                txt.insert("end", text + "\n", ("headline", indtag))
            elif kind == "body":
                if site_formatting:
                    para_start = txt.index("end-1c")
                    self._insert_refs(text, (indtag,))
                    for start, end, style in styles:
                        if style not in ("bold", "italic", "bolditalic"):
                            continue
                        try:
                            start_i, end_i = int(start), int(end)
                        except (TypeError, ValueError):
                            continue
                        if 0 <= start_i < end_i <= len(text):
                            txt.tag_add(
                                f"inline-{style}",
                                f"{para_start}+{start_i}c",
                                f"{para_start}+{end_i}c",
                            )
                elif lead:
                    txt.insert("end", lead.rstrip() + " ",
                               ("enum", indtag))
                    self._insert_refs(text[len(lead):].lstrip(), (indtag,))
                else:
                    self._insert_refs(text, (indtag,))
                txt.insert("end", "\n", (indtag,))
            elif kind == "credit":
                # The source-credit parenthetical carries the Statutes at Large
                # (and Pub. L.) cites — link them like the notes do.
                self._insert_refs(text, ("credit",))
                txt.insert("end", "\n", ("credit",))
            elif kind == "note-head":
                txt.insert("end", text + "\n", ("notehead",))
            elif kind == "note-body":
                self._insert_refs(text, ("notebody", indtag))
                txt.insert("end", "\n", ("notebody", indtag))
            elif kind in us_code.TABLE_KINDS:
                table_tag = table_tag or self._add_table(para_index, indtag)
                note = kind.startswith("note")
                head = kind.endswith("head")
                cells = text.split("\t")
                for line in ([cells] if head else table_lines(
                        cells, self._tables[table_tag][3])):
                    # A line of one cell (a caption, a note under the table)
                    # is text at the table's margin, not the start of its
                    # columns; so is a heading too long for them.
                    tags = [indtag if len(line) == 1
                            or (head and long_heading(line)) else table_tag]
                    if note:
                        tags.append("notebody")
                    if head:
                        tags.append("notetablehead" if note else "tablehead")
                    # The space keeps cells apart wherever a tab falls: such
                    # a heading's can end just short of the next stop.
                    self._insert_refs(" \t".join(line), tuple(tags))
                    txt.insert("end", "\n", tuple(tags))
        self._fit_tables()
        txt.config(state="disabled")
        self._finder.refresh()
        self._update_crumbs()
        if target_pos:
            txt.see(target_pos)
            txt.tag_add("jumpflash", f"{target_pos} linestart",
                        f"{target_pos} lineend")
            self._win.after(
                1800,
                lambda: txt.tag_remove("jumpflash", "1.0", "end"),
            )

    # ------------------------------------------------------------------
    # Tables
    # ------------------------------------------------------------------

    def _add_table(self, first: int, indtag: str) -> str:
        """Register the table whose first row is paragraph *first*, set at
        *indtag*'s margin, and name the tag that sets out its columns."""
        rows = []
        for kind, _ind, text in self._doc.paras[first:]:
            if kind not in us_code.TABLE_KINDS:
                break
            rows.append((kind.endswith("head"), text.split("\t")))
        limits = table_limits(rows)
        lines = [(head, line) for head, cells in rows for line
                 in ([cells] if head else table_lines(cells, limits))]
        note = self._doc.paras[first][0].startswith("note")
        tag = f"table-{first}"
        self._tables[tag] = (
            lines, int(self._text.tag_cget(indtag, "lmargin1")),
            self._fonts["small" if note else "base"], limits)
        return tag

    def _fit_tables(self) -> None:
        """Set each table's columns for the window as it now is: the last
        wraps where there is room for it.  A table too wide for that keeps its
        columns and runs on past the window's edge, for the scrollbar under
        the text: wrapped, a figure would lose the column that says what it
        is, and a lost column is worse than a scroll."""
        txt = self._text
        room = txt.winfo_width() * COLUMNS_SHARE
        for tag, (rows, margin, font, _limits) in self._tables.items():
            stops = table_stops(rows, font.measure, margin)
            fits = not stops or stops[-1] <= room
            if self._table_fit.get(tag) == (stops, fits):
                continue    # a window being dragged asks many times over
            self._table_fit[tag] = (stops, fits)
            txt.tag_configure(
                tag, tabs=tuple(stops) or "", lmargin1=margin,
                lmargin2=stops[-1] if stops else margin + 22,
                wrap="word" if fits else "none", spacing3=3)

    def _on_xscroll(self, first: str, last: str) -> None:
        """The horizontal scrollbar, under the text only while there is
        something to scroll to: a table wider than the window."""
        self._hsb.set(first, last)
        needed = float(first) > 0 or float(last) < 1
        if needed != bool(self._hsb.winfo_manager()):
            if needed:
                self._hsb.pack(side="bottom", fill="x", before=self._text)
            else:
                self._hsb.pack_forget()

    # ------------------------------------------------------------------
    # The Code above a U.S. Code section
    # ------------------------------------------------------------------

    def _doc_section(self) -> str:
        """The number of the U.S. Code section ("1983") or federal rule
        ("12") on show, also for one reopened from a bookmark."""
        section = getattr(self._doc, "section", "")
        if section:
            return str(section)
        label = str(getattr(self._doc, "label", ""))
        if self._doc.kind == "rule":
            return label.rsplit(" ", 1)[-1] if " " in label else ""
        return label.split("§", 1)[1].strip() if "§" in label else ""

    def _contents_source(self):
        """The module whose tables of contents this window shows: the U.S.
        Code's (us_code), the C.F.R.'s (ecfr) or the federal rules'
        (fed_rules) — each offers load_unit, open_unit_entry and
        load_section."""
        return {"rule": fed_rules, "cfr": ecfr}.get(self._doc.kind, us_code)

    #: What the whole of each source is called, in a message.
    _CONTENTS_WHOLE = {"rule": "rules", "cfr": "C.F.R."}

    def _current_url(self) -> str:
        return self._unit.url if self._unit is not None else self._doc.url

    def _update_crumbs(self) -> None:
        """Show where the section or unit on show sits in the Code, or the
        rule in its set: the units above it, each a link to its table of
        contents, then itself.  Hidden for anything else."""
        bar = self._crumb_bar
        for child in bar.winfo_children():
            child.destroy()
        rules = self._doc.kind == "rule"
        if self._unit is not None:
            crumbs, here = self._unit.crumbs, self._unit.label
        elif (self._doc.kind in ("usc", "rule", "cfr")
              and getattr(self._doc, "crumbs", None)):
            crumbs = self._doc.crumbs
            here = (f"Rule {self._doc_section()}" if rules
                    else f"§ {self._doc_section()}")
        else:
            bar.pack_forget()
            return
        muted = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        for granule, label in crumbs:
            link = ttk.Label(bar, text=us_code.crumb_label(label)
                             if self._doc.kind == "usc" else label,
                             style="Link.TLabel", cursor="hand2")
            link.bind("<Button-1>",
                      lambda _e, g=granule: self._show_unit(g))
            link.pack(side="left")
            ttk.Label(bar, text="  ›  ", style=muted).pack(side="left")
        ttk.Label(bar, text=here).pack(side="left")
        bar.pack(fill="x", padx=16, pady=(8, 0), before=self._text_frame)

    def _go_up(self) -> None:
        """Alt+Up: the table of contents of the unit one level up."""
        crumbs = (self._unit.crumbs if self._unit is not None
                  else getattr(self._doc, "crumbs", None)
                  if self._doc.kind in ("usc", "rule", "cfr") else None)
        if crumbs:
            self._show_unit(crumbs[-1][0])

    def _show_unit(self, granule: str) -> None:
        """Replace the text with a unit's table of contents, fetched in the
        background, marking the section it was reached from."""
        if self._unit is None:
            self._unit_from = self._doc_section()
        self._status_var.set("Loading the table of contents…")
        source = self._contents_source()
        whole = self._CONTENTS_WHOLE.get(self._doc.kind, "Code")

        def run() -> None:
            try:
                unit = source.load_unit(granule)
            except Exception as exc:
                self._post_status(f"Could not load that part of the "
                                  f"{whole}: {exc}")
                return
            try:
                self._win.after(0, self._open_unit, unit)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _post_status(self, message: str) -> None:
        try:
            self._win.after(0, self._status_var.set, message)
        except tk.TclError:
            pass

    def _open_unit(self, unit) -> None:
        self._unit = unit
        kind = getattr(unit, "kind", "usc")
        rules = kind == "rule"
        if kind == "cfr":
            name = (f"{unit.title} C.F.R." if unit.granule == unit.title
                    else f"{unit.title} C.F.R. {unit.label}")
        elif not rules:
            name = f"{unit.title} U.S.C. {unit.label}"
        elif unit.granule == unit.title:
            name = unit.heading             # "Federal Rules of Civil Procedure"
        else:
            name = f"{fed_rules.RULESETS[unit.title][0]} {unit.label}"
        self._win.title(f"{name} — {self._doc.source_name}")
        self._src_var.set(unit.url)
        self._notes_btn.configure(state="disabled")
        for button in (self._prev_btn, self._next_btn):
            button.configure(state="disabled")
        count = sum(1 for e in unit.entries if e.kind == "section")
        noun = "rule" if rules else "section"
        self._status_var.set(
            f"{unit.heading} — {count} {noun}{'s' if count != 1 else ''}"
            if count else unit.heading)
        self._render()

    def _render_unit(self) -> None:
        """A unit's table of contents: its heading, then its entries — the
        groups it is divided into, each unit or section a link that opens
        here — with the section it was reached from marked."""
        unit = self._unit
        txt = self._text
        txt.config(state="normal")
        txt.delete("1.0", "end")
        self._anchors = []
        txt.insert("end", unit.heading + "\n", ("sechead",))
        here: Optional[str] = None
        for index, entry in enumerate(unit.entries):
            indtag = f"ind{min(entry.depth, 6)}"
            if entry.kind == "group":
                txt.insert("end", entry.label + "\n", ("headline", indtag))
                continue
            start = txt.index("end-1c")
            if entry.kind == "section":
                action = ("usc-sec", f"{unit.title}:{entry.section}")
            else:
                action = ("usc-unit", str(index))
            txt.insert("end", entry.label,
                       ("enum", indtag, "citelink", self._new_link(action)))
            tail = f"  {entry.heading}" if entry.heading else ""
            if entry.kind == "unit" and entry.first_section:
                tail += f"  (§ {entry.first_section} et seq.)"
            txt.insert("end", tail + "\n", (indtag,))
            if (entry.kind == "section" and self._unit_from
                    and entry.section.lower() == self._unit_from.lower()):
                here = start
        if unit.partial:
            txt.insert("end", "More follows — open this part of the Code "
                              "in your browser for the rest.\n", ("credit",))
        if not unit.entries:
            host = getattr(unit, "host", "uscode.house.gov")
            whole = self._CONTENTS_WHOLE.get(getattr(unit, "kind", "usc"),
                                             "Code")
            txt.insert("end", f"{host} lists no contents for this "
                              f"part of the {whole}.\n", ("credit",))
        txt.config(state="disabled")
        self._finder.refresh()
        self._update_crumbs()
        if here:
            txt.tag_add("herebg", f"{here} linestart", f"{here} lineend")
            txt.see(here)
        else:
            txt.yview_moveto(0.0)

    def _open_section_here(self, title: str, section: str) -> None:
        """A section (or rule) chosen from a table of contents, shown in this
        window."""
        source = self._contents_source()
        self._status_var.set(
            f"Fetching {fed_rules.spec_label(f'{title}:{section}:')}…"
            if source is fed_rules
            else f"Fetching {title} C.F.R. § {section}…" if source is ecfr
            else f"Fetching {title} U.S.C. § {section}…")

        def run() -> None:
            try:
                doc = source.load_section(title, section)
            except Exception as exc:
                self._post_status(str(exc))
                return
            try:
                self._win.after(0, self._load_doc, doc)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _open_unit_entry(self, index: int) -> None:
        """A unit chosen from a table of contents, its own contents shown
        here."""
        parent = self._unit
        if parent is None or not (0 <= index < len(parent.entries)):
            return
        entry = parent.entries[index]
        self._status_var.set(f"Loading {entry.label}…")
        source = self._contents_source()

        def run() -> None:
            try:
                unit = source.open_unit_entry(entry, parent)
            except Exception as exc:
                self._post_status(f"Could not open {entry.label}: {exc}")
                return
            try:
                self._win.after(0, self._open_unit, unit)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _insert_refs(self, text: str, tags: tuple) -> None:
        """Insert paragraph text, linking citations to other U.S. Code /
        C.F.R. provisions — explicit citations plus the document's own
        cross-reference style ("section 102 of title 5"; "§ 1614.106")."""
        refs: list[tuple[int, int, str, str]] = []
        for m in us_code.USC_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "usc", us_code.cite_spec(m)))
        for m in ecfr.CFR_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "cfr", ecfr.cite_spec(m)))
        for m in fed_rules.RULE_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "rule", fed_rules.cite_spec(m)))
        for m in constitution.CONST_CITE_RE.finditer(text):
            # Its citations, not a mention of "the First Amendment"; each
            # provision linked the first time only (see the loop below).
            if constitution.is_citation(m.group(0)):
                refs.append((m.start(), m.end(), "const",
                             constitution.cite_spec(m)))
        for c in state_statutes.iter_cites(text):
            kind, value = state_statutes.action_for(c)
            refs.append((c.start, c.end, kind, value))
        for m in statutes_at_large.STAT_CITE_RE.finditer(text):
            url = statutes_at_large.url_for(m)
            if url:  # Statutes at Large → free GovInfo scan (in-app PDF viewer)
                refs.append((m.start(), m.end(), "statpdf", url))
        for m in federal_register.FR_CITE_RE.finditer(text):
            url = federal_register.url_for(m)
            if url:
                refs.append((m.start(), m.end(), "frpdf", url))
        if self._doc.kind == "usc":
            for m in _USC_XREF_RE.finditer(text):
                title = m.group(3) or self._doc.title
                section = (m.group(1).replace("–", "-").replace("—", "-"))
                subs = re.findall(r"\(([^)]+)\)", m.group(2) or "")
                refs.append((m.start(), m.end(), "usc",
                             f"{title}:{section}:{','.join(subs)}"))
        elif self._doc.kind == "cfr":
            for m in _CFR_SECREF_RE.finditer(text):
                subs = re.findall(r"\(([^)]+)\)", m.group(2) or "")
                refs.append((m.start(), m.end(), "cfr",
                             f"{self._doc.title}:{m.group(1)}:"
                             f"{','.join(subs)}"))
        elif self._doc.kind == "rule":
            # A bare "Rule 801" on a federal-rules page means a rule in the
            # same set (e.g. FRE 801 → fre:801).  Qualified forms ("Fed. R.
            # Evid. 801") are caught above and win the overlap.
            for m in fed_rules.BARE_RULE_RE.finditer(text):
                refs.append((m.start(), m.end(), "rule",
                             fed_rules.bare_rule_spec(m, self._doc.set_key)))
        refs.sort(key=lambda r: (r[0], -r[1]))
        txt = self._text
        pos = 0
        linked = getattr(self, "_const_linked", None)
        if linked is None:
            linked = self._const_linked = set()
        for start, end, kind, spec in refs:
            if start < pos:
                continue  # overlapping match — first/longest wins
            if start > pos:
                txt.insert("end", text[pos:start], tags)
            if kind == "const" and spec in linked:
                txt.insert("end", text[start:end], tags)
            else:
                if kind == "const":
                    linked.add(spec)
                ltags = tags + ("citelink", self._new_link((kind, spec)))
                txt.insert("end", text[start:end], ltags)
            pos = end
        if pos < len(text):
            txt.insert("end", text[pos:], tags)

    def _new_link(self, action: tuple[str, str]) -> str:
        self._link_n += 1
        tag = f"lnk{self._link_n}"
        self._link_actions[tag] = action
        self._text.tag_bind(
            tag, "<Button-1>", lambda _e, t=tag: self._follow_link(t)
        )
        return tag

    def _follow_link(self, tag: str) -> None:
        action = self._link_actions.get(tag)
        if not action:
            return
        kind, value = action
        # An entry in a U.S. Code table of contents opens in this window.
        if kind == "usc-sec":
            title, _, section = value.partition(":")
            self._open_section_here(title, section)
            return
        if kind == "usc-unit":
            self._open_unit_entry(int(value))
            return
        citation_opener.open_authority(self._app, self._win, action,
                                       self._status_var.set)

    # ------------------------------------------------------------------
    # Previous/next provision
    # ------------------------------------------------------------------

    def _refresh_neighbors(self) -> None:
        """Resolve the adjacent sections in the background (the C.F.R.
        side may fetch the title's structure tree) and grey the buttons
        accordingly."""
        self._prev_btn.configure(state="disabled")
        self._next_btn.configure(state="disabled")
        doc = self._doc

        def run() -> None:
            nb = doc.neighbors()

            def apply() -> None:
                if self._doc is not doc:
                    return  # user already navigated elsewhere
                self._neighbors = nb
                try:
                    self._prev_btn.configure(
                        state="normal" if nb[0] else "disabled")
                    self._next_btn.configure(
                        state="normal" if nb[1] else "disabled")
                except tk.TclError:
                    pass  # window closed while neighbors were resolving

            try:
                self._win.after(0, apply)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _go_neighbor(self, which: int) -> None:
        target = self._neighbors[which]
        if not target:
            return
        mod = STATUTE_SOURCES[self._doc.kind]
        self._prev_btn.configure(state="disabled")
        self._next_btn.configure(state="disabled")
        self._status_var.set(
            f"Fetching {'previous' if which == 0 else 'next'} section…"
        )

        def run() -> None:
            try:
                doc = mod.load_section(*target)
            except Exception as exc:
                msg = str(exc)

                def fail() -> None:
                    self._status_var.set(msg)
                    self._refresh_neighbors()

                try:
                    self._win.after(0, fail)
                except tk.TclError:
                    pass
                return
            try:
                self._win.after(0, self._load_doc, doc)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _load_doc(self, doc, highlight: tuple = ()) -> None:
        """Show another section in this same window (prev/next nav, or one
        chosen from a table of contents)."""
        self._doc = doc
        self._unit = None
        self._highlight = tuple(highlight)
        self._has_notes = any(
            entry and str(entry[0]).startswith("note")
            for entry in doc.paras
        )
        self._notes_btn.configure(
            state="normal" if self._has_notes else "disabled")
        self._win.title(f"{doc.label} — {doc.source_name}")
        self._src_var.set(doc.url)
        self._status_var.set(doc.source_note)
        self._render()
        self._text.yview_moveto(0.0)
        self._refresh_neighbors()
        self._touch_bookmark()  # navigating here counts as accessing it

    def _pin_for(self, index: str) -> tuple:
        """Enumerator path of the paragraph containing a text index, for
        a pinpoint citation of the selection."""
        txt = self._text
        best: tuple = ()
        for pos, path in self._anchors:
            if txt.compare(pos, "<=", index):
                best = path
            else:
                break
        return best

    def _copy_cite(self) -> None:
        """Copy the selection (or all) with formatting, appending the
        Bluebook citation — pin-cited to the selection's subdivision."""
        txt = self._text
        try:
            start, end = txt.index("sel.first"), txt.index("sel.last")
            selected = True
        except tk.TclError:
            start, end = "1.0", "end-1c"
            selected = False
        if self._unit is not None:
            # A table of contents has no citation of its own to append.
            body = dump_statute_rtf(txt, start, end)
            how = rtf_output.copy_rich_clipboard(
                self._win, rtf_output.rtf_document(body),
                txt.get(start, end).rstrip() + "\n")
            what = "selection" if selected else "table of contents"
            self._status_var.set(f"Copied {what} as {how}.")
            return
        subs = self._pin_for(start) if selected else ()
        # The section sign bound to its number with a non-breaking space,
        # so "42 U.S.C. § 1983" never breaks after the "§" where it is
        # pasted.
        from google_scholar import bind_signs_to_numbers
        cite = bind_signs_to_numbers(self._doc.bluebook_cite(subs) + ".")
        body = dump_statute_rtf(txt, start, end)
        rtf = rtf_output.rtf_document(body + "\\pard\\sa120 " + rtf_escape(cite)
                                      + "\\par\n")
        plain = (bind_signs_to_numbers(txt.get(start, end).rstrip())
                 + "\n\n" + cite + "\n")
        how = rtf_output.copy_rich_clipboard(self._win, rtf, plain)
        what = "selection" if selected else "full text"
        self._status_var.set(f"Copied {what} as {how}; citation appended.")

    def _export_rtf(self) -> None:
        """Export the section as RTF with a heading block: the citation,
        then provenance, then the formatted text.  A table of contents on
        show is exported the same way under its own name."""
        unit = self._unit
        title = (f"{unit.title} U.S.C. {unit.label}" if unit is not None
                 else self._doc.bluebook_cite())
        head = (
            "\\pard\\qc\\sa60{\\b\\fs30 "
            + rtf_escape(title) + "}\\par\n"
            "\\pard\\qc\\sa240{\\fs18 "
            + rtf_escape(f"{self._doc.source_note} — {self._current_url()}")
            + "}\\par\n"
        )
        body = dump_statute_rtf(self._text, "1.0", "end-1c")
        rtf = rtf_output.rtf_document(head + body)
        default = (title if unit is not None
                   else self._doc.label.replace("§", "Sec."))
        save_rtf(self._win, self._status_var, rtf, default,
                 "Export Statute as RTF")

    def _apply_leading(self) -> None:
        """Part the lines a paragraph wraps to by a third of the type's
        size, as the opinions' are."""
        self._text.configure(spacing2=round(self._base_size / 3))

    def _zoom(self, delta: int) -> None:
        new = reader_font.step(self._base_size, delta)
        if new == self._base_size:
            return
        self._base_size = new
        for style in ("base", "bold", "italic", "bolditalic"):
            self._fonts[style].configure(size=new)
        self._fonts["sechead"].configure(size=new + 2)
        self._fonts["small"].configure(size=max(new - 2, 8))
        self._fonts["smallbold"].configure(size=max(new - 2, 8))
        self._apply_leading()
        self._fit_tables()
