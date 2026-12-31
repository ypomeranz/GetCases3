"""A case's scan and text at static.case.law, by its citation.

The Caselaw Access Project's files are named by reporter, volume and page.
The volume's own list of cases settles which file is the case asked for,
where several begin on one page, where the page is inside a case, and where
the volume scanned is a reprint with pages of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

import case_law_reprints
import neutral_cites
import web_session
from bluebook_names import abbreviate_case_name, normal_case_caption
from case_law_parse import parse_case_law_html, parse_case_law_json
from case_matching import (
    is_the_named_case,
    match_tier,
    NAME_MATCH_MIN,
    name_match_score,
    name_parties,
)
from case_search import PIN_AS_CITE_SPAN
from citations import (
    case_law_reporter_slug,
    reporter_family,
    reporter_family_in_folder,
    state_nominative_cites,
)
from cite_forms import (
    CAP_SCOTUS_RE,
    CITE_PARSE_RE,
    NOISE_CITE_RE,
    NONSTANDARD_CITE_RE,
    normalized_us_cite,
    official_series_cites,
)
from court_catalog import state_of_court
from load_watch import in_parallel
from parallel_cites import parallel_cite
from pdf_fetch import shared_pdf_answer


def slugify_reporter(reporter: str) -> str:
    """
    Convert a reporter abbreviation to the slug used by static.case.law.

    The Caselaw Access Project slugify rules:
      1. Lowercase
      2. Spaces → hyphens
      3. Remove all characters that are not alphanumeric or hyphens
      4. Collapse consecutive hyphens; strip leading/trailing hyphens

    Examples:
      "F.2d"        → "f2d"
      "F.3d"        → "f3d"
      "F. Supp."    → "f-supp"
      "F. Supp. 2d" → "f-supp-2d"
      "F. App'x"    → "f-appx"
      "Cal."        → "cal"
      "N.E.2d"      → "ne2d"
    """
    canonical = case_law_reporter_slug(reporter)
    if canonical:
        return canonical
    # Initials set apart the way the U.S. Reports print them — "N. E.",
    # "S. W. 2d", "P. 2d" — are CAP's "ne", "sw2d", "p2d", not "n-e": close
    # them up first.  A word ("F. Supp. 2d", "Cal. App. 3d") keeps its hyphen.
    reporter = re.sub(r"(?<![A-Za-z])([A-Za-z]\.)\s+(?=[A-Za-z]\.|\d)",
                      r"\1", reporter)
    s = reporter.lower()
    s = s.replace(" ", "-")
    s = re.sub(r"[^a-z0-9-]", "", s)
    s = re.sub(r"-+", "-", s)
    s = s.strip("-")
    return s


def names_two_books(citation: str) -> bool:
    """Whether *citation* names its reporter by a name two books share —
    "1 Charlton 13" (R.M. Charlton's or T.U.P. Charlton's), "1 Dud. 7"
    (Georgia's Dudley or South Carolina's), "4 Met. 111" (45 Mass. or 61
    Ky.).  static.case.law is asked only by its readings (see
    _readings_to_ask): the "charlton" folder the bare name would point to is
    R.M.'s alone."""
    return len(state_nominative_cites(citation)) > 1


def static_case_law_url(citation: str) -> Optional[str]:
    """
    Return the PDF URL candidate on static.case.law for a citation string
    such as '410 F.2d 1234', or None if the citation cannot be parsed — or
    names a reporter two books share (see :func:`names_two_books`), or no
    book at all ("2015-Ohio-77").

    URL pattern:
      https://static.case.law/{reporter-slug}/{volume}/case-pdfs/{page:04d}-01.pdf
    """
    citation = re.sub(r"<[^>]+>", "", citation).strip()
    m = CITE_PARSE_RE.match(citation)
    if (not m or names_two_books(citation)
            or neutral_cites.is_cite(citation)):
        return None
    vol, reporter, page = m.group(1), m.group(2).strip(), m.group(3)
    slug = slugify_reporter(reporter)
    if not slug:
        return None
    return f"https://static.case.law/{slug}/{vol}/case-pdfs/{int(page):04d}-01.pdf"


CASE_LAW_FILE_URL_RE = re.compile(
    r"^(https://static\.case\.law/([^/]+)/([^/]+)/(?:case-pdfs|cases))/"
    r"(\d+)-(\d+)\.(pdf|json)$", re.IGNORECASE)

#: Any of a static.case.law case's three files: its scan, its JSON, its HTML.
CASE_LAW_ANY_FILE_RE = re.compile(
    r"^https://static\.case\.law/([^/]+)/([^/]+)/(?:case-pdfs|cases|html)/"
    r"(\d+-\d+)\.(?:pdf|json|html)$", re.IGNORECASE)


def case_law_reprint_case(url: str) -> "Optional[case_law_reprints.ReprintCase]":
    """The case a static.case.law file holds where its volume was scanned
    from a reprint that sets two or more of the original's pages on each of
    its own (17 and 18 Wend.; see case_law_reprints): the original pages it
    runs and where each begins in its scan.  None for any other file."""
    m = CASE_LAW_ANY_FILE_RE.match((url or "").strip())
    if not m:
        return None
    return case_law_reprints.case_of_file(m.group(1).lower(), m.group(2),
                                          m.group(3))


def case_law_true_cite(cite: str, url: str) -> str:
    """*cite* — a citation static.case.law gives the case in file *url* — by
    the volume and page the case begins at in the original, where the
    volume's list cites it otherwise: 18 Wend.'s file 0045-01, listed "18
    Wend. 45", is Judges of the Oneida Common Pleas, 18 Wend. 79; 17 La.'s
    0362-01, listed "17 La. 1", is Leefe v. Walker, 18 La. 1 — 18 La. is
    bound in with 17 La. in the reprint scanned."""
    m = CASE_LAW_ANY_FILE_RE.match((url or "").strip())
    cm = CITE_PARSE_RE.fullmatch(re.sub(r"\s+", " ", str(cite or "")).strip())
    case = case_law_reprint_case(url)
    if not (m and cm and case is not None) or (
            (case.book, case.first) == (m.group(2), case.listed)):
        return cite
    vol, reporter, page = cm.group(1), cm.group(2).strip(), int(cm.group(3))
    if (vol != m.group(2) or page != case.listed
            or slugify_reporter(reporter) != m.group(1).lower()):
        return cite
    return f"{case.book} {reporter} {case.first}"


