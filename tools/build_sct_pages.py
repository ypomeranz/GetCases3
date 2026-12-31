"""Build ``tools/sct_pages.tsv``: the S. Ct. pages of the Supreme Court's cases
since volume 569 of the U.S. Reports, which the Court's own tables do not give
and most others have its recent cases by.

    python tools/build_sct_pages.py fetch 2026-09-30 130   # an hour or two
    python tools/build_sct_pages.py build
    python tools/build_scotus_index.py pages               # puts them in

The first reads, of the files CourtListener publishes of all it has
(https://www.courtlistener.com/help/api/bulk-data/), its citations and as many
stretches of its opinions as are named, of 440: those with the most opinions
of late years, by a sample of each.  What is around every S. Ct. citation in
them goes into ``_sct_build`` (not tracked).

A page is had from CourtListener's record of a case with both citations; from
later opinions that cite a case by both, or by its name and the S. Ct. page
alone ("606 U.S. ___, 146 S. Ct. 1 (2025)"), most of them agreeing; and from
the opinions saved in ``data/``, which print the day they were decided.
"""

from __future__ import annotations

import csv
import glob
import html
import io
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import opinion_db  # noqa: E402
import recent_scotus  # noqa: E402
import scotus_index  # noqa: E402

RAW = ROOT / "_sct_build"
OUT = ROOT / "tools" / "sct_pages.tsv"
BULK = ("https://com-courtlistener-storage.s3-us-west-2.amazonaws.com/"
        "bulk-data/{}-{}.csv.bz2")
STRETCHES = 440
SAMPLE_BYTES = 1_500_000
FROM_VOLUME = 569
#: The first volume whose cases are cited by name and S. Ct. page alone, the
#: U.S. page being still to come.
BLANKS_FROM = 592

_CREATED_RE = re.compile(rb'^"\d{1,9}","(20\d\d)-\d\d-\d\d ', re.M)
_SCT_BYTES_RE = re.compile(rb"1(?:3[3-9]|4\d) S\. ?Ct\. ?\d{1,4}")
_TAG_RE = re.compile(r"<[^>]*>|^[^<>]*>")
_SCT_RE = re.compile(r"\b(1[34]\d) S\. ?Ct\. ?(\d{1,4})\b")
_BOTH_RE = re.compile(
    r"\b(\d{3}) ?U\. ?S\. ?(\d{1,4})\b"
    r"(?:,? (?:at )?[\d*–\-, n.]{1,40})?, (?=1\d\d S\. ?Ct)")
_US_BLANK_RE = re.compile(
    r",?\s*\d{3} ?U\. ?S\. ?(?:_+|[—–\-. ]+|\d+)?[^A-Za-z]*$")


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def _stretch(url: str, start: int, size: int, folder: str):
    """The file's text from the first whole block after *start*."""
    subprocess.run(["curl", "-sSf", "--retry", "8", "--retry-all-errors",
                    "-r", f"{start}-{start + size}", url,
                    "-o", f"{folder}/s.bz2"], check=True)
    subprocess.run(["bzip2recover", "s.bz2"], cwd=folder, capture_output=True)
    blocks = sorted(glob.glob(f"{folder}/rec*"))
    return subprocess.Popen(["bzip2", "-dc", *blocks],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL).stdout


def _lateness(asked: tuple) -> float:
    url, start = asked
    with tempfile.TemporaryDirectory(dir=RAW) as folder:
        text = _stretch(url, start, SAMPLE_BYTES, folder).read()
    late = sum(int(m[1]) >= 2024 for m in _CREATED_RE.finditer(text))
    return late / (len(text) or 1)


