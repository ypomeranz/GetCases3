"""A Supreme Court opinion straight from supremecourt.gov: its PDF, with its
parts listed beside it, and its text to copy."""

from __future__ import annotations

import re
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from typing import Optional

import citation_opener
import pdf_fetch
import pdf_printing
import reader_font
import slip_opinion
from bookmarks import toggle_bookmark
from open_links import open_citation_in_browser
from part_rail import PDF_PART_COLORS
from pdf_pages import pdf_link_page_index
from pdf_pane import PdfPane
from print_dialog import print_pdf_file
from reader_keys import (
    bind_reader_page_keys,
    bind_reader_scroll_keys,
    bind_text_scroll_keys,
)
from reading_cache import bookmark_pdf_read
from scan_names import named_temp_pdf_path
from scan_reading import read_scan
from view_hosts import case_view_host, secondary_view_host
from widgets import (
    ACCEL,
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    ui_button,
    ui_frame,
    ui_label,
)
from window_menus import (
    history_button,
    install_history_menubar,
    install_window_menubar,
)


class SlipTextWindow:
    """The copyable-text view of a slip opinion: the PDF converted to clean
    text (running heads and page numbers stripped, paragraphs rebuilt — see
    :func:`slip_opinion.to_clean_text`) in a selectable Text widget, for the
    copy-paste convenience a rendered PDF page can't give."""

    def __init__(
        self, parent: tk.Misc, title: str, text: str, *, app=None,
        bookmarks=None,
    ) -> None:
        self._app = app
        self._title = title
        self._source_text = text
        # The slip opinion this is the text of: bookmarking the text
        # bookmarks it.
        self._bookmarks = bookmarks
        win = secondary_view_host(parent, app)
        ensure_modern_ttk_styles(win)
        win.title(f"{title} — Text")
        win.geometry(fit_toplevel_geometry(win, 760, 680,
                                           min_width=420, min_height=300))
        win.minsize(420, 300)
        self._win = win
        self._window_menubar = install_window_menubar(app, win)

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        body = tk.Text(frame, wrap="word", font=("Georgia", reader_font.size()),
                       padx=14, pady=10, undo=False)
        vsb = ttk.Scrollbar(frame, orient="vertical", command=body.yview)
        body.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        body.pack(side="left", fill="both", expand=True)
        body.insert("1.0", text)
        body.config(state="disabled")  # selectable & copyable, not editable
        self._text = body
        bind_text_scroll_keys(win, body)

        btns = ui_frame(win)
        btns.pack(fill="x", padx=12, pady=(0, 10))
        ui_button(btns, "Copy All", primary=True, width=100,
                  command=self._copy_all).pack(side="right")
        self._status_var = tk.StringVar(value=f"{len(text):,} characters")
        install_status_label(btns, self._status_var, padx=(0, 0))
        win.bind("<Control-a>", self._select_all)
        win.document_viewer = self

    def bookmark_descriptor(self) -> Optional[dict]:
        owner = self._bookmarks
        return owner.bookmark_descriptor() if owner is not None else None

    def toggle_bookmark(self) -> None:
        if self._bookmarks is not None:
            self._bookmarks.toggle_bookmark()

    def _select_all(self, _e=None) -> str:
        self._text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_all(self) -> None:
        try:
            self._win.clipboard_clear()
            self._win.clipboard_append(self._text.get("1.0", "end-1c"))
            self._status_var.set("Copied the full text to the clipboard.")
        except tk.TclError:
            pass


def _parts_strip(parent, sections: list, goto) -> ttk.Frame:
    """A slim strip listing a PDF's detected opinion parts (from
    slip_opinion.detect_sections), each colored by kind; clicking a label
    calls ``goto(page, y_pt)``.  The caller packs the returned frame.

    A part that opens partway down a page — the previous opinion running on
    above it — carries the height of its opening line, and the click goes
    there rather than to the top of the page (see ``SlipSection.start_at``)."""
    nav = ttk.Frame(parent, padding=(6, 4))
    ttk.Label(nav, text="Parts", font=("TkDefaultFont", 9, "bold"),
              anchor="w").pack(fill="x", pady=(2, 4))
    for sec in sections:
        target = getattr(sec, "start_at", None) or (sec.start_page, None)
        lbl = tk.Label(
            nav, text=sec.label, anchor="w", justify="left",
            wraplength=150, cursor="hand2",
            foreground=PDF_PART_COLORS.get(sec.kind, "#333333"),
            font=("TkDefaultFont", 9, "underline"),
        )
        lbl.pack(fill="x", pady=2)
        lbl.bind("<Button-1>", lambda _e, t=target: goto(*t))
        page_no = tk.Label(nav, text=f"p. {target[0] + 1}",
                           anchor="w", foreground="#999999",
                           font=("TkDefaultFont", 8))
        page_no.pack(fill="x", padx=(8, 0))
    return nav


