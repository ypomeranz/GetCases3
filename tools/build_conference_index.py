"""Build ``conference_index.tsv.gz``: where the Congressional Record prints
the conference reports GovInfo has no copy of.

The rules of the House have a conference report printed in the Record, so
H.R. Conf. Rep. No. 94-1733, which GovInfo lacks, can be read at 122 Cong.
Rec. 33658.  The Record's bound volumes each end with a "History of Bills and
Resolutions", which says of a bill what became of it and where: "Conference
report (H. Rept. 94-1733), submitted in the House and agreed to, 33658,
34225."  This reads those histories (1906 to 1994: from 1995 GovInfo has every
report), leaves out the reports GovInfo has, and reads the pages named to see
which prints the report, since one can be handed in on one day and printed on
another ("For conference report, see House proceedings of tomorrow").

    python tools/build_conference_index.py WORKDIR

WORKDIR keeps what was read, so a run that was stopped goes on.  It asks
GovInfo for some 10 GB, a volume at a time, and takes about an hour.  Needs
``requests`` and ``pypdfium2``.
"""

import datetime
import gzip
import io
import json
import re
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import pypdfium2 as pdfium
import requests

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import legislative_history as lh                                    # noqa: E402

OUT = HERE / lh.CONFERENCE_INDEX_FILENAME
FIRST_VOL, LAST_VOL = 40, 140
WORKERS = 8
#: The report has its terms on the page (see `printed`).
SURE = 4


# -- The histories -------------------------------------------------------------

def histories(work: Path) -> dict:
    """The address of each volume's history of bills."""
    kept = work / "histories.json"
    if kept.is_file():
        return {int(k): v for k, v in json.loads(kept.read_text()).items()}
    out = {}
    for page in range(3):
        rows = requests.post("https://www.govinfo.gov/wssearch/search", timeout=90, json={
            "historical": True, "offset": page, "pageSize": 100, "sortBy": "3",
            "query": 'collection:CRECB and title:"History of Bills and Resolutions"',
            "facetToExpand": "", "facets": {}, "filterOrder": []}).json().get("resultSet") or []
        for row in rows:
            m = re.match(r"(\d+) Cong\. Rec\. .*History of Bills", row["line1"])
            if m:
                out[int(m.group(1))] = row["fieldMap"]["url"]
    kept.write_text(json.dumps(out))
    return out


def read_history(args: tuple) -> int:
    vol, url, kept = args
    if not kept.is_file():
        data = requests.get(url, timeout=120).content
        doc = pdfium.PdfDocument(data)
        kept.write_text(json.dumps(
            [doc[i].get_textpage().get_text_range() for i in range(len(doc))]))
    return vol


# What a scan makes of "Conference report": "0onference report", "Conf erence re- port"
_CONF_RE = re.compile(
    r"(?i)[co0(][o0]n[-\s]*f[-\s]*[ec][-\s]*r[-\s]*en[-\s]*[co]e[-\s]*r[eo]?[-\s]*p[o0]rts?")
_NUMBER_RE = re.compile(
    r"[(<\[{CLtl]\s*(?:(?P<ch>[HSR8B]|II|Il|ll)?[.,\s]{0,3}(?:R[ec][ep][tfl]?[t.,\s]{0,3}|N[o0][.,]\s*)"
    r"(?:N[o0][.,]?\s*)?(?:(?P<cong>\d{2,3})\s*[-–—~]\s*)?(?P<num>\d{1,4})"
    r"|(?P<cong2>9\d|10[0-3])\s*[-–—~]\s*(?P<num2>\d{1,4}))(?!\d)")
_PAGE_RE = re.compile(r"(?<![\d.])[tS]?(\d{1,2},?\d{3}|\d{1,5})(?!\d)")
_OVER_RE = re.compile(r"(?i)presented to|examined and|made special|approved|vetoed")


def plain(texts: list) -> str:
    joined = re.sub(r"[\xad\ufffe]\s*|-\s*\r?\n\s*", "", " \n ".join(texts))
    return re.sub(r"\s+", " ", joined)


