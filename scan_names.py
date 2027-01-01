"""Which reporter's pages a scan prints, and what the scan is called.

A case is reported in several places, and a window, a saved file or a pin
cite has to go by the one whose pages are on screen.
"""

from __future__ import annotations

import os
import re
import tempfile
from typing import Optional

import opinion_location
import slip_opinion
from case_law_files import case_law_reprint_case, slugify_reporter
from citations import reporter_family_in_folder, split_note_pin
from cite_forms import bluebook_display_name, normalized_us_cite, west_cite


def build_default_filename(item: dict) -> str:
    """A sanitized file name for an opinion — its Bluebook citation, with
    anything a file system would object to replaced.  One that says neither
    which report a scan is of nor which a text follows is a state case's by
    the reporter it is cited by."""
    if not (item.get("_us_reports_cite") or item.get("_scan_cite")):
        item = {**item, "_scan_cite": west_cite(item.get("citation"))}
    safe = "".join(
        c if c.isalnum() or c in " .,()-_'&" else "_"
        for c in bluebook_display_name(item)
    )[:120].strip()
    return safe


def scan_citation_item(item: dict, url: str, printed_us_cite: str = "") -> dict:
    """*item* narrowed to the reporter the scan on screen actually prints.

    A case commonly carries three or four parallel citations, and naming a
    window — or a saved file — after all of them describes pages the reader is
    not looking at.  A U.S. Reports scan is filed under its U.S. cite: the one
    the pagination in it belongs to, printed on the page when the analysis
    could read it, else the U.S. cite among those known.  Any other reporter's
    scan is filed under the reporter its own file names — a Supreme Court
    Reporter scan by the S. Ct. pages it prints — and a scan whose file names
    no reporter at all keeps the ordinary preference order.
    """
    narrowed = dict(item)
    us_cite = normalized_us_cite(printed_us_cite or "")
    if not us_cite and is_us_reports_pdf(url):
        us_cite = next(
            (normalized_us_cite(c) for c in (item.get("citation") or [])
             if normalized_us_cite(c)),
            "",
        )
    if us_cite:
        narrowed["_us_reports_cite"] = us_cite
        return narrowed
    scan_cite = case_law_reporter_cite(url)
    if scan_cite:
        narrowed["_scan_cite"] = scan_cite
    return narrowed


def named_temp_pdf_path(stem: str) -> str:
    """A path in the system temp directory named ``<stem>.pdf``, so a PDF handed
    to the OS print dialog already carries its Bluebook file name — if the user
    then "Save As" from the viewer, the suggested name is already right (instead
    of a random ``tmpXXXX.pdf``).

    When that name is already taken, a number is appended (" (2)", " (3)", …);
    if no free variant can be found, the base name is reused (overwriting the
    existing file)."""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (stem or "").strip()).strip()
    stem = stem[:120].strip(" .") or "opinion"
    tmpdir = tempfile.gettempdir()
    base = os.path.join(tmpdir, f"{stem}.pdf")
    if not os.path.exists(base):
        return base
    for n in range(2, 1000):
        cand = os.path.join(tmpdir, f"{stem} ({n}).pdf")
        if not os.path.exists(cand):
            return cand
    return base  # couldn't differentiate — overwrite the existing file


def scan_printed_cite(url: str, cites=(), printed_us_cite: str = "") -> str:
    """The one citation whose pages the scan at *url* actually prints, or "".

    The same narrowing that names the window and the files it saves (see
    :func:`scan_citation_item`): a U.S. Reports scan prints U.S. pages, any
    static.case.law scan prints the reporter its own file names, and a scan
    from anywhere else — a slip opinion, CourtListener's stored copy — names
    no reporter of its own.
    """
    narrowed = scan_citation_item(
        {"citation": [c for c in cites if c]}, url, printed_us_cite)
    return str(
        narrowed.get("_us_reports_cite") or narrowed.get("_scan_cite") or ""
    ).strip()


# US Reports scans (LOC CDN "usrepNNN…" and GovInfo "USREPORTS-…") have a small
# type block centred on a large page; a roomier margin reads better than the
# default.  Detected from the resolved PDF URL.
def is_us_reports_pdf(url: str) -> bool:
    u = (url or "").lower()
    return "usrep" in u or "usreports-" in u


