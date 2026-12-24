"""What the records kept of a case say of it: its court, its parallel
citations, its docket in RECAP, the Supreme Court's own slip opinion."""

from __future__ import annotations

import re
from typing import Optional

import case_law_files
import courtlistener as cl_api
import web_session
from case_matching import NAME_MATCH_MIN, name_match_score
from case_search import cl_item_for_citation, cl_name_search
from citations import reporter_key
from cite_forms import (
    ALL_CITES,
    CAP_SCOTUS_RE,
    CITE_PARSE_RE,
    SCT_CITE_RE,
    US_CITE_RE,
)
from court_catalog import is_federal_court
from court_hints import SCOTUS_COURT_ID
from load_watch import load_step
from printed_record import FOUND_BY, printed_record


def court_for_citation(client, cite: str, name: str = "") -> tuple[str, str]:
    """``(court_id, badge label)`` for a citation whose court a search result
    did not carry — ``("", "")`` when neither source knows it.

    Some results arrive without a court at all: a Federal Appendix citation is
    answered straight from static.case.law, and a Google Scholar hit may name
    no court on its page.  Both sources here are keyed on the citation, so
    neither can drift to a merely similar case.

    A court with an id of the app's own drives the badge's colour and label
    together.  CAP's court usually answers to one; where it does not,
    CourtListener is asked, and failing that CAP's ``name_abbreviation`` is
    already a Bluebook-style label ("4th Cir.", "S.D.N.Y."), good enough to
    show.
    """
    cite = (cite or "").split("@", 1)[0].strip()
    if not cite:
        return "", ""
    printed = printed_record(cite, name, partly=True) or {}
    if printed.get("court_id"):
        return printed["court_id"], ""
    if client is not None:
        try:
            item = cl_item_for_citation(client, cite, name)
        except Exception as exc:
            print(f"[spot-court] CourtListener lookup failed for {cite!r}: {exc}")
            item = None
        cid = str((item or {}).get("court_id") or "").strip().lower()
        if cid:
            return cid, ""
    try:
        data = case_law_files.case_law_metadata(cite) or {}
    except Exception as exc:
        print(f"[spot-court] case.law lookup failed for {cite!r}: {exc}")
        return "", ""
    court = data.get("court")
    if not isinstance(court, dict):
        return "", ""
    label = str(
        court.get("name_abbreviation") or court.get("name") or ""
    ).strip()
    if not label:
        return "", ""
    if CAP_SCOTUS_RE.match(label):
        return "scotus", ""
    return "", label


def caption_in_link(text: str) -> str:
    """The case name in a cited-case hyperlink's text ("Calder v. Bull, 3 Dall.
    386, 388 (1798)" → "Calder v. Bull"), or "" — used to locate the case on
    CourtListener by name when its citation can't be parsed (so a blocked
    Scholar link still falls back).  Only a two-party caption or an "In re" /
    "Ex parte" form is returned, never a bare prose fragment."""
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()
    m = re.search(r",?\s+\d{1,4}\s+[A-Za-z]", t)  # cut at the reporter citation
    if m:
        t = t[:m.start()]
    t = t.strip(" ,;.")
    if re.search(r"\bvs?\.?\b", t, re.IGNORECASE) or re.match(
        r"(?i)(?:in\s+re|ex\s+parte)\b", t
    ):
        return t
    return ""


