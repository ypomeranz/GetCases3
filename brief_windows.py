"""A brief with every citation in it to be clicked: its text, or its pages."""

from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Optional

import citation_opener
import output_jobs
import reader_font
from citations import scan_text as _scan_text
from cited_cases_download import BriefCompileResolver, CompileProgressDialog
from open_links import open_citation_in_browser
from pdf_pane import BRIEF_TINTS, PdfPane, brief_action_category
from pdf_text import (
    citation_links_from_visible_pdf_text,
    extract_pdf_text_and_style,
)
from reader_keys import (
    bind_reader_page_keys,
    bind_reader_scroll_keys,
    bind_text_scroll_keys,
)
from scan_process import detect_links as detect_brief_links
from text_find import TextFinder
from view_hosts import secondary_view_host
from widgets import (
    ACCEL,
    UI,
    fit_toplevel_geometry,
    install_status_label,
    serif,
    ui_button,
    ui_frame,
    ui_label,
)
from window_menus import install_window_menubar


class BriefTextWindow:
    """Renders a brief's text (extracted from PDF, Word, RTF or plain text) with
    every detected citation highlighted (by category) and clickable — cases open
    in the Scholar reader, statutes / rules / regulations / the Constitution in
    the statute viewer; right-click opens any citation in the web browser."""

    def __init__(self, parent: tk.Misc, app,
                 name: str, text: str,
                 pdf: Optional[bytes] = None) -> None:
        """*pdf*: the file the text was read from, if that is a PDF."""
        self._app = app
        self._name = name
        self._pdf = pdf
        self._src = text
        self._link_actions: dict[str, tuple[str, str]] = {}
        self._link_n = 0

        self._win = secondary_view_host(parent, app)
        self._win.title(f"Brief — {name}")
        self._win.geometry("860x720")
        self._win.minsize(500, 320)
        self._window_menubar = install_window_menubar(app, self._win)
        self._build_ui()
        self._render()

    def _build_ui(self) -> None:
        win = self._win
        legend = ui_frame(win)
        legend.pack(fill="x", padx=12, pady=(12, 0))
        ui_label(legend, "Citations are highlighted and clickable:",
                 muted=True).pack(side="left")
        for cat, label in (("case", "Cases"), ("statute", "Statutes / Rules"),
                           ("const", "Constitution")):
            tk.Label(legend, text=f" {label} ", background=BRIEF_TINTS[cat],
                     foreground=UI["text"]).pack(side="left", padx=(8, 0))

        text_frame = ui_frame(win)
        text_frame.pack(fill="both", expand=True, padx=12, pady=8)
        base = tkfont.Font(family=serif(win), size=reader_font.size())
        txt = tk.Text(text_frame, wrap="word", font=base, padx=14, pady=10,
                      relief="flat", borderwidth=0, highlightthickness=0,
                      spacing2=4)
        self._text = txt
        vsb = ttk.Scrollbar(text_frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        for cat, color in BRIEF_TINTS.items():
            txt.tag_configure(cat, background=color)
        txt.tag_configure("brieflink", underline=False)
        txt.tag_bind("brieflink", "<Enter>",
                     lambda _e: txt.config(cursor="hand2"))
        txt.tag_bind("brieflink", "<Leave>", lambda _e: txt.config(cursor=""))
        self._finder = TextFinder(win, txt, text_frame)
        bind_text_scroll_keys(win, txt)

        bottom = ui_frame(win)
        bottom.pack(fill="x", padx=12, pady=(0, 10))
        # Compile every cited authority into one downloadable zip (see
        # _download_all_cases): cases via static.case.law / Scholar / CL,
        # statutes and rules as their text, all Bluebook-named.
        self._download_btn = ui_button(
            bottom, "Download Cited Cases…", primary=True, width=188,
            command=self._download_all_cases,
        )
        self._download_btn.pack(side="right", padx=(8, 0))
        ui_button(bottom, "Check Quotations…", width=152,
                  command=lambda: self._app.briefs.check_open(
                      self._win, self._name, self._src, self._pdf)
                  ).pack(side="right", padx=(8, 0))
        self._status_var = tk.StringVar(value="")
        install_status_label(bottom, self._status_var, padx=(0, 0))

    def _render(self) -> None:
        txt = self._text
        src = self._src
        links = detect_brief_links(src)
        pos = 0
        for start, end, action in links:
            if start < pos:
                continue
            if start > pos:
                txt.insert("end", src[pos:start])
            self._link_n += 1
            tag = f"lnk{self._link_n}"
            seg = re.sub(r"\s+", " ", _scan_text(src[start:end])).strip()
            self._link_actions[tag] = (action, seg)
            cat = brief_action_category(action[0])
            txt.insert("end", src[start:end], (cat, "brieflink", tag))
            txt.tag_bind(tag, "<Button-1>",
                         lambda _e, t=tag: self._follow(t))
            txt.tag_bind(tag, "<Button-3>",
                         lambda _e, t=tag: self._follow_browser(t))
            pos = end
        if pos < len(src):
            txt.insert("end", src[pos:])
        txt.config(state="disabled")
        n = len(links)
        self._status_var.set(
            f"{n} citation{'' if n == 1 else 's'} found — left-click to open, "
            "right-click to open in browser." if n else "No citations detected."
        )

    def _follow(self, tag: str):
        entry = self._link_actions.get(tag)
        if entry:
            citation_opener.follow_citation(self._app, self._win, entry[0],
                                            self._status_var.set, snippet=entry[1])
        return "break"

    def _follow_browser(self, tag: str):
        entry = self._link_actions.get(tag)
        if entry:
            open_citation_in_browser(entry[0], entry[1])
        return "break"

    # ------------------------------------------------------------------
    # Download every cited authority into one zip
    # ------------------------------------------------------------------

    def _download_all_cases(self) -> None:
        """Compile every authority the brief cites into a single zip the user
        chooses, each file named with its proper Bluebook citation.  Federal
        Appendix cases come from static.case.law's JSON as text; unpublished
        opinions from RECAP; every other case is exported as RTF from the saved
        Google Scholar copy, then CourtListener, then (only if it must) a fresh
        Google Scholar search; statutes and rules as their text.  The work runs
        off-thread behind a progress dialog."""
        import brief_compiler

        authorities = brief_compiler.collect_authorities(self._src)
        if not authorities:
            self._status_var.set("No citations to download.")
            return
        n_cases = sum(1 for a in authorities if a.is_case)
        n_other = len(authorities) - n_cases
        path = filedialog.asksaveasfilename(
            parent=self._win, title="Save cited authorities as…",
            defaultextension=".zip",
            filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")],
            initialfile="Cited Authorities.zip",
        )
        if not path:
            return

        # Resolve the CourtListener client and Scholar fetcher here on the main
        # thread (they read tk variables); either may be None.
        client = None
        try:
            if self._app is not None and self._app._token_var.get().strip():
                client = self._app.get_client()
        except Exception as exc:
            print(f"[compile] client unavailable: {exc}")
        fetcher = None
        try:
            if self._app is not None:
                fetcher = self._app.scholar_fetcher()
        except Exception as exc:
            print(f"[compile] scholar unavailable: {exc}")

        resolver = BriefCompileResolver(client, fetcher)
        dialog = CompileProgressDialog(
            self._win, total=len(authorities),
            subtitle=f"{n_cases} case{'' if n_cases == 1 else 's'}"
                     + (f", {n_other} statute/rule{'' if n_other == 1 else 's'}"
                        if n_other else ""))
        self._status_var.set(
            f"Downloading {len(authorities)} cited "
            f"{'authority' if len(authorities) == 1 else 'authorities'}…")

        def progress(done: int, total: int, message: str) -> None:
            dialog.post_progress(done, total, message)

        def run() -> None:
            try:
                summary = brief_compiler.compile_to_zip(
                    authorities, resolver, path,
                    progress=progress,
                    should_cancel=dialog.is_cancelled,
                )
            except Exception as exc:
                dialog.post_error(str(exc))
                self._safe_status(f"Download failed: {exc}")
                return
            dialog.post_done(summary)
            msg = (f"Saved {summary.saved} of {len(authorities)} to "
                   f"{os.path.basename(path)}"
                   + (" (cancelled)" if summary.cancelled else ""))
            self._safe_status(msg)

        threading.Thread(target=run, daemon=True).start()

    def _safe_status(self, s: str) -> None:
        try:
            self._win.after(0, self._status_var.set, s)
        except tk.TclError:
            pass


class LinkedPdfWindow:
    """Show an imported PDF *as a PDF* (the zoomable, cropped pane) with every
    detected citation clickable, styled as light-blue *text* rather than
    highlight boxes (``link_style="recolor"``, the slip-opinion viewer's
    approach) — cases open in the Scholar reader, statutes/rules/regulations/
    Constitution in the statute viewer, right-click opens in the browser.

    The citation scan runs on a background thread; PDFium access (here and in the
    pane's rendering) is serialized through ``PDFIUM_LOCK`` so the scan and the
    render never call the C library at the same time — the threading conflict
    that sank the earlier attempt.  Detection produces only plain data, which is
    handed to the pane back on the main thread.
    """

    def __init__(self, parent: tk.Misc, app,
                 pdf_bytes: bytes, name: str) -> None:
        self._app = app
        self._name = name
        self._bytes = pdf_bytes
        self._pane: Optional[PdfPane] = None
        self._closed = False

        self._win = secondary_view_host(parent, app)
        self._win.title(f"PDF citations — {name}")
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, 860, 920, min_width=520, min_height=360,
                bottom_gap=72,
            )
        )
        self._win.minsize(520, 360)
        self._win.bind("<Destroy>", self._on_destroy)
        self._window_menubar = install_window_menubar(app, self._win)

        legend = ui_frame(self._win)
        legend.pack(fill="x", padx=12, pady=(12, 0))
        # Links are recolored blue in place (no category highlight boxes), so
        # the legend is a single line rather than the brief reader's swatches.
        self._legend_lbl = ui_label(legend, "Scanning for citations…",
                                    muted=True)
        self._legend_lbl.pack(side="left")

        self._body = ui_frame(self._win)
        self._body.pack(fill="both", expand=True)

        btns = ui_frame(self._win)
        btns.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        ui_button(btns, "Download Cropped PDF", primary=True, width=176,
                  command=self._download).pack(side="right")
        ui_button(btns, "Check Quotations…", width=152,
                  command=lambda: self._app.briefs.check_open(
                      self._win, self._name, "", self._bytes)
                  ).pack(side="right", padx=(0, 8))
        ui_button(btns, "−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(
            btns, "+", width=42,
            command=lambda: self._zoom(+1)).pack(side="left", padx=(6, 10))
        self._status_var = tk.StringVar(value="Loading PDF…")
        install_status_label(btns, self._status_var)

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            self._win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            self._win.bind(seq, lambda _e: self._zoom(-1))
        self._win.bind("<Control-0>", lambda _e: self._zoom(0))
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

        self._show()

    def _post(self, fn, *args) -> None:
        if self._closed:
            return
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._win:
            self._closed = True

    def _zoom(self, delta: int) -> None:
        if self._pane is not None:
            self._pane.zoom(delta)
            self._status_var.set(f"Zoom: {self._pane.zoom_percent()}%")

    def _show(self) -> None:
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            # No in-app PDF viewer — fall back to the text reader, which links
            # the same citations (just not drawn on the page).
            name = self._win.title().replace("PDF citations — ", "")
            self._win.destroy()
            self._app.briefs.open_as_text(self._bytes, name)
            return
        try:
            # Citation links are painted as light-blue text on the page (the
            # slip-opinion viewer's style) — no highlight boxes.
            pane = PdfPane(self._body, self._bytes, width=780,
                           link_style="recolor")
        except Exception as exc:
            messagebox.showerror("Import PDF", str(exc), parent=self._win)
            self._win.destroy()
            return
        pane.pack(fill="both", expand=True, padx=8, pady=4)
        self._pane = pane
        self._status_var.set("Scanning for citations…")
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self) -> None:
        try:
            # one extraction pass, text and styling together
            pages, italics = extract_pdf_text_and_style(self._bytes)
            links, quiet = citation_links_from_visible_pdf_text(
                self._bytes, pages, italics)
        except Exception as exc:
            self._post(self._scan_failed, str(exc))
            return
        self._post(self._scan_done, links, pages, quiet)

    def _scan_failed(self, msg: str) -> None:
        self._legend_lbl.configure(text="Citation scan failed:")
        self._status_var.set(msg)

    def _scan_done(self, links: dict, pages: list,
                   quiet: "set[int] | None" = None) -> None:
        if self._closed or self._pane is None:
            return
        self._pane.set_citation_links(links, self._open_cite,
                                      self._open_cite_browser,
                                      quiet_pages=quiet)
        self._pane.enable_find(pages)   # Ctrl-F searches the text layer
        n = sum(len(v) for v in links.values())
        n_quiet = sum(len(v) for pg, v in links.items() if pg in (quiet or ()))
        has_text = any(pages)
        self._legend_lbl.configure(
            text=("Citations are clickable (not colored on scanned pages)."
                  if n and n_quiet
                  else "Citations are shown in blue and clickable." if n
                  else "No citations detected."))
        msg = (f"{n} citation link{'' if n == 1 else 's'} — left-click to open, "
               "right-click for the browser." if n
               else "No citations detected in this PDF's text layer.")
        if has_text:
            msg += (f"    {ACCEL}-F searches; drag selects text "
                    f"({ACCEL}+C copies).")
        self._status_var.set(msg)

    def _open_cite(self, action: tuple, snippet: str) -> None:
        # prefetch_pdf=False: warming a second big PDF while this viewer's
        # pane is live renders/extracts in parallel and can hang the app.
        citation_opener.follow_citation(
            self._app, self._win, action, self._safe_status,
            prefetch_pdf=False, snippet=snippet)

    def _open_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)

    def _safe_status(self, s: str) -> None:
        try:
            self._status_var.set(s)
        except tk.TclError:
            pass

    def _download(self) -> None:
        if self._pane is None:
            return
        data, shown = self._bytes, self._pane.shown_pages()

        def write(path: str) -> None:
            try:
                shown.export_best(path)
            except Exception as exc:
                print(f"[brief] saving the pages as shown failed: {exc}")
                with open(path, "wb") as fh:
                    fh.write(data)

        output_jobs.save_pdf(
            self._win,
            re.sub(r"[^\w.-]+", "_", self._win.title()).strip("_")
            or "document",
            write, self._safe_status, title="Download PDF")
