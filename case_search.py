"""Finding a case on CourtListener, by its citation or by its name.

CourtListener's lookup knows only the citations its records carry, and its
relevance ranking puts opinions that discuss a case above the case itself.
So a citation is also looked for inside the pages of its neighbours, and a
name is searched for in the caseName field and matched by
:mod:`case_matching`.  Every function takes the API client to ask.
"""

from __future__ import annotations

import datetime as _dt
import queue
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

import recent_scotus
import scotus_index
from case_matching import (
    filter_to_best_tier,
    is_common_party,
    is_the_named_case,
    match_tier,
    NAME_MATCH_MIN,
    name_match_score,
    name_parties,
    name_tokens,
    names_a_consolidated_case,
    party_answers_to,
    party_word_choices,
    reporter_holds_court,
    REVERSED_PARTY_MIN_CITES,
)
from citations import reporter_key, reporter_variants
from cite_forms import (
    ALL_CITES,
    citation_search_variants,
    CITE_PARSE_RE,
    official_series_cite,
)
from court_hints import SCOTUS_COURT_ID, detect_jurisdiction
from search_ranking import (
    courtlistener_main_opinion,
    is_scotus_order_item,
    same_caption,
)


def item_from_cluster(cluster: dict) -> dict:
    """A search-result-shaped item from a citation-lookup OpinionCluster,
    carrying just the fields the result rows and PDF resolver need."""
    cites: list[str] = []
    for c in cluster.get("citations") or []:
        if isinstance(c, str):
            cites.append(c)
        elif isinstance(c, dict):
            v, r, p = c.get("volume"), c.get("reporter"), c.get("page")
            if v and r and p:
                cites.append(f"{v} {r} {p}")
    short_name = cluster.get("case_name") or ""
    full_name = cluster.get("case_name_full") or ""
    item: dict = {
        "cluster_id": cluster.get("id"),
        "caseName": short_name or full_name,
        "case_name": short_name,
        "case_name_full": full_name,
        "citation": cites,
        "dateFiled": cluster.get("date_filed") or "",
    }
    court = cluster.get("court_id") or cluster.get("court") or ""
    if isinstance(court, str) and court and "/" not in court:
        item["court_id"] = court
    if cites:
        # The lookup gives the whole record's: they need no asking again.
        item[ALL_CITES] = True
    return item


def cases_bearing_citation(client, cite: str) -> list[dict]:
    """The different cases CourtListener has at *cite* — ``{"name", "year"}``
    each, oldest first, one however many records it keeps of a case — what a
    citation alone cannot choose among when there are several.  [] when it
    has none, or cannot be asked."""
    cases: list[dict] = []
    for lookup_cite in citation_search_variants(
            (cite or "").split("@", 1)[0].strip()):
        try:
            entries = client.lookup_citation(lookup_cite)
        except Exception as exc:
            print(f"[cl-cite] citation-lookup failed for {lookup_cite!r}: "
                  f"{exc}")
            continue
        for entry in entries:
            if entry.get("status") not in (200, 300):
                continue
            for cl in entry.get("clusters") or []:
                name = re.sub(r"<[^>]+>", "", str(
                    cl.get("case_name") or cl.get("case_name_full") or ""))
                year = str(cl.get("date_filed") or "")[:4]
                if name and not any(
                        seen["year"] == year
                        and (name_tokens(name) == name_tokens(seen["name"])
                             or match_tier(seen["name"], name) == 3)
                        for seen in cases):
                    cases.append({"name": name, "year": year})
        if cases:
            break
    return sorted(cases, key=lambda case: case["year"] or "9999")


def answers_to_name(name: str, held: str) -> bool:
    """Whether *held*, a source's name for the case at a citation, answers to
    *name*, the name the citation came with, as the sources' own checks take
    it (see _case_law_named_url): the two share a party that is no frequent
    name."""
    return max(match_tier(name, held), match_tier(held, name)) >= 1


def named_otherwise(name: str, held: str) -> bool:
    """Whether *held* may be another name for the case *name* names, though
    the two share no party: one of them is no "A v. B" caption at all, but a
    name the case goes by — "Legal Tender Cases" for Knox v. Lee, 79 U.S.
    457; "Civil Rights Cases" for United States v. Stanley, 109 U.S. 3; "The
    Brig Amy Warwick" for the Prize Cases; "Steel Seizure Case" for
    Youngstown Sheet & Tube Co. v. Sawyer.  Two "A v. B" captions with no
    party in common are two cases."""
    return bool(name and held) and (len(name_parties(name)) != 2
                                    or len(name_parties(held)) != 2)


