"""Fetch the pages a legislative-history citation names.

:mod:`legislative_history` reads the citation; this goes and gets it:

* the bound Congressional Record (1873-2018) — the cited page and a few
  around it, cut out of GovInfo's scan of that day (see :mod:`pdf_range`),
  or, from 1999, GovInfo's PDF of the day;
* the daily Record from 1995 — the pages GovInfo's link service names; an
  earlier daily-edition page — the bound edition's record of the same day
  and chamber, where it appears under another page number;
* a committee report or document — GovInfo's link service (from 1995, and
  the digitized Serial Set before), or where that finds several under one
  number the part cited or paged so, else a scan on the Internet Archive,
  else, for a conference report, the Congressional Record, which prints it;
  failing all, where HathiTrust holds it, for the browser;
* the Annals of Congress, the Register of Debates and the Congressional
  Globe — the cited page and a few around it, cut out of the Library of
  Congress's scans on Congress.gov.

Everything fetched whole is kept on disk, so a page opened once opens again
without the network.  Network and PDF text only — no GUI; PDFium is called
with :data:`pdfium_lock.PDFIUM_LOCK` held, never while waiting on the web.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import legislative_history as lh
import pdf_range

USER_AGENT = "GetCases/1.0 (legal research app)"
CACHE_DIR = Path.home() / ".config" / "courtlistener" / "leghist_cache"
GOVINFO_LINK = "https://www.govinfo.gov/link"
TIMEOUT = 60

# Pages cut around the cited one: a few before (a speech often starts
# there), more after (it goes on).
BEFORE, AFTER = 2, 7


@dataclass
class Pages:
    """What the viewer shows: *data* (a PDF), opened at page *index*."""
    data: bytes
    index: int
    title: str
    source_label: str
    source_url: str          # the whole document online, for the browser
    note: str = ""


class Unavailable(Exception):
    """No free copy could be fetched.  *browser_url*, when set, is where the
    reader can still look — a HathiTrust volume, a search."""

    def __init__(self, message: str, browser_url: str = ""):
        super().__init__(message)
        self.browser_url = browser_url


class Unasked(Unavailable):
    """The source that would have it could not be asked, so whether there is
    a free copy isn't known."""


_SESSION = None
_SESSION_LOCK = threading.Lock()

#: Told what a fetch is doing, when set: ``on_step(text)`` as it tries each
#: source and ``on_bytes(done, total)`` as a file comes in (``total`` 0 where
#: the server does not say).  The GUI points these at its status reporting,
#: which knows from the calling thread which load, if any, is being watched.
on_step = None
on_bytes = None


def _tell(hook, *args) -> None:
    if hook is not None:
        try:
            hook(*args)
        except Exception as exc:
            print(f"[leghist] telling of a step: {exc}")


def _session():
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            import requests
            s = requests.Session()
            s.headers["User-Agent"] = USER_AGENT
            _SESSION = s
        return _SESSION


# ---------------------------------------------------------------------------
# The disk cache
# ---------------------------------------------------------------------------

def _cache_path(key: str) -> Path:
    return CACHE_DIR / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".pdf")


def _cached(key: str) -> Optional[bytes]:
    try:
        data = _cache_path(key).read_bytes()
    except OSError:
        return None
    return data if data.startswith(b"%PDF") else None


def _keep(key: str, data: bytes) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _cache_path(key).with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(_cache_path(key))
    except OSError as exc:
        print(f"[leghist] cache write failed: {exc}")


#: A file that keeps coming is fetched however large: GovInfo serves a
#: report as one PDF, and some run past 400 MB — cut off at a size, the
#: reader was sent to the Internet Archive for a copy the next minute would
#: have finished.  What ends a download is its stalling — less than
#: STALL_BYTES in any STALL_SECONDS (a server going quiet altogether is the
#: read TIMEOUT's) — or its passing MAX_BYTES, which no report comes near.
STALL_SECONDS = 30
STALL_BYTES = 1 << 20
MAX_BYTES = 2_000_000_000

#: Asked as a file comes in, when set: whether the reader has given up on
#: the load it is for — a long download stops there rather than run on
#: for nothing.
stopped = None


def _stopped() -> bool:
    try:
        return bool(stopped is not None and stopped())
    except Exception:
        return False


