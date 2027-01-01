"""Build ``old_books.tsv.gz``: which leaf of an Internet Archive scan each
page of the old law books and trials is.

The printed page is at the head of each leaf, and the Archive's reading of a
scan gives it often enough to tell the rest from: a book runs on a page to a
leaf (the State Trials two columns, Coke upon Littleton half a folio), so the
page a leaf says it is need only agree with its neighbours.  Where a plate or
a leaf bound out of place breaks the count, the next run starts again.  The
later editions of Kent star the pages of the standard one in their text, and
there each star is found for itself.

    python tools/build_old_books.py WORKDIR

WORKDIR keeps what was read.  The scans, one or more to a volume, were chosen
by looking up what the courts quote from them (see SCANS).  Needs
``requests``.
"""

import bisect
import collections
import gzip
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import Pool
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import old_books                                                    # noqa: E402

OUT = HERE / old_books.INDEX_FILENAME
FILE_URL = "https://archive.org/cors/{}/{}"
LIST_URL = "https://archive.org/metadata/{}/files"

_EARLY = "bim_early-english-books-1641-1700_the-first-part-of-the-in_coke-sir-edward_1684"
_HAWKINS = "bim_eighteenth-century_a-treatise-of-the-pleas-_hawkins-william_{}"
_HALE = "bim_eighteenth-century_historia-placitorum-coro_hale-matthew-sir_1736_{}"

#: work, edition -> the scan of each volume, by number: two where the second
#: has pages whose place in the first cannot be told.
SCANS = {
    # Howell's State Trials, by column
    ("st", "*"): {
        1: "acompletecollec24howegoog", 2: ("acompletecollec23howegoog", "cobbettscomplet00howegoog"),
        3: "acompletecollec05jardgoog", 4: "acompletecollec08jardgoog",
        5: "acompletecollec31howegoog", 6: "acompletecollec10jardgoog",
        7: "acompletecollec01cobbgoog", 8: "cobbettscomplet07jardgoog",
        9: "acompletecollec03howegoog", 10: "cobbettscomplet10jardgoog",
        11: "completecollecti0011tbho", 12: "dli.bengal.10689.20224",
        13: "acompletecollec26howegoog", 14: "acompletecollec02howegoog",
        15: "bub_gb_GUEyAAAAIAAJ", 16: "completecollecti0016tbho",
        17: "acompletecollec28howegoog", 18: "acompletecollec06cobbgoog",
        19: ("cobbettscomplet04jardgoog", "acompletecollec05howegoog"), 20: "completecollecti0020tbho",
        21: "cobbettscomplet13jardgoog", 22: "acompletecollec10cobbgoog",
        23: "acompletecollec16howegoog", 24: "cobbettscomplet15jardgoog",
        25: "bub_gb_EwcKAAAAIAAJ", 26: "cobbettscomplet16jardgoog",
        27: "completecollecti0027thom", 28: "completecollecti0028thom",
        29: "completecollecti0029tbho", 30: "completecollecti0030tbho",
        31: "completecollecti0031thom", 32: "completecollecti0032tbho",
        33: "acompletecollec09cobbgoog"},
    # Blackstone: the first edition, and the tenth, whose pages are starred
    ("bl", "1765-1769"): {1: "10518705bsb", 2: "10518706bsb",
                          3: "10518707bsb", 4: "10518708bsb"},
    ("bl", "*"): {1: "10725310bsb", 2: "10725311bsb",
                  3: "10725312bsb", 4: "10725313bsb"},
    # Kent: the first edition (no scan of its second volume is there), and
    # the thirteenth and fourteenth, with the stars of the standard pages
    ("kent", "1826-1830"): {1: "commentariesona13kentgoog",
                            3: "commentariesona04kentgoog",
                            4: "commentariesona07kentgoog"},
    ("kent", "*"): {1: "cu31924018808786", 2: "cu31924018808661",
                    3: "cu31924018808802", 4: "cu31924018808687"},
    # Coke: upon Littleton, 9th ed., by folio; and the other Institutes
    ("litt", "*"): {1: _EARLY},
    ("inst", "*"): {2: "cokeinstitutes02", 3: "cokeinstitutes03", 4: "fourthpartofinst04coke"},
    ("hale", "*"): {1: (_HALE.format(1), "historiaplacitor01hale"),
                    2: (_HALE.format(2), "historiaplacitor00hale")},
    # Hawkins, paged anew by several of its editions
    ("hawk", "1716-1738"): {1: _HAWKINS.format("1724_1"),
                            2: _HAWKINS.format("1724_2")},
    ("hawk", "1739-1761"): {1: _HAWKINS.format("1739_1"),
                            2: _HAWKINS.format("1739_2")},
    ("hawk", "1762-1776"): {1: _HAWKINS.format("1771_1"),
                            2: _HAWKINS.format("1771_2")},
    ("hawk", "1777-1794"): {1: _HAWKINS.format("1787_1"),
                            2: _HAWKINS.format("1787_2")},
    ("hawk", "1824"): {1: "atreatisepleasc00curwgoog", 2: "10563571bsb"},
    ("east", "*"): {1: "atreatisepleasc01eastgoog", 2: "treatiseofpleaso02eastuoft"},
    ("stephen", "*"): {1: "cu31924069583767", 2: "cu31924069587222",
                       3: "cu31924069587230"},
    ("elliot", "*"): {1: "cu31924024573804", 2: "cu31924024573812",
                      3: "cu31924024573820", 4: "cu31924024573838",
                      5: "cu31924024573846"},
    ("farrand", "*"): {1: "recordsoffederal0001unit", 2: "recordsoffederal02unit",
                       3: "recordsofthefede009300mbp"},
}