def entries(vol: int, texts: list) -> list:
    """(Congress or 0, chamber, number, pages) of each report a history
    numbers, its own pages before those of the other chamber's copy."""
    text = plain(texts)
    said = []           # (start, end, number match or None, chamber, pages)
    for m in _CONF_RE.finditer(text):
        seg = text[m.end():m.end() + 130]
        after = _CONF_RE.search(seg)
        seg = _OVER_RE.split(seg[:after.start()] if after else seg)[0]
        n = _NUMBER_RE.search(seg)
        rest = seg[:n.start()] + " " + seg[n.end():] if n else seg
        where = re.search(r"(?i)[il]n\s*(?:the\s*)?(H[ou]|S[ec])", rest)
        pages = [int(p.replace(",", "")) for p in
                 _PAGE_RE.findall(seg[n.end():] if n else seg)]
        said.append((m.start(), n, where[1][0].lower() if where else "", pages[:3]))
    out = []
    for i, (start, n, where, pages) in enumerate(said):
        if not n:
            continue
        c = (n["ch"] or "").upper()
        ch = "s" if c in ("S", "8", "B") else "h" if c else where or "h"
        for j in (i + 1, i - 1):
            if 0 <= j < len(said) and not said[j][1] and abs(said[j][0] - start) < 220:
                pages = pages + said[j][3]
        out.append((int(n["cong"] or n["cong2"] or 0), ch,
                    int(n["num"] or n["num2"]), list(dict.fromkeys(pages))))
    return out


def congress_of(date: str) -> int:
    day = datetime.date.fromisoformat(date)
    turn = datetime.date(day.year, 1, 3) if day.year >= 1935 else datetime.date(day.year, 3, 4)
    year = day.year if day >= turn else day.year - 1
    return (year - 1789) // 2 + 1


def listed(work: Path) -> dict:
    """Each report the histories number, with the granules and pages of the
    Record they give for it."""
    out = {}
    for vol in range(FIRST_VOL, LAST_VOL + 1):
        kept = work / f"history-{vol}.json"
        if not kept.is_file():
            continue
        for cong, ch, num, pages in entries(vol, json.loads(kept.read_text())):
            found = [(vol, p, g) for p in pages
                     if (g := lh.crecb_granule(vol, p)) is not None]
            if not found:
                continue
            its = congress_of(found[0][2].date)
            if cong and cong != its:
                continue            # a misread number
            out.setdefault((its, ch, num), []).extend(found)
    return out


# -- What GovInfo has ----------------------------------------------------------

def has_report(key: tuple) -> bool:
    cong, ch, num = key
    for wait in (1, 5, 20):
        try:
            r = requests.get(f"https://www.govinfo.gov/link/crpt/{cong}/{ch}rpt/{num}?link-type=pdf",
                             timeout=60, allow_redirects=False)
            if r.status_code in (302, 400):
                return r.status_code == 302 or "More than one" in r.text
        except requests.RequestException:
            pass
        time.sleep(wait)
    raise SystemExit(f"GovInfo does not answer for {key}")


# -- The pages -----------------------------------------------------------------

class Remote(io.RawIOBase):
    """A PDF on the web, of which PDFium reads only what it needs: the text
    of a page or two of a day's 100 MB of scans."""
    BLOCK = 1 << 16

    def __init__(self, url: str):
        self.url, self.pos, self.blocks = url, 0, {}
        self.session = requests.Session()
        r = self.session.get(url, headers={"Range": "bytes=0-0"}, timeout=60)
        self.size = int(r.headers["Content-Range"].rsplit("/", 1)[1])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset + (0, self.pos, self.size)[whence]
        return self.pos

    def _block(self, i):
        if i not in self.blocks:
            span = f"bytes={i * self.BLOCK}-{min(self.size, (i + 1) * self.BLOCK) - 1}"
            for wait in (1, 5, 20, 0):
                try:
                    r = self.session.get(self.url, headers={"Range": span}, timeout=60)
                    if r.status_code == 206:
                        self.blocks[i] = r.content
                        break
                except requests.RequestException:
                    pass
                time.sleep(wait)
            else:
                raise OSError(f"{self.url} {span}")
        return self.blocks[i]

    def readinto(self, into):
        want, done = min(len(into), self.size - self.pos), 0
        while done < want:
            i, at = divmod(self.pos, self.BLOCK)
            part = self._block(i)[at:at + want - done]
            into[done:done + len(part)] = part
            done += len(part)
            self.pos += len(part)
        return done


