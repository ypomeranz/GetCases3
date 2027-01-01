"""The views of the side panel that are looked up once and kept: a case's
details, its docket, its related cases, and the Supreme Court's latest
opinions.  (The cases citing it are citing_view's, its outline
outline_view's.)"""

from __future__ import annotations

import re
import threading
import tkinter as tk
from dataclasses import dataclass, field
from typing import Callable, Optional

import oyez
import scotus_docket
import web_session
from case_records import (
    docket_number_list,
    item_docket_text,
    recap_docket_for_case,
    scotus_docket_tokens,
)
from citations import docket_numbers_in
from court_catalog import is_federal_court
from court_hints import SCOTUS_COURT_ID, scholar_court_id
from kept_searches import KeptCourtListener, KeptSearches
from panel_lines import (
    authorship_lines,
    courtlistener_lines,
    docket_lines,
    oyez_lines,
    recap_lines,
    recent_lines,
    related_lines,
)
from scholar_caption import scholar_caption_name
from side_panel import SidePanel


@dataclass
class OpenCase:
    """The case in the window, as far as it is known at the moment."""

    # As the window cites it.
    name: str = ""
    cite: str = ""
    year: str = ""
    court_id: str = ""
    is_scotus: bool = False
    #: Every citation printed above the opinion.
    header_cites: list = field(default_factory=list)
    #: The CourtListener record it was opened from, or {}.
    item: dict = field(default_factory=dict)
    # The opinion: its paragraphs, the writings in it, and its plain text.
    blocks: list = field(default_factory=list)
    parts: list = field(default_factory=list)
    text: str = ""
    scholar_url: str = ""

    def record_name(self) -> str:
        """What CourtListener's record calls it."""
        return re.sub(r"<[^>]+>", "", str(
            self.item.get("caseName") or self.item.get("case_name")
            or "")).strip()

    def record_date(self) -> str:
        return str(self.item.get("dateFiled") or self.item.get("date_filed")
                   or "")[:10]

    def every_cite(self) -> list[str]:
        """Every citation it is known by, the one it is cited by first."""
        cites: list[str] = []
        for cite in ([self.cite] + list(self.header_cites)
                     + list(self.item.get("citation") or [])):
            cite = re.sub(r"\s+", " ",
                          re.sub(r"<[^>]+>", "", str(cite))).strip()
            if cite and cite not in cites:
                cites.append(cite)
        return cites


@dataclass
class CaseWindow:
    """What the views ask of the window the panel is in."""

    app: object
    #: The window itself, which what they open is opened from.
    window: tk.Misc
    case: Callable[[], OpenCase]
    #: The case's record as filled out from the opinion and the database.
    filing: Callable[[], dict]
    #: ``post(fn, *args)`` calls *fn* on the Tk thread.
    post: Callable
    status: Callable[[str], None]

    def client(self):
        """CourtListener's client, or None without an API token: asking the
        app for one then would put up its "Missing Token" dialog, for a panel
        that merely opened."""
        if self.app is None or not self.app._token_var.get().strip():
            return None
        return self.app.get_client()


class LookedUpView:
    """A view filled by one lookup, run on a worker the first time the view
    is chosen and kept from then on.  One that fails is run again the next
    time."""

    TITLE = ""
    LOADING = "Loading…"
    FAILED = "Could not load this"

    def __init__(self, panel: SidePanel, around: CaseWindow) -> None:
        self._panel = panel
        self._around = around
        self._found: Optional[tuple] = None     # (title, lines)
        self._looking = False

    def prepare(self) -> Callable[[], tuple]:
        """Read what the lookup needs, on the Tk thread, and return the
        lookup: a call answering ``(title, lines)``."""
        raise NotImplementedError

    def show(self) -> None:
        if self._found is not None:
            self._panel.show(*self._found)
            return
        self._panel.show(self.TITLE, [("lbl", self.LOADING)])
        if self._looking:
            return
        self._looking = True
        look_up = self.prepare()

        def run() -> None:
            try:
                found, failed = look_up(), False
            except Exception as exc:
                print(f"[panel] {self.FAILED}: {exc}")
                found = (self.TITLE, [("lbl", f"{self.FAILED}: {exc}")])
                failed = True
            self._around.post(self._take, found, failed)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, found: tuple, failed: bool) -> None:
        """Keep what was found, and show it — unless the reader has set the
        panel to another view meanwhile."""
        self._looking = False
        if not failed:
            self._found = found
        if self._panel.view is self:
            self._panel.show(*found)