def gather_all_citations(client, item: dict) -> list[str]:
    """Every citation known for a case: the search-result cite(s) plus the
    cluster record's parallel cites (de-duplicated, HTML-stripped).

    Early Supreme Court results frequently carry only a nominative-reporter
    cite (e.g. "19 How. 393"); the parallel "U.S." cite that locates the
    official PDF lives on the cluster.  Likewise Federal Reporter cases may
    expose only one of several parallel cites.  Trying them all — rather than
    just the first — is what lets the PDF resolver succeed for these.  A
    record that has them all already is not asked about again."""
    out: list[str] = []
    seen: set[str] = set()

    def add(c) -> None:
        c = re.sub(r"<[^>]+>", "", str(c)).strip()
        if c and c not in seen:
            seen.add(c)
            out.append(c)

    raw = item.get("citation", [])
    for c in (raw if isinstance(raw, list) else [raw] if raw else []):
        add(c)
    cluster_id = item.get("cluster_id") or item.get("id")
    if cluster_id and not item.get(ALL_CITES):
        try:
            cr = client.get_cluster(int(cluster_id), fields="citations")
            for c in (cr.get("citations") or []):
                if isinstance(c, str):
                    add(c)
                elif isinstance(c, dict):
                    v, r, p = c.get("volume"), c.get("reporter"), c.get("page")
                    if v and r and p:
                        add(f"{v} {r} {p}")
        except Exception as exc:
            print(f"[resolve] cluster citation fetch failed: {exc}")
    return out


SCOTUS_DOCKET_TOKEN_RE = re.compile(
    r"\b(?:\d{1,3}[-‐-―−]\d{1,5}|\d{1,3}[A-Z]\d{1,5})\b",
    re.IGNORECASE,
)


def scotus_docket_tokens(value: str) -> set[str]:
    normalized = re.sub(r"[-‐-―−]", "-", str(value or ""))
    return {
        re.sub(r"\s+", "", m.group(0)).upper()
        for m in SCOTUS_DOCKET_TOKEN_RE.finditer(normalized)
    }


def docket_number_list(text: str) -> list[str]:
    """The docket numbers a record's docket field gives, each on its own:
    "Nos. 12-3088, 12-3416" → ["12-3088", "12-3416"], "No. 08 Civ.
    1034(SAS)" → ["08 Civ. 1034(SAS)"]."""
    out: list[str] = []
    for piece in re.split(r"\s*[;,]\s*|\s+(?:&|and)\s+", str(text or "")):
        piece = re.sub(r"^\s*(?:Nos?\.|Numbers?|Dkt\.)\s*", "", piece,
                       flags=re.IGNORECASE).strip(" .")
        if re.search(r"\d", piece) and piece not in out:
            out.append(piece)
    return out


def recap_docket_for_case(client, dockets: list, court: str, cite: str,
                          name: str) -> Optional[dict]:
    """A lower federal court case's docket in CourtListener's RECAP archive
    (see courtlistener.find_recap_docket), with its newest filings — or None
    when the archive has none, or the case is no lower federal court's.

    The record an opinion is filed under on CourtListener is not its RECAP
    docket — Floyd v. City of New York's opinion sits on a docket of its own,
    "No. 08 Civ. 1034(SAS)"; the case's PACER docket, 1:08-cv-01034, is
    another — so the docket is found by its number in its court.  Where the
    opinion on hand gives neither, CourtListener's record of the citation
    does."""
    court = (court or "").strip().lower()
    if not (dockets and court) and cite:
        hit = cl_item_for_citation(client, cite, name=name) or {}
        court = court or str(hit.get("court_id") or "").strip().lower()
        dockets = dockets or docket_number_list(
            hit.get("docketNumber") or hit.get("docket_number") or "")
        if not dockets and (hit.get("docket_id") or hit.get("cluster_id")):
            # A record built from the citation lookup's cluster carries no
            # docket number: its docket does.
            docket_id = hit.get("docket_id")
            if not docket_id:
                cluster = client.get_cluster(int(hit["cluster_id"]),
                                             fields="docket_id") or {}
                docket_id = cluster.get("docket_id")
            if docket_id:
                record = client.get_docket(
                    int(docket_id), fields="docket_number,court_id") or {}
                dockets = docket_number_list(record.get("docket_number")
                                              or "")
                court = court or str(record.get("court_id")
                                     or "").strip().lower()
    if (not dockets or not court or court == SCOTUS_COURT_ID
            or not is_federal_court(court)):
        return None
    session = getattr(client, "_session", None)
    for docket in dockets[:3]:
        found = cl_api.find_recap_docket(docket, court, name, session=session)
        if not found:
            continue
        if found.get("docket_id"):
            count, latest = cl_api.recap_docket_documents(
                found["docket_id"], session=session)
            found["document_count"] = count
            found["latest"] = latest
        return found
    return None


