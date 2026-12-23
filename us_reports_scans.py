"""A United States Reports page's scan at the Library of Congress or GovInfo.

Where several opinions begin on one page each collection files them side by
side, and only the title inside each PDF says which is which.  (The Court's
own volumes, for the years since, are in :mod:`us_reports_pdf`.)
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Optional

import web_session
from case_law_files import CaseLawPdfChoice, match_page_opinion
from cite_forms import US_CITE_RE


# URL routing for official US Reports PDFs:
#   vols 1-501  → LOC CDN per-opinion PDFs preferred; GovInfo only as backup
#                 when LOC lacks the volume/page (vol 1 has no GovInfo copy)
#   vols 502-583 → GovInfo (link service, then direct per-opinion PDF)
#                 preferred, with the LOC CDN as backup through vol 542
#   vols 1-542  → LOC CDN per-opinion PDFs (volume and page both 3-digit
#                 zero-padded) — the preferred source at/below LOC_PREFERRED_MAX
#                 and the GovInfo backup above it
#   vols 584+   → us_reports_pdf carves the opinion out of the Court's own
#                 bound-volume / preliminary-print PDF, downloaded from
#                 supremecourt.gov into the "US Reports" folder on first use
#                 and reused from there after
# The two are asked at once (see _resolve_pdf_url); the preference decides.
LOC_CUTOFF = 542
# At/below this volume the LOC (Library of Congress) scan is preferred over
# GPO's GovInfo edition; GovInfo is used only when LOC hasn't the volume/page.
LOC_PREFERRED_MAX = 501
GOVINFO_MAX = 583


def us_reports_loc_url(citation: str) -> Optional[str]:
    """
    Return the LOC CDN PDF URL for a US Reports citation, or None if the
    volume falls outside the LOC collection (vols 1-542 only).

    This is the first opinion beginning on the cited page; where a second one
    begins there too, it is filed beside this one (see
    :func:`us_reports_sibling_url`).
    """
    m = US_CITE_RE.search(citation)
    if not m:
        return None
    vol, page = int(m.group(1)), int(m.group(2))
    if vol > LOC_CUTOFF:
        return None
    stem = f"usrep{vol:03d}{page:03d}"
    return (
        f"https://cdn.loc.gov/service/ll/usrep/usrep{vol:03d}/{stem}/{stem}.pdf"
    )


# Two opinions almost never begin on the same page of the U.S. Reports — but
# it happens.  71 U.S. 2 is where both Brobst v. Brobst and Ex parte Milligan
# begin, and each collection files the second alongside the first under a name
# of its own: the LOC appends a letter (usrep071002.pdf, usrep071002a.pdf),
# GovInfo a number (USREPORTS-71-2.pdf, USREPORTS-71-2-2.pdf).  The citation
# alone therefore cannot say which scan is wanted; what settles it is the case
# name each PDF carries in its own title.
LOC_PAGE_SUFFIXES = "abcdefgh"
MAX_PAGE_OPINIONS = 8       # a page beginning a ninth opinion does not exist
LOC_SIBLING_URL_RE = re.compile(r"/usrep\d{6}[a-z]/", re.IGNORECASE)
# The two collections' per-opinion file names, taken apart so a sibling can be
# built from the scan actually in hand — whichever host it came from
# (cdn.loc.gov and tile.loc.gov serve the same files under different paths).
LOC_USREP_URL_RE = re.compile(
    r"^(?P<head>.*/)(?P<stem>usrep\d{6})(?P<suffix>[a-z]*)/"
    r"(?P=stem)(?P=suffix)\.pdf$",
    re.IGNORECASE,
)
GOVINFO_USREP_URL_RE = re.compile(
    r"^(.*/USREPORTS-\d+-\d+)\.pdf$", re.IGNORECASE)

PDF_TITLE_RE = re.compile(rb"/Title\s*(\(|<)")
# The escapes a PDF literal string may carry (PDF 32000-1 7.3.4.2).
PDF_STRING_ESCAPES = {
    b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
    b"(": b"(", b")": b")", b"\\": b"\\",
}


@dataclass(frozen=True)
class UsReportsPageOpinion:
    """One scan of an opinion sharing a U.S. Reports page with another."""
    url: str
    name: str      # the case as the scan's own PDF title names it


def pdf_title(data: bytes) -> str:
    """The ``/Title`` of a PDF, read straight out of its bytes.

    Only as much of a parse as the document information dictionary needs, and
    deliberately tolerant of a *partial* file: the LOC's scans carry theirs in
    the first few kilobytes, so a title can be had from a range request rather
    than a whole opinion.  Returns "" when the bytes in hand hold no title.
    """
    m = PDF_TITLE_RE.search(data or b"")
    if not m:
        return ""
    i = m.end()
    if m.group(1) == b"<":                      # hexadecimal string
        end = data.find(b">", i)
        if end < 0:
            return ""
        digits = re.sub(rb"[^0-9A-Fa-f]", b"", data[i:end])
        if len(digits) % 2:
            digits += b"0"                      # an odd final digit is padded
        try:
            raw = bytes.fromhex(digits.decode("ascii"))
        except ValueError:
            return ""
    else:                                       # literal (…) string
        out = bytearray()
        depth = 1
        while i < len(data):
            ch = data[i:i + 1]
            if ch == b"\\":
                nxt = data[i + 1:i + 2]
                if nxt in PDF_STRING_ESCAPES:
                    out += PDF_STRING_ESCAPES[nxt]
                    i += 2
                    continue
                if nxt.isdigit():               # \ddd, octal, up to 3 digits
                    digits = b""
                    while len(digits) < 3 and data[i + 1:i + 2].isdigit():
                        digits += data[i + 1:i + 2]
                        i += 1
                    out += bytes([int(digits, 8) & 0xFF])
                    i += 1
                    continue
                if nxt in b"\r\n":
                    i += 2                      # a line continuation: both go
                    continue
                out += nxt                      # any other escape is itself
                i += 2
                continue
            if ch == b"(":
                depth += 1
            elif ch == b")":
                depth -= 1
                if depth == 0:
                    break
            out += ch
            i += 1
        else:
            return ""       # the string never ended — a truncated read
        raw = bytes(out)
    if raw[:2] in (b"\xfe\xff", b"\xff\xfe"):
        return raw.decode("utf-16", errors="replace").strip()
    return raw.decode("latin-1", errors="replace").strip()


def us_reports_title_name(title: str) -> str:
    """The case name inside a US Reports scan's title.

    The LOC gives the whole citation — "U.S. Reports: Brobst et al. v. Brobst,
    71 U.S. (4 Wall.) 2 (1867)." — and GovInfo the caption alone, "Brobst et
    al. v. Brobst"; both come back as the second.  The citation is cut at the
    comma *before* the volume number, so a caption carrying commas of its own
    survives.
    """
    text = re.sub(r"^\s*U\.?\s?S\.?\s*Reports:\s*", "", title or "",
                  flags=re.IGNORECASE)
    m = re.search(r",\s*\d+\s+U\.\s?S\.", text)
    if m:
        text = text[:m.start()]
    return re.sub(r"\s+", " ", text).strip(" ,.")


def us_reports_pdf_case_name(url: str) -> str:
    """The case a US Reports scan says it is, read from as little of it as
    will do — the first quarter-megabyte, which is where both collections put
    the title — falling back to the whole file if it is not in there."""
    for headers in ({"Range": "bytes=0-262143"}, {}):
        try:
            resp = web_session.anon_session.get(url, timeout=20, headers=headers)
        except Exception as exc:
            print(f"[usrep] title fetch failed for {url}: {exc}")
            return ""
        if resp.status_code not in (200, 206):
            print(f"[usrep] title fetch {resp.status_code} for {url}")
            return ""
        title = pdf_title(resp.content)
        if title:
            return us_reports_title_name(title)
        if resp.status_code == 200:
            break       # that was the whole scan; it carries no title
    return ""


def us_reports_sibling_url(url: str, number: int) -> Optional[str]:
    """Where the *number*-th opinion beginning on a U.S. Reports page is filed
    (2 = the second one), in the collection the first one's *url* comes from.

    Read off that URL rather than rebuilt from the citation, so the sibling is
    always fetched from the same host and path the scan in hand came from.
    """
    m = GOVINFO_USREP_URL_RE.match(url or "")
    if m:
        return f"{m.group(1)}-{number}.pdf"
    m = LOC_USREP_URL_RE.match(url or "")
    if m and not m.group("suffix"):
        i = number - 2
        if not 0 <= i < len(LOC_PAGE_SUFFIXES):
            return None
        stem = m.group("stem") + LOC_PAGE_SUFFIXES[i]
        return f"{m.group('head')}{stem}/{stem}.pdf"
    return None


us_reports_page_lock = threading.Lock()
us_reports_page_cache: dict[str, list[UsReportsPageOpinion]] = {}


def us_reports_page_opinions(
    citation: str, url: str,
) -> list[UsReportsPageOpinion]:
    """Every scan of an opinion beginning on the page *url* names.

    A sibling is probed for first, so the ordinary page — the one that begins
    a single opinion — costs one HEAD and nothing else.  Only when one exists
    is anything fetched, and then each scan is asked its own name (see
    :func:`us_reports_pdf_case_name`), which is the only thing that tells
    them apart.  A second scan that will not name itself is treated as no
    second scan at all: it could not be chosen between anyway, and a source
    answering 200 to anything would otherwise conjure up a page of them.  An
    empty list means the page begins one opinion, as nearly every page does.
    """
    if not url or LOC_SIBLING_URL_RE.search(url):
        return []       # already one of the siblings: it names itself
    with us_reports_page_lock:
        hit = us_reports_page_cache.get(url)
    if hit is not None:
        return list(hit)

    def exists(candidate: str) -> bool:
        try:
            resp = web_session.anon_session.head(
                candidate, timeout=10, allow_redirects=True)
            return resp.status_code == 200
        except Exception as exc:
            print(f"[usrep] sibling check failed for {candidate}: {exc}")
            return False

    siblings: list[tuple[str, str]] = []       # (url, the name it gives)
    for number in range(2, MAX_PAGE_OPINIONS + 1):
        candidate = us_reports_sibling_url(url, number)
        if not candidate or not exists(candidate):
            break
        name = us_reports_pdf_case_name(candidate)
        if not name and not siblings:
            print(f"[usrep] {citation}: a second scan that names no case; "
                  "reading the page as the one opinion it says it is")
            break
        siblings.append((candidate, name))
    opinions = [
        UsReportsPageOpinion(url, us_reports_pdf_case_name(url)),
        *(UsReportsPageOpinion(u, n) for u, n in siblings),
    ] if siblings else []
    with us_reports_page_lock:
        us_reports_page_cache[url] = opinions
    return list(opinions)


def us_reports_page_choice(
    citation: str, url: str, expected_name: str,
) -> "tuple[str, list[CaseLawPdfChoice]]":
    """Which scan of a U.S. Reports page to open, and what to offer if that
    cannot be told.

    The page is nearly always one opinion's alone, and then this is simply the
    URL that came in.  Where it is not — 71 U.S. 2 begins both Brobst v.
    Brobst and Ex parte Milligan — the case being opened is matched against
    the name each scan carries in its own PDF title, since the citation cannot
    tell them apart.  A name matching none of them, or two of them equally
    well, leaves the first scan and returns every opinion, marked for the
    reader to pick from (see CourtListenerGUI.open_cited_case_pdf) and kept
    for the window's PDF menu; otherwise the list comes back empty.
    """
    try:
        opinions = us_reports_page_opinions(citation, url)
    except Exception as exc:      # never stand between a reader and the scan
        print(f"[usrep] checking {citation} for a second opinion failed: {exc}")
        return url, []
    if not opinions:
        return url, []
    listed = "; ".join(o.name or "unnamed" for o in opinions)
    print(f"[usrep] {citation} begins {len(opinions)} opinions: {listed}")
    matched = (match_page_opinion(opinions, expected_name)
               if expected_name else None)
    if matched is not None:
        print(f"[usrep] {expected_name!r} is the one at {matched.url}")
        return matched.url, []
    print(f"[usrep] could not tell which of them {expected_name!r} is")
    return opinions[0].url, [
        CaseLawPdfChoice(
            cite=citation, url=o.url,
            label=f"{citation} — {o.name}" if o.name
            else f"{citation} — Opinion {i}",
            pick=True, opinion=o,
        )
        for i, o in enumerate(opinions, 1)
    ]


def us_reports_govinfo_url(citation: str) -> Optional[tuple[str, str]]:
    """
    Return (link_url, direct_pdf_url) for a US Reports citation, or None if
    the volume is outside the GovInfo range (vols 2-582).

    GovInfo holds US Reports starting from vol 2, so this also serves as a
    fallback for vols 1-542 when the LOC CDN is unavailable.

    link_url:       https://www.govinfo.gov/link/usreports/{vol}/{page}
    direct_pdf_url: https://www.govinfo.gov/content/pkg/USREPORTS-{vol}/pdf/USREPORTS-{vol}-{page}.pdf
    """
    m = US_CITE_RE.search(citation)
    if not m:
        return None
    vol, page = int(m.group(1)), int(m.group(2))
    if vol > GOVINFO_MAX:
        return None
    link_url = f"https://www.govinfo.gov/link/usreports/{vol}/{page}"
    direct_url = f"https://www.govinfo.gov/content/pkg/USREPORTS-{vol}/pdf/USREPORTS-{vol}-{page}.pdf"
    return link_url, direct_url
