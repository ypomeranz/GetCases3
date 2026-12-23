"""Fetching a PDF and showing it: a case's scan, or a page of the Statutes at
Large or the Federal Register.

The window downloads the file, works out its text, links and opinion parts,
finds the case's text in the background, and hands the pages to
:class:`floating_pdf.FloatingPdfWindow` to be read in.
"""

from __future__ import annotations

import re
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

import case_law_files
import opinion_location
import pdf_fetch
import pdf_pane
import pdf_printing
import print_citation
import slip_opinion
import widgets
from case_law_files import (
    case_law_json_for_pdf_url,
    CASE_LAW_NUMBERED_PDF_RE,
    CaseLawPageOpinion,
    match_page_opinion,
)
from case_matching import state_court_cite
from cite_forms import bluebook_display_name, cluster_citations_to_strings
from floating_pdf import FloatingPdfWindow
from load_watch import reporting_to, yield_to_ui
from open_links import open_citation_in_browser
from pdf_fetch import is_courtlistener_url
from pdf_pane import PdfPane
from pdf_text import (
    citation_links_from_visible_pdf_text,
    extract_pdf_text_and_style,
)
from print_dialog import print_pdf_file
from reader_keys import (
    accel_sequences,
    bind_reader_page_keys,
    bind_reader_scroll_keys,
)
from reading_cache import bookmark_pdf_delete, bookmark_pdf_save
from scan_names import (
    case_law_reporter_cite,
    is_redacted_case_pdf,
    is_statutes_at_large_pdf,
    is_us_reports_pdf,
    named_temp_pdf_path,
    scan_citation_item,
)
from scan_process import detect_links
from scholar_caption import scholar_caption_name
from source_texts import CasePdfTextSource, case_pdf_text_source
from text_links import federal_constitution_only_pages
from widgets import (
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    UI,
    ui_button,
    ui_frame,
    ui_label,
    ui_toplevel,
)
from window_menus import install_history_menubar, install_window_menubar


def client_for_window(app) -> "Optional[object]":
    """The window's CourtListener client for the running-head lookup, or
    None when the app (or its token) isn't available.  Main thread only —
    the token lives in a tk variable."""
    try:
        if app is not None and app._token_var.get().strip():
            return app._get_client()
    except Exception:
        pass
    return None


def stat_cite_from_url(url: str) -> str:
    """Bluebook label for a GovInfo Statutes at Large/Federal Register URL."""
    m = re.search(r"/statute/(\d+)/(\d+)", url or "")
    if m:
        return f"{m.group(1)} Stat. {m.group(2)}"
    m = re.search(r"/fr/(\d+)/(\d+)", url or "")
    if m:
        return f"{m.group(1)} Fed. Reg. {int(m.group(2)):,}"
    return "Official publication"


def choose_case_law_page_opinion(
    parent: tk.Misc, opinions: list[CaseLawPageOpinion], title: str,
    bring_to_front=None,
) -> Optional[CaseLawPageOpinion]:
    """Ask which CAP case to open when several begin on one reporter page.
    *bring_to_front* puts the dialog before whatever is in front — a
    citation clicked in Chrome leaves the app behind the browser."""
    dlg = ui_toplevel(parent)
    ensure_modern_ttk_styles(dlg)
    dlg.title("Choose Case")
    dlg.geometry("640x330")
    if parent.winfo_viewable():
        dlg.transient(parent)
    ui_label(
        dlg,
        f"{len(opinions)} cases begin at {title}. Pick the case to open:",
        size=13, weight="bold", anchor="w",
    ).pack(anchor="w", fill="x", padx=14, pady=(12, 0))
    box = ui_frame(dlg, card=True)
    box.pack(fill="both", expand=True, padx=12, pady=(8, 8))
    lb_kw = dict(activestyle="dotbox", borderwidth=0, highlightthickness=0)
    if widgets.CTK_AVAILABLE:
        lb_kw.update(
            bg=UI["window"], fg=UI["text"],
            selectbackground=UI["selection"],
            selectforeground=UI["text"], font=("TkDefaultFont", 11),
        )
    lb = tk.Listbox(box, **lb_kw)
    sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
    lb.configure(yscrollcommand=sb.set)
    pad = 8 if widgets.CTK_AVAILABLE else 0
    sb.pack(side="right", fill="y", pady=pad, padx=(0, pad))
    lb.pack(side="left", fill="both", expand=True, padx=(pad, 0), pady=pad)
    for i, opinion in enumerate(opinions, 1):
        label = case_law_files.case_law_opinion_name(opinion) or f"Opinion {i}"
        # Cases in different books (see readings_to_ask): which book each
        # is in, and when and where it was decided.
        if getattr(opinion, "cite", ""):
            paren = getattr(opinion, "paren", "")
            label += f", {opinion.cite}" + (f" ({paren})" if paren else "")
        lb.insert("end", label)
    lb.selection_set(0)
    chosen: dict[str, Optional[CaseLawPageOpinion]] = {"opinion": None}

    def finish(accept: bool) -> None:
        selected = lb.curselection()
        chosen["opinion"] = (
            opinions[selected[0]] if accept and selected else None
        )
        dlg.destroy()

    lb.bind("<Double-Button-1>", lambda _e: finish(True))
    buttons = ui_frame(dlg)
    buttons.pack(fill="x", padx=14, pady=(0, 12))
    ui_button(
        buttons, "Open", command=lambda: finish(True), primary=True, width=92,
    ).pack(side="right")
    ui_button(
        buttons, "Cancel", command=lambda: finish(False), width=88,
    ).pack(side="right", padx=8)
    dlg.bind("<Return>", lambda _e: finish(True))
    dlg.bind("<Escape>", lambda _e: finish(False))
    dlg.update_idletasks()
    dlg.deiconify()
    dlg.lift()
    if bring_to_front is not None:
        bring_to_front(dlg)
    lb.focus_set()
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    return chosen["opinion"]