def item_docket_text(item: dict) -> str:
    values = [
        item.get("docketNumber"), item.get("docket_number"),
        item.get("docket"), item.get("docket_no"),
    ]
    return " ".join(str(value) for value in values if value)


def scotus_slip_pdf_url(item: dict, cites: list[str]) -> Optional[str]:
    """Official archived slip-opinion PDF for a recent SCOTUS item.

    The archive matcher requires the opinion's exact printed decision date,
    then uses docket, U.S.-Reports citation, or caption to identify the row.
    It is intentionally limited to decisions after 2020 so an old case never
    causes archive probes.
    """
    court = str(item.get("court_id") or item.get("court") or "").lower()
    is_scotus = (
        "scotus" in court
        or any(US_CITE_RE.search(c) or SCT_CITE_RE.search(c) for c in cites)
    )
    if not is_scotus:
        return None
    date_filed = str(
        item.get("dateFiled") or item.get("date_filed") or ""
    )
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", date_filed):
        return None
    year = int(date_filed[:4])
    if year and year <= 2020:
        return None
    docket = item_docket_text(item)
    name = re.sub(
        r"<[^>]+>", "",
        str(item.get("caseName") or item.get("case_name") or ""),
    ).strip()
    try:
        import scotus_recent
        match = scotus_recent.find_slip_opinion(
            name=name,
            docket=docket,
            date_filed=date_filed,
            citations=tuple(cites),
            session=web_session.anon_session,
            name_scorer=name_match_score,
        )
    except Exception as exc:
        print(f"[resolve] Supreme Court slip-opinion lookup failed: {exc}")
        return None
    if match is None:
        return None
    print(
        f"[resolve] using Supreme Court slip opinion "
        f"{match.docket or match.name}: {match.opinion_url}"
    )
    return match.opinion_url


def courtlistener_pdf_fallback_item(
    client, item: dict, cites: list[str],
) -> Optional[dict]:
    """Locate a recent SCOTUS case on CourtListener from sparse Scholar data.

    Citation lookup is exact.  A name lookup is accepted only from the SCOTUS
    court and, when a year/docket is known, must agree with it.
    """
    if client is None:
        return None
    name = re.sub(
        r"<[^>]+>", "",
        str(item.get("caseName") or item.get("case_name") or ""),
    ).strip()
    date_filed = str(
        item.get("dateFiled") or item.get("date_filed") or ""
    )
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_filed):
        return None
    wanted_date = date_filed
    for cite in cites:
        try:
            target = cl_item_for_citation(client, cite, name=name)
        except Exception as exc:
            print(f"[case] CourtListener's record of {cite}: {exc}")
            target = None
        if target:
            target_date = str(
                target.get("dateFiled") or target.get("date_filed") or ""
            )
            if target_date[:10] != wanted_date:
                continue
            return target
    if not name:
        return None
    wanted_dockets = scotus_docket_tokens(item_docket_text(item))
    try:
        candidates = cl_name_search(
            client, name, SCOTUS_COURT_ID,
            page_size=20, limit=20, drop_scotus_orders=False,
        )
    except Exception as exc:
        print(f"[resolve] CourtListener metadata fallback failed: {exc}")
        return None
    rated: list[tuple[int, float, dict]] = []
    for candidate in candidates:
        candidate_name = re.sub(
            r"<[^>]+>", "",
            str(candidate.get("caseName") or candidate.get("case_name") or ""),
        ).strip()
        score = name_match_score(name, candidate_name)
        if score < NAME_MATCH_MIN:
            continue
        candidate_date = str(
            candidate.get("dateFiled") or candidate.get("date_filed") or ""
        )
        if candidate_date[:10] != wanted_date:
            continue
        candidate_dockets = scotus_docket_tokens(
            item_docket_text(candidate)
        )
        if (
            wanted_dockets and candidate_dockets
            and not (wanted_dockets & candidate_dockets)
        ):
            continue
        rated.append((
            1 if wanted_dockets & candidate_dockets else 0,
            score,
            candidate,
        ))
    if not rated:
        return None
    rated.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return rated[0][2]


