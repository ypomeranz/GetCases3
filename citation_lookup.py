"""What an opinion's own pages leave open about its citation, looked up.

The opinion settles nearly everything (see case_facts).  A few facts it may
not print — a lower court's name, the year of an early volume, the year a
case dated by its term was decided, which name of an ejectment party the
courts use — are asked of Google Scholar, CourtListener and the Caselaw
Access Project, in the background.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

import case_law_files
import decision_year
import source_texts
import us_reports_cites
from bluebook_names import apply_caption_case_reference
from cite_forms import court_for_paren
from court_catalog import court_as_of
from court_hints import SCOTUS_COURT_ID


class Learned(NamedTuple):
    """The citation's parts as a lookup leaves them.  *court_id* is the id of
    a court it learned of, for a title cited to another reporter to derive
    the court from again, and *docket* and *decided* the case's number there
    and the day."""

    court: str
    year: str
    name: str
    court_id: str = ""
    docket: str = ""
    decided: str = ""


class CitationLookup:
    """What is left to ask about a citation with these *facts*.  An *edited*
    one is the reader's own wording: only a court or a year it lacks is
    looked up, for the names of windows and files."""

    def __init__(self, facts: dict, item: dict, header_cites: list[str],
                 edited: bool) -> None:
        self._facts = facts
        self._item = dict(item)
        self._cite = facts.get("cite", "")
        self._name = facts.get("name", "")
        self._cites = [self._cite, *header_cites,
                       *(item.get("citation") or [])]
        self._is_scotus = bool(facts.get("_is_scotus"))
        self.year = not facts.get("year")
        # SCOTUS takes no court parenthetical; known Supreme Court status is
        # therefore a complete court value.  For every other jurisdiction, a
        # nonempty abbreviation parsed from the opinion is sufficient, or the
        # court's id, where the citation needs no more said of it.
        self.court = not (self._is_scotus or facts.get("court")
                          or facts.get("court_id"))
        # An organization-like caption token whose capitals the opinion does
        # not settle: static.case.law may donate capitalization for the
        # identical word; it can never replace the opinion's caption.
        self._unresolved = () if edited else tuple(
            facts.get("_caption_case_unresolved") or ())
        # An ejectment party is the exception that does choose the name:
        # which of the caption's forms the citing opinions use — "Murray's
        # Lessee", "Den", "Den ex dem. Murray" — the adverse party staying as
        # the caption gives it (see case_name_usage).
        self._ejectment = None if edited else facts.get("_ejectment")
        # A year that may be the term's rather than the decision's (see
        # decision_year.term_year_uncertain).
        self._term_year = "" if edited or self.year else str(
            facts.get("_term_year") or "")

    def needed(self) -> bool:
        """Whether there is anything to ask."""
        return bool(self._cite and (
            self.year or self.court or self._unresolved
            or self._ejectment is not None or self._term_year))

    def asks_courtlistener(self) -> bool:
        return bool(self.year or self.court or self._ejectment is not None
                    or self._term_year)

    def run(self, client, fetcher, scholar_url: str = "",
            ) -> Optional[Learned]:
        """Ask — on a worker — with CourtListener's *client* and Google
        Scholar's *fetcher*, where there are any.  None if nothing about the
        citation changes."""
        reference_name = (case_law_files.case_law_name_for_cites(self._cites)
                          if self._unresolved else "")
        year, court_id = self._year_and_court(client, fetcher, scholar_url)
        facts = self._facts
        court, name = facts.get("court", ""), facts.get("name", "")
        if self.court and court_id:
            court = court_as_of(
                court_for_paren(self._cite, court_id.strip().lower(), court),
                year or facts.get("year", ""), self._item)
        if self._ejectment is not None and client is not None:
            form = us_reports_cites.ejectment_usage_form(
                client, self._cite, self._item, self._ejectment, self._name)
            if form:
                name = self._ejectment.names.get(form, name)
        if reference_name:
            name = apply_caption_case_reference(
                name, reference_name, self._unresolved)
        learned = Learned(court, year or facts.get("year", ""), name)
        if self.court and court_id:
            learned = learned._replace(
                court_id=court_id,
                docket=str(self._item.get("docketNumber")
                           or self._item.get("docket_number") or ""),
                decided=str(self._item.get("dateFiled") or ""))
        elif learned[:3] == (facts.get("court", ""), facts.get("year", ""),
                           facts.get("name", "")):
            return None
        return learned

    def _year_and_court(self, client, fetcher,
                        scholar_url: str) -> tuple[str, str]:
        """The year, and the court's id, as far as they are asked for.

        The year the page doesn't print ("71 U.S. 2 (____)"): Google
        Scholar's results give it first, the byline of the very result the
        text came from; then CourtListener's cluster (asked once, for the
        court as well); then the Caselaw Access Project."""
        year = (source_texts.scholar_decision_year(
            fetcher, self._cites, self._name, scholar_url)
            if self.year else "")
        court_id = cl_year = ""
        if client is not None and (self.court or (self.year and not year)
                                   or self._term_year):
            try:
                court_id, cl_year = source_texts.cl_court_and_year(
                    client, self._cite, self._item, name=self._name,
                    exact_year=bool(self._term_year))
            except Exception as exc:
                print(f"[bb-enrich] CourtListener lookup failed: {exc}")
        if self.year:
            year = (year or cl_year
                    or source_texts.case_law_decision_year(self._cites))
        elif self._term_year:
            year = self._year_decided(client, cl_year)
        return year, court_id

    def _year_decided(self, client, cl_year: str) -> str:
        """The year the case was decided, where the page's may be its term's:
        first as the deciding court's own later opinions cite it, then
        CourtListener's date, then the Caselaw Access Project's (to the day
        only: its month-only dates are the term's).  Each only if it is the
        page's year or the next."""
        found, counts = "", {}
        if client is not None:
            own_court = (SCOTUS_COURT_ID if self._is_scotus
                         else str(self._facts.get("court_id") or ""))
            found, counts = us_reports_cites.citing_decision_year(
                client, self._cite, self._item, self._name, self._term_year,
                own_court)
        source = "citing" if found else ""
        if not found and decision_year.plausible_year(
                self._term_year, cl_year):
            found, source = cl_year, "courtlistener"
        if not found:
            cap_year = source_texts.case_law_decision_year(
                self._cites, full_date=True)
            if decision_year.plausible_year(self._term_year, cap_year):
                found, source = cap_year, "caselaw"
        if found:
            print(f"[decision-year] {self._cite}: {self._term_year} -> "
                  f"{found} ({source})")
            decision_year.remember_year(
                self._cite, found, source, counts=counts)
        return found
