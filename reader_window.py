"""The window an opinion is read in: its text, from Google Scholar,
CourtListener or another source, with the scan of its pages behind it.

What it does is mostly done by what it holds: the copies of the text
(:mod:`opinion_copies`), the case's citation (:mod:`opinion_citation`), its
scan (:mod:`case_scan`), its links (:mod:`opinion_links`), its writings
(:mod:`opinion_writers`), and what is copied, printed and exported of it.
"""

from __future__ import annotations

import re
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
from typing import Optional

import case_citation
import citation_opener
import citing_place
import load_watch
import opinion_location
import pin_cites
import pluralities
import reader_font
import widgets
from bookmarks import toggle_bookmark
from case_facts import first_star_page, heading_cite, is_state_case
from case_scan import CaseScan
from citation_dialog import edit_citation
from citations import starred_page
from cite_forms import item_is_fed_appx
from citing_place import CitingPlace
from citing_view import CitingView
from copy_finder import CopyFinder
from export_dialogs import OpinionExports
from floating_pdf import DETAILS_PANEL_W
from latex_output import FN_BODY_MARK_RE
from link_follower import LinkFollower
from load_watch import ui_first
from opinion_citation import OpinionCitation
from opinion_copies import OTHER, OpinionCopies, OpinionCopy, scholar_copy
from opinion_copy import OpinionCopier
from opinion_export import OpinionDocument
from opinion_links import OpinionLinks
from opinion_notes import OpinionNotes
from opinion_writers import OpinionWriters
from outline_view import OutlineView
from panel_room import PanelRoom
from panel_views import (
    CaseDetailsView,
    CaseWindow,
    OpenCase,
    RecapDocketView,
    RecentScotusView,
    RelatedCasesView,
    ScotusDocketView,
)
from part_rail import PDF_PART_COLORS, PartNameFlash
from pin_jumps import PinJumps
from pin_numbers import first_page, first_page_cited
from reader_keys import (
    accel_sequences,
    bind_find_keys,
    bind_text_scroll_keys,
    forward_wheel,
    typing_in,
)
from reader_margins import ReaderMargins
from reader_popups import FootnoteTip
from reading_cache import blocks_to_json, parts_to_json
from saved_pages import SavedPages, scholar_id_of
from scan_names import build_default_filename
from scan_places import ScanPlaces
from scan_reading import ScanReadings
from scan_view import ScanView
from side_panel import SidePanel
from text_find import TextFinder
from text_justify import Justifier
from text_places import TextPlaces, find_reading_place, reading_place
from view_hosts import EmbeddedCaseHost, case_view_host
from widgets import (
    UI,
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    installed_family,
    screen_text_scale,
    serif,
    set_ui_button_width,
    style_ui_button,
    ui_button,
    ui_checkbox,
    ui_frame,
)
from window_menus import install_history_menubar


# A line that is *only* a reporter citation (optionally with a year), e.g.
# "512 U.S. 477 (1994)" — the running reference at the top of an opinion.
_CITE_ONLY_LINE_RE = re.compile(
    r"^\d{1,4}\s+[A-Z][A-Za-z0-9.'’ ]{0,30}?\s+\d{1,5}(?:\s*\(\d{4}\))?$"
)


class ReaderText(tk.Text):
    """The opinion's Text, which can be asked where a run of indices sit on
    screen in one call.

    The page gutter asks it of every star page on each scroll.  One
    ``dlineinfo`` an index was a trip into Tcl each — sixty-odd a scroll for
    a long opinion — and every trip hands the GIL back and waits to have it
    again.  While a worker is reading the opinion's citations that wait is
    the worker's whole switch interval, so a scroll stalled for a third of
    a second or more.  Asked of Tcl all at once, it is one wait at most."""

    _DLINEINFOS = "::getcases::dlineinfos"

    # Tk on macOS measures the text a run at a time — a run ends at every
    # tag change and every mark, Tk's own among them — and before it says
    # how much of a run fits it trims any whitespace the run ends in but the
    # ASCII space: a non-breaking space with it (TkpMeasureCharsInContext,
    # tkMacOSXFont.c, in Tk 8.6 and 9 alike).  A run that ends in the space
    # binding a "§" to its number then seems not to fit: its line ends
    # before the "§", and the next line ends after it, the "§" alone on a
    # line of its own.  The run can end there at any moment — Tk keeps its
    # "current" mark on the character under the pointer and its insertion
    # mark where the reader clicked, and lays the text out afresh whenever
    # the cursor changes over a link — so the space must not be in the
    # widget at all.  On a Mac it goes in as an ordinary space, one for one
    # (every offset into the opinion still holds), and what is read back
    # out has its signs bound to their numbers again: copied or exported,
    # "§ 1983" holds together as before.  Only the line may now break after
    # a "§", as in any other text.
    _PLAIN_SPACES = sys.platform == "darwin"

    def __init__(self, master=None, **kw) -> None:
        super().__init__(master, **kw)
        # Defined afresh for each widget: it is cheap, and a proc kept per
        # interpreter would need keeping track of.
        self.tk.eval(
            "namespace eval ::getcases {}\n"
            f"proc {self._DLINEINFOS} {{w indices}} {{\n"
            "    set out {}\n"
            "    foreach i $indices {\n"
            "        if {[catch {$w dlineinfo $i} info]} {set info {}}\n"
            "        lappend out $info\n"
            "    }\n"
            "    return $out\n"
            "}")

    def insert(self, index, chars, *args):
        # ``args`` alternates tags and further text: (tags, chars, tags, …).
        if self._PLAIN_SPACES:
            chars = chars.replace(" ", " ")
            args = tuple(a.replace(" ", " ")
                         if i % 2 and isinstance(a, str) else a
                         for i, a in enumerate(args))
        return super().insert(index, chars, *args)

    def get(self, index1, index2=None):
        text = super().get(index1, index2)
        if self._PLAIN_SPACES:
            from google_scholar import bind_signs_to_numbers
            text = bind_signs_to_numbers(text)
        return text

    def dump(self, index1, index2=None, command=None, **kw):
        """Tk's dump, its text read back as :meth:`get` reads it — the signs
        bound across a tag change too: "§ " can end one run and its number
        start the next."""
        items = super().dump(index1, index2, command, **kw)
        if not self._PLAIN_SPACES or command is not None or not items:
            return items
        from google_scholar import bind_signs_to_numbers
        texts = [i for i, item in enumerate(items) if item[0] == "text"]
        full = "".join(items[i][1] for i in texts)
        bound = bind_signs_to_numbers(full)
        if bound == full:
            return items
        out = list(items)
        pos = 0
        for i in texts:
            key, value, index = items[i]
            out[i] = (key, bound[pos:pos + len(value)], index)
            pos += len(value)
        return out

    def dlineinfos(self, indices) -> list:
        """``dlineinfo`` of each of *indices*: its (x, y, width, height,
        baseline), or None where it is off screen."""
        indices = tuple(indices)
        if not indices:
            return []
        raw = self.tk.call(self._DLINEINFOS, self._w, indices)
        out: list = []
        for info in self.tk.splitlist(raw):
            values = self.tk.splitlist(info)
            out.append(tuple(self.tk.getint(v) for v in values)
                       if values else None)
        return out