def _get_pdf(url: str, *, max_bytes: int = MAX_BYTES) -> tuple[bytes, str]:
    """The PDF at *url* (following the link service's redirect), and the
    URL it came from — ``#page=N`` and all.  Written to the cache as it
    comes, so a file of hundreds of megabytes is held in memory once."""
    key = "whole:" + url
    cached = _cached(key)
    if cached is not None:
        meta = _cached_meta(key)
        return cached, meta.get("final", url)
    host = urllib.parse.urlparse(url).hostname or "the source"
    _tell(on_step, f"Downloading from {host.removeprefix('www.')}…")
    r = _session().get(url, timeout=TIMEOUT, stream=True)
    part = _cache_path(key).with_suffix(".part")
    try:
        if r.status_code != 200:
            raise Unavailable(f"HTTP {r.status_code}")
        final = r.url
        try:
            size = int(r.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            size = 0
        if size > max_bytes:
            raise Unavailable("the file is too large to fetch whole")
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            out = open(part, "wb")
        except OSError as exc:
            print(f"[leghist] cache write failed: {exc}")
            out = io.BytesIO()          # held in memory, then, and not kept
        total = 0
        window_start, window_bytes = time.monotonic(), 0
        with out:
            for chunk in r.iter_content(1 << 16):
                out.write(chunk)
                total += len(chunk)
                window_bytes += len(chunk)
                _tell(on_bytes, total, size)
                if _stopped():
                    raise Unavailable("the download was stopped")
                if total > max_bytes:
                    raise Unavailable("the file is too large to fetch whole")
                now = time.monotonic()
                if now - window_start >= STALL_SECONDS:
                    if window_bytes < STALL_BYTES:
                        raise Unavailable("the download stalled")
                    window_start, window_bytes = now, 0
            in_memory = isinstance(out, io.BytesIO)
            data = out.getvalue() if in_memory else b""
        if not in_memory:
            part.replace(_cache_path(key))
            data = _cache_path(key).read_bytes()
        if not data.startswith(b"%PDF"):
            try:
                _cache_path(key).unlink()
            except OSError:
                pass
            raise Unavailable("the source did not return a PDF")
    except Exception:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    finally:
        r.close()
    _keep_meta(key, {"final": final})
    return data, final


def _cached_meta(key: str) -> dict:
    try:
        return json.loads(_cache_path(key).with_suffix(".json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _keep_meta(key: str, meta: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(key).with_suffix(".json").write_text(json.dumps(meta), "utf-8")
    except OSError:
        pass


def _cut(url: str, first: int, last: int, *, whole_ok: bool = True) -> tuple[bytes, int]:
    """Pages *first*..*last* (0-based) of the PDF at *url*, and the file's
    page count — cut by range requests, or out of the whole file where the
    server won't answer them (unless not *whole_ok*: a volume of the Globe
    is some 200 MB)."""
    key = f"cut:{url}:{first}:{last}"
    cached = _cached(key)
    if cached is not None:
        return cached, int(_cached_meta(key).get("total") or 0)
    _tell(on_step, "Cutting the cited pages out of the scan…")
    try:
        pdf = pdf_range.open_url(url, session=_session(), timeout=TIMEOUT)
        total = pdf.page_count()
        last = min(last, total - 1)
        data = pdf.cut(list(range(first, last + 1)))
    except (pdf_range.PdfRangeError, OSError) as exc:
        if not whole_ok:
            raise Unavailable(f"The pages could not be cut out of the scan ({exc}).") from None
        print(f"[leghist] cutting pages failed ({exc}); fetching the whole file")
        whole, _final = _get_pdf(url)
        data, total = _cut_local(whole, first, last)
    _keep(key, data)
    _keep_meta(key, {"total": total})
    return data, total


def _cut_local(data: bytes, first: int, last: int) -> tuple[bytes, int]:
    import io
    import pypdfium2 as pdfium
    from pdfium_lock import PDFIUM_LOCK

    with PDFIUM_LOCK:
        src = pdfium.PdfDocument(data)
        try:
            total = len(src)
            last = min(last, total - 1)
            new = pdfium.PdfDocument.new()
            new.import_pages(src, list(range(first, last + 1)))
            buf = io.BytesIO()
            new.save(buf)
            new.close()
        finally:
            src.close()
    return buf.getvalue(), total


# ---------------------------------------------------------------------------
# Printed page numbers
# ---------------------------------------------------------------------------

def _page_texts(data: bytes, indexes: "Optional[list[int]]" = None) -> list[str]:
    """The text layer of each page (all, or *indexes*), "" where there is
    none; the PDFium lock is taken page by page."""
    import pypdfium2 as pdfium
    from pdfium_lock import PDFIUM_LOCK

    out: list[str] = []
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(data)
        count = len(doc)
    try:
        for i in (indexes if indexes is not None else range(count)):
            if not 0 <= i < count:
                out.append("")
                continue
            with PDFIUM_LOCK:
                try:
                    page = doc[i]
                    tp = page.get_textpage()
                    out.append(tp.get_text_range() or "")
                    tp.close()
                    page.close()
                except Exception:
                    out.append("")
    finally:
        with PDFIUM_LOCK:
            doc.close()
    return out


def _printed_number(text: str, near: int, spread: int = 40) -> Optional[int]:
    """The page number printed in a page's running head or foot — the
    number within *spread* of *near* standing on the first or last lines
    ("37264 CONGRESSIONAL RECORD- SENATE", "November 16, 1970 ...
    '37273", "- 41 -")."""
    lines = [ln for ln in re.split(r"[\r\n]+", text or "") if ln.strip()]
    for ln in lines[:2] + lines[-2:]:
        for tok in re.findall(r"(?<![\d,])[SHED]?\s?(\d{1,3}(?:,\d{3})+|\d{1,6})(?![\d,])", ln):
            n = int(tok.replace(",", ""))
            if abs(n - near) <= spread:
                return n
    return None


def _find_printed_page(data: bytes, page: int, guess: int, total: int) -> Optional[int]:
    """The index of the page printed *page*, looking first at *guess*,
    then its neighbours — possibly outside ``range(total)``, where the
    numbers the pages do print put it; None if no page says."""
    order = [guess] + [guess + d for k in range(1, 6) for d in (k, -k)]
    order = [i for i in order if 0 <= i < total]
    texts = _page_texts(data, order)
    found = {}
    for i, t in zip(order, texts):
        n = _printed_number(t, page)
        if n is not None:
            found[i] = n
            if n == page:
                return i
    # A neighbour's number says how far off the guess is.
    for i, n in found.items():
        return i + (page - n)
    return None


# ---------------------------------------------------------------------------
# The Congressional Record
# ---------------------------------------------------------------------------

def _cr_page(s: dict) -> tuple[int, str, int]:
    """The volume a citation of the Record names, and its page: 148, "S",
    2101."""
    m = re.fullmatch(r"([SHEDA]?)(\d+)", str(s.get("page") or ""))
    if not m:
        raise Unavailable("That page number can't be read.")
    return int(s.get("vol") or 0), m.group(1), int(m.group(2))


def _cr(s: dict) -> Pages:
    _tell(on_step, "Finding the page in GovInfo's Congressional Record…")
    vol, pfx, num = _cr_page(s)
    title = lh.spec_label(s)
    if s.get("daily") and pfx and vol >= lh.CR_DAILY_MIN_VOL:
        return _cr_daily(vol, pfx, num, title)
    if s.get("daily"):
        return _cr_daily_in_bound(s, vol, pfx, num, title)
    return _cr_bound(vol, num, title, appendix=(pfx == "A"),
                     chamber=s.get("chamber", ""))


def _daily_link(vol: int, pfx: str, num: int) -> str:
    return f"{GOVINFO_LINK}/crec/{vol}/{pfx.lower()}/{num}?link-type=pdf"


def _cr_daily(vol: int, pfx: str, num: int, title: str) -> Pages:
    url = _daily_link(vol, pfx, num)
    try:
        data, final = _get_pdf(url)
    except Unavailable as exc:
        raise Unavailable(
            f"GovInfo has no daily-edition page {pfx}{num} in volume {vol} ({exc}).",
            url) from None
    pm = re.search(r"#page=(\d+)", final)
    index = int(pm.group(1)) - 1 if pm else 0
    return Pages(data, index, title, "GovInfo", final.split("#")[0])


def _cr_bound(vol: int, num: int, title: str, *, appendix: bool = False,
              chamber: str = "") -> Pages:
    return _granule_pages(_bound_granule(vol, num, appendix, chamber), num,
                          title)


def _bound_granule(vol: int, num: int, appendix: bool,
                   chamber: str) -> "lh.Granule":
    g = lh.crecb_granule(vol, num, appendix=appendix, chamber=chamber)
    if g is None:
        raise Unavailable(
            f"GovInfo's bound Congressional Record has no page {num} in volume {vol}.",
            "https://www.govinfo.gov/app/collection/crecb")
    return g


def _granule_pages(g: "lh.Granule", num: int, title: str, note: str = "",
                   _retry: bool = True, _offset: "Optional[int]" = None) -> Pages:
    """Page *num* of granule *g*, with a few pages around it.  The page's
    place in the PDF is its distance from the granule's first page, checked
    against the number the page prints in its running head (an unnumbered
    insert shifts it)."""
    offset = max(0, num - g.first) if _offset is None else _offset
    if not g.path.startswith("GPO-"):
        # From 1999 GovInfo's bound Record is born digital, a day to a
        # small PDF: fetched whole.
        data, _final = _get_pdf(g.url)
        total = _page_count(data)
        guess = min(offset, total - 1)
        index = _find_printed_page(data, num, guess, total)
        if index is None or not 0 <= index < total:
            index = guess
        return Pages(data, index, title, "GovInfo", g.url, note)
    first = max(0, offset - BEFORE)
    data, _total = _cut(g.url, first, offset + AFTER)
    n = _page_count(data)
    guess = min(offset - first, n - 1)
    index = _find_printed_page(data, num, guess, n)
    if index is not None and not 0 <= index < n and _retry:
        # The page lies outside the pages cut: cut again around it.
        return _granule_pages(g, num, title, note, _retry=False,
                              _offset=max(0, first + index))
    if index is None or not 0 <= index < n:
        index = guess
    return Pages(data, index, title, "GovInfo",
                 f"{g.url}#page={first + index + 1}", note)


def _page_count(data: bytes) -> int:
    import pypdfium2 as pdfium
    from pdfium_lock import PDFIUM_LOCK

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(data)
        try:
            return len(doc)
        finally:
            doc.close()


def _cr_daily_in_bound(s: dict, vol: int, pfx: str, num: int, title: str) -> Pages:
    g, note = _bound_day(s, vol, pfx, num)
    if pfx == "D":
        return _granule_pages(g, num, title, note=note)
    data, _total = _cut(g.url, 0, _day_end(g))
    return Pages(data, 0, title, "GovInfo", g.url, note)


def _day_end(g: "lh.Granule") -> int:
    """The last page shown of a day's record, from 0."""
    return min(g.last - g.first, 40)


def _bound_day(s: dict, vol: int, pfx: str, num: int) -> "tuple[lh.Granule, str]":
    """Where the bound edition has what the daily edition had on a page, and
    what to tell the reader of it."""
    date = s.get("date", "")
    if not date:
        raise Unavailable("The daily edition before 1995 isn't online, and the "
                          "citation gives no date to find the day in the bound edition.")
    vols = [vol] + [v for v in lh.cr_volumes_for_year(int(date[:4])) if v != vol]
    for v in vols:
        if pfx == "D":
            g = lh.crecb_granule(v, num, digest=True)
            if g is not None:
                return g, ("The daily edition isn't online before 1995; this "
                           "is the Daily Digest as the bound edition reprints "
                           "it.")
            continue
        g = lh.crecb_day(v, date, pfx)
        if g is not None:
            where = {"S": "the Senate's", "H": "the House's",
                     "E": "the Extensions of Remarks'"}.get(pfx, "the")
            return g, (
                f"The daily edition isn't online before 1995. This is {where} "
                f"record of {lh._date_label(date)} in the bound edition, which "
                f"numbers its pages differently: daily page {pfx}{num} is in here.")
    raise Unavailable(f"The bound Congressional Record has nothing for {lh._date_label(date)}.")


# ---------------------------------------------------------------------------
# The Annals, the Register, the Globe
# ---------------------------------------------------------------------------

def _debates_pages(s: dict) -> "tuple[list[lh.DebatesPage], int, dict, str]":
    """The page cited of the early debates and a few around it, which of them
    it is, the citation with its year, and what to tell the reader."""
    # The first two volumes of the Annals were printed twice, their columns
    # numbered differently; the Library of Congress scanned the printing
    # headed "Gales & Seaton's History", where a column the courts cite
    # (from the printing headed "History of Congress") comes some pages on
    # — so more pages after it are cut, and the reader is told.
    two_printings = s.get("src") == "annals" and int(s.get("vol") or 0) in (1, 2)
    _tell(on_step, "Finding the page in the Library of Congress's scans…")
    pages, at = lh.debates_pages(s, BEFORE, 14 if two_printings else AFTER)
    if not pages:
        raise Unavailable(
            f"The Library of Congress's scans have no {lh.spec_label(s)}.",
            "https://www.congress.gov/browse")
    hit = pages[at]
    spec = dict(s)
    if hit.date and not spec.get("year"):
        spec["year"] = int(hit.date[:4])
    note = ("Volumes 1 and 2 of the Annals were printed twice, with different "
            "column numbers. This is the printing headed “Gales & Seaton's "
            "History”; in the one headed “History of Congress,” which "
            "courts usually cite, the same passage falls a few pages earlier, "
            "so it may be further on here." if two_printings else "")
    return pages, at, spec, note


def _debates(s: dict) -> Pages:
    pages, at, spec, note = _debates_pages(s)
    hit = pages[at]
    title = lh.spec_label(spec)
    source = "Library of Congress (Congress.gov)"
    if hit.url:
        # Pages of the same PDF around the cited one, cut out of it.
        same = [p for p in pages if p.url == hit.url and p.index >= 0]
        first = min(p.index for p in same)
        try:
            data, _total = _cut(hit.url, first, max(p.index for p in same),
                                whole_ok=False)
            return Pages(data, hit.index - first, title, source,
                         f"{hit.url}#page={hit.index + 1}", note)
        except Unavailable as exc:
            print(f"[leghist] {exc} Fetching the page's image instead.")
            if not hit.image:
                raise
    # No PDF page to match it to: the page's own image (large — the Globe's
    # run to 7 MB — so just it and the page after), made into a PDF.
    images = [p.image for p in pages[at:at + 2] if p.image]
    data = _images_pdf(images)
    return Pages(data, 0, title, source, hit.image, note)


def _images_pdf(urls: list[str], width: int = 1700) -> bytes:
    """A PDF of the page images at *urls*, each scaled to *width* pixels
    across (the scans are far finer than a screen needs) — or as they are
    where nothing can scale them, on a phone."""
    try:
        from PIL import Image
    except ImportError:
        Image = None

    key = "images:" + "|".join(urls)
    cached = _cached(key)
    if cached is not None:
        return cached

    def get(url: str):
        return _session().get(url, timeout=TIMEOUT)

    _tell(on_step, "Downloading the page's image from congress.gov…")
    # Side by side: each is several megabytes.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(urls) or 1) as pool:
        answers = list(pool.map(get, urls))
    pages = []
    for url, r in zip(urls, answers):
        if r.status_code != 200:
            raise Unavailable(f"The page image could not be fetched (HTTP {r.status_code}).", url)
        if Image is None:
            continue
        img = Image.open(io.BytesIO(r.content))
        img = img.convert("L") if img.mode not in ("L", "RGB") else img
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)))
        pages.append(img)
    if not answers:
        raise Unavailable("The page has no image to fetch.")
    if Image is None:
        data = _jpegs_pdf([r.content for r in answers])
        _keep(key, data)
        return data
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:],
                  resolution=150, quality=80)
    data = buf.getvalue()
    _keep(key, data)
    return data


