"""Showing a case's scan, and saving and printing it, for its text's reader."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import messagebox
from typing import Callable, Optional

import case_citation
import output_jobs
import pdf_printing
import print_citation
from case_law_files import CaseLawPdfChoice
from case_scan import CaseScan, pages_can_be_shown
from citations import cite_for_era
from cite_forms import bluebook_display_name
from floating_pdf import FloatingPdfWindow
from open_links import open_citation_in_browser
from opinion_citation import OpinionCitation
from pdf_pane import PdfPane
from pdf_window import client_for_window
from print_dialog import print_pdf
from scan_names import (
    build_default_filename,
    is_redacted_case_pdf,
    is_us_reports_pdf,
    scan_citation_item,
)
from scan_places import ScanPlaces
from scan_reading import ScanReadings
from widgets import ACCEL

_NO_PDF = "No PDF is available for this opinion."


def _margin(url: str) -> Optional[int]:
    """The U.S. Reports' pages are set small, and get more room."""
    return PdfPane._MARGIN * 3 if is_us_reports_pdf(url) else None


class ScanView:
    """The scan of the case that a reader's window, *win*, is open on.  Its
    pages go to a floating viewer, reused for each scan chosen; in the
    reporter interface they go into the window the text is in."""

    def __init__(self, app, win, status: tk.Variable, scan: CaseScan,
                 item: dict, citation: OpinionCitation,
                 readings: ScanReadings, places: ScanPlaces, *,
                 parent: Callable, say: Callable[[str], None],
                 busy: Callable, refresh: Callable,
                 build_text: Callable, bookmarks) -> None:
        """``parent()`` is a window to hang a dialog on, and *say* reports in
        *status* if that is still there: a viewer outlives the reader that
        opened it.  ``busy()`` greys the button that asks for the scan and
        ``refresh()`` puts it right again.  *build_text* and *bookmarks* are
        for the viewer (see FloatingPdfWindow)."""
        self._app = app
        self._win = win
        self._status = status
        self._scan = scan
        self._item = item
        self._citation = citation
        self._readings = readings
        self._places = places
        self._parent = parent
        self._say = say
        self._busy = busy
        self._refresh = refresh
        self._build_text = build_text
        self._bookmarks = bookmarks
        self._viewer: Optional[FloatingPdfWindow] = None
        # What to do with the scan when the search for it is over.
        self._then: Optional[Callable] = None

    # -- asking for it ----------------------------------------------------------

    def view(self) -> None:
        """Show the scan: at once if it is here, or as soon as it is."""
        scan = self._scan
        if not pages_can_be_shown():
            if self._offer_browser():
                self.open_in_browser()
            return
        self._places.leave(scan.ready[1] if scan.ready else scan.url)
        if scan.ready:
            self.show(*scan.ready)
        elif scan.found:
            self._busy()
            self._status.set("Opening the PDF of the opinion…")
            scan.fetch(scan.url, self.show, self.failed)
        else:
            self._busy()
            self._when_found(self.view)

    def choose(self, choice: CaseLawPdfChoice) -> None:
        """Show the scan of one of the reports the case is in."""
        scan = self._scan
        if not pages_can_be_shown():
            if self._offer_browser():
                webbrowser.open(choice.url)
            return
        self._places.leave(choice.url)
        if scan.ready and scan.ready[1] == choice.url:
            self.show(*scan.ready)
            return
        self._busy()
        self._status.set(f"Opening PDF for {choice.cite}...")
        scan.fetch(choice.url, self.show, self.failed)

    def open_in_browser(self) -> None:
        """Open the scan in the web browser, once it is found."""
        if self._scan.found:
            webbrowser.open(self._scan.url)
            self._status.set("Opened the PDF in your browser.")
        else:
            self._when_found(self.open_in_browser)

    def _when_found(self, then: Callable) -> None:
        self._then = then
        self._status.set("Locating a PDF of the opinion…")
        if not self._scan.looking:
            self._scan.look_after_all()

    def looked(self, found: bool) -> None:
        """The search for the scan is over."""
        if self._scan.ready:
            self._readings.show(*self._scan.ready)
        then, self._then = self._then, None
        if then is None:
            return
        if found:
            then()
        else:
            self.failed(_NO_PDF)

    def _offer_browser(self) -> bool:
        return messagebox.askyesno(
            "PDF viewer not installed",
            "Viewing PDFs inside the app needs two Python packages:\n\n"
            "    pip install pypdfium2 Pillow\n\n"
            "Open the PDF in your web browser instead?",
            parent=self._win)

    def failed(self, message: str) -> None:
        self._refresh()
        self._status.set(f"PDF: {message}")
        if not self._scan.url:
            messagebox.showinfo("PDF", message, parent=self._win)
        elif messagebox.askyesno(
                "PDF", f"{message}\n\nOpen the PDF in your web browser "
                "instead?", parent=self._win):
            webbrowser.open(self._scan.url)

    # -- showing it -------------------------------------------------------------

    def show(self, data: bytes, url: str) -> None:
        """Open the scan in the floating viewer, at the place the text is
        being read.  The text stays open beside it."""
        place = self._places.left_at(url)
        self._scan.show(data, url)
        title = self.title(url)
        viewer = self._viewer
        if viewer is not None and not viewer.alive():
            viewer = None
        try:
            if viewer is None:
                viewer = self._open_viewer(data, url, title)
            elif not viewer.showing(url):
                viewer.set_pdf(data, url, title, margin=_margin(url))
        except Exception as exc:  # pragma: no cover - render/lib failure
            self._viewer = None
            self.failed(str(exc))
            return
        self._viewer = viewer
        viewer.surface()
        if place is not None:
            viewer.scroll_to_page(*place)
        self._refresh()
        self._status.set("Showing the official PDF in its own window "
                         f"({ACCEL}+W closes it).")

        def read(reading: dict) -> None:
            viewer.apply_analysis(reading)
            # Its pages may have said which report they are of.
            viewer.set_title(self.title(url))

        self._readings.show(data, url, read)

    def _open_viewer(self, data: bytes, url: str,
                     title: str) -> FloatingPdfWindow:
        # The app's, not the reader's: closing the text leaves the scan open,
        # and the case's name on it opens the text again.
        viewer = FloatingPdfWindow(
            self._app.root, data, url, title,
            anchor=self._win.winfo_toplevel(), margin=_margin(url),
            app=self._app, on_close=self._closed,
            on_build_text=self._build_text,
            on_citation_edited=self.retitle, bookmarks=self._bookmarks,
            **self._handlers())
        # Nothing else holds it once the reader is gone.
        self._app.cited_pdf_windows.add(viewer)
        return viewer

    def _handlers(self) -> dict:
        """What a window showing the scan is to do with it."""
        return {"on_save": self.save, "on_print": self.print_pages,
                "on_cite": self.follow,
                "on_cite_browser": open_citation_in_browser}

    def _closed(self, viewer) -> None:
        if self._viewer is viewer:
            self._viewer = None
        self._app.cited_pdf_windows.discard(viewer)

    def show_in(self, window) -> None:
        """Give the scan, or word that there is none, to the reporter window
        the text is in.  That opened on the text because the citation alone
        turned up no scan, and its P button waits for this."""
        if not self._scan.ready:
            try:
                window.no_scan_to_find()
            except tk.TclError:
                pass
            return
        data, url = self._scan.ready
        try:
            taken = window.attach_scan(
                data, url, self.title(url), margin=_margin(url),
                page_meta=self._scan.page_meta, **self._handlers())
        except Exception as exc:
            print(f"[reporter] handing the scan to the window failed: {exc}")
            return
        if taken:
            self._scan.show(data, url)
            self._readings.read(data, url, window.apply_analysis)

    # -- what it is called ------------------------------------------------------

    def _named(self, url: str) -> dict:
        """The case's record, to name the scan at *url* from: by the report
        its pages are of, and not the others the case is in."""
        return scan_citation_item(
            case_citation.named_record(self._item, self._citation.facts),
            url, self._scan.us_cite(url))

    def title(self, url: str) -> str:
        return (self._citation.edited
                or bluebook_display_name(self._named(url))
                or self._citation.title() or self._win.title())

    def retitle(self) -> None:
        """The citation has changed, here or in the text beside the scan."""
        if self._viewer is None or not self._scan.shown:
            return
        try:
            if self._viewer.alive():
                self._viewer.set_title(self.title(self._scan.shown[1]))
        except tk.TclError:
            pass

    # -- saving and printing ----------------------------------------------------

    def save(self, pane: Optional[PdfPane] = None) -> None:
        """Save the pages as *pane* shows them, cropped and centred: the file
        that Print prints."""
        if self._scan.shown:
            output_jobs.save_pdf(self._parent(), self._file_name(),
                                 self._writer(pane), self._tell)

    def print_pages(self, pane: Optional[PdfPane] = None) -> None:
        if self._scan.shown:
            print_pdf(self._parent(), self._file_name(),
                      self._writer(pane), self._tell)

    def _tell(self, message: str) -> None:
        """Say how saving or printing goes, where the pages are."""
        self._say(message)
        if self._viewer is not None and self._viewer.alive():
            self._viewer.tell(message)

    def _file_name(self) -> str:
        return build_default_filename(self._named(self._scan.shown[1]))

    def _writer(self, pane: Optional[PdfPane]) -> Callable[[str], None]:
        """What writes the pages now on show to a path, on any thread."""
        data, url = self._scan.shown
        shown = pane.shown_pages() if pane is not None else None
        # A redacted scan has black bars, a waste of ink, and one of them is
        # over the citation at the head of the page.
        redacted = is_redacted_case_pdf(url)
        head = self._running_head(data, url) if redacted else lambda: ""

        def write(path: str) -> None:
            pdf_printing.write_output_pdf(
                path, data, shown, whiten=redacted, header=head(),
                clean_borders=not is_us_reports_pdf(url))

        return write

    def _running_head(self, data: bytes, url: str) -> Callable[[], str]:
        """What looks up the citation to letter at the head of the pages, by
        the name the window goes by, not the docket caption the case's
        record may carry."""
        item, edited = self._named(url), self._citation.edited
        chosen = next((choice.cite for choice in self._scan.choices
                       if choice.url == url), "")
        client = client_for_window(self._app)

        def look_up() -> str:
            try:
                return print_citation.case_law_print_citation(
                    data, url, item=item, cite_hint=chosen,
                    client=client, edited=edited)
            except Exception as exc:
                print(f"[pdf] header citation failed: {exc}")
                return ""

        return look_up

    # -- the citations on its pages ---------------------------------------------

    def follow(self, action: tuple, snippet: str) -> None:
        """Follow a citation clicked on a page.  Whoever is reading a scan
        wants the cited opinion as it was printed too; one with no scan
        anywhere opens on its text."""
        parent, facts = self._parent(), self._citation.facts
        year = facts.get("year", "")
        kind, value = action
        if kind == "cite":
            # "4 Washington, 380" in 1873 is Washington's Circuit Court
            # Reports: the opinion's year says which series is meant.
            cite, at, pin = str(value).partition("@")
            action = "cite", cite_for_era(cite, year) + at + pin

        def as_text() -> None:
            self._app.follow_citation(parent, action, self._say, snippet)

        if not self._app.open_cited_case_pdf(
                parent, action, snippet, self._say, fallback=as_text,
                context_name=facts.get("name", ""), context_year=year,
                race=True, prefer_scan=True):
            as_text()       # not a case: a statute, a rule, a docket