def with_true_citations(data, url: str):
    """A static.case.law case JSON with its citations put as
    :func:`case_law_true_cite` puts them (a copy; *data* where nothing
    changes)."""
    if not isinstance(data, dict) or case_law_reprint_case(url) is None:
        return data
    rows = []
    for row in data.get("citations") or []:
        if isinstance(row, dict) and row.get("cite"):
            row = dict(row, cite=case_law_true_cite(str(row["cite"]), url))
        rows.append(row)
    return dict(data, citations=rows)


#: (reporter slug, volume) → ({citation key: file stems}, {file stem: case
#: name}, {file stem: pages it runs}), filled as volumes are read — see
#: :func:`case_law_volume`.
CASE_LAW_VOLUMES: dict = {}


#: "vol reporter page", or "vol reporter " — the start of a volume's keys.
CASE_LAW_KEY_RE = re.compile(r"\s*(\d+)\s+(.+?)(?:\s+(\d+))?\s*")


def case_law_cite_key(cite: str) -> str:
    """A citation reduced to what CAP's spelling and a brief's agree on:
    "237 N. Y. 193" and "237 N.Y. 193" are both "237ny193".  A reporter that
    goes by more than one name is read by its Bluebook one, and CAP's own
    name for a folder's reporter as that reporter, so CAP's "1 Charlton 1"
    (in its "charlton" folder) and an opinion's "1 R. Charlton 1" are both
    "1rmcharlt1"."""
    cite = str(cite or "")
    m = CASE_LAW_KEY_RE.fullmatch(cite)
    family = (reporter_family(m.group(2))
              or reporter_family_in_folder(slugify_reporter(m.group(2)))
              if m else None)
    if family is not None:
        cite = f"{m.group(1)} {family.canonical} {m.group(3) or ''}"
    return re.sub(r"[\s.]", "", cite).lower()


def case_law_volume(slug: str, vol: str) -> "tuple[dict, dict, dict]":
    """One static.case.law volume's list of its cases, read once from its
    CasesMetadata.json: each citation and the file(s) CAP keeps its case in —
    ``{"10johns263": ("0267-01",), …}`` — and each file's case name and the
    number of pages it runs (0 where the list doesn't say).  Empty when the
    list can't be had, and then the caller goes by the citation's page, as it
    always did; only a definite answer is kept, so a network hiccup is asked
    again next time."""
    key = (slug, vol)
    if key in CASE_LAW_VOLUMES:
        return CASE_LAW_VOLUMES[key]
    url = f"https://static.case.law/{slug}/{vol}/CasesMetadata.json"
    try:
        resp = web_session.anon_session.get(url, timeout=15)
        status = resp.status_code
        data = resp.json() if status == 200 else None
    except Exception as exc:
        print(f"[case.law] volume list failed {url}: {exc}")
        return {}, {}, {}
    files: dict = {}
    names: dict = {}
    lengths: dict = {}
    if status == 200 and isinstance(data, list):
        for case in data:
            if not isinstance(case, dict):
                continue
            stem = str(case.get("file_name") or "").strip()
            if not re.fullmatch(r"\d+-\d+", stem):
                continue
            name = str(case.get("name_abbreviation") or case.get("name") or "")
            names[stem] = re.sub(r"\s+", " ", name).strip()
            # A reprinted volume's pages are the reprint's: the original's,
            # which the citations carry, are case_law_reprints'.
            here = f"https://static.case.law/{slug}/{vol}/cases/{stem}.json"
            reprint = case_law_reprint_case(here)
            try:
                lengths[stem] = (reprint.last - reprint.first + 1
                                 if reprint is not None else
                                 int(case.get("last_page"))
                                 - int(case.get("first_page")) + 1)
            except (TypeError, ValueError):
                lengths[stem] = 0
            for c in case.get("citations") or ():
                ck = case_law_cite_key(case_law_true_cite(
                    c.get("cite") if isinstance(c, dict) else "", here))
                if ck and stem not in files.get(ck, ()):
                    files[ck] = files.get(ck, ()) + (stem,)
    elif status != 404:
        print(f"[case.law] {status} for the volume list {url}")
        return {}, {}, {}
    CASE_LAW_VOLUMES[key] = (files, names, lengths)
    return files, names, lengths


def case_law_volume_files(slug: str, vol: str) -> "dict[str, tuple]":
    """Each citation in one static.case.law volume, and the file(s) CAP keeps
    its case in (see :func:`case_law_volume`)."""
    return case_law_volume(slug, vol)[0]


def case_law_page_cases(cite: str) -> "list[CaseLawPageOpinion]":
    """Every case CAP's volume lists at *cite*, for telling apart the cases
    that share one page.  A page of the U.S. Reports' orders begins a dozen of
    them — 498 U.S. 807 lists eleven grants of certiorari, California v.
    Acevedo's among them — each a file of its own.  Empty when the volume
    can't be read or the citation isn't in it."""
    url = static_case_law_url(cite)
    m = CASE_LAW_FILE_URL_RE.match(url or "")
    if not m:
        return []
    files, names, lengths = case_law_volume(m.group(2), m.group(3))
    base = f"https://static.case.law/{m.group(2)}/{m.group(3)}"
    return [
        CaseLawPageOpinion(
            f"{base}/case-pdfs/{stem}.pdf", f"{base}/cases/{stem}.json",
            names.get(stem, ""), pages=lengths.get(stem, 0))
        for stem in files.get(case_law_cite_key(cite), ())
    ]