#: The last page of books whose closing pages say their number too faintly,
#: and were looked at: each is where the run before them puts it.
ENDS = {_EARLY: 2 * 393 + 1, "fourthpartofinst04coke": 364}


# -- Reading a scan ------------------------------------------------------------

def _fetch(scan: str, name: str) -> bytes:
    """A file of a scan, unpacked."""
    for attempt in range(4):
        try:
            r = requests.get(FILE_URL.format(scan, name), timeout=90)
            r.raise_for_status()
            return (gzip.decompress(r.content) if r.content[:2] == b"\x1f\x8b"
                    else r.content)
        except requests.RequestException:
            if attempt == 3:
                raise
    return b""


def read(args: "tuple[Path, str]") -> "list[str]":
    """The words of each page the viewer shows: it counts only those, and
    leaves out the color card some scans begin with."""
    work, scan = args
    kept = work / f"{scan[:150]}.json"
    if kept.is_file():
        return json.loads(kept.read_text())
    names = [f["name"] for f in
             requests.get(LIST_URL.format(scan), timeout=60).json()["result"]]

    def named(end: str) -> str:
        return next((n for n in names if n.endswith(end)), "")

    if named("_hocr_searchtext.txt.gz"):
        text = _fetch(scan, named("_hocr_searchtext.txt.gz")).decode("utf-8", "replace")
        at = json.loads(_fetch(scan, named("_hocr_pageindex.json.gz")))
        leaves = [text[a[0]:a[1]] for a in at]
    else:
        pages = _fetch(scan, named("_djvu.xml")).decode("utf-8", "replace")
        leaves = ["\n".join(" ".join(re.findall(r"<WORD[^>]*>([^<]*)<", line))
                            for line in page.split("<LINE")[1:])
                  for page in re.split(r"<OBJECT", pages)[1:]]
    data = (_fetch(scan, named("scandata.xml")).decode("utf-8", "replace")
            if named("scandata.xml") else "")
    hidden = {n for n, page in enumerate(re.findall(r"(?s)<page\b.*?</page>", data))
              if re.search(r"<addToAccessFormats>\s*false", page)}
    leaves = [t for n, t in enumerate(leaves) if n not in hidden]
    kept.write_text(json.dumps(leaves))
    return leaves


# -- Which page a leaf is ------------------------------------------------------

def _heads(text: str) -> "set[int]":
    """The numbers at the head and the foot of a page."""
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        return set()
    return {int(n) for n in re.findall(
        r"(?<![\d.,])\d{1,4}(?![\d,.]\d)",
        " ".join(lines[:2])[:170] + " # " + lines[-1][:25])}


def runs(leaves: "list[str]", step: int, folios: bool) -> list:
    """The likeliest reading of the heads as runs of pages, *step* to a leaf:
    [first leaf, last, page of the first, heads that say so]."""
    said = []
    for k, text in enumerate(leaves):
        seen = {2 * n for n in _heads(text)} if folios else _heads(text)
        said.append({(n - (n + 1) % 2 if step == 2 else n) - step * k for n in seen})
    counts = collections.Counter(b for s in said for b in s)
    bases: list = [b for b, n in counts.most_common(60) if n >= 3] + [None]
    best = dict.fromkeys(bases, 0.0)
    back = []
    for s in said:
        top = max(best, key=best.get)
        came, now = {}, {}
        for b in bases:
            jumps = best[top] - 3 > best[b]
            came[b] = top if jumps else b
            now[b] = (best[top] - 3 if jumps else best[b]) + (
                0 if b is None else 1 if b in s else -.12)
        back.append(came)
        best = now
    base = max(best, key=best.get)
    path = []
    for came in reversed(back):
        path.append(base)
        base = came[base]
    out: list = []
    for k, b in enumerate(reversed(path)):
        if b is None or step * k + b < 1:
            continue
        if out and out[-1][1] == k - 1 and out[-1][4] == b:
            out[-1][1] = k
        else:
            out.append([k, k, step * k + b, 0, b])
        out[-1][3] += b in said[k]
    return [tuple(r[:4]) for r in out]