def _citing(asked: tuple) -> int:
    """What is around each S. Ct. citation in a stretch, tags taken off."""
    url, start, size = asked
    out = RAW / f"citing-{start}.txt"
    if out.exists():
        return start
    seen: dict = {}
    with tempfile.TemporaryDirectory(dir=RAW) as folder:
        text, before = _stretch(url, start, size + 1_000_000, folder), b""
        while True:
            more = text.read(1 << 23)
            if not more:
                break
            held = before + more
            for m in _SCT_BYTES_RE.finditer(held):
                if m.end() > len(held) - 100 or (before and m.end() <= 1100):
                    continue
                words = held[max(0, m.start() - 900):m.end() + 140].decode(
                    "utf-8", "replace")
                words = " ".join(html.unescape(
                    _TAG_RE.sub("", words)).split())
                at = words.rfind(m[0].decode())
                seen[words[max(0, at - 230):at + 60]] = True
            before = held[-1200:]
    part = out.with_suffix(".part")
    part.write_text("".join(f"{words}\n" for words in seen),
                    encoding="utf-8")
    part.rename(out)
    return start


def fetch(day: str, how_many: int) -> int:
    RAW.mkdir(exist_ok=True)
    curl = subprocess.Popen(["curl", "-sSf", "--retry", "9",
                             BULK.format("citations", day)],
                            stdout=subprocess.PIPE)
    plain = subprocess.Popen(["bzip2", "-dc"], stdin=curl.stdout,
                             stdout=subprocess.PIPE).stdout
    rows = csv.DictReader(io.TextIOWrapper(plain, encoding="utf-8"),
                          escapechar="\\", doublequote=False)
    with (RAW / "citations.tsv").open("w", encoding="utf-8") as out:
        for row in rows:
            if row["reporter"] in ("U.S.", "S. Ct."):
                out.write("\t".join(row[key] for key in (
                    "volume", "reporter", "page", "cluster_id")) + "\n")
    url = BULK.format("opinions", day)
    head = subprocess.run(["curl", "-sSfI", url], capture_output=True,
                          text=True, check=True).stdout
    size = int(re.search(r"(?i)content-length: (\d+)", head)[1]) // STRETCHES
    with ProcessPoolExecutor(3) as pool:
        starts = [size * i for i in range(STRETCHES)]
        late = pool.map(_lateness, [(url, start) for start in starts])
        best = sorted(zip(late, starts), reverse=True)[:how_many]
        for start in pool.map(_citing, [(url, s, size) for _n, s in best]):
            print(start, flush=True)
    return 0


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def _sct_volume(case) -> int:
    """The S. Ct. volume of a Term's cases: 146 for October Term 2025, which
    takes in the last orders of the summer before."""
    return int(case.date[:4]) - (case.date[5:7] < "10") - 1879


_NO_ONES = scotus_index._NO_ONES | set(
    "also e g cf dept department assn association commn commission for inc "
    "llc county city board bd natl national am america american".split())


def _words(text: str) -> "list[str]":
    return [w for w in scotus_index.fold(text).split() if w not in _NO_ONES]


def _by_records(cases: list) -> dict:
    """From CourtListener's record of a case with both."""
    at = {(str(c.vol), str(c.page)): c for c in cases
          if c.kind == scotus_index.OPINION}
    held = defaultdict(lambda: defaultdict(set))
    with (RAW / "citations.tsv").open(encoding="utf-8") as rows:
        for row in rows:
            volume, reporter, page, cluster = row.split("\t")[:4]
            held[cluster.strip()][reporter].add((volume, page))
    pages = {}
    for cites in held.values():
        if len(cites["U.S."]) == 1 and len(cites["S. Ct."]) == 1:
            case = at.get(next(iter(cites["U.S."])))
            volume, page = next(iter(cites["S. Ct."]))
            if case and volume.isdigit() and page.isdigit() and (
                    int(volume) - _sct_volume(case) in (0, 1)):
                pages.setdefault(case, (int(volume), int(page)))
    return pages