class CaseDetailsView(LookedUpView):
    """The Oyez line-up and summary for a Supreme Court case; when Oyez has
    nothing (a case too recent or too obscure for it) or never would (a lower
    court's), CourtListener's own record of the case — parties, court, date,
    parallel citations, panel; last, whatever authorship the open text itself
    reveals."""

    TITLE = "Opinions & Joins"
    LOADING = "Loading case details…"
    FAILED = "Could not load the case's details"

    def prepare(self) -> Callable[[], tuple]:
        case = self._around.case()
        # Oyez needs no token, so without one only the fallback goes.
        client = self._around.client()
        # The docket numbers the opinion gives ("No. 08-1448"): Oyez has no
        # page, and for the newest cases no citation, to find a case by.
        dockets: list[str] = []
        if case.is_scotus:
            dockets = (
                sorted(scotus_docket_tokens(item_docket_text(case.item)))
                or docket_numbers_in(" ".join(
                    block.text() for block in case.blocks[:16])))

        def look_up() -> tuple:
            if case.is_scotus:
                try:
                    found = oyez.lookup(
                        cites=[c for c in [case.cite, *case.header_cites]
                               if c],
                        name=case.name, year=case.year, dockets=dockets)
                    if found is not None and found.is_substantive:
                        lines = oyez_lines(found)
                        if lines:
                            return "Supreme Court · Oyez", lines
                except Exception as exc:
                    print(f"[details] oyez: {exc}")
            if client is not None and case.cite:
                try:
                    lines = courtlistener_lines(client, case.cite, case.name)
                    if lines:
                        return "Case details · CourtListener", lines
                except Exception as exc:
                    print(f"[details] courtlistener: {exc}")
            return self.TITLE, authorship_lines(case.parts) or [
                ("lbl", "No authorship details available for this case.")]

        return look_up


class RecentScotusView(LookedUpView):
    """The Supreme Court's latest opinions, from supremecourt.gov, each a link
    that *open_opinion* opens (see panel_lines.recent_lines)."""

    TITLE = "Recent Supreme Court Decisions"
    LOADING = "Loading recent decisions…"
    FAILED = "Could not load recent decisions"

    def __init__(self, panel: SidePanel, around: CaseWindow,
                 open_opinion: Callable) -> None:
        super().__init__(panel, around)
        self._open_opinion = open_opinion

    def prepare(self) -> Callable[[], tuple]:
        def look_up() -> tuple:
            import scotus_recent
            return self.TITLE, recent_lines(
                *scotus_recent.latest_opinions(), self._open_opinion)
        return look_up


class ScotusDocketView(LookedUpView):
    """The briefs in a Supreme Court case, from the Court's docket and
    SCOTUSblog's, where either has one: so that is looked for first, and
    *on_found* called when there is one to offer."""

    TITLE = "Supreme Court Docket"
    LOADING = "Loading docket briefs…"
    FAILED = "Could not load the docket"

    def __init__(self, panel: SidePanel, around: CaseWindow,
                 on_found: Callable[[], None]) -> None:
        super().__init__(panel, around)
        self._on_found = on_found
        #: The docket numbers looked for, and whether there is a page on any.
        self._asked: tuple = ()
        self.found = False

    def _dockets(self) -> tuple:
        case = self._around.case()
        return scotus_docket.case_dockets(
            item_docket_text(self._around.filing()), cites=case.every_cite(),
            name=case.name, year=case.year,
            front_matter=" ".join(block.text() for block in case.blocks[:16]))

    def look(self) -> None:
        """Look for the docket of a Supreme Court case, once for each set of
        numbers it is known by; again if a site did not answer."""
        if self.found or not self._around.case().is_scotus:
            return
        dockets = self._dockets()
        if not dockets or dockets == self._asked:
            return
        self._asked = dockets

        def run() -> None:
            try:
                pages = scotus_docket.find_docket_pages(
                    dockets, session=web_session.anon_session,
                    any_will_do=True)
            except Exception as exc:
                print(f"[panel] looking for the docket: {exc}")
                pages = scotus_docket.DocketPages(certain=False)
            self._around.post(self._looked_for, pages)

        threading.Thread(target=run, daemon=True).start()

    def _looked_for(self, pages) -> None:
        if pages:
            self.found = True
            self._on_found()
        elif not pages.certain:
            self._asked = ()

    def prepare(self) -> Callable[[], tuple]:
        name, dockets = self._around.case().name, self._dockets()

        def look_up() -> tuple:
            result = scotus_docket.fetch_case_docket(
                dockets, name=name, session=web_session.anon_session)
            numbers = ", ".join(f"No. {docket}" for docket in dockets)
            return f"{self.TITLE} · {numbers}", docket_lines(result)

        return look_up