def cases_by_another_name(name: str, cases: list, year: str = "",
                          latest: str = "") -> bool:
    """Whether to offer the reader *cases* — those beginning at a citation
    (see _cases_beginning_at) — because none answers to *name*, the name the
    citation came with, yet one may be its case by another name (see
    named_otherwise).  The sources each turn away a case that does not
    answer to the name, so the case cited by the name it goes by opened
    nowhere, and "No case found" came of it.

    A case decided more than a year from *year* (the citation's own) or
    after *latest* (that of the opinion citing it) is another case."""
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    if not (name and cases) or any(answers_to_name(name, case["name"])
                                   for case in cases):
        return False

    def dated_right(case: dict) -> bool:
        held = str(case.get("year") or "")[:4]
        if not held.isdigit():
            return True
        cited, before = str(year or "")[:4], str(latest or "")[:4]
        return not ((cited.isdigit() and abs(int(held) - int(cited)) > 1)
                    or (before.isdigit() and int(held) > int(before)))

    return any(named_otherwise(name, case["name"]) and dated_right(case)
               for case in cases)


#: How far into a case a page cited as though the case began there may lie.
PIN_AS_CITE_SPAN = 250


def cl_case_containing_page(client, cite: str,
                            name: str) -> Optional[dict]:
    """The case *name* names, found in *cite*'s volume beginning a little
    before the page cited — the cluster as a search-result item, or None.

    Old opinions often cite the page they draw on as though the case began
    there: McCready v. Virginia's "Corfield v. Coryell, 4 Wash. C.C. 380"
    is the case at 4 Wash. C.C. 371, Ex parte Lange's "United States v.
    Haskell, 4 Washington, 410" the case at 402.  CourtListener's citation
    lookup finds a case from a page inside it in some reporters but not in
    others (the circuit reporters it knows through the Federal Cases).  Only
    the name can say which case it is, so without one nothing is found; the
    hit must answer to it (see :func:`is_the_named_case`) and begin within
    :data:`PIN_AS_CITE_SPAN` pages before the page cited — or, failing
    that, be the volume's only case of the name, at whatever page: the
    volume as CourtListener has it may be another printing, paginated
    otherwise (see _case_law_named_url).  The party names are asked for with
    OR, as an old opinion may spell them its own way ("Warder vs. Arrell" is
    Warder v. Arell, 2 Va. 282)."""
    m = CITE_PARSE_RE.match((cite or "").split("@", 1)[0].strip())
    words = name_tokens(name)
    if client is None or not m or not words:
        return None
    vol, rep, page = m.group(1), m.group(2).strip(), int(m.group(3))
    key = reporter_key(rep)
    best: Optional[tuple[int, dict]] = None
    # Named cases in the volume at no page near the one cited, by cluster:
    # the one case of the name in a volume another printing paginates
    # differently (see _case_law_named_url).
    elsewhere: dict = {}
    for form in reporter_variants(rep):
        query = (f'citation:("{vol} {form}") AND '
                 f'caseName:({" OR ".join(dict.fromkeys(words))})')
        try:
            results = client.search(query, type="o",
                                    page_size=20).get("results") or []
        except Exception as exc:
            print(f"[cl-cite] searching {query!r} failed: {exc}")
            continue
        for item in results if isinstance(results, list) else ():
            if not isinstance(item, dict):
                continue
            if not is_the_named_case(
                    name, re.sub(r"<[^>]+>", "",
                                 str(item.get("caseName") or ""))):
                continue
            for raw in item.get("citation") or ():
                cm = CITE_PARSE_RE.match(re.sub(r"<[^>]+>", "", str(raw)))
                if (not cm or cm.group(1) != vol
                        or reporter_key(cm.group(2)) != key):
                    continue
                first = int(cm.group(3))
                if (first <= page <= first + PIN_AS_CITE_SPAN
                        and (best is None or first > best[0])):
                    best = (first, item)
                elif not first <= page <= first + PIN_AS_CITE_SPAN:
                    ident = item.get("cluster_id") or item.get("id") or first
                    elsewhere.setdefault(ident, (first, item))
        if best is not None or elsewhere:
            break
    if best is None and len(elsewhere) == 1:
        first, item = next(iter(elsewhere.values()))
        print(f"[cl-cite] {cite!r}: {item.get('caseName')!r} is at page "
              f"{first} of the volume as CourtListener has it — another "
              f"printing's pages")
        return item
    if best is None:
        return None
    print(f"[cl-cite] {cite!r} lies inside {best[1].get('caseName')!r}, "
          f"which begins at page {best[0]}")
    return best[1]


