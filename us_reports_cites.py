"""The U.S. Reports citation of a case known only by another reporter's.

CourtListener is asked first, then Google Scholar's parallel citations, then
the later opinions that cite the case.
"""

from __future__ import annotations

import datetime as _dt
import html as _html
import re
import urllib.parse
from typing import Optional

import case_law_files
import case_name_usage
import decision_year
import scotus_index
from case_matching import (
    is_common_party,
    is_the_named_case,
    NAME_MATCH_MIN,
    name_match_score,
    name_parties,
    name_tokens,
    party_overlap,
)
from case_search import cases_bearing_citation, cl_item_for_citation
from cite_forms import SCT_CITE_RE, US_CITE_RE, normalized_us_cite
from court_hints import SCOTUS_COURT_ID
from opinion_numbers import opinion_numbers


def cases_beginning_at(client, cite: str) -> list[dict]:
    """The different cases that begin at *cite*, for the reader to choose
    among where nothing said which and nothing opened: CourtListener's (see
    :func:`cases_bearing_citation`) and the ones static.case.law's volume
    lists on the page, each case once — ``{"name", "year"}``, with ``url``,
    its scan, where static.case.law has it."""
    cite = (cite or "").split("@", 1)[0].strip()
    cases = (list(cases_bearing_citation(client, cite))
             if client is not None and cite else [])
    page: list = []
    for form in ([cite, *case_law_files.official_series_for(cite)] if cite else []):
        try:
            page = case_law_files.case_law_page_cases(normalized_us_cite(form) or form)
        except Exception as exc:
            print(f"[case.law] listing the cases at {form!r} failed: {exc}")
            page = []
        if page:
            break
    for opinion in page:
        name = case_law_files.case_law_opinion_name(opinion) or opinion.name
        if not name:
            continue
        known = next((case for case in cases
                      if is_the_named_case(name, case["name"])
                      or is_the_named_case(case["name"], name)), None)
        if known is not None:
            known.setdefault("url", opinion.url)
        else:
            cases.append({"name": name, "year": "", "url": opinion.url})
    return cases


def us_reports_cite_via_courtlistener(
    client, cites: list[str]
) -> Optional[str]:
    """The U.S. Reports parallel cite ("410 U.S. 113") for a SCOTUS opinion that
    only carries a Supreme Court Reporter ("S. Ct.") cite, looked up on
    CourtListener; ``None`` when a U.S. cite is already present, there's no
    S. Ct. cite to resolve, or CourtListener knows no U.S. parallel.

    Google Scholar frequently prints only the S. Ct. cite for a Supreme Court
    case ("93 S. Ct. 705", no "410 U.S. 113"), which leaves the official-PDF
    paths — all keyed on the U.S. Reports cite — with nothing to work from.
    CourtListener's citation-lookup resolves the S. Ct. cite to the cluster that
    bears it (via :func:`cl_item_for_citation`, which only accepts a cluster
    whose own citations include the one asked for), and that cluster's parallel
    citations carry the U.S. cite.  Returning it lets the caller pull the
    official opinion scan behind the "PDF" button.  The index of the Court's
    cases on this machine is asked first."""
    # A U.S. Reports cite is already in hand — the PDF paths can use it directly.
    if any(US_CITE_RE.search(c) for c in cites):
        return None
    indexed = next(filter(None, map(scotus_index.us_cite, cites)), "")
    if indexed:
        return indexed
    if client is None:
        return None
    sct = next((c for c in cites if SCT_CITE_RE.search(c)), None)
    if not sct:
        return None
    try:
        item = cl_item_for_citation(client, sct)
    except Exception as exc:
        print(f"[resolve] S. Ct. -> U.S. lookup failed for {sct!r}: {exc}")
        return None
    for c in (item or {}).get("citation") or []:
        m = US_CITE_RE.search(re.sub(r"<[^>]+>", "", str(c)))
        if m:
            return f"{m.group(1)} U.S. {m.group(2)}"
    return None


def more_than_four_years_old(
    item: dict, today: Optional[_dt.date] = None,
) -> bool:
    """Whether *item* was decided strictly more than four years ago.

    A complete filing date is preferred.  A bare year is usable only when even
    December 31 of that year is beyond the cutoff, which keeps a case near the
    four-year boundary out of this comparatively expensive fallback.
    """
    current = today or _dt.date.today()
    try:
        cutoff = current.replace(year=current.year - 4)
    except ValueError:  # February 29
        cutoff = current.replace(year=current.year - 4, day=28)
    raw = str(
        item.get("dateFiled") or item.get("date_filed")
        or item.get("decision_date") or item.get("year") or ""
    ).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw[:10]):
            return _dt.date.fromisoformat(raw[:10]) < cutoff
        if re.fullmatch(r"\d{4}", raw):
            return _dt.date(int(raw), 12, 31) < cutoff
    except ValueError:
        pass
    return False


