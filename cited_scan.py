"""The window a case's scan opens in: the pages, with the text on its way
behind them.

Every case opened from its citation comes here, whether it was clicked in a
document, typed into Spotlight or picked from the search results, and so does
an opinion opened from the Supreme Court's own site.  :class:`CitedScan` is
what is known of the case.  It starts as the citation and the name in the link
and becomes the case's own caption, court and date once the text has come,
which rename the window and the files saved from it.
"""

from __future__ import annotations

import bisect
import re
import threading
import tkinter as tk
from typing import Callable, Optional

import case_citation
import citing_place
import output_jobs
import pdf_printing
import print_citation
import source_texts
from app_settings import load_config
from bookmarks import toggle_bookmark
from case_law_files import static_case_law_url
from case_matching import state_court_cite
from citation_overrides import citation_identity_keys, find_override
from citations import pin_display
from cite_forms import (
    CITE_PARSE_RE,
    SCOTUS_REPORTERS,
    bluebook_display_name,
    cluster_citations_to_strings,
    normalized_us_cite,
)
from floating_pdf import FloatingPdfWindow
from load_watch import yield_to_ui
from open_links import open_citation_in_browser
from pdf_pane import PdfPane
from pdf_window import client_for_window
from print_dialog import print_pdf
from scan_names import (
    build_default_filename,
    case_law_reporter_cite,
    is_redacted_case_pdf,
    is_us_reports_pdf,
    scan_citation_item,
    scan_page_for_pin,
)
from scan_reading import cite_printed_on, read_scan
from source_texts import CasePdfTextSource, cl_text_record, slip_text_source
from text_ahead import TextAhead