def orders_only(page_cases: list) -> bool:
    """Whether every case beginning on a page is an order — a page of the
    U.S. Reports' orders, each entry a paragraph or two, rather than the rare
    page two opinions begin on (71 U.S. 2, Brobst v. Brobst beside Ex parte
    Milligan).  Any file of such a page shows the same page."""
    return len(page_cases) > 1 and all(
        1 <= getattr(c, "pages", 0) <= 2 for c in page_cases)


def case_law_listed_url(cite: str, url: str) -> str:
    """*url* — a static.case.law file named from *cite*'s page — re-pointed
    to the file CAP actually keeps that case in, where its volume says it is
    somewhere else.

    CAP names a case's files by the page labels of the book it scanned, and
    in an early reporter reprinted with new pagination those are not the
    pages the citations carry: every label in 10 Johns. runs four ahead, so
    "0263-01" is Spencer v. Southwick, 10 Johns. 259, and Bell v. Clapp, 10
    Johns. 263, is "0267-01" — built from the page, the link opened the wrong
    case.  The volume's own list of its cases says which file each citation
    is in.  A citation it does not list, or lists on the very page it names,
    is left to the page as before (where the -02 of a shared page is chosen
    by the case's name).

    In a volume scanned from a reprint that sets two or more of the
    original's pages on each of its own (see case_law_reprints) no file is
    named by a page a citation carries: the case beginning at it is the one
    the index of the reprint gives — the first, where several do (they are
    told apart as any page's are, see case_law_page_opinions) — and a page
    no case begins at has no file ("")."""
    m = CASE_LAW_FILE_URL_RE.match(url or "")
    if not m:
        return url
    if case_law_reprints.volume(m.group(2).lower(), m.group(3)):
        cm = CITE_PARSE_RE.match(str(cite or "").split("@", 1)[0].strip())
        begun = case_law_reprints.cases_at(
            m.group(2).lower(), m.group(3), int(cm.group(3))) if cm else []
        if not begun:
            print(f"[case.law] no case begins at {cite!r} in the reprint "
                  f"static.case.law scanned")
            return ""
        stem = begun[0].stem
        if stem != f"{m.group(4)}-{m.group(5)}":
            print(f"[case.law] {cite!r} is the reprint's {stem}")
        return f"{m.group(1)}/{stem}.{m.group(6)}"
    stems = case_law_volume_files(m.group(2), m.group(3)).get(
        case_law_cite_key(cite), ())
    pages = {int(s.split("-")[0]) for s in stems}
    if len(pages) != 1 or pages == {int(m.group(4))}:
        return url
    stem = stems[0] if len(stems) == 1 else f"{min(pages):04d}-01"
    print(f"[case.law] {cite!r} is filed as {stem}, not by its page")
    return f"{m.group(1)}/{stem}.{m.group(6)}"


def case_law_named_url(cite: str, url: str, name: str) -> str:
    """*url* — the static.case.law file *cite* names (see
    :func:`case_law_listed_url`) — checked against the case the citation
    names: *url* itself when the volume's list says a case of that name
    begins there (or says nothing to the contrary), the file of the one case
    in the volume that answers to *name* when the page begins another case,
    and "" when none or several do.

    Some volumes were printed more than once, paginated differently, and CAP
    scanned another printing than the one an opinion cites.  20 N.C. is 3 and
    4 Dev. & Bat. in one book: the Supreme Court cites "State v. Manuel, 20
    N.C. 144", the page of the reprint that runs the two on, but CAP's 20
    N.C. keeps the first one's own pages — State v. Manuel is 20 N.C. 20
    there, and page 144 begins Carpenter v. Wall, which opened in its place.
    Only a name that shares no distinctive party with the case at the page
    sends the lookup elsewhere; a page of several cases is left to the
    callers, which tell them apart by name (see case_law_page_opinions)."""
    m = CASE_LAW_FILE_URL_RE.match(url or "")
    cm = CITE_PARSE_RE.match((cite or "").split("@", 1)[0].strip())
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    if not (m and cm and name and len(name_parties(name)) == 2):
        return url
    files, names, _lengths = case_law_volume(m.group(2), m.group(3))
    page = m.group(4)
    on_page = [stem for stem in names if stem.split("-")[0] == page]
    if not on_page or any(
            max(match_tier(name, names[stem]), match_tier(names[stem], name))
            >= 1 for stem in on_page):
        return url
    prefix = case_law_cite_key(f"{cm.group(1)} {cm.group(2).strip()} ")
    named = sorted({
        stem for key, stems in files.items()
        if key.startswith(prefix) and key[len(prefix):].isdigit()
        for stem in stems if is_the_named_case(name, names.get(stem, ""))})
    held = names[on_page[0]]
    if len(named) != 1:
        print(f"[case.law] {cite!r} begins {held!r} in static.case.law's "
              f"printing, and {len(named) or 'no'} case(s) there answer to "
              f"{name!r}")
        return ""
    print(f"[case.law] {cite!r} begins {held!r} in static.case.law's "
          f"printing; {name!r} is its file {named[0]}")
    return f"{m.group(1)}/{named[0]}.{m.group(6)}"


#: Opinions this old cite a case by the page they draw on as often as by the
#: page it begins on (see case_law_case_containing_page).
PAGE_INSIDE_CASE_BEFORE = 1900


