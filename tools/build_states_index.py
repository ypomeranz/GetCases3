"""Build ``states_index.tsv.gz``: the state courts' most cited opinions — name,
citations, court and year — for :mod:`states_index`.

    python tools/build_states_index.py crawl    # Harvard's lists
    python tools/build_states_index.py build    # write the index

The crawl fetches static.case.law's list of cases for each volume of the
states' reports and of the regional reporters, some 32,000 of them, a gigabyte
or two as they come over the wire.  What the index needs of each is kept in
``_states_build/raw`` (not tracked), and what is there is not fetched again.

Of some four million opinions in them the index lists half a million, most of
them the states' highest courts': those most cited, by the PageRank that
static.case.law gives, with something allowed the longer ones and those that
lead their own decade.  By citations alone a good many that are taught in every
law school are left out: Katko v. Briney, Varnum v. Brien.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_scotus_index as scotus  # noqa: E402  (puts the app on the path)
import court_catalog  # noqa: E402
from build_appeals_index import _tidied  # noqa: E402
from cite_forms import bluebook_reporter_spelling  # noqa: E402

RAW = scotus.ROOT / "_states_build" / "raw"
OUT = scotus.ROOT / "states_index.tsv.gz"

#: What static.case.law calls the jurisdictions that are not a state's.
NOT_STATES = {"U.S.", "Tribal Jurisdictions", "Regional"}
#: How many opinions of the states' highest courts are listed, and of others.
HIGHEST, OTHERS = 430_000, 80_000
#: The share of cases cited less than one that may be listed, at the least.
CITED = 0.5


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _reduce(case: dict) -> dict:
    court = case.get("court") or {}
    return {**scotus._reduce(case), "id": case.get("id"),
            "court": court.get("name") or "",
            "court_abbr": court.get("name_abbreviation") or "",
            "state": (case.get("jurisdiction") or {}).get("name") or "",
            "raw_rank": ((case.get("analysis") or {}).get("pagerank")
                         or {}).get("raw") or 0}


def crawl() -> int:
    import requests

    local = threading.local()

    def listed(path: str):
        if not hasattr(local, "session"):
            local.session = requests.Session()
            local.session.headers["User-Agent"] = scotus.USER_AGENT
        for attempt in range(5):
            try:
                r = local.session.get(f"{scotus.CASE_LAW}/{path}", timeout=60)
                r.raise_for_status()
                return r.json()
            except (OSError, ValueError):
                if attempt == 4:
                    raise
                time.sleep(2 * attempt + 1)

    def volumes(slug: str) -> "list[tuple[str, str]]":
        return [(slug, vol) for vol in sorted({
            v["volume_folder"] for v in
            listed(f"{slug}/VolumesMetadata.json")})]

    def fetch(volume: "tuple[str, str]") -> str:
        slug, vol = volume
        path = RAW / slug / f"{vol}.json.gz"
        if path.exists():
            return ""
        try:
            cases = [_reduce(case) for case in
                     listed(f"{slug}/{vol}/CasesMetadata.json")]
        except Exception as exc:
            return f"{slug}/{vol}: {type(exc).__name__} {exc}"
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".tmp")
        scratch.write_bytes(gzip.compress(
            json.dumps(cases, ensure_ascii=False).encode("utf-8"), 6))
        scratch.replace(path)
        return ""

    slugs = [r["slug"] for r in listed("ReportersMetadata.json")
             if any(j["name"] not in NOT_STATES for j in r["jurisdictions"])]
    with ThreadPoolExecutor(8) as pool:
        wanted = [v for of_one in pool.map(volumes, slugs) for v in of_one]
        print(f"{len(slugs)} reporters, {len(wanted)} volumes", flush=True)
        errors, began = [], time.time()
        for n, error in enumerate(pool.map(fetch, wanted), 1):
            errors += [error] if error else []
            if n % 1000 == 0:
                print(f"{n} in {time.time() - began:.0f} s", flush=True)
    print(f"{len(errors)} failed", *errors, sep="\n  ")
    return bool(errors)


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------

#: The states' highest courts, with those from which few appeals lay or whose
#: opinions are cited as much: the courts of criminal appeals of Texas and
#: Oklahoma, Delaware's Chancery, New Jersey's old Court of Errors and Appeals.
_HIGHEST = {courts[0][0] for _state, courts in court_catalog.STATE_COURTS} | {
    "texcrimapp", "oklacrimapp", "delch", "njeanda"}
#: Courts the app knows by the name of the one that took their place.
_SUCCESSORS = {"Cal. Dist. Ct. App.": "calctapp", "Ind. App.": "indctapp",
               "Tex. Civ. App.": "texapp", "Tex. Ct. Civ. App.": "texapp"}
_COURTS: dict = {}
#: Reporters by other names static.case.law gives them.
_REPORTERS = {"Pac.": "P.", "Pac. Rep.": "P.", "Sou.": "So.", "Hun.": "Hun",
              "Hun,": "Hun", "Misc. Rep.": "Misc.",
              "Pa. Super. Ct.": "Pa. Super.", "State Reptr.": "State Rptr."}


def _court(abbr: str, name: str, year: str) -> str:
    """CourtListener's id for a court, or the court as the Bluebook
    abbreviates it where the app knows no id for it."""
    if abbr == "Ky. Ct. App." and year < "1976":
        return "ky"         # the highest court, until there was another
    if (abbr, name) not in _COURTS:
        ids = (_SUCCESSORS.get(abbr, ""), court_catalog.court_id_named(abbr),
               court_catalog.court_id_named(
                   court_catalog.bluebook_court_from_name(name) or ""))
        _COURTS[abbr, name] = next(
            (i for i in ids if i in court_catalog.COURT_BLUEBOOK), abbr)
    return _COURTS[abbr, name]


def candidates(path: Path) -> "tuple[Counter, list[dict]]":
    """How many opinions of each decade a volume has, by whether they are a
    highest court's, and those of them cited enough to be listed."""
    seen, found = Counter(), []
    for case in json.loads(gzip.decompress(path.read_bytes())):
        if (case["words"] < scotus.WRITING_WORDS or not case["name"]
                or case["state"] in NOT_STATES):
            continue
        court = _court(case["court_abbr"], case["court"], case["date"][:4])
        if court in court_catalog._FEDERAL_COURT_IDS:
            continue
        highest = court in _HIGHEST or (
            court == "nysupct" and case["date"] < "1848")
        kind = (highest, case["date"][:3])
        seen[kind] += 1
        if case["rank"] >= CITED:
            found.append({
                "kind": kind, "court": court, "year": case["date"][:4],
                "rank": case["rank"], "words": case["words"], "abbr": case["abbr"],
                "caption": case["name"][:400], "state": case["state"],
                "cites": case["cites"]})
    return seen, found


