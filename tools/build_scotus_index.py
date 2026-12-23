"""Build ``scotus_index.tsv.gz``: every Supreme Court opinion's name, citations
and date, for :mod:`scotus_index`.

    python tools/build_scotus_index.py crawl    # fetch what is not yet fetched
    python tools/build_scotus_index.py build    # write the index

The crawl keeps what it fetches in ``_scotus_build/raw`` (not tracked) and
skips what is already there; delete ``court-*.json`` to refresh the latest
Terms.  Sources, all public:

* static.case.law's list of cases for each volume of the U.S. Reports
  (1–572, to June 2014) and of the Supreme Court Reporter (134–140);
* GovInfo's metadata for volumes 569–582 (2013–2017);
* the Court's own table of each Term's opinions from October Term 2017;
* the Court's "Dates of Decisions" for volumes 2–107, whose reports give only
  the term, with the short titles the Reporter of Decisions recommends.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bluebook_names  # noqa: E402

RAW = ROOT / "_scotus_build" / "raw"
OUT = ROOT / "scotus_index.tsv.gz"
USER_AGENT = "GetCases/1.0 (legal research tool)"

CASE_LAW = "https://static.case.law"
GOVINFO = "https://www.govinfo.gov/metadata/pkg/USREPORTS-{vol}/mods.xml"
DATES = "https://www.supremecourt.gov/opinions/datesofdecisions.pdf"
SCT_VOLUMES = range(134, 141)
GOVINFO_VOLUMES = range(569, 583)
FIRST_COURT_TERM = 17

#: Words of text above which an entry the Supreme Court Database does not
#: list is a writing — an opinion respecting an order, or in chambers —
#: rather than a line of an order list.
WRITING_WORDS = 150
#: The page a volume's in-chambers opinions start at.
IN_CHAMBERS_PAGE = 1301

OPINION, SEPARATE, CHAMBERS = "o", "s", "c"


# ---------------------------------------------------------------------------
# Crawl
# ---------------------------------------------------------------------------

def _reduce(case: dict) -> dict:
    """What the index needs of a static.case.law record."""
    analysis = case.get("analysis") or {}
    return {
        "name": case.get("name") or "",
        "abbr": case.get("name_abbreviation") or "",
        "date": case.get("decision_date") or "",
        "docket": case.get("docket_number") or "",
        "first": case.get("first_page") or "",
        "cites": [c.get("cite") or "" for c in case.get("citations") or []],
        "words": analysis.get("word_count") or 0,
        "rank": (analysis.get("pagerank") or {}).get("percentile") or 0,
    }


def crawl() -> int:
    import requests

    import scotus_recent

    RAW.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    def get(url: str, kind: str):
        for attempt in range(4):
            try:
                r = session.get(url, timeout=90)
                r.raise_for_status()
                if kind not in r.headers.get("content-type", ""):
                    raise ValueError(f"not {kind}")
                return r
            except Exception as exc:
                error = exc
                time.sleep(2 * attempt + 1)
        raise error

    def save(name: str, fetch) -> str:
        """Keep what *fetch* returns; "" or what went wrong."""
        out = RAW / name
        if out.exists():
            return ""
        try:
            text = fetch()
        except Exception as exc:
            return f"{name}: {type(exc).__name__} {exc}"
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(text if isinstance(text, bytes)
                        else text.encode("utf-8"))
        tmp.replace(out)
        return ""

    def case_law(slug: str, vol: str) -> str:
        cases = get(f"{CASE_LAW}/{slug}/{vol}/CasesMetadata.json", "json")
        return json.dumps([_reduce(c) for c in cases.json()],
                          ensure_ascii=False)

    def court_term(term: int) -> str:
        rows = scotus_recent.fetch_term_opinions(term)
        return json.dumps([r.to_dict() for r in rows], ensure_ascii=False)

    volumes = get(f"{CASE_LAW}/us/VolumesMetadata.json", "json").json()
    jobs = [(f"cap-{v}.json", lambda v=v: case_law("us", v))
            for v in sorted({x["volume_folder"] for x in volumes})]
    jobs += [(f"sct-{v}.json", lambda v=v: case_law("s-ct", str(v)))
             for v in SCT_VOLUMES]
    jobs += [(f"gov-{v}.xml",
              lambda v=v: get(GOVINFO.format(vol=v), "xml").text)
             for v in GOVINFO_VOLUMES]
    jobs += [(f"court-{t}.json", lambda t=t: court_term(t))
             for t in range(FIRST_COURT_TERM,
                            scotus_recent.current_term() + 1)]
    jobs.append(("datesofdecisions.pdf", lambda: get(DATES, "pdf").content))
    with ThreadPoolExecutor(5) as pool:
        errors = [e for e in pool.map(lambda job: save(*job), jobs) if e]
    print(f"{len(jobs)} files, {len(errors)} failed")
    for error in errors:
        print(" ", error)
    return bool(errors)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

#: What static.case.law's short name leaves off the end of a party that is
#: part of its name: "Central Railroad [Co.]", "Marine Ins. [Co. of
#: Alexandria]", "United Mine Workers [of Am.]".
_NAME_GOES_ON_RE = re.compile(
    r"^(?: (?:Co|Corp|Inc|Ltd)\.(?: of [^,]+)?| of Am\.)$")
#: … and off its front: "[North] Dakota", "[Le] Breton".
_NAME_STARTS_RE = re.compile(
    r"^(?:(?:North|South|East|West|New|N\.|S\.|E\.|W\.|Le|La|Los|Las|De|Du|"
    r"Del|Van|Von|Der|Den|San|Santa|Saint|St\.|El) ?)+$", re.IGNORECASE)


def _party(short: str, full: str) -> str:
    """The party *short*, with what *full* shows to belong to its name."""
    if re.fullmatch(r"[A-Z]{2,6}", full):
        return full     # "Nat'l Lab. Rels. Bd.", abbreviated before: NLRB
    if full.startswith(short) and _NAME_GOES_ON_RE.match(full[len(short):]):
        return full
    if full.endswith(short) and _NAME_STARTS_RE.match(
            full[:-len(short)].rstrip()):
        return full
    return short


#: Names no source has right, by volume and page.
CORRECTIONS = {
    (573, 513): "NLRB v. Noel Canning",
}


def bluebook_name(short: str, caption: str, *cites: str) -> str:
    """The case's name as the Bluebook cites it.

    static.case.law's *short* name has the parties' offices, given names and
    companions off, and so reads better than its *caption* — but it takes
    too much of some: "Dakota v. United States", "Keels v. Central
    Railroad".  Each is abbreviated by the app's own rules, and the caption
    gives a party back what the short name lost of it."""
    group = bluebook_names.group_case_name(*cites)
    if group:
        return group
    short, caption = short.replace("’", "'"), caption.replace("’", "'")
    full = bluebook_names.abbreviate_case_name(
        bluebook_names.normal_case_caption(caption or short))
    name = bluebook_names.abbreviate_case_name(short) if short else full
    ours, theirs = name.split(" v. "), full.split(" v. ")
    if len(ours) == len(theirs) == 2:
        name = " v. ".join(_party(a, b) for a, b in zip(ours, theirs))
    elif len(theirs) == 2 or full.startswith("In re "):
        name = full     # "Savage, Petitioner" is In re Savage, not Savage
    return bluebook_names.settled_case_name(name, *cites) or name


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

_CITE_RE = re.compile(r"^(\d+) ([A-Z][\w. ]*?) (\d+)$")
_KEPT_REPORTERS = {"S. Ct.", "L. Ed.", "L. Ed. 2d"}


def _parallels(cites: "list[str]", vol: int) -> "list[str]":
    """The Supreme Court Reporter and Lawyers' Edition citations of a case in
    volume *vol*.  (The early reporters' own, "1 Cranch 137", follow from the
    volume: see scotus_index.)  The Lawyers' Edition began its second series
    with 352 U.S., which static.case.law's list does not always keep to."""
    kept = []
    for cite in cites:
        m = _CITE_RE.match(cite)
        if not m or m.group(2) not in _KEPT_REPORTERS:
            continue
        reporter = m.group(2)
        if reporter.startswith("L. Ed."):
            reporter = "L. Ed. 2d" if vol >= 352 else "L. Ed."
        cite = f"{m.group(1)} {reporter} {m.group(3)}"
        if cite not in kept:
            kept.append(cite)
    return kept