class RelatedCasesView(LookedUpView):
    """The case's appellate family — the appeal that reviewed it, the
    decision below, later proceedings on remand — put together by case_lineage
    from CourtListener's docket, caption and citation signals.  ``open_case``
    opens one of them."""

    TITLE = "Related Cases"
    LOADING = "Finding related cases…"
    FAILED = "Related-case lookup failed"

    def __init__(self, panel: SidePanel, around: CaseWindow,
                 open_case: Callable) -> None:
        super().__init__(panel, around)
        self._open_case = open_case
        self._anew = False

    def prepare(self) -> Callable[[], tuple]:
        # Asked for by name, so without a token the app may say it needs one.
        app, case = self._around.app, self._around.case()
        client = app.get_client() if app is not None else None
        if client is None:
            return lambda: (self.TITLE, [
                ("lbl", "Related cases need a CourtListener API token.")])
        item = case.item
        kept = KeptSearches(self._anew)
        client = KeptCourtListener(client, kept)

        def look_up() -> tuple:
            import case_lineage
            lineage = case_lineage.find_related(
                client,
                cluster_id=item.get("cluster_id") or item.get("id"),
                case_name=(case.record_name()
                           or scholar_caption_name(case.blocks) or case.name),
                court_id=(str(item.get("court_id") or "").strip().lower()
                          or scholar_court_id(case.blocks)),
                citations=case.every_cite(),
                date_filed=case.record_date(),
                docket_number=str(item.get("docketNumber")
                                  or item.get("docket_number") or ""),
                opinion_text=case.text)
            lines, day = related_lines(lineage, self._open_case), kept.day()
            if day:
                lines += [("", ""), ("lbl", f"As it was on {day}."),
                          ("", "Look again", self._look_again)]
            return self.TITLE, lines

        return look_up

    def _look_again(self) -> None:
        """Ask CourtListener anew, whatever is kept."""
        self._anew, self._found = True, None
        self.show()


class RecapDocketView:
    """A lower federal court's docket in CourtListener's RECAP archive, which
    holds only the dockets someone has bought from PACER: so it is looked for
    first, and *on_found* called when there is one to offer."""

    def __init__(self, panel: SidePanel, around: CaseWindow,
                 on_found: Callable[[], None]) -> None:
        self._panel = panel
        self._around = around
        self._on_found = on_found
        self._looked = False
        self.found: Optional[dict] = None

    def look(self) -> None:
        """Look for the docket, the first time this can be done: not for the
        Supreme Court, whose docket view is its briefs, nor a state court,
        and not while there is no API token."""
        if self._looked:
            return
        case = self._around.case()
        if case.is_scotus:
            return
        item = self._around.filing()
        court = str(case.court_id or item.get("court_id") or ""
                    ).strip().lower()
        if court and (court == SCOTUS_COURT_ID
                      or not is_federal_court(court)):
            self._looked = True
            return
        client = self._around.client()
        if client is None:
            return
        self._looked = True
        dockets = docket_number_list(item.get("docketNumber")
                                     or item.get("docket_number") or "")

        def run() -> None:
            try:
                found = recap_docket_for_case(client, dockets, court,
                                              case.cite, case.name)
            except Exception as exc:
                print(f"[details] RECAP docket: {exc}")
                found = None
            if found:
                self._around.post(self._take, found)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, found: dict) -> None:
        self.found = found
        self._on_found()

    def show(self) -> None:
        number = self.found.get("docket_number") or ""
        self._panel.show(f"Docket · No. {number}" if number else "Docket",
                         recap_lines(self.found))