def _by_citing(cases: list) -> "tuple[dict, dict]":
    """From the opinions citing a case by both, and by its name."""
    at = {(c.vol, c.page): c for c in cases}
    terms, parties = defaultdict(list), {}
    for case in cases:
        if case.vol >= BLANKS_FROM:
            volume = _sct_volume(case)
            terms[volume].append(case)
            if "07" <= case.date[5:7] < "10":
                terms[volume + 1].append(case)
            parties[case] = [
                tuple(_words(side) for side in name.partition(" v. ")[::2])
                for name in {case.name, case.caption} if name]
    both, named = defaultdict(Counter), defaultdict(Counter)

    def called(before: str, volume: int, year: str):
        first, v, second = _US_BLANK_RE.sub("", before).rstrip(
            " ,").rpartition(" v. ")
        if not v or len(second) > 90 or re.search(
                r"\d{2,} (?:F\.|U\.|S\.)", second):
            return False
        left = set(_words(" ".join(first.split()[-9:])))
        right = set(_words(second))
        for case in terms[volume]:
            if year in ("", case.year) and any(
                    (a or b) and (not a or left & set(a))
                    and (not b or right & set(b)) for a, b in parties[case]):
                return case
        return None

    for path in RAW.glob("citing-*.txt"):
        for line in path.open(encoding="utf-8"):
            for m in _BOTH_RE.finditer(line):
                case = at.get((int(m[1]), int(m[2])))
                sct = _SCT_RE.match(line, m.end())
                if case and sct:
                    both[case][int(sct[1]), int(sct[2])] += 1
            for m in _SCT_RE.finditer(line):
                year = re.match(r"[^()]{0,40}\((20\d\d)\)", line[m.end():])
                case = called(line[max(0, m.start() - 170):m.start()],
                              int(m[1]), year[1] if year else "")
                if case is not False:
                    named[int(m[1]), int(m[2])][case] += 1

    by_both = {}
    for case, pages in both.items():
        page, n = pages.most_common(1)[0]
        if n >= .7 * sum(pages.values()):
            by_both[case] = page
    likely = defaultdict(list)
    for page, whose in named.items():
        case, n = whose.most_common(1)[0]
        if case is not None and n >= 2 and n >= .7 * sum(whose.values()):
            likely[case].append((n, page))
    by_name = {}
    for case, pages in likely.items():
        pages.sort(reverse=True)
        # An order in the case has a page of its own, less cited.
        if len(pages) == 1 or pages[0][0] >= 8 * pages[1][0]:
            by_name[case] = pages[0][1]
    return by_both, by_name


def _by_saved(cases: list) -> dict:
    """From the opinions the app has saved."""
    days = defaultdict(list)
    for case in cases:
        days[case.date].append(case)
    pages = {}
    with (ROOT / "data" / "opinions.jsonl").open(encoding="utf-8") as lines:
        for line in lines:
            record = json.loads(line)
            if record.get("court") != "scotus" or (
                    record.get("year") or "") < "2013":
                continue
            sct = _SCT_RE.search("; ".join(record["cites"]))
            text = opinion_db._gz_unpack(
                record.get("html_gz") or "") if sct else ""
            day = (opinion_db.extract_record(record["url"], text) or {}).get(
                "date_filed", "")[:10] if text else ""
            for case in days.get(day, ()):
                if recent_scotus.is_page_of(case, record["url"], text):
                    pages[case] = int(sct[1]), int(sct[2])
    return pages


def build() -> int:
    cases = [c for c in scotus_index.index().cases
             if c.vol >= FROM_VOLUME and c.dated_to_the_day]
    by_both, by_name = _by_citing(cases)
    found: dict = {}
    for how, pages in (("saved", _by_saved(cases)),
                       ("records", _by_records(cases)),
                       ("both", by_both), ("name", by_name)):
        agree = [case for case in pages if case in found]
        wrong = [(case.cite, case.name, found[case], pages[case])
                 for case in agree if found[case] != pages[case]]
        print(f"{how}: {len(pages)}, {len(agree)} had before, "
              f"{len(wrong)} otherwise", *wrong[:20], sep="\n  ")
        found = {**pages, **found}
    lines = [f"{case.cite}\t{case.name}\t{volume} S. Ct. {page}\n"
             for case, (volume, page) in sorted(found.items())]
    OUT.write_text("".join(lines), encoding="utf-8")
    for kind in (scotus_index.OPINION, scotus_index.SEPARATE):
        late = [c for c in cases if c.kind == kind and c.vol >= BLANKS_FROM]
        print(kind, sum(c in found for c in late), "of", len(late),
              f"since volume {BLANKS_FROM}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "fetch":
        sys.exit(fetch(sys.argv[2], int(sys.argv[3])))
    if sys.argv[1:] == ["build"]:
        sys.exit(build())
    sys.exit(__doc__)