def _jpeg_size(data: bytes) -> tuple[int, int, int]:
    """A JPEG's width, height and number of colors, from its frame header."""
    at = 2
    while data[:2] == b"\xff\xd8" and at + 9 < len(data) and data[at] == 0xFF:
        mark = data[at + 1]
        if mark == 0xFF:        # padding
            at += 1
            continue
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            return (int.from_bytes(data[at + 7:at + 9], "big"),
                    int.from_bytes(data[at + 5:at + 7], "big"), data[at + 9])
        at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
    raise Unavailable("The page image could not be read.")


def _jpegs_pdf(images: list[bytes]) -> bytes:
    """A PDF of JPEGs, one to a page, each put in as it came."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for data in images:
        across, down, colors = _jpeg_size(data)
        wide, high = 612, round(612 * down / across)
        space = b"/DeviceGray" if colors == 1 else b"/DeviceRGB"
        draw = b"%d 0 0 %d 0 0 cm /I Do" % (wide, high)
        page = len(objects) + 1
        kids.append(b"%d 0 R" % page)
        objects += [
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents "
            b"%d 0 R /Resources << /XObject << /I %d 0 R >> >> >>"
            % (wide, high, page + 1, page + 2),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw),
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode "
            b"/Length %d >>\nstream\n%s\nendstream"
            % (across, down, space, len(data), data)]
    objects[1] = (b"<< /Type /Pages /Count %d /Kids [%s] >>"
                  % (len(kids), b" ".join(kids)))
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    places = []
    for number, said in enumerate(objects, 1):
        places.append(out.tell())
        out.write(b"%d 0 obj\n%s\nendobj\n" % (number, said))
    table = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.writelines(b"%010d 00000 n \n" % place for place in places)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objects) + 1, table))
    return out.getvalue()


# ---------------------------------------------------------------------------
# Reports and documents
# ---------------------------------------------------------------------------

_RPT_TYPES = {"s": "srpt", "h": "hrpt"}
_DOC_TYPES = {("h", "doc"): "hdoc", ("s", "doc"): "sdoc", ("s", "treaty"): "tdoc",
              ("h", "exec"): "hedoc", ("s", "exec"): "sedoc",
              ("h", "misc"): "hmdoc", ("s", "misc"): "smdoc"}


def _series(s: dict) -> tuple[str, str]:
    """GovInfo's names for the collection and series *s* is numbered in."""
    if s.get("src") == "rpt":
        return "crpt", "erpt" if s.get("exec") else _RPT_TYPES[s.get("ch", "h")]
    return "cdoc", _DOC_TYPES.get((s.get("ch", "h"), s.get("type", "doc")), "hdoc")