_MET_RE = re.compile(r"(?i)committee [o0]f\s?conf\s?er\s?ence\W{0,2} [o0]n the dis")
# What a report goes on to say, where it is printed and not just presented:
# "do recommend to their respective Houses as follows: That the Senate recede …"
_TERMS_RE = re.compile(r"(?i)respective houses,? as f|recedes? from (?:its|their) (?:dis\W{0,2})?a"
                       r"|and agree to the same|in lieu of the matter|unable to agree")
# "(The conference report is printed in the RECORD of March 23, 1976
# beginning at page 7677.)", "(For conference report, see House proceedings
# of tomorrow.)", "… printed in today's House proceedings on pages 28935-28946"
_ELSEWHERE_RE = re.compile(
    r"(?i)(?:for (?:the )?(?:text of (?:the )?)?(?:conference )?report[^.]{0,40}see|"
    r"report[^.]{0,30} (?:is|was|are|will be) printed)(?P<where>.{0,150})")


def heading(num: int) -> "re.Pattern":
    """The report's title as the Record prints it: "CONFERENCE REPORT
    (H. REPT. No. 94-1733)", as a scan has it."""
    return re.compile(
        rf"(?i)c[o0]nference rep[o0]rt\W{{0,5}}(?:\(|<|\[|C|no)?\W{{0,2}}(?:[hs8~]\W{{0,3}})?"
        rf"(?:r[ec][ep][tfl]?\w?|report|no)?\W{{0,4}}(?:no\W{{0,3}})?(?:\d\d\d?\W{{1,3}})?{num}(?!\d)")


def printed(text: str, over: str, num: int) -> int:
    """How surely the page *text*, and *over* the next, begins the report: 5
    where its title does, 4 where its terms do, 2 where it may only be spoken
    of, as most such pages do: those are left out."""
    met = _MET_RE.search(text)
    title = heading(num).search(text)
    if not met and not title:
        return 0
    if title and (at := _MET_RE.search(text[title.end():][:60])) and at.start() < 20:
        return 5        # "… No. 95-837) The committee of conference on the dis…"
    after = text[(met or title).start():] + " " + over
    terms = _TERMS_RE.search(after[:2500])
    if _ELSEWHERE_RE.search(after[:2000]) and not terms:
        return 0
    if terms:
        return 5 if title else 4
    return 0 if re.search(r"(?i)this report,? signed|submitted a rep", after[:1500]) else 2


def elsewhere(text: str, vol: int, date: str) -> list:
    """Where a page that only presents the report says it is printed: [a
    page], or the day, as a date."""
    out = []
    for m in _ELSEWHERE_RE.finditer(text):
        where = m["where"]
        page = re.search(r"(?i)pages?\W{1,3}(?:H\W{0,2})?(\d{1,2},?\d{3})", where)
        if page and lh.crecb_granule(vol, int(page[1].replace(",", ""))):
            out.append(int(page[1].replace(",", "")))
        day = datetime.date.fromisoformat(date)
        named = re.search(r"(?i)\b(jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)\w*\.? (\d{1,2})\b", where)
        if named:
            month = "jan feb mar apr may jun jul aug sep oct nov dec".split().index(named[1][:3].lower()) + 1
            try:
                out.append(day.replace(month=month, day=int(named[2])).isoformat())
            except ValueError:
                pass
        elif re.search(r"(?i)tomorrow", where):
            out.append((day + datetime.timedelta(1)).isoformat())
        elif re.search(r"(?i)yesterday", where):
            out.append((day - datetime.timedelta(1)).isoformat())
        elif re.search(r"(?i)today", where):
            out.append(date)
    return out


def naming(key: tuple) -> list:
    """The House's days, three at most, on which the Record's text has the
    report's number."""
    try:
        rows = requests.post("https://www.govinfo.gov/wssearch/search", timeout=90, json={
            "historical": True, "offset": 0, "pageSize": 20, "sortBy": "2",
            "query": f'collection:CRECB and congress:{key[0]} and "Rept" and "{key[0]}-{key[2]}"',
            "facetToExpand": "", "facets": {}, "filterOrder": []}).json().get("resultSet") or []
    except (requests.RequestException, ValueError):
        return []
    files = {row["fieldMap"]["url"].partition("/pkg/")[2] for row in rows}
    return [g for vol in range(FIRST_VOL, LAST_VOL + 1) for g in lh._crecb().get(vol) or []
            if g.kind == "H" and g.path in files][:3]