def rising(found: list, step: int) -> list:
    """The runs that together make the book's one count of its pages, an
    index or an appendix paged anew left out: [(first page, last, leaf)]."""
    found = [r for r in found if r[3] >= min(4, r[1] - r[0] + 1)]
    best = [(r[3], -1) for r in found]
    for j, (a2, _z, p2, sure) in enumerate(found):
        for i in range(j):
            a, z, p, _ = found[i]
            if (p2 > p and a2 > z and abs((p2 - p) - (a2 - a) * step)
                    <= 40 * step + .1 * (a2 - a) and best[i][0] + sure > best[j][0]):
                best[j] = best[i][0] + sure, i
    j = max(range(len(found)), key=lambda j: best[j][0], default=-1)
    out: list = []
    while j >= 0:
        a, z, p, _ = found[j]
        out.append((p, p + (z - a) * step + step - 1, a))
        j = best[j][1]
    out.reverse()
    # One count broken by leaves with no heads goes on through them.
    rows: list = []
    for first, last, leaf in out:
        if rows:
            p, z, a = rows[-1]
            if first - step * leaf == p - step * a:
                rows[-1] = p, last, a
                continue
            if z >= first:                  # a leaf given to both
                rows[-1] = p, first - 1, a
        rows.append((first, last, leaf))
    return rows


def starred(leaves: "list[str]") -> list:
    """The leaf each starred page begins on, by the longest count of stars
    that only rises: [(page, page, leaf)]."""
    seen = [(k, int(n)) for k, text in enumerate(leaves)
            for n in re.findall(r"[*♦•]\s{0,2}(\d{1,3})(?!\d)", text)]
    ends: list = []
    before = []
    for j, (_k, n) in enumerate(seen):
        at = bisect.bisect_right([e[0] for e in ends], n)
        before.append(ends[at - 1][1] if at else -1)
        ends[at:at + 1] = [(n, j)]
    begins: dict = {}
    j = ends[-1][1] if ends else -1
    while j >= 0:
        k, n = seen[j]
        begins[n] = k
        j = before[j]
    rows = []
    pages = sorted(begins)
    while len(pages) > 1 and pages[-1] - pages[-2] > 20:    # of the index
        pages.pop()
    for page, after in zip(pages, pages[1:] + [None]):
        leaf = begins[page]
        rows.append((page, page, leaf))
        if after and after - page <= 6:         # the stars between unread
            rows += [(p, p, leaf + (begins[after] - leaf) * (p - page) // (after - page))
                     for p in range(page + 1, after)]
    return rows


def paged(args: tuple) -> list:
    work, (book, edition), vol, scan = args
    leaves = read((work, scan))
    if (book, edition) == ("kent", "*"):
        rows = starred(leaves)
    else:
        step = old_books.leaves_a_page(book)
        rows = rising(runs(leaves, step, book == "litt"), step)
        # The opening pages, whose own heads say too little.
        p, z, a = rows[0]
        if (p - 1) // step <= a:
            rows[0] = 1, z, a - (p - 1) // step
        p, z, a = rows[-1]
        rows[-1] = p, ENDS.get(scan, z), a
    return [(book, vol, edition, *row, scan) for row in rows]


def lacking(rows: list, have: "set[int]") -> list:
    """What *rows* of a second scan add to the pages the first one gave."""
    out: list = []
    for book, vol, edition, first, last, leaf, scan in rows:
        step = old_books.leaves_a_page(book)
        for page in range(first, last + 1, step):
            at = leaf + (page - first) // step
            if page in have:
                continue
            if out and out[-1][4] == page - 1:
                out[-1][4] = min(last, page + step - 1)
            else:
                out.append([book, vol, edition, page, min(last, page + step - 1), at, scan])
    return [tuple(row) for row in out]


def main() -> None:
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    jobs = [(work, key, vol, scan) for key, vols in SCANS.items()
            for vol, scans in vols.items()
            for scan in ((scans,) if isinstance(scans, str) else scans)]
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(read, [(work, job[3]) for job in jobs]))
    rows = []
    with Pool(4) as pool:
        for job, found in zip(jobs, pool.imap(paged, jobs)):
            have = {p for r in rows if r[:3] == (job[1][0], job[2], job[1][1])
                    for p in range(r[3], r[4] + 1)}
            if have:
                found = lacking(found, have)
            rows += found
            held = sum(r[4] - r[3] + 1 for r in found)
            print(*job[1], job[2], f"{found[0][3]}-{found[-1][4]}" if found else "-",
                  f"{held} pages in {len(found)} rows", flush=True)
    lines = ["\t".join(map(str, row)) for row in rows]
    with open(OUT, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as z:
        z.write(("\n".join(lines) + "\n").encode())
    print(len(rows), "rows;", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