def _paper_link(s: dict, cong: int) -> str:
    """The link service's address for *s*, whose parts it knows nothing of."""
    return f"{GOVINFO_LINK}/{'/'.join(map(str, _numbered(s, cong)))}"


def _numbered(s: dict, cong: int) -> tuple:
    collection, series = _series(s)
    return collection, cong, series, int(s.get("num") or 0)


def _package(s: dict, cong: int) -> str:
    """What GovInfo files *s* under, all its parts together: "CRPT-104hrpt469"."""
    collection, *rest = _numbered(s, cong)
    return f"{collection.upper()}-{''.join(map(str, rest))}"


@dataclass
class Copy:
    """Where a source can be read: its PDF at *url*, and the *page_url* a
    browser shows it on."""
    url: str
    source: str
    page_url: str
    spec: dict               # the citation, with the part this one is
    note: str = ""
    file: tuple = ()         # the Internet Archive's item, and the PDF in it
    pages: tuple = ()        # the first and last (0-based) it fills of a PDF
    printed_at: str = ""     # "122 Cong. Rec. 33658 (1976)"

    @property
    def title(self) -> str:
        if self.printed_at:
            return (lh.spec_label(self.spec, with_pin=False)
                    + f", as printed at {self.printed_at}")
        return lh.spec_label(self.spec)


def _part_of(url: str) -> int:
    """The part of a report GovInfo's PDF at *url* is — 1 for
    ".../CRPT-104hrpt469-pt1.pdf" and ".../SERIALSET-14193_00_00-009-0008-0001.pdf"
    — or 0, one not divided."""
    m = re.search(r"(?:-pt(\d+)|/SERIALSET-[\w-]+-(\d{4}))\.pdf", url)
    return int(m.group(1) or m.group(2)) if m else 0


