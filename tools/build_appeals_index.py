"""Build ``appeals_index.tsv.gz``: the published opinions of the federal courts
of appeals — name, citation, court and year — for :mod:`appeals_index`.

    python tools/build_appeals_index.py crawl           # Harvard's lists
    python tools/build_appeals_index.py recent          # CourtListener's
    python tools/build_appeals_index.py build           # write the index

Both crawls keep what they fetch in ``_appeals_build/raw`` (not tracked) and
skip what is there; delete the latest ``cl-*.json`` to bring the index up to
date.  The second uses the API token the app has saved, and about 1,500 of the
account's requests.  The sources:

* static.case.law's list of cases for each volume of the Federal Reporter, to
  935 F.3d (2019);
* CourtListener's search for each volume since.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_scotus_index as scotus  # noqa: E402  (puts the app on the path)
import appeals_index  # noqa: E402

RAW = scotus.ROOT / "_appeals_build" / "raw"
OUT = scotus.ROOT / "appeals_index.tsv.gz"
REPORTERS = ("f", "f2d", "f3d")

#: CourtListener's name for the courts with no number.
COURTS = {"D.C. Cir": "cadc", "Fed. Cir": "cafc", "C.C.P.A": "ccpa",
          "Temp. Emer. Ct. App": "tecoa"}
#: The volumes of F.3d that static.case.law does not have.
LAST_F3D = range(936, 1000)


def _save(path: Path, data) -> None:
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    scratch.replace(path)


def _fetched(jobs) -> int:
    """Do each of *jobs* — ``(name, what returns its data)`` — not yet done;
    whether any failed."""
    def one(job) -> str:
        path = RAW / f"{job[0]}.json"
        if path.exists():
            return ""
        for attempt in range(4):
            try:
                _save(path, job[1]())
                return ""
            except Exception as exc:
                error = f"{job[0]}: {type(exc).__name__} {exc}"
                time.sleep(2 * attempt + 1)
        return error

    RAW.mkdir(parents=True, exist_ok=True)
    jobs = list(jobs)
    with ThreadPoolExecutor(4) as pool:
        errors = [error for error in pool.map(one, jobs) if error]
    print(f"{len(jobs)} files, {len(errors)} failed", *errors, sep="\n  ")
    return bool(errors)


def crawl() -> int:
    import requests

    session = requests.Session()
    session.headers["User-Agent"] = scotus.USER_AGENT

    def listed(path: str):
        r = session.get(f"{scotus.CASE_LAW}/{path}", timeout=90)
        r.raise_for_status()
        return r.json()

    def volume(slug: str, vol: str) -> list:
        return [{**scotus._reduce(case),
                 "court": (case.get("court") or {}).get("name_abbreviation")}
                for case in listed(f"{slug}/{vol}/CasesMetadata.json")]

    return _fetched(
        (f"{slug}-{vol}", lambda slug=slug, vol=vol: volume(slug, vol))
        for slug in REPORTERS
        for vol in sorted({v["volume_folder"] for v in
                           listed(f"{slug}/VolumesMetadata.json")}))


def recent() -> int:
    import app_settings
    from courtlistener import CourtListenerClient
    from search_ranking import courtlistener_search_pages

    client = CourtListenerClient(app_settings.load_config()["api_token"])

    def volume(cite: str) -> list:
        """What CourtListener has in the volume *cite* names."""
        found = []
        for page, _done, _exhausted in courtlistener_search_pages(
                client, f'citation:("{cite}")', max_results=None,
                extra={"order_by": "dateFiled asc"}):
            for item in page["results"]:
                cites = [c for c in item.get("citation") or []
                         if c.startswith(f"{cite} ")]
                if cites:
                    found.append({
                        "name": item.get("caseName") or "", "cites": cites,
                        "full": item.get("caseNameFull") or "",
                        "date": item.get("dateFiled") or "",
                        "court": item.get("court_id") or "",
                        "status": item.get("status") or "",
                        "cited": item.get("citeCount") or 0})
        return found

    # F.4th is still being published: its last volume is the one before the
    # first empty one.
    last = 1
    while client.search(f'citation:("{last + 10} F.4th")')["count"]:
        last += 10
    while client.search(f'citation:("{last + 1} F.4th")')["count"]:
        last += 1
    print(f"F.4th runs to volume {last}")
    cites = [f"{n} F.3d" for n in LAST_F3D]
    cites += [f"{n} F.4th" for n in range(1, last + 1)]
    return _fetched((f"cl-{cite.replace(' ', '-')}",
                     lambda cite=cite: volume(cite)) for cite in cites)


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def _court(name: str) -> str:
    """CourtListener's id for a court of appeals as static.case.law names it
    ("2nd Cir.", "3d. Cir."), or "" for any other."""
    name = (name or "").rstrip(".")
    m = re.fullmatch(r"(\d+)(?:st|n?d|r?d|th)\.? Cir", name)
    return f"ca{int(m.group(1))}" if m else COURTS.get(name, "")


def _tidied(title: str) -> str:
    """A case's title without what is not its name: "(ORDER)"; the second
    title of an appeal, "In re Grand Jury Investigation. Appeal of U.S."; the
    letter at which CourtListener cut a long one off."""
    title = re.sub(r"\s*[(\[][^)\]]*\b(?:ORDER|OPINION)\b[^)\]]*[)\]]", "",
                   title, flags=re.IGNORECASE)
    title = re.sub(r"(?<=[\w)])[.,]\s*Appeals? of\b.*$", "", title,
                   flags=re.IGNORECASE)
    title = re.sub(r"\s+v\.?$", "", re.sub(r" V\. ", " v. ", title))
    if " v. " not in title:
        title = re.sub(r"^(?:In re )?(?:In )?(?:the )?"
                       r"(?:Matter|Application|Petition) of (?:the )?",
                       "In re ", title, flags=re.IGNORECASE)
    if len(title) > 40:
        title = re.sub(r"(?<=\w\w),? [A-Z]$", "", title)
    return title


def _row(name: str, caption: str, cite: str, date: str, court: str,
         cited: float) -> "dict | None":
    vol, reporter, page = re.fullmatch(
        r"(\d+) (\S.*?) (\d+)", cite).groups()
    code = re.sub(r"[^a-z0-9]", "", reporter.lower())
    name, caption = _tidied(name), _tidied(caption)
    name = scotus.bluebook_name(name, caption or name, cite)
    if not name or code not in appeals_index.REPORTERS:
        return None
    return {"at": (code, int(vol), int(page)), "year": date[:4],
            "court": court, "name": name, "cited": cited}


def harvard_rows(path: Path) -> "list[dict]":
    rows = []
    for case in json.loads(path.read_text("utf-8")):
        court = _court(case["court"])
        cite = next((c for c in case["cites"] if re.fullmatch(
            r"\d+ F\.(?: ?[23]d)? \d+", c)), "")
        if (court and cite and case["words"] >= scotus.WRITING_WORDS
                and case["name"]):
            rows.append(_row(case["abbr"], case["name"], cite, case["date"],
                             court, case["rank"]))
    return [row for row in rows if row]


def courtlistener_rows(path: Path) -> "list[dict]":
    rows = []
    for case in json.loads(path.read_text("utf-8")):
        if case["court"].startswith("ca") and case["name"]:
            row = _row(html.unescape(case["name"]), "", case["cites"][0],
                       case["date"], case["court"], case["cited"])
            rows += [row] if row else []
    # The same decision can be there twice, named a little differently.
    rows.sort(key=lambda row: -row["cited"])
    kept: list = []
    for row in rows:
        if not any(row["at"] == other["at"]
                   and scotus._name_words(row["name"])
                   & scotus._name_words(other["name"]) for other in kept):
            kept.append(row)
    return kept


def _place(rows: "list[dict]") -> None:
    """How much each is cited, as its place among *rows*, from 0 to 1: the
    two sources count differently."""
    rows.sort(key=lambda row: row["cited"])
    for i, row in enumerate(rows):
        row["place"] = i / len(rows)


def build() -> int:
    with ProcessPoolExecutor(6) as pool:
        old, new = ([row for part in pool.map(read, sorted(RAW.glob(which)),
                                              chunksize=16) for row in part]
                    for read, which in ((harvard_rows, "f*.json"),
                                        (courtlistener_rows, "cl-*.json")))
    _place(old)
    _place(new)
    # The most cited first: appeals_index suggests them in this order.
    rows = sorted(old + new, key=lambda row: (
        -round(row["place"], 3), row["at"], row["name"]))
    lines = list(dict.fromkeys(
        "\t".join((row["name"], str(row["at"][1]), row["at"][0],
                   str(row["at"][2]), row["court"], row["year"]))
        for row in rows))
    # mtime 0: the same index is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(
        ("\n".join(lines) + "\n").encode("utf-8"), 9, mtime=0))
    print(f"{len(old)} + {len(new)} opinions, {len(lines)} listed, "
          f"{OUT.stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    steps = {"crawl": crawl, "recent": recent, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    sys.exit(steps[sys.argv[1]]())