class SlipOpinionWindow:
    """Viewer for a Supreme Court slip opinion straight from supremecourt.gov.

    Shows the official PDF in the cropped, zoomable pane.  Citations in the
    text are made clickable, styled as light-blue *text* rather than highlight
    boxes (``link_style="recolor"``) — the same actions as everywhere else
    (cases via Scholar/CourtListener, statutes in the statute viewer).  The
    opinion's parts (Syllabus, Opinion of the Court, each concurrence and
    dissent) are detected from the slip's running heads and listed in a strip
    on the right for one-click jumps; "Show as Text" opens the copyable-text
    conversion."""

    def __init__(self, parent: tk.Misc, url: str, title: str,
                 status=lambda _s: None, *, app=None,
                 description: str = "") -> None:
        self._url = url
        # A link into a larger PDF — a writing in a preliminary print's
        # orders section — names its page with "#page=N".
        self._start_page = pdf_link_page_index(url)
        self._title = title
        self._description = description
        self._app = app
        self._ext_status = status
        self._bytes: Optional[bytes] = None
        self._pages: Optional[list] = None   # extracted glyph data
        self._clean_text: Optional[str] = None
        self._pane: Optional[PdfPane] = None

        win = case_view_host(parent, app)
        ensure_modern_ttk_styles(win)
        win.title(f"{title} — Slip Opinion")
        win.geometry(fit_toplevel_geometry(win, 980, 900,
                                           min_width=560, min_height=360))
        win.minsize(560, 360)
        self._win = win
        self._history_menubar = install_history_menubar(app, win)

        top = ui_frame(win)
        top.pack(fill="x", padx=12, pady=(12, 4))
        ui_label(top, title, size=14, weight="bold", anchor="w").pack(
            side="left", fill="x", expand=True)

        btns = ui_frame(win)
        btns.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        ui_button(btns, "Download PDF", primary=True, width=124,
                  command=self._download).pack(side="right")
        ui_button(btns, "Show as Text…", width=124,
                  command=self._show_text).pack(side="right", padx=(0, 6))
        ui_button(btns, "Print…", width=90,
                  command=self._print).pack(side="right", padx=(0, 6))
        ui_button(btns, "−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(btns, "+", width=42,
                  command=lambda: self._zoom(+1)).pack(side="left",
                                                        padx=(6, 10))
        hist_btn = history_button(app, btns)
        if hist_btn is not None:
            hist_btn.pack(side="left", padx=(0, 8))
        self._status_var = tk.StringVar(value="Loading the slip opinion…")
        install_status_label(btns, self._status_var)

        body = ui_frame(win)
        body.pack(fill="both", expand=True)
        self._body = body
        # The parts strip is packed on the right once sections are detected.
        self._nav: Optional[ttk.Frame] = None

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            win.bind(seq, lambda _e: self._zoom(-1))
        win.bind("<Control-0>", lambda _e: self._zoom(0))
        bind_reader_scroll_keys(
            win,
            lambda direction: (
                self._pane.scroll_key(direction)
                if self._pane is not None else False
            ),
        )
        bind_reader_page_keys(
            win,
            lambda direction: (
                self._pane.turn_page(direction)
                if self._pane is not None else False
            ),
        )

        self._win.document_viewer = self
        if hasattr(app, "history"):
            this = self.bookmark_descriptor()
            app.history.record(this["key"], this["label"], this["payload"])

        self._fetch()

    def bookmark_descriptor(self) -> Optional[dict]:
        if self._app is None:
            return None
        return {
            "key": f"slip:{self._url}",
            "label": f"{self._title} (slip op.)",
            "noun": "case",
            "payload": {
                "type": "slip", "url": self._url, "title": self._title,
                "description": self._description,
            },
        }

    def toggle_bookmark(self) -> None:
        toggle_bookmark(self, self._bytes)

    # -- shell plumbing ------------------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def _zoom(self, delta: int) -> None:
        if self._pane is not None:
            self._pane.zoom(delta)
            self._status_var.set(f"Zoom: {self._pane.zoom_percent()}%")

    def _download(self) -> None:
        if not self._bytes:
            return
        safe = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "slip_opinion"
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{safe}.pdf", title="Download PDF", parent=self._win,
        )
        if not path:
            return
        try:
            # The pages as this window shows them — the same file Print makes.
            pdf_printing.write_output_pdf(path, self._bytes, self._pane)
            self._status_var.set(f"Saved PDF to {path}")
        except Exception as exc:
            messagebox.showerror("Download PDF", str(exc), parent=self._win)

    def _print(self) -> None:
        if not self._bytes:
            return
        # Same file name "Download PDF" would offer for this slip opinion.
        stem = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "slip_opinion"
        path = named_temp_pdf_path(stem)
        pdf_printing.write_output_pdf(path, self._bytes, self._pane)
        print_pdf_file(self._win, path, self._status_var.set)

    # -- load / analyze ------------------------------------------------------

    def _fetch(self) -> None:
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open the slip opinion in your web browser instead?",
                parent=self._win,
            ):
                webbrowser.open(self._url)
            self._win.destroy()
            return

        def run() -> None:
            # Bookmarked slip opinions keep a local copy — reopen from it.
            if (hasattr(self._app, "bookmarks")
                    and self._app.bookmarks.has(f"slip:{self._url}")):
                cached = bookmark_pdf_read(self._url)
                if cached is not None:
                    self._post(self._show, cached)
                    return
            try:
                # A #page= link counts the PDF's pages as published, cover
                # and all.
                fetched = pdf_fetch.fetch_pdf_bytes(
                    self._url, timeout=45,
                    keep_cover=bool(self._start_page))
                if fetched is None:
                    raise RuntimeError("supremecourt.gov did not return a PDF")
                data, final_url = fetched
                self._url = final_url
            except Exception as exc:
                self._post(self._error, f"Could not load the opinion: {exc}")
                return
            self._post(self._show, data)

        threading.Thread(target=run, daemon=True).start()

    def _error(self, msg: str) -> None:
        self._status_var.set(msg)
        try:
            if messagebox.askyesno(
                "Slip opinion", msg + "\n\nOpen it in your browser instead?",
                parent=self._win,
            ):
                webbrowser.open(self._url)
        except tk.TclError:
            pass

    def _show(self, data: bytes) -> None:
        self._bytes = data
        try:
            width = max(560, self._win.winfo_width() - 220)
        except tk.TclError:
            width = 800
        try:
            pane = PdfPane(
                self._body, data, width=width,
                link_style="recolor", uniform_crop=True,
            )
        except Exception as exc:
            self._error(f"Could not render the PDF: {exc}")
            return
        self._pane = pane
        pane.pack(side="left", fill="both", expand=True, padx=8, pady=4)
        if self._start_page:
            # After the pages are laid out: a pane scrolled before its first
            # layout has nowhere to go.
            self._win.after(
                150, lambda: pane.scroll_to_page(self._start_page))
        self._status_var.set(
            "Scanning for citations and separate opinions…")
        threading.Thread(target=self._analyze, args=(data,),
                         daemon=True).start()

    def _analyze(self, data: bytes) -> None:
        """Worker: read the opinion's text, citations and parts."""
        read = read_scan(data)
        self._post(self._analyzed, read["pages"], read["links"],
                   read["sections"], read["quiet"])

    def _analyzed(self, pages: list, links: dict, sections: list,
                  quiet: "set[int] | None" = None) -> None:
        if self._pane is None:
            return
        self._pages = pages
        self._pane.enable_find(pages)
        if links:
            self._pane.set_citation_links(
                links, self._open_cite, self._open_cite_browser,
                quiet_pages=quiet)
        self._build_nav(sections)
        n = sum(len(v) for v in links.values())
        bits = []
        if n:
            bits.append(f"{n} citation link{'s' if n != 1 else ''} "
                        "(shown in blue)")
        if len(sections) > 1:
            bits.append(f"{len(sections)} opinion parts")
        if pages:
            bits.append(f"{ACCEL}-F to search; drag to select text")
        self._status_var.set("; ".join(bits) or "Slip opinion loaded.")

    def _build_nav(self, sections: list) -> None:
        """The right-hand strip listing the opinion's parts; clicking one
        scrolls the PDF to that part's first page."""
        if len(sections) < 2 or self._pane is None:
            return
        nav = _parts_strip(self._body, sections, self._goto_page)
        nav.pack(side="right", fill="y", padx=(0, 8), pady=4)
        self._nav = nav

    def _goto_page(self, page: int, y_pt: Optional[float] = None) -> None:
        if self._pane is not None:
            self._pane.scroll_to_page(page, y_pt)

    # -- citation dispatch ----------------------------------------------------

    def _open_cite(self, action: tuple, snippet: str) -> None:
        if self._app is not None:
            citation_opener.follow_citation(self._app, self._win, action,
                                            self._status_var.set, snippet=snippet)
        else:
            open_citation_in_browser(action, snippet)

    def _open_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)

    # -- text view -------------------------------------------------------------

    def _show_text(self) -> None:
        if self._clean_text is not None:
            SlipTextWindow(
                self._win, self._title, self._clean_text, app=self._app,
                bookmarks=self,
            )
            return
        if not self._pages:
            self._status_var.set(
                "The text layer isn't ready yet — try again in a moment.")
            return
        self._status_var.set("Converting the PDF to text…")

        def run() -> None:
            try:
                text = slip_opinion.to_clean_text(self._pages)
            except Exception as exc:
                self._post(self._status_var.set, f"Text conversion failed: {exc}")
                return
            if self._description:
                text = (f"{self._title}\n\n{self._description}\n\n"
                        f"{'—' * 30}\n\n{text}")
            self._clean_text = text
            self._post(self._open_text_window)

        threading.Thread(target=run, daemon=True).start()

    def _open_text_window(self) -> None:
        self._status_var.set("Text ready.")
        if self._clean_text is not None:
            SlipTextWindow(
                self._win, self._title, self._clean_text, app=self._app,
                bookmarks=self,
            )