def with_courtlisteners(client, item: dict) -> dict:
    """*item*, a record made without asking CourtListener (see
    :mod:`printed_record`), with CourtListener's own record of the case added
    where it has one: its text, its scan and its docket are found by that."""
    if (client is None or item.get("cluster_id") or item.get("id")
            or not item.get(FOUND_BY)):
        return item
    cite, name = item[FOUND_BY], str(item.get("caseName") or "")
    load_step(f"Looking {cite} up on CourtListener…")
    try:
        found = cl_item_for_citation(client, cite, name=name) or {}
    except Exception as exc:
        print(f"[printed] CourtListener's record of {cite!r}: {exc}")
        return item
    both = {**item, **{k: v for k, v in found.items() if v}}
    both["citation"] = list(dict.fromkeys(
        [*(item.get("citation") or []), *(found.get("citation") or [])]))
    # What was printed stays: the name and the court it was found by.
    for key in ("caseName", "case_name", "case_name_full", "dateFiled",
                "court_id"):
        if item.get(key):
            both[key] = item[key]
    return both


def cited_case_item(client, cite: str, name: str,
                    known: "Optional[dict]" = None, year: str = "") -> dict:
    """A search-result-shaped record for a cited case, good enough for the
    PDF resolver.  What the index of the Supreme Court's cases or
    static.case.law says is there, when that is certain (see
    printed_record); else CourtListener's own cluster at this citation —
    either carries the court, the decision date and the parallel U.S.
    Reports cite the official scan is keyed on — else the citation and the
    case name alone.  ``known``: the cluster already in
    hand (a CourtListener search result clicked), not looked up again.
    ``year``: the decision's, from the citation's parenthetical, which
    tells a recent decision from the one below it by name (see
    cl_unreported_case)."""
    item: dict = {}
    official = case_law_files.official_series_for(cite, name, year)
    if known and (known.get("cluster_id") or known.get("id")):
        item = dict(known)
    else:
        load_step(f"Looking {cite} up in the reports…")
        item = printed_record(cite, name, year) or {}
    if not item and client is not None:
        load_step(f"Looking {cite} up on CourtListener…")
        # The cite as printed, then — an old nominative it files under
        # another — its official form: "2 Met. 329" is 43 Mass. 329.
        for lookup in (cite, *official):
            try:
                item = dict(cl_item_for_citation(
                    client, lookup, name=name, year=year) or {})
            except Exception as exc:
                print(f"[cite-pdf] CourtListener lookup for "
                      f"{lookup!r}: {exc}")
            if item:
                break
    cites = [str(c) for c in (item.get("citation") or [])]

    def volume_of(c: str) -> tuple:
        m = CITE_PARSE_RE.match(c)
        return (m.group(1), reporter_key(m.group(2))) if m else ()

    # A page inside a case the record already cites in that volume
    # (see cl_case_containing_page) is no citation of its own.
    held = {volume_of(c) for c in cites} - {()}
    # The cite as printed, and — for an old nominative cite — its modern
    # U.S. or Mass. Reports form, which is what the scans are filed under:
    # where the reporter's name could mean two states', the one whose
    # case the name names first (see case_law_files.official_series_for).
    for extra in (cite, *official):
        if extra and extra not in cites and volume_of(extra) not in held:
            cites.append(extra)
    item["citation"] = cites
    if name and not (item.get("caseName") or item.get("case_name")):
        item["caseName"] = name
    return item
