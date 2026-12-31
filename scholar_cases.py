"""Telling whether what Google Scholar found is the case asked for.

A citation can be a page several cases begin on, or a reporter two books
share; a search result may carry only a name.  Nothing here asks the reader:
where the cases cannot be told apart, they are handed back to be chosen from.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Optional

import case_law_files
import case_law_reporters
import recent_scotus
from case_law_files import (
    case_law_json_for_pdf_url,
    CaseLawPageOpinion,
    slugify_reporter,
    static_case_law_url,
)
from case_matching import (
    cite_state,
    is_the_named_case,
    match_tier,
    state_of_abbreviation,
)
from case_text import assemble_case_text
from citations import TEXT_CITE_RE
from cite_forms import (
    ALL_CITES,
    CITE_PARSE_RE,
    cluster_citations_to_strings,
    NOISE_CITE_RE,
    NONSTANDARD_CITE_RE,
    official_series_cites,
    pick_citation,
    respace_reporter,
)
from court_hints import (
    scholar_header_court,
    scholar_source_segments,
    scholar_source_year,
)
from scholar_caption import scholar_caption_name
from search_ranking import courtlistener_opinion_preview
from source_texts import case_law_may_hold

if TYPE_CHECKING:
    from courtlistener import CourtListenerClient
    from google_scholar import GoogleScholarFetcher


def readings_to_ask(cite: str, name: str = "", year: str = "",
                    cited_in: str = "") -> list:
    """The cases a citation may be, for the reader to choose among, when it
    names its reporter by a name two books share (see names_two_books) and
    a case begins at the page in more than one of them: "1 Charlton 13" is
    Wakefield v. Limbert, 1 R.M. Charlt. 13 (Ga. 1811), or State v.
    Cuthbert, 1 T.U.P. Charlt. 13 (Ga. 1805).  Each comes as a
    CaseLawPageOpinion carrying its own citation and "(Ga. 1811)", as the
    chooser lists it.

    [] where the case's *name* picks out one of them (or none: the lookup
    then goes by the name, see case_law_named_url), where the *year* it was
    decided does, or where only one book has a case there.  A case decided
    after *cited_in*, the year of the opinion citing it, is no reading of
    it.  The first reading used to open, whichever case was meant."""
    readings = official_series_cites(cite)
    if len(readings) < 2:
        return []
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    year = str(year or "")[:4]
    cited_in = str(cited_in or "")[:4]
    held: list = []     # (year decided, the case)
    for reading in readings:
        meta = case_law_files.case_law_metadata(reading)
        if not meta:
            continue
        decided = str(meta.get("decision_date") or "")[:4]
        if (cited_in.isdigit() and decided.isdigit()
                and int(decided) > int(cited_in)):
            continue
        where = str((meta.get("jurisdiction") or {}).get("name") or "")
        paren = " ".join(p for p in (where, decided) if p)
        url = case_law_files.case_law_listed_url(reading, static_case_law_url(reading))
        cases = case_law_files.case_law_page_cases(reading) or [CaseLawPageOpinion(
            url, case_law_json_for_pdf_url(url) or "",
            str(meta.get("name_abbreviation") or meta.get("name") or ""))]
        held += [(decided, replace(case, cite=reading, paren=paren))
                 for case in cases]
    if name:
        named = [(decided, case) for decided, case in held
                 if max(match_tier(name, case.name),
                        match_tier(case.name, name)) >= 1]
        if len(named) <= 1:
            return []
        held = named
    if year:
        dated = [(decided, case) for decided, case in held if decided == year]
        if len(dated) == 1:
            return []
        held = dated or held
    # Cases of one book only are the page's own, told apart as any page's
    # are (case_law_files.case_law_pdf_choices_for_cites).
    if len({case.cite for _decided, case in held}) < 2:
        return []
    print(f"[nominative] {cite!r} may be any of "
          f"{', '.join(c.cite for _d, c in held)}, and nothing says which")
    return [case for _decided, case in held]


def take_page_mates(fetcher) -> list:
    """The cases Google Scholar's last citation lookup on this thread could
    not choose among (GoogleScholarFetcher.take_page_mates), or []."""
    take = getattr(fetcher, "take_page_mates", None)
    try:
        mates = take() if callable(take) else []
    except Exception:
        return []
    return mates if isinstance(mates, list) and len(mates) > 1 else []


def new_scholar_request(fetcher) -> None:
    """The reader has asked for something: browsers that all failed an
    earlier request are tried again for it (GoogleScholarFetcher.new_request).
    """
    mark = getattr(fetcher, "new_request", None)
    if callable(mark):
        try:
            mark()
        except Exception:
            pass


def scholar_follow_up(fetcher):
    """A scope for lookups that follow up a request — a retry, the case's
    parallel citations, the text sought after its scan was not found — in
    which they give up once every browser has failed it, rather than take
    them all through again (GoogleScholarFetcher.following_up)."""
    scope = getattr(fetcher, "following_up", None)
    if callable(scope):
        try:
            manager = scope()
        except Exception:
            manager = None
        if hasattr(manager, "__enter__") and hasattr(manager, "__exit__"):
            return manager
    return contextlib.nullcontext()


def scholar_gave_up(fetcher) -> bool:
    """Whether every browser failed the request a follow-up belongs to
    (GoogleScholarFetcher.browsers_gave_up): no use asking again."""
    gave_up = getattr(fetcher, "browsers_gave_up", None)
    try:
        return callable(gave_up) and gave_up() is True
    except Exception:
        return False


def scholar_named_hit(fetcher, name: str, lookup_cite: str, year: str,
                      case_facts) -> "Optional[tuple[str, str]]":
    """Google Scholar's copy of a case its citation alone did not find, by a
    search for its name and citation together: ``(url, html)``, or None.

    A hit is accepted only when the *result* itself is this case — bearing an
    equivalent cite in its title/byline (and, of several cases beginning on
    that page, the one answering to the name), or else matching the case name
    and bearing another of its citations, or its year and state — never
    merely because another opinion quotes the query, nor because it is the
    other case printed on the same page, nor because it shares the name.
    ``case_facts()`` gives the case's citations, year and state, asked for
    only when a hit sharing the name has to be checked against them.  A
    recent case of the Supreme Court's, asked for by a page Scholar does not
    have, has been looked for by name already (see
    google_scholar.fetch_by_citation)."""
    recent = recent_scotus.case_cited(lookup_cite, name)
    if (recent is not None and recent_scotus.scholar_lacks_page(recent)
            and recent_scotus.is_us_page(lookup_cite)):
        return None
    hits = fetcher.search_cases(f"{name} {lookup_cite}", limit=3)
    hit = fetcher.pick_cited_result(hits, lookup_cite, name, year)
    if hit is None:
        named = [h for h in hits if is_the_named_case(name, h.title or "")]
        facts = case_facts() if named else ()
        hit = next((h for h in named
                    if named_hit_is_the_case(h, name, *facts)), None)
    return fetcher.fetch_by_url(hit.url) if hit is not None else None


def choices_to_ask(choices: list, url: str) -> list:
    """The cases the reader must choose among, when the scan *url* about to
    open is one of several beginning on its page that nothing told apart:
    those of its page.  [] when it is the case for certain."""
    picks = [c for c in choices or () if getattr(c, "pick", False)]
    mine = next((c for c in picks if c.url == url), None)
    if mine is None:
        return []
    mates = [c for c in picks if c.cite == mine.cite]
    return mates if len(mates) > 1 else []


def scholar_result_state(result) -> str:
    """The state whose court decided a Google Scholar result: its byline's
    prefix ("429 Mass. 266 - Mass: Supreme Judicial Court, 1999"), else the
    reporter of its first citation; "" for a federal court."""
    segs = scholar_source_segments(getattr(result, "source", "") or "")
    if segs:
        m = re.match(r"\s*([A-Za-z][A-Za-z. ]{0,8}):", segs[-1])
        if m:
            return state_of_abbreviation(m.group(1))
        if len(segs) > 1:
            return cite_state(re.split(r"\s*,\s*", segs[0])[0])
    return ""


def named_hit_is_the_case(hit, name: str, case_cites: list, year: str,
                          state: str) -> bool:
    """Whether a search *hit* that does not bear the citation asked for is
    the case all the same, on its name: the caption must be the case's (see
    :func:`is_the_named_case`), and then it must bear one of the case's
    other citations — those CourtListener keeps for it — or be of the same
    year from the same state's courts.  A name alone is no proof: picking
    Commonwealth v. Carter at "2 Va. 319" (Virginia, 1822) opened
    Commonwealth v. Carter, 429 Mass. 266 (1999)."""
    if not is_the_named_case(name, getattr(hit, "title", "") or ""):
        return False
    from google_scholar import bears_citation

    if any(bears_citation(hit, c) for c in case_cites if c):
        return True
    return bool(year and state
                and scholar_source_year(getattr(hit, "source", "")) == year
                and scholar_result_state(hit) == state)


def normalize_scholar_cite(cite: str) -> str:
    """Normalize a Scholar-style reporter citation to Bluebook form: restore
    the periods Scholar drops from multi-capital reporters ("US" → "U.S.",
    "NW" → "N.W.") and fix reporter spacing ("F. 3d" → "F.3d")."""
    cite = re.sub(r"\s+", " ", cite or "").strip().strip(",")
    m = re.match(r"^(\d+)\s+(.+?)\s+(\d+)$", cite)
    if not m:
        return cite
    vol, rep, page = m.group(1), m.group(2), m.group(3)
    if re.match(r"(?:19|20)\d{2}$", vol) and re.match(r"[A-Z]{2}\b", rep):
        # A state's own citation has none: "2016 IL 118599", "2001 WI 112".
        return cite
    rep = re.sub(r"\b([A-Z]{2,})(?=\d|\b)",
                 lambda mm: ".".join(mm.group(1)) + ".", rep)
    rep = respace_reporter(rep)
    return f"{vol} {rep} {page}"


def scholar_source_cites(source: str) -> list[str]:
    """Every whole reporter citation in a Scholar byline's leading citation
    segment ("529 NW 2d 155" / "512 US 477, 114 S. Ct. 2364 …"), in its
    order, normalized to Bluebook form."""
    segs = scholar_source_segments(source)
    if len(segs) < 2:
        return []  # only a court/year segment, no citations
    cites = []
    for part in segs[0].split(","):
        part = part.strip()
        if not part or "…" in part or "..." in part:
            continue  # skip truncated parallel cites
        norm = normalize_scholar_cite(part)
        if re.match(r"^\d+\s+.+\s+\d+$", norm):
            cites.append(norm)
    return cites


def scholar_source_cite(source: str) -> str:
    """Pick the best reporter citation from a Scholar byline's leading
    citation segment, normalized to Bluebook form."""
    cites = scholar_source_cites(source)
    return pick_citation(cites) if cites else ""


#: How often a case Google Scholar knows only by its citation must be cited
#: for a search to list it.  Scholar makes a "[CITATION]" row — no opinion
#: behind it, only the citation and the cases citing it — of every citation
#: it reads in an opinion, so the rows cited once or twice are mostly
#: citations mistyped; a case cited this often is one in its own right
#: (Palsgraf v. Long Island Railroad, 248 N.Y. 339, which Scholar has no text
#: of, is cited over 7,000 times).
SCHOLAR_CITATION_ROW_MIN_CITED_BY = 10

# The West reporters that print a state's cases beside its own reports — the
# regional reporters, New York's and California's supplements, Illinois
# Decisions.  static.case.law scanned the states' own reports whole and some
# of these only in part (the North Eastern Reporter from 1978), so a case it
# may have under both is opened by its own state's.
CASE_LAW_WEST_SLUG_RE = re.compile(
    r"^(?:(?:a|ne|nw|p|se|so|sw)(?:2d|3d)?|nys(?:2d|3d)?"
    r"|cal-rptr(?:-[23]d)?|ill-dec)$")


def case_law_likely_cites(cites, year: str = "") -> list[str]:
    """Those of *cites* static.case.law is likely to hold: a reporter it
    scanned, with volumes of the decision's *year* where that is known (see
    case_law_reporters) — the states' own reports before West's."""
    m = re.match(r"\s*(\d{4})", str(year or ""))
    decided = int(m.group(1)) if m else None
    own: list[str] = []
    west: list[str] = []
    for raw in cites:
        cite = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(raw or ""))).strip()
        m = CITE_PARSE_RE.match(cite)
        if (not m or NOISE_CITE_RE.search(cite)
                or NONSTANDARD_CITE_RE.search(cite)
                or not static_case_law_url(cite)):
            continue
        slug = slugify_reporter(m.group(2).strip())
        if not case_law_reporters.covers(slug, decided):
            continue
        group = west if CASE_LAW_WEST_SLUG_RE.match(slug) else own
        if cite not in group:
            group.append(cite)
    return own + west


def scholar_citation_case_law_cite(r) -> str:
    """The citation a Google Scholar row that holds only a case's citation
    is opened by from static.case.law — or "", when the row is not one to
    list: one with an opinion page of its own (``url``), one cited fewer than
    :data:`SCHOLAR_CITATION_ROW_MIN_CITED_BY` times, or one whose byline
    names no reporter static.case.law is likely to have for its year."""
    if getattr(r, "url", "") or (
            int(getattr(r, "cited_by", 0) or 0)
            < SCHOLAR_CITATION_ROW_MIN_CITED_BY):
        return ""
    source = getattr(r, "source", "") or ""
    year = scholar_source_year(source)
    if not case_law_may_hold(year):
        return ""
    likely = case_law_likely_cites(scholar_source_cites(source), year)
    return likely[0] if likely else ""


def case_law_row_details(cite: str, title: str) -> dict:
    """What static.case.law's own record of the case at *cite* adds to a row
    listed from a bare Google Scholar citation (worker thread): ``name`` —
    its caption, where it shares a party with *title*, Scholar's name for the
    case ("Palsgraf Case" → "Palsgraf v. Long Island Railroad"), so the row
    is not renamed to another case begun on the page — and ``snippet``, the
    opening of its opinion.  Empty where static.case.law has no record."""
    data = case_law_files.case_law_metadata(cite) or {}
    details: dict = {}
    name = re.sub(r"\s+", " ", str(
        data.get("name_abbreviation") or data.get("name") or "")).strip()
    if name and (not title or max(match_tier(title, name),
                                  match_tier(name, title)) > 0):
        details["name"] = name
    else:
        return details
    body = data.get("casebody")
    opinions = body.get("opinions") if isinstance(body, dict) else None
    for opinion in opinions if isinstance(opinions, list) else ():
        text = str((opinion or {}).get("text") or "")
        # One paragraph a line; the first is the author's name.
        lines = [ln for ln in text.split("\n") if ln.strip()]
        author = str((opinion or {}).get("author") or "").strip()
        if lines and author and lines[0].strip() == author:
            lines = lines[1:]
        snippet = courtlistener_opinion_preview("\n\n".join(lines))
        if snippet:
            details["snippet"] = snippet
            break
    return details


def scholar_result_cite(r) -> str:
    """A reporter citation for a Scholar search result — from its byline, or
    failing that its title/snippet.  Used to locate the case on CourtListener
    when Scholar's opinion page won't load."""
    cite = scholar_source_cite(getattr(r, "source", "") or "")
    if not cite:
        m = TEXT_CITE_RE.search(
            f"{getattr(r, 'title', '')} {getattr(r, 'snippet', '')}"
        )
        if m:
            cite = re.sub(r"\s+", " ", m.group(0))
    return cite or ""


def scholar_item_from_blocks(blocks, fallback_name: str = "",
                             fallback_cite: str = "") -> dict:
    """A search-result-shaped item (caseName, citation, dateFiled, court_id)
    scraped from an opinion's own header blocks, so :func:`build_default_filename`
    can produce a Bluebook file name even when CourtListener has no record of
    the case (a Google-Scholar-only opinion)."""
    name = scholar_caption_name(blocks) or fallback_name
    header = "  ".join(
        b.text() for b in blocks[:8]
        if getattr(b, "kind", "") in ("center", "heading")
    )
    header = re.sub(r"\bU\.\s+S\.", "U.S.", header)
    header = re.sub(r"\b(\d{1,4})\s+US\s+(\d{1,5})\b", r"\1 U.S. \2", header)
    cite = ""
    m = TEXT_CITE_RE.search(header)
    if m:
        cite = re.sub(r"\s+", " ", m.group(0)).strip()
    if not cite:
        cite = fallback_cite
    # The decision's year, not a later event's the header also dates.
    from opinion_db import decision_year_from_blocks
    year = decision_year_from_blocks(blocks)
    # Any court the header names, a federal trial court's included: a B.R. or
    # F. Supp. citation says nothing of the court, so its parenthetical must
    # (rule 10.4(a)) — "In re Gill, 93 B.R. 684 (Bankr. W.D. Mo. 1988)", not
    # "(1988)".  An id where the abbreviation names one court; else the
    # abbreviation itself, as the court's name.
    court = scholar_header_court(blocks)
    is_id = bool(re.fullmatch(r"[a-z0-9]+", court or ""))
    return {
        "caseName": name,
        "citation": [cite] if cite else [],
        "dateFiled": f"{year}-01-01" if year else "",
        "court_id": court if is_id else "",
        "court": "" if is_id else court,
    }


# Minimum word-shingle containment between the Scholar candidate and the
# CourtListener text to accept them as the same opinion.  Containment is
# stricter than an intuitive "percent similar": same-opinion pairs score
# well above this even across OCR/edition differences, while different
# opinions score near zero.
SCHOLAR_MATCH_THRESHOLD = 0.60


def find_scholar_for_item(
    client: Optional[CourtListenerClient],
    fetcher: "GoogleScholarFetcher",
    item: dict,
    status,
) -> tuple[Optional[tuple[str, str]], Optional[str], str]:
    """
    Locate this CourtListener case's opinion on Google Scholar, verifying
    candidates against the CourtListener text before accepting them.

    Search stages, in order:
      1. the primary citation (walking down the results list),
      2. alternate reporter citations from the CourtListener cluster,
      3. the case name (with variants such as United States ↔ US).

    Returns (result, cl_text, note): *result* is (url, opinion_html) or
    None if no candidate was similar enough; *cl_text* is the assembled
    CourtListener text (so the viewer's toggle is instant); *note*
    describes the verification outcome.
    """
    from google_scholar import (
        blocks_to_text, parse_opinion_blocks, text_similarity,
    )

    cluster_id = item.get("cluster_id") or item.get("id")
    vkey = f"verified:cluster:{cluster_id}" if cluster_id else ""
    if vkey:
        cached = fetcher.get_cached(vkey)
        if cached:
            return cached, None, "verified match (cached)"

    cl_text: Optional[str] = None
    if client is not None and cluster_id:
        status("Fetching CourtListener text for comparison…")
        try:
            cl_text = assemble_case_text(client, item)
        except Exception as exc:
            print(f"[verify] CourtListener text unavailable: {exc}")

    tried: set[str] = set()
    best_sim = 0.0

    def try_url(url: str) -> Optional[tuple[str, str]]:
        nonlocal best_sim
        if url in tried:
            return None
        tried.add(url)
        res = fetcher.fetch_by_url(url)
        if not res:
            return None
        if cl_text is None:
            return res  # nothing to verify against; accept the first hit
        sim = text_similarity(blocks_to_text(parse_opinion_blocks(res[1])), cl_text)
        print(f"[verify] similarity {sim:.2f} for {url}")
        best_sim = max(best_sim, sim)
        return res if sim >= SCHOLAR_MATCH_THRESHOLD else None

    # --- assemble the search stages ---
    primary = pick_citation(item.get("citation", []))
    alt_cites: list[str] = []
    raw = item.get("citation")
    if isinstance(raw, list):
        alt_cites += [c for c in raw if c and c != primary]
    if client is not None and cluster_id and not item.get(ALL_CITES):
        try:
            rec = client.get_cluster(int(cluster_id), fields="citations")
            for c in cluster_citations_to_strings(rec.get("citations")):
                if c != primary and c not in alt_cites:
                    alt_cites.append(c)
        except Exception as exc:
            print(f"[verify] cluster citations fetch failed: {exc}")
    alt_cites = [c for c in alt_cites if not NOISE_CITE_RE.search(c)][:4]

    case_name = re.sub(
        r"<[^>]+>", "", item.get("caseName") or item.get("case_name") or ""
    ).strip()
    date_filed = item.get("dateFiled") or item.get("date_filed") or ""
    year = date_filed[:4] if len(date_filed) >= 4 else ""
    name_variants: list[str] = []
    if case_name:
        name_variants.append(case_name)
        v = re.sub(r"\bUnited States\b", "US", case_name)
        if v not in name_variants:
            name_variants.append(v)
        v = re.sub(r"\bU\.? ?S\.?\b", "United States", case_name)
        if v not in name_variants:
            name_variants.append(v)

    stages: list[tuple[str, int, str]] = []  # (query, results to try, description)
    if primary:
        stages.append((f'"{primary}"', 4, f"citation {primary}"))
    for c in alt_cites:
        stages.append((f'"{c}"', 2, f"alternate citation {c}"))
    for nm in name_variants:
        q = f"{nm} {year}".strip()
        stages.append((q, 3, f"case name {nm!r}"))

    fetches = 0
    _MAX_FETCHES = 10
    for q, take, desc in stages:
        if fetches >= _MAX_FETCHES:
            break
        status(f"Searching Scholar by {desc}…")
        results = fetcher.search_cases(q, limit=take)
        for r in results[:take]:
            if fetches >= _MAX_FETCHES:
                break
            fetches += 1
            status(f"Comparing candidate: {r.title[:60]}…")
            hit = try_url(r.url)
            if hit:
                if cl_text is not None and vkey:
                    fetcher.put_cached(vkey, *hit)
                note = (
                    "verified against CourtListener"
                    if cl_text is not None
                    else "unverified (no CourtListener text to compare)"
                )
                return hit, cl_text, note

    print(f"[verify] gave up; best similarity {best_sim:.2f}")
    return None, cl_text, f"best candidate similarity {best_sim:.0%}"