class CitedScan:
    """A case's scan, and all that is learned of the case while it is open."""

    def __init__(self, app, data: bytes, url: str, cite: str, name: str, *,
                 pin: str = "", item: Optional[dict] = None,
                 decided: str = "", writing: str = "merits",
                 start_page: Optional[int] = None,
                 status: Callable[[str], None] = lambda _text: None) -> None:
        """*item* is CourtListener's record of the case, where the scan was
        found by one.  *decided* and *writing* find the text of an opinion
        opened from the Supreme Court's site (see text_ahead).  *start_page*
        is a page of the file, from 0, where the link named one itself."""
        self._app = app
        self.data = data
        self.url = url
        self.cite = cite
        self.name = name
        self.pin = pin
        self.item = item
        self.decided = decided
        self.writing = writing
        self.start_page = start_page
        self._status = status
        #: A page of orders opened for no one of them: it goes by its citation
        #: alone, and has no text, since any would be one order's.
        self.is_orders_page = bool((item or {}).get("_orders_page"))
        self.window: Optional[FloatingPdfWindow] = None
        #: What the opinion's text says of the case.
        self.record: dict = {}
        #: Google Scholar's page, as ``(url, html)``, and the text of another
        #: site, which is shown until that comes or if it never does.
        self.page: Optional[tuple] = None
        self.text: Optional[CasePdfTextSource] = None
        #: What was read off the pages (see scan_reading), and the page the
        #: window was opened at.
        self.reading: Optional[dict] = None
        self._opened_at: Optional[int] = None
        #: Where it cites the case it was opened from, if it was opened from
        #: the list of those citing one, until its text is shown there; and
        #: the page of the scan that is on.
        self._citing_page: Optional[int] = None
        self._citing_place = citing_place.sought(
            item=item, cites=[cite] if cite else ())
        self._court_asked = False

    # -- the window -----------------------------------------------------------------

    def show(self, parent, *, geometry: str = "", page_meta=None,
             race=None) -> None:
        """Open the window beside the one *parent* is in, or at *geometry*,
        where the load's status window stood.  *race* is the case's opening,
        if that is fetching the text already."""
        root = self._app.root
        try:
            beside = (parent or root).winfo_toplevel()
        except (AttributeError, tk.TclError):
            beside = root
        # The text is sent for before the pages are drawn, which takes a while.
        if not self.is_orders_page:
            self._send_for_text(race)
        bookmark = CitedScanBookmark(self._app, self)
        try:
            # The app owns the window.  The one it was opened from only says
            # where to put it: closing that must leave this on screen.
            window = FloatingPdfWindow(
                root, self.data, self.url,
                " — ".join(filter(None, (self.name, self.cite))) or "PDF",
                margin=(PdfPane._MARGIN * 3 if is_us_reports_pdf(self.url)
                        else None),
                app=self._app, anchor=beside if beside is not root else None,
                on_save=self.save, on_print=self.print_pages,
                on_cite=self.follow, on_cite_browser=open_citation_in_browser,
                on_build_text=(None if self.is_orders_page
                               else self.build_text),
                on_close=self._app.cited_pdf_window_closed,
                on_citation_edited=self.retitle,
                bookmarks=bookmark,
                geometry=geometry, page_meta=page_meta)
        except Exception as exc:
            self._status(f"Could not show the PDF of {self.cite}: {exc}")
            return
        self.window = window
        self._app.cited_pdf_windows.add(window)
        if not self.is_orders_page:
            entry = bookmark.bookmark_descriptor()
            self._app.history.record(entry["key"], entry["label"],
                                     entry["payload"])
        self._app.recent_cases.opened(self._opened_item())
        if self.record:         # the text came first
            self.retitle()
        elif not self.is_orders_page and self.edited_citation():
            window.set_title(self.edited_citation())
        window.surface()
        self.go_to_pin()
        self._status(f"Showing the PDF of {self.cite}"
                     + (f" at {pin_display(self.pin)}" if self.pin else "")
                     + ".")
        threading.Thread(target=self._read_pages, daemon=True).start()

    def is_open(self) -> bool:
        return self.window is not None and self.window.alive()

    def _host(self):
        """What a dialog, or a case followed from here, is put beside."""
        try:
            if self.is_open():
                return self.window._win
        except (AttributeError, tk.TclError):
            pass
        return self._app.root

    def _read_pages(self) -> None:
        """Find the citations on the pages and the numbers printed on them
        (worker thread)."""
        yield_to_ui()           # the pages are being drawn just now
        reading = read_scan(self.data, self.url, pause=yield_to_ui,
                            state_court=state_court_cite(self.cite))
        reading["pdf_cite"] = (cite_printed_on(reading["pages"])
                               if is_us_reports_pdf(self.url) else "")
        cited = self._find_citing(reading["pages"])
        self.reading = reading

        def show() -> None:
            self.window.apply_analysis(reading)
            self.go_to_pin(reading["pages"])
            if cited and self.is_open():
                # Unless it is being read by now, or its text is.
                if self.window.viewport_page() in (None, 0, self._opened_at):
                    self.window.show_passage(*cited)
                self._citing_page = cited[0][0]

        self._app.post_root(show)

    def _find_citing(self, pages: list) -> Optional[tuple]:
        """Where on the *pages* it cites the case it was opened from, as the
        first and last letters of the passage: each a page and a place in it."""
        place = self._citing_place
        if place is None:
            return None
        starts, length = [], 0
        for page in pages:
            starts.append(length)
            length += len(page) + 1
        found = place.find("\n".join(
            "".join(ch[:1] or " " for ch, _box in page) for page in pages))
        if found is None:
            return None

        def spot(at: int) -> tuple:
            page = bisect.bisect_right(starts, at) - 1
            return page, at - starts[page]

        return spot(found[0]), spot(found[1] - 1)

    def follow(self, action: tuple, snippet: str) -> None:
        """Follow a citation clicked on a page: a case to its own scan, or to
        its text where it has none, and anything else — a statute, a rule, an
        English report — wherever the app opens it."""
        host = self._host()

        def as_text() -> None:
            self._app.follow_citation(host, action, self._status, snippet)

        # The case these pages are of, for a citation to its own orders.
        if not self._app.open_cited_case_pdf(
                host, action, snippet, self._status, fallback=as_text,
                context_name=str(self.record.get("name") or self.name or ""),
                race=True, prefer_scan=True):
            as_text()

    # -- the page a pin cite names ------------------------------------------------------

    def filed_under(self) -> str:
        """The citation these pages are filed under, which is what a pin cite
        is counted from."""
        if is_us_reports_pdf(self.url):
            cites = ((self.reading or {}).get("pdf_cite"),
                     *cluster_citations_to_strings(
                         self.record.get("cites") or []), self.cite)
            us = next(filter(None, (normalized_us_cite(str(c or ""))
                                    for c in cites)), "")
            if us:
                return us
        # A file found by the very citation clicked is that citation's.  Its
        # name may not say so: some volumes' files are named by other pages
        # ("10 Johns. 263" is 0267-01), and some reporters are not known by
        # their folder ("6 Binn. 316").
        clicked = static_case_law_url(self.cite) if self.cite else None

        def volume(address: str) -> str:
            return address.rsplit("/case-pdfs/", 1)[0].lower()

        if clicked and self.url and volume(clicked) == volume(self.url):
            return self.cite
        return case_law_reporter_cite(self.url)

    def go_to_pin(self, pages=None) -> None:
        """Go to the page cited: as the window opens, by counting, and again
        once the numbers on the *pages* have been read, which allows for a
        cover — unless the reader has gone somewhere else by then."""
        if not self.is_open():
            return
        if self.start_page is not None:
            target = self.start_page
        elif self.pin:
            target = scan_page_for_pin(self.filed_under(), str(self.pin),
                                       self.cite, pages, url=self.url)
        else:
            return
        if target is None or target == self._opened_at:
            return
        if (self._opened_at is not None and self.window.viewport_page()
                not in (None, self._opened_at)):
            return
        self._opened_at = target
        self.window.scroll_to_page(target)

    # -- the text behind the pages -------------------------------------------------------

    def _send_for_text(self, race) -> None:
        app = self._app
        try:
            fetcher = app.scholar_fetcher()
        except Exception as exc:
            print(f"[scholar] Google Scholar is not to be had: {exc}")
            fetcher = None
        TextAhead(
            self.cite, self.name, fetcher=fetcher,
            client=client_for_window(app), item=self.item,
            scan_url=self.url, decided=self.decided, writing=self.writing,
            own_text=lambda: slip_text_source(self.data, self.url, self.item),
            race=race, on_page=self._page_came, on_record=self._learned,
            on_source=self._text_came).start()

    def _page_came(self, url: str, html: str) -> None:
        self.page = (url, html)
        self._app.post_root(self._offer_page)

    def _text_came(self, source: CasePdfTextSource) -> None:
        self.text = source
        self._learned(cl_text_record(source))

    def _learned(self, record: dict) -> None:
        self.record = record

        def tell() -> None:
            self.retitle()
            self._ask_for_court()

        self._app.post_root(tell)

    def _offer_page(self) -> None:
        """Google Scholar's page came after T had shown another site's text:
        that window's reload button is to offer it."""
        reader = getattr(self.window, "_reader", None)
        if (reader is None or not self.page or not self.is_open()
                or reader.copies.scholar is not None):
            return
        try:
            reader.attach_scholar(*self.page,
                                  "Google Scholar's text has arrived")
        except tk.TclError:
            pass

    def build_text(self, host):
        """The reader on this case's text, for the window's T, with what has
        been read off the scan so that it can keep the place.  None if no text
        has come yet, or there is none."""
        item = self.named_item()
        item.pop("_us_reports_cite", None)      # it is for the file's name
        known = {"item": item, "chromeless": True, "prefetch_pdf": False,
                 "initial_pdf": (self.data, self.url),
                 "initial_pdf_analysis": self.reading}
        reader = self._reader_on(host, known)
        place = self._citing_place
        if reader is not None and place is not None:
            self._citing_place = None
            # Not if another page is being read by now.
            if self._citing_page in (None, self.window.viewport_page()):
                reader.jump_to_citing_place(place)
        return reader

    def _reader_on(self, host, known: dict):
        if self.page:
            return self._app.open_text_reader(host, *self.page, **known)
        if self.text is None:
            return None
        return self._app.open_text_reader(
            host, cl_text=self.text.text, cl_parts=list(self.text.parts),
            cl_blocks=list(self.text.blocks),
            primary_source_label=self.text.source_label,
            primary_source_url=self.text.source_url,
            primary_source_kind=self.text.kind, **known)

    # -- what the case is called ---------------------------------------------------------

    def named_item(self) -> dict:
        """The case as its citation and its file's name are to give it: by
        what its text says, with the citation clicked and the name in the link
        standing in until that comes, and cited to the report the pages are
        of."""
        record = self.record
        cites = [str(cite) for cite in record.get("cites") or [] if cite]
        if self.cite and self.cite not in cites:
            cites.append(self.cite)
        year = str(record.get("year") or "")
        court = str(record.get("court") or "")
        item = {"caseName": record.get("name") or self.name or "opinion",
                "citation": cites,
                "dateFiled": (str(record.get("date_filed") or "")
                              or (f"{year}-01-01" if year else "")),
                "court_id": court, "court": court}
        docket = next(filter(None, (
            str((known or {}).get("docketNumber") or "") for known in
            (self.item, getattr(self.text, "item", None)))), "")
        if docket and record.get("date_filed"):
            # What it is cited by until a report has it (rule 10.8.1(b)),
            # which takes the very day it was decided.
            item["docketNumber"] = docket
        # The opinion open beside the scan may have learned more since: a
        # court that was looked up, the year it settled on.
        reader = getattr(self.window, "_reader", None)
        if getattr(reader, "citation", None):
            item = case_citation.with_citation_facts(
                item, reader.citation.facts)
        return scan_citation_item(item, self.url)

    def _opened_item(self) -> dict:
        """The case for the list of those opened lately: with the citation it
        was opened by, whichever report the pages are of."""
        item = self.named_item()
        cites = [self.item.get("citation") if self.item else None,
                 item.get("citation"), [self.cite]]
        return {} if self.is_orders_page else {
            **item, "citation": list(dict.fromkeys(
                str(c) for some in cites for c in some or [] if c))}

    def edited_citation(self) -> str:
        """The citation the reader wrote for this case, here or in its text,
        if any; it is saved under every name the case goes by."""
        known = dict(getattr(self.text, "item", None) or self.item or {})
        cites = [*(self.named_item().get("citation") or []),
                 *(known.get("citation") or [])]
        try:
            return find_override(
                load_config().get("citation_overrides", {}),
                citation_identity_keys(known, self.cite, cites,
                                       self.page[0] if self.page else ""))
        except Exception as exc:
            print(f"[cite-pdf] reading the saved citation failed: {exc}")
            return ""

    def retitle(self) -> None:
        """Name the window by the case's citation."""
        if self.is_open():
            title = (self.edited_citation()
                     or bluebook_display_name(self.named_item()))
            if title:
                self.window.set_title(title)
                self._app.history.retitle(f"pdf:{self.url}", title)
            self._app.recent_cases.learned(self._opened_item())

    def _ask_for_court(self) -> None:
        """Ask CourtListener, once, which court decided a case whose own
        heading does not say in a form that is known.  A Supreme Court
        reporter's citation needs no court."""
        m = CITE_PARSE_RE.match(self.cite)
        if (self.record.get("court") or self._court_asked
                or self.is_orders_page or not self.cite
                or (m and m.group(2).strip() in SCOTUS_REPORTERS)):
            return
        client = client_for_window(self._app)
        if client is None:
            return
        self._court_asked = True
        item = dict(self.item or {})
        name = str(self.record.get("name") or self.name or "")

        def ask() -> None:
            try:
                court, _year = source_texts.cl_court_and_year(
                    client, self.cite, item, name=name)
            except Exception as exc:
                print("[cite-pdf] asking CourtListener for the court failed: "
                      f"{exc}")
                return
            if court:
                self._app.post_root(take, court.strip().lower())

        def take(court: str) -> None:
            if not self.record.get("court"):    # it may have come meanwhile
                self.record = {**self.record, "court": court}
                self.retitle()

        threading.Thread(target=ask, daemon=True).start()

    # -- saving and printing --------------------------------------------------------------

    def save(self, pane: Optional[PdfPane] = None) -> None:
        """Save the pages as *pane* shows them: the file that Print prints."""
        if self.data:
            output_jobs.save_pdf(self._host(), self._file_name(),
                                 self._writer(pane), self._tell)

    def print_pages(self, pane: Optional[PdfPane] = None) -> None:
        if self.data:
            print_pdf(self._host(), self._file_name(),
                      self._writer(pane), self._tell)

    def _tell(self, message: str) -> None:
        """Say how saving or printing goes, where the pages are."""
        if self.window is not None and self.window.alive():
            self.window.tell(message)
        self._status(message)

    def _file_name(self) -> str:
        if self.is_orders_page:
            return self.cite or "orders"
        return build_default_filename(self.named_item())

    def _writer(self, pane: Optional[PdfPane]) -> Callable[[str], None]:
        """What writes the pages to a path, on any thread."""
        data, url = self.data, self.url
        shown = pane.shown_pages() if pane is not None else None
        # A redacted scan has black bars, a waste of ink, and one of them is
        # over the citation at the head of the page.
        redacted = is_redacted_case_pdf(url)
        head = self._running_head() if redacted else lambda: ""

        def write(path: str) -> None:
            pdf_printing.write_output_pdf(
                path, data, shown, whiten=redacted, header=head(),
                clean_borders=not is_us_reports_pdf(url))

        return write

    def _running_head(self) -> Callable[[], str]:
        """What looks up the citation to letter at the head of the pages."""
        data, url, cite = self.data, self.url, self.cite
        if self.is_orders_page:
            return lambda: cite
        edited = self.edited_citation()
        item, client = self.named_item(), client_for_window(self._app)

        def look_up() -> str:
            try:
                return print_citation.case_law_print_citation(
                    data, url, item=item, cite_hint=cite, client=client,
                    edited=edited)
            except Exception as exc:
                print(f"[cite-pdf] header citation failed: {exc}")
                return ""

        return look_up