def case_law_case_containing_page(
        cite: str, name: str = "") -> "Optional[tuple[str, str]]":
    """The case a page cited as though a case began there falls inside, by
    static.case.law's list of the cases in its volume: ``(the case's own
    citation, its name)``, or None.

    The old reports cite the page they draw on, not always the page the case
    begins on: "So as to trover. 1 Chit. Pl. 150; 8 Johns. 435; 7 Johns. 9;
    … 11 Johns. 385" (Corfield v. Coryell, 6 F. Cas. 546 (C.C.E.D. Pa.
    1823)) — no case begins at 8 Johns. 435, which is the fourth page of
    Putnam v. Wyley, 8 Johns. 432–36; 11 Johns. 385 is in Van Brunt v.
    Schenck, 11 Johns. 377–89.  The case is the last to begin before the page
    — of several begun on one page, the last of them — so long as it runs on
    to the page, as far as the list says it runs (or :data:`PIN_AS_CITE_SPAN`
    pages, where it says nothing).

    A reporter that goes by another name is looked for under the official
    series it was folded into (see official_series_cites), as
    static.case.law files it: "9 Wheaton 204" is 22 U.S. 204, the 204th page
    of Gibbons v. Ogden, 22 U.S. 1–240, which there is no "wheat" folder to
    say; "19 Pick. 234" is 36 Mass. 234.  The case comes back by the official
    citation.  Where the name could be two states' series ("4 Met.") and
    both have a case running over the page, the name must say which.

    None where a case begins at the page (that one is the case), where no
    volume's list can be read, and where *name* is given and the case is not
    the one it names."""
    base = (cite or "").split("@", 1)[0].strip()
    cm = CITE_PARSE_RE.match(base)
    if not cm:
        return None
    page = int(cm.group(3))
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    found: list[tuple[str, str]] = []
    for form in dict.fromkeys([base, *official_series_cites(base)]):
        fm = CITE_PARSE_RE.match(form)
        m = CASE_LAW_FILE_URL_RE.match(static_case_law_url(form) or "")
        if not (fm and m):
            continue
        files, names, lengths = case_law_volume(m.group(2), m.group(3))
        if not files:
            continue
        if case_law_cite_key(form) in files:
            return None
        vol, rep = fm.group(1), fm.group(2).strip()
        prefix = case_law_cite_key(f"{vol} {rep} ")
        begun = sorted(
            (int(key[len(prefix):]), stem) for key, stems in files.items()
            if key.startswith(prefix) and key[len(prefix):].isdigit()
            for stem in stems if int(key[len(prefix):]) < page)
        if not begun:
            continue
        first, stem = begun[-1]
        length = lengths.get(stem, 0)
        if page > (first + length - 1 if length > 0
                   else first + PIN_AS_CITE_SPAN):
            continue
        held = names.get(stem, "")
        if name and not is_the_named_case(name, held):
            continue
        found.append((f"{vol} {rep} {first}", held))
    if len(found) != 1:
        if found:
            print(f"[case.law] {cite!r} is a page of {len(found)} cases, "
                  f"one in each series it may mean: "
                  f"{', '.join(c for c, _n in found)}")
        return None
    print(f"[case.law] {cite!r} is a page of {found[0][1]!r}, {found[0][0]}")
    return found[0]


@dataclass(frozen=True)
class CaseLawPdfChoice:
    cite: str
    url: str
    label: str = ""
    #: One of several cases beginning on the cited page, which the case's
    #: name could not tell apart: the reader is asked which is meant (see
    #: CourtListenerGUI.open_cited_case_pdf) rather than shown the first.
    pick: bool = False
    #: The page opinion it is (a CaseLawPageOpinion), for asking by name.
    opinion: object = field(default=None, compare=False, hash=False)


@dataclass(frozen=True)
class CaseLawPageOpinion:
    """One CAP opinion sharing a reporter page with one or more others."""
    url: str
    json_url: str
    name: str
    #: CAP's court slug, so the label can apply rule 10.2.1(f) to a
    #: "People of the State of …" caption.
    court_id: str = ""
    #: How many pages it runs, where the volume's list says (0 where not).
    pages: int = 0
    #: Its own citation and "(Ga. 1811)", where the cases to choose among
    #: are in different books — the readings of a reporter's name two books
    #: share (see _readings_to_ask) — and the case's name alone can't say
    #: which book each is in.
    cite: str = ""
    paren: str = ""


CASE_LAW_NUMBERED_PDF_RE = re.compile(
    r"^(https://static\.case\.law/.*/case-pdfs/\d+)-(\d+)\.pdf$",
    re.IGNORECASE,
)


def case_law_numbered_pdf_url(url: str, number: int) -> Optional[str]:
    """Sibling ``-NN.pdf`` URL for a static.case.law per-case PDF."""
    m = CASE_LAW_NUMBERED_PDF_RE.match((url or "").strip())
    if not m or number < 1:
        return None
    width = max(2, len(m.group(2)))
    return f"{m.group(1)}-{number:0{width}d}.pdf"


def case_law_json_for_pdf_url(url: str) -> Optional[str]:
    """The CAP metadata JSON published beside a per-case PDF URL."""
    if not CASE_LAW_NUMBERED_PDF_RE.match((url or "").strip()):
        return None
    return re.sub(
        r"/case-pdfs/(\d+-\d+)\.pdf$", r"/cases/\1.json",
        url, flags=re.IGNORECASE,
    )