def _ask_link(link: str) -> tuple[str, bool]:
    """What GovInfo's link service answers: the PDF it leads to, or "" and
    whether that is because more than one goes by the number.  Answered from
    the cache for a file fetched before."""
    key = "whole:" + link
    final = _cached_meta(key).get("final")
    if final and _cache_path(key).is_file():
        return final, False
    r = _session().get(link, timeout=TIMEOUT, allow_redirects=False)
    if r.status_code in (301, 302, 303, 307, 308):
        final = urllib.parse.urljoin(link, r.headers.get("Location") or "")
        return (final if ".pdf" in final else ""), False
    if r.status_code in (400, 404):
        return "", "more than one" in r.text.lower()
    raise Unavailable(f"GovInfo answered HTTP {r.status_code}")


#: How GovInfo's list of the Serial Set names each series.
_SERIES_RES = {"rpt": r"Rept\.", "doc": r"Doc\.", "exec": r"Ex(?:ec)?\. Doc\.",
               "misc": r"Misc?\. Doc\."}


def _parts(s: dict, cong: int) -> list[tuple[str, str]]:
    """The PDFs GovInfo has under one report's number, each with what it is
    listed as: the parts of H.R. Rep. No. 104-469, which four committees
    each reported on, or the two reports numbered 74 of a House that began
    its numbers again each session.  The link service opens none of them."""
    if cong >= 104:
        pkg = _package(s, cong)
        r = _session().get(f"https://www.govinfo.gov/metadata/pkg/{pkg}/mods.xml",
                           timeout=TIMEOUT)
        urls = re.findall(rf"{re.escape(lh.GOVINFO_PKG)}{pkg}/pdf/[\w.-]+?\.pdf", r.text)
        found = [(u, "") for u in dict.fromkeys(urls) if "ERRATA" not in u]
    else:
        series = _SERIES_RES.get("rpt" if s.get("src") == "rpt" else s.get("type", "doc"))
        if series is None or s.get("exec"):
            return []
        r = _session().post(
            "https://www.govinfo.gov/wssearch/search", timeout=TIMEOUT, json={
                "historical": True, "offset": 0, "pageSize": 100, "sortBy": "2",
                "query": f"collection:SERIALSET and congress:{cong} and docnum:{s.get('num')}",
                "facetToExpand": "", "facets": {}, "filterOrder": []})
        named = re.compile(rf"{'H' if s.get('ch') == 'h' else 'S'}\. {series} "
                           rf"{cong}-{s.get('num')}(?!\d)")
        found = []
        for row in r.json().get("resultSet") or []:
            url = (row.get("fieldMap") or {}).get("url") or ""
            if named.match(row.get("line1") or "") and url.endswith(".pdf"):
                found.append((url, f"{row['line1']} {row.get('line2') or ''}"))
    return sorted(found, key=lambda f: (_part_of(f[0]), f[0]))


def _long_enough(url: str, pin: str) -> bool:
    """Whether the PDF at *url* has the page cited; it does where its length
    can't be learned."""
    try:
        return pdf_range.open_url(url, session=_session(),
                                  timeout=TIMEOUT).page_count() >= int(pin)
    except Exception as exc:
        print(f"[leghist] the length of {url}: {exc}")
        return True


def _govinfo(s: dict, cong: int) -> Optional[Copy]:
    """GovInfo's copy of the report, or None where it has none; raises where
    it could not be asked."""
    link = _paper_link(s, cong) + "?link-type=pdf"
    part = int(s.get("part") or 0)
    url, several = _ask_link(link)
    if url and (not part or _part_of(url) in (0, part)):
        return Copy(link, "GovInfo", url.split("#")[0], s)
    if not (url or several or cong >= 104):
        return None
    # Several, or a part that isn't the one cited: the link service gives the
    # first of H.R. Rep. No. 103-8 to who asks for its second.
    found = _parts(s, cong)
    if part:
        found = ([f for f in found if _part_of(f[0]) == part]
                 or [f for f in found if not _part_of(f[0])])
    year = str(s.get("year") or "")
    if len(found) > 1 and year:
        found = [f for f in found if year in f[1]] or found
    if not found:
        return None
    pin = str(s.get("pin") or "")
    chosen = found[0]
    if len(found) > 1 and pin.isdigit():
        chosen = next((f for f in found if _long_enough(f[0], pin)), chosen)
    url, words = chosen
    note = ""
    if len(found) > 1:
        its = _part_of(url)
        if its:
            s = dict(s, part=its)
            count = len({_part_of(f[0]) for f in found})
            note = f"GovInfo has this in {count} parts. This is part {its}."
        else:
            note = f"GovInfo has {len(found)} of that number. This is {words}"
    return Copy(url, "GovInfo", url, s, note)


