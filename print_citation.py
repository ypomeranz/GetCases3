"""The citation printed at the head of a scan whose own running head was
blacked out, read from static.case.law's record of the case."""

from __future__ import annotations

import re
from typing import Optional

import name_corrections
import web_session
from bluebook_names import (
    abbreviate_case_name,
    apply_caption_case_reference,
    group_case_name,
    normal_case_caption,
    settled_case_name,
)
from case_law_files import static_case_law_url, with_true_citations
from case_search import cl_item_for_citation
from citation_overrides import split_name_from_citation
from cite_forms import court_for_paren
from court_catalog import (
    bluebook_court_from_name,
    court_as_of,
    STATE_BLUEBOOK,
    state_of_court,
)
from decision_year import known_decision_year
from pdfium_lock import PDFIUM_LOCK
from scholar_caption import scholar_caption_name
from scan_names import CASE_LAW_SLUG_REPORTERS, CASE_LAW_URL_RE


ANY_CITE_RE = re.compile(
    r"\b(\d{1,4})\s+([A-Z][A-Za-z0-9.'’ ]{0,24}?)\s+(\d{1,5})\b")
CAPTION_DATE_RE = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?\s+"
    r"\d{1,2},\s+(\d{4})")
CAPTION_BREAK_RE = re.compile(
    r"^(?:ORDER|OPINION|PER CURIAM|Syllabus|Background|West Headnotes)\b",
    re.I)
ROLE_LABEL_RE = re.compile(
    r",?\s*(?:Cross-)?(?:Appell(?:ant|ee)|Plaintiff|Defendant|Petitioner|"
    r"Respondent|Relator|Intervenor)s?"
    r"(?:\s*[-–—]\s*(?:Cross-)?(?:Appell(?:ant|ee)|Plaintiff|Defendant|"
    r"Petitioner|Respondent|Relator|Intervenor)s?)*\.?(?=\s|,|$)")
ORDINAL_CIRCUITS = {
    "first": "1st", "second": "2d", "third": "3d", "fourth": "4th",
    "fifth": "5th", "sixth": "6th", "seventh": "7th", "eighth": "8th",
    "ninth": "9th", "tenth": "10th", "eleventh": "11th",
}
NAME_KEEP_CAPS = {"LLC", "LLP", "PLLC", "USA", "II", "III", "IV", "U.S.",
                   "FBI", "SEC", "IRS", "EPA", "NLRB", "DC"}
NAME_SMALL_WORDS = {"of", "the", "and", "in", "on", "for", "at", "de", "la",
                     "an", "a", "to", "by"}


def fed_court_abbr(line: str) -> "Optional[str]":
    """Bluebook abbreviation when `line` names a federal court ("United
    States Court of Appeals, Fourth Circuit." → "4th Cir."), "" for the
    Supreme Court (never named in a parenthetical), None when the line is
    not a federal court at all."""
    low = " ".join((line or "").lower().split())
    if "circuit" in low and ("court of appeals" in low
                             or "united states" in low):
        if "district of columbia circuit" in low:
            return "D.C. Cir."
        if "federal circuit" in low:
            return "Fed. Cir."
        m = re.search(r"\b(first|second|third|fourth|fifth|sixth|seventh|"
                      r"eighth|ninth|tenth|eleventh)\s+circuit", low)
        if m:
            return f"{ORDINAL_CIRCUITS[m.group(1)]} Cir."
        m = re.search(r"\b(\d{1,2})(?:st|n?d|th)\s+circuit", low)
        if m:
            n = int(m.group(1))
            suffix = {1: "st", 2: "d", 3: "d"}.get(n, "th")
            return f"{n}{suffix} Cir."
    if "district court" in low and ("united states" in low or "u.s." in low):
        m = re.search(r"\b([nsewc])\.?\s?d\.\s+([a-z. ]+?)[.,]?$", low)
        if m:
            for sname in sorted(STATE_BLUEBOOK, key=len, reverse=True):
                if sname in m.group(2):
                    return f"{m.group(1).upper()}.D. {STATE_BLUEBOOK[sname]}"
        m = re.search(r"\bdistrict of\s+([a-z. ]+?)[.,]?$", low)
        if m:
            for sname in sorted(STATE_BLUEBOOK, key=len, reverse=True):
                if sname in m.group(1):
                    return f"D. {STATE_BLUEBOOK[sname]}"
    if "supreme court" in low and "united states" in low:
        return ""
    return None