def chosen(cases: "list[dict]", seen: Counter) -> "list[dict]":
    """Those of *cases* to be listed, the likeliest to be meant first: the most
    cited, of all and of their own decade, the longer counting for more."""
    cases.sort(key=lambda case: -case["rank"])
    before: Counter = Counter()
    for case in cases:
        kind = case["kind"]
        case["score"] = (case["rank"] - before[kind] / seen[kind] / 2
                         + 0.15 * math.log2(case["words"] / 1000))
        before[kind] += 1
    best = sorted(cases, key=lambda case: -case["score"])
    highest = [case for case in best if case["kind"][0]][:HIGHEST]
    others = [case for case in best if not case["kind"][0]][:OTHERS]
    return sorted(highest + others, key=lambda case: -case["score"])


def _cites(case: dict) -> "list[str]":
    """A case's citations to reports, as the Bluebook spells them: first its
    own state's, "60 Mass. 117" before "6 Cush. 117", then the regional
    reporter's, and last a neutral one, "2003 MT 12"."""
    cites = []
    for cite in case["cites"]:
        cite = re.sub(r"\s+", " ", cite).strip()
        if (re.fullmatch(r"\d{1,4} [A-Z][^\t;]*? \d{1,5}", cite)
                and not re.search(r"LEXIS| WL ", cite)):
            volume, reporter, page = re.fullmatch(
                r"(\d+) (.+) (\d+)", cite).groups()
            reporter = re.sub(r"\.(?=\d)", ". ", reporter)
            if re.search(r"[A-Z]\. \dd$", reporter):    # "S.W.2d", "So. 2d"
                reporter = re.sub(r"(?<=[A-Z]\.) (?=\dd$)", "", reporter)
            cites.append(bluebook_reporter_spelling(
                f"{volume} {_REPORTERS.get(reporter, reporter)} {page}",
                case["court"]))

    def place(cite: str) -> int:
        reporter = cite.split(" ", 1)[1]
        if re.match(r"[A-Z]{2}\b", reporter):
            return 3
        if re.match(r"N\.Y\.S\.|Cal\. Rptr|(?:A|P|So|[NS]\.[EW])\. ?(?:\d|$)",
                    reporter):
            return 2
        return 0 if reporter.startswith(case["state"]) else 1

    return sorted(dict.fromkeys(cites), key=place)


