"""What an opinion's own pages say about how the case is cited.

:func:`read_facts` reads one copy of an opinion into the facts a citation is
worded from (see case_citation): the caption's name, the reporter whose pages
the copy's star pages follow, the court and the year.  A search result's or
CourtListener's record of the case fills in what the pages leave out.
"""

from __future__ import annotations

import re
from typing import Iterable, NamedTuple, Optional

import app_settings
import case_name_usage
import decision_year
import docket_numbered
import fed_cas
import name_corrections
import neutral_cites
import scotus_index
from bluebook_names import (
    case_and_matter,
    EjectmentNames,
    abbreviate_case_name,
    caption_case_reference_tokens,
    ejectment_case_names,
    group_case_name,
    normal_case_caption,
    refine_caption_case,
    settled_case_name,
    settled_year,
    simplify_historical_entity_caption,
)
from case_matching import name_tokens, party_overlap, state_court_cite
from citations import TEXT_CITE_RE
from cite_forms import (
    CITE_PARSE_RE,
    NOISE_CITE_RE,
    REGIONAL_REPORTER_RE,
    bluebook_reporter_spelling,
    cluster_citations_to_strings,
    court_for_paren,
    decision_date,
    decision_date_paren,
    docket_cite,
    is_unpaged_cite,
    is_paginable_cite,
    nominative_display_cite,
    public_domain_cite,
    pick_citation,
    respace_reporter_in_cite,
)
from court_catalog import court_as_of, state_of_court
from court_hints import scholar_court_id, scholar_trial_court
from google_scholar import Block, Span
from opinion_db import decision_year_from_blocks
from scholar_caption import (
    matter_name,
    scholar_body_text,
    scholar_caption_name,
    slip_matter,
    with_matter,
)

# The CourtListener metadata header can put all parallels on one centered
# comma-separated line.  Scan each field rather than recognizing only its
# first citation.
_HEADER_CITE_SCAN_RE = re.compile(
    r"(?<!\w)(\d{1,4})\s+([A-Z][A-Za-z0-9.'’ ]{0,24}?)\s+(\d{1,5})"
    r"(?=\s*(?:[,;(]|$))"
)
_TERM_LINE_RE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+Term,?\s+"
    r"(1[6-9]\d{2}|20\d{2})\b", re.IGNORECASE)
#: How far into a case its star pages can begin: a volume's worth of pages.
_PAGES_PAST_CITE = 400


def cite_key(cite: str) -> str:
    """*cite* as it is compared with others, however it is spaced."""
    return re.sub(r"\s+", "", cite).lower()


def _add_new(cites: list[str], more: Iterable[str]) -> list[str]:
    """*cites*, and those of *more* it does not have yet."""
    out = list(cites)
    seen = {cite_key(c) for c in out}
    for cite in more:
        if cite_key(cite) not in seen:
            seen.add(cite_key(cite))
            out.append(cite)
    return out


def first_star_page(blocks: list) -> Optional[int]:
    """The first page a copy of an opinion marks in its text."""
    for block in blocks:
        for span in getattr(block, "spans", None) or ():
            if span.pagenum:
                m = re.search(r"\d+", span.text)
                if m:
                    return int(m.group(0))
    return None


def pages_past(cite: str, first_star: int) -> Optional[int]:
    """How far past *cite*'s first page a copy's *first_star* page is, where
    its pages can be that report's: a case's first star falls just past its
    first page.  None where they cannot."""
    m = CITE_PARSE_RE.match(cite or "")
    past = first_star - int(m.group(3)) if m else -1
    return past if 0 <= past <= _PAGES_PAST_CITE else None


def _us_spelled(text: str) -> str:
    """*text* with the U.S. Reports as the app writes them: "410 US 113"."""
    text = re.sub(r"\bU\.\s+S\.", "U.S.", text)
    return re.sub(r"\b(\d{1,4})\s+US\s+(\d{1,5})\b", r"\1 U.S. \2", text)


def _front_lines(blocks: list) -> list[str]:
    """The centered lines and headings an opinion opens with."""
    return [b.text() for b in blocks[:16] if b.kind in ("center", "heading")]


def _printed_cites(blocks: list) -> list[str]:
    """Every parallel reporter cite printed above the case name — Scholar
    often lists two or three (U.S., S. Ct., L. Ed.), each on its own line."""
    found = []
    for line in _front_lines(blocks):
        line = _us_spelled(re.sub(r"\s+", " ", line).strip())
        for m in _HEADER_CITE_SCAN_RE.finditer(line):
            found.append(
                f"{m.group(1)} {m.group(2).strip(' ,')} {m.group(3)}")
    return _add_new([], found)


def heading_cite(blocks: list) -> str:
    """The first citation a copy of an opinion is headed by, or ""."""
    return next(iter(_printed_cites(blocks)), "")