def is_statutes_at_large_pdf(url: str) -> bool:
    """Whether *url* is GovInfo's scan of a page of the Statutes at Large —
    its stable link (``/link/statute/79/437``) or the file it leads to
    (``STATUTE-79-Pg437.pdf``)."""
    return bool(re.search(r"/link/statute/|/STATUTE-\d", url or "",
                          re.IGNORECASE))


# The Harvard CAP scans on static.case.law redact still-copyrighted West
# material with big solid black rectangles baked into the page images; the
# print path whitens those (see whiten_pdf_redactions).  Detected from the
# resolved PDF URL so official court/RECAP/CommonLII scans are never touched.
def is_redacted_case_pdf(url: "Optional[str]") -> bool:
    return "case.law" in (url or "").lower()


CASE_LAW_URL_RE = re.compile(
    r"static\.case\.law/([^/]+)/(\d+)/case-pdfs/0*(\d+)-\d+\.pdf", re.I)

#: Reverse of slugify_reporter for the reporters case.law hosts — federal,
#: regional, and the states' official series — so a bare URL still yields a
#: citation when neither the metadata JSON nor any caller supplied one.
CASE_LAW_SLUG_REPORTERS = {slugify_reporter(_r): _r for _r in (
    # Federal
    "U.S.", "S. Ct.", "L. Ed.", "L. Ed. 2d", "F.", "F.2d", "F.3d", "F.4th",
    "F. App'x", "F. Cas.", "F. Supp.", "F. Supp. 2d", "F. Supp. 3d", "F.R.D.",
    "Fed. Cl.", "B.R.", "U.S. App. D.C.",
    # Regional
    "A.", "A.2d", "A.3d", "N.E.", "N.E.2d", "N.E.3d", "N.W.", "N.W.2d",
    "P.", "P.2d", "P.3d", "S.E.", "S.E.2d", "S.W.", "S.W.2d", "S.W.3d",
    "So.", "So. 2d", "So. 3d",
    # State-focused West series
    "Cal. Rptr.", "Cal. Rptr. 2d", "Cal. Rptr. 3d", "N.Y.S.", "N.Y.S.2d",
    "N.Y.S.3d", "Ill. Dec.",
    # State official reporters
    "Ala.", "Alaska", "Ariz.", "Ariz. App.", "Ark.", "Cal.", "Cal. 2d",
    "Cal. 3d", "Cal. 4th", "Cal. 5th", "Cal. App.", "Cal. App. 2d",
    "Cal. App. 3d", "Cal. App. 4th", "Cal. App. 5th", "Colo.", "Conn.",
    "Conn. App.", "D.C.", "Del.", "Del. Ch.", "Fla.", "Ga.", "Ga. App.",
    "Haw.", "Idaho", "Ill.", "Ill. 2d", "Ill. App.", "Ill. App. 2d",
    "Ill. App. 3d", "Ind.", "Ind. App.", "Iowa", "Kan.", "Kan. App. 2d",
    "Ky.", "La.", "Mass.", "Mass. App. Ct.", "Md.", "Md. App.", "Me.",
    "Mich.", "Mich. App.", "Minn.", "Miss.", "Mo.", "Mont.", "N.C.",
    "N.C. App.", "N.D.", "N.H.", "N.J.", "N.J. Super.", "N.M.", "N.Y.",
    "N.Y.2d", "N.Y.3d", "A.D.", "A.D.2d", "A.D.3d", "Misc.", "Misc. 2d",
    "Misc. 3d", "Neb.", "Nev.", "Ohio St.", "Ohio St. 2d", "Ohio St. 3d",
    "Ohio App.", "Okla.", "Okla. Crim.", "Or.", "Or. App.", "Pa.",
    "Pa. Super.", "Pa. Commw.", "R.I.", "S.C.", "S.D.", "Tenn.", "Tex.",
    "Tex. Crim.", "Utah", "Utah 2d", "Va.", "Va. App.", "Vt.", "W. Va.",
    "Wash.", "Wash. 2d", "Wash. App.", "Wis.", "Wis. 2d", "Wyo.")}


def case_law_reporter_cite(url: str) -> str:
    """Reporter, volume, and first page encoded by a static.case.law URL —
    the original's first page, for a reprinted volume's (see
    case_law_reprint_case)."""
    match = CASE_LAW_URL_RE.search(url or "")
    if not match:
        return ""
    reprint = case_law_reprint_case(url)
    family = reporter_family_in_folder(match.group(1).lower())
    reporter = (family.canonical if family is not None else
                CASE_LAW_SLUG_REPORTERS.get(match.group(1).lower()))
    if reprint is not None and reporter:
        return f"{reprint.book} {reporter} {reprint.first}"
    reporter = CASE_LAW_SLUG_REPORTERS.get(match.group(1).lower())
    if not reporter:
        return ""
    return (
        f"{int(match.group(2))} {reporter} "
        f"{int(match.group(3))}"
    )


