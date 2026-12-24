"""Opening the text of the case a citation names, when its scan did not
answer first (see :mod:`case_lookup` for that).

Google Scholar is asked by the citation, then by the name with it; then
static.case.law, whose text of the printed report is paginated to the very
reporter the citation names; then CourtListener; and last its scan alone.
Where the citation is several cases' and nothing says which, the reader is
asked.
"""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Optional

import case_chooser
import case_law_files
import case_text
import pdf_window
import reader_window
import source_texts
import us_reports_cites
from bluebook_names import normal_case_caption
from case_law_files import orders_only, static_case_law_url
from case_matching import cite_state
from case_search import cases_by_another_name, cl_item_for_citation
from citations import pin_display
from cite_forms import (
    FED_APPX_RE,
    citation_search_variants,
    normalized_us_cite,
    scholar_lacks,
)
from court_hints import scholar_source_year
from scholar_cases import scholar_named_hit, take_page_mates
from window_front import bring_to_front

_UNASKED = object()


class CitedText:
    """The text of the case at *cite*, for :meth:`open` to find from what
    *app* can ask: Scholar's *fetcher* and CourtListener's *client*, either of
    them None.

    *name* (however much of the case name came with the citation) and *year*
    (from its parenthetical) pick the case when more than one begins on the
    cited page, and *pin* is the page to open it at.  *parent* is the window
    the citation was followed from.  ``prefetch_pdf=False`` opens the text
    without fetching its scan behind it, as from a brief shown as a PDF: a
    second PDF loading beside the open one can hang the app.  *choose*:
    whether the reader may be asked which case is meant."""

    def __init__(self, app, name: str, cite: str, pin: str, fetcher, client,
                 *, prefetch_pdf: bool = True,
                 parent: "Optional[tk.Misc]" = None, year: str = "",
                 choose: bool = True) -> None:
        self.app = app
        self.name, self.cite, self.pin, self.year = name, cite, pin, year
        self.fetcher, self.client = fetcher, client
        self.parent = app.root if parent is None else parent
        self.prefetch_pdf = prefetch_pdf
        self.choose = choose
        self._record = _UNASKED
        self._sharing: Optional[list] = None
        #: The page of Google Scholar's that has the case but would not load:
        #: another source's text goes up meanwhile, the reader asking for
        #: this one behind it.
        self._scholar_retry = ""

    def open(self) -> bool:
        """Find it and open its window (worker thread).  Returns False when
        nothing was found; a question which case is meant counts as found:
        the lookup ended in that, not in nothing."""
        return (self._as_fed_appx_scan()
                or (scholar_lacks(self.cite, self.year)
                    and self._from_case_law(self.year))
                or self._from_scholar()
                or self._from_case_law()
                or self._from_courtlistener()
                or self._other_ways())

    # -- the sources, in turn -------------------------------------------------

    def _as_fed_appx_scan(self) -> bool:
        """Federal Appendix cases are scans Google Scholar rarely has: opened
        at the address the citation makes."""
        url = (static_case_law_url(self.cite)
               if FED_APPX_RE.search(self.cite) else None)
        if not url:
            return False
        title = f"{self.name} — {self.cite}" if self.name else self.cite
        self.app.post_root(lambda: pdf_window.open_case_law_pdf(
            self.parent, url, title, self.app.say_status, app=self.app))
        return True

    def _from_case_law(self, year: str = "") -> bool:
        """static.case.law's text, asked first for what Google Scholar has
        hardly any of: the Federal Cases (not Corfield v. Coryell, 6 F. Cas.
        546, nor Ex parte Merryman, 17 F. Cas. 144) and every lower federal
        court's decision older than Scholar's copies of them, such as Loeb v.
        Eastman Kodak Co., 183 F. 704 (3d Cir. 1910).  Asking Scholar for one
        took four searches, some sixteen seconds, before static.case.law
        answered in two."""
        source = (source_texts.case_law_text_source(
            [self.cite], self.name, year) if self.cite else None)
        if source is None:
            return False
        self._read(
            cite=self.cite, item=dict(source.item), cl_text=source.text,
            cl_parts=list(source.parts), cl_blocks=list(source.blocks),
            primary_source_label=source.source_label,
            primary_source_url=source.source_url,
            primary_source_kind=source.kind)
        return True

    def _from_scholar(self) -> bool:
        if self.fetcher is None:
            return False
        found, mates = None, []
        try:
            for cite in citation_search_variants(self.cite):
                found = self.fetcher.fetch_by_citation(
                    cite, case_name=self.name, year=self.year)
                # Several cases begin at it and nothing said which: the
                # reader is asked, not handed Scholar's first.
                mates = take_page_mates(self.fetcher)
                if not mates and not found and self.name:
                    found = scholar_named_hit(
                        self.fetcher, self.name, cite, self.year, self._facts)
                if mates or found:
                    break
        except Exception as exc:
            print(f"[citelist] scholar {self.cite!r}: {exc}")
        if mates:
            self.app.post_root(
                self.app.ask_which_scholar_case, self.parent, self.cite,
                self.pin, mates, self.fetcher, self.client, self.prefetch_pdf)
            return True
        if found:
            url, html = found
            self._read(url, html, cite=self.cite, item=None)
            return True
        try:
            self._scholar_retry = (
                self.fetcher.take_post_search_failure() or "")
        except Exception as exc:
            print(f"[citelist] scholar {self.cite!r}: {exc}")
        return False

    def _from_courtlistener(self) -> bool:
        item = self._courtlistener_record()
        if not item:
            return False
        try:
            parts, blocks, plain, _record = case_text.assemble_case_parts(
                self.client, item)
        except Exception as exc:
            print(f"[citelist] courtlistener {self.cite!r}: {exc}")
            return False
        if not (parts or plain):
            return False
        # (CourtListener's text need not print the reporter's pages.)
        self._read(item=item, cl_text=plain, cl_parts=parts, cl_blocks=blocks)
        return True

    def _other_ways(self) -> bool:
        """No source has its text: a question which case is meant, or a
        scan."""
        cite = self.cite
        if not cite:
            return False
        # The name answers to no case at the citation, though one there may
        # be its case by another name: the reader picks, rather than that
        # case's scan opening unasked (or, with no scan, nothing) — or, not
        # to be asked, nothing opens, and the caller asks.
        if (self.name or "").strip() and cases_by_another_name(
                self.name, self._cases_there(), self.year):
            return self.choose and self._ask(self.name)
        scan = case_law_files.case_law_pdf_for_cite(cite, self.name,
                                                    self.year)
        if scan:
            self.app.open_case_law_scan(scan, cite, self.pin, self.name,
                                        parent=self.parent)
            return True
        # A page of the U.S. Reports' orders is no one case's, so nothing
        # above answers for it; the page itself does — the order a name picks
        # out, or else the page named for no case (see scan_finder.find_scan).
        us = normalized_us_cite(cite)
        if us and orders_only(case_law_files.case_law_page_cases(us)):
            self.app.post_root(lambda: self.app.open_cited_case_pdf(
                self.parent,
                ("cite", f"{cite}@{self.pin}" if self.pin else cite),
                self.name, self.app.say_status, name=self.name))
            return True
        # Several cases begin at the citation, and nothing said which — or
        # what did answers to none the sources could open: the reader picks,
        # rather than hearing that nothing was found.
        return (self.choose and len(self._cases_there()) > 1
                and self._ask())

    # -- what the sources are told --------------------------------------------

    def _courtlistener_record(self) -> Optional[dict]:
        """CourtListener's record of the case at this citation: asked for once
        at most, by the first step that needs it."""
        if self._record is _UNASKED:
            self._record = None
            if self.client is not None and self.cite:
                try:
                    self._record = cl_item_for_citation(
                        self.client, self.cite, name=self.name)
                except Exception as exc:
                    print(f"[citelist] courtlistener {self.cite!r}: {exc}")
        return self._record

    def _facts(self) -> tuple:
        """The case's citations, year and state, from the citation and
        CourtListener's record of it — what a hit found by its name alone must
        agree with."""
        record = self._courtlistener_record() or {}
        cites = [self.cite,
                 *case_law_files.official_series_for(
                     self.cite, self.name, self.year),
                 *[str(c) for c in record.get("citation") or []]]
        year = self.year or str(record.get("dateFiled")
                                or record.get("date_filed") or "")[:4]
        return cites, year, next(filter(None, map(cite_state, cites)), "")

    def _cases_there(self) -> list:
        """The cases that begin at the citation."""
        if self._sharing is None:
            self._sharing = us_reports_cites.cases_beginning_at(
                self.client, self.cite)
        return self._sharing

    # -- what it ends in ------------------------------------------------------

    def _ask(self, name: str = "") -> bool:
        self.app.post_root(
            self.app.ask_which_case, self.parent, self.cite, self.pin,
            self._cases_there(), self.fetcher, self.client, self.prefetch_pdf,
            name)
        return True

    def _read(self, url: str = "", html: str = "", *, cite: str = "",
              **source) -> None:
        """Open the reader on a text, at the pin where its pages are *cite*'s
        reporter's."""
        retry = "" if html else self._scholar_retry

        def show() -> None:
            try:
                window = reader_window.ReaderWindow(
                    self.parent, self.app, url, html,
                    prefetch_pdf=self.prefetch_pdf, **source)
                if cite and self.pin:
                    window.jump_to_cite_page(cite, self.pin)
                if retry:
                    window.retry_scholar(self.cite, retry)
            except tk.TclError as exc:
                print(f"[citelist] {self.cite} could not open: {exc}")

        self.app.post_root(show)