def _reporter_cite(blocks: list, printed: list[str], recorded: list,
                   first_star: Optional[int]) -> str:
    """The cite to give the case: the reporter its star pages follow, or
    without them a recognized national or regional reporter, the Bluebook
    default for state cases."""
    printed = [c for c in printed if is_paginable_cite(c)]
    if first_star is not None:
        # The star pagination may follow a reporter that isn't printed in the
        # opinion's own header — CourtListener's combined opinions carry no
        # parallel-cite header at all.  So the record's cites count too;
        # otherwise the pin cite is computed against the wrong reporter (e.g.
        # an A.3d first page when the stars are really N.J. Reports pages).
        spaced = (re.sub(r"\s+", " ", str(c)).strip() for c in recorded)
        cites = _add_new(printed, (c for c in spaced if is_paginable_cite(c)
                                   and CITE_PARSE_RE.match(c)))
        # Parallel cites can tie exactly — an early SCOTUS case prints "5
        # U.S. 299" and "1 Cranch 299", the same page in both — so break ties
        # toward the recognized national reporter ("5 U.S. 299"): it's the
        # Bluebook form, and the nominative form is ambiguous downstream
        # (CourtListener resolves "1 Cranch 299" to two different cases).
        # Of a state's own reports and the regional one, the pages are the
        # first's, unless the copy is headed by the second.
        heads = cite_key(printed[0]) if printed else ""
        fits = [(pages_past(c, first_star),
                 bool(REGIONAL_REPORTER_RE.match(c)) and cite_key(c) != heads,
                 0 if TEXT_CITE_RE.fullmatch(c) else 1, c)
                for c in cites if pages_past(c, first_star) is not None]
        if fits:
            return min(fits)[-1]
    if printed:
        return next((c for c in printed if TEXT_CITE_RE.fullmatch(c)),
                    printed[0])
    m = TEXT_CITE_RE.search(_us_spelled("  ".join(_front_lines(blocks))))
    if m:
        return re.sub(r"\s+", " ", m.group(0))
    return pick_citation(recorded)


def _first_name(blocks: list) -> str:
    """A name to fall back on: what the first line says before a cite."""
    first = blocks[0].text().strip()
    return re.split(r",\s*\d{1,4}\s", first)[0].strip().rstrip(",")[:120]


def _term_line_year(blocks: list) -> str:
    """The year of the term an opinion is headed by.

    The earliest U.S. Reports volumes print no year in the citation line
    (Scholar renders "2 U.S. 409 (____)"); a centered term line ("February
    Term, 1803.") carries the decision year.  Only front-matter blocks are
    trusted: the reporter's statement of the case narrates earlier terms ("AT
    the December term 1801, William Marbury … moved" — Marbury was decided in
    1803), so a prose scan would print the wrong year, which is worse than
    printing none."""
    for line in _front_lines(blocks):
        m = _TERM_LINE_RE.search(line)
        if m:
            return m.group(1)
    return ""


class _Year(NamedTuple):
    year: str
    #: The year again where it may be its term's rather than the decision's,
    #: to be looked up; "" when there is no doubt.
    term: str = ""


def _decided(blocks: list, item: dict, cites: tuple,
             is_scotus: bool, name: str = "") -> _Year:
    """The year the case, called *name*, was decided.

    A search result can carry a rehearing's date, or an amendment's, as the
    decision's — CourtListener occasionally supplies the rehearing-denial
    date as ``date_filed``.  The year the opinion's own front matter states,
    after its citation ("323 U.S. 214 (1944)") or by its decision date,
    therefore controls; a Supreme Court opinion's, even one the front matter
    only suggests.  Never a later event's the header also records ("Judgment
    Affirmed April 17, 1978.", "Rehearing Denied January 23, 1990."), a
    docket line's ("No. 20-794 (R46-44/OT 2020)"), or a star page's ("*2066
    Syllabus" in Cedar Point)."""
    filed = item.get("dateFiled") or item.get("date_filed") or ""
    front = decision_year_from_blocks(blocks)
    stated = decision_year_from_blocks(blocks, guess=False)
    year = (filed[:4] if len(filed) >= 4 else "") or front
    if stated or (is_scotus and front):
        year = stated or front
    if not year:
        year = _term_line_year(blocks)
    # A case its source dates by its term is cited by the year it was
    # decided: 59 U.S. 272 "(1855)" is Murray's Lessee (1856).  A year known
    # already is used now.  The Supreme Court's own list of its decisions
    # gives it where the reports give none ("5 U.S. 137 (____)") or the
    # term's.
    settled = settled_year(*cites) or (
        scotus_index.decision_year(*cites, name=name) if is_scotus else "")
    if settled:
        return _Year(settled)
    # One the page gives that may be its term's — no decision date printed, a
    # term that ran into the next year — is left to be asked about.
    if year and year == front and decision_year.term_year_uncertain(
            blocks, year, is_scotus=is_scotus):
        found = decision_year.remembered_decision_year(year, *cites)
        return _Year(found) if found else _Year(year, term=year)
    return _Year(year)


