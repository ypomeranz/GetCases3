"""Build ``parallel_cites.tsv.gz``: where static.case.law has the cases cited
to reporters it did not scan, for :mod:`parallel_cites`.

    python tools/build_opinion_numbers.py fetch 2026-09-30   # hours
    python tools/build_parallel_cites.py

The first reads the files CourtListener publishes of all it has; this takes
its citations and its cases' dates from them.  A citation is listed where
static.case.law has no volumes of its reporter from the year of the decision,
and has of another the case is cited to: a state's own reports before West's.
One that more than one case is found at, by CourtListener's account, is left
out unless they are at one place in the other reporter too.
"""

from __future__ import annotations

import gzip
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_opinion_numbers as courtlistener  # noqa: E402
import case_law_reporters  # noqa: E402
import parallel_cites  # noqa: E402
from case_law_files import (  # noqa: E402
    names_two_books,
    slugify_reporter,
    static_case_law_url,
)
from cite_forms import (  # noqa: E402
    NOISE_CITE_RE,
    NONSTANDARD_CITE_RE,
    official_series_cites,
)
from opinion_numbers import key_of  # noqa: E402
from scholar_cases import CASE_LAW_WEST_SLUG_RE  # noqa: E402

OUT = courtlistener.scotus.ROOT / parallel_cites.FILENAME
_SHARES = 6


class _Reporters(dict):
    """Of each reporter CourtListener cites, its key, static.case.law's name
    for it and whether it is West's; () where it is no reporter of cases."""

    def __missing__(self, reporter: str) -> tuple:
        cite = f"1 {reporter} 1"
        key = key_of(cite)
        self[reporter] = found = () if (
            not key or not reporter.isascii() or NOISE_CITE_RE.search(cite)
            or NONSTANDARD_CITE_RE.search(cite)
            or not static_case_law_url(cite)) else (
                key[0], slugify_reporter(reporter),
                bool(CASE_LAW_WEST_SLUG_RE.match(slugify_reporter(reporter))))
        return found


def _cases():
    """CourtListener's cases, each with its citations: a share of them at a
    time, for there are millions."""
    for share in range(_SHARES):
        rows = [(int(row[3]), *row[:3]) for row
                in courtlistener._rows("citations")
                if int(row[3]) % _SHARES == share]
        rows.sort()
        for cluster, cites in groupby(rows, key=lambda row: row[0]):
            yield cluster, [row[1:] for row in cites]


def build() -> int:
    years = {int(row[0]): int(row[1][:4]) for row
             in courtlistener._rows("opinion-clusters") if row[1][:4].isdigit()}
    reporters, why, cases = _Reporters(), Counter(), {}
    for cluster, cites in _cases():
        year = years.get(cluster)
        held, lacked = [], []
        for volume, reporter, page in cites:
            said = reporters[reporter]
            if not said or not (volume.isdigit() and page.isdigit()):
                continue
            key, slug, west = said
            if case_law_reporters.covers(slug, year):
                held.append((west, reporter, int(volume), int(page)))
            else:
                lacked.append((key, volume, int(page), reporter))
        for key, volume, page, reporter in lacked:
            cite = f"{volume} {reporter} {page}"
            if not held:
                why["nowhere at static.case.law"] += 1
            elif official_series_cites(cite) or names_two_books(cite):
                why["an old reporter's name"] += 1
            else:
                cases.setdefault((key, volume, page), set()).add(min(held)[1:])
    one = {key: next(iter(found)) for key, found in cases.items()
           if len(found) == 1}
    why["of several cases"] = len(cases) - len(one)
    text = parallel_cites.written(one)
    # mtime 0: the same list is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(text.encode("ascii"), 9, mtime=0))
    print(f"{len(one)} citations; left out: {dict(why)}; "
          f"{OUT.stat().st_size / 1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(build() if len(sys.argv) == 1 else __doc__)
