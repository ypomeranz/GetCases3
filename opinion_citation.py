"""The citation of the opinion a window shows, as it is found out.

It is read off the copy the window opened on (see case_facts), follows the
copy on screen when another takes its place, takes in what is looked up since
(see citation_lookup), and gives way to the reader's own edit of it.  How it
is worded is case_citation's.
"""

from __future__ import annotations

import re
from typing import Optional

import fed_cas
from case_citation import with_citation_facts
from app_settings import load_config, save_config
from case_facts import (
    cite_key,
    first_star_page,
    numbered_by_its_court,
    pages_past,
    read_facts,
)
from citation_lookup import CitationLookup, Learned
from citation_overrides import (
    citation_identity_keys,
    clean_base_citation,
    find_override,
    update_overrides,
)
from cite_forms import (
    FED_CAS_CITE_RE,
    NONSTANDARD_CITE_RE,
    TITLE_CITE_RANK,
    bluebook_reporter_spelling,
    cluster_citations_to_strings,
    court_for_paren,
    is_paginable_cite,
    nominative_display_component_keys,
    respace_reporter_in_cite,
)
from court_catalog import court_as_of

#: The facts that go with the reporter a case is cited to.
_REPORTER_FACTS = ("cite", "display_cite", "omit_parenthetical", "pin_kind",
                   "fedcas_no", "docket_cite", "docket_paren")