class CitedScanBookmark:
    """What bookmarks a case while its scan is on show (its text has the
    reader's own bookmark).  The scan is kept beside the bookmark, so it opens
    again without the network, in the same kind of window (see
    case_lookup.reopen_scan)."""

    def __init__(self, app, scan: CitedScan) -> None:
        self._app = app
        self._scan = scan

    def _label(self) -> str:
        """What the window is called now."""
        scan = self._scan
        try:
            title = (scan.window.current_title() if scan.window is not None
                     else "")
        except (AttributeError, tk.TclError):
            title = ""
        title = title or " — ".join(filter(None, (scan.name, scan.cite)))
        return re.sub(r"\s+", " ", title).strip()

    def bookmark_descriptor(self) -> Optional[dict]:
        scan = self._scan
        if self._app is None or not scan.url:
            return None
        label = self._label() or scan.url
        return {
            "key": f"pdf:{scan.url}", "label": label, "noun": "case",
            "payload": {
                "type": "cited", "url": scan.url, "title": label,
                "cite": scan.cite, "name": scan.name,
                "cl_item": dict(scan.item or {}), "decided": scan.decided,
                "writing": scan.writing, "start_page": scan.start_page,
            },
        }

    def toggle_bookmark(self) -> None:
        toggle_bookmark(self, self._scan.data)