def open_case_law_pdf(
    parent: tk.Misc, url: str, title: str, status=lambda _s: None, *,
    app=None, expected_name: str = "",
) -> None:
    """Open a CAP PDF after resolving rare same-page multiple opinions.

    ``expected_name`` is supplied only by a CourtListener/Scholar-backed view.
    It is matched against CAP's JSON names automatically.  Direct citation/PDF
    paths deliberately leave it empty, so a multi-opinion page asks the user.
    """
    m = CASE_LAW_NUMBERED_PDF_RE.match((url or "").strip())
    if not m or int(m.group(2)) != 1:
        PdfWindow(parent, url, title, status, app=app, is_case=True)
        return

    try:
        status("Checking for other cases on this reporter page…")
    except tk.TclError:
        pass

    def post(fn, *args) -> None:
        try:
            parent.after(0, fn, *args)
        except tk.TclError:
            pass

    def ready(opinions: list[CaseLawPageOpinion]) -> None:
        chosen = (
            match_page_opinion(opinions, expected_name)
            if opinions and expected_name else None
        )
        if opinions and chosen is None:
            chosen = choose_case_law_page_opinion(parent, opinions, title)
            if chosen is None:
                try:
                    status("Case selection cancelled.")
                except tk.TclError:
                    pass
                return
        final_url = chosen.url if chosen is not None else url
        final_title = title
        picked_name = case_law_files.case_law_opinion_name(chosen) if chosen else ""
        if picked_name and picked_name.lower() not in title.lower():
            final_title = f"{picked_name} — {title}"
        PdfWindow(
            parent, final_url, final_title, status, app=app, is_case=True,
        )

    def run() -> None:
        opinions = case_law_files.case_law_page_opinions(url)
        post(ready, opinions)

    threading.Thread(target=run, daemon=True).start()