def _title(title: str) -> str:
    """A case's title, without the second an appeal can have: "In re Fulton's
    Estate. Hood & Co.'s Appeal"."""
    title = _tidied(title)
    if not re.search(r"\sv[s.]", title, re.IGNORECASE):
        title = re.sub(r"(?<=[A-Za-z'’]{4})"
                       r"(?<!(?i:corp))(?<!(?i:bros))(?<!(?i:assn))"
                       r"\.\s+(?=[A-Z]).*", "", title,
                       flags=re.DOTALL)
    return title


def line(case: dict) -> "tuple | None":
    """What the index has of a case: its name, citations, court and year."""
    cites = _cites(case)
    if not cites or not re.fullmatch(r"\d{4}", case["year"]):
        return None
    name = scotus.bluebook_name(
        _title(case["abbr"]), _title(case["caption"]), *cites,
        court_state=court_catalog.state_of_court(
            case["court"], case["court"]))
    name = re.sub(r"\s+", " ", name or "").strip()
    if " v. " in name:
        name = re.sub(r"^(?:Claim|Matter|Appeal|Petition) of (?:the )?", "",
                      name)
    return (name, cites, case["court"], case["year"]) if name else None


def _once(rows: "list[tuple]") -> "list[tuple]":
    """*rows* with a case that is in two reports there once, with the
    citations of both."""
    at: dict = defaultdict(list)
    kept: list = []
    for row in rows:
        name, cites, court, _year = row
        words = scotus._name_words(name)
        same = next((other for cite in cites for other in at[cite]
                     if other[2] == court
                     and words & scotus._name_words(other[0])), None)
        if same is None:
            kept.append(same := row)
        else:
            same[1].extend(c for c in cites if c not in same[1])
        for cite in cites:
            at[cite].append(same)
    return kept


def build() -> int:
    began = time.time()
    seen, cases = Counter(), []
    with ProcessPoolExecutor(8) as pool:
        for some, found in pool.map(candidates, sorted(RAW.glob("*/*.gz")),
                                    chunksize=64):
            seen += some
            cases += found
        listed = chosen(cases, seen)
        print(f"{sum(seen.values())} opinions, {len(listed)} chosen, in "
              f"{time.time() - began:.0f} s", flush=True)
        rows = _once([row for row in pool.map(line, listed, chunksize=2000)
                      if row])
    reporters = Counter(re.sub(r"^\d+ | \d+$", "", cite)
                        for _name, cites, _court_id, _year in rows
                        for cite in cites)
    # A misprint is no reporter.
    known = {reporter for reporter, n in reporters.items() if n >= 10}
    for _name, cites, _court_id, _year in rows:
        cites[:] = [cite for cite in cites if re.sub(
            r"^\d+ | \d+$", "", cite) in known] or cites[:1]
        known.add(re.sub(r"^\d+ | \d+$", "", cites[0]))
    lines = ["\t".join(reporter for reporter, _n in reporters.most_common()
                       if reporter in known)]
    lines += dict.fromkeys(
        "\t".join((name, ";".join(cites), court, year))
        for name, cites, court, year in rows)
    # mtime 0: the same index is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(
        ("\n".join(lines) + "\n").encode("utf-8"), 9, mtime=0))
    print(f"{len(lines) - 1} listed, {len(reporters)} reporters, "
          f"{OUT.stat().st_size / 1e6:.2f} MB, in "
          f"{time.time() - began:.0f} s")
    return 0


if __name__ == "__main__":
    steps = {"crawl": crawl, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    sys.exit(steps[sys.argv[1]]())