#: How far into a page to look for the reporter page number printed on it: a
#: reporter puts it in the running head or in the footer, so the outermost two
#: lines at each end are all that is read.
FOLIO_LINES = 2
#: A bare number at one end of such a line.  Anything else on it is the case
#: name or the reporter's own title, and says nothing about the page.
FOLIO_RE = re.compile(r"^\s*(\d{1,4})\b|\b(\d{1,4})\s*$")
#: Figures a line reader has split apart.  Glyph boxes are the *ink*, and a
#: "1" leaves far more room after it than the type's own advance, so a page
#: number can arrive as "1 13" — digits parted by nothing but that gap belong
#: to one number.
SPACED_DIGITS_RE = re.compile(r"(?<=\d)[ \t]+(?=\d)")


def printed_page_numbers(pdf_pages) -> "dict[int, int]":
    """The reporter page number printed on each page of a scan, by page index.

    Pages that print nothing readable — a plate, a cover, an OCR failure — are
    simply absent, so the result is a check on the arithmetic rather than a
    replacement for it."""
    found: "dict[int, int]" = {}
    for index, chars in enumerate(pdf_pages or ()):
        try:
            lines = slip_opinion.group_lines(list(chars or ()))
        except Exception:
            continue
        if not lines:
            continue
        for line in list(lines[:FOLIO_LINES]) + list(lines[-FOLIO_LINES:]):
            text = SPACED_DIGITS_RE.sub(
                "", getattr(line, "text", "") or "")
            match = FOLIO_RE.search(text)
            if match:
                found[index] = int(match.group(1) or match.group(2))
                break
    return found


def pin_page_number(pin: str) -> "Optional[int]":
    """The reporter page a pin cite names — the first of a range, with any
    footnote marker set aside.  None when it names no page at all."""
    page, _notes = split_note_pin(str(pin or ""))
    match = re.search(r"\d{1,5}", page or "")
    return int(match.group(0)) if match else None


def scan_page_for_pin(scan_cite: str, pin: str, cite: str = "",
                      pdf_pages=None, url: str = "") -> "Optional[int]":
    """Which page of a scan prints the page a pin cite names — 0-based.

    Answered only when the pin belongs to the reporter the scan itself prints.
    A pin is a page number in one reporter's volume: "410 U.S. at 153" locates
    nothing in a Supreme Court Reporter scan, whose pages break elsewhere, so a
    link whose citation names a different reporter from the file that was found
    for it gets no jump rather than a wrong one.

    Where the reporters agree, the scans run one printed page to a page of the
    file, so the offset from the case's own first page is the answer.  When the
    pages print their numbers, that arithmetic is checked against them — and a
    printed number wins, since a volume slice can carry a cover leaf.

    The scan *url* of a reprint that sets two or more of the original's pages
    on each of its own (see case_law_reprint_case) is the exception: the
    page is the one the original's page begins on — the last whose head (the
    number printed at its top, else the index's) is not past it.
    """
    scan = opinion_location.parse_reporter_cite(scan_cite)
    target = pin_page_number(pin)
    if scan is None or target is None or target < scan.page:
        return None
    if cite:
        linked = opinion_location.parse_reporter_cite(cite)
        if linked is not None and linked.reporter_key != scan.reporter_key:
            return None
    printed = printed_page_numbers(pdf_pages) if pdf_pages else {}
    reprint = case_law_reprint_case(url)
    if reprint is not None and reprint.first == scan.page:
        heads = list(reprint.heads)
        for index, number in printed.items():
            # The foot's number is the reprint's own page, never the case's.
            if index < len(heads) and reprint.first <= number <= reprint.last:
                heads[index] = number
        return reprint._replace(heads=tuple(heads)).pdf_page(target)
    guess = target - scan.page
    if printed:
        if printed.get(guess) == target:
            return guess
        exact = [index for index, number in printed.items()
                 if number == target]
        if len(exact) == 1:
            return exact[0]
    if pdf_pages is not None and guess >= len(pdf_pages):
        return None
    return guess