class _Name(NamedTuple):
    cited: str
    #: The caption's name unabbreviated, for a textual sentence's form of it
    #: (see case_citation.name_in_text): not all abbreviations can be read
    #: back ("Tr." is Trust or Trustee).
    caption: str
    #: The forms of an ejectment party still to be asked about.
    ejectment: Optional[EjectmentNames]
    #: Its words whose capitals the opinion does not settle.
    unresolved: tuple[str, ...]
    #: The name in a textual sentence, where the rules would have it wrong.
    in_text: str = ""


def _named(caption: str, body: str, cite: str, cites: tuple,
           court_state: str) -> _Name:
    """The case's name as it is cited, from its *caption*."""
    unresolved = caption_case_reference_tokens(caption, body)
    # An ejectment party ("John Den, ex dem. James B. Murray") is cited the
    # way the opinions citing the case cite it — "Murray's Lessee", but "Doe"
    # in Doe v. Considine.  An answer had before is used now; otherwise the
    # caption's own form stands until the citing opinions have been asked.
    ejectment = ejectment_case_names(
        caption, court_state=court_state, body_text=body)
    name = abbreviate_case_name(
        caption, court_state=court_state, body_text=body)
    if ejectment is not None and cite:
        known = case_name_usage.remembered_form(
            case_name_usage.cache_key(cite, ejectment))
        if known is not None:
            name = ejectment.names.get(known, name)
            ejectment = None
    # Cases reported together under a name the caption leaves out are cited
    # by it — Civil Rights Cases, 109 U.S. 3 (1883) — and nothing about the
    # parties' names is left to settle.
    group = group_case_name(*cites)
    if group:
        name, ejectment, unresolved = group, None, ()
    # …and an ejectment case the courts settled on citing by one form of its
    # party is cited by it, without asking the citing opinions: Murray's
    # Lessee v. Hoboken Land & Improvement Co.
    settled = settled_case_name(name, *cites)
    if settled:
        name, ejectment = settled, None
    return _Name(name, caption, ejectment, unresolved)


def _corrected(name: _Name, cites: tuple, number: str, body: str) -> _Name:
    """*name* put right where the rules are known to have a case's wrong (see
    name_corrections), as though the user had edited its citation.  A docket
    *number* tells which case one not in the reports yet is."""
    found = name_corrections.corrected_name(
        name.cited, (*cites, number), caption=name.caption, body=body)
    if found is None:
        return name
    return _Name(found.cited, found.caption, None, (), found.in_text)


def _listed_name(name: _Name, cites: tuple) -> _Name:
    """The Supreme Court's list names a case whose caption names none: 67
    U.S. 635, headed by its citation alone, is the Prize Cases."""
    if re.search(r"[A-Za-z]{2}",
                 re.sub(r"^(?:Ex parte|In re)\b", "", name.cited)):
        return name
    listed = scotus_index.opinion_at(*cites)
    if listed is None:
        return name
    return name._replace(cited=listed.name, caption=listed.name)


def _west_cite(known: list[str]) -> str:
    """The reporter a court outside the state cites its case by: the regional
    one, or for the appellate courts of New York and California, which are
    in none, West's for the state (table T1)."""
    found = next(filter(REGIONAL_REPORTER_RE.match, known), "")
    if not found and any(re.search(r"\d (?:A\.\s?D\.|App\. Div\.|Misc\.|"
                                   r"Cal\. App\.)", c) for c in known):
        found = next((c for c in known if re.match(
            r"\d+ (?:N\.\s?Y\.\s?S\.|Cal\. Rptr\.)", c)), "")
    return respace_reporter_in_cite(found)


def _display_cite(cite: str, known: list[str],
                  court_id: str, is_scotus: bool, has_pages: bool) -> str:
    """*cite* as the citation gives it, or another report it gives instead."""
    shown = cite
    if is_scotus:
        shown = nominative_display_cite(cite, known) or cite
    elif not has_pages and not re.match(
            r"\d+ (?:F\.|Fed\.|B\.\s?R\.)", cite):
        # With no page marked there is none to pin, and so no reason to give
        # a state's own reports over the regional reporter.
        shown = _west_cite(known) or cite
    # The reporter as the Bluebook spells it, as every other line the app
    # writes has it: "154 App. Div. 413" where the page prints the courts'
    # "154 A.D. 413", "104 Wash. 2d 677" for "104 Wn.2d 677".
    return bluebook_reporter_spelling(shown, court_id)


def _court_abbreviation(cite: str, shown: str, court_id: str, item: dict,
                        blocks: list, year: str) -> str:
    """The court the date parenthetical names: the one the reporter cited
    doesn't (rule 10.4)."""
    named = str(item.get("court") or court_id).strip()
    court = court_for_paren(cite, court_id, named if court_id else "")
    if not court and not court_id:
        # A federal district/bankruptcy court read from the Scholar header —
        # ``scholar_court_id`` leaves those unmapped, but an F. Supp. / B.R.
        # date parenthetical requires the court (rule 10.4(a)): "627 F. Supp.
        # 3d 520 (M.D.N.C. 2022)".
        court = scholar_trial_court(blocks)
    if court_id and shown and cite_key(shown) != cite_key(cite):
        # The official reports a regional cite gave way to may name it
        # already — "207 N.C. 545 (1935)", never "(N.C. 1935)" (Osborne v.
        # Atl. Ice & Coal Co., read under 177 S.E. 796).
        court = court_for_paren(shown, court_id, named)
    return court_as_of(court, year, item)