def case_law_page_opinions(url: str) -> list[CaseLawPageOpinion]:
    """Discover all CAP opinions whose PDF begins on the same reporter page.

    CAP names the first ``NNNN-01.pdf`` and, rarely, puts another opinion that
    begins on that page at ``-02.pdf`` (then ``-03.pdf``, and so on).  A second
    PDF is probed first; only when it exists are all sibling JSON files fetched
    for their authoritative case names.  An empty list means the URL is not an
    ``-01`` CAP PDF or no second opinion exists.

    In a reprinted volume (see case_law_reprint_case) the files of one page
    are the reprint's page's, which holds cases of more than one of the
    original's: there the cases beginning at the original page are the ones,
    whatever their files, as the index of the reprint names them.
    """
    reprint = case_law_reprint_case(url)
    if reprint is not None:
        m = CASE_LAW_ANY_FILE_RE.match(url.strip())
        base = f"https://static.case.law/{m.group(1)}/{m.group(2)}"
        mates = case_law_reprints.cases_at(m.group(1).lower(), m.group(2),
                                           reprint.first, book=reprint.book)
        return [CaseLawPageOpinion(
            f"{base}/case-pdfs/{c.stem}.pdf", f"{base}/cases/{c.stem}.json",
            c.name, pages=c.last - c.first + 1)
            for c in mates] if len(mates) > 1 else []
    m = CASE_LAW_NUMBERED_PDF_RE.match((url or "").strip())
    if not m or int(m.group(2)) != 1:
        return []

    def exists(candidate: str) -> bool:
        try:
            resp = web_session.anon_session.head(
                candidate, timeout=10, allow_redirects=True)
            return resp.status_code == 200
        except Exception as exc:
            print(f"[case.law] sibling check failed for {candidate}: {exc}")
            return False

    second = case_law_numbered_pdf_url(url, 2)
    if not second or not exists(second):
        return []

    pdf_urls = [url, second]
    for number in range(3, 100):
        candidate = case_law_numbered_pdf_url(url, number)
        if not candidate or not exists(candidate):
            break
        pdf_urls.append(candidate)

    out: list[CaseLawPageOpinion] = []
    for pdf_url in pdf_urls:
        json_url = case_law_json_for_pdf_url(pdf_url) or ""
        name = ""
        court_id = ""
        if json_url:
            try:
                resp = web_session.anon_session.get(json_url, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict):
                        name = re.sub(
                            r"\s+", " ", str(
                                data.get("name_abbreviation")
                                or data.get("name") or ""
                            ),
                        ).strip()
                        court = data.get("court")
                        if isinstance(court, dict):
                            court_id = str(court.get("slug") or "").strip()
            except Exception as exc:
                print(f"[case.law] metadata fetch failed {json_url}: {exc}")
        out.append(CaseLawPageOpinion(pdf_url, json_url, name, court_id))
    return out


def case_law_opinion_name(opinion: CaseLawPageOpinion) -> str:
    """Readable, Bluebook-abbreviated label for a CAP page choice."""
    if not opinion.name:
        return ""
    try:
        return abbreviate_case_name(
            normal_case_caption(opinion.name),
            court_state=state_of_court(opinion.court_id),
        )
    except Exception as exc:
        print(f"[case.law] abbreviating {opinion.name!r}: {exc}")
        return opinion.name


def match_page_opinion(opinions: list, expected_name: str):
    """The one opinion of a shared page that a source's case name names.

    Serves any page whose scans have to be told apart by their captions — the
    CAP opinions sharing a reporter page, the two U.S. Reports opinions
    beginning on one page — so *opinions* is anything with a ``.name``.
    Returns None where the name matches none of them, or fits two equally
    well: that is exactly when the reader should be the one to choose.
    """
    expected = re.sub(r"<[^>]+>", "", expected_name or "").strip()
    if not expected:
        return None
    rated: list[tuple[int, float, CaseLawPageOpinion]] = []
    for opinion in opinions:
        if not opinion.name:
            continue
        tier = match_tier(expected, opinion.name)
        score = name_match_score(expected, opinion.name)
        if tier >= 0 and score >= NAME_MATCH_MIN:
            rated.append((tier, score, opinion))
    if not rated:
        return None
    rated.sort(key=lambda row: (row[0], row[1]), reverse=True)
    best = rated[0]
    # A two-sided source caption should match both CAP parties.  Falling back
    # to a one-party coincidence is precisely when the user should choose.
    if len(name_parties(expected)) == 2 and best[0] < 2:
        return None
    if (len(rated) > 1 and rated[1][0] == best[0]
            and abs(rated[1][1] - best[1]) < 0.01):
        return None
    return best[2]


def case_law_pdf_choices_for_cites(
    cites: list[str], expected_name: str = "",
) -> list[CaseLawPdfChoice]:
    """Every static.case.law PDF that exists for the supplied parallel cites.

    State opinions are often printed in both an official state reporter and a
    regional reporter.  CAP stores those scans under each reporter, so keep
    probing after the first hit and let the reader choose among them.
    """
    choices: list[CaseLawPdfChoice] = []
    seen_urls: set[str] = set()

    def probe(cite: str) -> tuple:
        """``(url, status)`` for *cite*'s file — status None when there is
        no file to ask about, or the asking failed."""
        url = static_case_law_url(cite)
        if url:
            url = case_law_named_url(
                cite, case_law_listed_url(cite, url), expected_name)
        if not url:
            return None, None
        if shared_pdf_answer(url):     # downloaded already (_CaseOpenRace)
            return url, 200
        print(f"[case.law] checking static.case.law: {url}")
        try:
            head = web_session.anon_session.head(url, timeout=10, allow_redirects=True)
        except Exception as exc:
            print(f"[case.law] HEAD check failed for {url}: {exc}")
            return url, None
        return url, head.status_code

    wanted = []
    for raw in cites:
        cite = re.sub(r"<[^>]+>", "", str(raw or "")).strip()
        if (not cite or NOISE_CITE_RE.search(cite)
                or NONSTANDARD_CITE_RE.search(cite)):
            continue
        wanted.append(cite)
    # Every reporter's file asked after at once; the answers read in order.
    probes = in_parallel(*(lambda c=c: probe(c) for c in wanted))
    for cite, future in zip(wanted, probes):
        try:
            url, status = future.result()
        except Exception as exc:
            print(f"[case.law] checking {cite!r} failed: {exc}")
            continue
        if not url or url in seen_urls or status is None:
            continue
        if status == 200:
            seen_urls.add(url)
            chosen_url = url
            page_opinions = case_law_page_opinions(url)
            # A U.S. Reports page several cases begin on is a page of orders
            # (498 U.S. 807 grants certiorari in eleven), each order a file
            # of its own: one the name does not pick out is no answer at all,
            # least of all the first.
            orders = bool(page_opinions) and bool(normalized_us_cite(cite))
            # Several cases begin there: the name picks one, and with no name
            # — a bare citation clicked, "18 F. App'x 81" — the reader does.
            # The first was opened before, whichever case was meant.
            if page_opinions:
                matched = (match_page_opinion(page_opinions, expected_name)
                           if expected_name else None)
                if matched is not None:
                    chosen_url = matched.url
                    print(
                        f"[case.law] matched {expected_name!r} to "
                        f"{case_law_opinion_name(matched) or matched.url!r}"
                    )
                elif orders:
                    print(f"[case.law] {cite!r} begins "
                          f"{len(page_opinions)} orders, and "
                          f"{expected_name or 'no name'!r} picks none")
                    continue
                else:
                    print(
                        f"[case.law] could not match {expected_name!r} among "
                        f"{len(page_opinions)} opinions on the reporter page"
                    )
                    # Preserve every sibling as a separate PDF menu item.
                    # The source name could not safely choose, so the user must.
                    for i, opinion in enumerate(page_opinions, 1):
                        name = case_law_opinion_name(opinion)
                        label = f"{cite} — {name}" if name else (
                            f"{cite} — Opinion {i}"
                        )
                        choices.append(CaseLawPdfChoice(
                            cite=cite, url=opinion.url, label=label,
                            pick=True, opinion=opinion,
                        ))
                    continue
            choices.append(CaseLawPdfChoice(cite=cite, url=chosen_url))
        else:
            print(f"[case.law] static.case.law {status} for {cite!r}")
    return choices