def us_reports_cite_from_scholar_parallel(
    fetcher, case_name: str, sct_cite: str,
) -> Optional[str]:
    """Inspect the initial Google Scholar results page for a parallel U.S. cite.

    The result must itself bear the requested S. Ct. cite and have a close case
    name.  The snippet is deliberately excluded because it can quote unrelated
    authorities; Scholar prints a result's parallel citations in its title or
    green byline.
    """
    if fetcher is None or not case_name or not sct_cite:
        return None
    clean_name = re.sub(r"<[^>]+>", " ", case_name)
    clean_name = re.sub(r"\s+", " ", clean_name).strip()
    query = f'{clean_name} "{sct_cite}"'
    try:
        results = fetcher.search_cases(
            query,
            limit=10,
            courts={SCOTUS_COURT_ID},
            allow_db_fallback=False,
        )
    except Exception as exc:
        print(f"[resolve] Google Scholar parallel-cite search failed: {exc}")
        return None
    for result in results:
        title = re.sub(r"<[^>]+>", " ", str(getattr(result, "title", "") or ""))
        source = re.sub(r"<[^>]+>", " ", str(getattr(result, "source", "") or ""))
        try:
            from google_scholar import bears_citation

            bears_sct = bears_citation(result, sct_cite)
        except Exception:
            bears_sct = bool(
                SCT_CITE_RE.search(f"{title} ; {source}")
                and re.sub(r"\s+", "", sct_cite).lower()
                in re.sub(r"\s+", "", f"{title} ; {source}").lower()
            )
        if not bears_sct:
            continue
        if name_match_score(clean_name, title) < NAME_MATCH_MIN:
            continue
        us_cite = normalized_us_cite(f"{title} ; {source}")
        if us_cite:
            print(
                f"[resolve] Google Scholar parallel cite for "
                f"{sct_cite}: {us_cite}"
            )
            return us_cite
    return None


OPINION_API_ID_RE = re.compile(r"/opinions/(\d+)/?")


def opinion_api_id(value) -> Optional[int]:
    """An opinion API id from an integer, record, or API URL."""
    if isinstance(value, dict):
        value = value.get("id") or value.get("resource_uri") or value.get("url")
    try:
        if isinstance(value, int) or str(value).isdigit():
            return int(value)
    except (TypeError, ValueError):
        return None
    match = OPINION_API_ID_RE.search(str(value or ""))
    return int(match.group(1)) if match else None


def cited_opinion_ids(
    client, item: dict, case_name: str, sct_cite: str,
) -> list[int]:
    """Opinion ids for the target cluster, for CourtListener's ``cites`` field."""
    ids: list[int] = []

    def add(value) -> None:
        opinion_id = opinion_api_id(value)
        if opinion_id is not None and opinion_id not in ids:
            ids.append(opinion_id)

    opinions = item.get("opinions") or []
    if isinstance(opinions, dict):
        opinions = [opinions]
    # Combined/lead opinions are the citation-graph target most often.  Keep
    # every writing as a fallback because some citations point to a separate
    # lead opinion rather than the cluster's combined document.
    type_priority = {
        "combined-opinion": 0, "010combined": 0,
        "lead-opinion": 1, "020lead": 1,
        "unanimous-opinion": 2, "plurality-opinion": 3,
    }
    for opinion in sorted(
        (op for op in opinions if isinstance(op, dict)),
        key=lambda op: type_priority.get(str(op.get("type") or ""), 9),
    ):
        add(opinion)

    cited = item.get("citation") or []
    known = opinion_numbers(
        [sct_cite, *(cited if isinstance(cited, list) else [cited])])
    if known:
        for number in known:
            add(number)
        return ids

    cluster_id = item.get("cluster_id")
    if not cluster_id:
        try:
            matched = cl_item_for_citation(client, sct_cite, name=case_name)
        except Exception as exc:
            print(f"[us-reports] CourtListener's record of {sct_cite}: {exc}")
            matched = None
        cluster_id = (matched or {}).get("cluster_id")
    if cluster_id:
        try:
            cluster = client.get_cluster(
                int(cluster_id), fields="sub_opinions",
            )
            for opinion in cluster.get("sub_opinions") or []:
                add(opinion)
        except Exception as exc:
            print(
                f"[resolve] citing-opinion target cluster fetch failed: {exc}"
            )
    return ids