def _unreported(item: dict, blocks: list, court: str) -> tuple[str, str]:
    """An opinion the reporters have not reached yet — anything decided in
    the last year or two — has no volume and page to be cited by, and the
    Court itself prints "606 U. S. ____".  Rule 10.8.1(b) cites it by docket
    number and exact date instead: here as (number, parenthetical)."""
    number = docket_cite(item, blocks)
    decided = decision_date_paren(item, blocks)
    if not (number and decided):
        return "", ""
    return number, " ".join(p for p in (court, decided) if p)


def _federal_cases_number(cite: str, blocks: list) -> str:
    """A Federal Cases citation carries the case's number (table T1): "Ex
    parte Merryman, 17 F. Cas. 144 (C.C.D. Md. 1861) (No. 9487)" — read off
    the report's head matter, and checked against the volume."""
    m = re.match(r"\s*(\d+)\s+F(?:ed)?\.\s?Cas\.\s", cite)
    if not m:
        return ""
    return fed_cas.case_number_in(
        " ".join(b.text() for b in blocks[:12]), m.group(1))


def _docket_numbered(item: dict, blocks: list, court_id: str, known: list,
                     year: str) -> str:
    """The citation by docket number that Louisiana and Mississippi want, or
    "" for another court's case, or one whose number or day is not known."""
    decided = decision_date(item, blocks)
    if decided[:4] != year:
        return ""
    regional = next((respace_reporter_in_cite(c) for c in known
                     if REGIONAL_REPORTER_RE.match(c)), "")
    return docket_numbered.cite(
        court_id, decided,
        str(item.get("docketNumber") or item.get("docket_number") or ""),
        [block.text() for block in blocks[:20]], known, regional) or ""


def _numbers_paragraphs(blocks: list) -> bool:
    """Whether this copy has the numbers the court gave its paragraphs."""
    return sum(bool(re.match(r"\W{0,3}¶\s*\d", block.text()))
               for block in blocks) > 1


def numbered_by_its_court(item: dict, blocks: list, court_id: str,
                          known: list, year: str, court: str) -> dict:
    """What the facts of a case say otherwise where its court, *court_id*,
    numbers its own opinions to be cited by: nothing for any other court's.
    *known* are all its citations, and *court* as its reporter has it.

    The number is for those who want it (see
    app_settings.cites_by_state_numbers).  A case is cited by its regional
    reporter otherwise, as in federal court, and by its number only while it
    is in none."""
    cite = public_domain_cite(known, court_id)
    if cite:
        court = court_for_paren(cite, court_id)
        says_court = not court
    else:
        cite = _docket_numbered(item, blocks, court_id, known, year)
        # Louisiana's has them already; Mississippi's are after the report.
        says_court = cite.find("(") > 0
    if not cite:
        return {}
    if not app_settings.cites_by_state_numbers():
        if any(is_paginable_cite(c) and not NOISE_CITE_RE.search(c)
               for c in known):
            return {}
        if not neutral_cites.is_cite(cite.split(", ")[0]):
            docket = docket_numbered.first_docket(
                str(item.get("docketNumber") or item.get("docket_number")
                    or "")) or docket_cite(item, blocks)
            if docket:
                return {"docket_cite": docket, "docket_paren": " ".join((
                    court or court_for_paren("", court_id),
                    decision_date_paren(item, blocks)))}
    return {
        "display_cite": cite,
        "court": court,
        "omit_parenthetical": "1" if says_court else "",
        # Its paragraphs, unless this copy left their numbers out and has a
        # report's pages — or the court, Arkansas's or Louisiana's, gives them
        # none.
        "pin_kind": ("paragraph" if not re.search(r"\b(?:Ark|La)\. ", cite)
                     and (first_star_page(blocks) is None
                          or _numbers_paragraphs(blocks)) else "page"),
    }