class PdfWindow:
    """A standalone in-app PDF viewer (e.g. a Statutes at Large scan).  Reuses
    the centered, zoomable pane from the opinion window and adds a Download
    button; the citation is shown at the top.  Falls back to opening the PDF in
    the browser when the PDF libraries are missing or the fetch fails."""

    def __init__(self, parent: tk.Misc, url: str, title: str,
                 status=lambda _s: None, *, app=None,
                 is_case: bool = False, local_pdf: Optional[str] = None) -> None:
        self._url = url
        self._title = title
        self._ext_status = status
        self._app = app          # for the History dropdown (may be None)
        self._is_case = is_case  # case scan (case.law) vs statute scan
        # A bookmarked case scan reopens from this saved copy (no refetch).
        self._local_pdf = local_pdf
        self._bytes: Optional[bytes] = None
        self._pane: Optional[PdfPane] = None
        self._text_source: Optional[CasePdfTextSource] = None
        self._pdf_text_pages: Optional[list] = None
        self._pdf_text_italics: list = []
        self._pdf_text_links: dict = {}
        self._pdf_quiet_pages: set = set()
        self._pdf_sections: list = []
        self._location_map = None
        self._location_map_running = False
        self._can_discover_text = bool(
            self._is_case and case_law_json_for_pdf_url(self._url)
        )
        self._text_lookup_empty = False

        # A scan is shown in the small floating viewer, not in a window of
        # chrome.  Everything about *getting* the PDF stays here — the fetch,
        # the CloudFlare hand-off, the error and link-out panels — so this
        # window simply keeps out of sight until one of those needs it, and
        # hands the pages over when they arrive.
        self._reporter = app is not None
        self._reporter_anchor = parent
        self._float = None

        # Owned by the application, like the viewer it hands the pages to:
        # closing the window this scan was opened from must not take the
        # scan with it.
        self._win = ui_toplevel(getattr(app, "root", parent))
        self._win.title(title)
        if self._reporter:
            try:
                self._win.withdraw()
            except (AttributeError, tk.TclError):
                self._reporter = False
        # Hidden while the pages are on their way, this window says nothing
        # of a slow fetch — so the load is watched, and one slow to come gets
        # a window of its own saying what it is doing, where the pages will
        # open (see LoadWatch).
        self._watch = (app.watch_load(parent, title)
                       if self._reporter and hasattr(app, "watch_load")
                       else None)
        # What the menu bar's Bookmarks cascade bookmarks, should this window
        # show the pages itself (see CourtListenerGUI._viewer_for_host).
        self._win._secondary_owner = self
        self._history_menubar = (
            install_history_menubar(self._app, self._win)
            if self._is_case else
            install_window_menubar(self._app, self._win)
        )
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, 820, 900, min_width=500, min_height=320,
                bottom_gap=72,
            )
        )
        self._win.minsize(500, 320)

        top = ui_frame(self._win)
        top.pack(fill="x", padx=12, pady=(12, 4))
        ui_label(top, title, size=14, weight="bold", anchor="w").pack(side="left")

        btns = ui_frame(self._win)
        btns.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        ui_button(btns, "Download PDF", primary=True, width=124,
                  command=self._download).pack(side="right")
        ui_button(btns, "Print…", width=96,
                  command=self._print).pack(side="right", padx=(0, 6))
        self._text_btn = None
        if self._can_discover_text:
            self._text_btn = ui_button(
                btns, "Finding Text...", width=142,
                command=self._open_discovered_text,
            )
            self._text_btn.configure(state="disabled")
            self._text_btn.pack(side="right", padx=(0, 6))
        ui_button(btns, "−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(
            btns, "+", width=42,
            command=lambda: self._zoom(+1)).pack(side="left", padx=(6, 10))
        self._status_var = tk.StringVar(value="Loading PDF…")
        install_status_label(btns, self._status_var)

        self._body = ui_frame(self._win)
        self._body.pack(fill="both", expand=True)

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            self._win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            self._win.bind(seq, lambda _e: self._zoom(-1))
        self._win.bind("<Control-0>", lambda _e: self._zoom(0))
        # Ctrl/Cmd+S saves the scan, as it does in the floating viewer —
        # this window shows the pages itself whenever it is not handing
        # them over.
        for seq in accel_sequences("s"):
            try:
                self._win.bind(seq, lambda _e: self._download() or "break")
            except tk.TclError:
                pass    # modifier not supported on this platform
        bind_reader_scroll_keys(
            self._win,
            lambda direction: (
                self._pane.scroll_key(direction)
                if self._pane is not None else False
            ),
        )
        bind_reader_page_keys(
            self._win,
            lambda direction: (
                self._pane.turn_page(direction)
                if self._pane is not None else False
            ),
        )

        # This window is only a courier: the floating viewer is what the
        # reader sees, and floating viewers are not in the window registry.
        # The History entry still is.
        entry = self._history_entry()
        if entry is not None and self._app is not None and hasattr(
                self._app, "record_case_view"):
            self._app.record_case_view(*entry)

        self._fetch()
        if self._can_discover_text:
            self._discover_text()

    def _history_entry(self) -> "Optional[tuple[str, str, object]]":
        """(key, label, reopen) for the History dropdown, or None when this
        PDF isn't a case (a statute scan).  Subclasses override."""
        if not (self._is_case and self._app is not None):
            return None
        app, url, title = self._app, self._url, self._title
        payload = {"type": "pdf", "url": url, "title": title}
        return (f"pdf:{url}", title,
                lambda parent=None: open_case_law_pdf(
                    app.root if parent is None else parent,
                    url, title, app=app,
                ),
                payload)

    def _bookmark_descriptor(self) -> Optional[dict]:
        if self._app is None:
            return None
        payload = {"type": "pdf", "url": self._url, "title": self._title}
        if not self._is_case:
            # A Statutes at Large or Federal Register page: reopened as one,
            # with no case text to look for behind it.
            payload["is_case"] = False
        return {
            "key": f"pdf:{self._url}",
            "label": self._title,
            "noun": "case" if self._is_case else "source",
            "payload": payload,
        }

    def _toggle_bookmark(self) -> None:
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
            bookmark_pdf_delete(self._url)   # drop the saved local copy
        else:
            bookmark_pdf_save(self._url, self._bytes)  # save a local copy
            app.add_bookmark(desc)

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def _zoom(self, delta: int) -> None:
        if self._pane is not None:
            self._pane.zoom(delta)
            self._status_var.set(f"Zoom: {self._pane.zoom_percent()}%")

    def _discover_text(self) -> None:
        """Find the best text version without delaying the PDF viewer."""
        client = client_for_window(self._app)
        url, title = self._url, self._title

        def run() -> None:
            source = case_pdf_text_source(url, title, client=client)
            self._post(self._on_text_discovered, source)

        threading.Thread(target=run, daemon=True).start()

    def _on_text_discovered(
        self, source: "Optional[CasePdfTextSource]",
    ) -> None:
        self._text_source = source
        self._text_lookup_empty = source is None
        self._maybe_start_location_map()
        self._retitle_from_text(source)
        if source is None and self._float is not None:
            # Nothing to flip to after all: take T off the viewer's strip.
            try:
                self._float.set_text_side(False)
            except Exception as exc:
                print(f"[reporter] hiding the text switch failed: {exc}")
        btn = self._text_btn
        if btn is None:
            return
        try:
            if source is None:
                btn.configure(text="No Text", state="disabled")
            else:
                btn.configure(
                    text=source.button_label, state="normal",
                    command=self._open_discovered_text,
                )
        except tk.TclError:
            pass

    def _retitle_from_text(self, source) -> None:
        """Name the viewer for the case now that the opinion has said what it
        is called.

        A scan reached by citation is opened under whatever the link said; the
        text found for it behind the scenes — CAP's own metadata, or
        CourtListener's — carries the caption, the parallel citations, the
        court and the date a Bluebook citation is made of.  Cited to the
        reporter *these* pages print, so the title describes what is on
        screen."""
        if source is None or self._float is None:
            return
        try:
            item = dict(source.item or {})
            # The opinion's own caption over the docket caption its metadata
            # carries — the reports print "Manuel v. City of Joliet" where the
            # court filed "Manuel v. City of Joliet, Illinois".
            caption = scholar_caption_name(list(source.blocks or ()))
            if caption:
                item["caseName"] = caption
                item.pop("case_name", None)
            title = bluebook_display_name(
                scan_citation_item(item, self._url))
        except Exception as exc:
            print(f"[reporter] naming the case from its text failed: {exc}")
            return
        if title:
            self._float.set_title(title)

    def _maybe_start_location_map(self) -> None:
        """Align a PDF-first case once both its text and text layer exist."""
        source = self._text_source
        pages = self._pdf_text_pages
        if (
            source is None
            or pages is None
            or self._location_map is not None
            or self._location_map_running
        ):
            return
        pdf_cite = case_law_reporter_cite(self._url)
        if not pdf_cite:
            return
        native_cite = ""
        parsed_pdf = opinion_location.parse_reporter_cite(pdf_cite)
        observed_pages: list[int] = []
        for part in source.parts:
            for block in (
                list(getattr(part, "blocks", ()) or ())
                + list(getattr(part, "footnotes", ()) or ())
            ):
                for span in getattr(block, "spans", ()) or ():
                    if getattr(span, "pagenum", False):
                        marker = re.search(
                            r"\d+", str(getattr(span, "text", "") or "")
                        )
                        if marker:
                            observed_pages.append(int(marker.group(0)))
        if not observed_pages and not source.parts:
            try:
                observed_pages.extend(
                    anchor.page
                    for anchor in opinion_location.build_plain_text_source(
                        source.text
                    ).native_pages
                    if anchor.explicit
                )
            except Exception:
                pass
        candidates = []
        for candidate in cluster_citations_to_strings(
            source.item.get("citation", [])
        ):
            parsed = opinion_location.parse_reporter_cite(candidate)
            if parsed is not None:
                candidates.append((candidate, parsed))
        if observed_pages and candidates:
            first_observed = min(observed_pages)
            candidate, parsed = min(
                candidates,
                key=lambda item: abs(item[1].page - first_observed),
            )
            if abs(parsed.page - first_observed) <= max(10, len(pages) * 2):
                native_cite = candidate
        # CAP's own JSON text belongs to this exact reporter file even when
        # its sparse metadata omitted the citations list.  CourtListener text
        # gets exact-star treatment only when its visible star numbers identify
        # a reporter; otherwise the safer fuzzy matcher handles parallel pages.
        if not native_cite and source.kind == "case_law":
            native_cite = pdf_cite
        try:
            if source.parts:
                text_source = opinion_location.build_text_source(
                    source.parts, native_cite=native_cite
                )
            else:
                text_source = opinion_location.build_plain_text_source(
                    source.text, native_cite=native_cite
                )
        except Exception as exc:
            print(f"[pdf-location] PDF-first source failed: {exc}")
            return
        self._location_map_running = True

        def run() -> None:
            try:
                location_map = opinion_location.align_opinion_locations(
                    text_source,
                    pages,
                    pdf_cite=pdf_cite,
                    native_cite=native_cite,
                    us_cite=(
                        pdf_cite
                        if (
                            parsed_pdf is not None
                            and parsed_pdf.reporter_key == "us"
                        )
                        else ""
                    ),
                    between_pages=yield_to_ui,
                )
            except Exception as exc:
                print(f"[pdf-location] PDF-first alignment failed: {exc}")
                location_map = None
            self._post(
                self._finish_location_map,
                source, pages, location_map,
            )

        threading.Thread(target=run, daemon=True).start()

    def _finish_location_map(
        self, source: CasePdfTextSource, pages: list, location_map,
    ) -> None:
        self._location_map_running = False
        if source is self._text_source and pages is self._pdf_text_pages:
            self._location_map = location_map

    def _discovered_text_target(self):
        """Text address matching the standalone PDF's current viewport."""
        location_map = self._location_map
        # In the reporter interface the pages are the floating viewer's, not
        # this window's — the reader's place is wherever they are showing.
        pane = self._pane
        if pane is None:
            pane = getattr(self._float, "_pane", None)
        if (
            pane is None
            or location_map is None
            or not getattr(location_map, "navigation_ready", False)
        ):
            return None
        viewport = pane.viewport_anchor()
        if viewport is None:
            return None
        try:
            matched = location_map.text_location(*viewport)
        except Exception:
            return None
        return getattr(matched, "address", None) if matched else None

    def _initial_pdf_analysis(self) -> "Optional[dict]":
        """Reusable extraction/map data for the text reader replacing us."""
        pages = self._pdf_text_pages
        if pages is None:
            return None
        maps = {}
        if self._location_map is not None:
            maps["courtlistener"] = self._location_map
        return {
            "pages": pages,
            "italics": self._pdf_text_italics,
            "links": self._pdf_text_links,
            "quiet": self._pdf_quiet_pages,
            "sections": self._pdf_sections,
            "maps": maps,
            "pdf_cite": case_law_reporter_cite(self._url),
            "url": self._url,
        }

    def _open_discovered_text(self) -> None:
        source = self._text_source
        if source is None or self._app is None:
            return
        text_target = self._discovered_text_target()
        initial_analysis = self._initial_pdf_analysis()
        initial_pdf = (
            (self._bytes, self._url) if self._bytes is not None else None
        )
        try:
            self._app.open_text_reader(
                self._app.root,
                item=dict(source.item), cl_text=source.text,
                cl_parts=list(source.parts), cl_blocks=list(source.blocks),
                prefetch_pdf=False,
                primary_source_label=source.source_label,
                primary_source_url=source.source_url,
                primary_source_kind=source.kind,
                history_pdf_url=self._url,
                initial_pdf=initial_pdf,
                initial_text_target=text_target,
                initial_pdf_analysis=initial_analysis,
            )
        except Exception as exc:
            self._status_var.set(f"Could not open the text view: {exc}")
            return
        self._win.destroy()

    def _fetch(self) -> None:
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            self._reveal()
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open the PDF in your web browser instead?",
                parent=self._dialog_parent(),
            ):
                webbrowser.open(self._url)
            self._win.destroy()
            return

        def fetch() -> None:
            try:
                # Reopened from a bookmark: use the saved local copy, no refetch.
                if self._local_pdf:
                    try:
                        saved = Path(self._local_pdf).read_bytes()
                    except OSError:
                        saved = b""
                    if saved.startswith(b"%PDF"):
                        self._post(self._show, saved,
                                   pdf_pane.measure_pdf_pages(saved))
                        return
                client = (
                    getattr(self._app, "_client", None)
                    if self._app is not None and is_courtlistener_url(self._url)
                    else None
                )
                fetched = pdf_fetch.fetch_pdf_bytes(self._url, client=client, timeout=30)
                if fetched is None:
                    raise ValueError("the source returned something that "
                                     "isn't a PDF")
                data, final_url = fetched
                self._url = final_url
                # Measured here, off the Tk thread (see pdf_pane.measure_pdf_pages).
                self._post(self._show, data, pdf_pane.measure_pdf_pages(data))
            except Exception as exc:
                self._post(self._error, str(exc))

        def run() -> None:
            with reporting_to(self._watch):
                fetch()

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------
    # The reporter interface: this window fetches, the floating viewer shows
    # ------------------------------------------------------------------

    def _dialog_parent(self) -> tk.Misc:
        """Where a file dialog or a message box belongs — the viewer showing
        the pages, when there is one, rather than this hidden courier."""
        win = getattr(self._float, "_win", None)
        try:
            if win is not None and win.winfo_exists():
                return win
        except tk.TclError:
            pass
        return self._win

    def _say(self, message: str) -> None:
        """Status, said where the reader is looking."""
        try:
            self._status_var.set(message)
        except tk.TclError:
            pass
        if self._float is not None:
            try:
                self._float._flash(message)
            except Exception:
                pass

    def _reveal(self) -> None:
        """Show this window after all.  The reporter interface keeps it hidden
        while the scan is on its way, but a CloudFlare hand-off panel or a
        fetch error has to be seen."""
        self._end_watch()
        if not self._reporter or self._float is not None:
            return
        try:
            self._win.deiconify()
        except (AttributeError, tk.TclError):
            pass

    def _end_watch(self) -> None:
        """The load is over one way or another, and this window (or the
        viewer it hands to) says so itself: its status window goes."""
        watch, self._watch = getattr(self, "_watch", None), None
        if watch is not None:
            watch.finish()

    def _hand_to_viewer(self, data: bytes, meta=None) -> bool:
        """Put the pages in the floating viewer and step aside.

        A source printed only as pages — Statutes at Large, the English
        Reports — arrives with no text side at all, so the viewer's T button
        is left off; a case scan whose text this window is out finding keeps
        it.  Returns False when the viewer could not be opened, in which case
        this window shows the scan itself as it always has."""
        app = self._app
        anchor = self._reporter_anchor
        try:
            if (anchor is None or anchor is getattr(app, "root", None)
                    or not anchor.winfo_exists()):
                anchor = None       # nothing to sit beside: the desktop's left
        except (AttributeError, tk.TclError):
            anchor = None
        wants_text = self._can_discover_text and not self._text_lookup_empty
        watch, self._watch = getattr(self, "_watch", None), None
        geometry = (watch.hand_off() if watch is not None else None) or ""
        # This window on screen — it showed a CloudFlare panel, and the check
        # has since been passed — is where the reader is looking: the pages
        # open in its place, and it steps aside again.
        try:
            shown = bool(self._win.winfo_viewable())
            if shown and not geometry:
                geometry = str(self._win.wm_geometry())
        except (AttributeError, tk.TclError):
            shown = False
        try:
            viewer = FloatingPdfWindow(
                app.root if app is not None else self._win,
                data, self._url, self._title, app=app, anchor=anchor,
                on_save=lambda pane: self._download(pane),
                on_print=lambda pane: self._print(pane),
                on_cite=self._open_cite,
                on_cite_browser=self._open_cite_browser,
                on_build_text=(self._embed_discovered_text
                               if wants_text else None),
                # The Bookmarks cascade went with this window's menu bar; the
                # strip's own menu carries it instead.
                bookmarks=self,
                on_close=lambda _w: self._viewer_closed(),
                geometry=geometry, page_meta=meta,
            )
        except Exception as exc:
            print(f"[reporter] the scan viewer could not open: {exc}")
            return False
        self._bytes = data
        self._float = viewer
        if app is not None and hasattr(app, "_cited_pdf_windows"):
            app._cited_pdf_windows.add(viewer)
        if shown:
            try:
                self._win.withdraw()
            except (AttributeError, tk.TclError):
                pass
        viewer.surface()
        self._reporter_analysis(viewer, data)
        return True

    def _viewer_closed(self) -> None:
        """The floating viewer is gone; so is this window's reason to exist."""
        self._float = None
        try:
            self._win.destroy()
        except (AttributeError, tk.TclError):
            pass

    def _is_state_case(self) -> bool:
        """Whether the scan is of a state court's reports — read from the
        citation the window is titled with ("Johnson v. X — 5 Mass. 100") —
        where a Constitution citation not naming the United States is as
        likely the state's (see federal_constitution_only)."""
        if not self._is_case:
            return False
        try:
            cite = next((action[1].split("@")[0]
                         for _s, _e, action in detect_links(
                             self._title or "")
                         if action[0] == "cite"), "")
        except Exception:
            cite = ""
        return bool(cite) and state_court_cite(cite)

    def _reporter_analysis(self, viewer, data: bytes) -> None:
        """Read the scan's text layer once, for both sides: the viewer gets
        clickable citations, find and the section rail; this window keeps the
        pages the T button's opinion aligns itself against."""
        url = self._url
        state_court = self._is_state_case()

        def run() -> None:
            pages: list = []
            italics: list = []
            links: dict = {}
            quiet: set = set()
            sections: list = []
            try:
                pages, italics = extract_pdf_text_and_style(data)
            except Exception as exc:
                print(f"[reporter] text extraction failed: {exc}")
            if any(pages or []) and self._is_case:
                try:
                    links, quiet = citation_links_from_visible_pdf_text(
                        data, pages, italics)
                    if state_court:
                        # A state court's "Article I, § 7": its own.
                        links = federal_constitution_only_pages(links)
                except Exception as exc:
                    print(f"[reporter] citation scan failed: {exc}")
                try:
                    sections = slip_opinion.detect_sections(pages)
                except Exception as exc:
                    print(f"[reporter] section detection failed: {exc}")

            def apply() -> None:
                self._pdf_text_pages = pages
                self._pdf_text_italics = italics
                self._pdf_text_links = links
                self._pdf_quiet_pages = quiet
                self._pdf_sections = sections
                self._maybe_start_location_map()
                try:
                    viewer.apply_analysis({
                        "url": url, "pages": pages, "links": links,
                        "quiet": quiet, "sections": sections,
                    })
                except Exception as exc:
                    print(f"[reporter] attaching the text layer failed: {exc}")

            self._post(apply)

        threading.Thread(target=run, daemon=True).start()

    def _embed_discovered_text(self, host):
        """The T button on a case scan in the reporter interface: the text this
        window went and found, rendered inside the viewer in place of the
        pages.  None while the lookup is still running."""
        source = self._text_source
        if source is None or self._app is None:
            return None
        return self._app.open_text_reader(
            host,
            item=dict(source.item), cl_text=source.text,
            cl_parts=list(source.parts), cl_blocks=list(source.blocks),
            prefetch_pdf=False, chromeless=True,
            primary_source_label=source.source_label,
            primary_source_url=source.source_url,
            primary_source_kind=source.kind,
            history_pdf_url=self._url,
            initial_pdf=(
                (self._bytes, self._url) if self._bytes is not None else None
            ),
            initial_text_target=self._discovered_text_target(),
            initial_pdf_analysis=self._initial_pdf_analysis(),
        )

    def _show(self, data: bytes, meta=None) -> None:
        watch = getattr(self, "_watch", None)
        if watch is not None and watch.cancelled:
            # The reader stopped waiting for it.
            self._watch = None
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            return
        if self._reporter and self._hand_to_viewer(data, meta):
            return
        self._end_watch()
        try:
            pane = PdfPane(
                self._body, data, width=760,
                link_style="recolor" if self._is_case else "tint",
                uniform_crop=self._is_case, meta=meta,
            )
        except Exception as exc:  # pragma: no cover - render/lib failure
            self._error(str(exc))
            return
        pane.pack(fill="both", expand=True, padx=8, pady=4)
        self._pane = pane
        self._bytes = data
        self._status_var.set(self._title)

        # Background text-layer extraction: enables Ctrl-F search and mouse
        # text selection (Ctrl-C copies) when the PDF carries text.
        state_court = self._is_state_case()

        def extract_text(d=data, p=pane) -> None:
            try:
                pages, italics = extract_pdf_text_and_style(d)
            except Exception as exc:
                print(f"[pdf-text] extraction failed: {exc}")
                return
            links: dict = {}
            quiet: set = set()
            sections: list = []
            if not any(pages or []):
                return
            if self._is_case:
                try:
                    links, quiet = citation_links_from_visible_pdf_text(
                        d, pages, italics)
                    if state_court:
                        # A state court's "Article I, § 7": its own.
                        links = federal_constitution_only_pages(links)
                except Exception as exc:
                    print(f"[pdf-links] citation scan failed: {exc}")
                try:
                    sections = slip_opinion.detect_sections(pages)
                except Exception as exc:
                    print(f"[pdf-parts] section detection failed: {exc}")

            def apply() -> None:
                try:
                    if p.winfo_exists() and self._pane is p:
                        self._pdf_text_pages = pages
                        self._pdf_text_italics = italics
                        self._pdf_text_links = links
                        self._pdf_quiet_pages = quiet
                        self._pdf_sections = sections
                        self._maybe_start_location_map()
                        if links:
                            p.set_citation_links(
                                links,
                                self._open_cite,
                                self._open_cite_browser,
                                quiet_pages=quiet,
                            )
                        p.enable_find(pages)
                        n = sum(len(v) for v in links.values())
                        nq = sum(len(v) for pg, v in links.items()
                                 if pg in quiet)
                        if n:
                            self._status_var.set(
                                f"{n} citation link{'' if n == 1 else 's'} "
                                + ("clickable (not colored on scanned "
                                   "pages); " if nq else "shown in blue; ")
                                + "drag to select text."
                            )
                except tk.TclError:
                    pass

            self._post(apply)

        threading.Thread(target=extract_text, daemon=True).start()

    def _error(self, msg: str) -> None:
        self._reveal()      # ends the load's status window too
        self._status_var.set(f"PDF: {msg}")
        if messagebox.askyesno(
            "PDF", f"{msg}\n\nOpen the PDF in your web browser instead?",
            parent=self._dialog_parent(),
        ):
            webbrowser.open(self._url)
        self._win.destroy()

    def _print(self, pane=None) -> None:
        # A redacted case.law scan gets its black redaction boxes whitened
        # for paper — and its running-head line re-lettered with the Bluebook
        # citation the redaction took away; other sources print exactly
        # what's shown.
        data = self._bytes
        if not data:
            return
        whiten = is_redacted_case_pdf(self._url)
        header = ""
        if whiten:
            try:
                header = print_citation.case_law_print_citation(
                    data, self._url, title=self._title,
                    client=client_for_window(self._app))
            except Exception as exc:
                print(f"[pdf] header citation failed: {exc}")
        # Same file name "Download PDF" would offer, so a Save-As from the
        # viewer already carries the proper name.
        stem = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "statute"
        path = named_temp_pdf_path(stem)
        pdf_printing.write_output_pdf(
            path, data, pane if pane is not None else self._pane,
            whiten=whiten, header=header,
            clean_borders=not is_us_reports_pdf(self._url))
        print_pdf_file(self._dialog_parent(), path, self._say)

    def _download(self, pane=None) -> None:
        """Save the pages as this window shows them — the same file Print
        produces, rather than the document as it was fetched.  A volume of
        the Statutes at Large may be saved in black and white: its yellowed
        paper white, its print black (see :func:`ink_on_white`)."""
        data = self._bytes
        if not data:
            return
        black_and_white = False
        if is_statutes_at_large_pdf(self._url):
            answer = messagebox.askyesnocancel(
                "Download PDF",
                "Save these Statutes at Large pages in black and white?\n\n"
                "The yellowed paper is made white and the print black, "
                "which reads and prints more cleanly.  The text stays "
                "searchable.",
                parent=self._dialog_parent())
            if answer is None:
                return
            black_and_white = answer
        safe = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "statute"
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{safe}.pdf",
            title="Download PDF",
            parent=self._dialog_parent(),
        )
        if not path:
            return
        whiten = is_redacted_case_pdf(self._url)
        header = ""
        if whiten:
            try:
                header = print_citation.case_law_print_citation(
                    data, self._url, title=self._title,
                    client=client_for_window(self._app))
            except Exception as exc:
                print(f"[pdf] header citation failed: {exc}")
        try:
            pdf_printing.write_output_pdf(
                path, data, pane if pane is not None else self._pane,
                whiten=whiten, header=header,
                clean_borders=not is_us_reports_pdf(self._url),
                black_and_white=black_and_white)
        except Exception as exc:
            messagebox.showerror("Download PDF", str(exc),
                                 parent=self._dialog_parent())
            return
        self._say(f"Saved PDF to {path}")

    def _open_cite(self, action: tuple, snippet: str) -> None:
        if self._app is not None:
            self._app.follow_citation(self._dialog_parent(), action,
                                      self._say, snippet=snippet)
        else:
            open_citation_in_browser(action, snippet)

    def _open_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)


def open_statute_pdf(parent: tk.Misc, url: str,
                     status=lambda _s: None, *, app=None) -> None:
    """Open a paginated GovInfo publication in the in-app PDF viewer."""
    cite = stat_cite_from_url(url)
    status(f"Opening {cite}…")
    PdfWindow(parent, url, cite, status, app=app)