_DATE_LINE_RE = re.compile(r"^(\d+)n?\s+(\S.*?)\s*\.{2,}")
_DATE_RE = re.compile(
    r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s*"
    r"(\d{1,2}),\s*(1[78]\d\d)\s*$")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug", "Sept",
           "Oct", "Nov", "Dec")


def _short_title(title: str) -> str:
    """A title of the Court's list, in full: the row of dots after it took
    the period of a last "Co.", and it cuts "Railroad" to "R."."""
    title = re.sub(r"\bR\. (?=Co\b)", "Railroad ", title)
    return re.sub(r"\b(Co|Bros|Corp|Ins|Bank of U\.S)$", r"\1.", title)


def decided_dates(path: Path) -> "dict[int, list[tuple[int, str, str]]]":
    """The Court's list of decisions: volume -> (page, short title, date)."""
    import pypdfium2

    listed: dict = defaultdict(list)
    pdf = pypdfium2.PdfDocument(str(path))
    vol = 0
    for i in range(len(pdf)):
        for line in pdf[i].get_textpage().get_text_bounded().splitlines():
            line = line.strip()
            head = re.match(r"(\d+)\s+U\.\s?S\.\s+Reports", line)
            if head:
                vol = int(head.group(1))
                continue
            entry, date = _DATE_LINE_RE.match(line), _DATE_RE.search(line)
            if vol and entry and date:
                month = _MONTHS.index(date.group(1)) + 1
                listed[vol].append((
                    int(entry.group(1)),
                    _short_title(entry.group(2)),
                    f"{date.group(3)}-{month:02}-{int(date.group(2)):02}"))
    return listed