def cl_item_for_citation(client, cite: str, name: str = "",
                         year: str = "") -> Optional[dict]:
    """Resolve a reporter citation to the CourtListener cluster that actually
    bears it, as a search-result-shaped item (or ``None``).

    CourtListener's full-text search ranks by relevance and very often returns
    the wrong case first for a bare citation — ``citation:(410 U.S. 113)``
    surfaces a case that merely *cites* Roe, not Roe itself.  So resolve through
    the citation-lookup endpoint (exact), and fall back to full-text search only
    if that finds nothing — and even then accept a result only when its own
    citations include the requested one, rather than blindly taking the first.
    Returning ``None`` (so the caller reports "not found") is preferable to
    opening the wrong case.

    A citation can be *ambiguous*: CourtListener answers "1 Cranch 299" with
    status 300 and two clusters, because the D.C. Circuit's Cranch reports are
    normalized to the same form — Stuart v. Laird (5 U.S. 299, 1803) and
    Wiggins v. Wiggins (1806) both "bear" it.  Rather than skipping those (and
    falling into the even less careful full-text search), the candidates are
    scored: the cluster also bearing the citation's modern U.S.-Reports
    parallel wins, then a match on the case ``name`` the caller knows, then
    the Supreme Court for a nominative SCOTUS cite.  Where that still leaves
    different cases level — the page of orders "498 U.S. 807" is borne by all
    eleven cases whose certiorari it grants — nothing is returned.

    Where nothing at all is filed at the citation, or only a case of another
    name, the page may lie inside the case the name names (see
    :func:`cl_case_containing_page`)."""
    cite = (cite or "").split("@", 1)[0].strip()
    if not cite:
        return None
    lookup_cites = citation_search_variants(cite)
    recent = recent_scotus.case_cited(cite, name)
    if recent is not None and recent.year >= CL_LACKS_CITES_FROM[
            recent.kind == scotus_index.OPINION]:
        item = cl_recent_scotus_item(client, recent)
        if item is not None:
            return item
    # Set when a case of another name is all that is filed at the citation.
    mismatched: list = []
    want_keys = {
        re.sub(r"\s+", "", variant).lower()
        for variant in lookup_cites
    }
    alt = official_series_cite(cite)
    altkey = re.sub(r"\s+", "", alt).lower() if alt else ""

    def norm_cites(raw) -> set[str]:
        out: set[str] = set()
        for c in raw or []:
            if isinstance(c, dict):
                v, r, p = c.get("volume"), c.get("reporter"), c.get("page")
                if v and r and p:
                    out.add(re.sub(r"\s+", "", f"{v}{r}{p}").lower())
            else:
                out.add(re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", str(c))).lower())
        return out

    def tier(case_name: str, full_name: str = "") -> int:
        """How well *name* matches a record: its own name, or one of the
        cases its full name lists together (see
        names_a_consolidated_case)."""
        if not name:
            return -1
        clean = re.sub(r"<[^>]+>", "", case_name or "")
        best = max(match_tier(name, clean), match_tier(clean, name))
        if best < 3 and names_a_consolidated_case(
                name, re.sub(r"<[^>]+>", "", full_name or "")):
            return 3
        return match_tier(name, clean)

    def score(case_name: str, cites: set[str], court: str,
              full_name: str = "") -> tuple:
        # Keep the original priority order, but retain the full name score
        # instead of reducing every acceptable match to the same +2 tie.  Two
        # short opinions can legitimately begin on the same reporter page
        # (The Buena Ventura and In re Cooper both bear 243 F. 797); the printed
        # caption is then the signal that identifies the intended cluster.
        clean_name = re.sub(r"<[^>]+>", "", case_name or "")
        name_tier = tier(clean_name, full_name)
        name_score = name_match_score(name, clean_name) if name else 0.0
        query_tokens = name_tokens(name) if name else []
        candidate_tokens = name_tokens(clean_name) if name else []
        return (
            bool(altkey and altkey in cites),
            name_tier,
            bool(query_tokens and query_tokens == candidate_tokens),
            name_score,
            -abs(len(query_tokens) - len(candidate_tokens)),
            bool(altkey and (court or "").lower() == SCOTUS_COURT_ID),
        )

    def pick(candidates: list, name_of, cites_of, court_of,
             full_of=lambda c: ""):
        """The candidate the signals above single out — or None where they
        leave more than one *case* level at the top: the cases sharing a page
        of orders ("498 U.S. 807" begins eleven grants of certiorari), with no
        name to say which is meant.  CourtListener's first is no answer, and
        opening it opened the wrong case.  Two records of one case (Court-
        Listener keeps some orders twice) are no choice; the fuller wins."""
        def plain(c) -> str:
            return re.sub(r"<[^>]+>", "", name_of(c) or "")

        rated = [(score(plain(c), cites_of(c), court_of(c),
                        str(full_of(c) or "")), c)
                 for c in candidates]
        top = max(s for s, _c in rated)
        tied = [c for s, c in rated if s == top]
        first = plain(tied[0])
        # A name that answers to none of them says this is another case at
        # the citation — or past it: asked for "2 Met. 329" (Commonwealth
        # v. Dana, Massachusetts), CourtListener answered with Sanders v.
        # Bank of Kentucky, 2 Met. 327, a Kentucky case running onto the
        # page — and none is better than that.
        if (name and len(name_parties(name)) == 2
                and tier(first, str(full_of(tied[0]) or "")) < 0
                and match_tier(first, name) < 0):
            print(f"[cl-cite] {cite!r}: CourtListener's {first!r} is not "
                  f"{name!r}")
            mismatched.append(first)
            return None
        for other in tied[1:]:
            other_name = plain(other)
            if (name_tokens(other_name) != name_tokens(first)
                    and match_tier(first, other_name) < 3):
                print(f"[cl-cite] {cite!r} is borne by {len(candidates)} "
                      f"records of different cases ({first!r}, "
                      f"{other_name!r}, …) and nothing says which is meant")
                return None
        return max(tied, key=lambda c: len(cites_of(c)))

    # 1) Resolution via the citation-lookup endpoint (exact; 300 = ambiguous).
    # Try the form the user entered first.  A Cranch citation can also denote a
    # D.C. Circuit reporter, so consulting its U.S.-Reports counterpart is a
    # fallback rather than an unconditional preference.
    for lookup_cite in lookup_cites:
        try:
            clusters = []
            for entry in client.lookup_citation(lookup_cite):
                if entry.get("status") in (200, 300):
                    clusters.extend(entry.get("clusters") or [])
            if clusters:
                best = pick(
                    clusters,
                    lambda cl: cl.get("case_name") or cl.get("case_name_full"),
                    lambda cl: norm_cites(cl.get("citations")),
                    lambda cl: str(
                        cl.get("court_id") or cl.get("court") or ""),
                    lambda cl: cl.get("case_name_full") or "",
                )
                if best is None and mismatched:
                    break           # another case's page: see below
                if best is None:
                    return None     # ambiguous: a guess is worse than none
                item = item_from_cluster(best)
                if item.get("cluster_id"):
                    return item
        except Exception as exc:
            print(f"[cl-cite] citation-lookup failed for {lookup_cite!r}: {exc}")

    # 2) Fall back to full-text search, trusting only a real citation match
    # (and preferring the same disambiguation signals when several match).
    for lookup_cite in (() if mismatched else lookup_cites):
        matched = []
        seen_items: set[str] = set()
        for q in (f"citation:({lookup_cite})", f'"{lookup_cite}"'):
            try:
                results = client.search(q, type="o", page_size=5).get("results") or []
            except Exception as exc:
                print(f"[case-search] searching CourtListener for {q!r}: "
                      f"{exc}")
                continue
            for item in results:
                if not (want_keys & norm_cites(item.get("citation"))):
                    continue
                key = str(item.get("cluster_id") or item.get("id") or id(item))
                if key not in seen_items:
                    seen_items.add(key)
                    matched.append(item)
        if matched:
            best = pick(
                matched,
                lambda it: it.get("caseName") or it.get("case_name"),
                lambda it: norm_cites(it.get("citation")),
                lambda it: str(it.get("court_id") or ""),
                lambda it: (it.get("caseNameFull")
                            or it.get("case_name_full") or ""),
            )
            if best is not None or not mismatched:
                return best
            break
    # 3) The page cited may lie inside the case rather than begin it.
    inside = cl_case_containing_page(client, cite, name) if name else None
    if inside is not None or mismatched:
        return inside
    if recent is not None:
        return cl_recent_scotus_item(client, recent)
    # 4) A decision too recent for CourtListener to have its reporter cite.
    return cl_unreported_case(client, cite, name, year) if name else None


#: The years from which CourtListener is asked for the Supreme Court's cases
#: by name and day first: those with a writing on an order it has under no
#: citation, and the opinions of the last Term or two not yet.
CL_LACKS_CITES_FROM = {False: "2013", True: str(_dt.date.today().year - 1)}

#: CourtListener's search has only what it files as "Published" unless told
#: otherwise, and it files a writing on an order as "Relating-to".
CL_SCOTUS_STATUSES = {f"stat_{status}": "on" for status in (
    "Published", "Relating-to", "Separate", "In-chambers")}


def cl_recent_scotus_item(client, case) -> Optional[dict]:
    """CourtListener's record of a recent Supreme Court *case*
    (scotus_index.Case), by the day it was decided and its docket number or
    name, with the citations the index has; or None."""
    names = cl_casename_query(recent_scotus.spoken_name(case))
    dockets = recent_scotus.docket_tokens(case.docket)
    names = " OR ".join(
        [names, *(f'docketNumber:"{number}"' for number in dockets)])
    try:
        found = client.search(
            names, type="o", court=SCOTUS_COURT_ID, page_size=20,
            date_filed_min=case.date, date_filed_max=case.date,
            extra=CL_SCOTUS_STATUSES).get("results") or []
    except Exception as exc:
        print(f"[cl-cite] searching for {case.name!r}: {exc}")
        return None
    rated = []
    for item in found:
        if str(item.get("dateFiled") or "")[:10] != case.date:
            continue
        theirs = recent_scotus.docket_tokens(item.get("docketNumber"))
        named = recent_scotus.is_called(case, re.sub(
            r"<[^>]+>", "", str(item.get("caseName") or "")))
        if dockets & theirs or (named and not (dockets and theirs)):
            rated.append((bool(dockets & theirs), named, item))
    if not rated:
        return None
    item = max(rated, key=lambda row: row[:2])[2]
    print(f"[cl-cite] {case.cite} is CourtListener's {item.get('caseName')!r} "
          f"of {case.date}")
    return {**item, "citation": list(dict.fromkeys(
        [case.cite, *case.cites, *(item.get("citation") or [])]))}


#: How many years back a decision CourtListener files without its reporter
#: citation may be: the reporter's pages come within a year or two.
CL_UNREPORTED_YEARS = 3


def cl_unreported_case(client, cite: str, name: str,
                       year: str = "") -> Optional[dict]:
    """The recent decision a citation CourtListener knows nothing of names,
    found by its parties' names — or None.

    CourtListener files a decision from the court's own release, and attaches
    its reporter citation only later: "Randolph v. Macauley, 155 F.4th 859
    (6th Cir. 2025)", "D.J. ex rel. R.J. v. First Student, Inc., 707 S.W.3d
    581 (Mo. 2025)" and "Werner Enters., Inc. v. Blake, 719 S.W.3d 525 (Tex.
    2025)" are all there, with no citation yet, and the lookup by citation
    finds none of them — nor did anything else once Google Scholar stopped
    answering.  A case is taken only when it answers to *name*, carries no
    other reporter citation (or carries this one), comes from a court the
    reporter prints, and was decided in *year* (the citation's) — or, with
    no year, within :data:`CL_UNREPORTED_YEARS` years.  Two decisions of
    different days that answer leave it unknown: the ruling and the order
    denying rehearing it en banc share their name."""
    sides = re.split(r"\s+v\.?\s+", name or "", maxsplit=1)
    if client is None or len(sides) != 2:
        return None
    wanted = [party_word_choices(s) for s in sides]
    first, second = wanted
    if len(first) + len(second) < 2:
        return None     # "D.J. v. Smith": too little to tell one case by
    want = {re.sub(r"\s+", "", v).lower() for v in citation_search_variants(
        cite)}
    year = str(year or "").strip()[:4]
    if not year.isdigit():
        year = ""
    since = (f"{year}-01-01" if year
             else f"{_dt.date.today().year - CL_UNREPORTED_YEARS}-01-01")
    # The leading words of each side, which a record's shorter name keeps,
    # each in every spelling an abbreviation may stand for.
    terms = list(dict.fromkeys(
        tuple(sorted(choices))
        for choices in (first[:2] + second[:1] if first and second
                        else (first or second)[:3])))
    query = " AND ".join(
        f"caseName:{c[0]}" if len(c) == 1
        else "caseName:(" + " OR ".join(c) + ")" for c in terms)
    try:
        results = client.search(
            query, type="o", page_size=20, date_filed_min=since,
            **({"date_filed_max": f"{year}-12-31"} if year else {}),
        ).get("results") or []
    except Exception as exc:
        print(f"[cl-cite] searching {query!r} failed: {exc}")
        return None
    hits = []
    for item in results if isinstance(results, list) else ():
        if not isinstance(item, dict):
            continue
        case_name = re.sub(r"<[^>]+>", "", str(item.get("caseName") or ""))
        theirs = re.split(r"\s+v\.?\s+", case_name, maxsplit=1)
        # Each party in its place: "Smith v. Jones" is no "Jones v. Smith".
        if len(theirs) != 2 or not all(
                party_answers_to(asked, side)
                for asked, side in zip(sides, theirs)):
            continue
        if year and not str(item.get("dateFiled") or "").startswith(year):
            continue
        cites = {re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", str(c))).lower()
                 for c in item.get("citation") or ()}
        if cites and not (cites & want):
            continue    # reported, under another citation: another case
        if not reporter_holds_court(cite, str(item.get("court_id") or "")):
            continue    # a court whose decisions the reporter doesn't print
        hits.append(item)
    if not hits:
        return None
    # CourtListener keeps some decisions more than once (Werner Enterprises
    # three times, one day): the same case either way.
    first = re.sub(r"<[^>]+>", "", str(hits[0].get("caseName") or ""))
    if any(str(h.get("dateFiled")) != str(hits[0].get("dateFiled"))
           for h in hits[1:]):
        print(f"[cl-cite] {cite!r}: several recent cases answer to {name!r}")
        return None
    print(f"[cl-cite] {cite!r} is not yet on CourtListener under its "
          f"citation; {first!r} ({hits[0].get('dateFiled')}) is")
    return hits[0]


def cl_item_for_name(client, name: str,
                     cited_by_year: str = "") -> Optional[dict]:
    """Resolve a case *name* to the best-matching CourtListener cluster as a
    search-result-shaped item (or None).  The fallback for locating a cited case
    when its citation can't be parsed or resolved — e.g. a Scholar hyperlink
    whose text is just the case name, followed when Google Scholar is blocked.

    Nothing but the name says which case it is, so the hit must be the case
    the name names (see :func:`is_the_named_case`): both parties of an "A v.
    B" name.  The quick search's ranker also offers a hit sharing one party,
    and taking it opened "Durant, Nichols, Houston, Hodgson & Cortese-Costa,
    P.C. v. Dupont" (2d Cir. 2009) for Isaacson v. Durant, the English case
    Wong Kim Ark cites.  Nor can a case be cited by one decided before it:
    *cited_by_year*, the year of the opinion the link is in, passes over any
    hit decided later."""
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    if not name:
        return None
    try:
        ranked = cl_name_ranked_search(client, name)
    except Exception as exc:
        print(f"[cl-name] lookup failed for {name!r}: {exc}")
        return None
    limit = int(cited_by_year) if str(cited_by_year).isdigit() else None
    for _score, item in ranked:
        if not is_the_named_case(name, str(item.get("caseName") or "")):
            continue
        filed = str(item.get("dateFiled") or "")[:4]
        if limit is not None and filed.isdigit() and int(filed) > limit:
            continue
        return item
    return None


# ======================================================================
# Spotlight name-ranked case search
# ======================================================================
# CourtListener's full-text search ranks by relevance and gives the case
# *name* no special weight over the body text, so a quick search for a case
# by name (e.g. "Pennoyer v. Neff") can bury the case itself under opinions
# that merely discuss it.  When the query is a name rather than a reporter
# citation, these helpers instead restrict the search to the caseName field,
# rank hits by how closely their names match the query, and surface the most
# authoritative close matches first — ordering by citation count (how often a
# case is cited), which stands in for court level as the authority signal, and
# adding a dedicated Supreme Court pass so a recent, as-yet-uncited SCOTUS
# decision isn't buried by that citation-count ordering.

def cl_casename_query(name: str, *, strict: bool = False) -> str:
    """A flexible ``caseName`` query that retrieves a candidate when a
    *distinctive* party of an "A v. B" name is present.

    CourtListener's ``caseName`` field is AND-by-default, so the obvious
    ``caseName:(chevron nrdc)`` finds *nothing* for "Chevron v. NRDC": the
    stored caption is "Chevron U.S.A. Inc. v. Natural Resources Defense
    Council, Inc.", which contains "chevron" but not the abbreviation "nrdc".
    Instead each distinctive party's tokens are AND'd within their own
    ``caseName`` group and the groups are OR'd, so an opinion matching one side
    is still retrieved; ranking then sorts the genuinely relevant ones up.

    A frequent party (a state, "United States" — see
    :data:`COMMON_PARTY_NAMES`) is deliberately left out of the OR: it is a
    party in an unmanageable number of cases ("United States v. …" alone is
    hundreds of thousands), so OR-ing it would crowd the actual case off the
    page.  Its presence is confirmed afterwards by :func:`match_tier`.  Only
    when *every* party is a frequent name ("U.S. v. Texas") are all parties
    AND'd together — their combination is specific enough to find the case.

    With ``strict``, the distinctive parties are AND'd into a single group
    rather than OR'd — a precise query that pins the exact two-party case even
    when it is too lightly cited to surface among the broad OR results, and
    that leans on CourtListener's own acronym expansion ("FEC v. Cruz" →
    ``caseName:(cruz fec)`` finds "Ted Cruz for Senate v. Federal Election
    Commission")."""
    parties = name_parties(name)
    distinctive = [p for p in parties if not is_common_party(p)]
    if distinctive and not strict:
        return " OR ".join(
            f"caseName:({' '.join(sorted(p))})" for p in distinctive
        )
    pool = distinctive or parties
    if pool:
        return f"caseName:({' '.join(sorted(set().union(*pool)))})"
    toks = name_tokens(name)
    return f"caseName:({' '.join(toks)})" if toks else (name or "").strip()


def cl_name_search(client, name: str, court_ids: Optional[str], *,
                   page_size: int = 20, limit: int = 3, spare: int = 0,
                   drop_scotus_orders: bool = False,
                   order_by_citecount: bool = False,
                   strict: bool = False) -> list[dict]:
    """Search a (set of) court(s) for a case *name*, restricting the query to
    the caseName field (matching either party — see :func:`cl_casename_query`),
    then return the items whose names are reasonably close to *name*, best
    first.  Up to ``limit + spare`` are returned: the caller displays ``limit``
    of them and keeps the spares to replace any that turn out to duplicate a
    case already shown by another source.

    ``order_by_citecount`` controls which candidates are *fetched* (the API
    returns one page): when set, the most-cited matches are retrieved, which is
    essential for the either-party search — the canonical case (e.g. Chevron)
    often matches only one party and would otherwise fall outside the page,
    while its huge citation count pulls it in.  When unset (the Supreme Court
    pass), the API's relevance order is used so a recent, as-yet-uncited
    decision is still fetched.  ``strict`` AND's the distinctive parties into
    one precise query (see :func:`cl_casename_query`) to pin a lightly-cited
    exact case."""
    q = cl_casename_query(name, strict=strict)
    if not q:
        return []
    extra = {"order_by": "citeCount desc"} if order_by_citecount else {}
    if court_ids == SCOTUS_COURT_ID:
        extra |= CL_SCOTUS_STATUSES
    try:
        data = client.search(q, type="o", court=court_ids or None,
                             page_size=page_size, extra=extra or None)
        results = data.get("results") or []
    except Exception as exc:
        print(f"[cl-name] search failed for court={court_ids!r}: {exc}")
        return []
    if drop_scotus_orders:
        results = [it for it in results if not is_scotus_order_item(it)]

    scored: list[tuple[int, float, int, int, dict]] = []
    for it in results:
        cand = re.sub(
            r"<[^>]+>", "",
            it.get("caseName") or it.get("case_name") or "",
        ).strip()
        score = name_match_score(name, cand)
        if score >= NAME_MATCH_MIN:
            scored.append((
                match_tier(name, cand), score, it.get("citeCount") or 0,
                len(courtlistener_main_opinion(it).get("cites") or []), it,
            ))
    # Sort by match tier first (as-captioned over swapped over one-party over
    # frequent-name — see match_tier), so a stronger match is never crowded out
    # of the page by a more-cited but weaker one; then by closeness, then by
    # citation count (the authority signal that stands in for walking the court
    # hierarchy, so "Brown v. Board of Education", cited thousands of times,
    # outranks a one-off "Board of Education v. Brown").  Last, by how many
    # cases the opinion cites itself: a Supreme Court case too recent to have
    # been cited yet then leads with its merits opinion, which cites dozens,
    # rather than an order under the same caption, which cites none.  The
    # caller's filter_to_best_tier then drops the lower tiers once every
    # source's results are pooled.
    scored.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
    kept = scored[:limit + spare]
    # Carry through any heavily-cited swapped-caption (tier 2) match the page cap
    # cut, so a major reverse-caption precedent reaches filter_to_best_tier even
    # when the as-captioned matches fill the page (e.g. six "United States v. …
    # Texas" cases ahead of "Texas v. United States").
    kept += [t for t in scored[limit + spare:]
             if t[0] == 2 and t[2] >= REVERSED_PARTY_MIN_CITES]
    return [it for _tier, _score, _cites, _out, it in kept]


def cl_name_ranked_search(client, query: str,
                          on_pass=None) -> list[tuple[str, dict]]:
    """Name-ranked CourtListener results for a quick-search *query* that is a
    case name (not a reporter citation), as ``(bucket, item)`` pairs whose
    bucket carries each result's display cap (see ``BUCKET_CAPS``).

    *on_pass*, when given, is handed each pass's as-captioned matches the
    moment that pass answers (on its worker thread, so two may call at once):
    they are the best tier there is, so the pooled filter below keeps every
    one of them whatever the other passes bring, and a caller showing rows
    need not wait for the slowest pass to show these.  CourtListener takes
    two or three seconds over a name it has not been asked lately — its
    all-courts pass the longest — and now and then ten times that.

    When the query pins a jurisdiction ("... (7th Cir. 2009)"), the best name
    matches in that court are returned.  Otherwise these passes run in parallel:

    * ``exact`` — only when the query names two distinctive parties: an AND of
      both, which pins the exact case even when it is too lightly cited to
      surface in the broad passes ("FEC v. Cruz", "NRDC v. EPA").
    * ``ranked`` — across all courts, retrieving the most-cited name matches
      and ordering them by closeness then citation count.  Citation count is
      the authority signal that replaces walking the court hierarchy, and it
      lets a case that matches only one party (e.g. Chevron) still surface.
    * ``scotus`` — the Supreme Court alone, by relevance, so a recent,
      as-yet-uncited SCOTUS decision (which the citation-count ordering would
      bury) is still shown.

    The groups are concatenated exact-, then ranked-, then scotus-first, and
    cross-source de-duplication keeps each later pass to the cases the earlier
    ones didn't already surface.  Each pass over-fetches a couple of spares so
    duplicates dropped during display can be replaced.  Finally the pooled
    results are reduced to their best match tier (see
    :func:`filter_to_best_tier`), so one-party fillers are dropped whenever a
    genuine two-party match was found by any pass."""
    juris = detect_jurisdiction(query)
    if juris:
        court_ids, name, _label = juris
        items = cl_name_search(
            client, name or query, court_ids, limit=3, spare=2,
            drop_scotus_orders=(court_ids == SCOTUS_COURT_ID),
        )
        return filter_to_best_tier(name or query,
                                    [("juris", it) for it in items])

    # (bucket, court ids, how many to show, drop SCOTUS orders, citeCount, strict)
    passes = [
        ("ranked", None, 4, False, True, False),
        ("scotus", SCOTUS_COURT_ID, 3, True, False, False),
    ]
    # A two-distinctive-party query also gets a strict AND pass that pins the
    # exact case when it is too lightly cited for the broad passes to reach.
    if len([p for p in name_parties(query) if not is_common_party(p)]) >= 2:
        passes.insert(0, ("exact", None, 3, False, True, True))
    groups: list[list[tuple[str, dict]]] = [[] for _ in passes]

    def run_pass(i: int) -> None:
        bucket, court_ids, lim, drop, by_cites, strict = passes[i]
        groups[i] = [
            (bucket, it) for it in cl_name_search(
                client, query, court_ids, limit=lim, spare=2,
                drop_scotus_orders=drop, order_by_citecount=by_cites,
                strict=strict,
            )
        ]
        if on_pass is None:
            return
        captioned = [
            (tag, it) for tag, it in groups[i]
            if match_tier(query, re.sub(
                r"<[^>]+>", "",
                it.get("caseName") or it.get("case_name") or "").strip()) == 3
        ]
        if captioned:
            try:
                on_pass(captioned)
            except Exception as exc:
                print(f"[cl-name] showing the {bucket} pass failed: {exc}")

    # Run the passes in parallel, then concatenate exact-/ranked-first.
    with ThreadPoolExecutor(max_workers=len(passes)) as ex:
        for _ in as_completed([ex.submit(run_pass, i) for i in range(len(passes))]):
            pass
    out: list[tuple[str, dict]] = []
    for group in groups:
        out.extend(group)
    return filter_to_best_tier(query, out)


#: What shows a CourtListener Supreme Court hit to be an opinion, not an order
#: of the Court's: its main writing cites this many cases, or this many cases
#: cite it.  (An order can be cited a few dozen times — the 1969 order in
#: Miranda v. Arizona, 396 U.S. 868, is cited by 49 — and cites nothing.)
CL_OPINION_MIN_CITES = 10
CL_OPINION_MIN_CITED = 100


def cl_lone_scotus_opinions(items) -> set:
    """The Supreme Court hits among CourtListener's *items* that Spotlight
    shows without waiting for Google Scholar, as a set of their ``id()``.

    Supreme Court rows wait for Scholar because a case comes back as a family
    of writings and Scholar's page puts the merits opinion first (see
    :mod:`spotlight_rows`).  Where CourtListener's own answer leaves no
    doubt which writing that is, there is nothing to wait for: the opinions
    under a caption (:data:`CL_OPINION_MIN_CITES`) were all filed the one
    day, so they are one decision — CourtListener often holds it twice.
    Opinions of two dates under a caption — a stay with a dissent and the
    merits opinion after it, or two cases of one name — are for Scholar to
    put in order, and wait; so do the orders."""
    groups: list[list[dict]] = []
    for item in items:
        court = str(item.get("court_id") or item.get("court") or "")
        if court.strip().lower() != SCOTUS_COURT_ID:
            continue
        cited = len(courtlistener_main_opinion(item).get("cites") or [])
        if (cited < CL_OPINION_MIN_CITES
                and (item.get("citeCount") or 0) < CL_OPINION_MIN_CITED):
            continue
        name = re.sub(r"<[^>]+>", "", str(
            item.get("caseName") or item.get("case_name") or "")).strip()
        for group in groups:
            if same_caption(group[0][0], name):
                group.append((name, item))
                break
        else:
            groups.append([(name, item)])
    lone: set = set()
    for group in groups:
        dates = {str(item.get("dateFiled") or item.get("date_filed") or "")[:10]
                 for _name, item in group}
        if len(dates) == 1 and "" not in dates:
            lone.update(id(item) for _name, item in group)
    return lone


def cl_rows_as_they_come(batches):
    """CourtListener's Spotlight rows, in the order they are to go up, as
    ``(bucket, item, at_once)``: *at_once* for a Supreme Court hit that need
    not wait for Google Scholar (see :func:`cl_lone_scotus_opinions`).

    *batches* yields lists of ``(bucket, item)`` — a pass's as-captioned
    matches as each pass answers, then the whole filtered result (see
    :func:`cl_name_ranked_search`).  A hit is passed on the first time it
    comes, and is judged the one opinion under its caption against every hit
    seen till then: a stay with a dissent arriving after the merits opinion
    is the second writing of its case, and waits."""
    seen: set = set()
    known: list[dict] = []
    for batch in batches:
        fresh = [(bucket, item) for bucket, item in batch
                 if id(item) not in seen]
        seen.update(id(item) for _bucket, item in fresh)
        known.extend(item for _bucket, item in fresh)
        lone = cl_lone_scotus_opinions(known)
        for bucket, item in fresh:
            yield bucket, item, id(item) in lone


def cl_name_search_batches(client, query: str):
    """:func:`cl_name_ranked_search`'s results as they come: each pass's
    as-captioned matches when that pass answers, then the filtered whole —
    for :func:`cl_rows_as_they_come`."""
    batches: queue.Queue = queue.Queue()

    def search() -> None:
        whole: list = []
        try:
            whole = cl_name_ranked_search(client, query, on_pass=batches.put)
        except Exception as exc:
            print(f"[cl-name] search failed: {exc}")
        finally:
            batches.put(whole)
            batches.put(None)

    threading.Thread(target=search, daemon=True).start()
    return iter(batches.get, None)
