"""Where static.case.law has a case cited to a reporter it did not scan.

It has New York's cases by the Appellate Division Reports and not by the New
York Supplement, Massachusetts's by the Massachusetts Reports and not by the
first North Eastern (see case_law_reporters), and an opinion may cite either
alone.  ``parallel_cites.tsv.gz`` (built by ``tools/build_parallel_cites.py``
from CourtListener's citations) has, for a citation it lacks, the same case's
to a reporter it holds.  Nothing is asked of anyone.

The first line is the reporters it holds.  A line after it is a volume of one
it lacks: the reporter (citations.reporter_key), the volume, and for each case
its page, counted from the last one's, and its other citation — the reporter's
place in the first line, the volume and the page, or, in the volume of the last
to that reporter, "+" and the page counted from that one's.
"""

from __future__ import annotations

import functools

from opinion_numbers import key_of, line_starting

FILENAME = "parallel_cites.tsv.gz"


def written(cases: dict) -> str:
    """The file's text: *cases* are ``{(reporter, volume, page): (reporter,
    volume, page)}``, the first reporter by its key and the second as it is
    cited."""
    held = sorted({other[0] for other in cases.values()})
    places = {reporter: i for i, reporter in enumerate(held)}
    lines, volume, before, last = ["\t".join(held)], None, 0, {}
    for (reporter, number, page), (other, its, at) in sorted(cases.items()):
        if (reporter, number) != volume:
            volume, before, last = (reporter, number), 0, {}
            lines.append(f"{reporter}\t{number}\t")
        there = last.get(other)
        place = f"+{at - there[1]}" if there and (
            there[0] == its and there[1] <= at) else f":{its}:{at}"
        last[other] = its, at
        lines[-1] += f"{page - before};{places[other]}{place} "
        before = page
    return "\n".join(line.rstrip(" ") for line in lines) + "\n"


@functools.lru_cache(maxsize=1)
def _held() -> "list[str]":
    return line_starting(FILENAME, "").split("\t")


@functools.lru_cache(maxsize=16)
def _volume(reporter: str, volume: str) -> "dict[int, str]":
    """The other citations of the cases of a volume, by page."""
    start = f"{reporter}\t{volume}\t"
    cases, page, last = {}, 0, {}
    for case in line_starting(FILENAME, start)[len(start):].split():
        step, _, other = case.partition(";")
        page += int(step)
        if "+" in other:
            place, _, more = other.partition("+")
            its, at = last[place][0], last[place][1] + int(more)
        else:
            place, its, at = other.split(":")
        last[place] = its, int(at)
        cases[page] = f"{_held()[int(place)]}\t{its}\t{at}"
    return cases


def parallel_cite(cite: str) -> str:
    """The citation static.case.law has the case at *cite* by — "154 A.D.2d
    456" — or "" where it is not known, or *cite* may do itself."""
    key = key_of(str(cite or ""))
    if not key:
        return ""
    reporter, volume, page = _volume(key[0], key[1]).get(
        int(key[2]), "\t\t").split("\t")
    return f"{volume} {reporter} {page}" if reporter else ""