def settle_early_cases(records: "list[dict]", listed: dict) -> None:
    """Date and name the cases of volumes 2–107 as the Court's list does."""
    for r in records:
        near = [e for e in listed.get(r["vol"], ())
                if abs(e[0] - r["page"]) <= 2]
        if not near:
            continue
        want = _name_words(r["caption"])
        page, title, date = max(near, key=lambda e: (
            len(want & _name_words(e[1])), -abs(e[0] - r["page"])))
        alike = bool(want & _name_words(title))
        # A group's name need share no word with its first case's caption:
        # the Slaughter-House Cases are Butchers' Benevolent Ass'n v. ….
        if alike or (page == r["page"] and "Case" in title):
            r["date"] = date
            r["name"] = bluebook_name(
                title, title, f"{r['vol']} U.S. {r['page']}")


def _docket(text: str) -> str:
    """ "Nos. 13–1041; 13–1052." → "13-1041, 13-1052"."""
    numbers = re.findall(r"\d+[-‐-―]\d+|\bA-?\d+|\b\d+,? Orig|\b\d+\b", text)
    return ", ".join(re.sub(r"[‐-―]", "-", n) for n in numbers[:4])


def _record(vol, page, date, name, kind, cites, docket, words, rank,
            caption) -> dict:
    return {"vol": int(vol), "page": int(page), "date": date, "name": name,
            "kind": kind, "cites": cites, "docket": docket, "words": words,
            "rank": rank, "caption": re.sub(r"\s+", " ", caption).strip()}


def _cited_page(case: dict, vol: int) -> int:
    """The page a case is cited at: its citation's, for the "first page" of
    an early volume can be the page of a reprint (Capron v. Van Noorden, 6
    U.S. 127, is listed as beginning at 71)."""
    for cite in case["cites"]:
        m = re.match(rf"{vol} U\.S\. (\d+)$", cite)
        if m:
            return int(m.group(1))
    return int(case["first"]) if case["first"].isdigit() else 0


def _kind(case: dict, vol: int) -> str:
    """What a static.case.law record is, or "" for a line of an order list."""
    if any(c.startswith("SCDB") for c in case["cites"]):
        return OPINION
    if vol <= 4:
        return ""       # Dallas's Pennsylvania and circuit court cases
    dockets = max(1, case["docket"].count(";") + 1)
    if vol <= 90 or (vol < 569 and _parallels(case["cites"], vol)
                     and case["words"] >= WRITING_WORDS):
        return OPINION
    if case["words"] / dockets < WRITING_WORDS:
        return ""
    return (CHAMBERS if _cited_page(case, vol) >= IN_CHAMBERS_PAGE
            else SEPARATE)


def volume_records(path: Path) -> "list[dict]":
    """The writings in one volume of static.case.law's U.S. Reports."""
    vol = int(path.stem.split("-")[1])
    records = []
    for case in json.loads(path.read_text(encoding="utf-8")):
        page = _cited_page(case, vol)
        if not page or not case["name"]:
            continue
        kind = _kind(case, vol)
        if not kind:
            continue
        cites = _parallels(case["cites"], vol)
        records.append(_record(
            vol, page, case["date"],
            bluebook_name(case["abbr"], case["name"], f"{vol} U.S. {page}"),
            kind, cites, _docket(case["docket"]), case["words"],
            case["rank"], case["name"]))
    return records


def _tag(name: str, block: str) -> str:
    m = re.search(rf"<{name}>(.*?)</{name}>", block, re.DOTALL)
    return html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""


def _name_words(name: str) -> "set[str]":
    return {w for w in re.findall(r"[a-z]{3,}", name.lower())
            if w not in {"the", "united", "states", "inc", "petitioner",
                         "petitioners"}}


