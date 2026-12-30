"""Build ``opinion_numbers.tsv.gz``: the numbers CourtListener has the opinions
of the listed cases by, for :mod:`opinion_numbers`.

    python tools/build_opinion_numbers.py fetch 2026-09-30   # hours
    python tools/build_opinion_numbers.py build

The first reads three of the files CourtListener publishes of all it has
(https://www.courtlistener.com/help/api/bulk-data/), of the day named: its
citations, its cases, and its opinions — 55 GB, which are read as they come
and not kept.  What the list needs of each goes into ``_opinions_build`` (not
tracked).  lbzip2, where there is one, unpacks them on every processor.

The cases are those of the three indexes the app ships.  One is left out where
its citation is also another's there, or where CourtListener has a case at it
that goes by another name or year: the app then asks.  Where it has the one
case twice, as it does many, the opinions of both are listed, for some of the
cases citing it cite the one and some the other — and so where it has the one
at the case's U.S. citation and the other at its S. Ct., which only the app's
index says are one case.
"""

from __future__ import annotations

import bz2
import csv
import gzip
import io
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_scotus_index as scotus  # noqa: E402  (puts the app on the path)
import opinion_numbers  # noqa: E402
from appeals_index import REPORTERS as APPEALS  # noqa: E402
from case_matching import (  # noqa: E402
    match_tier,
    names_a_consolidated_case,
)

RAW = scotus.ROOT / "_opinions_build"
OUT = scotus.ROOT / opinion_numbers.FILENAME
BULK = ("https://com-courtlistener-storage.s3-us-west-2.amazonaws.com/"
        "bulk-data/{}-{}.csv.bz2")
#: What is kept of each file.
FILES = {
    "citations": ("volume", "reporter", "page", "cluster_id"),
    "opinion-clusters": ("id", "date_filed", "case_name", "case_name_full"),
    "opinions": ("id", "type", "cluster_id"),
}


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def fetch(day: str) -> int:
    csv.field_size_limit(1 << 30)
    RAW.mkdir(exist_ok=True)
    for name, columns in FILES.items():
        part, path = RAW / f"{name}.part", RAW / f"{name}.tsv"
        if path.exists():
            continue
        curl = subprocess.Popen(
            ["curl", "-sSf", "--retry", "9", BULK.format(name, day)],
            stdout=subprocess.PIPE)
        if shutil.which("lbzip2"):
            plain = subprocess.Popen(["lbzip2", "-dc"], stdin=curl.stdout,
                                     stdout=subprocess.PIPE).stdout
        else:
            plain = bz2.open(curl.stdout)
        rows = csv.reader(io.TextIOWrapper(plain, encoding="utf-8",
                                           errors="replace", newline=""),
                          escapechar="\\", doublequote=False)
        header = next(rows)
        places = [header.index(column) for column in columns]
        with part.open("w", encoding="utf-8") as out:
            for row in rows:
                out.write("\t".join(" ".join(row[i].split())
                                    for i in places) + "\n")
        if curl.wait():
            return curl.returncode
        part.rename(path)
        print(f"{name}: {path.stat().st_size / 1e6:.0f} MB")
    return 0


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def _rows(name: str):
    with (RAW / f"{name}.tsv").open(encoding="utf-8") as lines:
        for line in lines:
            yield line.rstrip("\n").split("\t")


def _index(name: str) -> "list[str]":
    with gzip.open(scotus.ROOT / f"{name}_index.tsv.gz", "rt",
                   encoding="utf-8") as lines:
        return lines.read().splitlines()


def listed() -> "list[tuple[str, str, list]]":
    """The cases of the indexes: ``(name, year, citations)``."""
    cases = []
    for line in _index("scotus"):
        vol, page, date, _kind, _cited, name, others = line.split("\t")[:7]
        cases.append((name, date[:4], [f"{vol} U.S. {page}",
                                       *filter(None, others.split(";"))]))
    for line in _index("appeals"):
        name, vol, reporter, page, _court, year = line.split("\t")
        cases.append((name, year, [f"{vol} {APPEALS[reporter]} {page}"]))
    for line in _index("states")[1:]:
        name, cites, _court, year = line.split("\t")
        cases.append((name, year, cites.split(";")))
    return cases


def _letters(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _is(case: tuple, record: list) -> bool:
    """Whether a listed *case* is the one CourtListener has a *record* of."""
    name, year, _cites = case
    filed, held, full = record
    held = held or full
    return (not filed or abs(int(filed[:4]) - int(year)) <= 1) and (
        _letters(name) == _letters(held)            # "In re S.H.", "In Re SH"
        or max(match_tier(name, held), match_tier(held, name)) >= 1
        or names_a_consolidated_case(name, full))


def build() -> int:
    cases = listed()
    at = defaultdict(list)          # the listed cases at each citation
    for i, (_name, _year, cites) in enumerate(cases):
        for cite in cites:
            key = opinion_numbers.key_of(cite)
            if key:
                at[key].append(i)
    keys: dict = {}
    clusters = defaultdict(set)     # CourtListener's
    for vol, reporter, page, cluster in _rows("citations"):
        if reporter not in keys:
            keys[reporter] = opinion_numbers.key_of(f"1 {reporter} 1")
        known = keys[reporter]
        if known and (known[0], vol, page) in at:
            clusters[known[0], vol, page].add(cluster)
    wanted = {cluster for some in clusters.values() for cluster in some}
    records = {row[0]: row[1:] for row in _rows("opinion-clusters")
               if row[0] in wanted}
    opinions = defaultdict(list)
    for number, _kind, cluster in _rows("opinions"):
        if cluster in wanted:
            opinions[cluster].append(int(number))

    why, good = Counter(), defaultdict(list)    # each case's own citations
    for key, places in at.items():
        found = clusters.get(key, ())
        numbers = sorted({n for cluster in found for n in opinions[cluster]})
        if len(places) > 1:
            why["more than one listed there"] += 1
        elif not all(cluster in records for cluster in found) or not numbers:
            why["not at CourtListener"] += 1
        elif not all(_is(cases[places[0]], records[c]) for c in found):
            why["another there"] += 1
        else:
            why["listed twice" if len(found) > 1 else "listed"] += 1
            good[places[0]].append((key, numbers))
    volumes = defaultdict(dict)
    for some in good.values():
        numbers = sorted({n for _key, few in some for n in few})
        why["with another citation's"] += sum(
            len(few) < len(numbers) for _key, few in some)
        for (reporter, vol, page), _few in some:
            volumes[reporter, int(vol)][int(page)] = numbers
    text = opinion_numbers.written(volumes)
    # mtime 0: the same list is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(text.encode("ascii"), 9, mtime=0))
    print(f"{len(cases)} cases, {len(at)} citations:", dict(why),
          f"{OUT.stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "fetch":
        sys.exit(fetch(sys.argv[2]))
    if sys.argv[1:] == ["build"]:
        sys.exit(build())
    sys.exit(__doc__)