# -- which case is meant --------------------------------------------------------

def scholar_cases_at(mates: list) -> list:
    """The cases Google Scholar lists at one page, as :func:`ask_which` names
    them.  Scholar's titles come in capitals as often as not ("NAT INST OF
    HEALTH v. AM PUBLIC HEALTH ASSN")."""
    return [{"name": normal_case_caption(row.title) or row.title,
             "year": scholar_source_year(row.source)} for row in mates]


def ask_which(app, parent, cite: str, pin: str, cases: list, fetcher, client,
              prefetch_pdf: bool = True, name: str = "") -> None:
    """Ask which of *cases* — the cases beginning at *cite*, ``{"name",
    "year"[, "url"]}`` — is meant, as an E.R. page's are asked, and open that
    one by its name and year; failing that, its static.case.law scan
    (``url``) where one came with it.  Asked once: a case picked that cannot
    be opened either is a miss, said so.  *name*: the name the citation came
    with, where none of them answers to it (see cases_by_another_name)."""
    try:
        host = parent if parent.winfo_exists() else app.root
    except (AttributeError, tk.TclError):
        host = app.root
    chosen = case_chooser.choose_cited_case(
        host, cite, cases, bring_to_front=bring_to_front, name=name)
    if chosen is None:
        return

    def run() -> None:
        if app.open_cited_text(
                chosen["name"], cite, pin, fetcher, client,
                prefetch_pdf=prefetch_pdf, view_parent=parent,
                year=chosen.get("year", ""), choose=False):
            return
        if chosen.get("url"):
            app.open_case_law_scan(chosen["url"], cite, pin, chosen["name"],
                                   parent=parent,
                                   expected_name=chosen["name"])
        else:
            app.post_root(app.tell_not_found,
                          f"Couldn't open {chosen['name']}, {cite}.", parent)

    threading.Thread(target=run, daemon=True).start()


def open_case_law_scan(app, url: str, cite: str, pin: str = "",
                       name: str = "", expected_name: str = "",
                       parent: "Optional[tk.Misc]" = None) -> None:
    """Open the static.case.law scan at *url* (from any thread)."""
    title = f"{name} — {cite}" if name and cite else (cite or name)
    if pin:
        title += f" at {pin_display(pin)}"

    def show() -> None:
        app.say_status(f"Opening {cite or name} (case.law PDF)…")
        pdf_window.open_case_law_pdf(
            app.root if parent is None else parent, url, title,
            app.say_status, app=app, expected_name=expected_name)

    app.post_root(show)