def _best_match(name: str, candidates: "list[dict]") -> "dict | None":
    """The candidate (of the same day) that is the case *name*."""
    want = _name_words(name)
    scored = [(len(want & _name_words(c["name"])), c["words"], i)
              for i, c in enumerate(candidates)]
    best = max(scored, default=(0, 0, -1))
    return candidates[best[2]] if best[0] else None


def govinfo_records(by_date: dict) -> "list[dict]":
    """Volumes 569–582 as GovInfo lists them, with the Supreme Court
    Reporter's record of the case for its docket and parallel citations."""
    records = []
    for vol in GOVINFO_VOLUMES:
        text = (RAW / f"gov-{vol}.xml").read_text(encoding="utf-8")
        for block in re.split(r'(?=<relatedItem type="constituent")', text)[1:]:
            page = _tag("accessId", block).rsplit("-", 1)[-1]
            if _tag("granuleClass", block) != "CASE" or not page.isdigit():
                continue
            title = re.sub(r",\s*\d+ U\.\s?S\..*$", "", _tag("title", block))
            title = re.sub(r"^Per curiam:\s*", "", title, flags=re.IGNORECASE)
            date = _tag("decisionDate", block)
            twin = _best_match(title, by_date.get(date, [])) or {}
            records.append(_record(
                vol, page, date,
                bluebook_name(twin.get("abbr") or "", title,
                              f"{vol} U.S. {page}"),
                OPINION, _parallels(twin.get("cites", []), vol),
                _docket(twin.get("docket", "")), twin.get("words", 0),
                twin.get("rank", 0), title))
    return records


def court_records(by_date: dict) -> "list[dict]":
    """October Term 2017 on, as the Court's own tables list them.  A case
    whose page is not settled has none, and is left to scotus_recent."""
    records = []
    for path in sorted(RAW.glob("court-*.json")):
        for row in json.loads(path.read_text(encoding="utf-8")):
            m = re.match(r"(\d+) U\. ?S\. (\d+)$", row["citation"])
            if not m:
                continue
            vol = int(m.group(1))
            twin = _best_match(row["name"], by_date.get(row["date"], [])) or {}
            records.append(_record(
                vol, m.group(2), row["date"],
                bluebook_name("", row["name"], f"{vol} U.S. {m.group(2)}"),
                OPINION, _parallels(twin.get("cites", []), vol), row["docket"],
                twin.get("words", 0), twin.get("rank", 0), row["name"]))
    return records


def _rank_centiles(records: "list[dict]") -> None:
    """Replace each record's rank — static.case.law's percentile among all
    American cases, bunched at the top for the Court's — with its place
    among these, 0 to 999.  One too new to have been ranked gets a middling
    place."""
    ranked = sorted((r for r in records if r["rank"]),
                    key=lambda r: r["rank"])
    for i, r in enumerate(ranked):
        r["place"] = 1 + 998 * i // max(1, len(ranked) - 1)
    for r in records:
        r["rank"] = r.pop("place", 500 if r["vol"] >= 569 else 0)


def build() -> int:
    paths = [p for p in RAW.glob("cap-*.json")
             if int(p.stem.split("-")[1]) not in GOVINFO_VOLUMES]
    with ProcessPoolExecutor(6) as pool:
        records = [r for part in pool.map(volume_records, paths, chunksize=8)
                   for r in part]
    by_date: dict = defaultdict(list)
    for path in RAW.glob("sct-*.json"):
        for case in json.loads(path.read_text(encoding="utf-8")):
            if case["words"] >= WRITING_WORDS:
                by_date[case["date"]].append(case)
    settle_early_cases(records, decided_dates(RAW / "datesofdecisions.pdf"))
    records += govinfo_records(by_date) + court_records(by_date)
    for r in records:
        r["name"] = CORRECTIONS.get((r["vol"], r["page"]), r["name"])
    _rank_centiles(records)
    records.sort(key=lambda r: (r["vol"], r["page"], -r["words"]))

    lines, seen = [], set()
    for r in records:
        key = (r["vol"], r["page"], r["name"])
        if key in seen:
            continue
        seen.add(key)
        caption = r["caption"] if r["caption"] != r["name"] else ""
        lines.append("\t".join((
            str(r["vol"]), str(r["page"]), r["date"], r["kind"],
            str(r["rank"]), r["name"], ";".join(r["cites"]), r["docket"],
            caption)))
    blob = ("\n".join(lines) + "\n").encode("utf-8")
    # mtime 0: the same index is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(blob, 9, mtime=0))
    print(f"{len(lines)} cases, {OUT.stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    steps = {"crawl": crawl, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    sys.exit(steps[sys.argv[1]]())
