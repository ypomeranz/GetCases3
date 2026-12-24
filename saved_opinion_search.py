"""Searching the opinions saved on this machine, for Spotlight."""

from __future__ import annotations

import re

from bluebook_names import (
    abbreviate_case_name,
    normal_case_caption,
    refine_caption_case,
    simplify_historical_entity_caption,
)
from case_matching import NAME_MATCH_MIN, match_tier, name_match_score
from citations import HAND_TYPED_CITE_RE
from court_catalog import state_of_court
from court_hints import detect_jurisdiction, spotlight_court_priority
from search_ranking import saved_merits_first


def bluebook_saved_opinion_name(db, hit: dict, *,
                                read_text: bool = True) -> str:
    """Put a saved opinion's caption through the app's Bluebook name ladder.

    New database records are already abbreviated, but older/imported JSONL
    rows need not be.  When the full record is available its opinion prose is
    also used to repair ambiguous all-caps/title-case names before abbreviation.

    Reading that prose means expanding the whole opinion — 40 ms a record on
    average, half a second for a long one — and changes one name in
    seventeen.  ``read_text=False`` names the record from its caption alone,
    in a third of a millisecond, for a caller that shows the name now and
    reads the text afterwards (see Spotlight's ``opinion_db_search``).
    """
    raw = re.sub(r"<[^>]+>", "", str(hit.get("name") or "")).strip()
    if not raw:
        return ""
    body = ""
    sid = str(hit.get("scholar_id") or "").strip()
    if sid and read_text:
        try:
            rec = db.get_by_scholar_id(sid) or {}
            body = str(rec.get("text") or "")
        except Exception as exc:
            print(f"[spotlight-db] reading a saved opinion: {exc}")
            body = ""
    try:
        name = refine_caption_case(normal_case_caption(raw), body)
        name = simplify_historical_entity_caption(name, body)
        # The store keeps the court id under "court" (see opinion_db).
        return abbreviate_case_name(
            name, court_state=state_of_court(str(hit.get("court") or "")),
            body_text=body)
    except Exception as exc:
        print(f"[spotlight-db] abbreviating {raw!r}: {exc}")
        return raw


def opinion_db_spotlight_results(db, query: str, limit: int = 3, *,
                                 read_text: bool = True) -> list[dict]:
    """Up to ``limit`` name/court-ranked rows from an already-open opinion DB.

    This deliberately accepts a database object rather than opening one: the
    Spotlight caller uses it only when the application's lazy database load has
    already completed.  Name searches reuse the CourtListener match tiers and
    jurisdiction-hint parser; reporter citations keep the database's exact
    citation lookup order and merely receive the court tie-break.

    A match on a frequent party name alone (tier 0) does not count here — see
    the filter below.

    Each row's ``name`` is its Bluebook name and ``stored_name`` the name as
    saved; ``read_text=False`` names the rows without reading their opinions
    (see :func:`bluebook_saved_opinion_name`).
    """
    q = re.sub(r"\s+", " ", query or "").strip()
    if not q or db is None:
        return []

    juris = detect_jurisdiction(q)
    name_query = juris[1] if juris and juris[1] else q
    allowed_courts = set(juris[0].split()) if juris else set()
    is_cite = bool(HAND_TYPED_CITE_RE.search(q))
    try:
        if is_cite:
            candidates = db.find(q)
        else:
            candidates = db.search_names(name_query, max(60, limit * 20))
    except Exception as exc:
        print(f"[spotlight-db] search failed for {q!r}: {exc}")
        return []

    scored: list[tuple[int, float, int, str, dict]] = []
    for hit in candidates:
        court_id = str(hit.get("court") or "").strip().lower()
        if allowed_courts and court_id not in allowed_courts:
            continue
        cand_name = str(hit.get("name") or "")
        if is_cite:
            tier, score = 3, 1.0
        else:
            tier = match_tier(name_query, cand_name)
            score = name_match_score(name_query, cand_name)
            # Tier 0 — the only party that matched is a frequent name (a
            # state, "United States", a generic government plaintiff) — is
            # dropped outright here, not kept as a last-resort filler the way
            # the wider search keeps it.  Spotlight shows three rows beside
            # live results, and a shelf of unrelated "United States v. …" is
            # worse than a short list: nothing else in the query matched.
            if tier < 1 or score < NAME_MATCH_MIN:
                continue
        scored.append((
            tier, score, spotlight_court_priority(court_id),
            str(hit.get("year") or ""), hit,
        ))

    if not is_cite and scored:
        best_tier = max(row[0] for row in scored)
        scored = [row for row in scored if row[0] == best_tier]
    scored.sort(key=lambda row: (row[0], row[1], row[2], row[3]),
                reverse=True)
    ranked = saved_merits_first([row[-1] for row in scored])

    out: list[dict] = []
    for hit in ranked[:limit]:
        saved = dict(hit)
        saved["stored_name"] = str(hit.get("name") or "")
        saved["name"] = bluebook_saved_opinion_name(
            db, saved, read_text=read_text)
        out.append(saved)
    return out