def case_law_pdf_for_cite(cite: str, name: str = "",
                          year: str = "") -> Optional[str]:
    """A static.case.law PDF URL that actually exists (HEAD 200) for *cite* —
    canonicalizing reporter aliases (including Wn. → Wash.) and trying the
    modern U.S.-Reports form for an old nominative SCOTUS cite — or None when
    case.law has neither.  *name* and *year* pick the state an ambiguous
    nominative means (see :func:`official_series_for`)."""
    choices = case_law_pdf_choices_for_cites(
        [cite, *official_series_for(cite, name, year)])
    return settled_choice(choices).url if choices else None


def official_series_for(cite: str, name: str = "", year: str = "") -> list:
    """:func:`official_series_cites`, likeliest first.  A nominative
    reporter's name can mean two states' series — "2 Met. 329" is 43 Mass.
    329 (Metcalf) or 59 Ky. 329 (Metcalfe), "1 Sneed 5" Kentucky's or
    Tennessee's — and where both hold a case beginning on the page, the one
    whose case answers to *name*, or failing that was decided in *year*,
    leads; a candidate naming another case is dropped once one answers to
    the name.  Each candidate's case is read from static.case.law, and only
    when the reporter is ambiguous.

    Of a citation to a reporter static.case.law did not scan, it is the same
    case's to one that it did (see :mod:`parallel_cites`)."""
    cites = official_series_cites(cite) or list(
        filter(None, [parallel_cite(cite)]))
    name = (name or "").strip()
    year = str(year or "")[:4]
    if len(cites) < 2 or not (name or year):
        return cites
    rated = []
    for index, official in enumerate(cites):
        meta = case_law_metadata(official) or {}
        held = str(meta.get("name_abbreviation") or meta.get("name") or "")
        named = bool(name and held) and max(
            match_tier(name, held), match_tier(held, name)) >= 1
        other = bool(name and held) and not named
        dated = bool(year) and str(meta.get("decision_date") or "")[:4] == year
        rated.append((named, dated, not other, -index, official))
    rated.sort(reverse=True)
    if any(r[0] for r in rated):
        rated = [r for r in rated if r[2]]
    ordered = [r[-1] for r in rated]
    if ordered != cites:
        print(f"[nominative] {cite!r} read as {ordered[0]!r} "
              f"({name or year!r})")
    return ordered


def settled_choice(choices: list) -> "CaseLawPdfChoice":
    """The first of *choices* that is the case for certain — not one of a
    page's several the reader has to pick among — else the first."""
    return next((c for c in choices if not c.pick), choices[0])


def case_law_pdf_for_json_url(json_url: str) -> str:
    """The per-case PDF beside a CAP JSON file — the reverse of
    :func:`case_law_json_for_pdf_url`, so the file a text came from can name
    the scan of the very same pages."""
    m = re.match(
        r"^(https://static\.case\.law/.*)/cases/([\w-]+)\.json$",
        (json_url or "").strip(), re.IGNORECASE,
    )
    return f"{m.group(1)}/case-pdfs/{m.group(2)}.pdf" if m else ""


def cites_led_by(cites, lead: str) -> list:
    """*cites* with *lead* moved to the front (added if it is not among them).

    The PDF resolver walks a case's citations in order and stops at the first
    reporter static.case.law has a scan of, so putting the reporter already on
    screen first is what keeps the scan and the text the same printing.
    """
    out = [re.sub(r"<[^>]+>", "", str(c or "")).strip() for c in (cites or [])]
    out = [c for c in out if c]
    lead = re.sub(r"\s+", " ", str(lead or "")).strip()
    if not lead:
        return out
    key = re.sub(r"\s+", "", lead).lower()
    return [lead] + [c for c in out
                     if re.sub(r"\s+", "", c).lower() != key]


def case_law_json_url(citation: str) -> Optional[str]:
    """The per-case JSON URL on static.case.law for *citation* (e.g.
    ``https://static.case.law/f-appx/1/cases/0002-01.json`` for ``1 F. App'x
    2``), or None when the citation can't be parsed.  The JSON carries the
    opinion text and metadata — used for Federal Appendix cases, whose scans
    have no reliable text layer.  None, too, for a reporter two books share
    (see :func:`names_two_books`)."""
    citation = re.sub(r"<[^>]+>", "", citation).strip()
    m = CITE_PARSE_RE.match(citation)
    if (not m or names_two_books(citation)
            or neutral_cites.is_cite(citation)):
        return None
    vol, reporter, page = m.group(1), m.group(2).strip(), m.group(3)
    slug = slugify_reporter(reporter)
    if not slug:
        return None
    return f"https://static.case.law/{slug}/{vol}/cases/{int(page):04d}-01.json"