def read_facts(blocks: list, item: dict) -> dict:
    """The parts of the case's citation, as the copy of the opinion in
    *blocks* gives them, with *item* its record.

    Besides what case_citation words a citation from, the facts carry what
    is still to be settled about it (see citation_lookup): ``_term_year``,
    ``_ejectment``, ``_caption_case_unresolved``."""
    # Not the "610 U.S. ___" a case is listed under until its page is known.
    record_cites = [cite for cite in item.get("citation") or []
                    if not is_unpaged_cite(str(cite))]
    printed = _printed_cites(blocks)
    first_star = first_star_page(blocks)
    cite = _reporter_cite(blocks, printed, record_cites, first_star)
    known = _add_new(printed, cluster_citations_to_strings(record_cites))
    # What the case is looked up by in the lists of cases known by a cite.
    cites = (cite, *printed, *record_cites)

    court_id = (str(item.get("court_id") or "").strip().lower()
                or scholar_court_id(blocks))
    is_scotus = "scotus" in court_id or bool(
        re.match(r"\d+\s+(U\.S\.|S\.\s?Ct\.|L\.\s?Ed\.)", cite))
    # Rule 10.2.1(f) needs the deciding court to finish a "People of the
    # State of …" party: its own state's courts cite it as "People v.
    # Zackowitz", everyone else's as "New York v. Zackowitz".
    court_state = state_of_court(court_id, str(item.get("court") or ""))

    caption = _caption(blocks, re.sub(
        r"<[^>]+>", "", item.get("caseName") or item.get("case_name") or ""
    ).strip(), str(item.get("case_name_full") or item.get("caseNameFull")
                   or ""))
    if not caption and blocks:
        caption = _first_name(blocks)
    body = scholar_body_text(blocks)
    caption = refine_caption_case(normal_case_caption(caption), body)
    caption = simplify_historical_entity_caption(caption, body)
    name = _named(caption, body, cite, cites, court_state)
    if is_scotus:
        name = _corrected(_listed_name(name, cites), cites,
                          docket_cite(item, blocks), body)
    decided = _decided(blocks, item, cites, is_scotus, name.caption)

    cite = respace_reporter_in_cite(cite)
    shown = _display_cite(cite, _add_new(cluster_citations_to_strings(
        record_cites), printed), court_id, is_scotus,
                          has_pages=first_star is not None)
    court = "" if is_scotus else _court_abbreviation(
        cite, shown, court_id, item, blocks, decided.year)
    numbered = numbered_by_its_court(
        item, blocks, court_id, known, decided.year, court)
    number = docket_paren = ""
    if (not cite or is_scotus) and not numbered:
        # The Supreme Court Reporter's citation comes before its pages do, and
        # until then a passage is cited to the slip opinion.
        number, docket_paren = _unreported(
            item, blocks, "U.S." if is_scotus else court)
    if not (cite or number):
        shown = next((str(each) for each in item.get("citation") or []
                      if is_unpaged_cite(str(each))), "")
    return {
        "name": name.cited,
        "cite": cite,
        "display_cite": shown,
        "court": court,
        # The court ``court`` was abbreviated from, for a title cited to
        # another reporter, whose parenthetical may need less of it (see
        # case_citation.with_citation_facts); "" where there was no id.
        "court_id": "" if is_scotus else court_id,
        "year": decided.year,
        "fedcas_no": _federal_cases_number(shown or cite, blocks),
        # Kept apart from ``cite``, which everything keyed by reporter (the
        # official-PDF resolver, the pin cites) parses as a volume.
        "docket_cite": number,
        "docket_paren": docket_paren,
        "omit_parenthetical": "",
        "pin_kind": "page",
        "_term_year": decided.term,
        "_caption_name": name.caption,
        "_name_in_text": name.in_text,
        "_court_state": court_state,
        "_caption_case_unresolved": name.unresolved,
        "_ejectment": name.ejectment,
        # Every parallel cite this copy prints above its caption, kept so the
        # PDF lookups can try them all, not just the one chosen here.
        "_header_cites": printed,
        "_is_scotus": is_scotus,
        **numbered,
    }


#: What is a court's or its clerk's on an opinion's first page, and no
#: party's: a heading, a stamp, a rule of a circuit's about citing it, or the
#: part a party had with no name to it.
_NO_PARTY_RE = re.compile(
    r"\b(?:Circuit\s+(?:Local\s+)?(?:Rule|I\.\s?O\.\s?P)|dispositions?|"
    r"(?:non)?precedent(?:ial)?|unpublished|summary\s+calendar|slip\s+opinion|"
    r"in\s+the\s+(?:united\s+states|u\.\s?s\.|supreme|court)|"
    r"(?:court\s+of\s+appeals|circuit|clerk)\s+filed|cayce|"
    r"trial\s+court\s+(?:no|case)|filed\s+in|document|page|"
    r"decision\s+(?:&|and)\s+judgment|published|opinion\s+(?:by|of))\b"
    r"|_{3,}|-{5,}|\*\s*\*|\*{3}|\b(?:Case|Doc|Pg|NOTE|NOTICE|Filed):"
    r"|\bCase\s+No\b", re.IGNORECASE)
_ROLE_ALONE_RE = re.compile(
    r"\W*(?:(?:plaintiff|defendant|petitioner|respondent|appellant|appellee|"
    r"cross|and|the|trial\s+court|/?s)\b[\s\W]*)+", re.IGNORECASE)
#: Courts that can be parties, as they are in this many words or fewer.
_LONGEST_PARTY = 14