def caption_fields(text: str) -> tuple:
    """(case name, court abbr or None, year, citation lines) read from a
    case.law first page.  The caption is the surviving text above the body:
    parties (with their role labels), docket line, court line, dates —
    exactly the pieces the redacted running head needs back."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()][:14]
    name_parts: list = []
    court = None
    year = ""
    cite_lines: list = []
    in_name = True
    for ln in lines:
        if CAPTION_BREAK_RE.match(ln):
            break
        if re.fullmatch(r"\d{1,5}", ln):        # the bare page number
            continue
        if re.match(r"^\d{1,4}\s+\S", ln) and ANY_CITE_RE.search(ln):
            cite_lines.append(ln)               # "171 A.3d 204"
            continue
        fed = fed_court_abbr(ln)
        if fed is not None:
            court = fed
            in_name = False
            continue
        st = bluebook_court_from_name(ln)
        if st:
            court = st
            in_name = False
            continue
        if CAPTION_DATE_RE.search(ln):
            year = CAPTION_DATE_RE.search(ln).group(1)  # last date wins
            in_name = False
            continue
        if (re.match(r"^(?:Nos?\.|Case No\.)", ln) or "Term" in ln
                or re.fullmatch(r"[\dA-Z][\w:().-]*", ln)
                or re.match(r"^(?:Argued|Decided|Submitted|Filed|Heard)\b",
                            ln)):
            in_name = False
            continue
        if in_name:
            name_parts.append(ln)
    raw = " ".join(name_parts)
    raw = re.sub(r"\s*\([^)]*\)\s*$", "", raw)   # "(ATTORNEY NO. …)"
    raw = ROLE_LABEL_RE.sub("", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ,.")
    raw = re.sub(r",?\s+v\.?\s+", " v. ", raw, flags=re.I)
    raw = re.sub(r",\s*an?\s+[A-Za-z' .]+$", "", raw)  # ", an Attorney at Law"
    return normal_case_caption(raw), court, year, cite_lines


def case_law_case_json(url: str, timeout: int = 8) -> "Optional[dict]":
    """The metadata JSON case.law publishes beside each scan —
    …/{rep}/{vol}/case-pdfs/NNNN-01.pdf ↔ …/{rep}/{vol}/cases/NNNN-01.json —
    holding the clean case name, official citation, court, and decision
    date; None when the fetch fails.  This is the running head's first
    source: the scans' own text is OCR, and a Fed. App'x case often isn't
    on Scholar or CourtListener at all."""
    json_url = re.sub(r"/case-pdfs/(\d+-\d+)\.pdf$", r"/cases/\1.json",
                      url or "", flags=re.I)
    if not json_url or json_url == url:
        return None
    try:
        resp = web_session.anon_session.get(json_url, timeout=timeout)
        if resp.status_code != 200:
            return None
        data = resp.json()
        return with_true_citations(data, json_url)             if isinstance(data, dict) else None
    except Exception as exc:
        print(f"[case.law] {json_url}: {exc}")
        return None


GEO_TAIL_WORDS = ("county", "cnty", "parish", "borough", "township",
                   "municipality", "village")


def trim_geographic_tails(name: str) -> str:
    """Bluebook rule 10.2.1(f): drop a geographic designation following a
    comma at the end of a party name ("Bd. of Zoning Appeals of Evansville,
    Vanderburgh County" → "… of Evansville").  Doing it here also unblocks
    the abbreviator, which leaves a party alone when it can't parse the
    tail; corporate designators (", Inc.") are not geographic and stay."""
    def trim(party: str) -> str:
        while True:
            m = re.search(r",\s*([^,]+?)\s*$", party)
            if not m:
                return party
            tail = m.group(1).strip(" .").lower()
            words = tail.split()
            if words and (words[-1].strip(".") in GEO_TAIL_WORDS
                          or tail in STATE_BLUEBOOK):
                party = party[:m.start()]
                continue
            return party
    return " v. ".join(trim(p) for p in re.split(r"\s+v\.\s+", name or ""))


_WHOLE_NAME_RE = re.compile(
    r"\sv\.\s|^(?:in\s+re|ex\s+parte|(?:in\s+the\s+)?matter\s+of)\b", re.I)


def is_whole_name(name: str) -> bool:
    """Whether *name* is a case's full name, "A v. B" or "In re X", and not
    the one party a link was cut down to ("Baxendale"), nor the "opinion"
    that stands in for a name not known yet."""
    return bool(_WHOLE_NAME_RE.search(name or ""))


def _opinion_text(record: dict) -> str:
    """The opinion as case.law's *record* of the case prints it."""
    body = record.get("casebody") or {}
    body = body.get("data") or body     # some records nest it
    opinions = body.get("opinions") if isinstance(body, dict) else None
    return "\n".join(str(opinion.get("text") or "")
                     for opinion in opinions or []
                     if isinstance(opinion, dict))


def name_from_caption(caption: str, short_name: str = "",
                      opinion: str = "") -> str:
    """The case's name read from its whole printed *caption*, as the text
    windows read theirs, or "" where it does not hold one.  A caption is
    set in capitals: how its words are written otherwise ("GMAC",
    "CareSource") is learned from the *opinion*'s own prose, and else from
    the same words of *short_name*, from which nothing more is taken."""
    from google_scholar import Block, Span
    caption = re.sub(r"\s+", " ", caption or "").strip()
    if not caption:
        return ""
    try:
        name = scholar_caption_name(
            [Block(kind="center", spans=[Span(text=caption)]),
             *(Block(spans=[Span(text=line)])
               for line in opinion.splitlines() if line.strip())])
    except Exception as exc:
        print(f"[print] reading the caption {caption[:60]!r} failed: {exc}")
        return ""
    if not is_whole_name(name):
        return ""
    lowered = re.findall(r"\b[A-Z][a-z]+\b", name)
    return apply_caption_case_reference(
        name, short_name, tuple(word.lower() for word in lowered))


def _cites_page(citation: str, cite: str) -> bool:
    """Whether *citation*, as the reader wrote it, gives *cite* among its
    reports."""
    def key(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())
    return any(key(m.group(0)) == key(cite)
               for m in ANY_CITE_RE.finditer(citation))


def _written_name(citation: str) -> str:
    """The case's name in a *citation* the reader wrote."""
    found = re.search(r",\s+\d{1,4}\s+[A-Z][\w.'’ ]*?\s\d", citation)
    head = citation[:found.start()] if found else re.sub(
        r"\s*\([^()]*\)\s*$", "", citation)
    return split_name_from_citation(head)[0].strip(" ,")


def case_law_print_citation(pdf_bytes: bytes, url: str, title: str = "",
                            item: "Optional[dict]" = None,
                            cite_hint: str = "", client=None,
                            edited: str = "") -> str:
    """The Bluebook citation for *this* reporter's scan, to re-letter the
    whitened running-head line: "Name, 855 N.E.2d 286 (Ind. Ct. App. 2006)".

    The citation is always to the report these pages are of.  *edited* is
    the reader's own wording of the case's citation, if any: printed as it is
    where it gives this report, and else for the name in it.

    The name is otherwise the one the calling window goes by (*item*'s, or
    its *title*'s) where that is whole (see :func:`is_whole_name`), so the
    page says what the window and the citation copied from it say; and
    before the window knows one, what the case's printed caption says, read
    as the windows read theirs.  case.law's own short name can be another
    proceeding's: of "In re Mutual Funds Investment Litigation.  First
    Derivative Traders v. Janus Capital Group", 566 F.3d 111, it keeps the
    second half.  It stands in only for a caption that cannot be read.

    For the rest, and a name the window has not got, the sources are, best
    first: the scan's parallel case.law metadata JSON (see
    :func:`case_law_case_json`), then whatever the calling window knows,
    then a CourtListener citation lookup for pieces still missing, and only
    then the scan's own first-page caption — that text is OCR, and a Fed.
    App'x PDF's first page often *starts* inside the previous case.  The
    case name is set in
    the app's Bluebook form (:func:`abbreviate_case_name`, after a rule-
    10.2.1(f) trim of geographic comma-tails), and the court parenthetical
    follows rule 10.4 via :func:`court_for_paren` (omitted or trimmed when
    the reporter already conveys it).  Returns "" when even the reporter
    citation can't be established."""
    m = CASE_LAW_URL_RE.search(url or "")
    if not m:
        return ""
    slug, vol, first_page = m.group(1), m.group(2), str(int(m.group(3)))

    meta = case_law_case_json(url) or {}
    meta_court = meta.get("court") if isinstance(meta.get("court"), dict) \
        else {}
    m_name = str(meta.get("name_abbreviation") or "").strip()
    m_court = str(meta_court.get("name_abbreviation")
                  or meta_court.get("name") or "").strip()
    m_court_id = str(meta_court.get("slug") or "").strip()
    m_year = str(meta.get("decision_date") or "")[:4]
    if not m_year.isdigit():
        m_year = ""
    m_cites = [str(c.get("cite") or "").strip()
               for c in (meta.get("citations") or []) if isinstance(c, dict)]

    it = item or {}
    it_name = re.sub(r"<[^>]+>", "", str(
        it.get("caseName") or it.get("case_name") or "")).strip()
    if it_name == "opinion":
        it_name = ""                # a window's word for no name yet
    t_name = ""
    if " — " in (title or ""):
        cand = title.split(" — ", 1)[0].strip()
        if is_whole_name(cand):
            t_name = cand
    it_date = str(it.get("dateFiled") or it.get("date_filed") or "")
    it_year = it_date[:4] if it_date[:4].isdigit() else ""
    court_id = str(it.get("court_id") or "").strip().lower()
    it_court = str(it.get("court") or "").strip()

    def _extract_caption() -> tuple:
        text = ""
        try:
            import pypdfium2 as pdfium
            with PDFIUM_LOCK:
                doc = pdfium.PdfDocument(pdf_bytes)
                try:
                    tp = doc[0].get_textpage()
                    try:
                        text = tp.get_text_range()
                    finally:
                        tp.close()
                finally:
                    doc.close()
        except Exception:
            text = ""
        return caption_fields(text)

    # The Bluebook's ordinals: case.law has both "3d Cir." and "3rd Cir.".
    m_court = re.sub(r"\b(\d*)(?:2nd|3rd)(?= Cir\.)",
                     lambda m: m.group(0)[:-2] + "d", m_court)

    # The citation for this reporter: a candidate counts only when it maps
    # back to this exact PDF's URL.  The scan's caption is scanned for one
    # only when the better sources and the slug table all came up empty.
    caption = None

    def _pick_cite(sources) -> str:
        for source in sources:
            for cm in ANY_CITE_RE.finditer(source or ""):
                c = re.sub(r"\s+", " ", cm.group(0)).strip()
                if (static_case_law_url(c) or "").lower() \
                        == (url or "").lower():
                    return c
        return ""

    cite = _pick_cite(m_cites + [cite_hint, title])
    if not cite:
        # The file's own metadata names it even where CAP's page labels are
        # not the citation's pages — Bell v. Clapp, 10 Johns. 263, is kept as
        # "0267-01" — so there its citation in this reporter's volume will do.
        folder = (url or "").lower().rsplit("/case-pdfs/", 1)[0]
        cite = next(
            (c for c in m_cites
             if (static_case_law_url(c) or "").lower().rsplit(
                 "/case-pdfs/", 1)[0] == folder), "")
    if not cite:
        rep = CASE_LAW_SLUG_REPORTERS.get(slug)
        if rep:
            cite = f"{vol} {rep} {first_page}"
        else:
            caption = _extract_caption()
            cite = _pick_cite(caption[3])
            if not cite:
                return ""

    if edited and _cites_page(edited, cite):
        return edited
    name = _written_name(edited) if edited else ""
    written = bool(name)
    name = name or (it_name if is_whole_name(it_name) else "") or (
        t_name or name_from_caption(str(meta.get("name") or ""), m_name,
                                    _opinion_text(meta))
        or m_name or it_name)
    year = m_year or it_year
    have_court = bool(m_court or court_id or it_court)

    # CourtListener fills what the JSON and the window couldn't.
    cl_court_id = ""
    cl_court = ""
    if client is not None and not (name and year and have_court):
        try:
            cl = cl_item_for_citation(client, cite, name=name) or {}
        except Exception as exc:
            print(f"[pdf] header CL lookup failed for {cite!r}: {exc}")
            cl = {}
        name = name or str(cl.get("caseName") or cl.get("case_name")
                           or "").strip()
        cl_date = str(cl.get("dateFiled") or cl.get("date_filed") or "")
        year = year or (cl_date[:4] if cl_date[:4].isdigit() else "")
        cl_court_id = str(cl.get("court_id") or "").strip().lower()
        cl_court = str(cl.get("court") or "").strip()
        have_court = have_court or bool(cl_court_id or cl_court)

    # The scan's own caption is the last resort.
    if not (name and year and have_court):
        if caption is None:
            caption = _extract_caption()
        cap_name, cap_court, cap_year = caption[0], caption[1], caption[2]
        name = name or cap_name
        year = year or cap_year
    else:
        cap_court = ""

    in_full = name = re.sub(r"<[^>]+>", "", name or "").strip(" ,")
    if name and not written:
        name = trim_geographic_tails(name)
        # Rule 10.2.1(f): only that state's own courts keep the bare
        # "People"/"State"/"Commonwealth" party.
        court_state = state_of_court(
            m_court_id or court_id or cl_court_id,
            m_court or it_court or cl_court or (cap_court or ""),
        )
        try:
            name = abbreviate_case_name(   # the app's Bluebook form
                name, court_state=court_state)
        except Exception as exc:
            print(f"[print] abbreviating {name!r}: {exc}")
    # Cases reported together under one name are cited by it (see
    # group_case_name), an old ejectment case by its settled party.
    name = (name if written else group_case_name(cite, *m_cites)
            or settled_case_name(name, cite, *m_cites)
            or name_corrections.corrected_for_item(
                name, {**it, "caseName": in_full}, cite, *m_cites))
    year = known_decision_year(year, cite, *m_cites, name=in_full) or year

    if m_court:
        court = court_for_paren(cite, "", m_court)
    else:
        court = court_for_paren(
            cite, court_id or cl_court_id,
            it_court or cl_court or (cap_court or ""))
    court = court_as_of(court, year, it)

    paren = " ".join(p for p in (court, year) if p)
    out = ", ".join(p for p in (name, cite) if p)
    return f"{out} ({paren})" if paren else out