def ejectment_usage_form(client, cite: str, item: dict, names,
                         case_name: str) -> Optional[str]:
    """The form of an ejectment party (see ejectment_case_names) the
    opinions citing the case use, or None to keep the caption's.  Asked of
    CourtListener once per case; the answer is kept (case_name_usage).  A
    case CourtListener cannot find, or a search that fails, is asked about
    again next time."""
    key = case_name_usage.cache_key(cite, names)
    known = case_name_usage.remembered_form(key)
    if known is not None:
        return known or None
    try:
        ids = cited_opinion_ids(client, item, case_name, cite)
        if not ids:
            return None
        form, counts = case_name_usage.most_cited_form(client, names, ids)
    except Exception as exc:
        print(f"[name-usage] CourtListener lookup failed for {cite!r}: {exc}")
        return None
    print(f"[name-usage] {cite}: {counts} -> {form or names.default}")
    case_name_usage.remember_form(key, form, counts)
    return form


def citing_decision_year(client, cite: str, item: dict, case_name: str,
                         given: str, court: str) -> tuple[str, dict]:
    """``(year, counts)``: the decision year the opinions of *court* citing
    its case give it, where the year its source gives (*given*) may be its
    term's (see decision_year.citing_sample_year), and how many gave each
    candidate year.  ("", {}) when they settle none, or CourtListener
    cannot find the case or fails.  Worker thread."""
    if not court:
        return "", {}
    try:
        ids = cited_opinion_ids(client, item, case_name, cite)
        if not ids:
            return "", {}
        year, counts = decision_year.citing_sample_year(
            client, cite, ids, given, court=court)
    except Exception as exc:
        print(f"[decision-year] citing opinions for {cite!r} failed: {exc}")
        return "", {}
    print(f"[decision-year] {cite}: citing opinions {counts} -> "
          f"{year or 'unsettled'}")
    return year, counts


def target_name_near_citation(
    text: str, cite_start: int, case_name: str,
) -> bool:
    """Whether a short-form target name appears just before a reporter cite."""
    context = text[max(0, cite_start - 180):cite_start]
    # A semicolon separates authorities in a citation string; a target name on
    # its left cannot identify the U.S. cite belonging to the case on its right.
    context = context.rsplit(";", 1)[-1]
    context_tokens = set(name_tokens(context))
    parties = name_parties(case_name)
    if not parties or not context_tokens:
        return False
    distinctive = [party for party in parties if not is_common_party(party)]
    if distinctive:
        return any(
            party_overlap(party, context_tokens) >= 0.6
            for party in distinctive
        )
    return all(
        party_overlap(party, context_tokens) >= 0.6 for party in parties
    )


def us_reports_cite_in_citing_text(
    text: str, case_name: str, sct_cite: str,
) -> Optional[str]:
    """Recover the target's U.S. cite from one later citing opinion.

    A parallel citation beside the exact S. Ct. cite is strongest.  Later
    opinions often drop the S. Ct. reporter entirely, so a U.S. cite preceded
    by a recognizable short form of the target case name is also accepted.
    """
    plain = _html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    plain = re.sub(r"\s+", " ", plain)
    sct_match = SCT_CITE_RE.search(sct_cite or "")
    target_sct = (
        (sct_match.group(0) if sct_match else sct_cite).strip()
    )
    target_sct_key = re.sub(r"[\W_]+", "", target_sct).lower()
    sct_occurrences = [
        match for match in SCT_CITE_RE.finditer(plain)
        if re.sub(r"[\W_]+", "", match.group(0)).lower() == target_sct_key
    ]
    us_occurrences = list(US_CITE_RE.finditer(plain))

    for sct in sct_occurrences:
        nearby: list[tuple[int, re.Match]] = []
        for us in us_occurrences:
            if us.end() <= sct.start():
                gap = plain[us.end():sct.start()]
            elif sct.end() <= us.start():
                gap = plain[sct.end():us.start()]
            else:
                gap = ""
            distance = min(
                abs(us.end() - sct.start()),
                abs(sct.end() - us.start()),
            )
            if distance <= 220 and ";" not in gap:
                nearby.append((distance, us))
        if nearby:
            match = min(nearby, key=lambda row: row[0])[1]
            return f"{match.group(1)} U.S. {match.group(2)}"

    for us in us_occurrences:
        if target_name_near_citation(plain, us.start(), case_name):
            return f"{us.group(1)} U.S. {us.group(2)}"
    return None