def _reads_as_name(caption: str, record: str) -> bool:
    """Whether *caption*, read off the opinion's first lines, is a case's name
    and not the court's own heading, or a sentence that has a "v." in it.
    What is in the *record*'s name as well is no objection."""
    known = {w.lower() for w in re.findall(r"\w+", record)}
    strange = [m for m in _NO_PARTY_RE.finditer(caption)
               if not re.findall(r"\w+", m.group())
               or not {w.lower() for w in re.findall(r"\w+", m.group())}
               <= known]
    if strange:
        return False
    sides = re.split(r"\s+vs?\.\s+", caption, maxsplit=1)
    theirs = re.split(r"\s+vs?\.\s+", record, maxsplit=1)
    for i, side in enumerate(sides):
        if _ROLE_ALONE_RE.fullmatch(side):
            return False
        same = theirs[i] if len(theirs) == len(sides) else record
        if len(side.split()) > max(_LONGEST_PARTY, 2 * len(same.split()) + 4):
            return False
    return True


def _of_the_same_case(caption: str, record: str) -> bool:
    """Whether each side of *caption* has something of the *record*'s in it."""
    ours, theirs = (re.split(r"\s+vs?\.\s+", name, maxsplit=1)
                    for name in (caption, record))
    if len(ours) != len(theirs):
        return len(theirs) < 2
    return all(party_overlap(set(name_tokens(b)), set(name_tokens(a))) > 0
               or party_overlap(set(name_tokens(a)), set(name_tokens(b))) > 0
               or not name_tokens(b)
               for a, b in zip(ours, theirs))


def _full_caption(full: str, record: str, blocks: list = ()) -> str:
    """The case's name read from CourtListener's *full* caption, which sets
    the parties' surnames in capitals as the reporter did — "James T. ROBINSON
    and Florida Businessmen's Association, Inc., Plaintiffs-Appellants, v.
    UNITED STATES" — where its short name (*record*) keeps every party and
    their given names.  "" where the caption has no such capitals, or is
    another case's."""
    full = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", full or "")).strip()
    if not (re.search(r"\b[A-Z][A-Z'’]{2,}", full)
            and re.search(r"\b[A-Z][a-z]{2,}", full)):
        return ""
    # CourtListener wrote every "V." there as the separator: "MINERVA v.
    # WILKINSON, Et Als., v. WILLIAM R. BRINN", "KONINKLIJKE PHILIPS
    # ELECTRONICS N v.".
    full = re.sub(r"^((?:[A-Z][\w.'’-]*\s+)?[A-Z][\w'’-]+) v\. ([A-Z][A-Z'’]+)"
                  r"(?=,[^.;]{3,60}(?:\.,)?\s+v\.\s)", r"\1 V. \2", full)
    left, sep, right = full.partition(" v. ")
    right = re.sub(r"^([NB]) v\.(?=\s)", r"\1.V.", right)
    full = left + sep + re.sub(r"(?<=\s)([NB]) v\.(?=\s)", r"\1.V.,", right)
    if not re.search(r"\sv\.\s", full):
        full = re.sub(r",?\s+Against\s", ", against ", full)
    # A role with the comma before it lost: "Orlando James LASLEY Defendant".
    full = re.sub(r"(?<=[A-Za-z.])\s+(?=(?:Plaintiff|Defendant|Petitioner|"
                  r"Respondent|Appell(?:ant|ee))s?\b)(?<!Cross )", ", ",
                  re.sub(r"\s-\s(?=Appell|Petition|Respond)", "-", full))
    name = scholar_caption_name([
        Block("center", [Span(full)]),
        *(b for b in blocks if b.kind not in ("center", "heading"))])
    if not name or len(name) > 160 or not _reads_as_name(name, record or full):
        return ""
    name = case_and_matter(name)[0]
    if record and not party_overlap(set(name_tokens(name)),
                                    set(name_tokens(record))):
        return ""
    return _by_the_record(name, record, full).replace("’", "'")


_OFFICE_OR_STATE_RE = re.compile(
    r"(?:the\s+)?(?:state|commonwealth|people|director|warden|secretary|"
    r"commissioner|superintendent|administrator|department|division|office)",
    re.IGNORECASE)
_FIRM_WORD_RE = re.compile(
    r"\b(?:Inc|Corp|Co|Company|Corporation|Ltd|Limited|LLC|LLP|L\.L\.C|Bank|"
    r"Ass'?n|Association|Union|Trust|Sons|Bros|Brothers|City|County|Town|"
    r"School|University|of)\b", re.IGNORECASE)