def look(args: tuple) -> tuple:
    """The page that prints a report, of those named for it, the page after
    each, and those they send the reader to: (key, (score, volume, page,
    granule))."""
    key, places = args
    best, docs, sent = (0, 0, 0, None), {}, []

    def words(g, i):
        doc = docs.get(g.path)
        if doc is None:
            doc = docs[g.path] = pdfium.PdfDocument(Remote(g.url))
        return plain([doc[i].get_textpage().get_text_range()]) if 0 <= i < len(doc) else ""

    def judge(vol, g, i, text, over):
        nonlocal best
        score = printed(text, over, key[2])
        if score > best[0]:
            best = (score, vol, g.first + i, g)

    def at(vol, page, g):
        i = page - g.first
        here, over = words(g, i), words(g, i + 1)
        judge(vol, g, i, here, over)
        # Each once: two pages can send the reader to one another.
        sent.extend((vol, w) for w in dict.fromkeys(elsewhere(here + " " + over, vol, g.date))
                    if (vol, w) not in sent)
        if best[0] < SURE and over:
            judge(vol, g, i + 1, over, words(g, i + 2))

    def through(vol, g):
        """Every page of a day, for the report's title."""
        if g is None:
            return
        doc = pdfium.PdfDocument(requests.get(g.url, timeout=120).content)
        pages = [plain([doc[i].get_textpage().get_text_range()]) for i in range(len(doc))]
        for i, text in enumerate(pages):
            if heading(key[2]).search(text):
                judge(vol, g, i, text, pages[i + 1] if i + 1 < len(pages) else "")

    def attempt(what, *args):
        try:
            what(*args)
        except Exception as exc:
            print(f"  {key} {args}: {exc}", flush=True)

    for place in places:
        attempt(at, *place)
        if best[0] >= SURE:
            return key, best
    for vol, where in sent:
        if isinstance(where, int) and best[0] < SURE:
            attempt(at, vol, where, lh.crecb_granule(vol, where, chamber="H"))
    for vol, where in sent[:4]:
        if isinstance(where, str) and best[0] < SURE:
            attempt(through, vol, lh.crecb_day(vol, where, "H"))
    if best[0] < SURE and key[0] >= 91:         # "94-1733" is no other report's
        for g in naming(key):
            if best[0] < SURE:
                attempt(through, g.vol, g)
    return key, best


def main() -> None:
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    jobs = [(vol, url, work / f"history-{vol}.json")
            for vol, url in sorted(histories(work).items()) if FIRST_VOL <= vol <= LAST_VOL]
    with Pool(3) as pool:
        for _ in pool.imap_unordered(read_history, jobs):
            pass
    found = listed(work)
    print(len(found), "reports numbered in the histories")
    kept = work / "held.json"
    held = json.loads(kept.read_text()) if kept.is_file() else {}
    ask = [k for k in found if repr(k) not in held]
    with Pool(8) as pool:
        for k, has in zip(ask, pool.imap(has_report, ask, chunksize=8)):
            held[repr(k)] = has
    kept.write_text(json.dumps(held))
    todo = {k: v for k, v in found.items() if not held[repr(k)]}
    print(len(todo), "of them not at GovInfo")
    kept = work / "looked.jsonl"
    seen = {}
    if kept.is_file():
        for line in kept.read_text().splitlines():
            *key, score, vol, page, first, date, path = json.loads(line)
            seen[tuple(key)] = (score, vol, page, first, date, path)
    with Pool(WORKERS) as pool, open(kept, "a") as log:
        for n, (key, (score, vol, page, g)) in enumerate(pool.imap_unordered(
                look, [(k, v) for k, v in todo.items() if k not in seen])):
            seen[key] = (score, vol, page, *((g.first, g.date, g.path) if g else (0, "", "")))
            log.write(json.dumps([*key, *seen[key]]) + "\n")
            log.flush()
            if n % 100 == 0:
                print(n, "looked for", flush=True)
    rows = [(*k, *seen[k][1:]) for k in sorted(todo) if seen[k][0] >= SURE]
    lines = ["# Congress, chamber, number: volume, page, the granule's first page, its date and file"]
    lines += ["\t".join(map(str, r)) for r in rows]
    with open(OUT, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as z:
        z.write(("\n".join(lines) + "\n").encode())
    print(len(rows), "found printed in the Record;", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