def result_opinion_ids(
    result: dict, target_ids: set[int],
) -> list[int]:
    """Citing sub-opinions in a CourtListener search result, best first."""
    matching: list[int] = []
    other: list[int] = []
    opinions = result.get("opinions") or []
    if isinstance(opinions, dict):
        opinions = [opinions]
    for opinion in opinions:
        if not isinstance(opinion, dict):
            continue
        opinion_id = opinion_api_id(opinion)
        if opinion_id is None:
            continue
        raw_cites = opinion.get("cites") or []
        cited = {
            int(value) for value in raw_cites
            if str(value).isdigit()
        }
        bucket = matching if cited & target_ids else other
        if opinion_id not in bucket:
            bucket.append(opinion_id)
    return matching + other


def next_search_cursor(next_url: str) -> Optional[str]:
    """Cursor query value from a CourtListener search response's next URL."""
    if not next_url:
        return None
    parsed = urllib.parse.urlparse(next_url)
    return urllib.parse.parse_qs(parsed.query).get("cursor", [None])[0]


def us_reports_cite_from_citing_opinions(
    client, item: dict, case_name: str, sct_cite: str, *,
    batch_size: int = 10, limit: int = 50,
) -> Optional[str]:
    """Check at most 50 CourtListener citing cases, ten at a time.

    The citation graph is queried through the search API's ``cites`` field.
    Within every ten-result page, the most recent case is loaded first.  Each
    full citing opinion is inspected until it supplies the target's U.S.
    Reports citation, or five pages / 50 unique citing cases are exhausted.
    """
    if client is None or not case_name or not sct_cite:
        return None
    target_ids = cited_opinion_ids(client, item, case_name, sct_cite)
    if not target_ids:
        return None
    target_set = set(target_ids)
    terms = [f"cites:{opinion_id}" for opinion_id in target_ids]
    query = terms[0] if len(terms) == 1 else f"({' OR '.join(terms)})"
    cursor = None
    seen_cursors: set[str] = set()
    seen_results: set[str] = set()
    checked = 0

    while checked < limit:
        try:
            data = client.search(
                query,
                type="o",
                cursor=cursor,
                page_size=batch_size,
                extra={"order_by": "dateFiled desc"},
            )
        except Exception as exc:
            print(f"[resolve] CourtListener citing-opinion search failed: {exc}")
            return None
        batch = list(data.get("results") or [])[:batch_size]
        batch.sort(
            key=lambda result: str(
                result.get("dateFiled") or result.get("date_filed") or ""
            ),
            reverse=True,
        )
        for result in batch:
            result_key = str(
                result.get("cluster_id") or result.get("id")
                or tuple(result_opinion_ids(result, target_set))
            )
            if result_key in seen_results:
                continue
            seen_results.add(result_key)
            checked += 1
            for opinion_id in result_opinion_ids(result, target_set):
                try:
                    text = client.get_opinion_text(opinion_id)
                except Exception as exc:
                    print(
                        f"[resolve] citing opinion {opinion_id} fetch failed: "
                        f"{exc}"
                    )
                    continue
                us_cite = us_reports_cite_in_citing_text(
                    text, case_name, sct_cite,
                )
                if us_cite:
                    print(
                        f"[resolve] citing opinion {opinion_id} supplied "
                        f"{sct_cite} -> {us_cite}"
                    )
                    return us_cite
            if checked >= limit:
                break
        next_cursor = next_search_cursor(str(data.get("next") or ""))
        if (
            checked >= limit or not batch or not next_cursor
            or next_cursor in seen_cursors
        ):
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return None


def late_scotus_us_reports_cite(
    client, fetcher, item: dict, cites: list[str], *,
    today: Optional[_dt.date] = None,
) -> Optional[str]:
    """Run the expensive old-SCOTUS citation fallback in its required order."""
    if any(US_CITE_RE.search(cite) for cite in cites):
        return None
    sct_cite = next(
        (cite for cite in cites if SCT_CITE_RE.search(cite)), None,
    )
    if not sct_cite or not more_than_four_years_old(item, today=today):
        return None
    case_name = re.sub(
        r"<[^>]+>", " ",
        str(item.get("caseName") or item.get("case_name") or ""),
    )
    case_name = re.sub(r"\s+", " ", case_name).strip()
    if not case_name:
        return None
    scholar_cite = us_reports_cite_from_scholar_parallel(
        fetcher, case_name, sct_cite,
    )
    if scholar_cite:
        return scholar_cite
    return us_reports_cite_from_citing_opinions(
        client, item, case_name, sct_cite,
    )