class ReaderWindow:
    """
    Rich viewer for a Google Scholar opinion.

    Renders the opinion with its original formatting (paragraphs, centering,
    italics, footnote markers), highlights the reporter star-pagination
    markers, makes case citations clickable (fetching the cited case from
    Scholar in a new window), and offers:
      • Copy + Cite — copies selection (or all) with formatting and appends
        a Bluebook citation pin-cited from the star pagination,
      • Export ▾ — RTF (two-column), PDF typeset with LaTeX (two columns,
        footnotes at the foot of each, reporter page range in the running head),
        or that same document as editable .tex source, each named after the
        Bluebook caption,
      • PDF — the official opinion PDF, shown in-app (Download PDF there),
      • a toggle to the CourtListener version of the text.
    """

    _PAGENUM_COLOR = UI["muted"]     # there to be found, not to be read
    # The page: warm paper, and type a shade off black, which is easier on
    # the eye over a long opinion than black on white.
    _READ_BG = UI["window"]
    _READ_FG = UI["text"]
    _READ_SELECT_BG = "#cfdff5"          # a selection that leaves the type be
    _READ_SELECT_BG_IDLE = UI["selection_idle"]  # …the window not in front
    #: The longest line the opinion is set to, in average characters of its
    #: body face — about the measure of the printed reporter, and well within
    #: what reads comfortably at length.  A wider window centres the column.
    _MEASURE_CHARS = 80
    #: The distance from one line to the next, in ems of the body face: type
    #: set solid reads cramped at this measure.  Faces differ in how much
    #: of it they carry already — Century Schoolbook little, Palatino more
    #: — so only the difference is added (see _apply_leading).
    _LINE_HEIGHT = 1.5
    _LINK_COLOR = UI["accent"]
    # Top-of-window label & RTF headings.
    _DISSENT_COLOR = PDF_PART_COLORS["dissent"]
    _CONCUR_COLOR = PDF_PART_COLORS["concurrence"]
    _DISSENT_BG = "#fcf2ea"      # very light red — full-view box behind a dissent
    _CONCUR_BG = "#f3f7ec"       # very light green — box behind a concurrence
    _SEPARATE_COLOR = PDF_PART_COLORS["separate"]
    _SEPARATE_BG = "#f7f3e9"     # neutral: neither assent nor disagreement
    # In the full-opinion view the region behind a concurrence/dissent gets a
    # light background tint; the body text itself stays black and the active
    # part is named, in color, at the top of the window.
    _MAJORITY_COLOR = PDF_PART_COLORS["majority"]  # the main opinion
    _PART_BOX_TAGS = {
        "dissent": "box-dissent", "concurrence": "box-concurrence",
        "separate": "box-separate",
    }
    _PART_LABEL_COLORS = {
        "dissent": _DISSENT_COLOR, "concurrence": _CONCUR_COLOR,
        "separate": _SEPARATE_COLOR,
    }
    def __init__(
        self,
        parent: tk.Misc,
        app,
        url: str,
        opinion_html: str,
        item: Optional[dict] = None,
        cl_text: Optional[str] = None,
        note: str = "",
        cl_parts: Optional[list] = None,
        cl_blocks: Optional[list] = None,
        prefetch_pdf: bool = True,
        primary_source_label: str = "CourtListener",
        primary_source_url: str = "",
        primary_source_kind: str = "courtlistener",
        history_pdf_url: str = "",
        initial_pdf: "Optional[tuple[bytes, str]]" = None,
        initial_text_target=None,
        initial_pdf_analysis: "Optional[dict]" = None,
        chromeless: bool = False,
        scan_pending: bool = False,
    ) -> None:
        # Background reading of PDFs waits while this goes up (ui_first).
        ui_first(load_watch.UI_FIRST_MAX_S)
        # ``scan_pending``: the case's opening is still looking for its scan
        # (see CaseOpenRace) and hands it over when it comes — receive_race_
        # scan, or race_scan_missing — so this window does not look as well.
        # ``chromeless``: this reader is built inside another window's body —
        # the floating PDF viewer's — whose own strip carries the controls, so
        # the button bar is left unpacked and the opinion runs to the window's
        # edge, its separate writings marked on a rail beside the scrollbar
        # rather than in a labelled strip of their own.
        self._chromeless = bool(chromeless)
        # Settled once the host is known, below: a reader built into another
        # window's body is chromeless whether or not the caller said so.
        self._standalone_embed = False
        self._app = app
        self._item = item or {}
        if cl_parts is not None and not opinion_html:
            # Opened on another source's text: Scholar failed, or was slow.
            first = OpinionCopy(
                OTHER, label=primary_source_label.strip() or "CourtListener",
                url=primary_source_url.strip(), kind=primary_source_kind,
                parts=cl_parts, blocks=cl_blocks or [], plain=cl_text or "",
                scan_url=history_pdf_url.strip(), note=note)
        else:
            first = scholar_copy(url, opinion_html, note)
        self.copies = OpinionCopies(first)
        if first.is_scholar and cl_text is not None:
            self.copies.add(OpinionCopy(OTHER, "CourtListener",
                                        kind="courtlistener", plain=cl_text))
        self._finding = CopyFinder(app, self._item, self._post)
        self._current_part: Optional[int] = None  # None = full opinion
        self._prefetch_ok = prefetch_pdf
        self._fonts: dict[str, tkfont.Font] = {}
        self.citation = OpinionCitation(first.blocks, self._item,
                                        url)
        self._writers = OpinionWriters(
            lambda: self.copies.shown.parts, self.citation.is_scotus,
            lambda: self.citation.facts.get("court_id", ""))
        # Whatever the text's source: CourtListener's and static.case.law's
        # labels name the lead opinion's author as they print it ("Opinion
        # (KAREN NELSON MOORE, Circuit Judge)"), or not at all.
        self._writers.label_lead(first.parts)
        self.scan = CaseScan(
            app, self._item, self.citation, self.copies, self._post,
            printed_cite=lambda: self._readings.printed_cite,
            changed=self._refresh_pdf_button, looked=self._scan_looked_for)
        if initial_pdf is not None:
            self.scan.start_from(*initial_pdf)
        elif scan_pending or history_pdf_url.strip():
            self.scan.expect(history_pdf_url.strip())
        # A scan is read once, in the background.  What it says serves the
        # pages' own links and search, going between the text and the scan at
        # one place, and the U.S. Reports pages of a text that prints none.
        self._readings = ScanReadings(
            self._post, sources=self._texts_to_align,
            cite_of=self.scan.reporter_cite, state_court=self._is_state_case,
            shown_url=lambda: self.scan.url,
            aligned=self._scan_aligned)
        if initial_pdf is not None and initial_pdf_analysis is not None:
            self._readings.take(*initial_pdf, initial_pdf_analysis)
        self._saved_pages = SavedPages(
            app, self._post, came=self._saved_pages_came,
            measured=lambda: self._readings.map_for("scholar") is not None)

        # Chromeless, the caller has already made the frame this reader is to
        # fill; anywhere else the app decides between a window, a tab, and —
        # in the reporter interface — the body of a floating viewer, which is
        # a frame too, and makes this reader chromeless in its turn.
        self._win = parent if self._chromeless else case_view_host(parent, app)
        if isinstance(self._win, EmbeddedCaseHost):
            self._chromeless = True
            # A reader that is its window's whole reason for existing is the
            # case's own view, not a second rendering of one already showing.
            self._standalone_embed = bool(
                getattr(self._win, "_standalone", False))
        ensure_modern_ttk_styles(self._win)
        self._win.title(
            self.citation.title() or (
                f"{first.label} Opinion Text")
        )
        self._status_var = tk.StringVar(master=self._win)
        # Before the menu bar, whose Copy menu is the copier's.
        self.copier = OpinionCopier(self._win, self._status_var,
                                    self._cite_passage, self._cite_case)
        self.exports = OpinionExports(
            self._win, self._status_var, self._opinion_rtf,
            self._opinion_latex, self._export_stem)
        # A chromeless reader has no menu bar to hang menus from — the viewer
        # it is embedded in offers the copy styles on its own Copy button.
        self._history_menubar = None if self._chromeless else (
            install_history_menubar(self._app, self._win, reader=self))
        # SCOTUS cases open the Oyez "Case details" panel by default (wired up
        # in _build_ui); widen the window by the panel's width so the opinion
        # text keeps its usual room with the panel added to the right of it.
        self.side_panel_width = round(
            DETAILS_PANEL_W * screen_text_scale(self._win))
        win_w = 860 + (self.side_panel_width if self.citation.is_scotus else 0)
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, win_w, 680, min_width=430, min_height=300
            )
        )
        self._win.minsize(430, 300)
        self._build_ui()
        # A window showing the scan can hand over the place it was open at.
        self.scan_places.arrive_at = initial_text_target
        self._render(first)
        if first.is_scholar:
            # Federal Appendix cases are scans, not text (Scholar rarely has
            # the text for them), so they open on the scan — unless that is
            # left for the reader to ask for: a second PDF opening beside a
            # big brief in its viewer could hang the app.
            if prefetch_pdf and item_is_fed_appx(self.scan.record()):
                self._win.after(0, self.scan_view.view)
        if self.scan.ready:
            self._readings.show(*self.scan.ready)
        # One built behind its scan is told by that (see CitedScan).
        place = None if chromeless else citing_place.sought(
            url=url, item=self._item, cites=self.citation.header_cites)
        if place is not None:
            self.jump_to_citing_place(place)
        # Up: a moment more for its first screen to be drawn.
        ui_first(0.5)
        # Fill in whatever the opinion text can't give us for a proper Bluebook
        # citation — chiefly the federal-district / lower-court parenthetical and
        # a missing year — from CourtListener in the background, then refresh the
        # title.  The window opens immediately on the best-effort citation.
        self._look_up_citation()
        self._record_history()
        # Tell the window around us it now has an opinion, so its strip can
        # offer the things an opinion has (see EmbeddedCaseHost.attach_reader).
        attach = getattr(self._win, "attach_reader", None)
        if attach is not None:
            attach(self)

    # ------------------------------------------------------------------
    # Case-view history
    # ------------------------------------------------------------------

    def _history_key(self) -> str:
        """Identity of this case for the History dropdown (a re-view of the
        same case replaces its entry instead of duplicating it)."""
        other = self.copies.other
        if other is not None and other.is_case_law_scan:
            return f"pdf:{other.scan_url}"
        if self.copies.scholar_url:
            return f"scholar:{self.copies.scholar_url}"
        cluster = self._item.get("cluster_id") or self._item.get("id")
        if cluster:
            return f"cl:{cluster}"
        return f"case:{self._history_label()}"

    def _history_label(self) -> str:
        try:
            return self.citation.title() or self._win.title()
        except Exception:
            return self._win.title()

    def _record_history(self) -> None:
        """Register this view in the app-wide History dropdown.  The reopen
        callable replays this constructor with the stored ingredients, so a
        pick from the menu is instant (no refetch)."""
        app = self._app
        if app is None or not hasattr(app, "history"):
            return
        if self._chromeless and not self._standalone_embed:
            # A second rendering of a case the viewer is already showing — not
            # a case window of its own, and not something History or "bring the
            # open text forward" should find in place of the real one.  A
            # reporter window holding only the text is the opposite: it is the
            # case's own view, so it belongs in both.
            return
        url, html, given = self.copies.best.opened_on()
        given.update(item=dict(self._item), prefetch_pdf=self._prefetch_ok)
        if self.copies.best.is_case_law_scan:
            given["initial_pdf"] = self.scan.ready

        app.history.record(
            self._history_key(), self._history_label(), self._saved_case(),
            reopen=lambda: ReaderWindow(app.root, app, url, html,
                                        **given))
        if hasattr(app, "recent_cases"):
            app.recent_cases.opened(self.citation.as_item())
        self._win.document_viewer = self

    def _saved_case(self) -> dict:
        """What History and a bookmark keep to open this case again."""
        copy = self.copies.best
        if copy.is_case_law_scan:
            return {"type": "pdf", "url": copy.scan_url,
                    "title": self._history_label()}
        saved = {"item": dict(self._item),
                 "prefetch_pdf": bool(self._prefetch_ok)}
        if copy.is_scholar:
            return {"type": "scholar", "url": copy.url,
                    "cite": self.citation.cite, **saved}
        # Which text this is stays with the entry: a case opened on
        # static.case.law's report must not come back labelled as
        # CourtListener's.
        return {"type": "cl", "source_label": copy.label,
                "source_url": copy.url, "source_kind": copy.kind, **saved}

    def bookmark_descriptor(self) -> Optional[dict]:
        """This case's bookmark record, with a local copy that reopens offline:
        the opinion HTML for a Scholar case, the serialized opinion blocks for a
        CourtListener-primary one, or the official PDF for a case-law scan."""
        if self._app is None:
            return None
        payload = self._saved_case()
        copy = self.copies.best
        if payload["type"] == "scholar":
            payload["html"] = copy.html
        elif payload["type"] == "cl":
            payload.update(cl_text=copy.plain or copy.words,
                           parts=parts_to_json(copy.parts),
                           blocks=blocks_to_json(copy.blocks))
        return {
            "key": self._history_key(),
            "label": self._history_label(),
            "noun": "case",
            "payload": payload,
        }

    def toggle_bookmark(self) -> None:
        scan = self.scan.ready
        toggle_bookmark(self, scan[0] if scan else None)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        win = self._win
        muted_style = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        entry_style = "Modern.TEntry" if widgets.CTK_AVAILABLE else "TEntry"

        # The source bar (a read-only field naming where this text came from)
        # starts hidden; the Window menu's "Show Source Bar" item packs it in
        # above the opinion via _apply_source_bar_visibility.
        url_frame = ui_frame(win)
        self._source_bar = url_frame
        self._source_bar_var = tk.BooleanVar(value=False)
        self._win._source_bar_control = self
        ttk.Label(url_frame, text="Source", style=muted_style).pack(side="left")
        self._source_var = tk.StringVar()    # said when the text goes up
        ttk.Entry(url_frame, textvariable=self._source_var, state="readonly",
                  style=entry_style).pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )

        # No part-picker row: the strip down the right names every separate
        # writing and jumps to it, and the tinted background says which one you
        # are reading — a selector and a "Viewing" label only said it again.

        text_frame = ttk.Frame(win)
        text_frame.pack(fill="both", expand=True,
                        padx=0 if self._chromeless else 8,
                        pady=0 if self._chromeless else 4)
        base = tkfont.Font(family=self._opinion_font_family(), size=reader_font.size())
        self._fonts["base"] = base
        self._family = base.actual("family")
        self._base_size = base.actual("size")
        # The opinion sits in a holder of its own, so its width can be held
        # fixed while the side panel opens beside it (see panel_room.PanelRoom).
        holder = ttk.Frame(text_frame)
        self._text_holder = holder
        txt = ReaderText(
            holder, wrap="word", font=base, padx=14, pady=10,
            borderwidth=0, highlightthickness=0, relief="flat",
            background=self._READ_BG, foreground=self._READ_FG,
            selectbackground=self._READ_SELECT_BG,
            selectforeground=self._READ_FG,
            inactiveselectbackground=self._READ_SELECT_BG_IDLE,
        )
        self._text = txt
        self._apply_leading()
        vsb = ttk.Scrollbar(text_frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=self._on_yscroll)
        # A checkbutton under the text turns this on (see below).
        self._justify_text = tk.BooleanVar(value=False)
        self._margins = ReaderMargins(
            text_frame, txt, narrow=self._chromeless, size=self._base_size,
            background=self._READ_BG,
            pages=self._page_numbers,
            parts=self._parts_on_screen, on_width=self._fit_reading_column)
        self._justifier = Justifier(txt, base, self._justify_text,
                                    on_reflow=self._margins.redraw_soon)

        def face() -> tuple:
            return self._family, self._base_size

        self._fn_tip = FootnoteTip(txt, face)
        self._places = TextPlaces(txt)
        self.links = OpinionLinks(
            txt, self._follow_link, self._post, self._places.block)
        self._notes = OpinionNotes(txt, self.links.actions)
        self._jumps = PinJumps(txt, self._notes, self._status_var,
                               lambda: self.scan_places.tracks())
        self.scan_places = ScanPlaces(
            txt, self._places, self._notes, self.citation,
            map_for=lambda url: self._readings.map_for(
                self.copies.shown.mode, url),
            saved=lambda: (self._saved_pages.map
                           if self.copies.shown.is_scholar else None),
            part=lambda: self._current_part, justifier=self._justifier,
            margins=self._margins, jumps=self._jumps)
        self.scan_view = ScanView(
            self._app, self._win, self._status_var, self.scan, self._item,
            self.citation, self._readings, self.scan_places,
            parent=self._live_parent, say=self._safe_status,
            busy=self._pdf_button_busy, refresh=self._refresh_pdf_button,
            build_text=self._embed_text_reader,
            # The pages are this case's: bookmarked from them, it is this
            # case that is bookmarked.
            bookmarks=self)
        self._follower = LinkFollower(
            self._app, self._win, self._status_var, post=self._post,
            parent=self._live_parent, say=self._safe_status,
            citing=lambda: self.citation.facts,
            open_authority=lambda action: citation_opener.open_authority(
                self._app, self._win, action, self._status_var.set),
            open_reader=lambda url, html, **known: ReaderWindow(
                self._win, self._app, url, html, **known))
        self.copier.copy_from(txt, self._notes, face)
        page_column = self._margins.pages.canvas
        parts_strip = self._margins.parts.canvas
        page_column.pack(side="left", fill="y")
        vsb.pack(side="right", fill="y")
        # Just inside the scrollbar: the labelled map of the opinion's parts,
        # or — chromeless — the slim colour rail that replaces it, so the
        # opinion itself keeps everything the map would have taken.
        parts_strip.pack(side="right", fill="y")
        holder.pack(side="left", fill="both", expand=True)
        txt.pack(fill="both", expand=True)
        txt.bind("<Configure>", self._on_text_configure)
        # The reading column: blank space either side of the page numbers and
        # the opinion, sized so that on a wide window the text keeps to a
        # comfortable line (see _fit_reading_column).  The parts' rail and
        # the scrollbar stay at the window's edge.
        self._column_left = tk.Frame(text_frame, width=0, bg=self._READ_BG,
                                     borderwidth=0, highlightthickness=0)
        self._column_right = tk.Frame(text_frame, width=0, bg=self._READ_BG,
                                      borderwidth=0, highlightthickness=0)
        self._column_left.pack(side="left", fill="y", before=page_column)
        self._column_right.pack(side="right", fill="y", before=holder)
        text_frame.bind("<Configure>",
                        lambda _e: self._fit_reading_column(), add="+")
        # The margins scroll the opinion as the text itself does.
        for margin in (self._column_left, self._column_right, page_column):
            forward_wheel(margin, txt)
        self._text_frame, self._vsb = text_frame, vsb
        # Using the scrollbar — or the rail beside it, which scrolls the
        # opinion too — names every writing the rail maps, against the band it
        # begins at, for as long as the scrolling lasts (see PartNameFlash).
        self._part_flash = PartNameFlash(
            text_frame, self._margins.parts.names, lambda: parts_strip)
        self._part_flash.watch(vsb)
        self._part_flash.watch(parts_strip)
        # Made when it is first opened (see _make_side_panel).
        self._panel: Optional[SidePanel] = None
        self._panel_room = PanelRoom(
            win, holder, self.side_panel_width, self._show_side_panel,
            on_released=self._fit_reading_column)

        txt.tag_configure("center", justify="center")
        txt.tag_configure("blockquote", lmargin1=36, lmargin2=36, rmargin=36)
        txt.tag_configure("heading", spacing1=6, spacing3=4)
        txt.tag_configure("underline", underline=True)
        # Full-view part boxes: a light background tint, kept at the bottom of
        # the tag stack so the selection highlight, citation links and page
        # markers all show above it.  Part text is no longer colored — only
        # this subtle box and the top-of-window label distinguish the parts.
        txt.tag_configure("box-dissent", background=self._DISSENT_BG)
        txt.tag_configure("box-concurrence", background=self._CONCUR_BG)
        txt.tag_configure("box-separate", background=self._SEPARATE_BG)
        txt.tag_lower("box-dissent")
        txt.tag_lower("box-concurrence")
        txt.tag_lower("box-separate")
        fnhead_font = tkfont.Font(
            family=self._family, size=max(self._base_size - 2, 8), weight="bold"
        )
        self._fonts["fnhead"] = fnhead_font
        txt.tag_configure(
            "fnhead", font=fnhead_font, foreground=UI["muted"], spacing1=10
        )
        # Star-pagination markers are reporter page references the app
        # interleaves into the text, not the Court's prose, so they stay in
        # the default serif even when a SCOTUS body switches to Century
        # Schoolbook.
        pagenum_font = tkfont.Font(
            family=serif(win), size=max(self._base_size - 1, 8), weight="bold"
        )
        self._fonts["pagenum"] = pagenum_font
        txt.tag_configure(
            "pagenum", font=pagenum_font, foreground=self._PAGENUM_COLOR
        )
        txt.tag_configure("citelink", foreground=self._LINK_COLOR)
        txt.tag_bind("citelink", "<Enter>", self._on_link_enter)
        txt.tag_bind("citelink", "<Leave>", self._on_link_leave)
        txt.tag_configure("jumpflash", background="#ffe58a")
        # This window shows either the text view or a PDF pane, so the find
        # keys are routed by _find_open/_find_step rather than owned by either.
        self._finder = TextFinder(win, txt, text_frame, bind_keys=False)
        # Chromeless, the window-level keys belong to the viewer around us: it
        # has the scan to route them to as well, and one owner per key beats
        # two handlers racing to answer the same press.  The Text keeps its own
        # arrow keys either way.
        if not self._chromeless:
            bind_find_keys(win, self._find_open,
                           lambda: self._find_step(+1),
                           lambda: self._find_step(-1))
        bind_text_scroll_keys(win, txt, self._scroll_reader,
                              window_keys=not self._chromeless)

        # Chromeless, this bar is built but never shown — the viewer's own
        # strip carries its controls — so it is made of plain ttk widgets,
        # which cost next to nothing, rather than CustomTkinter's, which drew
        # (and kept restyling) a row of rounded buttons nobody would see.
        if self._chromeless:
            def button(parent, text, command=None, primary=False, width=None):
                return ttk.Button(parent, text=text, command=command)

            def checkbox(parent, text, variable, command=None):
                return ttk.Checkbutton(parent, text=text, variable=variable,
                                       command=command)

            btn_frame = ttk.Frame(win)
        else:
            button, checkbox = ui_button, ui_checkbox
            btn_frame = ui_frame(win)
            btn_frame.pack(fill="x", padx=12, pady=(2, 10))
        self._btn_frame = btn_frame  # PDF/text panes pack just above this
        # (Copy-with-citation lives on Ctrl-C / Cmd-C; no button needed.)
        # In text view this drops the export menu (RTF / PDF via LaTeX /
        # .tex source); in PDF view it becomes "Download PDF".
        self._export_btn = button(
            btn_frame, "Export ▾", width=104,
            command=lambda: self.exports.post_menu(self._export_btn)
        )
        self._export_btn.pack(side="right", padx=(6, 0))
        self._toggle_btn = button(
            btn_frame, "CourtListener", command=self._toggle_source,
            primary=True, width=118,
        )
        self._toggle_btn.pack(side="right", padx=(6, 0))
        # The CourtListener text view gets its own "PDF" button (the
        # Scholar view reuses the toggle for that).  Packed in _render_cl_blocks
        # / _show_courtlistener, hidden elsewhere; enabled once a PDF is located.
        self._pdf_btn = button(
            btn_frame, "PDF", command=self.scan_view.view, width=64
        )
        try:
            self._pdf_btn.configure(state="disabled")
        except tk.TclError:
            pass
        # The Scholar text view's switch back to the CourtListener opinion (the
        # mirror of CL's "Scholar" button).  Packed in
        # _render_scholar, hidden in the CL and PDF views.
        self._cl_btn = button(
            btn_frame, "CourtListener", command=self._toggle_source,
            width=118,
        )

        # Size controls: text size in the reader, PDF zoom in the PDF view
        # (also Ctrl +/−/0 and Ctrl+mouse wheel).
        self._zoom_out_btn = button(
            btn_frame, "A−", command=lambda: self._zoom(-1), width=42
        )
        self._zoom_out_btn.pack(side="left")
        self._zoom_in_btn = button(
            btn_frame, "A+", command=lambda: self._zoom(+1), width=42
        )
        self._zoom_in_btn.pack(side="left", padx=(6, 10))
        # How Ctrl-C copies lives in the "Copy" menu at the top of the window
        # rather than on this bar — the styles do not fit in a checkbox, and
        # the bar has no room to spare.  Edit citation sits before the two
        # checkboxes so they read as a pair.
        self._edit_citation_btn = button(
            btn_frame, "Edit citation…", command=self._edit_base_citation,
            width=108,
        )
        self._edit_citation_btn.pack(side="left", padx=(0, 10))
        # On by default for Supreme Court cases, whose Oyez panel the window
        # was widened to fit.
        self._panel_on = tk.BooleanVar(value=self.citation.is_scotus)
        checkbox(
            btn_frame, "Side panel", self._panel_on, self._toggle_side_panel,
        ).pack(side="left", padx=(0, 10))
        checkbox(
            btn_frame, "Justify text", self._justify_text,
            self._justifier.toggled,
        ).pack(side="left", padx=(0, 10))
        if not self._chromeless:   # the viewer's −/+ buttons drive these
            for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
                win.bind(seq, lambda _e: self._zoom(+1))
            for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
                win.bind(seq, lambda _e: self._zoom(-1))
            win.bind("<Control-0>", lambda _e: self._zoom(0))
            # Ctrl/Cmd+S saves the case, as it does over a scan — here that is
            # the opinion written out as Rich Text, the first thing the Export
            # menu offers.  Chromeless, the key is the viewer's, whose own save
            # already comes here (see FloatingPdfWindow._save).
            for seq in accel_sequences("s"):
                try:
                    win.bind(
                        seq, lambda _e: self.exports.save_rtf() or "break")
                except tk.TclError:
                    pass    # modifier not supported on this platform
        # Bare "s" toggles the side panel, except while a text field has focus.
        # Chromeless, the key is the viewer's: it owns a side panel that stands
        # beside the whole window, and serves the scan as well as the opinion
        # (see FloatingPdfWindow._open_details).
        if not self._chromeless:
            win.bind("<KeyPress-s>", self._side_panel_key)
        # Bare "x" cycles the persistent Ctrl-C style. Like the side-panel
        # shortcut, it stays out of fields where the user is typing.
        win.bind("<KeyPress-x>", self.copier.next_mode)
        win.bind("<KeyPress-X>", self.copier.next_mode)
        txt.bind(
            "<Control-MouseWheel>",
            lambda e: self._zoom(+1 if e.delta > 0 else -1) or "break",
        )
        txt.bind("<Control-Button-4>", lambda _e: self._zoom(+1) or "break")
        txt.bind("<Control-Button-5>", lambda _e: self._zoom(-1) or "break")
        # Ctrl-C copies with the Bluebook citation appended when the "Copy with
        # citation" box is checked, else the selection alone (the plain default
        # copy is suppressed either way); the find bar's entry keeps native
        # copy since this is bound to the text widget only.
        for seq in accel_sequences("c"):
            try:
                txt.bind(seq, lambda _e: self.copier.copy() or "break")
            except tk.TclError:
                pass  # modifier not supported on this platform

        if self._chromeless:
            ttk.Label(btn_frame, textvariable=self._status_var).pack(
                side="left")
        else:
            install_status_label(btn_frame, self._status_var)
        self._button_bar_compact: Optional[bool] = None
        btn_frame.bind("<Configure>", self._on_button_bar_configure)

        # Supreme Court cases: open the Oyez case-details panel from the start
        # (the checkbox above defaults on and the window is sized to fit it).
        # Not in the floating viewer, which opens on the page alone — "s"
        # opens the panel there, the window growing to hold it (see
        # FloatingPdfWindow._open_details).
        if self.citation.is_scotus and not self._chromeless:
            self._toggle_side_panel()

    def _set_citation(self, value: str) -> None:
        """Keep the reader's own wording of the citation, or go back to the
        automatic one."""
        old_history_key = self._history_key()
        edited = self.citation.edit(value)
        self._retitle_for_citation(old_history_key, edited=True)
        self._status_var.set(
            "Saved the custom citation for future use."
            if edited else "Restored automatic Bluebooking for this opinion."
        )

    def _edit_base_citation(self) -> None:
        """Edit the no-pincite citation used by copy and export operations."""
        # A reader embedded in the PDF viewer is a frame, not a window; the
        # dialog hangs on the window around it.
        try:
            host = self._win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            host = self._win
        citation = self.citation
        edit_citation(host, citation.edited or citation.automatic(),
                      can_keep=bool(citation.keys), save=self._set_citation)

    def _on_button_bar_configure(self, event) -> None:
        compact = event.width < 760
        if compact == self._button_bar_compact:
            return
        self._button_bar_compact = compact
        self._apply_button_bar_compact()

    def _button_text(self, button) -> str:
        try:
            return str(button.cget("text") or "")
        except Exception:
            return ""

    # (normal, compact) width per button label.  The labels name only what the
    # button switches *to* — "Scholar", "CourtListener", "Text", "PDF" — which
    # is what keeps a narrow window from crowding the controls off the bar.
    _SOURCE_BUTTON_WIDTHS = {
        "PDF": (64, 54),
        "PDF ▾": (78, 66),
        "No PDF": (78, 66),
        "Text": (72, 60),
        "Scholar": (92, 76),
        "CourtListener": (118, 96),
    }

    def _source_or_pdf_widths(self, button) -> tuple[int, int]:
        text = self._button_text(button)
        known = self._SOURCE_BUTTON_WIDTHS.get(text)
        if known is not None:
            return known
        if text.startswith("Finding PDF"):
            return 104, 90
        return 118, 96

    def _export_widths(self) -> tuple[int, int]:
        text = self._button_text(self._export_btn)
        if "Download" in text:
            return 112, 92
        return 104, 82

    def _apply_button_bar_compact(self) -> None:
        if getattr(self, "_chromeless", False):
            return              # the bar is never shown (see _build_ui)
        compact = bool(getattr(self, "_button_bar_compact", False))
        toggle_normal, toggle_small = self._source_or_pdf_widths(self._toggle_btn)
        pdf_normal, pdf_small = self._source_or_pdf_widths(self._pdf_btn)
        export_normal, export_small = self._export_widths()
        widths = (
            (self._export_btn, export_normal, export_small),
            (self._toggle_btn, toggle_normal, toggle_small),
            (self._pdf_btn, pdf_normal, pdf_small),
            (self._cl_btn, *self._source_or_pdf_widths(self._cl_btn)),
            (self._zoom_out_btn, 42, 34),
            (self._zoom_in_btn, 42, 34),
            (self._edit_citation_btn, 108, 88),
        )
        for btn, normal, small in widths:
            set_ui_button_width(btn, small if compact else normal)
            if widgets.CTK_AVAILABLE:
                try:
                    btn.configure(height=30 if compact else 34)
                except tk.TclError:
                    pass

    def _find_open(self) -> None:
        """Ctrl-F / Cmd-F: search the text — and, pressed again on an open
        find bar, put it away."""
        self._finder.toggle()

    def _find_step(self, delta: int) -> None:
        self._finder.step(delta)

    def _scroll_reader(self, direction: int) -> bool:
        """Arrow-key scroll the opinion text."""
        self._text.yview_scroll(direction, "units")
        return True

    def _zoom(self, delta: int) -> None:
        """Grow/shrink every font (delta 0 resets to default); Tk re-renders
        widgets when a named Font object is reconfigured, so resizing the
        shared Font instances restyles all existing text."""
        new = reader_font.step(self._base_size, delta)
        if new == self._base_size:
            return
        self._base_size = new
        for name, f in self._fonts.items():
            if name == "base":
                f.configure(size=new)
            elif name == "fnhead":
                f.configure(size=max(new - 2, 8))
            elif name == "pagenum":
                f.configure(size=max(new - 1, 8))
            elif name.startswith("fnt_"):
                small, sup = name[6] == "1", name[7] == "1"
                f.configure(
                    size=max(new - (3 if sup else 2 if small else 0), 7)
                )
        self._margins.set_size(new)
        # And the space between lines, and the width of the column.
        self._apply_leading()
        self._fit_reading_column()
        self._justifier.schedule()
        self._margins.redraw_soon()
        self._status_var.set(f"Text size: {new} pt")

    # ------------------------------------------------------------------
    # The page: leading, the reading column, links
    # ------------------------------------------------------------------

    #: Prose whose average character stands for the body face's, in sizing
    #: the reading column.
    _MEASURE_SAMPLE = (
        "The judgment of the Court of Appeals is reversed, and the case is "
        "remanded for further proceedings consistent with this opinion.")

    def _apply_leading(self) -> None:
        """Space the lines for the body face at its present size.

        Half the gap above every line and half below: Tk splits the space
        between a paragraph's wrapped lines (spacing2) that way itself, so
        spacing1 and spacing3 at half of it make every line's box the same —
        centred on its type, which is where the page gutter sets its numbers
        (see reader_margins.PageColumn)."""
        try:
            font = self._fonts["base"]
            em = abs(float(font.cget("size")))
            if float(font.cget("size")) > 0:            # points, not pixels
                em *= float(self._text.tk.call("tk", "scaling"))
            gap = max(0, round(self._LINE_HEIGHT * em
                               - font.metrics("linespace")))
            gap += gap % 2
            self._text.configure(spacing1=gap // 2, spacing2=gap,
                                 spacing3=gap // 2)
        except (KeyError, AttributeError, ValueError, tk.TclError):
            pass

    def _measure_px(self) -> int:
        """The reading column's width for the text, in pixels: _MEASURE_CHARS
        of the body face at its present size."""
        font = self._fonts["base"]
        size = font.cget("size")
        kept = getattr(self, "_measure_kept", None)
        if kept is not None and kept[0] == size:
            return kept[1]
        sample = self._MEASURE_SAMPLE
        px = int(font.measure(sample) / len(sample) * self._MEASURE_CHARS)
        self._measure_kept = (size, px)
        return px

    def _fit_reading_column(self) -> None:
        """Centre the page numbers and the opinion between the blank margins
        either side of them, the text no wider than the reading column; a
        window narrower than that gives the text all the room there is."""
        frame = getattr(self, "_text_frame", None)
        holder = getattr(self, "_text_holder", None)
        left = getattr(self, "_column_left", None)
        right = getattr(self, "_column_right", None)
        if None in (frame, holder, left, right):
            return
        try:
            if not holder.pack_propagate():
                return      # held at its width while the side panel opens
            total = frame.winfo_width()
            if total <= 1:
                return
            # What else stands in the row: the page gutter, the parts' rail,
            # the scrollbar, the side panel when it is open.
            beside = sum(
                w.winfo_reqwidth() for w in frame.pack_slaves()
                if w not in (left, right, holder)
                and w.pack_info().get("side") in ("left", "right"))
            text_w = self._measure_px() + 2 * int(self._text.cget("padx"))
            margin = max(0, (total - beside - text_w) // 2)
            for spacer in (left, right):
                if int(spacer.cget("width")) != margin:
                    spacer.configure(width=margin)
        except (KeyError, ValueError, tk.TclError):
            pass

    # A link shows itself by the hand the pointer becomes over it, not by an
    # underline: one drawn under the citation the pointer happened to rest
    # on only flickered across the opinion as it was read.
    def _on_link_enter(self, _event=None) -> None:
        self._text.config(cursor="hand2")

    def _on_link_leave(self, _event=None) -> None:
        self._text.config(cursor="")

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _font_tag(self, italic: bool, bold: bool, small: bool, sup: bool,
                  family: Optional[str] = None) -> str:
        fam = family or self._family
        prefix = "fnt_" if fam == self._family else "fna_"
        name = prefix + "".join("1" if f else "0" for f in (italic, bold, small, sup))
        if name not in self._fonts:
            size = self._base_size - (3 if sup else 2 if small else 0)
            f = tkfont.Font(
                family=fam,
                size=max(size, 7),
                slant="italic" if italic else "roman",
                weight="bold" if bold else "normal",
            )
            self._fonts[name] = f
            self._text.tag_configure(name, font=f, offset=4 if sup else 0)
        return name

    # Century Schoolbook is the Supreme Court's house typeface; prefer the
    # first installed variant for SCOTUS opinions.  Names vary by platform
    # (URW "Century Schoolbook L" on Linux, the TeX Gyre Schola clone, etc.).
    _SCOTUS_FONT_FAMILIES = (
        "Century Schoolbook",
        "New Century Schoolbook",
        "Century Schoolbook L",
        "Century Schoolbook Std",
        "TeX Gyre Schola",
        "Century",
        "Charter",      # macOS has none of them, but this book face
    )
    # Non-SCOTUS opinions use Palatino Linotype; the follow-on names cover
    # common Palatino-compatible installs on macOS/Linux before falling back to
    # Georgia when no Palatino family is available.
    _NON_SCOTUS_FONT_FAMILIES = (
        "Palatino Linotype",
        "Palatino",
        "Book Antiqua",
        "URW Palladio L",
        "TeX Gyre Pagella",
        "Georgia",
    )

    def _opinion_font_family(self) -> str:
        """Body font for the opinion text.

        Supreme Court decisions use Century Schoolbook variants where present;
        all other opinions prefer Palatino Linotype for consistent justification
        metrics, with compatible fallbacks for systems that lack the Windows
        font.
        """
        families = self._NON_SCOTUS_FONT_FAMILIES
        if self.citation.is_scotus:
            families = self._SCOTUS_FONT_FAMILIES + families
        return installed_family(families, self._win) or serif(self._win)

    # ------------------------------------------------------------------
    # Putting the opinion on screen
    # ------------------------------------------------------------------

    def _insert_span(self, span, block_tags: tuple, neutral: bool = False,
                     link: str = "") -> None:
        """Add *span* to the text, with the tag of the *link* it is in."""
        txt = self._text
        tags = list(block_tags)
        if span.pagenum:
            page = starred_page(span.text)
            if page is not None:
                self._cur_page = page
                self._places.begin_page(self._cur_page)
            tags.append("pagenum")
            txt.insert("end", span.text, tuple(tags))
            return
        tags.append(self._font_tag(
            span.italic, span.bold, span.small, span.sup,
            family=serif(txt) if neutral else None,
        ))
        if span.underline:
            tags.append("underline")
        if span.fnref:
            # A footnote's marker in the text: a click goes to the note, and
            # the pointer over it shows the note's words.
            fid = span.fnref
            self._notes.called(fid, self._cur_page)
            link = self.links.new(("fnref", fid))
            txt.tag_bind(link, "<Enter>", lambda event: self._fn_tip.show(
                event, self._notes.words.get(fid, "")))
            txt.tag_bind(link, "<Leave>", lambda _event: self._fn_tip.hide())
        elif span.fndef:
            # The number heading a note: a click goes back to its marker.
            self._notes.headed(span.fndef)
            link = self.links.new(("fndef", span.fndef))
        if link:
            tags += ["citelink", link]
        txt.insert("end", span.text, tuple(tags))

    def _insert_plain_text(self, text: str) -> None:
        """Add an opinion that is one unstyled *text*, its citations
        linked."""
        for piece, link in self.links.plain_pieces(
                text, self._is_state_case()):
            self._text.insert("end", piece,
                              ("citelink", link) if link else ())

    def _render_footnotes(self, footnotes: list, part_tag: Optional[str]) -> None:
        """Insert a part's footnote blocks, noting where each note is and its
        number, so a passage in one can be cited to it ("12 n.4")."""
        notes = self._notes
        fid = None      # the note the blocks now belong to
        for block in footnotes:
            first = block.spans[0] if block.spans else None
            body = "".join(s.text for s in block.spans if not s.pagenum)
            num = ""
            heads = first.fndef if first is not None else ""
            if heads:
                num = first.text.strip().strip("[]")
            else:
                m = FN_BODY_MARK_RE.match(body.lstrip())
                if m:
                    num = (m.group(1) or m.group(2) or "").strip()
            # Its words, for the tip over its marker.
            body = re.sub(r"\s+", " ", body).strip()
            if heads:
                fid = heads
                notes.words[fid] = body
            elif fid is not None and body:
                notes.words[fid] += " " + body
            if num:
                notes.begin(num, heads)
            self._insert_block(block, part_tag)
        notes.finish()

    def _insert_block(self, block, part_tag: Optional[str]) -> None:
        self._places.begin_block(block)
        if block.kind == "center":
            block_tags: tuple = ("center",)
        elif block.kind == "blockquote":
            block_tags = ("blockquote",)
        elif block.kind == "heading":
            block_tags = ("heading",)
        else:
            block_tags = ()
        if part_tag:
            block_tags = block_tags + (part_tag,)
        # The reporter citation lines at the top of a SCOTUS opinion ("512
        # U.S. 477 (1994)") are reference scaffolding, not the Court's prose,
        # so keep them out of the Century Schoolbook body face.
        neutral = self.citation.is_scotus and block.kind in (
                "center", "heading") and bool(
            _CITE_ONLY_LINE_RE.match(
                re.sub(r"\s+", " ",
                       "".join(s.text for s in block.spans if not s.pagenum)).strip()
            )
        )
        for span, link in self.links.pieces(block):
            self._insert_span(span, block_tags, neutral=neutral, link=link)
        self._text.insert("end", "\n\n", block_tags)

    def _is_state_case(self) -> bool:
        return is_state_case(self._item, self.copies.best.blocks,
                             self.citation.header_cites)

    def _rendered_regions(self) -> list:
        """``(where it begins, its kind, its label)`` for each part of the
        opinion on screen."""
        parts = self.copies.shown.parts
        return [(start, parts[p].kind, parts[p].label)
                for start, _end, p in self._places.parts()
                if p < len(parts)]

    def _parts_on_screen(self) -> list:
        """The same, or nothing while one part is shown by itself."""
        return [] if self._current_part is not None else (
            self._rendered_regions())

    def _render(self, copy: OpinionCopy) -> None:
        """Put *copy* of the opinion on screen, or the part of it chosen."""
        self.copies.shown = copy
        txt = self._text
        txt.config(state="normal")
        self._justifier.text_replaced()
        self._places.clear()
        self.scan_places.clear()
        txt.delete("1.0", "end")
        self._fn_tip.hide()
        self.copier.hide_preview()
        self._notes.clear()
        self._cur_page: Optional[int] = None
        self.links.start(copy.parts, copy.words, self._is_state_case())
        if (self._current_part is not None
                and self._current_part >= len(copy.parts)):
            # Two sources can divide one opinion differently.
            self._current_part = None
        if not copy.parts:
            self._insert_plain_text(copy.words or "(no text)")
        elif self._current_part is not None:
            self._insert_part(copy, self._current_part)
        else:
            before = None
            for which, part in enumerate(copy.parts):
                box = self._PART_BOX_TAGS.get(part.kind)
                if box and part.kind == before:
                    # White between two dissents, or two concurrences, so
                    # they read as separate opinions and not one tinted block.
                    txt.insert("end", "\n")
                start = txt.index("end-1c")
                self._insert_part(copy, which)
                if box:
                    txt.tag_add(box, start, txt.index("end-1c"))
                before = part.kind
        txt.config(state="disabled")
        # Its pages may follow another reporter than those of the copy shown
        # before it did: cite the one these follow.
        self._cite_to_text_on_screen()
        self._offer_other_views(copy)
        self._zoom_out_btn.configure(text="A−")
        self._zoom_in_btn.configure(text="A+")
        self._finder.refresh()
        self._refresh_pdf_button()
        self._look_for_scan()
        self._refresh_outline()
        self._justifier.schedule()
        self._margins.redraw_soon()
        if copy.is_scholar:
            self._saved_pages.look(copy.parts, self._scholar_id(),
                                   self.citation.native_cite(copy.blocks))
        self.scan_places.install()
        self.scan_places.arrive()

    def _insert_part(self, copy: OpinionCopy, which: int) -> None:
        """Add one of the opinion's writings, with its footnotes."""
        txt, part = self._text, copy.parts[which]
        start = txt.index("end-1c")
        self._cur_page = copy.page_at(which) or self._cur_page
        for block in part.blocks:
            self._insert_block(block, None)  # body text stays black
        if part.footnotes:
            txt.insert("end", "Footnotes\n\n", ("fnhead",))
            self._render_footnotes(part.footnotes, None)
        self._places.add_part(start, which)

    def _offer_other_views(self, copy: OpinionCopy) -> None:
        """Say which copy is on screen, and offer what else there is to see:
        the scan, and the copy that is not showing."""
        version = f"{copy.label} version"
        self._status_var.set(
            f"{len(copy.plain or copy.words):,} characters | {version}"
            + (f" | {copy.note}" if copy.is_scholar and copy.note else ""))
        self._source_var.set(copy.url or (
            "CourtListener (REST API)" if copy.kind == "courtlistener"
            else "" if copy.is_scholar else copy.label))
        style_ui_button(self._toggle_btn, primary=copy.is_scholar)
        if copy.is_scholar:
            # The first button is the scan's, and the other copy has its own.
            self._toggle_btn.configure(text="Finding PDF...",
                                       command=self.scan_view.view,
                                       state="disabled")
            self._hide_pdf_button()
            self._show_cl_button()
        else:
            self._toggle_btn.configure(
                text="Scholar", command=self._toggle_source,
                state="normal" if self.copies.scholar_url else "disabled")
            self._hide_cl_button()
            self._pack_courtlistener_action_buttons()

    def _on_text_configure(self, _event=None) -> None:
        """Reflow what depends on the text's size.  The justification depends
        on its width alone and is dear to redo; the margins track its height
        too, and are cheap."""
        self._justifier.text_resized()
        self._margins.redraw_soon()

    def _on_yscroll(self, first: str, last: str) -> None:
        vsb = getattr(self, "_vsb", None)
        if vsb is not None:
            vsb.set(first, last)
        # The reader moving the opinion — wheel, keys, scrollbar — holds the
        # scan's background reading back until the scrolling stops (see
        # load_watch.ui_busy).  Told apart by the line at the top: Tk also reports here
        # while it is still measuring a long opinion's lines, which changes
        # the fractions but not what is on screen.
        try:
            top = self._text.index("@0,0")
        except tk.TclError:
            top = None
        if top != getattr(self, "_yscroll_top", None):
            self._yscroll_top = top
            load_watch.ui_busy()
        self._margins.text_scrolled()

    # ------------------------------------------------------------------
    # Bluebook citation
    # ------------------------------------------------------------------

    def _look_up_citation(self) -> None:
        """Ask, in the background, for what the opinion leaves open about its
        citation (see citation_lookup)."""
        lookup = self.citation.lookup()
        if not lookup.needed():
            return
        client = None
        app = self._app
        if app is not None and lookup.asks_courtlistener():
            try:
                if app._token_var.get().strip():
                    client = app.get_client()
            except Exception:
                client = None
        fetcher = self._scholar_fetcher() if lookup.year else None

        def run() -> None:
            learned = lookup.run(client, fetcher, self.copies.scholar_url)
            if learned is not None:
                self._post(self._citation_learned, learned)

        threading.Thread(target=run, daemon=True).start()

    def _citation_learned(self, learned) -> None:
        old_history_key = self._history_key()
        self.citation.learn(learned)
        self._retitle_for_citation(old_history_key)

    def _retitle_for_citation(self, old_history_key: str,
                              edited: bool = False) -> None:
        """Name the window by the citation as it now stands, and tell the
        windows named after this case's scan — this window's own scan viewer,
        and the viewer this opinion is built into — so their titles agree
        with the citation Copy with citation gives (see
        case_citation.with_citation_facts)."""
        try:
            title = self.citation.title()
            if title and self._win.winfo_exists():
                self._win.title(title)
                # Keep the History dropdown's label in step with the
                # citation (court/year, reporter), without re-promoting it.
                app = self._app
                if hasattr(app, "history"):
                    app.history.retitle(old_history_key, title)
                if hasattr(app, "recent_cases"):
                    app.recent_cases.learned(self.citation.as_item())
        except tk.TclError:
            pass
        self.scan_view.retitle()
        host = self._win
        if isinstance(host, EmbeddedCaseHost):
            # A reader beside a scan does not name the viewer (the scan's
            # citation does) — but an edited citation is the reader's word on
            # what the case is called, so the viewer hears of it.
            if edited:
                host.citation_edited()
            else:
                host.citation_changed()

    def _cite_to_text_on_screen(self) -> None:
        """Cite the case to the reporter whose pages the text on screen gives
        (see OpinionCitation.follow)."""
        old_history_key = self._history_key()
        if self.citation.follow(self.copies.shown.blocks,
                                self.copies.scholar_url):
            self._retitle_for_citation(old_history_key)

    def _case_citation(self, pin: Optional[str] = None, writer: str = "",
                       **wording) -> tuple[str, str]:
        """This case's citation as (plain, RTF); *wording* is the rest of
        what :func:`case_citation.case_citation` takes."""
        return case_citation.case_citation(
            self.citation.facts, pin, edited=self.citation.edited,
            en_banc=self._writers.en_banc(),
            # An opinion in chambers is cited so from anywhere in it, its
            # caption and syllabus too.
            writer=writer or self._writers.in_chambers(), **wording)

    def _cite_case(self, for_text: bool) -> tuple[str, str]:
        """The case's citation by itself, or the form a textual sentence
        gives it."""
        name = None
        if for_text:
            # An edited citation has a name of its own.
            name = "" if self.citation.edited else (
                case_citation.name_in_text(
                    self.citation.facts,
                    (self.citation.cite, *self.citation.header_cites,
                     *(self._item.get("citation") or [])),
                    self.copies.best.blocks))
        return self._case_citation(inline=True, text_name=name)

    def _cite_passage(self, passage: Optional[tuple[str, str]],
                      **wording) -> tuple[str, str]:
        """The citation for a *passage* of the text, given as where it starts
        and ends: with its page, and whose opinion it is from.  None is the
        text on screen as a whole, which has a writer if it is one part by
        itself."""
        pages = self._pages_on_screen()
        pin = None
        if passage and pages is not None:
            pin = pin_cites.pin_cite(self._text, self._notes, pages, *passage)
        parts = self.copies.shown.parts
        which = self._current_part
        if which is None and passage:
            within = self._text.compare
            which = next((part for start, end, part
                          in self._places.parts()
                          if within(passage[0], ">=", start)
                          and within(passage[0], "<", end)), None)
        writer = ""
        if which is not None and which < len(parts):
            writer = self._writers.parenthetical(parts[which])
            if passage and not writer and parts[which].kind == "majority" \
                    and self._is_pluralitys(passage[0], which):
                writer = "plurality opinion"
        slip = passage is not None and isinstance(pages, pin_cites.SlipPages)
        page = pages.page_at(passage[0]) if slip and not writer else None
        if page is not None:
            # Page 2 of the syllabus is not page 2 of the opinion; and a text
            # in one piece does not say whose the opinion is.
            writer = ("syllabus" if page.syllabus else "" if parts
                      else self._writers.by_byline(page.byline))
        return self._case_citation(
            pin, writer, slip=slip,
            report=(pages.cite if isinstance(pages, pin_cites.ScanPages)
                    else ""), **wording)

    def _is_pluralitys(self, at: str, which: int) -> bool:
        """Whether *at*, in the lead opinion, the part *which*, is in a Part
        of it that only a plurality joined."""
        lead = pluralities.lead_of(self.copies.shown.parts)
        if lead is None:
            return False
        text = self._text
        start, end = next(((start, end) for start, end, part
                           in self._places.parts() if part == which),
                          ("1.0", "end-1c"))
        notes = self._notes.within(start, end)
        called = [note for note in notes
                  if text.compare(note.start, "<=", at)
                  and text.compare(at, "<", note.end)]
        if called:
            at = self._notes.marker("fnref", called[0].fid) or ""
            if not at:
                return False
        if notes:
            end = notes[0].start    # they are gathered after the opinion
        if text.compare(at, ">=", end):
            return False
        return pluralities.Pluralities(
            text.get(start, end), [(0, "majority", "")], lead=lead
        ).part(len(text.get(start, at))) is not None

    def _page_numbers(self) -> tuple:
        """The page numbers to show beside the text: its own, and those found
        from its scan (see reader_margins.PageColumn)."""
        printed = self._places.pages
        return printed, self.scan_places.numbered(
            reported=bool(printed) or self._begins_on() is not None)

    def _begins_on(self) -> Optional[int]:
        """The star page in effect where the one part on screen begins, if one
        is: it can be all on that page, with no star of its own."""
        part = self._current_part
        return None if part is None else self.copies.shown.page_at(part)

    def _pages_on_screen(self):
        """The pages to cite the text on screen to, if it has any: the U.S.
        Reports' found from its scan, or else its own star pages — whichever
        source the text came from, so long as it prints them — or else, for
        an opinion that no report has numbered yet, its slip opinion's."""
        found = self.scan_places.cited_pages()
        if found is not None:
            return found
        begins_on = self._begins_on()
        if begins_on is None and not self._text.tag_ranges("pagenum"):
            found = self.scan_places.cited_slip_pages()
            if found is not None or not self.copies.shown.is_scholar:
                return found
            # Google Scholar marks none in a case all on one page — of the
            # report it is headed by, and not of another it is cited to.
            blocks = self.copies.shown.blocks
            if first_star_page(blocks) is None and heading_cite(blocks) and (
                    first_page(heading_cite(blocks))
                    != first_page_cited(self.citation.facts)):
                return None
        return pin_cites.StarPages(self._text, self.citation.facts, begins_on)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _export_document(self) -> OpinionDocument:
        """The text on screen, to be laid out as a document."""
        def byline(part) -> str:
            return (self._writers.lead_author(part) if part.kind == "majority"
                    else self._writers.parenthetical(part))

        return OpinionDocument(
            text=self._text, notes=self._notes,
            citation=self._case_citation()[0],
            name=case_citation.citation_name(self.citation.facts,
                                             self.citation.edited),
            cite=self.citation.cite, parts=self.copies.shown.parts,
            regions=self._places.parts(), byline=byline)

    def _opinion_rtf(self) -> str:
        """The opinion in Rich Text: all of it, for Google Scholar's copy,
        and for another the text as it is on screen."""
        if self.copies.shown.is_scholar and self.copies.shown.parts:
            return self._with_full_view(lambda: self._export_document().rtf())
        return self._export_document().rtf_undivided()

    def _opinion_latex(self) -> str:
        return self._with_full_view(lambda: self._export_document().latex())

    def _export_stem(self) -> str:
        """The name to file an export of the text under."""
        return build_default_filename(
            case_citation.record_to_file(self._item, self.citation.facts))

    def _with_full_view(self, build):
        """Run *build* with the full opinion rendered, restoring a
        single-part view afterwards."""
        part, copy = self._current_part, self.copies.shown
        if part is None or not copy.parts:
            return build()
        self._current_part = None
        self._render(copy)
        try:
            return build()
        finally:
            self._current_part = part
            self._render(copy)

    # ------------------------------------------------------------------
    # The side panel: the case's details, the cases citing it, its docket…
    # ------------------------------------------------------------------

    def _open_case(self) -> OpenCase:
        """The case as the side panel's views look it up."""
        copy = self.copies.best
        return OpenCase(
            name=self.citation.facts.get("name", ""), cite=self.citation.cite,
            year=self.citation.facts.get("year", ""),
            court_id=str(self.citation.facts.get("court_id") or ""),
            is_scotus=self.citation.is_scotus,
            header_cites=self.citation.header_cites,
            item=self._item, blocks=copy.blocks, parts=copy.parts,
            text=copy.words, scholar_url=self.copies.scholar_url)

    def _make_side_panel(self, parent: tk.Misc,
                         beside_scan: bool = False) -> SidePanel:
        """The side panel, in *parent*.  One *beside_scan* offers what a
        reader looking at the pages asks for, and the Court's recent opinions,
        a glance at what is new; related cases and the outline want the room a
        window has."""
        panel = self._panel = SidePanel(
            parent, self.side_panel_width, self._status_var.set,
            on_refresh=lambda: (briefs.look(), recap.look()))
        around = CaseWindow(
            app=self._app, window=self._win, case=self._open_case,
            filing=self.scan.record, post=self._post,
            status=self._status_var.set)
        details = CaseDetailsView(panel, around)
        citing = CitingView(panel, around, scholar=self._scholar_fetcher)
        briefs = ScotusDocketView(panel, around, on_found=lambda: offer())
        recent = RecentScotusView(panel, around, self._open_court_opinion)
        related = RelatedCasesView(
            panel, around, lambda case: self._follower.open_related(case))
        self._outline = OutlineView(panel, self._text, self._rendered_regions,
                                    lambda at: self._jumps.to_line(at))

        def offer() -> None:
            views = {"Case details": details, "Citing cases": citing}
            # A docket is the Supreme Court's briefs, once its site or
            # SCOTUSblog is found to have the case, or a lower federal
            # court's own, once the RECAP archive is.
            if briefs.found:
                views["Docket"] = briefs
            elif recap.found is not None:
                views["Docket"] = recap
            views["Recent SCOTUS"] = recent
            if not beside_scan:
                views["Related cases"] = related
                views["Outline"] = self._outline
            panel.offer(views)

        recap = RecapDocketView(panel, around, on_found=offer)
        offer()
        return panel

    def fill_side_panel(self, host: tk.Misc) -> None:
        """Stand the side panel in *host*, a column beside the scan this
        reader is the text of (see FloatingPdfWindow._details_column)."""
        self._make_side_panel(host, beside_scan=True).frame.pack(
            fill="both", expand=True)
        self._panel_on.set(True)
        self._panel.refresh()

    def _toggle_side_panel(self) -> None:
        """Open or close the panel, as the "Side panel" checkbox now says."""
        self._panel_room.set(self._panel_on.get())

    def _show_side_panel(self, on: bool) -> None:
        """Pack or unpack the panel itself."""
        if on:
            panel = self._panel or self._make_side_panel(self._text_frame)
            panel.frame.pack(side="right", fill="y", before=self._vsb)
            panel.refresh()
        elif self._panel is not None:
            self._panel.frame.pack_forget()
        # The panel takes its width from the row the reading column is
        # centred in, wherever the window could not grow to hold it.
        self._fit_reading_column()

    def _refresh_outline(self) -> None:
        """Rebuild the outline on show after the text has been."""
        if (self._panel is not None and self._panel_on.get()
                and self._panel.view is self._outline):
            self._outline.show()

    def _scholar_fetcher(self):
        """Google Scholar's fetcher, or None where it cannot be asked."""
        if self._app is None:
            return None
        try:
            return self._app.scholar_fetcher()
        except Exception as exc:
            print(f"[reader] Google Scholar unavailable: {exc}")
            return None

    def _open_court_opinion(self, url: str, name: str, **found) -> None:
        """Open an opinion the Recent SCOTUS view links to."""
        self._app.open_supreme_court_pdf(
            self._win, url, name, status=self._status_var.set, **found)

    def _side_panel_key(self, _event=None):
        """The bare "s" key opens the side panel, or closes it — unless focus
        is in a field that takes typing, such as the Find bar's."""
        if typing_in(self._win):
            return None
        self._panel_on.set(not self._panel_on.get())
        self._toggle_side_panel()
        return "break"

    def _toggle_source_bar_from_menu(self) -> None:
        """Apply the Window menu's "Show Source Bar" checkbutton, which Tk has
        already flipped in _source_bar_var by the time this runs."""
        self._apply_source_bar_visibility()

    def _apply_source_bar_visibility(self) -> None:
        """Show or hide the source bar to match _source_bar_var, keeping it
        anchored above the opinion when shown."""
        bar = getattr(self, "_source_bar", None)
        if bar is None:
            return
        try:
            if self._source_bar_var.get():
                bar.pack(fill="x", padx=12, pady=(12, 0),
                         before=self._text_frame)
            else:
                bar.pack_forget()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Citation links
    # ------------------------------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass  # window closed while a background fetch was running

    def _follow_link(self, tag: str) -> None:
        kind, value = self.links.actions.get(tag) or ("", "")
        if kind in ("fnref", "fndef"):
            self._jumps.to_note("fndef" if kind == "fnref" else "fnref",
                                value)
        else:
            self._follower.follow(self.links, tag)

    def jump_to_cite_page(self, cite: str, pin: str) -> None:
        """Go to what a pin cite names (see PinJumps.to_pin)."""
        self._jumps.to_pin(cite, pin)

    def jump_to_citing_place(self, place: CitingPlace) -> None:
        """Go to where the opinion cites the case it was opened from."""
        self._jumps.to_citing(place, lambda: next(
            (start for start, kind, _label in self._rendered_regions()
             if kind != "header"), "1.0"))

    # ------------------------------------------------------------------
    # The copies of the opinion, and switching between them
    # ------------------------------------------------------------------

    def _toggle_source(self) -> None:
        """Show the other source's copy, fetching CourtListener's if none is
        here yet."""
        copies = self.copies
        wanted = copies.other if copies.shown.is_scholar else copies.scholar
        if wanted is not None:
            self._render(wanted)
        elif copies.shown.is_scholar and self._finding.courtlistener(
                self.citation.cite, self.citation.facts.get("name", ""),
                self._other_copy_came, self._other_copy_failed):
            self._toggle_btn.configure(state="disabled")
            self._status_var.set("Fetching CourtListener text…")

    def _other_copy_came(self, copy: OpinionCopy) -> None:
        self.copies.add(copy)
        self._readings.align_new_copies()
        self._render(copy)

    def _other_copy_failed(self, message: str) -> None:
        self._toggle_btn.configure(state="normal")
        self._status_var.set(f"CourtListener: {message}")
        messagebox.showerror("CourtListener", message, parent=self._win)

    def search_scholar(self) -> None:
        """Another source's text is on screen because Google Scholar's first
        case didn't match: keep looking for its copy, to offer when found."""
        if self._scholar_fetcher() is not None:
            self._finding.scholar(self.attach_scholar)

    def retry_scholar(self, cite: str, url: str, name: str = "",
                      attempts: int = 3) -> None:
        """Another source's text is on screen because a Google Scholar link
        failed: keep trying it (see CopyFinder.scholar_again)."""
        self._finding.scholar_again(cite, url, name, self.attach_scholar,
                                    attempts)

    def attach_scholar(self, url: str, html: str, note: str = "") -> None:
        """Take Google Scholar's copy of the opinion, come after another
        source's went up, and offer to show it."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        copy = scholar_copy(url, html, note)
        if not copy.words.strip():
            return
        self.copies.add(copy)
        self._writers.label_lead(copy.parts)
        self._saved_pages.forget()
        self._readings.align_new_copies()
        shown = self.copies.shown
        if not shown.is_scholar:
            self._toggle_btn.configure(state="normal")
            self._safe_status(
                f"{len(shown.plain or shown.words):,} characters | "
                f"{shown.label} version | Google Scholar version available "
                "— use the button to switch")
        # Built into the floating viewer, this reader's own bar is never
        # shown: the viewer's strip offers the switch, on its reload button.
        arrived = getattr(self._win, "scholar_text_arrived", None)
        if callable(arrived):
            arrived()

    def show_scholar_in_place(self) -> bool:
        """Put Google Scholar's copy, found since this window opened on
        another source's (see attach_scholar), in place of the text on
        screen, at the passage being read as near as the two copies allow.
        The floating viewer's reload button.  Returns whether it did."""
        if not self.copies.scholar_waits:
            return False
        txt = self._text
        runs, fraction = reading_place(txt)
        # Nothing queued for the old text may move the view off that passage
        # once the new one is up.
        self.scan_places.forget()
        self._jumps.forget()
        self._render(self.copies.scholar)
        index = find_reading_place(txt, runs, fraction)
        mark = "__scholar_reload_place"
        if index:
            try:
                txt.mark_set(mark, index)
                txt.mark_gravity(mark, "left")
            except tk.TclError:
                index = None

        def go() -> None:
            try:
                if index:
                    txt.yview(mark)
                    txt.mark_unset(mark)
                else:
                    txt.yview_moveto(fraction)
                self._margins.text_scrolled()
            except tk.TclError:
                pass

        self._win.after_idle(go)
        return True

    # ------------------------------------------------------------------
    # The scan
    # ------------------------------------------------------------------

    def _texts_to_align(self) -> dict[str, object]:
        """The copies of the opinion as a worker can match them to a scan,
        each against the reporter its own pages follow."""
        sources: dict[str, object] = {}
        for copy in self.copies:
            cite = self.citation.native_cite(copy.blocks)
            if copy.parts:
                sources[copy.mode] = opinion_location.build_text_source(
                    copy.parts, native_cite=cite)
            elif copy.words:
                sources[copy.mode] = opinion_location.build_plain_text_source(
                    copy.words, native_cite=cite)
        return sources

    def _scan_aligned(self, maps: dict, on_show: bool) -> None:
        """Copies of the opinion have been matched to a scan of it."""
        scholar = self.copies.scholar
        if scholar is not None:
            self._saved_pages.keep(scholar.parts, self._scholar_id(),
                                   maps.get(scholar.mode))
        if on_show:
            self.scan_places.install()

    def _saved_pages_came(self) -> None:
        if self.copies.shown.is_scholar:
            self.scan_places.install()

    def _scholar_id(self) -> str:
        return scholar_id_of(self._item, self.copies.scholar_url)

    def _post_pdf_menu(self) -> None:
        btn = self._active_pdf_button()
        if btn is None:
            return
        menu = tk.Menu(self._win, tearoff=0)
        for choice in self.scan.choices:
            menu.add_command(
                label=choice.label or choice.cite,
                command=lambda c=choice: self.scan_view.choose(c),
            )
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    def _pack_courtlistener_action_buttons(self) -> None:
        """Pack right-side actions so View PDF stays second from the right."""
        scholar = getattr(self, "_toggle_btn", None)
        pdf = getattr(self, "_pdf_btn", None)
        if scholar is None or pdf is None:
            return
        for btn in (scholar, pdf):
            try:
                if btn.winfo_ismapped():
                    btn.pack_forget()
            except tk.TclError:
                return
        pdf.pack(side="right", padx=4)
        scholar.pack(side="right", padx=4)

    def _hide_pdf_button(self) -> None:
        btn = getattr(self, "_pdf_btn", None)
        if btn is not None and btn.winfo_ismapped():
            btn.pack_forget()

    def _can_show_courtlistener(self) -> bool:
        """Whether a CourtListener view is reachable from this Scholar window —
        the original CL opinion it opened from, or a cluster/reporter citation
        to fetch the equivalent."""
        return bool(
            self.copies.other or self._item.get("cluster_id") or self._item.get("id")
            or self.citation.cite
        )

    def _show_cl_button(self) -> None:
        """Reveal the 'CourtListener Text' button in the Scholar view when a
        CourtListener view can be reached (the mirror of _show_pdf_button)."""
        btn = getattr(self, "_cl_btn", None)
        if btn is None:
            return
        style_ui_button(btn, primary=False)
        if self._can_show_courtlistener():
            if not btn.winfo_ismapped():
                btn.pack(side="right", padx=4)
        elif btn.winfo_ismapped():
            btn.pack_forget()

    def _hide_cl_button(self) -> None:
        btn = getattr(self, "_cl_btn", None)
        if btn is not None and btn.winfo_ismapped():
            btn.pack_forget()

    def _active_pdf_button(self):
        if self.copies.shown.is_scholar:
            return getattr(self, "_toggle_btn", None)
        return getattr(self, "_pdf_btn", None)

    def _refresh_pdf_button(self) -> None:
        btn = self._active_pdf_button()
        if btn is None:
            return
        try:
            if self.scan.found:
                several = len(self.scan.choices) > 1
                style_ui_button(btn, primary=True)
                btn.configure(state="normal",
                              text="PDF ▾" if several else "PDF",
                              command=(self._post_pdf_menu if several
                                       else self.scan_view.view))
            elif self.scan.found is False:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="No PDF")
            else:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="Finding PDF...")
            self._apply_button_bar_compact()
        except tk.TclError:
            pass

    def _pdf_button_busy(self) -> None:
        """The scan has been asked for, and is on its way."""
        try:
            self._active_pdf_button().configure(state="disabled")
        except tk.TclError:
            pass

    def _look_for_scan(self) -> None:
        """Find the opinion's scan in the background, so that the PDF button
        is live, or greyed out, by the time it is wanted."""
        if self._chromeless and not self._standalone_embed:
            return      # built into the viewer that is showing the scan
        # The window of a text that no scan was found for shows the pages as
        # soon as they come, so they are wanted whatever *prefetch_pdf* says.
        self.scan.look(download=self._prefetch_ok or self._standalone_embed,
                       measure=self._standalone_embed)

    def _scan_looked_for(self, found: bool) -> None:
        self.scan_view.looked(found)
        window = getattr(self._win, "_window", None)
        if self._standalone_embed and hasattr(window, "attach_scan"):
            self.scan_view.show_in(window)

    def receive_race_scan(self, data: bytes, url: str, page_meta=None,
                          item: "Optional[dict]" = None) -> None:
        """The scan the case's opening was also looking for (see
        CaseOpenRace) has come, after this text opened."""
        if self._text_view_alive():
            self.scan.receive(data, url, page_meta, item)

    def race_scan_missing(self) -> None:
        """The case's opening found no scan by the citation."""
        if self._text_view_alive():
            self.scan.look_after_all(measure=self._standalone_embed)

    def _embed_text_reader(self, host):
        """Render this opinion inside the floating viewer — what its T button
        shows in place of the scan.

        Built from the ingredients this window already holds, so the text
        appears at once and nothing is fetched a second time; the copy is
        chromeless, taking its controls from the viewer's own strip.

        The scan on show and this window's analysis of it go across too — that
        analysis carries the alignment between the opinion and the pages, which
        is what lets the viewer's T and P keep the reader's place."""
        url, html, kwargs = self.copies.best.opened_on()
        kwargs.update(item=dict(self._item), prefetch_pdf=False,
                      chromeless=True)
        if self.scan.shown:
            kwargs["initial_pdf"] = self.scan.shown
            kwargs["initial_pdf_analysis"] = self._readings.hand_over(
                self.scan.shown[1])
        return ReaderWindow(host, self._app, url, html, **kwargs)

    def _text_view_alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except (AttributeError, tk.TclError):
            return False

    def _live_parent(self):
        """A window to hang a dialog on.  This reader's own while it is open —
        but a floating PDF viewer outlives it, and Save and Print still work
        from there, so the application root stands in once it has closed."""
        if self._text_view_alive():
            return self._win
        root = getattr(self._app, "root", None) if self._app is not None else None
        return root if root is not None else self._win

    def _safe_status(self, text: str) -> None:
        """Report progress, if there is still a status bar to report it to."""
        try:
            self._status_var.set(text)
        except tk.TclError:
            pass
