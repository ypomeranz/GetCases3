"""What each citation in an opinion opens, read in the order they come.

A link's action is a ``(kind, value)`` pair: ``("cite", "410 U.S. 113@152")``
for a case, its pin after the "@"; ``("usc", …)``, ``("rule", …)`` and so on
for the rest; and ``("url", …)`` for a case Google Scholar links itself (see
:func:`url_action`).

An opinion's citations are ordinarily read all at once (see text_links).
:class:`CitationReader` reads them a stretch of text at a time, for text that
reading did not reach."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

import constitution
import ecfr
import eng_rep
import fed_cas
import fed_rules
import federal_register
import legislative_history
import old_books
import sec_decisions
import state_statutes
import statutes_at_large
import us_code
from case_records import caption_in_link
from citations import (
    EARLY_FED_CITE_RE,
    ID_CITE_RE,
    NOMINATIVE_CITE_RE,
    NOMINATIVE_PARALLEL_RE,
    SHORT_CITE_RE,
    TEXT_CITE_RE,
    US_NOMINATIVE_PARALLEL_RE,
    case_match_text,
    early_fed_cite_text,
    join_note_pin,
    note_pin_after_page,
    pin_after,
    reporter_key,
)
from cite_forms import FED_APPX_RE, link_cite
from text_links import id_pin_in_range, recap_citation_ranges

Action = tuple[str, str]

#: The page an "Id." left at the end of a stretch takes from the next one:
#: Google Scholar italicizes "Id." alone, parting it from its "at 152".
_PIN_OF_ID_RE = re.compile(r"\s*,?\s*at\s+(\d{1,5})\b")


def cite_action(cite: str, pin: str = "") -> Action:
    """The action that opens the case at *cite*, at *pin*."""
    return ("cite", f"{cite}@{pin}" if pin else cite)


def url_action(url: str, *, pin: str = "", cite: str = "",
               name: str = "") -> Action:
    """The action that opens the case on Google Scholar's page *url*, with
    what its link says of it: a page that does not come still leaves the case
    to be found elsewhere, and the pin says where to open it."""
    said = (("pin", pin), ("cite", cite), ("name", name))
    return ("url", "\t".join(
        [url] + [f"{what}={value}" for what, value in said if value]))


def read_url_action(value: str) -> tuple[str, dict[str, str]]:
    """The page and what is said of the case in a :func:`url_action`."""
    url, *said = value.split("\t")
    return url, dict(part.split("=", 1) for part in said if "=" in part)


class Reading(NamedTuple):
    """The citations in a stretch of text."""

    #: ``(start, end, action)`` for each, in order.
    links: list[tuple[int, int, Action]]
    #: The first of them is the page of the "Id." the last stretch ended on,
    #: which is part of the same link.
    joined: bool = False
    #: Where this stretch ends on an "Id." whose page may open the next one.
    bare_id: Optional[tuple[int, int]] = None


class _Found(NamedTuple):
    """A citation as its pattern finds it."""

    start: int
    end: int
    kind: str
    #: What it opens; for "const" and "id", which depend on what was cited
    #: before, the match itself.
    what: object


class CitationReader:
    """Reads an opinion's citations, remembering what it cited last: an "Id."
    means that, and a provision of the Constitution is linked only the first
    time.

    *short_cites* is the opinion's index of its cases by volume and reporter,
    for "410 U.S. at 152", and *recap_specs* its unpublished decisions by
    WL or LEXIS number (see text_links.text_indexes)."""

    def __init__(self, short_cites: dict, recap_specs: dict) -> None:
        self._short_cites = short_cites
        self._recap_specs = recap_specs
        self._last: Optional[Action] = None
        self._bare_id = ""      # the case an "Id." awaiting its page means
        self._constitution: set[str] = set()    # the provisions linked

    def cited(self, action: Action) -> None:
        """Whatever follows, *action*'s authority is the one last cited: the
        case, that is, and not the page of it pinned."""
        kind, value = action
        self._last = (kind, value.split("@", 1)[0]) if kind == "cite" else (
            action)

    # -- Google Scholar's own links -------------------------------------------

    def scholar_link(self, text: str, href: str) -> Action:
        """What to open for Google Scholar's link to *href*, whose whole text
        — the case's name through its citation, however many pieces it is
        set in — is *text*."""
        cite, pin = link_cite(text, self._short_cites)
        if cite:
            self.cited(("cite", cite))
        # The Federal Appendix: Scholar often links the wrong page, and
        # static.case.law has the scan.
        if cite and FED_APPX_RE.search(cite):
            return cite_action(cite, pin)
        # An English case we hold: Scholar's copy is usually missing or poor.
        # Only on a match in our index, so that no American citation that
        # looks like a nominate reporter's is claimed.
        for _start, _end, spec in eng_rep.iter_cites(
                re.sub(r"<[^>]+>", "", text)):
            if eng_rep.resolve(spec):
                self.cited(("engrep", spec))
                return ("engrep", spec)
        # CourtListener's link in its copy of an opinion: a citation we can
        # read is followed as any other is, by way of its scan.
        if cite and "courtlistener.com/opinion/" in href:
            return cite_action(cite, pin)
        return url_action(href, pin=pin, cite=cite,
                          name=caption_in_link(text))

    # -- plain text -----------------------------------------------------------

    def read(self, text: str) -> Reading:
        """The citations in *text*, which comes next in the opinion."""
        links: list[tuple[int, int, Action]] = []
        ahead = self._page_of_id(text)
        if ahead is not None:
            links.append(ahead)
        joined = ahead is not None
        pos = begun = ahead[1] if ahead is not None else 0
        bare_id = None
        for found in self._find(text[begun:]):
            start, end = begun + found.start, begun + found.end
            if start < pos:
                continue        # overlaps the one before: that one wins
            pos, bare_id = end, None
            action = self._action(found)
            if action is not None:
                links.append((start, end, action))
                if found.kind != "id":
                    self.cited(action)
            elif (found.kind == "id" and found.what.group(1) is None
                    and self._last and self._last[0] == "cite"):
                bare_id = (start, end)
        if bare_id and re.search(r"[A-Za-z0-9]", text[pos:]):
            bare_id = None      # more words came: its page is not coming
        self._bare_id = self._last[1] if bare_id else ""
        return Reading(links, joined, bare_id)

    def _page_of_id(self, text: str) -> Optional[tuple[int, int, Action]]:
        """The link *text* opens with, if that is the page of an "Id." the
        stretch before it ended on: a page of that case's reporter, and not
        of the trial record (see id_pin_in_range)."""
        case, self._bare_id = self._bare_id, ""
        m = _PIN_OF_ID_RE.match(text) if case else None
        if not m or not id_pin_in_range(case, m.group(1)):
            return None
        notes, notes_end = note_pin_after_page(text, m.end())
        return (0, notes_end if notes else m.end(),
                cite_action(case, join_note_pin(m.group(1), notes)))

    def _action(self, found: _Found) -> Optional[Action]:
        """What *found* opens, given what was cited before it, or None to
        leave it unlinked."""
        if found.kind == "id":
            return self._id_action(found.what)
        if found.kind != "const":
            return found.what
        # Only a citation is linked ("U.S. Const. amend. I", "Article I,
        # Section 8"), never a mention in prose, "Article III standing".
        if not constitution.is_citation(found.what.group(0)):
            return None
        spec = constitution.cite_spec(found.what)
        if spec in self._constitution:
            self.cited(("const", spec))     # what an "Id." after it means
            return None
        self._constitution.add(spec)
        return ("const", spec)

    def _id_action(self, m: re.Match) -> Optional[Action]:
        """What "Id., at 152" opens: that page of the authority last cited,
        if it can have such a page — "Id., at 45" may be the trial
        record's.  "Id." alone is not linked."""
        page = m.group(1)
        if page is None or not self._last:
            return None
        kind, value = self._last
        if kind == "cite":
            if not id_pin_in_range(value, page):
                return None
            notes, _end = note_pin_after_page(m.string, m.end())
            return cite_action(value, join_note_pin(page, notes))
        if kind == "leghist":
            return (kind, legislative_history.with_page(value, page))
        if kind == "sec":
            return ((kind, sec_decisions.with_page(value, page))
                    if sec_decisions.pin_in_range(value, page) else None)
        if kind == "book":
            spec = old_books.with_page(value, page)
            return (kind, spec) if spec else None
        return self._last       # a statute or a rule: opened again

    def _find(self, text: str) -> list[_Found]:
        """Every citation the patterns find in *text*, by where it begins,
        the longest first; one another begins inside is not yet dropped."""
        # Legislative history, the SEC's reports and the old books ("2 How.
        # St. Tr. 1", "4 Bl. Com. 150") come before the cases,
        # whose pattern would read "116 Cong. Rec. 36481" as a reporter's:
        # of two as long, the first listed is kept.
        found = [_Found(start, end, "leghist", ("leghist", spec))
                 for start, end, spec in legislative_history.iter_cites(text)]
        found += [_Found(start, end, "sec", ("sec", spec))
                  for start, end, spec in sec_decisions.iter_cites(text)]
        found += [_Found(start, end, "book", ("book", spec))
                  for start, end, spec in old_books.iter_cites(text)]
        found += self._find_cases(text)
        for kind, pattern, spec_of in (
                ("usc", us_code.USC_CITE_RE, us_code.cite_spec),
                ("cfr", ecfr.CFR_CITE_RE, ecfr.cite_spec),
                ("rule", fed_rules.RULE_CITE_RE, fed_rules.cite_spec)):
            found += [_Found(m.start(), m.end(), kind, (kind, spec_of(m)))
                      for m in pattern.finditer(text)]
        found += [_Found(m.start(), m.end(), "const", m)
                  for m in constitution.CONST_CITE_RE.finditer(text)]
        found += self._find_short_cites(text)
        found += [_Found(m.start(), m.end(), "id", m)
                  for m in ID_CITE_RE.finditer(text)]
        found += [_Found(c.start, c.end, "statestat",
                         state_statutes.action_for(c))
                  for c in state_statutes.iter_cites(text)]
        for kind, pattern, url_for in (
                ("statpdf", statutes_at_large.STAT_CITE_RE,
                 statutes_at_large.url_for),
                ("frpdf", federal_register.FR_CITE_RE,
                 federal_register.url_for)):
            found += [_Found(m.start(), m.end(), kind, (kind, url_for(m)))
                      for m in pattern.finditer(text) if url_for(m)]
        found += [_Found(start, end, "engrep", ("engrep", spec))
                  for start, end, spec in eng_rep.iter_cites(text)]
        # "The Chusan, Id. 2,717", which begins where a bare "Id." does and
        # runs longer.
        found += [_Found(start, end, "fedcas", ("fedcas", spec))
                  for start, end, spec in fed_cas.iter_cites(text)]
        found.sort(key=lambda f: (f.start, -f.end))
        return found

    def _find_cases(self, text: str) -> list[_Found]:
        """The cases cited in full in *text*, each with its pin."""
        cases = [(m.start(), m.end(), _case_cite(m))
                 for m in TEXT_CITE_RE.finditer(text)]
        unpublished = [_Found(start, end, "recap", action)
                       for start, end, action
                       in recap_citation_ranges(text, self._recap_specs)]
        taken = [found[:2] for found in unpublished + cases]
        # The forms the pattern above does not know, as the lookups do know
        # them: early Supreme Court cites, with or without the U.S. volume
        # ("4 Wheat. [17 U. S.] 438"), and the early lower courts'.
        for pattern, cite_of in (
                (NOMINATIVE_PARALLEL_RE, case_match_text),
                (US_NOMINATIVE_PARALLEL_RE, case_match_text),
                (NOMINATIVE_CITE_RE, case_match_text),
                (EARLY_FED_CITE_RE, early_fed_cite_text)):
            for m in pattern.finditer(text):
                if not any(m.start() < end and start < m.end()
                           for start, end in taken):
                    taken.append(m.span())
                    cases.append((*m.span(), cite_of(m)))
        return unpublished + [
            _Found(start, end, "cite",
                   cite_action(cite, pin_after(text, end)[0]))
            for start, end, cite in cases]

    def _find_short_cites(self, text: str) -> list[_Found]:
        """The short forms in *text*, "410 U.S. at 152", of cases the opinion
        cites in full: the last to begin at or before the page."""
        found = []
        for m in SHORT_CITE_RE.finditer(text):
            volume, reporter, page = m.group(1), m.group(2), int(m.group(3))
            begin = self._short_cites.get((volume, reporter_key(reporter)))
            if not begin:
                continue
            first = max((p for p in begin if p <= page), default=begin[0])
            reporter = re.sub(r"\s+", " ", reporter).strip()
            cite = f"{volume} {reporter.replace('U. S.', 'U.S.')} {first}"
            notes, _end = note_pin_after_page(text, m.end())
            pin = join_note_pin(str(page), notes) if (
                page != first or notes) else ""
            found.append(_Found(m.start(), m.end(), "cite",
                                cite_action(cite, pin)))
        return found


def _case_cite(m: re.Match) -> str:
    """A case's citation as matched, spaced and spelled for a search."""
    cite = re.sub(r"\s+", " ", m.group(0)).replace("U. S.", "U.S.")
    return cite.replace("’", "'")