def _in_the_record(s: dict) -> Optional[Copy]:
    """A conference report as the Congressional Record prints it, in pages of
    its own: some of the report's to one of the Record's, so as many are
    shown as reach the page cited."""
    hit = lh.conference_page(s)
    if hit is None:
        return None
    day, page = hit
    pin = str(s.get("pin") or "")
    at = page - day.first
    more = min(60, 8 + int(pin) // 2) if pin.isdigit() else 25
    where = f"{day.vol} Cong. Rec. {page} ({day.date[:4]})"
    note = (f"No copy of the report itself was found. This is the report as the "
            f"Congressional Record printed it, {where}"
            + (f"; page {pin} of the report is further on, under another number."
               if pin.isdigit() and int(pin) > 1 else "."))
    return Copy(day.url, "GovInfo", f"{day.url}#page={at + 1}", s, note,
                pages=(at, at + more), printed_at=where)


def _copies(s: dict):
    """Each free copy of a report or document in turn, the best first;
    raises :class:`Unavailable` when there is no other."""
    congs = [int(s["cong"])] if s.get("cong") else [
        int(c) for c in str(s.get("congs") or "").split(",") if c.strip()]
    specs = [dict(s, cong=cong) for cong in congs]
    for spec in specs:
        spec.pop("congs", None)
    _tell(on_step, "Asking GovInfo for it…")
    unasked = None
    for spec in specs:
        try:
            copy = _govinfo(spec, spec["cong"])
        except Exception as exc:
            print(f"[leghist] asking GovInfo: {exc}")
            unasked = exc
            continue
        if copy is not None:
            yield copy
    _tell(on_step, "Searching the Internet Archive…")
    for spec in specs:
        yield from _internet_archive(spec)
    for spec in specs:
        copy = _in_the_record(spec)
        if copy is not None:
            yield copy
    first = specs[0] if specs else dict(s, cong=0)
    label = lh.spec_label(first, with_pin=False)
    if unasked is not None:
        # Nothing said of whether it is there.
        raise Unasked(f"GovInfo could not be reached for {label}. Try again "
                      "in a moment.", browser_url(first)) from unasked
    _tell(on_step, "Searching HathiTrust's catalogue…")
    hathi = _hathitrust(first)
    if hathi:
        raise Unavailable(
            f"No free copy of {label} could be fetched. HathiTrust has it — "
            "open it there in your browser.", hathi)
    raise Unavailable(f"No free copy of {label} could be found online.",
                      _hathitrust_search_url(first))


def _paper(s: dict) -> Pages:
    for copy in _copies(s):
        try:
            if copy.pages:
                data, _total = _cut(copy.url, *copy.pages)
                return Pages(data, 0, copy.title, copy.source, copy.page_url, copy.note)
            return (_ia_pages(copy) if copy.file else
                    _at_pin(_get_pdf(copy.url)[0], copy))
        except Exception as exc:
            print(f"[leghist] {copy.url}: {exc}")
            if _stopped():
                raise       # given up on: no other copy is wanted
    raise Unavailable("No free copy could be found online.")


def find(spec: "str | dict") -> Copy:
    """Where a source can be read, with nothing of it fetched: what a phone
    opens, and the browser.  Worker thread: this waits on the network.
    Raises :class:`Unavailable` when no free copy can be had."""
    s = lh.parse_spec(spec)
    if s.get("src") == "cr":
        return _find_cr(s)
    if s.get("src") in ("globe", "annals", "regdeb"):
        return _find_debates(s)
    copy = next(_copies(s))
    if copy.pages:
        first, last = copy.pages
        copy.url += f"#page={first + 1}&pages={first + 1}-{last + 1}"
        return copy
    pin = str(copy.spec.get("pin") or "")
    if not copy.file:
        copy.url = copy.page_url
    if pin.isdigit():
        leaf = _ia_leaf(*copy.file, pin) if copy.file else None
        page = int(pin) if leaf is None else leaf + 1
        # A part can begin at page 1103, where the one before left off.
        if page < 300 or _long_enough(copy.url, str(page)):
            copy.url += f"#page={page}"
    return copy


def linked_pages(url: str) -> Optional[bytes]:
    """The pages an address of :func:`find` names of a larger PDF
    ("…pdf#page=184&pages=184-201", some of a day of the Record) or the page
    images it names ("….jpeg#then=….jpeg") as a PDF, or None for one that
    names none, or where they can't be had by themselves."""
    m = re.search(r"#page=\d+&pages=(\d+)-(\d+)$", url)
    try:
        if re.search(r"\.jpe?g($|#then=)", url):
            return _images_pdf([part for part in url.split("#then=") if part])
        if not m:
            return None
        return _cut(url.partition("#")[0], int(m.group(1)) - 1,
                    int(m.group(2)) - 1, whole_ok=False)[0]
    except Exception as exc:
        print(f"[leghist] the pages of {url}: {exc}")
        return None


def _at_pin(data: bytes, copy: Copy) -> Pages:
    pin = str(copy.spec.get("pin") or "")
    index = 0
    if pin.isdigit():
        total = _page_count(data)
        want = int(pin)
        guess = min(max(0, want - 1), total - 1)
        found = _find_printed_page(data, want, guess, total)
        index = found if found is not None and 0 <= found < total else guess
    return Pages(data, index, copy.title, copy.source, copy.page_url, copy.note)


def _ia_search(query: str, rows: int = 15) -> list[dict]:
    try:
        r = _session().get("https://archive.org/advancedsearch.php", params={
            "q": query, "fl[]": ["identifier", "title", "description"],
            "rows": rows, "output": "json"}, timeout=TIMEOUT)
        return (r.json().get("response") or {}).get("docs") or []
    except Exception as exc:
        print(f"[leghist] Internet Archive search failed: {exc}")
        return []


def _names_report(text: str, s: dict) -> bool:
    """Whether a catalogue entry's words name exactly this report or
    document — the number right after the word for it ("Report No.
    94-1476", "(House Report 94-1476)", "H. Rept. 94-1476", "Report / 94th
    Congress, 2d session, House of Representatives ; no. 94-1476") and the
    House or Senate somewhere in them."""
    cong, num = s.get("cong"), s.get("num")
    t = re.sub(r"\s+", " ", text or "")
    kind = (r"(?:Rep(?:ort|t)?\.?|Rpt\.?)" if s.get("src") == "rpt"
            else r"(?:Doc(?:ument)?\.?)")
    number = rf"{cong}\s*[-–]\s*{num}(?!\d)"
    named = (re.search(rf"{kind}\s*(?:No\.?\s*)?{number}", t, re.IGNORECASE)
             or re.search(rf"{kind}\b[^;]{{0,80}};\s*no\.\s*{number}", t, re.IGNORECASE))
    if not named:
        return False
    house = s.get("ch") == "h"
    word = r"(?:House|H\.\s?R?\.?|Representatives)" if house else r"(?:Senate|S\.)"
    return bool(re.search(word, t, re.IGNORECASE))


_BILL_TITLE_RE = re.compile(r"^\W*(?:ERIC\s+\w+:\s*)?(?:S\.|H\.\s?R\.|H\.\s?J\.\s?Res\.)\s*\d+\s*[;,.]|\bAn Act\b",
                            re.IGNORECASE)


def _ia_rank(title: str, s: dict) -> int:
    """How surely an Internet Archive item's title is the report itself —
    not the bill as reported, which carries the report's number too ("S.
    22; An Act for the General Revision of the Copyright Law ... Report No.
    94-1476").  0: not it."""
    if not _names_report(title, s):
        return 0
    if _BILL_TITLE_RE.search(title):
        return 0
    rank = 1
    if re.search(r"\breport\b(?!\s*(?:No\.?\s*)?\d)", title, re.IGNORECASE):
        rank += 1                   # "Report Together with Additional Views"
    return rank


def _internet_archive(s: dict):
    """The Internet Archive's copies of the report, the surest first."""
    cong, num = s.get("cong"), s.get("num")
    if not cong or not num:
        return
    found = _ia_search(f'"{cong}-{num}" AND mediatype:texts')
    # The title must name the report: a bill's or a hearing's entry can
    # mention the report's number too.
    ranked = sorted(((r, d) for d in found
                     if (r := _ia_rank(str(d.get("title") or ""), s))),
                    key=lambda t: -t[0])
    for _rank, doc in ranked:
        ident = doc.get("identifier")
        try:
            meta = _session().get(f"https://archive.org/metadata/{ident}", timeout=TIMEOUT).json()
        except Exception as exc:
            print(f"[leghist] the Internet Archive's record of {ident}: {exc}")
            continue
        files = meta.get("files") or []
        pdfs = [f["name"] for f in files if f.get("name", "").lower().endswith(".pdf")]
        if not pdfs:
            continue
        # H.R. Rep. No. 101-485 is there in four files, "14010_hrp485-2_…"
        # its second part.
        part = rf"(?<!\d){num}-{s.get('part') or 1}(?!\d)"
        name = next((p for p in pdfs if re.search(part, p)), pdfs[0])
        pdf_url = f"https://archive.org/download/{ident}/{urllib.parse.quote(name)}"
        yield Copy(pdf_url, "Internet Archive",
                   f"https://archive.org/details/{ident}", s,
                   file=(ident, name))


def _ia_pages(copy: Copy) -> Pages:
    """The page cited and a few around it, or the whole where the Archive
    doesn't say which page that is."""
    pin = str(copy.spec.get("pin") or "")
    leaf = _ia_leaf(*copy.file, pin) if pin.isdigit() else None
    if leaf is not None:
        first = max(0, leaf - BEFORE)
        try:
            data, _total = _cut(copy.url, first, leaf + AFTER)
            return Pages(data, leaf - first, copy.title, copy.source, copy.page_url)
        except Exception as exc:
            print(f"[leghist] Internet Archive pages failed: {exc}")
    return _at_pin(_get_pdf(copy.url)[0], copy)


def _ia_leaf(ident: str, pdf: str, pin: str) -> Optional[int]:
    """The page (0-based) printed *pin* of an item's PDF, from the file of
    its page numbers beside it."""
    name = re.sub(r"(?i)\.pdf$", "_page_numbers.json", pdf)
    try:
        data = _session().get(f"https://archive.org/download/{ident}/{name}",
                              timeout=TIMEOUT).json()
    except Exception as exc:
        print(f"[leghist] {name}, of the Internet Archive's {ident}: {exc}")
        return None
    pages = data.get("pages") or []
    for i, p in enumerate(pages):
        if str(p.get("pageNumber") or "") == pin:
            return i
    return None


def _chamber_word(s: dict) -> str:
    """The word a report's or document's title page prints for the chamber
    that issued it — "Senate", or "House" (of Representatives) — or "" where
    the spec doesn't say."""
    return {"s": "Senate", "h": "House"}.get(s.get("ch", ""), "")


def _hathitrust_records(lookfor: str) -> list[str]:
    """The catalogue record numbers a HathiTrust search for *lookfor*
    finds, in its order."""
    try:
        r = _session().get("https://catalog.hathitrust.org/Search/Home", params={
            "lookfor": lookfor, "type": "all", "pagesize": 20},
            timeout=TIMEOUT)
        return list(dict.fromkeys(re.findall(r"/Record/(\d+)\?", r.text)))
    except Exception as exc:
        print(f"[leghist] HathiTrust's catalogue: {exc}")
        return []


def _hathitrust(s: dict) -> str:
    """The HathiTrust volume holding the report, for the browser — found in
    its catalogue by the series statement libraries give reports ("Report /
    94th Congress, 2d session, House of Representatives ; no. 94-1476").

    The chamber is searched for with the number: a House and a Senate report
    of one Congress often share a number, and the other chamber's can fill
    the first results.  A catalogue that doesn't spell the chamber out is
    searched again for the number alone."""
    cong, num = s.get("cong"), s.get("num")
    if not cong or not num:
        return ""
    number = f'"no. {cong}-{num}"'
    chamber = _chamber_word(s)
    checked: set[str] = set()
    for lookfor in ([f"{number} {chamber}"] if chamber else []) + [number]:
        for rec in _hathitrust_records(lookfor)[:6]:
            if rec in checked:
                continue
            checked.add(rec)
            try:
                d = _session().get(
                    f"https://catalog.hathitrust.org/api/volumes/full/recordnumber/{rec}.json",
                    timeout=TIMEOUT).json()
            except Exception as exc:
                print(f"[leghist] HathiTrust's record {rec}: {exc}")
                continue
            for rv in (d.get("records") or {}).values():
                marc = rv.get("marc-xml", "")
                series = " ".join(re.findall(r'<datafield tag="(?:490|830|086|245)"[^>]*>(.*?)</datafield>', marc, re.S))
                series = re.sub(r"<[^>]+>", " ", series)
                if not _names_report(series, s):
                    continue
                for item in d.get("items") or []:
                    if "Full view" in (item.get("usRightsString") or "") and item.get("htid"):
                        return f"https://babel.hathitrust.org/cgi/pt?id={item['htid']}"
    return ""


def _hathitrust_search_url(s: dict) -> str:
    """A full-text search of HathiTrust's public-domain volumes for the
    report as its title page prints it: "Report No. 91-1234" from the 91st
    Congress (1969) on, "Report No. 245" with its "80th Congress" before —
    and the chamber the title page names, "Senate" or "House" (of
    Representatives), so the other chamber's report of that number isn't
    found with it."""
    cong, num = int(s.get("cong") or 0), s.get("num")
    word = "Report" if s.get("src") == "rpt" else "Document"
    if cong >= 91:
        query, mode = f'"{word} No. {cong}-{num}"', "all"
    elif cong:
        th = "th" if 10 <= cong % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(cong % 10, "th")
        query, mode = f'"{word} No. {num}" "{cong}{th} Congress"', "all"
    else:
        query, mode = f'"{word} No. {num}"', "all"
    chamber = _chamber_word(s)
    if chamber:
        query += " " + chamber
    return ("https://babel.hathitrust.org/cgi/ls?lmt=ft&anyall1=" + mode
            + "&q1=" + urllib.parse.quote(query))


def google_books_url(s: dict) -> str:
    """A search of Google Books for the report by its number."""
    cong, num = int(s.get("cong") or 0), s.get("num")
    word = "Report" if s.get("src") == "rpt" else "Document"
    named = (f'"{word} No. {cong}-{num}"' if cong >= 91 else
             f'"{word} No. {num}"' + (f' "{lh.ordinal(cong)} Congress"' if cong else ""))
    return ("https://www.google.com/search?tbm=bks&q="
            + urllib.parse.quote(f"{named} {_chamber_word(s)}".strip()))


def web_url(spec: "str | dict") -> str:
    """The web page to open for *spec*: for a report or document, found by
    asking for it.  Worker thread: this waits on the network."""
    s = lh.parse_spec(spec)
    if s.get("src") not in ("rpt", "doc"):
        return browser_url(s)
    try:
        return find(s).url
    except Unavailable as exc:
        return exc.browser_url or browser_url(s)


# ---------------------------------------------------------------------------
# Everything
# ---------------------------------------------------------------------------

def _some_of(url: str, page: int, first: int, last: int) -> str:
    """The address of pages *first* to *last* of the PDF at *url*, opened at
    *page*, all from 0 (see :func:`linked_pages`)."""
    return f"{url}#page={page + 1}&pages={first + 1}-{last + 1}"


def _find_cr(s: dict) -> Copy:
    """Where the Record's page is, by the index: its place in the PDF is not
    checked against the number it prints, which takes the page itself."""
    vol, pfx, num = _cr_page(s)
    note = ""
    if s.get("daily") and pfx and vol >= lh.CR_DAILY_MIN_VOL:
        link = _daily_link(vol, pfx, num)
        _tell(on_step, "Asking GovInfo for it…")
        try:
            final, _several = _ask_link(link)
        except Exception as exc:
            raise Unasked("GovInfo could not be reached. Try again in a "
                          "moment.", link) from exc
        if not final:
            raise Unavailable(f"GovInfo has no daily-edition page {pfx}{num} "
                              f"in volume {vol}.",
                              "https://www.govinfo.gov/app/collection/crec")
        return Copy(final, "GovInfo", final, s)
    if s.get("daily"):
        g, note = _bound_day(s, vol, pfx, num)
        if pfx != "D":
            return Copy(_some_of(g.url, 0, 0, _day_end(g)), "GovInfo", g.url,
                        s, note)
    else:
        g = _bound_granule(vol, num, pfx == "A", s.get("chamber", ""))
    at = max(0, num - g.first)
    page_url = f"{g.url}#page={at + 1}"
    url = (_some_of(g.url, at, max(0, at - BEFORE), at + AFTER)
           if g.path.startswith("GPO-") else page_url)
    return Copy(url, "GovInfo", page_url, s, note)


def _find_debates(s: dict) -> Copy:
    pages, at, s, note = _debates_pages(s)
    hit = pages[at]
    source = "Library of Congress (Congress.gov)"
    if hit.url:
        same = [p.index for p in pages if p.url == hit.url and p.index >= 0]
        return Copy(_some_of(hit.url, hit.index, min(same), max(same)), source,
                    f"{hit.url}#page={hit.index + 1}", s, note)
    url = hit.image
    if at + 1 < len(pages) and pages[at + 1].image:
        url += f"#then={pages[at + 1].image}"
    return Copy(url, source, hit.image, s, note)


def fetch(spec: "str | dict") -> Pages:
    """The pages *spec* names.  Worker thread: this waits on the network.
    Raises :class:`Unavailable` when no free copy can be had."""
    s = lh.parse_spec(spec)
    src = s.get("src")
    if src == "cr":
        return _cr(s)
    if src in ("globe", "annals", "regdeb"):
        return _debates(s)
    if src in ("rpt", "doc"):
        return _paper(s)
    raise Unavailable("That isn't a citation this can open.")


def browser_url(spec: "str | dict") -> str:
    """Where to read *spec* in a web browser, without fetching anything
    beyond the offline indexes."""
    s = lh.parse_spec(spec)
    src = s.get("src")
    if src == "cr":
        page = str(s.get("page") or "")
        m = re.fullmatch(r"([SHEDA]?)(\d+)", page)
        if not m:
            return ""
        pfx, num = m.group(1), int(m.group(2))
        vol = int(s.get("vol") or 0)
        if s.get("daily") and pfx and vol >= lh.CR_DAILY_MIN_VOL:
            return f"{GOVINFO_LINK}/crec/{vol}/{pfx.lower()}/{num}"
        if not s.get("daily"):
            g = lh.crecb_granule(vol, num, appendix=(pfx == "A"))
            if g is not None:
                return f"{g.url}#page={num - g.first + 1}"
        return "https://www.govinfo.gov/app/collection/crecb"
    if src in ("globe", "annals", "regdeb"):
        hit = lh.debates_page(s)
        if hit is None:
            return "https://www.congress.gov/browse"
        return f"{hit.url}#page={hit.index + 1}" if hit.url else hit.image
    if src in ("rpt", "doc"):
        cong = s.get("cong") or (str(s.get("congs") or "").split(",") or [""])[0]
        if cong and int(cong) >= 104:
            # Its page lists its parts, any of which the link service would
            # turn a reader away from.
            return f"https://www.govinfo.gov/app/details/{_package(s, int(cong))}"
        day = lh.conference_page(dict(s, cong=cong))
        if day is not None:
            return f"{day[0].url}#page={day[1] - day[0].first + 1}"
        if cong:
            return _paper_link(s, int(cong))
    return ""