@lru_cache(maxsize=256)
def case_law_metadata(cite: str) -> "Optional[dict]":
    """Authoritative per-case metadata for a reporter citation, cached for the
    life of the app.  A citation-keyed URL cannot drift to a merely similar
    case, so its capitalization is safe to prefer over OCR/title-casing guesses.

    A miss is simply a miss: the caller falls back to CourtListener like any
    other case CAP does not hold.  Where CAP's page labels are not the pages
    the citation carries — its earliest U.S. Reports, a reprinted early state
    reporter — the volume's own list of cases says which file the citation is
    in (see :func:`case_law_listed_url`).
    """
    url = case_law_json_url(cite)
    if not url:
        return None
    url = case_law_listed_url(cite, url)
    if not url:
        return None
    try:
        resp = web_session.anon_session.get(url, timeout=10)
    except Exception as exc:
        print(f"[case.law-json] metadata fetch failed {url}: {exc}")
        return None
    if resp.status_code != 200:
        print(f"[case.law-json] {resp.status_code} for {cite!r}")
        return None
    try:
        data = resp.json()
        return with_true_citations(data, url) if isinstance(data, dict) \
            else None
    except Exception as exc:
        print(f"[case.law-json] bad JSON for {cite!r}: {exc}")
        return None


# CAP's ``name_abbreviation`` is curated for the official reports but
# machine-generated for the vendor reporters, where it can silently drop
# words — the S. Ct. file for NIFLA (138 S. Ct. 2361) reads "Nat'l Inst.
# Advocates & Life Advocates v. Becerra".  Case *names* are therefore
# harvested only from official-reporter files; vendor files remain fine
# for factual fields (decision_date).
CAP_VENDOR_REPORTER_RE = re.compile(
    r"\b(?:S\.\s?Ct\.|L\.\s?Ed\.|LEXIS|WL|U\.S\.L\.W\.)", re.IGNORECASE)


def case_law_name_for_cites(cites) -> str:
    """First CAP caption usable as a capitalization reference.

    An opened opinion's case name remains authoritative; callers may copy only
    casing for identical words from this value, never substitute the caption.
    """
    seen: set[str] = set()
    attempted = 0
    for raw in cites:
        cite = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(raw or ""))).strip()
        key = re.sub(r"\s+", "", cite).lower()
        if not cite or key in seen:
            continue
        seen.add(key)
        if CAP_VENDOR_REPORTER_RE.search(cite):
            continue
        if not case_law_json_url(cite):
            continue
        attempted += 1
        data = case_law_metadata(cite)
        if not data:
            continue
        name = re.sub(r"\s+", " ", str(
            data.get("name_abbreviation") or data.get("name") or ""
        )).strip()
        if name:
            return name
        if attempted >= 6:
            break
    return ""


@dataclass(frozen=True)
class CaseLawTextRecord:
    """Parsed opinion text and display metadata from one exact CAP JSON file.

    ``text`` is CAP's own flattened body, kept verbatim for anything that
    wants the case as a string (the brief compiler's export, the short-cite
    index).  ``parts`` and ``blocks`` are the same case in the viewer's
    model — head matter, one part per opinion, footnotes attached, reporter
    pages marked — built from the HTML CAP publishes beside the JSON, or from
    the JSON's own paragraphs when that file will not load.
    """
    text: str
    citation: str
    item: dict
    json_url: str = ""
    parts: list = field(default_factory=list)
    blocks: list = field(default_factory=list)


def case_law_html_url(json_url: str) -> str:
    """The formatted HTML CAP publishes beside a per-case JSON file.

    ``.../f2d/410/cases/0701-01.json`` → ``.../f2d/410/html/0701-01.html``.
    Same case, same file name; the JSON carries the metadata and a flattened
    body, the HTML carries the structure — paragraphs, blockquotes, bylines,
    footnotes, and the reporter page breaks the JSON has no room for.
    """
    m = re.match(
        r"^(https://static\.case\.law/.*)/cases/([\w-]+)\.json$",
        (json_url or "").strip(), re.IGNORECASE,
    )
    return f"{m.group(1)}/html/{m.group(2)}.html" if m else ""


#: Held HTML files.  A CAP case runs to a couple of hundred kilobytes, so this
#: is a small cache on purpose: it exists so reopening a case from History or
#: from a bookmark costs no second fetch, not to hold a reading session.
CASE_LAW_HTML_CACHE = 32


@lru_cache(maxsize=CASE_LAW_HTML_CACHE)
def case_law_case_html(json_url: str) -> str:
    """CAP's formatted HTML for a per-case JSON URL, or "" when it can't be
    had.  Cached beside :func:`case_law_metadata`: a reader who reopens a case
    from History, or follows the same citation twice, refetches neither."""
    url = case_law_html_url(json_url)
    if not url:
        return ""
    try:
        resp = web_session.anon_session.get(url, timeout=15)
    except Exception as exc:
        print(f"[case.law-text] HTML fetch failed for {url}: {exc}")
        return ""
    if resp.status_code != 200:
        print(f"[case.law-text] {resp.status_code} for {url}")
        return ""
    return resp.text or ""


def case_law_case_parts(body, html: str = "",
                        pages: "Optional[tuple]" = None) -> "tuple[list, list]":
    """``(parts, blocks)`` for a CAP case — its formatted HTML where there is
    any, its flattened JSON body where there is not.  *pages*: the original
    pages a case of a reprinted volume runs (see case_law_reprint_case),
    whose bracketed numbers are its star pages."""
    if html:
        try:
            parts, blocks = parse_case_law_html(html, pages=pages)
        except Exception as exc:
            print(f"[case.law-text] HTML parse failed: {exc}")
            parts, blocks = [], []
        if parts:
            return parts, blocks
    try:
        return parse_case_law_json(body)
    except Exception as exc:
        print(f"[case.law-text] JSON parse failed: {exc}")
        return [], []