class OpinionCitation:
    """The citation of the opinion opened as *blocks*, from *url*, with *item*
    its record.

    ``facts`` are the parts it is worded from, ``header_cites`` every parallel
    cite a copy shown so far prints, and ``edited`` the reader's own wording
    of it, or ""."""

    def __init__(self, blocks: list, item: dict, url: str = "") -> None:
        self._item = item
        self._url = url
        self.facts = read_facts(blocks, item)
        self.header_cites: list[str] = self.facts["_header_cites"]
        # The copy it was last read from: the one the window opened on, until
        # another took its place.
        self._read_from = blocks
        # Each other copy's reading of the reporter its pages follow, kept
        # with the copy it was read from.
        self._readings: list[tuple[list, Optional[dict]]] = []
        # What an edit of it is saved under.
        self.keys: list[str] = []
        self.edited = ""
        self._find_edit()

    @property
    def is_scotus(self) -> bool:
        """Whether it is a Supreme Court case."""
        return bool(self.facts.get("_is_scotus"))

    @property
    def cite(self) -> str:
        """The reporter cite whose pages the text gives."""
        return self.facts.get("cite", "")

    def as_item(self) -> dict:
        """The case as a search result would describe it, by all that is known
        of it now."""
        item = with_citation_facts(self._item, self.facts)
        item["caseName"] = (item.get("caseName") or item.get("case_name")
                            or self.facts.get("name", ""))
        item["citation"] = list(dict.fromkeys(filter(None, (
            self.cite, *self.header_cites,
            *(self._item.get("citation") or [])))))
        if self.is_scotus:
            item["court_id"] = "scotus"
        return item

    # -- the reader's edit --------------------------------------------------

    def _find_edit(self) -> None:
        """Take up an edit saved for the case under any cite it is known by
        now."""
        for key in citation_identity_keys(
                self._item, self.cite, self.header_cites, self._url):
            if key not in self.keys:
                self.keys.append(key)
        if not self.edited:
            self.edited = find_override(
                load_config().get("citation_overrides", {}), self.keys)

    def edit(self, value: str) -> str:
        """Keep the reader's own wording of the citation, for good; with
        none, go back to the automatic one.  Answers what was kept."""
        self.edited = clean_base_citation(value)
        data = load_config()
        data["citation_overrides"] = update_overrides(
            data.get("citation_overrides", {}), self.keys, self.edited)
        save_config(data)
        return self.edited

    # -- its wording --------------------------------------------------------

    def automatic(self) -> str:
        """The citation the app works out, without a pinpoint or final
        period."""
        facts = self.facts
        name = facts.get("name", "")
        cite = facts.get("display_cite") or self.cite
        court, year = facts.get("court", ""), facts.get("year", "")
        if not cite and facts.get("docket_cite"):
            # Not reported yet: docket number and exact date (rule 10.8.1(b)).
            cite, court, year = (
                facts["docket_cite"], facts["docket_paren"], "")
        value = f"{name}, {cite}" if name and cite else (name or cite)
        date = self._date(court, year)
        if value and date:
            value += f" ({date})"
        if facts.get("fedcas_no") and FED_CAS_CITE_RE.search(cite or ""):
            value += f" (No. {fed_cas.bluebook_number(facts['fedcas_no'])})"
        return value

    def _date(self, court: str, year: str) -> str:
        """What the date parenthetical says, if there is to be one."""
        if self.facts.get("omit_parenthetical"):
            return ""
        return " ".join(p for p in (court, year) if p)

    def title(self) -> str:
        """The citation for a window's title: the name, then every parallel
        *printed* reporter cite — the chosen one first, then the copies' own
        and the record's — then the court and year: "Roe v. Wade, 410 U.S.
        113, 93 S. Ct. 705, 35 L. Ed. 2d 147 (1973)".  Lexis/Westlaw and
        neutral (year-volume) cites are dropped.  One not reported yet has its
        docket number."""
        if self.edited:
            return self.edited
        cites = self._title_cites()
        if not cites:
            return self.automatic()
        title = ", ".join(p for p in (self.facts.get("name", ""), *cites) if p)
        date = self._date(self.facts.get("court", ""),
                          self.facts.get("year", ""))
        return f"{title} ({date})" if title and date else title

    def _title_cites(self) -> list[str]:
        shown = self.facts.get("display_cite") or self.cite
        court_id = str(self.facts.get("court_id")
                       or self._item.get("court_id") or "")
        parts_of_shown = nominative_display_component_keys(shown)
        cites: list[str] = []
        seen: set[str] = set()
        for n, cite in enumerate((shown, *self.header_cites,
                                  *(self._item.get("citation") or []))):
            cite = re.sub(r"\s+", " ",
                          re.sub(r"<[^>]+>", "", str(cite))).strip()
            if (not cite or (n and not is_paginable_cite(cite))
                    or NONSTANDARD_CITE_RE.search(cite)):
                continue
            # Re-space standard reporters ("S.Ct." -> "S. Ct."), but leave a
            # reporter with a parenthetical qualifier ("Media L. Rep. (BNA)")
            # alone — re-spacing would drop the parentheses.
            # And one of several reports at once is spaced already.
            if "(" not in cite and ", " not in cite:
                cite = bluebook_reporter_spelling(
                    respace_reporter_in_cite(cite), court_id)
            key = cite_key(cite)
            if n and (key in cite_key(shown)
                      or re.sub(r"[^a-z0-9]", "", cite.lower())
                      in parts_of_shown):
                continue
            if key not in seen:
                seen.add(key)
                cites.append(cite)
        # The chosen reporter stays first; the parallels go Bluebook-style
        # (major national reporters first), ties in the order seen.
        return cites[:1] + sorted(cites[1:], key=lambda c: next(
            (i for i, p in enumerate(TITLE_CITE_RANK) if p.search(f" {c} ")),
            len(TITLE_CITE_RANK)))

    # -- the copy on screen -------------------------------------------------

    def _reading(self, blocks: list) -> Optional[dict]:
        """The facts as *blocks* — a copy of the opinion other than the one
        the citation was read from — give them, where the copy has star pages
        and they follow one of the case's reporters.  None otherwise: a copy
        without pages of its own says nothing about which reporter to cite.
        Read once for each copy — and a copy the citation was read from before
        another took its place keeps that citation (see :meth:`follow`), pages
        or none."""
        for held, reading in self._readings:
            if held is blocks:
                return reading
        first_star = first_star_page(blocks)
        if first_star is None:
            return None
        reading = read_facts(blocks, self._item)
        # Without a cite the stars fall just past, the reading fell back on
        # the header's or the case's first cite — a guess, not the pages.
        if pages_past(reading["cite"], first_star) is None:
            reading = None
        self._readings.append((blocks, reading))
        return reading

    def native_cite(self, blocks: Optional[list]) -> str:
        """The reporter cite whose pages the copy in *blocks* gives, which its
        alignment with a scan is built against (see opinion_location): two
        copies of one case can follow two reporters — Google Scholar's the
        Atlantic Reporter, CourtListener's the New Jersey Reports.  The
        citation's own for the copy it was read from, and for one whose pages
        say no other."""
        if not blocks or blocks is self._read_from:
            return self.cite
        reading = self._reading(blocks)
        return reading["cite"] if reading else self.cite

    def follow(self, blocks: Optional[list], url: str = "") -> bool:
        """Cite the case to the reporter whose pages the copy on screen, from
        Google Scholar's *url* if it has one, gives, and say whether that
        changed the citation.

        Another source's copy can take the place of the one the window opened
        on — Google Scholar's, come after CourtListener's or static.case.law's
        went up (the reload button, the Scholar switch), or the other way back
        — and its star pages may follow another reporter: Scholar's the
        Atlantic Reporter's where CourtListener's followed the New Jersey
        Reports.  A pin read off those pages belongs to that reporter, so the
        window's title and the citation copied with a passage go over to it,
        with what goes with a reporter: the court the date parenthetical names
        (rule 10.4), paragraph pins, a Federal Cases number.  What was worked
        out about the case itself stays — its name, its year, the court looked
        up since — and so does a citation the reader edited, which is their
        word on how the case is cited.  A copy without star pages leaves the
        citation as it is."""
        if not blocks or blocks is self._read_from:
            return False
        reading = self._reading(blocks)
        if reading is None:
            return False
        # The copy going off screen keeps the citation it was read for: shown
        # again, it is cited as it was — even one that had no pages to say.
        outgoing = self._read_from
        if outgoing and not any(held is outgoing
                                for held, _reading in self._readings):
            self._readings.append((outgoing, dict(
                self.facts, _header_cites=list(self.header_cites))))
        self._read_from = blocks
        # Every parallel cite either copy prints, for the title's parallels,
        # the PDF lookups, and the keys an edited citation is saved under.
        seen = {cite_key(c) for c in self.header_cites}
        self.header_cites = self.header_cites + [
            c for c in reading["_header_cites"] if cite_key(c) not in seen]
        if (reading["cite"], reading["display_cite"]) == (
                self.cite, self.facts.get("display_cite", "")):
            return False
        self._cite_as(reading)
        self._url = url or self._url
        self._find_edit()
        print(f"[bb] cited to {self.cite}, whose pages the text on screen "
              f"gives")
        return True

    def _cite_as(self, reading: dict) -> None:
        """Take over the reporter of another copy's *reading*, and what goes
        with it.  The facts change in place: a lookup still running for the
        citation lands on them all the same."""
        facts = self.facts
        for key in _REPORTER_FACTS:
            facts[key] = reading.get(key, "")
        court_id = str(reading.get("court_id") or facts.get("court_id") or "")
        if court_id:
            facts["court"] = court_as_of(court_for_paren(
                facts["display_cite"] or facts["cite"], court_id,
                str(self._item.get("court") or court_id).strip()),
                facts.get("year") or reading.get("year", ""), self._item)
            facts["court_id"] = court_id
        elif reading.get("court"):
            facts["court"] = reading["court"]
        if not facts.get("year") and reading.get("year"):
            facts["year"] = reading["year"]
            facts["_term_year"] = reading.get("_term_year", "")
        self._cite_by_own_number()

    def _cite_by_own_number(self) -> None:
        """Cite the case by the number its court gave it, if it did, now that
        the court is known."""
        facts = self.facts
        facts.update(numbered_by_its_court(
            self._item, self._read_from, str(facts.get("court_id") or ""),
            [*self.header_cites, *cluster_citations_to_strings(
                self._item.get("citation"))],
            str(facts.get("year") or ""), str(facts.get("court") or "")))

    # -- what is looked up --------------------------------------------------

    def lookup(self) -> CitationLookup:
        """What is left to ask about it."""
        return CitationLookup(self.facts, self._item, self.header_cites,
                              edited=bool(self.edited))

    def learn(self, learned: Learned) -> None:
        """Take in what a lookup found."""
        facts = self.facts
        court = learned.court
        if learned.court_id:
            court_id = learned.court_id.strip().lower()
            # Abbreviated for the reporter cited now, which is not the one
            # asked about if the text on screen changed source meanwhile:
            # "(N.C. 1935)" after 177 S.E. 796, where 207 N.C. 545 needed
            # none.
            court = court_as_of(court_for_paren(self.cite, court_id, court),
                                learned.year, self._item)
            facts["court_id"] = court_id
        facts["court"] = court
        facts["year"] = learned.year
        self._item = {**self._item, **{
            key: said for key, said in (("docketNumber", learned.docket),
                                        ("dateFiled", learned.decided))
            if said and not self._item.get(key)}}
        self._cite_by_own_number()
        # A user edit always wins, including over a lookup that began before
        # the edit dialog was saved.
        if learned.name and not self.edited:
            facts["name"] = learned.name
