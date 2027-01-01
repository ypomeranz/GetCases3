"""A line typed into Spotlight, opened straight away when it is a citation.

The browser extension's clicks come this way too, so a citation clicked in
Chrome opens exactly as one typed into Spotlight does.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

import case_chooser
import citation_opener
import eng_rep
import eng_rep_window
import federal_register
import legislative_history
import leghist_window
import open_links
import old_books
import sec_decisions
import us_reports_cites
from case_search import cases_by_another_name
from cite_forms import FED_APPX_RE
from typed_citations import (
    citation_line_year,
    only_case_cited,
    parse_citation_line,
    parse_statute_query,
)
from window_front import bring_to_front


class TypedLookup:
    """What *app* does with a line the reader typed."""

    def __init__(self, app) -> None:
        self._app = app

    def open(self, query: str,
             before_open: Callable = lambda: None) -> bool:
        """Open *query* when it is a citation — a statute, rule or
        regulation, the Federal Register, legislative history, the SEC's or
        the English Reports, or a case — and say whether it was.
        *before_open* runs just before it opens (Spotlight takes its popup
        down there).  False leaves a case name, or anything else, to the
        caller to search for."""
        opens = self._reads_as(query)
        if opens is None:
            return False
        before_open()
        opens()
        return True

    def _reads_as(self, query: str) -> Optional[Callable]:
        """What opening *query* does, or None where it is no citation.  The
        order matters where one kind could be read as another."""
        app = self._app
        root, say = app.root, app._status_var.set

        # "88 Fed. Reg. 382" or "88 FR 382".
        register = federal_register.parse_query(query)
        if register:
            return lambda: citation_opener.open_statute_action(
                root, register, say, app=app)

        # "116 Cong. Rec. 36481", "S. Rep. No. 95-797", "Cong. Globe, 39th
        # Cong., 1st Sess. 2765".
        history = legislative_history.parse_query(query)
        if history:
            return lambda: leghist_window.open_leghist(
                root, history[1], say, app=app)

        # "8 S.E.C. 893, 915" — at HathiTrust, not the case search, which
        # would read "S.E.C." as a court's reporter and find nothing.
        sec = sec_decisions.parse_query(query)
        if sec:
            return lambda: open_links.open_sec(root, sec[1], say, app=app)

        # "4 Bl. Comm. *150", "2 How. St. Tr. 1, 15": at the Internet
        # Archive, likewise.
        book = old_books.parse_query(query)
        if book:
            return lambda: open_links.open_book(root, book[1], say, app=app)

        # "42 USC 1983(b)", "29 CFR 1614.105", "Fed. R. Civ. P. 56", "Cal.
        # Penal Code 187".  The section sign is optional — it can't be typed
        # on a keyboard.
        statute = parse_statute_query(query)
        if statute:
            return lambda: citation_opener.open_statute_action(
                root, statute, say, app=app, on_missing=app.tell_not_found)

        # "156 Eng. Rep. 145", "95 E.R. 807", or the report it was first
        # printed in: "9 Exch. 341", "Cro. Jac. 489" (a U.S. citation that
        # shares an abbreviation is told apart in eng_rep).  open_eng_rep
        # opens the CommonLII scan when the cite is in our index, and
        # otherwise searches CommonLII in the browser.  Never the case search
        # below, which takes "Eng. Rep." for a U.S. reporter and spends many
        # seconds on a lookup that cannot succeed.
        cited = eng_rep.ER_CITE_RE.search(query)
        if cited:
            spec = eng_rep.cite_spec(cited)
        else:
            nominate = eng_rep.iter_nominate_cites(query)
            spec = nominate[0][2] if nominate else ""
        if spec:
            return lambda: eng_rep_window.open_eng_rep(root, spec, say,
                                                       app=app)

        # What the readers' own detector finds in a text, which knows forms
        # the parser of typed lines does not: early federal reporters ("1
        # Sumner, 73", "35 Fed. Rep. 665"), Federal Cases by number, federal
        # slip opinions.
        found = only_case_cited(query)
        if found and found[2][0] != "cite":
            return lambda: citation_opener.follow_citation(
                app, root, found[2], say)
        return self._reads_as_case(query, found)

    def _reads_as_case(self, query: str,
                       found: Optional[tuple]) -> Optional[Callable]:
        """"365 U.S. 167" or "Monroe v. Pape, 365 U.S. 167, 171": *found* is
        the citation in it, where the readers' detector sees one."""
        typed = parse_citation_line(query)
        if found:
            start, _end, (_kind, target) = found
            cite, _, pin = target.partition("@")
            # The parser's own reading of the name, or else the caption ahead
            # of the citation.
            name = typed[0] if typed else query[:start]
            typed = name.strip().rstrip(",;–—- ").strip(), cite, pin
        if not typed:
            return None
        # "(2025)" after the cite: with the name, what picks the case when
        # more than one begins on the cited page.
        return self._opens_case(query, *typed, citation_line_year(query))

    def _opens_case(self, query: str, name: str, cite: str, pin: str,
                    year: str) -> Optional[Callable]:
        """What opens the case, or None with no one to ask for it."""
        app = self._app
        fetcher = app.scholar_fetcher()
        client = app.get_client() if app._token_var.get().strip() else None
        if fetcher is None and client is None:
            return None
        return lambda: self.open_case(query, name, cite, pin, year,
                                      fetcher, client)

    def open_known(self, name: str, cite: str, year: str) -> bool:
        """Open the American case *cite* is known to be, which as typed might
        be another book's: "1 Doug. 390" is Michigan's here, and England's to
        :meth:`open`.  Says whether there was anyone to ask for it."""
        opens = self._opens_case(f"{name}, {cite}", name, cite, "", year)
        if opens is None:
            return False
        opens()
        return True

    def open_case(self, query: str, name: str, cite: str, pin: str,
                  year: str, fetcher, client, *,
                  choose: bool = True) -> None:
        """Open a case citation as typed: its scan first, as a search result
        opens — the scan is up the moment it is found, and the text comes in
        behind it for T to show — and with no scan anywhere, its text: Google
        Scholar's, or failing that static.case.law's, or CourtListener's as
        the last resort.  The Federal Appendix keeps its own scan route, as a
        search result's does.

        Where nothing opens because several cases bear the citation and
        nothing typed says which — CourtListener files three under "2 Va.
        319" — the reader is asked which (*choose*), and the one picked is
        opened the same way, by its name and year."""
        app = self._app

        def run(scholar) -> None:
            # Asked here which case is meant, not there, so that the case
            # picked opens as a typed citation does: its scan first.
            if app.open_cited_text(name, cite, pin, scholar, client,
                                   year=year, choose=False):
                return
            cases = (us_reports_cites.cases_beginning_at(client, cite)
                     if choose else [])
            renamed = bool(cases_by_another_name(name, cases, year))
            if renamed or len(cases) > 1:
                app.post_root(self._ask_which, query, cite, pin, cases,
                              fetcher, client, name if renamed else "")
                return
            # The popup is already gone; ended in silence, the lookup would
            # read as the app having hung.
            label = f"{name}, {cite}" if name else cite
            app.post_root(app.tell_not_found, f"No case found for {label}.")

        def as_text(scholar=fetcher) -> None:
            threading.Thread(target=run, args=(scholar,), daemon=True).start()

        def after_the_race() -> None:
            # Every source came back empty at once (see CaseOpenRace): the
            # rest of the text path's tries — a scan by the citation alone, a
            # page of orders, which of several cases — with Google Scholar,
            # asked already, left out.
            as_text(None)

        action = ("cite", f"{cite}@{pin}" if pin else cite)
        # A page of orders typed with no name to pick the order: the reader
        # picks it (ask_orders), not the page shown named for no case.
        if FED_APPX_RE.search(cite) or not app.open_cited_case_pdf(
                app.root, action, query, app._status_var.set,
                fallback=as_text, name=name, ask_orders=True, race=True,
                year=year, race_fallback=after_the_race):
            as_text()

    def _ask_which(self, query: str, cite: str, pin: str, cases: list,
                   fetcher, client, name: str = "") -> None:
        """Ask which of *cases* the citation means, and open that one — asked
        once: if the case picked cannot be opened either, that is a miss.
        *name*: the name typed with it, where none of them answers to it."""
        chosen = case_chooser.choose_cited_case(
            self._app.root, cite, cases, bring_to_front=bring_to_front,
            name=name)
        if chosen is not None:
            self.open_case(query, chosen["name"], cite, pin,
                           chosen.get("year", ""), fetcher, client,
                           choose=False)