def case_law_text_record(
    data, fallback_cite: str = "", json_url: str = "", html: str = "",
) -> "Optional[CaseLawTextRecord]":
    """Turn a static.case.law case JSON object into a text-view record.

    ``html`` is CAP's formatted copy of the same case (see
    :func:`case_law_case_html`); without it the record still renders, from
    the JSON's own paragraphs, but with no reporter pages to show.
    """
    if not isinstance(data, dict):
        return None
    data = with_true_citations(data, json_url)
    reprint = case_law_reprint_case(json_url)

    name = re.sub(r"\s+", " ", str(
        data.get("name_abbreviation") or data.get("name") or ""
    )).strip()
    citation_rows = data.get("citations") or []
    cites = [
        re.sub(r"\s+", " ", str(row.get("cite") or "")).strip()
        for row in citation_rows if isinstance(row, dict) and row.get("cite")
    ]
    official = next((
        re.sub(r"\s+", " ", str(row.get("cite") or "")).strip()
        for row in citation_rows
        if isinstance(row, dict) and row.get("type") == "official"
        and row.get("cite")
    ), "")
    cite_str = official or (cites[0] if cites else "") or fallback_cite
    court_data = data.get("court") or {}
    if not isinstance(court_data, dict):
        court_data = {}
    court = str(
        court_data.get("name_abbreviation")
        or court_data.get("name") or ""
    ).strip()
    # CAP's numeric ``id`` is its own court key and means nothing here, so
    # only a real slug is kept — plus the Supreme Court, whose CAP name the
    # app already knows how to recognize and whose own id drives the badge
    # colour and the reports' typeface.  An empty id lets the reader fall
    # back to reading the court off the opinion itself.
    court_id = str(court_data.get("slug") or "").strip()
    if not court_id and CAP_SCOTUS_RE.match(court):
        court_id = "scotus"
    date = str(data.get("decision_date") or "")
    year = date[:4] if len(date) >= 4 else ""
    paren = " ".join(p for p in (court, year) if p)
    stem = ", ".join(p for p in (name, cite_str) if p) or cite_str
    if paren:
        stem = f"{stem} ({paren})" if stem else f"({paren})"

    body = data.get("casebody") or {}
    # Some CAP exports nest the opinion under casebody["data"].
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        body = body["data"]
    if not isinstance(body, dict):
        return None
    chunks: list[str] = []
    head = str(body.get("head_matter") or "").strip()
    if head:
        chunks.append(head)
    for op in body.get("opinions") or []:
        if not isinstance(op, dict):
            continue
        text = str(op.get("text") or "").strip()
        if text:
            author = str(op.get("author") or "").strip()
            chunks.append(
                f"{author}\n{text}"
                if author and not text.startswith(author) else text
            )
    text = "\n\n".join(chunks).strip()
    if not text:
        return None
    item = {
        "caseName": name,
        "citation": cites or ([cite_str] if cite_str else []),
        "court": court,
        "court_id": court_id,
        "dateFiled": date,
    }
    parts, blocks = case_law_case_parts(
        body, html,
        (reprint.first, reprint.last) if reprint is not None else None)
    return CaseLawTextRecord(text, stem, item, json_url, parts, blocks)


def case_law_text_for_json_url(
    json_url: str, fallback_cite: str = "",
) -> "Optional[CaseLawTextRecord]":
    """Read one exact CAP case file — its JSON, and the HTML beside it."""
    if not json_url:
        return None
    try:
        resp = web_session.anon_session.get(json_url, timeout=15)
        if resp.status_code != 200:
            return None
        return case_law_text_record(
            resp.json(), fallback_cite, json_url,
            case_law_case_html(json_url),
        )
    except Exception as exc:
        print(f"[case.law-text] JSON fetch failed for {json_url}: {exc}")
        return None


def case_law_text_for_pdf_url(
    pdf_url: str, fallback_cite: str = "",
) -> "Optional[CaseLawTextRecord]":
    """Fetch the JSON corresponding to this exact numbered CAP case PDF, and
    the formatted HTML published beside it."""
    return case_law_text_for_json_url(
        case_law_json_for_pdf_url(pdf_url) or "", fallback_cite)


def case_law_text_for_cite(
    cite: str, expected_name: str = "",
) -> "Optional[CaseLawTextRecord]":
    """CAP's copy of the case printed at *cite*, or None when it has none.

    A citation-keyed URL names a page of a reporter, and more than one opinion
    can begin on one page — CAP files the second at ``-02``, the third at
    ``-03``.  Where that happened the caption decides which is wanted, exactly
    as it does when the same page is opened as a scan; a page whose opinions
    *no* caption matches is left alone rather than guessed at, and the caller
    falls back to whatever else it has.
    """
    json_url = case_law_json_url(cite)
    if not json_url:
        return None
    data = case_law_metadata(cite)
    if not data:
        return None
    json_url = case_law_listed_url(cite, json_url)
    pdf_url = static_case_law_url(cite)
    if pdf_url:
        pdf_url = case_law_listed_url(cite, pdf_url)
    siblings = case_law_page_opinions(pdf_url) if pdf_url else []
    if len(siblings) > 1:
        matched = match_page_opinion(siblings, expected_name)
        if matched is None:
            print(f"[case.law-text] {len(siblings)} opinions begin at "
                  f"{cite!r}; {expected_name!r} names none of them")
            return None
        if matched.json_url and matched.json_url != json_url:
            return case_law_text_for_json_url(matched.json_url, cite)
    else:
        # The one case beginning on the page, in the printing CAP scanned,
        # may be another than the one cited (see case_law_named_url): the
        # named case's own file then, or none at all.
        named = case_law_named_url(cite, json_url, expected_name)
        if not named:
            return None
        if named != json_url:
            return case_law_text_for_json_url(named, cite)
    return case_law_text_record(
        data, cite, json_url, case_law_case_html(json_url))


def case_law_json_case(cite: str) -> "Optional[tuple[str, str]]":
    """Fetch and parse static.case.law's per-case JSON for *cite*, returning
    ``(opinion_text, bluebook_citation)`` or None.

    The Bluebook citation is built from the JSON's own authoritative fields —
    the abbreviated case name, the official reporter cite, and the deciding
    court and year — never from the brief's prose.  The text is the head-matter
    (parties, docket, panel) followed by every opinion body."""
    data = case_law_metadata(cite)
    if not data:
        return None

    record = case_law_text_record(data, cite)
    return (record.text, record.citation) if record is not None else None