def _side_by_the_record(own: str, record: str, full: str) -> str:
    """One side of a case's name as its caption was read (*own*), or as its
    *record* has it where the reading lost some of the party — "Baker v.
    Director" of the Director, United States Parole Commission — or took in
    more than its name, a caption all in capitals having no telling where a
    person's given names end ("LEE DURBIN")."""
    def letters(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())
    record = re.sub(r",\s*Cross$", "", record)
    if (not own or not record or own == record
            or record == record.upper() and own != own.upper()):
        return own
    if letters(own) == letters(record):
        def worth(text: str) -> tuple:
            return (len(re.findall(r"[A-Z]", text)), text.count("-"),
                    -len(text.split()))
        return record if worth(record) > worth(own) else own
    mine, theirs = own.split(), record.split()
    low = [letters(w) for w in mine]
    their = [letters(w) for w in theirs]
    if record.lower().startswith(own.lower() + ","):
        rest = record[len(own) + 1:].strip()
        if (_OFFICE_OR_STATE_RE.fullmatch(own)
                or re.match(r"Local|Loc\.|Lodge\b", rest, re.IGNORECASE)
                or re.fullmatch(r"(?:Inc|Ltd|LLC|L\.L\.C|LLP)\.?", rest)
                or len(mine) == 1 and re.search(r"\s(?:&|and)\s", rest)
                and " v. " not in rest):
            return record
    # The first of two firms, which nothing in the caption tells apart:
    # "National Westminster Bank USA and Q-C Circuits Corp.".
    if len(theirs) >= 2 and re.match(re.escape(record) + r"\s+(?:and|&)\s", own,
                                     re.IGNORECASE):
        return record
    if len(theirs) >= 2 and not _FIRM_WORD_RE.search(record.replace("of", "")):
        if (own.lower().startswith(record.lower() + " of ")
                or re.match(re.escape(record) + r",(?!\s*(?:Inc|Ltd|LLC|"
                            r"L\.L\.C|L\.?L\.?P|N\.A)\b)", own,
                            re.IGNORECASE)):
            return record
    # The person's surname after their given names — or before the record lost
    # some of it ("DREYFUS-de CAMPOS", "El RHAGI", "Middle RIDER").
    if (len(low) > len(their) <= 2 and low[-len(their):] == their
            and not _FIRM_WORD_RE.search(own) and " ex rel. " not in own):
        return record
    if (len(their) == 2 and their[-1:] == low
            and not _FIRM_WORD_RE.search(record)
            and (re.search(r"(?:^|-)(?:de|del|la|el|al|van|von|st\.?)$",
                           theirs[0], re.IGNORECASE)
                 or re.search(r"[A-Za-z]\s+" + re.escape(record), full,
                              re.IGNORECASE))):
        return record
    if " ex rel. " in own:
        real, _, relator = own.partition(" ex rel. ")
        if (letters(record).startswith(letters(real) + "exrel")
                or relator.startswith("United States") and " ex " not in record):
            return record
    return own


def _by_the_record(own: str, record: str, full: str = "") -> str:
    """*own*, the name read from a case's caption, each side of it set right
    by the case's *record* (:func:`_side_by_the_record`)."""
    if not record or not re.search(r"[a-z]", record):
        return own
    sides = re.split(r"\sv\.\s", own)
    theirs = re.split(r"\sv\.\s", record)
    if len(sides) == len(theirs) == 2:
        return " v. ".join(_side_by_the_record(a.strip(), b.strip(), full)
                           for a, b in zip(sides, theirs))
    if len(sides) == len(theirs) == 1:
        def words(text: str) -> list:
            return re.findall(r"[a-z0-9]+", re.sub(
                r"^in the matter of(?: the)?|^matter of|^in re:?(?: the)?", "",
                text.lower()))
        mine, short = words(own), words(record)
        left = iter(mine)
        if short and (
                "".join(mine) == "".join(short)
                and len(record.split()) < len(own.split())
                or len(short) < len(mine) and short[-1] == mine[-1]
                and all(w in left for w in short)
                and not _FIRM_WORD_RE.search(re.sub(r"\bof\b", "", own))):
            return record
    return own


def _pared(record: str, caption: str) -> str:
    """A case's *record* name, each side of it as its *caption* has it where
    that is the same party less what the record kept with it — "James T.
    Robinson and Florida Businessmen's Association, Inc.", for Robinson — or
    with the end the record lost: "Virgin Islan", "National American Life
    Insurance"."""
    ours, theirs = (re.split(r"\sv\.\s", name) for name in (record, caption))
    if len(ours) != 2 or len(theirs) != 2:
        return record

    def side(mine: str, read: str) -> str:
        have, words = (re.findall(r"\w+", s.lower().replace("’", ""))
                       for s in (mine, read))
        if " ex rel. " in mine or " ex rel. " in read:
            return mine
        if re.fullmatch(re.escape(read) + r",?\s+(?:N\.A|Inc|L\.?L\.?C|Ltd|"
                        r"L\.?L\.?P|L\.P)\.?", mine):
            return mine
        if (len(set(words)) < len(set(have)) and not _OFFICE_OR_STATE_RE.match(read)
                and any(have[k:k + len(words)] == words
                        for k in range(len(have) - len(words) + 1))):
            return read
        rest = (read[len(mine):] if read.lower().startswith(mine.lower())
                else "")
        if re.fullmatch(r"[a-z]{1,9}|,?\s*(?:Inc|Ltd|LLC|Co|Cos|Company|"
                        r"Companies|Corp|Corporation|Association|Ass'n)\.?",
                        rest):
            return read
        return mine
    return " v. ".join(side(a, b) for a, b in zip(ours, theirs))


def _caption(blocks: list, record: str, full: str = "") -> str:
    """The case's caption (:func:`_caption_read`), a dispute inside a
    bankruptcy with the bankruptcy after it — as the opinion or the *full*
    caption names that, before the *record*, whose "Penrod v. Arone (In Re
    Arone)" is the bankruptcy of Penrod."""
    # A name the record lost the end of — "Steven D'Agostino v." — is
    # whatever the full caption or the opinion's own has it.
    if re.search(r"\sv\.\s*$", record or ""):
        whole = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", full or "")).strip()
        if re.search(r"\S\sv\.\s+\S", whole):
            record = whole
        else:
            record = (slip_matter(blocks)
                      or re.sub(r",?\s+v\.\s*$", "", record))
        blocks = [b for b in blocks if b.kind not in ("center", "heading")]
    # Two names on either side of a pair of strokes: "Elness Swenson Graham
    # Architects, Inc.// RLJ II-C Austin Air, LP … v. RLJ II-C Austin Air, LP
    # …// Elness Swenson Graham Architects, Inc." is one appeal and the cross.
    record = re.sub(r"\s*//.*?(?=\sv\.\s|$)", "", record or "")
    recorded, matter = case_and_matter(record)
    name, own = case_and_matter(_caption_read(blocks, recorded, full))
    if (own or matter) and not re.search(r"\sv\.\s", name):
        # The opinion's first lines gave the bankruptcy alone.
        if re.search(r"\sv\.\s", recorded):
            name, own = recorded, own or name
    return with_matter(name, _matter_named(full) or own or matter)


def _matter_named(full: str) -> str:
    """The bankruptcy CourtListener's *full* caption opens with, or ""."""
    matter = case_and_matter(re.sub(r"<[^>]+>", "", full or ""))[1]
    return matter_name(matter).replace("’", "'")


def _caption_read(blocks: list, record: str, full: str) -> str:
    """The case's caption.  The opened opinion owns it: the *record*'s name,
    a search result's or the API's, is only a fallback where none can be read
    from the opinion itself — or where what was read is not one.  A court's
    PDF taken down as plain text runs its heading, the clerk's stamp and the
    notice about citing it into the parties; and an opinion printed without a
    caption can open on a sentence that names another case."""
    own, matter = case_and_matter(scholar_caption_name(blocks))
    if matter:
        return with_matter(_caption_of(own, blocks, record, full), matter)
    return _caption_of(own, blocks, record, full)


def _caption_of(own: str, blocks: list, record: str, full: str) -> str:
    """:func:`_caption_read`, with *own* the name read from the opinion."""
    from_full = _full_caption(full, record, blocks)
    known = from_full or record
    if not own:
        return known
    # The heading the app itself set over a text that came without one: the
    # record's name, and no caption.
    if from_full and any(
            re.sub(r"\W", "", case_and_matter(b.text())[0])
            == re.sub(r"\W", "", record)
            for b in blocks[:2] if b.kind == "center"):
        return _by_the_record(_pared(own, from_full), record, full)
    if not record or not re.search(r"[A-Za-z]", record):
        return own or record
    # "Opinion", "Exhibits", "Judgment Entry": the page's heading.
    if (re.search(r"\sv\.\s", record) and not re.search(r"\sv\.\s", own)
            and not re.match(r"(?:in\s+(?:re|the)|ex\s+parte|matter\s+of|the)\b",
                             own, re.IGNORECASE)
            and not party_overlap(set(name_tokens(own)),
                                  set(name_tokens(record)))):
        return known
    if not _reads_as_name(own, record):
        return known
    # Capitals the caption's own lower-casing lost: "Franklin v. DVA".
    if record.upper() != record:
        capitals = {w for w in re.findall(r"\b[A-Z]{3,}\b", record)}
        own = re.sub(r"\b[A-Z][a-z]{2,}\b", lambda m: m.group().upper()
                     if m.group().upper() in capitals else m.group(), own)
    # A name set on a line to itself is the caption, whatever else the case is
    # known by; one made out in a paragraph has to be the case's.
    centered = any(b.kind in ("center", "heading") and b.text().strip()
                   for b in blocks[:8])
    return (_by_the_record(own, record, full or " ".join(
        b.text() for b in blocks[:3]))
            if centered or _of_the_same_case(own, record) else known)


def is_state_case(item: dict, blocks: list, header_cites: list) -> bool:
    """Whether an opinion is a state court's, where a Constitution citation
    that does not name the United States ("Article I, § 7") is as likely the
    state's own: by the court its record (*item*) or its *blocks* name, or
    failing both by its citations."""
    court_id = str(item.get("court_id") or "").strip().lower()
    court_name = str(item.get("court") or "")
    if not court_id and blocks:
        court_id = scholar_court_id(blocks)
    if court_id or court_name:
        return bool(state_of_court(court_id, court_name))
    cites = [*(item.get("citation") or []), *header_cites]
    return any(state_court_cite(str(cite)) for cite in cites)
