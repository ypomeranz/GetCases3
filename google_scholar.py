"""
Google Scholar Opinion Fetcher
==============================
Fetches US case law opinion text from Google Scholar.

Strategy:
  1. Search scholar.google.com/scholar?q="citation"&as_sdt=4 for the citation.
  2. Pick the first result that itself *bears* the citation (in its title or
     byline) — a quoted-phrase search also returns every opinion that merely
     cites it, so the first scholar_case link on the page is not necessarily
     the cited case.
  3. Scrape the #gs_opinion div from that page, keeping its HTML.
  4. Cache everything in a local SQLite database to avoid re-fetching.

The desktop app uses its own background browser when available. It displays
the challenged page for the reader and consumes the resulting document in
that same session. With the background browser disabled or unavailable, the
GetCases extension hands back the page loaded in Chrome or Edge
(:mod:`scholar_extension`). Firefox (:mod:`scholar_browser`) can also fetch
pages and hand a CAPTCHA to the reader. Installations without a browser
route can still make direct requests. The local opinion database and
CourtListener are available when a Scholar page cannot be fetched.

The raw opinion HTML can be turned into a lightweight structured document
with ``parse_opinion_blocks``, which preserves paragraphs, centering,
italics, footnote markers, the embedded scholar_case citation links, and
the reporter star-pagination markers (``*123``) Google inserts into the
text.  Unlike a plain ``get_text()`` pass, inline elements are joined with
no separator, so sentences don't acquire stray gaps around formatting.

Requires:
    pip install requests beautifulsoup4
    pip install curl_cffi        # optional direct-request transport
    pip install selenium         # optional Firefox transport
    pip install PySide6          # GetCases background browser
"""

from __future__ import annotations

import html as _html
import contextlib
import json
import math
import random
import re
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

import bluebook_names
import citations
import recent_scotus
import scholar_pages
import scholar_window
import separate_bylines
from smart_quotes import educate_quotes

try:
    import requests
    from bs4 import BeautifulSoup, Comment, NavigableString, Tag
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "google_scholar requires 'requests' and 'beautifulsoup4'.\n"
        "Install with: pip install requests beautifulsoup4"
    ) from exc


SCHOLAR_BASE = "https://scholar.google.com"

# Google Scholar's "Select courts" form encodes jurisdictions as opaque
# numeric values in ``as_sdt``.  These are the current form values, keyed by
# the CourtListener ids used by the application's shared court picker.
_SCHOLAR_COURT_IDS: dict[str, tuple[str, ...]] = {
    # Federal appellate courts (the paired values retain historical C.C.A.
    # opinions alongside the modern Court of Appeals).
    "scotus": ("60",),
    "ca1": ("119", "105"), "ca2": ("122", "107"),
    "ca3": ("123", "108"), "ca4": ("124", "109"),
    "ca5": ("125", "110"), "ca6": ("126", "111"),
    "ca7": ("127", "112"), "ca8": ("128", "113"),
    "ca9": ("129", "114"), "ca10": ("120", "106"),
    "ca11": ("121",), "cadc": ("130",), "cafc": ("131",),

    # Federal district courts.
    "akd": ("134",), "almd": ("316",), "alnd": ("317",),
    "alsd": ("318",), "ared": ("319",), "arwd": ("320",),
    "azd": ("135",), "cacd": ("321",), "caed": ("322",),
    "cand": ("323",), "casd": ("324",), "cod": ("137",),
    "ctd": ("138",), "ded": ("139",), "dcd": ("140",),
    "flmd": ("325",), "flnd": ("326",), "flsd": ("327",),
    "gamd": ("328",), "gand": ("329",), "gasd": ("330",),
    "gud": ("141",), "hid": ("142",), "idd": ("143",),
    "ilcd": ("331",), "ilnd": ("332",), "ilsd": ("333",),
    "innd": ("334",), "insd": ("335",), "iand": ("336",),
    "iasd": ("337",), "ksd": ("144",), "kyed": ("338",),
    "kywd": ("339",), "laed": ("340",), "lamd": ("341",),
    "lawd": ("342",), "med": ("145",), "mdd": ("146",),
    "mad": ("147",), "mied": ("343",), "miwd": ("344",),
    "mnd": ("148",), "msnd": ("345",), "mssd": ("346",),
    "moed": ("347",), "mowd": ("348",), "mtd": ("149",),
    "ned": ("150",), "nvd": ("151",), "nhd": ("152",),
    "njd": ("153",), "nmd": ("154",), "nyed": ("349",),
    "nynd": ("350",), "nysd": ("351",), "nywd": ("352",),
    "nced": ("353",), "ncmd": ("354",), "ncwd": ("355",),
    "ndd": ("155",), "ohnd": ("356",), "ohsd": ("357",),
    "oked": ("358",), "oknd": ("359",), "okwd": ("360",),
    "ord": ("156",), "paed": ("361",), "pamd": ("362",),
    "pawd": ("363",), "prd": ("157",), "rid": ("158",),
    "scd": ("159",), "sdd": ("160",), "tned": ("364",),
    "tnmd": ("365",), "tnwd": ("366",), "txed": ("367",),
    "txnd": ("368",), "txsd": ("369",), "txwd": ("370",),
    "utd": ("161",), "vtd": ("162",), "vaed": ("371",),
    "vawd": ("372",), "vid": ("163",), "waed": ("373",),
    "wawd": ("374",), "wvnd": ("375",), "wvsd": ("376",),
    "wied": ("377",), "wiwd": ("378",), "wyd": ("164",),

    # Specialized federal courts represented in Scholar.
    "cit": ("190",), "uscfc": ("188",), "tax": ("192",),
    "bap1": ("379",), "bap2": ("380",), "bap6": ("381",),
    "bap8": ("382",), "bap9": ("383",), "bap10": ("384",),

    # State appellate courts.
    "ala": ("64",), "alacrimapp": ("63",), "alacivapp": ("62",),
    "alaska": ("66",), "alaskactapp": ("65",),
    "ariz": ("68",), "arizctapp": ("67",),
    "ark": ("71",), "arkctapp": ("70",),
    "cal": ("104",), "calctapp": ("103",),
    "colo": ("116",), "coloctapp": ("115",),
    "conn": ("118",), "connappct": ("117",),
    "del": ("133",), "delch": ("132",), "delsuperct": ("385",),
    "dc": ("165",), "fla": ("168",), "fladistctapp": ("167",),
    "ga": ("170",), "gactapp": ("169",),
    "haw": ("172",), "hawapp": ("171",),
    "idaho": ("174",), "idahoctapp": ("173",),
    "ill": ("176",), "illappct": ("175",),
    "ind": ("179",), "indctapp": ("178",),
    "iowa": ("182",), "iowactapp": ("181",),
    "kan": ("184",), "kanctapp": ("183",),
    "ky": ("186",), "kyctapp": ("185",),
    "la": ("187",), "lactapp": ("386",), "me": ("193",),
    "md": ("194",), "mdctspecapp": ("195",),
    "mass": ("197",), "massappct": ("196",),
    "mich": ("199",), "michctapp": ("198",),
    "minn": ("201",), "minnctapp": ("200",),
    "miss": ("203",), "missctapp": ("202",),
    "mo": ("205",), "moctapp": ("204",), "mont": ("206",),
    "neb": ("208",), "nebctapp": ("207",), "nev": ("209",),
    "nh": ("210",), "nj": ("212",), "njsuperctappdiv": ("211",),
    "nm": ("214",), "nmctapp": ("213",),
    "ny": ("216",), "nyappdiv": ("215",),
    "nc": ("218",), "ncctapp": ("217",), "nd": ("220",),
    "ohio": ("222",), "ohioctapp": ("221",),
    "okla": ("226",), "oklacrimapp": ("225",),
    "oklacivapp": ("224",), "or": ("228",), "orctapp": ("227",),
    "pa": ("230",), "pasuperct": ("388",), "pacommwct": ("229",),
    "ri": ("231",), "sc": ("233",), "scctapp": ("232",),
    "sd": ("234",), "tenn": ("237",), "tennctapp": ("235",),
    "tenncrimapp": ("236",), "tex": ("241",),
    "texcrimapp": ("240",), "texapp": ("238",),
    "utah": ("243",), "utahctapp": ("242",), "vt": ("244",),
    "va": ("246",), "vactapp": ("245",),
    "wash": ("248",), "washctapp": ("247",), "wva": ("249",),
    "wis": ("251",), "wisctapp": ("250",), "wyo": ("252",),
}


def scholar_jurisdiction_value(courts=None) -> Optional[str]:
    """Google Scholar ``as_sdt`` value for selected CourtListener court ids.

    ``None`` means the caller requested only courts Scholar does not expose.
    With no selection, Scholar's all-jurisdictions case-law value is returned.
    """
    selected = {
        str(court).strip().lower() for court in (courts or ()) if court
    }
    if not selected:
        return "2006"
    values: list[str] = []
    seen: set[str] = set()
    for court in sorted(selected):
        for value in _SCHOLAR_COURT_IDS.get(court, ()):
            if value not in seen:
                seen.add(value)
                values.append(value)
    return "4," + ",".join(values) if values else None

# ---------------------------------------------------------------------------
# Browser impersonation
# ---------------------------------------------------------------------------
# Google Scholar's bot detection keys on the *TLS fingerprint*, not just the
# User-Agent header: plain `requests` announces itself in the handshake no
# matter what UA string it sends, and the mismatch is what triggers the
# "/sorry/ unusual traffic" challenge.  So requests go out through curl_cffi,
# which impersonates a real browser's TLS + HTTP/2 fingerprint, with a
# User-Agent matched to the impersonated version — a coherent "persona".
#
# One persona is pinned per direct session. A challenge pauses that session.
# Which personas pass drifts as Google updates its challenge list and
# curl_cffi adds profiles (the newest Chrome profiles get challenged first) —
# _CANNED_PERSONAS lists proven targets, best first.  When Firefox is
# installed, the user's *real* Firefox identity leads: its exact UA and its
# google.com cookies (read like eng_rep_pdf reads CommonLII's CloudFlare
# clearance), so after the user solves a Scholar CAPTCHA in Firefox once, the
# GOOGLE_ABUSE_EXEMPTION cookie it earns is reused here automatically.
try:  # optional: everything degrades to plain requests without it
    from curl_cffi import requests as _curl_requests
except ImportError:  # pragma: no cover - dependency present in the app env
    _curl_requests = None

_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"

_HEADERS = {
    # Fallback headers for the no-curl_cffi path (still a realistic browser).
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:144.0) "
        "Gecko/20100101 Firefox/144.0"
    ),
    "Accept": _ACCEPT,
    "Accept-Language": "en-US,en;q=0.5",
}

# (curl_cffi target, User-Agent matching that version, Accept-Language).
# Order = preference; verified against live Scholar 2026-06-25 (chrome133a+
# were challenged; these passed).  Re-probe and prune when blocks return.
_CANNED_PERSONAS: list[tuple[str, str, str]] = [
    ("chrome131",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
     "en-US,en;q=0.9"),
    ("chrome124",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
     "en-US,en;q=0.9"),
    ("chrome120",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
     "en-US,en;q=0.9"),
    ("chrome116",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/116.0.0.0 Safari/537.36",
     "en-US,en;q=0.9"),
    ("firefox144",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:144.0) "
     "Gecko/20100101 Firefox/144.0",
     "en-US,en;q=0.5"),
    ("edge101",
     "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/101.0.4951.64 Safari/537.36 "
     "Edg/101.0.1210.47",
     "en-US,en;q=0.9"),
]


@dataclass(frozen=True)
class _Persona:
    target: str  # curl_cffi impersonation target; "" = plain requests
    ua: str
    accept_language: str
    #: The reader's Chrome or Edge, as the GetCases extension handed it over
    #: (see scholar_extension): its other headers and its Google cookies, as
    #: (name, value) pairs.  Empty for the canned personas.
    headers: tuple = ()
    cookies: tuple = ()


class _BrowserResponse:
    """A minimal ``requests.Response`` stand-in for a page fetched through the
    real Firefox (:mod:`scholar_browser`), so it drops into the same parsing
    code the curl_cffi responses use."""

    def __init__(self, text: str, url: str, status_code: int = 200) -> None:
        self.text = text
        self.url = url
        self.status_code = status_code

    def raise_for_status(self) -> None:  # always a successful fetch
        return None


def _available_targets() -> set:
    """Impersonation targets this curl_cffi build actually offers."""
    if _curl_requests is None:
        return set()
    try:
        import typing as _t
        from curl_cffi.requests.impersonate import BrowserTypeLiteral
        return set(_t.get_args(BrowserTypeLiteral))
    except Exception:  # pragma: no cover - very old curl_cffi
        return {t for t, _u, _l in _CANNED_PERSONAS}


def _build_personas() -> list[_Persona]:
    """Personas to try, best first.  The user's real Firefox identity leads
    when Firefox is installed (it matches the borrowed cookies); plain
    requests is the last resort when curl_cffi is missing entirely."""
    if _curl_requests is None:
        return [_Persona("", _HEADERS["User-Agent"], "en-US,en;q=0.5")]
    avail = _available_targets()
    personas: list[_Persona] = []
    try:
        import eng_rep_pdf
        if eng_rep_pdf.firefox_available():
            ff = sorted(
                (t for t in avail if re.fullmatch(r"firefox\d+", str(t))),
                key=lambda t: int(str(t)[7:]),
            )
            if ff:
                personas.append(_Persona(
                    str(ff[-1]), eng_rep_pdf.firefox_user_agent(),
                    "en-US,en;q=0.5",
                ))
    except Exception:  # pragma: no cover - eng_rep_pdf optional
        pass
    for target, ua, lang in _CANNED_PERSONAS:
        if target in avail:
            personas.append(_Persona(target, ua, lang))
    return personas or [_Persona("", _HEADERS["User-Agent"], "en-US,en;q=0.5")]


def _browser_google_cookies() -> dict:
    """google.com cookies from the user's Firefox profile (via eng_rep_pdf's
    profile hunter) — the returning-browser identity Scholar throttles less,
    including the ``GOOGLE_ABUSE_EXEMPTION`` cookie Google sets once the user
    solves a Scholar CAPTCHA in Firefox.  ``{}`` when unavailable.  Host-only
    cookies (``__Host-*``) are skipped: they may not carry a Domain attribute,
    so they cannot be replayed for another host."""
    try:
        import eng_rep_pdf
    except ImportError:
        return {}
    out: dict = {}
    try:
        for db in eng_rep_pdf._firefox_cookie_dbs():
            cookies = eng_rep_pdf._read_cookies_sqlite(db, "google") or {}
            for name, value in cookies.items():
                if not name.startswith("__Host-"):
                    out.setdefault(name, value)
    except Exception as exc:  # pragma: no cover - cookie DB quirks
        print(f"[scholar] Firefox cookie read failed: {exc}")
    return out


_DEFAULT_DELAY = 3.0  # base seconds between outbound requests (jittered)
# The one exception to that pacing (see grant_quick_hop): an opinion page asked
# for this long after the search that found it answered, once per case opened.
_QUICK_HOP_DELAY = 1.0
_BLOCK_COOLDOWN = 180.0  # minimum pause after a challenge or refusal
#: Google refusing the network this many lookups in a row, with no CAPTCHA to
#: answer, ends all requests to Scholar for _REFUSED_PAUSE seconds, whatever
#: the reader asks for, unless they say to try again (try_again).
_REFUSALS_IN_A_ROW = 3
_REFUSED_PAUSE = 3600.0
# How long a case-law search every browser was shown no case for is taken as
# answered (see _get_serialized).
_CASELESS_TTL = 15 * 60.0
_BROWSER_FIRST_TTL = 6 * 3600.0  # remember the browser route across app restarts
_DIRECT_REDIRECTS = {301, 302, 303, 307, 308}
_MAX_DIRECT_REDIRECTS = 2
_CACHE_PATH = Path.home() / ".cache" / "courtlistener_scholar.db"
_COOKIE_STORE = Path.home() / ".cache" / "courtlistener_scholar_state.json"

# The browsers a Scholar page can be fetched through, in the order they are
# tried unless the reader sets another (Settings ▸ Google Scholar Browsers):
# the app's own built-in browser, Chrome or Edge through the GetCases
# extension, and the reader's Firefox.  One that fails passes the page on to
# the next (see GoogleScholarFetcher._get_serialized).
SCHOLAR_ROUTES = ("builtin", "extension", "firefox")
SCHOLAR_ROUTE_NAMES = {
    "builtin": "GetCases built-in browser",
    "extension": "Chrome or Edge (GetCases extension)",
    "firefox": "Firefox",
}

#: What the startup search (GoogleScholarFetcher.find_route) asks Scholar
#: for, one picked at random each start: any search of case law shows
#: whether a browser is given Scholar's pages.
_ROUTE_TEST_QUERIES = ("Marbury v. Madison", "McCulloch v. Maryland",
                       "Gibbons v. Ogden", "Brown v. Board of Education",
                       "Gideon v. Wainwright", "Miranda v. Arizona")
#: How long the startup search waits for the extension in Chrome or Edge to
#: look in, the browser started or woken: it does within half a minute.
_EXTENSION_WAKE = 35.0

_CAPTCHA_TIP = (
    "[scholar] Google Scholar is challenging this computer and there is no "
    "real browser to fall back on (install `selenium` + Firefox, or the "
    "GetCases extension in Chrome or Edge, to enable one). Meanwhile the app "
    "serves results from the local opinion database and CourtListener; the "
    "block clears on its own in a while."
)
_CAPTCHA_UNANSWERED_TIP = (
    "[scholar] The browser did not return a usable Scholar page. "
    "The local opinion database and CourtListener can still answer."
)


class ScholarError(Exception):
    """Raised when a Scholar fetch fails unrecoverably."""


class NetworkBlock(NamedTuple):
    """Google refusing this network (GoogleScholarFetcher.block)."""

    until: float    # when Scholar is asked again (time.time()); 0: next time
    waited: bool = False    # it was left alone for a while, now over

    @property
    def clock(self) -> str:
        """When Scholar is asked again, on the reader's clock: "3:08 PM"."""
        at = time.localtime(self.until)
        return f"{at.tm_hour % 12 or 12}:{time.strftime('%M %p', at)}"

    @property
    def notice(self) -> str:
        """What to say where Scholar's answers are missing."""
        if self.until:
            return ("Google Scholar is blocking this network — not asked "
                    f"again until {self.clock}")
        return "Google Scholar is blocking this network"


def is_how_cited_url(url: str) -> bool:
    """Whether *url* is a ``scholar_case?about=`` link — the "How cited" page
    Scholar links a citation to when it has not matched the citation to an
    opinion it holds.  The page gives the case's name and citation and the
    passages citing it, never the opinion.  Scholar may still hold the case
    under another record, which a search by its citation finds, or may not
    hold it at all (a state case older than its collection)."""
    return bool(re.search(r"scholar_case\?(?:[^#]*&)?about=\d", url or ""))


def _http_status(exc: BaseException) -> Optional[int]:
    """The HTTP status an ``HTTPError`` (requests' or curl_cffi's) carries."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _retry_after_seconds(value: str) -> float:
    """Return a Retry-After delay in seconds, or zero for an invalid value."""
    if not isinstance(value, str):
        return 0.0
    value = value.strip()
    if not value:
        return 0.0
    try:
        if value.isascii() and value.isdigit():
            seconds = float(value)
        else:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            seconds = deadline.timestamp() - time.time()
    except (ValueError, OverflowError, OSError):
        return 0.0
    return max(0.0, seconds) if math.isfinite(seconds) else 0.0


# A results page carries its results column even when nothing matched; a
# CAPTCHA or other interstitial served with a 200 does not.
_RESULTS_PAGE_RE = re.compile(r"""\bid=["']?gs_res_ccl\b""")

# Scholar's spelling suggestion over a page of no results:
#   <div class="gs_r gs_pda"><span class="gs_red">Did you mean: </span>
#   <a href="/scholar?hl=en&amp;as_sdt=2006&amp;q=United+States+v+Touset">
_DID_YOU_MEAN_RE = re.compile(
    r"Did\s+you\s+mean:?\s*(?:</span>)?\s*<a\b[^>]*\bhref=[\"']([^\"']+)",
    re.IGNORECASE)


def did_you_mean(page_html: str) -> str:
    """The search Scholar suggests over a results page ("Did you mean:
    United States v Touset"), as the words it would search — or ""."""
    m = _DID_YOU_MEAN_RE.search(page_html or "")
    if not m:
        return ""
    href = _html.unescape(m.group(1))
    words = parse_qs(urlparse(href).query).get("q") or [""]
    return re.sub(r"\s+", " ", words[0]).strip()


# ---------------------------------------------------------------------------
# Structured opinion document
# ---------------------------------------------------------------------------


@dataclass
class Span:
    """A run of text with uniform formatting."""

    text: str
    italic: bool = False
    bold: bool = False
    underline: bool = False
    small: bool = False
    sup: bool = False
    pagenum: bool = False  # reporter star-pagination marker, e.g. "*123"
    link: str = ""         # absolute scholar_case URL for a cited case
    fnref: str = ""        # footnote anchor id for an in-text reference
    fndef: str = ""        # footnote anchor id opening a footnote body


@dataclass
class Block:
    """A paragraph-level chunk of the opinion."""

    kind: str = "para"  # para | center | heading | blockquote
    spans: list[Span] = field(default_factory=list)

    def text(self) -> str:
        return "".join(s.text for s in self.spans)


@dataclass
class ScholarResult:
    """One row parsed from a Scholar case-law results page."""

    title: str
    url: str
    source: str = ""   # the green byline, e.g. "Supreme Court, 1973"
    snippet: str = ""
    cited_by: int = 0  # Scholar's inexpensive result-page authority signal
    # The id Scholar lists the cases citing this one under — its "Cited by"
    # link's ``cites=`` — or "" when it shows no such link.
    cites_id: str = ""


# A reporter citation ("410 U.S. 113", "529 NW 2d 155", "8 F.4th 557") for
# loose comparison across the punctuation/spacing variants Scholar and the
# opinions use.
_CITE_KEY_RE = re.compile(
    r"\b(\d{1,4})\s+([A-Za-z][A-Za-z0-9 .'’&-]*?)\s+(\d{1,5})\b"
)


def _cite_keys(text: str) -> set[tuple[str, str, str]]:
    """Every (volume, normalized reporter, page) citation key found in
    *text*.  "410 U. S. 113", "410 US 113" and "410 U.S. 113" all produce
    the same key."""
    out: set[tuple[str, str, str]] = set()
    for m in _CITE_KEY_RE.finditer(text or ""):
        rep = citations.reporter_key(m.group(2))
        if rep:
            out.add((m.group(1), rep, m.group(3)))
    return out


_NAME_STOPWORDS = frozenset("v vs the of and in re ex parte et al no".split())


def _name_tokens(name: str) -> set[str]:
    """Significant lowercase tokens of a case caption, for the token-overlap
    name test used when no fuzzy scorer is injected."""
    return {
        w for w in re.findall(r"[a-z0-9]+", (name or "").lower())
        if len(w) > 1 and w not in _NAME_STOPWORDS
    }


def _different_cases(results: "list[ScholarResult]") -> bool:
    """Whether *results* — those bearing one citation — are more than one
    case: titles naming different parties, not the same case listed twice."""
    keys = {frozenset(w for w in re.findall(r"[a-z]{3,}", (r.title or "")
                                              .lower())
                      if w not in ("the", "and", "inc", "corp", "llc"))
            for r in results}
    return len(keys) > 1


def bears_citation(result: "ScholarResult", citation: str) -> bool:
    """True when a Scholar search *result* itself carries *citation* — in
    its title or its byline's citation segment.  The snippet doesn't count:
    a full-text phrase search matches every opinion that merely quotes the
    citation, and their snippets all contain it."""
    keys = _cite_keys(citation)
    if not keys:
        return False
    head = f"{result.title} ; {result.source}"
    return bool(keys & _cite_keys(head))


# ---------------------------------------------------------------------------
# Telling apart the cases that begin on one reporter page
# ---------------------------------------------------------------------------
# A reporter page can open more than one case — a one-line order and the next
# order printed after it, or a short per curiam and the opinion that follows —
# so "145 S. Ct. 2658" alone does not say whether NetChoice, LLC v. Fitch is
# meant or its neighbour on that page.  The case name the citation came with
# (however much of it there is) is what tells them apart.

_PARTY_SPLIT_RE = re.compile(r"\s+vs?\.\s+", re.IGNORECASE)
_APOSTROPHE_RE = re.compile(r"['’]")
_BYLINE_YEAR_RE = re.compile(r"\b(1[6-9]\d\d|20\d\d)\b")

# Business-form words carry nothing about which case is meant: "NetChoice,
# LLC" and "NetChoice" are the same party.
_ENTITY_WORDS = frozenset(
    "llc llp lp plc inc co cos corp ltd company corporation incorporated"
    .split()
)

# How closely a copy already on hand (cached, or in the opinion database) must
# answer to the name to be served without asking Scholar again: more than one
# side of a two-party name.  A lone matching side — the "United States" of
# "United States v. Smith" against "United States v. Jones" — scores 0.5, and
# leaves the copy only as a fallback for when Scholar cannot be reached.
_NAME_CONFIRM = 0.6

# How surely a caption is the named case (see GoogleScholarFetcher._verdict).
_NAME_MATCH, _NAME_DOUBT, _NAME_OTHER = "match", "doubt", "other"


def _party_overlap_score(query: str, candidate: str) -> float:
    """Closeness (0..1) of a *candidate* case name to the *query* name when no
    scorer is injected: the mean, over the query's parties, of the share of
    each party's words found in the candidate's best-matching party — and 0
    when no party of the query is even 60% there.  "United States v. Smith"
    scores 0.5 against "United States v. Jones" and 1.0 against itself;
    "Fitch" alone scores 1.0 against "NetChoice, LLC v. Fitch"."""
    def parties(name: str) -> list[set[str]]:
        sides = _PARTY_SPLIT_RE.split(name or "", maxsplit=1)
        return [t for t in (_name_tokens(s) - _ENTITY_WORDS for s in sides)
                if t]

    q_parties, c_parties = parties(query), parties(candidate)
    if not q_parties or not c_parties:
        return 0.0
    per_side = [max(len(q & c) / len(q) for c in c_parties)
                for q in q_parties]
    if max(per_side) < 0.6:
        return 0.0
    return sum(per_side) / len(per_side)


def _name_variants(name: str) -> tuple[str, str, str]:
    """*name* as written, in its Bluebook short form, and in the short form of
    its normal-cased spelling, each without apostrophes — the forms two names
    for one case are compared in.  "Nat'l Insts. of Health v. Am. Pub. Health
    Ass'n" shares no word with "National Institutes of Health v. American
    Public Health Assn." as written, but both abbreviate to the same words; an
    ALL-CAPS Scholar caption ("NETCHOICE, LLC v. LYNN FITCH, ATTORNEY GENERAL
    OF MISSISSIPPI") abbreviates properly only once normal-cased."""
    raw = _WS_RE.sub(" ", name or "").strip()
    forms = [raw]
    for normal_case in (False, True):
        try:
            text = bluebook_names.normal_case_caption(raw) if normal_case else raw
            forms.append(bluebook_names.abbreviate_case_name(text))
        except Exception:
            forms.append(raw)
    return tuple(_APOSTROPHE_RE.sub("", f) for f in forms)


def _byline_year(source: str) -> str:
    """The year at the end of a Scholar byline ("145 S. Ct. 2658 - Supreme
    Court, 2025" → "2025"), or "".  The last year-like number is taken, so a
    page number in the citation ahead of it ("93 S. Ct. 1973") is passed by."""
    years = _BYLINE_YEAR_RE.findall(source or "")
    return years[-1] if years else ""


def _scholar_case_id(url: str) -> str:
    """The ``case=`` id of a Scholar opinion URL, or ""."""
    m = re.search(r"[?&]case=(\d+)", url or "")
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# The cases citing a case: Scholar's "Cited by" lists
# ---------------------------------------------------------------------------
# Every case Scholar knows — whether it holds the opinion or only the citation
# — has an id its "Cited by" link lists the citing cases under
# (``/scholar?cites=<id>``).  For an opinion Scholar holds, that is the same
# number as its ``scholar_case?case=`` id (and its "How cited" ``about=``).
# The list comes ten to a page, each case with the passage where it cites the
# one asked about and Scholar's mark for how much it discusses it, and takes
# a search's options: newest first (``scisbd=2``), a span of years
# (``as_ylo``/``as_yhi``) and the courts (``as_sdt``).

#: Cases on a page of Scholar's citing list.
CITING_PAGE_SIZE = 10

_CITED_BY_RE = re.compile(r"Cited by\s+([\d,]+)", re.IGNORECASE)
_CITES_ID_RE = re.compile(r"[?&]cites=(\d+)")
_DEPTH_ICON_RE = re.compile(r"\blod(\d)\b")
_RESULT_COUNT_RE = re.compile(r"([\d,.]+)\s+results?\b", re.IGNORECASE)


def _cited_by_link(div) -> tuple[int, str]:
    """A result's "Cited by N" link: N, and the ``cites=`` id the citing
    cases are listed under — (0, "") when it has none."""
    for link in div.find_all("a"):
        m = _CITED_BY_RE.fullmatch(_WS_RE.sub(" ", link.get_text()).strip())
        if m:
            listed = _CITES_ID_RE.search(link.get("href") or "")
            return (int(m.group(1).replace(",", "")),
                    listed.group(1) if listed else "")
    return 0, ""


# A result whose title links to another source of the case — "Burdick v.
# Takushi" to Cornell's Legal Information Institute — while Scholar holds its
# own copy among the case's other versions: its "All 5 versions" page
# (``/scholar?cluster=<id>``) lists it, "- Google Scholar" in its byline.
# The cluster's id is not the copy's ``case=`` id (Burdick's are
# 2203153069610266193 and 5954330685109690289), so the page is read.
_VERSIONS_RE = re.compile(r"All\s+[\d,]+\s+versions", re.IGNORECASE)
_CLUSTER_ID_RE = re.compile(r"[?&]cluster=(\d+)")


def _versions_link(div) -> str:
    """A result's "All N versions" page, as an absolute URL, or ""."""
    for link in div.find_all("a", href=True):
        href = link["href"]
        if (_VERSIONS_RE.fullmatch(_WS_RE.sub(" ", link.get_text()).strip())
                and _CLUSTER_ID_RE.search(href)):
            return SCHOLAR_BASE + href if href.startswith("/") else href
    return ""


def is_versions_url(url: str) -> bool:
    """Whether *url* is a case's "All N versions" page (see
    :func:`_versions_link`), which :meth:`GoogleScholarFetcher.fetch_by_url`
    follows to Scholar's own copy."""
    return ("/scholar?" in (url or "")
            and bool(_CLUSTER_ID_RE.search(url or "")))


def scholar_version_url(versions_html: str) -> str:
    """Scholar's own copy among those a versions page lists — its
    ``scholar_case?case=`` URL, absolute — or "" where it lists none."""
    soup = BeautifulSoup(versions_html or "", "html.parser")
    for div in soup.find_all("div", class_="gs_r"):
        h3 = div.find("h3", class_="gs_rt")
        a = h3.find("a", href=True) if h3 else None
        if a and "scholar_case?case=" in a["href"]:
            href = a["href"]
            return SCHOLAR_BASE + href if href.startswith("/") else href
    return ""


def _bare_result_title(h3) -> str:
    """The title of a result Scholar holds no opinion for — "[CITATION]
    Smith v. Jones" — without the bracketed label."""
    for label in h3.find_all("span", class_=re.compile(r"^gs_ct")):
        label.decompose()
    title = _WS_RE.sub(" ", h3.get_text(" ")).strip()
    return re.sub(r"^\[[A-Z]+\]\s*", "", title)


@dataclass
class CitingResult:
    """A case on a page of Scholar's citing list."""

    title: str
    url: str = ""     # its scholar_case page; "" where Scholar has only its cite
    source: str = ""  # the byline: "166 F. 4th 798 - Court of Appeals, ..."
    # Where it cites the case, as runs of (text, highlighted): Scholar bolds
    # the words of the cited case's name and citation.
    passage: list = field(default_factory=list)
    # Scholar's bars for how much the case discusses the cited one — 1 briefly,
    # 3 at length — and their caption; 0 when it only cites it.
    depth: int = 0
    depth_label: str = ""
    cited_by: int = 0
    cites_id: str = ""


@dataclass
class CitingPage:
    """A page of Scholar's citing list."""

    results: list
    start: int = 0
    total: Optional[int] = None   # Scholar's estimate: "About 4,290 results"
    has_next: bool = False


def citing_url(cites_id: str, *, by_date: bool = False,
               year_from: Optional[int] = None,
               year_to: Optional[int] = None, courts=(),
               start: int = 0, words: str = "") -> Optional[str]:
    """The page of Scholar's list of the cases citing the case it lists under
    *cites_id*, starting at the *start*-th: newest first when *by_date*
    (Scholar's own order otherwise, by relevance), decided from *year_from*
    to *year_to*, by the *courts* given (CourtListener ids), and holding
    *words*, a search as Scholar's own box takes it.  None when no court
    asked for is one Scholar carries."""
    jurisdiction = scholar_jurisdiction_value(courts)
    if jurisdiction is None:
        return None
    url = f"{SCHOLAR_BASE}/scholar?cites={cites_id}&as_sdt={jurisdiction}&hl=en"
    if words:
        url += f"&scipsc=1&q={quote_plus(words)}"
    if by_date:
        url += "&scisbd=2"
    if year_from:
        url += f"&as_ylo={int(year_from)}"
    if year_to:
        url += f"&as_yhi={int(year_to)}"
    if start:
        url += f"&start={int(start)}"
    return url


def _passage_runs(rs) -> list[tuple[str, bool]]:
    """A citing-list result's passage as runs of (text, highlighted), its
    spacing tidied across the runs' edges."""
    for age in rs.find_all("span", class_="gs_age"):
        age.decompose()       # "16 years ago - ", on a list sorted by date
    raw: list[tuple[str, bool]] = []
    for node in rs.descendants:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            bold = any(p.name == "b" for p in node.parents
                       if p is not rs and p is not None)
            raw.append((_WS_RE.sub(" ", str(node)), bold))
        elif isinstance(node, Tag) and node.name == "br":
            raw.append((" ", False))
    runs: list[tuple[str, bool]] = []
    for text, bold in raw:
        if runs and runs[-1][0].endswith(" ") and text.startswith(" "):
            text = text[1:]
        if not text:
            continue
        if runs and runs[-1][1] == bold:
            runs[-1] = (runs[-1][0] + text, bold)
        else:
            runs.append((text, bold))
    if runs:
        runs[0] = (runs[0][0].lstrip(), runs[0][1])
        runs[-1] = (runs[-1][0].rstrip(), runs[-1][1])
    return [run for run in runs if run[0]]


def parse_citing_page(html: str, start: int = 0) -> CitingPage:
    """The cases on a page of Scholar's citing list (see :func:`citing_url`)."""
    soup = BeautifulSoup(html, "html.parser")
    rows = [div for div in soup.find_all("div", class_="gs_r")
            if "gs_or" in (div.get("class") or [])]
    if not rows:
        # Markup changed?  Any result with a title — the row naming the
        # cited case itself heads the page under an <h2>, not an <h3>.
        rows = [div for div in soup.find_all("div", class_="gs_r")
                if div.find("h3", class_="gs_rt")]
    results: list[CitingResult] = []
    for div in rows:
        h3 = div.find("h3", class_="gs_rt")
        if h3 is None:
            continue
        depth, depth_label = 0, ""
        for img in h3.find_all("img"):
            m = _DEPTH_ICON_RE.search(img.get("src") or "")
            if m:
                depth = int(m.group(1))
                depth_label = (img.get("title") or img.get("alt") or "").strip()
                break
        a = h3.find("a", href=True)
        if a and "scholar_case" in a["href"]:
            url = a["href"]
            if url.startswith("/"):
                url = SCHOLAR_BASE + url
            title = _WS_RE.sub(" ", a.get_text()).strip()
        elif a and _versions_link(div):
            # Linked to another source; Scholar's copy is among its versions.
            url = _versions_link(div)
            title = _WS_RE.sub(" ", a.get_text()).strip()
        else:
            url, title = "", _bare_result_title(h3)
        if not title:
            continue
        gs_a = div.find("div", class_="gs_a")
        rs = div.find("div", class_="gs_rs")
        cited_by, cites_id = _cited_by_link(div)
        results.append(CitingResult(
            title=title, url=url,
            source=_WS_RE.sub(" ", gs_a.get_text()).strip() if gs_a else "",
            passage=_passage_runs(rs) if rs else [],
            depth=depth, depth_label=depth_label,
            cited_by=cited_by, cites_id=cites_id,
        ))
    total = None
    about = soup.find(id="gs_ab_md")
    if about is not None:
        m = _RESULT_COUNT_RE.search(_WS_RE.sub(" ", about.get_text(" ")))
        if m:
            digits = re.sub(r"\D", "", m.group(1))
            total = int(digits) if digits else None
    nav = soup.find(id="gs_n")
    if nav is not None:
        has_next = nav.find("span", class_="gs_ico_nav_next") is not None
    else:
        # No page links at all: a list that fits on one page — unless the
        # count says otherwise.
        has_next = (total is not None and len(results) >= CITING_PAGE_SIZE
                    and start + len(results) < total)
    return CitingPage(results, start=start, total=total, has_next=has_next)


_CASE_NAME_H3_RE = re.compile(
    r"<h3\b[^>]*\bid\s*=\s*[\"']?gsl_case_name\b[^>]*>(.*?)</h3>",
    re.IGNORECASE | re.DOTALL,
)


def opinion_caption(html: str) -> str:
    """The caption at the head of a Scholar opinion page — "ROE ET AL. v.
    WADE, DISTRICT ATTORNEY OF DALLAS COUNTY." — or "" when the page has
    none.  Read straight off the markup, without parsing the opinion, so a
    cached copy can be checked against the case a citation names cheaply."""
    m = _CASE_NAME_H3_RE.search(html or "")
    if not m:
        return ""
    text = re.sub(r"<[^>]+>", " ", m.group(1))
    return _WS_RE.sub(" ", _html.unescape(text)).strip()


@dataclass
class OpinionPart:
    """A section of an opinion: header, majority, concurrence, or dissent."""

    label: str
    kind: str  # header | majority | concurrence | dissent
    blocks: list[Block] = field(default_factory=list)
    footnotes: list[Block] = field(default_factory=list)


_WS_RE = re.compile(r"\s+")
# Google's promo line at the foot of every scholar_case page
_SAVE_TREES_RE = re.compile(r"^save trees\b", re.IGNORECASE)
_LEADING_CONTROL_MARK_RE = re.compile(r"^<\s*\d{1,12}\s*$")
_H_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK_TAGS = _H_TAGS | {
    "p", "div", "blockquote", "center", "pre", "table", "tbody", "thead",
    "tr", "ul", "ol", "li", "dl", "dt", "dd",
}
_FMT_KEYS = ("italic", "bold", "underline", "small", "sup")


def _educate_block_quotes(block: "Block") -> None:
    """Curl quotes across a whole block so pairing context survives span
    boundaries (e.g. a quote directly before an italicized word)."""
    full = "".join(s.text for s in block.spans)
    fixed = educate_quotes(full)
    if fixed == full:
        return
    pos = 0
    for s in block.spans:
        end = pos + len(s.text)
        s.text = fixed[pos:end]
        pos = end


NBSP = "\u00a0"
# The spaces between a section or paragraph sign and the number it heads
# ("§ 1983", "§§ 1981-1983", "¶ 12"): bound with non-breaking ones, a line
# never ends on a bare "§" or "¶".
_SIGN_SPACE_RE = re.compile(r"(?<=[§¶])[ \t]+(?=\d)")


def bind_signs_to_numbers(text: str) -> str:
    """*text* with the spaces after each section or paragraph sign and before
    its number made non-breaking, one for one, so offsets into it still
    hold."""
    if "§" not in text and "¶" not in text:
        return text
    return _SIGN_SPACE_RE.sub(lambda m: NBSP * len(m.group(0)), text)


def bind_block_signs_to_numbers(block: "Block") -> None:
    """:func:`bind_signs_to_numbers` across a whole block, whose "§ " can close
    one span and its number open the next (a citation's link)."""
    full = "".join(s.text for s in block.spans)
    fixed = bind_signs_to_numbers(full)
    if fixed == full:
        return
    pos = 0
    for s in block.spans:
        end = pos + len(s.text)
        s.text = fixed[pos:end]
        pos = end


def finish_block_text(block: "Block") -> None:
    """The last touches every opinion parser gives a block's text: curled
    quotes, and each section or paragraph sign bound to its number."""
    _educate_block_quotes(block)
    bind_block_signs_to_numbers(block)


def _visible_block_text(block: "Block") -> str:
    return _WS_RE.sub(
        " ", "".join(s.text for s in block.spans if not s.pagenum)
    ).strip()


def _drop_leading_control_marks(blocks: list[Block]) -> list[Block]:
    """Remove Scholar's occasional escaped internal id before the caption.

    Some stored Scholar pages begin ``&lt;179928`` (or similar ``<digits``)
    before the first real caption/citation block.  BeautifulSoup turns that
    into a text paragraph, but it is not opinion text.
    """
    first_real = 0
    while first_real < len(blocks):
        if _LEADING_CONTROL_MARK_RE.match(_visible_block_text(blocks[first_real])):
            first_real += 1
            continue
        break
    return blocks[first_real:] if first_real else blocks


def parse_opinion_blocks(html: str) -> list[Block]:
    """
    Parse Scholar's #gs_opinion HTML into a list of formatted blocks.

    Block boundaries follow the source's block-level tags; inline tags
    (i/em, b/strong, u, small, sup) become span attributes.  Anchors with
    class ``gsl_pagenum`` become page-marker spans, and anchors pointing
    at other scholar_case pages become citation-link spans.
    """
    # CourtListener's combined opinion (reused here for its Google-Scholar-like
    # star pagination) can arrive as an XML document; drop the declaration so it
    # isn't parsed as stray text and bs4 doesn't warn.  Scholar HTML is
    # unaffected (it has no such declaration).
    html = re.sub(r"^\s*<\?xml[^>]*\?>", "", html or "")
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(id="gs_opinion") or soup
    for bad in root.find_all(["script", "style"]):
        bad.decompose()
    for bad in root.find_all(id="gs_dont_print"):  # "Save trees…" promo line
        bad.decompose()
    # Most pages duplicate each page marker (bare margin label + inline
    # star form); some older ones carry only the bare form.
    has_pagenum2 = root.find("a", class_="gsl_pagenum2") is not None

    blocks: list[Block] = []
    cur: list[Span] = []

    def emit(
        text: str,
        fmt: dict,
        *,
        pagenum: bool = False,
        link: str = "",
        fnref: str = "",
        fndef: str = "",
    ) -> None:
        text = _WS_RE.sub(" ", text)
        if not text:
            return
        if not cur:
            text = text.lstrip()
            if not text:
                return
        elif cur[-1].text.endswith((" ", "\n")) and text.startswith(" "):
            text = text.lstrip(" ")
            if not text:
                return
        last = cur[-1] if cur else None
        if (
            last is not None
            and not pagenum
            and not last.pagenum
            and not (fnref or fndef or last.fnref or last.fndef)
            and link == last.link
            and all(getattr(last, k) == fmt.get(k, False) for k in _FMT_KEYS)
        ):
            last.text += text
        else:
            cur.append(
                Span(
                    text=text,
                    pagenum=pagenum,
                    link=link,
                    fnref=fnref,
                    fndef=fndef,
                    **{k: fmt.get(k, False) for k in _FMT_KEYS},
                )
            )

    def flush(kind: str) -> None:
        nonlocal cur
        while cur and not cur[-1].text.strip():
            cur.pop()
        if cur:
            cur[-1].text = cur[-1].text.rstrip()
            blocks.append(Block(kind=kind, spans=cur))
        cur = []

    def last_pagenum() -> Optional[str]:
        """The most recent page marker still in the current
        block (skipping trailing whitespace), or None — lets us drop a star
        marker emitted twice in a row (CourtListener does this)."""
        for s in reversed(cur):
            if s.pagenum:
                return s.text.strip()
            if s.text.strip():
                return None
        return None

    def walk(node: Tag, fmt: dict, kind: str, link: str = "") -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                emit(str(child), fmt, link=link)
                continue
            if not isinstance(child, Tag):
                continue
            name = (child.name or "").lower()
            if name == "br":
                if cur:
                    cur.append(Span(text="\n"))
                continue
            if name == "hr":
                flush(kind)
                continue
            if name == "a":
                classes = [c.lower() for c in (child.get("class") or [])]
                if "gsl_pagenum" in classes or "gsl_pagenum2" in classes:
                    # Scholar emits the marker twice: a bare margin label
                    # ("115", gsl_pagenum) and the inline star form
                    # ("*115", gsl_pagenum2).  Keep one, always star-prefixed.
                    t = _WS_RE.sub(" ", child.get_text()).strip()
                    if t and (
                        "gsl_pagenum2" in classes or not has_pagenum2
                    ):
                        emit(citations.star_marker(t), fmt, pagenum=True)
                    continue
                aname = str(child.get("name") or child.get("id") or "")
                if "gsl_hash" in classes and aname:
                    # Footnote anchors: in-text reference name="r[N]" links
                    # to the body anchor name="[N]"; N is globally unique
                    # even though the displayed marker restarts per opinion.
                    t = _WS_RE.sub(" ", child.get_text()).strip()
                    if aname.startswith("r["):
                        if t:
                            emit(t, fmt, fnref=aname[1:])
                        continue
                    if aname.startswith("["):
                        if t:
                            emit(t, fmt, fndef=aname)
                        continue
                href = child.get("href") or ""
                if "scholar_case" in href:
                    if href.startswith("/"):
                        href = SCHOLAR_BASE + href
                    # Recurse so the markup inside the anchor (Scholar nests
                    # its italics inside the link) is preserved verbatim.
                    walk(child, fmt, kind, link=href)
                    continue
                walk(child, fmt, kind, link=link)  # footnote anchors etc.
                continue
            if name == "span":
                classes = [c.lower() for c in (child.get("class") or [])]
                if "star-pagination" in classes:
                    # CourtListener marks a reporter page break with
                    # <span class="star-pagination">*1005</span>.  Emit it as a
                    # page marker exactly like Scholar's, so the page gutter and
                    # pin cites work; CL sometimes repeats the same marker twice
                    # in a row, so drop an immediate duplicate.
                    t = citations.star_marker(
                        _WS_RE.sub(" ", child.get_text()),
                        str(child.get("citation-index") or ""))
                    if t and last_pagenum() != t:
                        emit(t, fmt, pagenum=True)
                    continue
                # any other span falls through to a generic walk of its children
            if name in _BLOCK_TAGS:
                flush(kind)
                child_fmt = fmt
                if name == "center":
                    child_kind = "center"
                elif name == "blockquote":
                    child_kind = "blockquote"
                elif name in _H_TAGS:
                    child_kind = kind if kind == "center" else "heading"
                    child_fmt = {**fmt, "bold": True}
                else:
                    child_kind = kind
                walk(child, child_fmt, child_kind, link=link)
                flush(child_kind)
                continue
            if name in ("i", "em", "cite"):
                walk(child, {**fmt, "italic": True}, kind, link=link)
            elif name in ("b", "strong"):
                walk(child, {**fmt, "bold": True}, kind, link=link)
            elif name == "u":
                walk(child, {**fmt, "underline": True}, kind, link=link)
            elif name == "small":
                walk(child, {**fmt, "small": True}, kind, link=link)
            elif name in ("sup", "sub"):
                walk(child, {**fmt, "sup": True}, kind, link=link)
            else:
                walk(child, fmt, kind, link=link)

    walk(root, {}, "para")
    flush("para")
    blocks = [b for b in blocks if not _SAVE_TREES_RE.match(b.text().strip())]
    blocks = _drop_leading_control_marks(blocks)
    for block in blocks:
        finish_block_text(block)
    return blocks


def blocks_to_text(blocks: list[Block]) -> str:
    """Plain-text rendering of parsed blocks, paragraphs separated by blank lines."""
    parts = [b.text().strip() for b in blocks]
    return "\n\n".join(p for p in parts if p)


def _opinion_substance(html: str) -> str:
    """What a reader sees of an opinion page — its words and its star
    pages, the spacing evened out — so two copies of a page compare equal
    unless Scholar changed one of those, not merely its markup."""
    return re.sub(r"\s+", " ",
                  blocks_to_text(parse_opinion_blocks(html or ""))).strip()


def text_similarity(a: str, b: str, n: int = 4) -> float:
    """
    Word n-gram shingle containment between two texts, in [0, 1].

    Containment (|A∩B| / min(|A|, |B|)) rather than Jaccard, so the score
    is not penalized when one source includes extra material the other
    lacks (syllabus, headnotes, parallel cites).  Texts of the same
    opinion typically score far above 0.6; different opinions score
    near 0 even when they discuss the same subject.
    """
    def shingles(t: str) -> set[str]:
        words = re.findall(r"[a-z0-9]+", t.lower())
        return {" ".join(words[i: i + n]) for i in range(len(words) - n + 1)}

    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / min(len(sa), len(sb))


# --- Opinion segmentation -------------------------------------------------
# A separate-opinion header starts its own block and names a justice/judge
# plus "concurring"/"dissenting", e.g.:
#   MR. JUSTICE STEWART, concurring.
#   Justice O'CONNOR, with whom Justice BRENNAN joins, dissenting.
#   KOZINSKI, Circuit Judge, dissenting:
#   LYONS, Justice (dissenting).          [Alabama-style spelled-out role]
#
# "Justice" and the justice's name — with no sentence about the justice
# after it: "Justice Roberts has said: … (Roberts, C.J., concurring in the
# judgment)." closes Judge Mathis's concurrence in Randolph v. Macauley (155
# F.4th 859), and opens nothing.  A comma after the name ("JUSTICE DOUGLAS,
# while joining …") leaves the role to come.
_JUSTICE_NAMED = (
    r"(?:CHIEF\s+)?JUSTICE\s+\S+(?!\S)"
    r"(?!(?<![,:])\s+(?!(?:concurring|dissenting|concurs|dissents|with|and"
    r"|joins?|joined)\b)(?-i:[a-z]))")
_SEP_HEADER_RE = re.compile(
    # A line that closes a parenthesis it never opened is the tail of a
    # citation's parenthetical wrapped onto a line of its own, as a text
    # kept line by line wraps it: "(Wilkinson and" / "Agee, JJ., dissenting)
    # (internal quotation marks omitted)." in CourtListener's text of Wise v.
    # Circosta, 978 F.3d 93 (4th Cir. 2020) (en banc), which opened a
    # phantom dissent.  A byline closes only its own: "ABRAHAMSON, J.
    # (dissenting).", "… joined by CUMMINGS, BAUER (in No. 96-1361), …".
    r"^(?![^()]*\))"
    r"\s*(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:" + _JUSTICE_NAMED + r"|"
    r"[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3}\s*,\s*"
    r"(?:C\.\s*J\.|JJ?\.|(?:Chief\s+|Senior\s+|Presiding\s+)?"
    r"(?:Circuit\s+|District\s+|Bankruptcy\s+)?(?:Judge|Justice))"
    # A title is the byline's own when nothing names the judge after it:
    # "JACKSON, Justice, dissenting".  "In Brinegar, Justice Jackson, after
    # observing … (dissenting opinion), continued:" is a sentence of the
    # Leon dissent (468 U.S. 897), not another opinion.
    r"(?!(?-i:\s+[A-Z][a-z])))"
    r".{0,200}?\b(?:concurring|dissenting)"
    # A real header ends right after the role phrase (allowing "in part…"
    # tails and trailing footnote markers).  Prose that merely *mentions*
    # someone concurring ("Justice Frankfurter prefaced his concurring
    # opinion in Youngstown…") runs on past it and must not match.
    # Or after the judges joining it, when they are named after the role
    # — a list that can run long and note what each joins: "FLAUM, Circuit
    # Judge, concurring, joined by CUMMINGS, BAUER (in No. 96-1361), CUDAHY
    # (in 95-3128), KANNE (in part), and EVANS, Circuit Judges." (Jansen v.
    # Packaging Corp. of Am., 123 F.3d 490).
    # The cases a role is in are numbered, and the period of "No." or "p." is
    # no sentence's end: "MR. JUSTICE WHITE, concurring in the judgments in
    # No. 153 (post, p. 672) and No. 89 and dissenting in Nos. 569 and 570."
    # (Lemon v. Kurtzman, 403 U.S. 602).
    r"(?:(?:[^.:]|(?:(?<=\bNos)|(?<=\bNo)|(?<=\bpp)|(?<=\bp))\.){0,80}"
    r"|,?\s*joined\s+by\s+(?:[^.:()]|\([^()]{0,40}\)){1,300})"
    r"[.:]?\s*(?:(?:\[[^\]\s]{1,6}\]|[*†‡]|\d{1,2})\s*)*$",
    re.IGNORECASE | re.DOTALL,
)
# Syllabus disposition lines ("BLACKMUN, J., delivered the opinion…;
# STEWART, J., filed a concurring opinion…") look like separate-opinion
# headers but are not.
_NOT_SEP_RE = re.compile(
    r"\b(?:filed|delivered|announced)\b"
    # A vote/join note can mention somebody else's "dissenting opinion"
    # without opening another opinion: "WHITE concurs in Paragraph 2 of
    # BLACKMUN'S dissenting opinion."  The broad header pattern otherwise
    # mistakes the referenced role word for White's own role.
    r"|\bconcurs?\s+in\b.{0,160}\b(?:concurring|dissenting)\s+opinion\b",
    re.IGNORECASE | re.DOTALL,
)

# A separate opinion introduced *without* "concurring"/"dissenting": the bare
# old-style attribution ("MR. JUSTICE HOLMES:" opening his separate opinion in
# INS v. AP), an end-of-report statement ("Statement of JUSTICE SOUTER." in
# Lucas), or the state-court style bare byline ("TRAYNOR, J." opening his
# Escola concurrence).  Exactly one justice name followed by the closing
# punctuation — anything longer is prose — and any footnote marker on it
# ("MR. JUSTICE BRENNAN.[*]" in Lemon v. Kurtzman, 403 U.S. 602, the note
# naming the cases his opinion covers).  Only honored once the majority
# opinion has begun: before it, the same bare line would be the majority's
# own byline.
_BARE_SEP_HEADER_RE = re.compile(
    r"^(?:Statement\s+of\s+)?"
    r"(?:(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(?:CHIEF\s+)?JUSTICE\s+"
    r"[A-Z][\w.'’-]+\s*[.:]"
    r"|[A-Z][\w.'’-]+,\s*(?:(?:C\.|Ch\.)\s*)?J\.)"
    r"\s*(?:(?:\[[^\]\s]{1,6}\]|[*†‡]|\d{1,2})\s*)*$",
    re.IGNORECASE,
)
# OCR from the earliest U.S. Reports often turns the long-s in ``Justice``
# into strings such as ``Jujtice``, ``Juftke``, or ``7ujh~?~``.  Restrict this
# deliberately loose recovery rule to a whole short byline so the noisy word
# cannot create a boundary in running prose.
_OCR_JUSTICE_BYLINE_RE = re.compile(
    r"^\W{0,8}[A-Z][A-Za-z.’'~!-]{2,30},\W{0,4}[J7][A-Za-z~?]{3,12}"
    r"[.\s*t]*$",
    re.IGNORECASE,
)

# Some U.S. Reports separate opinions omit the role from the byline and put a
# joinder clause there instead:
#
#   MR. JUSTICE BLACKMUN, with whom THE CHIEF JUSTICE and MR. JUSTICE BLACK join.
#   I dissent, and I do so for two reasons: ...
#
# Treat the standalone joinder byline as a keyword-less attribution; the
# following paragraphs determine whether it is a concurrence or dissent via
# _peek_sep_kind.  Requiring the complete ``with whom ... join(s)`` form keeps
# ordinary references to a justice, and syllabus lines that merely announce a
# filed opinion, from becoming false boundaries.
_JOINED_SEP_HEADER_RE = re.compile(
    r"^\s*(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(?:CHIEF\s+)?JUSTICE\s+"
    r"[A-Z][\w.'’-]+\s*(?:"
    r",\s*with\s+whom\s+.{1,180}?\bjoins?\s*[.:]?"
    # The older reports' forms, the joiner named after the verb: "Mr.
    # Justice CLIFFORD (with whom concurred Mr. Justice FIELD):" (The China,
    # 74 U.S. (7 Wall.) 53) — set in parentheses, or after a comma with the
    # heading's colon closing it.  (A sentence ending "… and Mr. Justice GRAY
    # dissented." is a vote, no heading.)
    r"|\(\s*with\s+whom\s+(?=[^()]*\b(?:concur|join|agree)\w*\b)[^()]{1,180}"
    r"\)\s*[.:]?"
    r"|,\s*with\s+whom\s+(?:concurred|joined|agreed)\s+[^:]{1,180}:"
    r")\s*(?:(?:\[[^\]\s]{1,6}\]|[*†‡]|\d{1,2})\s*)*$",
    re.IGNORECASE | re.DOTALL,
)

# An explicit hand-off to a separate opinion that never says which way it
# goes: "MR. JUSTICE FIELD delivered the following separate opinion."
# (Mugler v. Kansas).  The role is read from the opinion's opening lines
# ("I dissent from the judgment…") by _peek_sep_kind.
_SEP_DELIVERED_RE = re.compile(
    r"^\s*(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:(?:CHIEF\s+)?JUSTICE\s+[A-Z][\w.'’-]+|[A-Z][\w.'’-]+,\s*(?:C\.\s*)?J\.)"
    r"\s+delivered\s+(?:the\s+following|a)\s+"
    r"(?:separate|concurring|dissenting)\s+opinion",
    re.IGNORECASE,
)

# Another role-less historical U.S. Reports form reverses the usual byline:
#
#   Separate opinion of MR. JUSTICE McREYNOLDS.
#   The separate opinion of MR. JUSTICE McREYNOLDS.
#
# It is a definite opinion boundary, but "separate" alone does not establish
# whether the writing concurs or dissents.  The role is resolved after all
# boundaries are known, using the disposition and neighboring writings.
_SEP_OF_RE = re.compile(
    r"^\s*(?:The\s+)?Separate\s+opinion\s+of\s+"
    r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(?:CHIEF\s+)?JUSTICE\s+"
    r"[A-Z][\w.'’-]+\s*[.:]?\s*$",
    re.IGNORECASE,
)


# A justice's vote, noted on a line of its own — "Mr. Justice DANIEL
# dissented." (Mitchell v. Harmony, 54 U.S. 115), "LOBRANO, J., CONCURS IN
# THE RESULTS." — which the old reports, and some courts still, also set as
# the heading of the justice's own opinion.  One justice: a line naming
# several ("Mr. Justice McLEAN and Mr. Justice CURTIS dissented.") records
# their votes, their opinions headed apart.  It opens an opinion only where
# that opinion follows it (see _opens_own_writing).
_VOTE_LINE_RE = re.compile(
    r"^\s*(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:(?:CHIEF\s+)?JUSTICE\s+[A-Z][\w.'’-]+"
    r"|[A-Z][\w.'’-]+,\s*(?:(?:C\.|P\.)\s*)?JJ?\.)"
    r",?\s+(?:also\s+)?(?:dissent(?:ed|s)|concur(?:red|s))\b"
    r"[^.:;]{0,100}[.:]?\s*$",
    re.IGNORECASE,
)


# A byline's name and title as the circuits and the Court set them, in
# capitals: "KETHLEDGE, Circuit Judge", "JOHN K. BUSH, Circuit Judge",
# "McKEAGUE, J.", "JUSTICE SOTOMAYOR".  The name is case-sensitive (a
# "Mc"/"De" prefix aside), so a sentence opening "In his statement …, Judge
# Bush" names nobody.
_CAPS_NAME = r"(?-i:[A-Z](?:c|ac|e|a|i|o)?[A-Z.'’-]*)"
_CAPS_BYLINE_NAME = (
    r"(?:(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(?:CHIEF\s+)?JUSTICE\s+" + _CAPS_NAME
    + r"|" + _CAPS_NAME + r"(?:\s+" + _CAPS_NAME + r"){0,3}\s*,\s*"
    r"(?:C\.\s*J\.|JJ?\.|(?:Chief\s+|Senior\s+|Presiding\s+)?"
    r"(?:Circuit\s+|District\s+|Bankruptcy\s+)?(?:Judge|Justice)))"
)
# The judges a byline says join the writing, named before its role: "MURPHY,
# Circuit Judge, with whom SUTTON, Chief Judge, and KETHLEDGE, Circuit Judge,
# join, concurring in the denial of rehearing en banc."
_BYLINE_JOINDER = r"(?:\s*,\s*with\s+whom\s+[^:]{1,240}?\bjoins?\b)?"
# A writing that neither concurs nor dissents: a statement respecting an
# order — "JOHN K. BUSH, Circuit Judge, respecting the denial of rehearing en
# banc." (164 F.4th 529 (6th Cir. 2026)), "Statement of JUSTICE SOTOMAYOR
# respecting the denial of certiorari."
_RESPECTING_ROLE = (
    r"(?:(?:filed\s+a\s+)?statement\s+)?respecting\s+(?:the\s+)?"
    r"(?:denial|grant|dismissal|order|vacatur|disposition)\b"
)
_STATEMENT_HEADER_RE = re.compile(
    r"^\s*(?:Statement\s+of\s+(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:(?:CHIEF\s+)?JUSTICE|(?:Chief\s+|Senior\s+)?(?:Circuit\s+|"
    r"District\s+)?Judge)\s+[A-Z][\w.'’-]+"
    r"|" + _CAPS_BYLINE_NAME + r")" + _BYLINE_JOINDER
    + r"\s*,?\s*" + _RESPECTING_ROLE + r"(?:[^.:]|\bNos?\.){0,200}"
    r"[.:]?\s*(?:(?:\[[^\]\s]{1,6}\]|[*†‡]|\d{1,2})\s*)*$",
    re.IGNORECASE,
)


def _is_statement_label(label: str) -> bool:
    """Whether a part's heading opens a statement (see _STATEMENT_HEADER_RE),
    which stays a "separate" writing: it neither concurs nor dissents."""
    return bool(re.match(r"\s*Statement\b", label or "", re.IGNORECASE)
                or re.search(r"\brespecting\s+(?:the\s+)?(?:denial|grant|"
                             r"dismissal|order|vacatur|disposition)\b",
                             label or "", re.IGNORECASE))


# A byline that runs on into the writing's first sentence, as the Sixth
# Circuit sets it: "KETHLEDGE, Circuit Judge, concurring. I join the court's
# opinion…" (155 F.4th 795).  Group "byline" is split onto a block of its own.
# The byline closes at its first period or colon, and the text after it opens
# a sentence.  The role takes only what qualifies it — "in part and
# dissenting in part", "in the denial of rehearing en banc" — and no clause
# of a sentence: "FLAUM, Circuit Judge, concurring, joined the court's
# opinion. He wrote…" is prose.
_RUNON_BYLINE_RE = re.compile(
    r"^\s*(?P<byline>" + _CAPS_BYLINE_NAME + _BYLINE_JOINDER + r"\s*,\s*"
    r"(?P<role>(?:concurring|dissenting)"
    r"(?:\s+(?:in|from|with|as\s+to|and)\b[^.:,]{0,140})?"
    r"(?:,\s*(?:and\s+)?(?:concurring|dissenting)\b[^.:,]{0,100})?"
    r"|" + _RESPECTING_ROLE + r"[^.:,]{0,160})"
    r"(?P<end>[.:]))"
    r"\s+(?=[“\"‘'(\[]?[A-Z])",
    re.IGNORECASE,
)

# A heading the Sixth Circuit sets between rules over each writing —
# "_________________ CONCURRENCE _________________", "STATEMENT", "ORDER",
# "OPINION" — or a rule alone.  It goes with the writing it heads.
_RULED_HEADING_RE = re.compile(
    r"^\s*(?:_{3,}\s*)?"
    r"(?:(?-i:(?=[A-Z ]{0,80}(?:CONCUR|DISSENT|STATEMENT|OPINION|ORDER))"
    r"[A-Z][A-Z ]{0,80}?)\s*(?:_{3,})?|_{3,})\s*$"
)
# The heading over a court's order ("ORDER", set between rules), which opens
# the court's own writing where no byline does.
_ORDER_HEADING_RE = re.compile(
    r"^\s*(?:_{3,}\s*)?(?-i:ORDER)\s*(?:\[[^\]\s]{1,6}\]|[*†‡])?\s*"
    r"(?:_{3,})?\s*$"
)


# A writing headed by its title alone, its writer signing at its end, as
# Missouri's courts set theirs: "DISSENTING OPINION" over Judge Wilson's
# dissent in D.J. v. First Student, Inc. (707 S.W.3d 581), signed
# "__________ Paul C. Wilson, Judge" — "CONCURRING OPINION", "OPINION
# CONCURRING IN PART AND DISSENTING IN PART", "SEPARATE OPINION".
_TITLED_WRITING_RE = re.compile(
    r"^\s*(?:(?P<pre>(?:SEPARATE|CONCURRING|DISSENTING|CONCURRING\s+AND\s+"
    r"DISSENTING)\s+OPINION)"
    r"|OPINION\s+(?P<post>(?:CONCURRING|DISSENTING)\b(?:\s+[A-Z]+){0,7})"
    r"|(?P<bare>(?:CONCURRING|DISSENTING)\s+IN\s+(?:PART|(?:THE\s+)?RESULT|"
    r"(?:THE\s+)?JUDGMENT)(?:\s+[A-Z]+){0,5}))"
    r"\s*(?:\[[^\]\s]{1,6}\]|[*†‡]|\d{1,2})?\s*$",
    re.IGNORECASE,
)
# The writer's signature closing a writing: "Zel M. Fischer, Judge", set
# under a rule; "/s/ Mary R. Russell, Chief Justice"; Texas's "James D.
# Blacklock Chief Justice", after the page's number — two names at least,
# with no comma to set the title off.
_SIGNATURE_WORD = (r"(?!(?:Chief|Presiding|Senior|Special|Judge|Justice)\b)"
                   r"(?-i:[A-Z])[\w.'’-]*")
_SIGNATURE_RE = re.compile(
    r"^\s*(?:\d{1,3}\s+)?(?:_{3,}\s*|/s/\s*)?"
    r"(?:(?P<name>" + _SIGNATURE_WORD + r"(?:\s+" + _SIGNATURE_WORD
    + r"){0,3}(?:,?\s+(?:Jr|Sr|II|III|IV)\.?)?),"
    r"|(?P<bare>" + _SIGNATURE_WORD + r"(?:\s+" + _SIGNATURE_WORD
    + r"){1,3}))"
    r"\s*(?P<title>(?:Chief\s+|Presiding\s+|Senior\s+|Special\s+)?"
    r"(?:Judge|Justice)|(?:C\.\s*|P\.\s*)?J\.)\s*$",
    re.IGNORECASE,
)


def signed_by(blocks: list, start: int = 0, end: "Optional[int]" = None) -> str:
    """Who signs the writing in ``blocks[start:end]`` at its end (see
    _SIGNATURE_RE): "Paul C. Wilson, Judge", or ""."""
    end = len(blocks) if end is None else end
    for b in reversed(blocks[max(start, end - 8):end]):
        m = _SIGNATURE_RE.match(_content_text(b))
        if m:
            return (f"{m.group('name') or m.group('bare')}, "
                    f"{' '.join(m.group('title').split())}")
    return ""


def _titled_writings(blocks: list, boundaries: list, titled: list) -> list:
    """*boundaries* with each writing its title alone heads (see
    _TITLED_WRITING_RE) added: past the opinion's own opening, and with no
    byline right by the title, which opens the writing itself (the Sixth
    Circuit's "DISSENT" over one; Scholar's "CONCURRING IN PART AND
    DISSENTING IN PART" under Chief Judge Cole's in In re 2016 Primary
    Election, 836 F.3d 584).  The writing starts at the caption the court
    repeats above it."""
    if not titled:
        return boundaries
    starts = sorted({bd[0] for bd in boundaries} | set(titled))
    opening = [re.sub(r"^\d{1,4}\s+", "", _content_text(b))[:40].lower()
               for b in blocks[:5]]
    added = []
    for idx in titled:
        if any(abs(bd[0] - idx) <= 3 for bd in boundaries):
            continue    # a byline over it or under it opens the writing
        if sum(len(_content_text(b)) for b in blocks[:idx]) < 2000:
            continue    # the document's own heading, before any opinion
        m = _TITLED_WRITING_RE.match(_content_text(blocks[idx]))
        role = re.sub(r"\s+", " ", (
            m.group("post") or m.group("bare") or m.group("pre")).lower())
        role = re.sub(r"\s*opinion$", "", role)
        kind = ("dissent" if "dissent" in role
                else "concurrence" if "concur" in role else "separate")
        end = next((j for j in starts if j > idx), len(blocks))
        title = re.sub(r"\b(In|And|The|Of|Part)\b",
                       lambda w: w.group(1).lower(),
                       " ".join(_content_text(blocks[idx]).split()).title())
        title = re.sub(r"\bpart\b", "Part", title)
        signer = signed_by(blocks, idx + 1, end)
        label = f"{title} ({signer})" if signer else title
        start = idx
        prev = (re.sub(r"^\d{1,4}\s+", "", _content_text(blocks[idx - 1]))[:40]
                .lower() if idx > 0 else "")
        if len(prev) >= 20 and prev in opening:
            start = idx - 1
        added.append((start, kind, label))
    return sorted(boundaries + added, key=lambda bd: bd[0])


def _ruled_heading_start(blocks: list, idx: int, floor: int) -> int:
    """Where the writing whose byline is ``blocks[idx]`` starts: before the
    ruled heading over it (see _RULED_HEADING_RE), never at or before
    ``floor``."""
    j = idx
    while j - 1 > floor and _RULED_HEADING_RE.match(
            _content_text(blocks[j - 1])):
        j -= 1
    return j


# A line recording several judges' votes, as a state court's opinion closes:
# "SHRIVER and CROWNOVER, JJ., concurring.", "SMITH, JONES and BROWN, JJ.,
# concur."  Several names, the plural title.
_JUDGES_VOTE_RE = re.compile(
    r"^\s*[A-Z][\w.'’-]+(?:\s*,\s*[A-Z][\w.'’-]+)*,?\s+(?:and|&)\s+"
    r"[A-Z][\w.'’-]+\s*,\s*JJ\.\s*,?\s*(?:concurr?(?:ing|s)?|dissent(?:ing|s)?)"
    r"\b[^.:]{0,60}[.:]?\s*$")


def _writing_follows(blocks: list, i: int) -> bool:
    """Whether a writing of some length follows the byline at ``blocks[i]``
    before the next byline — a joint concurrence's own text — rather than
    the end of the opinion or another judge's vote."""
    for b in blocks[i + 1:i + 3]:
        t = _content_text(b)
        if not t:
            continue
        if (_SEP_HEADER_RE.match(t) or _VOTE_LINE_RE.match(t)
                or _JUDGES_VOTE_RE.match(t)):
            return False
        return len(t) >= 150
    return False


def _opens_own_writing(blocks: list, i: int) -> bool:
    """Whether the writing after a vote line (see _VOTE_LINE_RE) is the
    voter's own — the next paragraph speaking in the first person: "In
    this case I find myself constrained to disagree with the opinion of the
    court…" after "Mr. Justice DANIEL dissented."  The court's order
    ("This cause came on to be heard…" after Baldwin's vote in the
    Amistad), another byline, a footnote or a quotation is not."""
    for b in blocks[i + 1: i + 3]:
        t = _content_text(b)
        if not t:
            continue
        if t[:1] in "“\"‘'[":
            return False
        return bool(re.search(r"\bI(?:\s+[a-z]|['’][a-z])|\b(?i:my|myself)\b",
                              t[:400]))
    return False


# The role a keyword-less byline's opening states: its own word for it, or
# agreement with the judgment, which is concurring.  "I agree that the
# judgments in Nos. 569 and 570 must be affirmed" opens Brennan, J.'s
# opinion in Lemon v. Kurtzman (403 U.S. 602), ahead of the "I dissent in No.
# 153" that is his vote in Tilton v. Richardson, decided with it and reported
# apart.  The first statement decides.
_PEEK_ROLE_RE = re.compile(
    r"\b(dissent|concur)|\bI\s+agree\s+(?:that\s+|with\s+)?the\s+"
    r"(?:judgments?|result)\b",
    re.IGNORECASE,
)


# The judges who join the opinion put their names under its writer's: "Hill,
# J." / "WE CONCUR:" / "Staab, C.J." (Washington's courts).
_SIGNED_CONCURRENCE_RE = re.compile(
    r"\W*(?:WE|I)\s+CONCUR\s*:|\W*WE\s+CONCUR\W*$", re.IGNORECASE)


def _peek_sep_kind_evidence(
    blocks: list, i: int, default: str = "concurrence"
) -> tuple[str, bool]:
    """Return ``(kind, found_role_language)`` for a keyword-less byline."""
    for b in blocks[i + 1: i + 4]:
        t = _content_text(b)
        if not t:
            continue
        # Role language after another byline belongs to that later judge, not
        # to the candidate being classified.
        if ((len(t) <= 300 and _SEP_HEADER_RE.match(t)
             and not _NOT_SEP_RE.search(t))
                or _BARE_SEP_HEADER_RE.match(t)
                or _JOINED_SEP_HEADER_RE.match(t)
                or _SEP_DELIVERED_RE.match(t)
                or _SEP_OF_RE.match(t)
                or (len(t) <= 400 and _STATEMENT_HEADER_RE.match(t))
                or _OCR_JUSTICE_BYLINE_RE.match(t)):
            break
        if _SIGNED_CONCURRENCE_RE.match(t):
            break
        m = _PEEK_ROLE_RE.search(t[:300])
        if m:
            return (("dissent" if (m.group(1) or "").lower() == "dissent"
                     else "concurrence"), True)
        if re.search(
            r"\b(?:opinion|view)\s+(?:is\s+)?different\b|"
            r"\bdiffer\s+from\s+(?:the\s+)?(?:court|opinion|judgment)\b",
            t[:400], re.IGNORECASE,
        ):
            return "dissent", True
        if re.search(r"\bdelivered\s+the\s+opinion(?:\s+of\s+the\s+court)?\b",
                     t[:300], re.IGNORECASE):
            return "majority", True
    return default, False


def _peek_sep_kind(blocks: list, i: int, default: str = "concurrence") -> str:
    """Role of a separate opinion whose byline does not state its role."""
    return _peek_sep_kind_evidence(blocks, i, default)[0]


_FIRST_PERSON_DISPOSITION_RE = re.compile(
    r"\bI\s+(?:(?:therefore|accordingly)\s+)?"
    r"(?:think|believe|am\s+of\s+opinion)\b[^.]{0,240}?"
    r"\b(?:judgment|decree|order)\b[^.]{0,100}?"
    r"\b(affirmed|reversed|vacated|dismissed)\b",
    re.IGNORECASE,
)
_STANDALONE_DISPOSITION_RE = re.compile(
    r"^\s*(?:(?:the\s+)?(?:judgment|decree|order)(?:\s+below)?\s+"
    r"(?:is|should\s+be|must\s+be)\s+)?"
    r"(affirmed|reversed|vacated|dismissed)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_AGREES_WITH_PRECEDING_OPINION_RE = re.compile(
    r"\b(?:opinion|views?)\s+(?:just\s+handed\s+down|immediately\s+"
    r"preceding)\b[^.]{0,100}\bI\s+concur\b",
    re.IGNORECASE,
)


def _majority_disposition_before(blocks: list, first_sep: int) -> str:
    """The lead writing's short disposition immediately before a separate
    opinion, such as Scholar's standalone ``Affirmed.`` block."""
    for b in reversed(blocks[max(0, first_sep - 10):first_sep]):
        t = re.sub(r"^(?:\*\d+[A-Za-z]{0,2}\s+)+", "",
                   _content_text(b)).strip()
        m = _STANDALONE_DISPOSITION_RE.fullmatch(t)
        if m:
            return m.group(1).lower()
    return ""


def _neutral_sep_direct_kind(
    blocks: list, start: int, end: int, majority_disposition: str,
) -> str:
    """Role proved within one role-less separate-opinion section."""
    if majority_disposition:
        stance = ""
        for b in blocks[start + 1:end]:
            m = _FIRST_PERSON_DISPOSITION_RE.search(_content_text(b))
            if m:
                stance = m.group(1).lower()
        if stance:
            return ("concurrence" if stance == majority_disposition
                    else "dissent")

    # Opening role language remains useful when no contrary disposition is
    # stated.  Keep its existing short look-ahead and boundary safeguards.
    kind, evidenced = _peek_sep_kind_evidence(blocks, start)
    if evidenced:
        return kind

    # A long old-style opinion may reserve its only explicit statement of
    # position for the conclusion.  Read the tail as well as the opening:
    # Osborn's Johnson opinion runs more than thirty paragraphs under the
    # neutral heading "Mr. Justice JOHNSON." and only then says "I feel
    # compelled to dissent from the Court."  These first-person forms prove
    # the role; merely discussing another judge's dissent does not.
    tail = " ".join(
        _content_text(b) for b in blocks[max(start + 1, end - 10):end]
    )
    if re.search(
        r"\bI\s+(?:(?:respectfully|therefore|accordingly|also|must)\s+)*"
        r"(?:(?:feel\s+compelled|am\s+(?:compelled|constrained))\s+to\s+)?"
        r"dissent\b|\bI\s+(?:cannot|can\s+not|do\s+not)\s+concur\b",
        tail, re.IGNORECASE,
    ):
        return "dissent"
    if re.search(
        r"\bI\s+(?:(?:respectfully|therefore|accordingly|also|must)\s+)*"
        r"(?:(?:feel\s+compelled|am\s+(?:compelled|constrained))\s+to\s+)?"
        r"concur\b",
        tail, re.IGNORECASE,
    ):
        return "concurrence"
    return ""


def _resolve_neutral_sep_boundaries(
    blocks: list, boundaries: list[tuple[int, str, str]],
) -> list[tuple[int, str, str]]:
    """Resolve temporary ``separate`` boundaries without guessing too soon.

    A section's express disposition controls.  A later writing that says it
    concurs with the immediately preceding opinion transfers its resolved role
    backward (the Sutherland/McReynolds sequence in Steward Machine).  Truly
    ambiguous historical writings remain ``separate``: callers can identify
    the writing without falsely claiming that it concurs or dissents.
    """
    if not any(kind == "separate" for _i, kind, _label in boundaries):
        return boundaries
    resolved = [list(bd) for bd in boundaries]
    lead_disposition = _majority_disposition_before(blocks, boundaries[0][0])

    for k, (start, kind, _label) in enumerate(boundaries):
        if kind != "separate" or _is_statement_label(
                _content_text(blocks[start])):
            continue
        end = boundaries[k + 1][0] if k + 1 < len(boundaries) else len(blocks)
        direct = _neutral_sep_direct_kind(
            blocks, start, end, lead_disposition)
        if direct:
            resolved[k][1] = direct

    # Work backward so an already-resolved later writing can establish the
    # role of the separate opinion with which it expressly agrees.
    for k in range(len(resolved) - 2, -1, -1):
        if (resolved[k][1] != "separate" or resolved[k + 1][1] == "separate"
                or _is_statement_label(
                    _content_text(blocks[int(resolved[k][0])]))):
            continue
        next_start = int(resolved[k + 1][0])
        next_end = (int(resolved[k + 2][0])
                    if k + 2 < len(resolved) else len(blocks))
        opening = " ".join(
            _content_text(b) for b in blocks[next_start + 1:min(next_end, next_start + 4)]
        )
        if _AGREES_WITH_PRECEDING_OPINION_RE.search(opening):
            resolved[k][1] = resolved[k + 1][1]

    return [(int(i), str(kind), str(label)) for i, kind, label in resolved]

# The byline shared with the body of _SEP_HEADER_RE — a justice/judge name
# followed (within a clause) by "concurring"/"dissenting".
_SEP_BYLINE = (
    r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:" + _JUSTICE_NAMED + r"|"
    r"[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3}\s*,\s*"
    r"(?:C\.\s*J\.|JJ?\.|(?:Chief\s+|Senior\s+|Presiding\s+)?"
    r"(?:Circuit\s+|District\s+|Bankruptcy\s+)?(?:Judge|Justice)))"
    r".{0,200}?\b(?:concurring|dissenting)\b[^.:]*[.:]"
)
# Scholar sometimes tucks a separate opinion's byline onto the end of the
# disposition blockquote instead of giving it its own paragraph, e.g.
#   "Affirmed.  Justice Thomas, concurring."
#   "AFFIRMED DAVIS, Senior Circuit Judge, concurring:"   [no period at all]
# Anchored to a standalone disposition sentence and requiring the byline to
# end the block, so it never fires on a mid-sentence parenthetical such as
# "(Kennedy, J., dissenting)".  Group 1 is the byline to split onto its own
# block/line.
_INLINE_SEP_HEADER_RE = re.compile(
    r"(?:^|\.\s+)"                                  # disposition starts block/sentence
    r"(?:(?:it\s+is\s+)?so\s+ordered"
    r"|(?:the\s+(?:judgments?|orders?)\s+(?:is|are)\s+)?"
    r"(?:affirmed|reversed|vacated|remanded|dismissed|modified|reinstated)"
    r"[^.]{0,60}?)\.?\s+"                           # ...a short disposition sentence
    r"(" + _SEP_BYLINE + r")\s*$",                  # ...then the inlined byline
    re.IGNORECASE | re.DOTALL,
)


def _split_block_at(block: Block, offset: int) -> tuple[Block, Block]:
    """Split *block* into two at character *offset* in its concatenated
    text, dividing the span that straddles the cut and preserving each
    span's formatting."""
    head: list[Span] = []
    tail: list[Span] = []
    pos = 0
    for s in block.spans:
        end = pos + len(s.text)
        if end <= offset:
            head.append(s)
        elif pos >= offset:
            tail.append(s)
        else:
            cut = offset - pos
            head.append(replace(s, text=s.text[:cut]))
            tail.append(replace(s, text=s.text[cut:]))
        pos = end
    return Block(block.kind, head), Block(block.kind, tail)


def _split_inline_sep_headers(blocks: list[Block]) -> list[Block]:
    """Give a separate-opinion byline its own block when Scholar appended it
    to the disposition block (e.g. "Affirmed.  Justice Thomas, concurring.")
    so segmentation — and the rendered opinion — start it on a new line.

    The split runs even when the glued whole happens to satisfy
    ``_SEP_HEADER_RE`` ("AFFIRMED. DIAZ, Chief Judge, concurring:" does,
    because the pattern's name run tolerates embedded periods) — otherwise
    the disposition sentence would open the separate opinion and pollute
    its label and writer parenthetical.

    A byline the writing's first sentence runs on from ("KETHLEDGE, Circuit
    Judge, concurring. I join…") is split from it the same way.  One closed
    by a colon is left whole where the other byline patterns read it
    already, unless it heads a statement."""
    out: list[Block] = []
    for b in blocks:
        r = (_RUNON_BYLINE_RE.match(b.text()) if b.kind == "para" else None)
        if (r and (r.group("end") == "."
                   or not re.match(r"concurring|dissenting", r.group("role"),
                                   re.IGNORECASE))
                and not _NOT_SEP_RE.search(r.group("byline"))):
            head, tail = _split_block_at(b, r.end("byline"))
            while tail.spans and not tail.spans[0].text.strip():
                tail.spans.pop(0)
            if tail.spans:
                tail.spans[0] = replace(tail.spans[0],
                                        text=tail.spans[0].text.lstrip())
                out.append(head)
                out.append(tail)
                continue
        m = _INLINE_SEP_HEADER_RE.search(b.text())
        if (
            m
            and m.start(1) > 0                      # a disposition really precedes
            and not _NOT_SEP_RE.search(m.group(1))  # not a syllabus disposition
        ):
            head, tail = _split_block_at(b, m.start(1))
            if head.text().strip():
                out.append(head)
                tail.kind = "para"
                out.append(tail)
                continue
        out += _split_state_byline(b)
    return out


# What a paragraph can open with before its byline: a page mark, or the number
# a public-domain opinion gives the paragraph ("¶ 44.", "{¶ 24}", "[¶50.]").
_BEFORE_BYLINE_RE = re.compile(
    r"\s*(?:\*\d+[A-Za-z]?\s*|[\[{]?¶\s*\d+\.?\s*[\]}]?\s*)*")


def _announces(byline: str) -> bool:
    """Whether *byline* is a line of the front matter's that says who filed or
    delivered what, not one that hands over to the writing itself."""
    return bool(_NOT_SEP_RE.search(byline) and not re.search(
        r"\bdelivered\s+the\s+following\b", byline, re.IGNORECASE))


def _split_state_byline(b: Block) -> list[Block]:
    """*b* as it is, or its byline and the words that run on from it, for the
    bylines state courts print (see separate_bylines)."""
    text = b.text()
    if b.kind == "blockquote" or len(text) < 60:
        return [b]
    at = _BEFORE_BYLINE_RE.match(text).end()
    opening = text[at:at + 1200].replace("\n", " ")
    found = (separate_bylines.role_byline(opening)
             or separate_bylines.vote_heading(opening)
             or separate_bylines.name_then_role(opening))
    if found is None or _announces(found.text) or (
            found.text.endswith(":") and _INLINE_ROLE_OPEN_RE.match(text[:300])):
        return [b]      # …or read where it stands (segment_blocks)
    rest = text[at + found.end:].strip()
    # What is said of the judge is not the judge's writing: "JUSTICE WHITE,
    # dissenting in No. 153. He would hold the Act valid …"; nor is another
    # judge's vote.
    if (len(rest) < 40 or not re.match(r"[“\"‘'(\[{*¶]*[A-Z\d]", rest)
            or re.match(r"(?:He|She|They|His|Her|Their)\b", rest)
            or separate_bylines.role_byline(rest[:400])):
        return [b]
    head, tail = _split_block_at(b, at + found.end)
    if tail.spans:
        tail.spans[0] = replace(tail.spans[0],
                                text=tail.spans[0].text.lstrip())
        tail.spans = [x for x in tail.spans if x.text]
    return [head, tail]

# The majority opinion starts at an attribution block such as
# "MR. JUSTICE BLACKMUN delivered the opinion of the Court." or "PER CURIAM."
_MAJ_PHRASE_RE = re.compile(
    r"delivered the opinion|announced the judgment|^\s*PER\s+CURIAM\b",
    re.IGNORECASE,
)
_MAJ_ATTRIB_RE = re.compile(
    r"^\s*(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
    r"(?:(?:CHIEF\s+)?JUSTICE\s+\S+|"
    r"[A-Z][\w.'’-]+(?:\s+[A-Z][\w.'’-]+){0,3},\s*(?:C\.\s*)?J\.|PER\s+CURIAM)",
    re.IGNORECASE,
)
# Lower-court style author line standing alone: "KOZINSKI, Circuit Judge:"
_AUTHOR_LINE_RE = re.compile(
    r"^\s*[A-Z][\w.'’ -]{0,50},\s*(?:(?:Chief|Senior|Presiding)\s+)?"
    r"(?:(?:Circuit|District|Bankruptcy)\s+)?"
    r"(?:Judge|Justice|C\.?\s?J\.|Ch\.?\s?J\.|J\.)"
    r"\s*[.:;—-]?\s*$"
)
# Authorship can share the first numbered paragraph instead of occupying a
# standalone line (Wisconsin slip opinions commonly use this form).  The name
# is in capitals: "In his statement respecting the denial of rehearing en
# banc, Judge Bush finds…" (the concurrence in 164 F.4th 529) names nobody.
_INLINE_AUTHOR_OPEN_RE = re.compile(
    r"^\s*(?-i:[A-Z](?:c|ac|e|a|i|o)?[A-Z.'’ -]{1,60}),\s*"
    r"(?:C\.?\s*J\.?|J\.|"
    r"(?:Chief\s+)?(?:Circuit\s+)?Judge)\s+(?=\S)",
    re.IGNORECASE,
)
_INLINE_ROLE_OPEN_RE = re.compile(
    r"^\s*[A-Z][A-Z.'’ -]{1,60},\s*(?:C\.?\s*J\.?|J\.|"
    r"(?:Chief\s+)?(?:Circuit\s+)?Judge)\s*"
    r"(?:\((?:concurring|dissenting)[^)]*\)|,\s*(?:concurring|dissenting)[^:]*:)\.?",
    re.IGNORECASE,
)
# PDF-to-text extraction sometimes glues a filing banner to the dissent byline:
# ``6 FILED ... CLERK R. NELSON, Circuit Judge, dissenting:``.  The banner
# is set in capitals; the D.C. Circuit's list of the writings ("Dissenting
# opinion filed by Circuit Judge Kavanaugh, with whom …") is no banner, and
# read as one it split PHH Corp. v. CFPB, 881 F.3d 75, into two phantom
# opinions.
_FILED_BANNER_WORD_RE = re.compile(r"\b(?:FILED|CLERK)\b")
_FILED_BANNER_ROLE_RE = re.compile(
    r"(?-i:\bFILED\b|\bCLERK\b).{0,400}?"
    r"(?P<label>[A-Z](?:\.\s*)?[A-Z][A-Z.'’ -]{0,45},\s*"
    r"(?:(?:Chief|Senior)\s+)?(?:Circuit\s+)?Judge,.{0,160}?"
    r"(?P<role>concurring|dissenting)[^:]{0,100}:)",
    re.IGNORECASE | re.DOTALL,
)
_PUBLIC_ROLE_BYLINE_RE = re.compile(
    r"(?:^|¶\s*\d{1,5}\s+)"
    r"(?P<label>[A-Z][A-Z.'’ -]{1,60},\s*(?:C\.?\s*J\.?|J\.)\s*"
    r"\((?P<role>concurring|dissenting)[^)]*\)\.?)",
    re.IGNORECASE,
)
# Case-sensitive on the name run: with IGNORECASE the caps-name prefix
# would match ordinary prose ("The judgment of the district court is
# Affirmed. WALD, Circuit Judge, concurring:" from the block before the
# byline), stacking phantom boundaries on the disposition sentences.
_JOINED_ROLE_BYLINE_RE = re.compile(
    r"^(?P<label>[A-Z](?:\.\s*)?[A-Z][A-Z.'’ -]{0,55},\s*"
    r"(?:(?:Chief|Senior)\s+)?(?:Circuit\s+)?Judge,.{0,240}?"
    r"(?P<role>(?i:concurring|dissenting))[^:]{0,80}:)",
)

# A disposition fragment Scholar sometimes glues ahead of a circuit
# separate-opinion byline ("AFFIRMED DAVIS, Senior Circuit Judge,
# concurring:").  Stripped from boundary labels; when everything a block
# contributes to a joined-window match is disposition text, the boundary
# belongs to the later block that actually holds the byline.
_GLUED_DISPOSITION_RE = re.compile(
    r"^(?:(?:it\s+is\s+)?so\s+ordered[.;:]?|"
    r"(?:the\s+)?(?:judgments?|orders?)(?:\s+of\s+[^.;:]{0,60}?)?\s+(?:is|are)|"
    r"(?:affirmed|reversed|vacated|remanded|dismissed|modified|reinstated)"
    r"[.;,:]?|and|in\s+part[.;,:]?|with\s+instructions[.;,:]?)\s+",
    re.IGNORECASE,
)


def _strip_glued_disposition(text: str) -> str:
    out = text
    while True:
        m = _GLUED_DISPOSITION_RE.match(out)
        if not m:
            break
        out = out[m.end():]
    return out if out and out != text and out[0].isupper() else text
# Caption front matter that belongs in the header even though it isn't
# centered: how the case arrived and counsel listings (in their several
# house styles: "argued the cause" (SCOTUS), "on brief" (4th Cir.),
# "…, Attorney, …, for Plaintiff-Appellant" (7th Cir.)).
_FRONT_MATTER_RE = re.compile(
    r"^(?:APPEALS?\s+FROM|CERTIORARI\s+TO|ON\s+WRITS?\s+OF|ON\s+PETITION|"
    r"ON\s+APPLICATION|ON\s+APPEAL|IN\s+RE\b|No\.\s*\d|Nos\.\s*\d|Syllabus\b|"
    r"Argued\b|Reargued\b|Decided\b|Submitted\b|Filed\b|Released\b|"
    r"Petition\s+for\b)"
    r"|\bre?argued\s+the\s+cause|\bon\s+the\s+briefs?\b|\bbriefs?\s+(?:of|for|was|were)\b"
    r"|,\s*Attorneys?\s*(?:,|at\b)|\bfor\s+(?:the\s+)?(?:appell(?:ant|ee)s?|"
    r"petitioners?|respondents?|plaintiffs?(?:-appell\w+)?|defendants?(?:-appell\w+)?)\b"
    r"|\bamic(?:us|i)\s+curiae\b|\battorneys?\s+general\b|\bof\s+counsel\b",
    re.IGNORECASE,
)
# The judges line ("Before SYKES, Chief Judge, and …").  In opinions with
# no authorship attribution — e.g. orders denying rehearing en banc — it
# opens the body rather than closing the header.
_PANEL_LINE_RE = re.compile(r"^Before\b", re.IGNORECASE)


# Footnote-body blocks start with the same marker the in-text superscript
# shows: "[54] …", "[*] …", or occasionally a bare "* …".
_FN_MARK_RE = re.compile(r"^(?:\[([^\]\s]{1,6})\]|(\*{1,3}|†|‡))(?=\s|$)")
# In-text reference: a superscript span whose whole text is the marker.
_FN_REF_RE = re.compile(r"^\[?([^\[\]\s]{1,6})\]?$")


# West/Scholar text sometimes prints a spurious comma between the title and
# the name in a byline — "Justice, BREYER, concurring in part…", "Chief
# Justice, ROBERTS, with whom Justice, SCALIA … join, dissenting." (Alleyne,
# Armstrong v. Exceptional Child, Hollingsworth).  Normalized in the
# classification view only; the rendered text stays as the source prints it.
_TITLE_COMMA_RE = re.compile(r"\b(JUSTICE)\s*,\s+(?=[A-Z])", re.IGNORECASE)


def fix_title_comma(text: str) -> str:
    """Drop the stray comma Scholar inserts after "Justice" in bylines."""
    return _TITLE_COMMA_RE.sub(r"\1 ", text)


def _content_text(b: Block) -> str:
    """Block text without page markers, whitespace-normalized — page
    markers can open a block ("*116 MR. JUSTICE BLACKMUN delivered…") and
    would defeat the start-anchored classification patterns."""
    text = fix_title_comma(_visible_block_text(b))
    # A page mark left in the text runs into the word after it: "*646PICARD,
    # District Judge (concurring)."
    text = re.sub(r"^(?:\*\d{1,4}\s*)+(?=[A-Z])", "", text)
    # Public-domain opinions prefix the authorship line with the first
    # paragraph number (``¶1 ANN WALSH BRADLEY, J.``).  Keep the marker in the
    # rendered block, but remove it from the classification view.
    return re.sub(r"^(?:¶\s*|\[\s*¶\s*)(\d{1,5})\s*\]?\s*", "", text)


def _notes_called(blocks: list[Block], start: int) -> bool:
    """Whether the text before ``blocks[start]`` calls for any of the notes a
    run of them from there would be.  West's headnote numbers open paragraphs
    as a note's mark does — "[1] The first question …", "[2] …" down a South
    Dakota opinion of 1921 — and nothing refers to them: read as notes, they
    took the rest of the opinion and its dissent with them."""
    if any(separate_bylines.role_byline(_content_text(b)[:400])
           for b in blocks[start:]):
        return False    # the notes come after the last of the opinions
    marks = []
    for b in blocks[start:]:
        m = _FN_MARK_RE.match(_content_text(b))
        if m:
            if not m.group(1) or not m.group(1).rstrip(",").isdigit():
                return True     # an asterisk or a dagger is no headnote's
            marks.append(m.group(1))
            if len(marks) == 4:
                break
    if any(s.sup and s.text.strip(" []") in marks
           for b in blocks[:start] for s in b.spans):
        return True
    return any(re.search(rf"\S\s?\[{re.escape(k)}\]", _content_text(b))
               for k in marks for b in blocks[:start])


def _split_footnote_run(blocks: list[Block]) -> tuple[list[Block], list[Block]]:
    """
    Split off the trailing footnote section Scholar appends after the last
    opinion.  Returns (content_blocks, footnote_blocks).

    Preferred: the first block opening with a footnote-body anchor
    (name="[N]") starts the section.  Fallback for pages without those
    anchors: the earliest marker-led block from which marker-led blocks
    dominate through to the end.
    """
    for i, b in enumerate(blocks):
        if i and b.spans and b.spans[0].fndef:
            return blocks[:i], blocks[i:]
    starts = [
        i for i, b in enumerate(blocks) if _FN_MARK_RE.match(_content_text(b))
    ]
    for s in starts:
        if s == 0:
            continue  # a document can't be all footnotes
        if not _notes_called(blocks, s):
            continue
        run = blocks[s:]
        marked = sum(1 for b in run if _FN_MARK_RE.match(_content_text(b)))
        if marked >= max(1, len(run) // 2):
            return blocks[:s], run
    return blocks, []


def _assign_footnotes(parts: list[OpinionPart], run: list[Block]) -> None:
    """
    Attach each footnote body to the part containing its in-text reference.

    Preferred: Scholar's footnote anchors carry a globally unique id
    (reference name="r[N]" ↔ body name="[N]"), so each body joins its part
    exactly.  Fallback for pages without those anchors: each opinion
    restarts numbering at [1], so bodies are matched to references by
    document order — a pointer walks the reference list and each body
    binds to the next not-yet-consumed reference bearing its marker.
    """
    if not parts:
        return
    ref_part: dict[str, int] = {}  # footnote anchor id → part index
    for pi, part in enumerate(parts):
        for b in part.blocks:
            for s in b.spans:
                if s.fnref and s.fnref not in ref_part:
                    ref_part[s.fnref] = pi
    if ref_part and any(b.spans and b.spans[0].fndef for b in run):
        target = len(parts) - 1
        for b in run:
            if b.spans and b.spans[0].fndef:
                target = ref_part.get(b.spans[0].fndef, len(parts) - 1)
            parts[target].footnotes.append(b)
        return

    refs: list[tuple[str, int]] = []  # (marker, part index), in document order
    for pi, part in enumerate(parts):
        for b in part.blocks:
            for s in b.spans:
                if s.sup:
                    m = _FN_REF_RE.match(s.text.strip())
                    if m:
                        refs.append((m.group(1), pi))

    bodies: list[tuple[str, list[Block]]] = []
    for b in run:
        m = _FN_MARK_RE.match(_content_text(b))
        if m:
            bodies.append((m.group(1) or m.group(2), [b]))
        elif bodies:
            bodies[-1][1].append(b)  # continuation paragraph of the previous note
        else:
            parts[-1].footnotes.append(b)

    ptr = 0
    for marker, blks in bodies:
        target = len(parts) - 1
        j = next((k for k in range(ptr, len(refs)) if refs[k][0] == marker), None)
        if j is None:
            j = next((k for k in range(len(refs)) if refs[k][0] == marker), None)
        if j is not None:
            target = refs[j][1]
            ptr = j + 1
        parts[target].footnotes.extend(blks)


def _state_byline(blocks: list, i: int, t: str
                  ) -> "Optional[tuple[int, str, str, bool]]":
    """The separate opinion a state court's byline at ``blocks[i]`` opens (see
    separate_bylines), as (index, kind, label, whether it is less than a
    byline that gives its role).  Such a byline comes only after some of the
    opinion it parts from, and before some words of its own."""
    if len(t) > 700:
        return None
    before = 0
    for b in blocks[:i]:
        before += len(_content_text(b))
        if before >= 150:
            break
    else:
        return None
    below = next((x for x in map(_content_text, blocks[i + 1:i + 3]) if x),
                 "")
    if not below or separate_bylines.role_byline(below[:400]):
        return None

    def labelled(text: str) -> str:
        return text if len(text) <= 90 else text[:87] + "…"

    # The title over the writer's name: "Dissenting Opinion by" / "Mr.
    # Justice Linn:".
    if len(t) <= 60 and len(below) <= 90:
        both = f"{t} {below}"
        by = separate_bylines.titled_by(both)
        if by and by[2] >= len(both):
            found = separate_bylines.role_byline(both)
            return i, found.kind, labelled(found.text), False
    found = separate_bylines.role_byline(t)
    if found is not None:
        if found.end < len(t) or _announces(t) or (
                _JUDGES_VOTE_RE.match(t) and not _writing_follows(blocks, i)):
            return None
        return i, found.kind, labelled(found.text), False
    found = separate_bylines.split_byline(t, below[:400])
    if found is not None:
        return i, found.kind, labelled(found.text), False
    found = separate_bylines.vote_heading(t)
    if found is not None and found.end >= len(t) and len(below) >= 40:
        return i, found.kind, labelled(found.text), True
    if separate_bylines.named_alone(t):
        kind = separate_bylines.own_role(below)
        if kind:
            return i, kind, labelled(t), True
    return None


def _writer_key(label: str) -> str:
    """The surname a byline opens with, to know one judge's by."""
    m = re.match(r"\W*(?:(?:Mr|Mrs|Ms)\.\s+)?(?:(?:Chief\s+)?(?:Justice|Judge)"
                 r"\s+)?([^,(]+)", label, re.IGNORECASE)
    words = re.findall(r"[^\W\d_][\w'’-]+", m.group(1)) if m else []
    return words[-1].lower() if words else ""


def _each_once(blocks: list, boundaries: list) -> list:
    """*boundaries* without the notes of a vote whose writing comes later:
    "COLLEEN MARY O'TOOLE, J., dissents with a Dissenting Opinion." closes an
    Ohio opinion, and her dissent opens on a line of its own."""
    kept = []
    for k, (idx, kind, label) in enumerate(boundaries):
        after = boundaries[k + 1:]
        end = after[0][0] if after else len(blocks)
        key = _writer_key(label)
        if (key and any(_writer_key(bd[2]) == key for bd in after)
                and re.search(r"\b(?:dissents?|concurs?)\b", label,
                              re.IGNORECASE)
                and not re.search(r"\b(?:dissenting|concurring)\b[.:)]*$",
                                  label.replace("Dissenting Opinion", ""),
                                  re.IGNORECASE)
                and sum(len(_content_text(b))
                        for b in blocks[idx + 1:end]) < 200):
            continue
        kept.append((idx, kind, label))
    return kept


def segment_blocks(blocks: list[Block]) -> list[OpinionPart]:
    """
    Split parsed opinion blocks into parts: header (caption/syllabus),
    majority opinion, and each concurrence/dissent.  The trailing footnote
    section is split off and each footnote is attached to the part that
    references it (``OpinionPart.footnotes``).
    """
    if not blocks:
        return []
    blocks, fn_run = _split_footnote_run(blocks)
    if not blocks:
        return []
    blocks = _split_inline_sep_headers(blocks)
    seriatim = any(
        re.search(r"\b(?:seriatim|feriatim)\b", _content_text(b), re.IGNORECASE)
        for b in blocks[:6]
    )
    boundaries: list[tuple[int, str, str]] = []  # (block index, kind, label)
    # (index, kind, label, role language found).  The final flag lets us prune
    # short runs of vote signatures without discarding substantial old-style
    # opinions whose bylines omit "concurring" or "dissenting."
    bare_headers: list[tuple[int, str, str, bool]] = []
    # Votes set as the heading of the voter's own opinion (_VOTE_LINE_RE).
    vote_headers: list[tuple[int, str, str, bool]] = []
    # Writings headed by their title alone (_TITLED_WRITING_RE).
    titled: list[int] = []
    maj_phrase_all: list[int] = []
    maj_author_idx: Optional[int] = None
    below_byline = -1
    for i, b in enumerate(blocks):
        t = _content_text(b)
        if not t:
            continue
        if i == below_byline:
            continue
        if len(t) <= 80 and _TITLED_WRITING_RE.match(t):
            titled.append(i)
            continue
        if separate_bylines.only_joins(t):
            # "Justice WHICHARD joins in this dissenting opinion."
            continue
        joined_text = " ".join(
            _content_text(nb) for nb in blocks[i:i + 3]
            if _content_text(nb)
        )
        filed_role = (_FILED_BANNER_ROLE_RE.search(joined_text[:4000])
                      if _FILED_BANNER_WORD_RE.search(t) else None)
        public_role = _PUBLIC_ROLE_BYLINE_RE.search(t[:4000])
        inline_role = _INLINE_ROLE_OPEN_RE.match(t[:300])
        joined_role = _JOINED_ROLE_BYLINE_RE.match(joined_text[:700])
        if joined_role and not (filed_role or public_role or inline_role):
            lbl = joined_role.group("label")
            if len(lbl) - len(_strip_glued_disposition(lbl)) >= len(t):
                # Everything this block contributes to the joined window is
                # disposition text ("AFFIRMED"); the byline opens a later
                # block, which will claim the boundary itself.
                joined_role = None
        # So, too, where the judge's name the window found — the byline's
        # "BRESS," — lies past this block: the filing stamp set above a
        # Ninth Circuit dissent ("Whitfield v. Mullin, 25-5220  MOLLY C.
        # DWYER, CLERK" / "U.S. COURT OF APPEALS") is no writing's start.
        for found in ("filed", "joined"):
            m_found = filed_role if found == "filed" else joined_role
            if (m_found is not None and joined_text.find(
                    ",", m_found.start("label")) >= len(t)):
                if found == "filed":
                    filed_role = None
                else:
                    joined_role = None
        if filed_role or public_role or inline_role or joined_role:
            role_text = (filed_role.group("role") if filed_role else
                         public_role.group("role") if public_role else
                         joined_role.group("role") if joined_role else
                         inline_role.group(0))
            kind = ("dissent" if re.search(r"dissent", role_text, re.IGNORECASE)
                    else "concurrence")
            label = (filed_role.group("label") if filed_role else
                     public_role.group("label") if public_role else
                     joined_role.group("label") if joined_role else
                     inline_role.group(0)).strip()
            if filed_role:
                label = re.sub(
                    r"^(?:(?:U\.S\.|COURT|OF|APPEALS|CLERK)\s+)+",
                    "", label, flags=re.IGNORECASE,
                )
            label = _strip_glued_disposition(label)
            boundaries.append((i, kind, label[:90]))
            continue
        if (boundaries and i - boundaries[-1][0] <= 2
                and "joined" in boundaries[-1][2].lower()
                and re.search(r"\bJudges?,\s*(?:concurring|dissenting)\b",
                              t, re.IGNORECASE)):
            # Continuation of a wrapped joined-byline already captured from
            # the filing-banner block, not another opinion.
            continue
        if (len(t) <= 400 and _STATEMENT_HEADER_RE.match(t)
                and not _NOT_SEP_RE.search(t)):
            # A statement respecting an order is a writing of its own that
            # neither concurs nor dissents: it stays "separate".
            boundaries.append((i, "separate", t if len(t) <= 90
                               else t[:87] + "…"))
            continue
        if (len(t) <= 300 and _SEP_HEADER_RE.match(t) and not _NOT_SEP_RE.search(t)
                # "*267 BREYER, J., dissenting" opening on a page marker and
                # ending with no punctuation is a reporter running head swept
                # into the text at a page break, not a byline (Intel v. AMD's
                # majority tail became a phantom dissent).  Real bylines end
                # with "." or ":".
                and not (b.spans and b.spans[0].pagenum
                         and not re.search(r"[.:]$", t.rstrip()))):
            if _JUDGES_VOTE_RE.match(t) and not _writing_follows(blocks, i):
                # "SHRIVER and CROWNOVER, JJ., concurring." closing the
                # opinion (Mefford v. City of Dupontonia, 354 S.W.2d 823):
                # the judges' votes, no writing of their own.
                continue
            kind = "dissent" if re.search(r"dissent", t, re.IGNORECASE) else "concurrence"
            label = t if len(t) <= 90 else t[:87] + "…"
            boundaries.append((i, kind, label))
            continue
        state = _state_byline(blocks, i, t)
        if state is not None:
            (vote_headers if state[3] else boundaries).append(
                state if state[3] else state[:3])
            if separate_bylines.role_byline(t) is None and not state[3]:
                below_byline = i + 1    # the name under the title: read
            continue
        if len(t) <= 200 and _SEP_DELIVERED_RE.match(t):
            m = re.search(r"\b(dissenting|concurring)\b", t, re.IGNORECASE)
            kind = ("dissent" if m and m.group(1).lower() == "dissenting"
                    else "concurrence" if m else _peek_sep_kind(blocks, i))
            boundaries.append((i, kind, t if len(t) <= 90 else t[:87] + "…"))
            continue
        if len(t) <= 160 and _SEP_OF_RE.match(t):
            # The heading proves a boundary but not a vote.  Delay the role
            # decision until neighboring sections and the lead disposition
            # are available.
            boundaries.append((i, "separate", t))
            continue
        if len(t) <= 60 and (
            _BARE_SEP_HEADER_RE.match(t) or _OCR_JUSTICE_BYLINE_RE.match(t)
        ):
            if (maj_author_idx is None and not boundaries and not bare_headers
                    and (_AUTHOR_LINE_RE.match(t)
                         or _OCR_JUSTICE_BYLINE_RE.match(t))):
                # The first bare state-court byline before any separate
                # opinion opens the majority ("GIBSON, C.J." in Escola),
                # not a separate opinion.
                maj_author_idx = i
            elif not any(_SIGNED_CONCURRENCE_RE.match(_content_text(nb))
                         for nb in blocks[i + 1:i + 3]):
                kind, evidenced = _peek_sep_kind_evidence(
                    blocks, i, default="majority" if seriatim else "concurrence"
                )
                if not evidenced and not seriatim:
                    kind = "separate"
                bare_headers.append((i, kind, t, evidenced))
            continue
        if (len(t) <= 160 and _VOTE_LINE_RE.match(t)
                and _opens_own_writing(blocks, i)):
            # A vote set as the heading of the voter's own opinion.  Like
            # the other bylines without a role phrase, it counts only once
            # the majority has begun.
            kind = ("dissent" if re.search(r"dissent", t, re.IGNORECASE)
                    else "concurrence")
            vote_headers.append((i, kind, t if len(t) <= 90 else t[:87] + "…",
                                 True))
            continue
        if len(t) <= 260 and _JOINED_SEP_HEADER_RE.match(t):
            label = t if len(t) <= 90 else t[:87] + "…"
            kind, _evidenced = _peek_sep_kind_evidence(blocks, i)
            # A complete "with whom ... joins" byline is itself strong
            # boundary evidence even when the next sentence omits the role.
            bare_headers.append((i, kind, label, True))
            continue
        if _MAJ_PHRASE_RE.search(t[:160]) and _MAJ_ATTRIB_RE.match(t):
            # Candidates are collected over the whole document: an attribution
            # *after* the first "separate-opinion" line reveals that line to be
            # a front-matter announcement (see below).
            maj_phrase_all.append(i)
        elif (maj_author_idx is None and not boundaries
              and ((_AUTHOR_LINE_RE.match(t) and len(t) <= 120)
                   or _INLINE_AUTHOR_OPEN_RE.match(t[:180]))):
            maj_author_idx = i
    first_sep = boundaries[0][0] if boundaries else len(blocks)
    phrase_before = [i for i in maj_phrase_all if i < first_sep]
    if maj_author_idx is not None:
        # The Sixth Circuit's line-up — "SUTTON, J., delivered the opinion
        # of the court in which SILER, J., joined …" — heads its opinions,
        # but Scholar can set it at the opinion's end, after the author's own
        # line ("SUTTON, Circuit Judge.") has opened it (In re 2016 Primary
        # Election, 836 F.3d 584): the whole majority then read as header.
        # A line-up naming the judge whose line came first opens nothing.
        author = re.split(r"[,\s]", _content_text(blocks[maj_author_idx])
                          .strip())[0]
        maj_phrase_all = [
            i for i in maj_phrase_all
            if not (i > maj_author_idx and len(author) > 1
                    and re.match(re.escape(author) + r",\s*(?:C\.\s*)?J\.,?\s+"
                                 r"delivered\b", _content_text(blocks[i]),
                                 re.IGNORECASE))]
        phrase_before = [i for i in phrase_before if i in maj_phrase_all]
    maj_phrase_idx: Optional[int] = None
    if phrase_before:
        # Keep the LAST candidate: the syllabus disposition line ("BLACKMUN,
        # J., delivered…") precedes the true opinion start ("MR. JUSTICE
        # BLACKMUN delivered…").
        maj_phrase_idx = phrase_before[-1]
    elif maj_phrase_all:
        # The majority attribution ("PER CURIAM:", "…delivered the opinion")
        # comes only *after* the first separate-opinion line — but a separate
        # opinion can never begin before the majority does.  Those early lines
        # are front-matter announcements of the separate opinions ("TAMM,
        # Circuit Judge, …, dissenting from the per curiam opinion" in Buckley
        # v. Valeo, 519 F.2d 821): part of the header, not boundaries.
        maj_phrase_idx = maj_phrase_all[0]
        boundaries = [bd for bd in boundaries if bd[0] > maj_phrase_idx]
    maj_idx = maj_phrase_idx if maj_phrase_idx is not None else maj_author_idx
    # Keyword-less attributions ("MR. JUSTICE HOLMES:", "Statement of JUSTICE
    # SOUTER.") open a separate opinion only once the majority — or an explicit
    # separate opinion — has begun; earlier ones would be the majority byline.
    anchor = maj_idx if maj_idx is not None else (
        boundaries[0][0] if boundaries else None)
    # A vote heading its voter's opinion needs the opinion it follows to
    # have begun, too — where nothing attributes that opinion, at its first
    # paragraph of any length ("LOBRANO, J., CONCURS IN THE RESULTS." after
    # an unsigned Louisiana opinion, 231 So. 3d 44).
    vote_anchor = anchor if anchor is not None else next(
        (k for k, b in enumerate(blocks)
         if b.kind == "para" and len(_content_text(b)) >= 300), None)
    if anchor is not None or vote_anchor is not None:
        candidates = sorted(
            [bd for bd in bare_headers
             if anchor is not None and bd[0] > anchor]
            + [bd for bd in vote_headers
               if vote_anchor is not None and bd[0] > vote_anchor])
        all_candidate_indexes = sorted(
            [bd[0] for bd in boundaries] + [bd[0] for bd in candidates]
        )
        for idx, kind, label, evidenced in candidates:
            next_idx = next(
                (j for j in all_candidate_indexes if j > idx), len(blocks)
            )
            # An unevidenced byline with at most one following block before
            # another byline (or the document end) is a vote/signature line,
            # not a separate opinion.  Longer historical writings remain.
            if not evidenced and next_idx - idx <= 2:
                continue
            boundaries.append((idx, kind, label))
        boundaries.sort(key=lambda bd: bd[0])
    boundaries = _each_once(blocks, boundaries)
    boundaries = _resolve_neutral_sep_boundaries(blocks, boundaries)
    boundaries = _titled_writings(blocks, boundaries, titled)
    # A writing starts at the ruled heading over it — the Sixth Circuit's
    # "CONCURRENCE" set between rules — not at its byline below.
    floor = maj_idx if maj_idx is not None else 0
    headed: list[tuple[int, str, str]] = []
    for idx, kind, label in boundaries:
        headed.append((_ruled_heading_start(blocks, idx, floor), kind, label))
        floor = idx
    boundaries = headed
    first_sep = boundaries[0][0] if boundaries else len(blocks)

    parts: list[OpinionPart] = []
    if maj_idx is not None and maj_idx < first_sep:
        maj_idx = _ruled_heading_start(blocks, maj_idx, 0)
        if maj_idx > 0:
            # SCOTUS-style pages (attribution phrase) carry a syllabus;
            # lower-court pages found via the author line don't.
            header_label = (
                "Header & Syllabus" if maj_phrase_idx is not None else "Header"
            )
            parts.append(OpinionPart(header_label, "header", list(blocks[:maj_idx])))
        parts.append(
            OpinionPart("Majority Opinion", "majority", list(blocks[maj_idx:first_sep]))
        )
    else:
        # No attribution found: the header is the leading centered caption
        # plus any front-matter paragraphs (how the case arrived, counsel
        # listings) that follow it.  The panel line starts the body.
        j = 0
        while j < first_sep:
            b = blocks[j]
            t = _content_text(b)
            if b.kind in ("center", "heading") or not t:
                j += 1
                continue
            if _PANEL_LINE_RE.match(t):
                break
            if len(t) <= 600 and _FRONT_MATTER_RE.search(t):
                j += 1
                continue
            break
        # An order no byline signs opens at its heading, "ORDER" (164 F.4th
        # 529, the Sixth Circuit's order denying rehearing en banc), with
        # the bench, counsel and line-up before it — so long as nothing
        # before it reads as the writing itself.
        lead_label = "Majority Opinion" if boundaries else "Opinion"
        order_idx = next(
            (k for k in range(j, min(first_sep, 40))
             if _ORDER_HEADING_RE.match(_content_text(blocks[k]))), None)
        if order_idx is not None and maj_idx is None and all(
                len(_content_text(b)) <= 700
                or _FRONT_MATTER_RE.search(_content_text(b))
                for b in blocks[j:order_idx]):
            j = _ruled_heading_start(blocks, order_idx, j - 1)
            lead_label = "Order"
        if 0 < j < first_sep:
            parts.append(OpinionPart("Header", "header", list(blocks[:j])))
        if first_sep > j:
            parts.append(
                OpinionPart(lead_label, "majority", list(blocks[j:first_sep]))
            )
    for k, (idx, kind, label) in enumerate(boundaries):
        end = boundaries[k + 1][0] if k + 1 < len(boundaries) else len(blocks)
        parts.append(OpinionPart(label, kind, list(blocks[idx:end])))
    parts = [p for p in parts if p.blocks]
    if fn_run:
        _assign_footnotes(parts, fn_run)
    return parts


def link_footnotes_by_marker(parts: list[OpinionPart]) -> None:
    """Give footnotes ref↔body links when an opinion uses the plain ``[N]``
    style — a ``<sup>[N]</sup>`` reference and a ``[N]``-led body paragraph —
    rather than Scholar's ``gsl_hash`` anchors.  CourtListener's combined
    opinion is in this style; without anchors ``parse_opinion_blocks`` can't set
    ``fnref``/``fndef``, so the viewer wouldn't make the markers clickable.

    In each part an in-text marker is paired with the body bearing the same
    number, both get a matching synthetic anchor id, and the body's leading
    ``[N]`` is split into its own marker span — so the viewer links them and
    shows hover tips exactly as for a Scholar page.  A no-op where the anchors
    already exist (the gsl_hash case)."""
    for pi, part in enumerate(parts):
        refs: dict[str, Span] = {}  # marker -> in-text reference span
        for b in part.blocks:
            for s in b.spans:
                if s.sup and not s.fnref and not s.fndef:
                    m = _FN_REF_RE.match(s.text.strip())
                    if m:
                        refs.setdefault(m.group(1), s)
        if not refs:
            continue
        out: list[Block] = []
        for fb in part.footnotes:
            idx = next(
                (i for i, s in enumerate(fb.spans)
                 if s.text.strip() and not s.pagenum and not s.fndef),
                None,
            )
            if idx is not None:
                head = fb.spans[idx]
                mm = _FN_MARK_RE.match(head.text)
                marker = (mm.group(1) or mm.group(2)) if mm else None
                if marker and marker in refs and not refs[marker].fndef:
                    fid = f"m{pi}_{marker}"
                    refs[marker].fnref = fid
                    cut = mm.end()
                    new_spans = [replace(head, text=head.text[:cut], fndef=fid)]
                    if head.text[cut:]:
                        new_spans.append(replace(head, text=head.text[cut:]))
                    fb = Block(
                        kind=fb.kind,
                        spans=fb.spans[:idx] + new_spans + fb.spans[idx + 1:],
                    )
            out.append(fb)
        part.footnotes = out


class GoogleScholarFetcher:
    """
    Fetch and cache US case law text from Google Scholar.

    Parameters
    ----------
    cache_path:
        Path to the SQLite cache file (created on first use).
    delay:
        Minimum seconds to wait between HTTP requests.
    db:
        Optional ``opinion_db.OpinionDB`` — the durable, searchable store.
    name_scorer:
        Optional ``(query, candidate_name) -> float`` in [0, 1] used to rank
        the local database's name candidates when Scholar is blocked (the
        offline fallback in :meth:`search_cases`).  Injected so the same
        name-matching used for CourtListener/Scholar results applies here
        without this module depending on the GUI.  ``name_min`` is the score a
        candidate must clear to be kept.
    routes:
        The browsers Scholar requests go through, in the order they are tried
        (names from ``SCHOLAR_ROUTES``).  The desktop app passes the reader's
        order; "builtin", the app's isolated Qt WebEngine browser, only when
        its runtime is installed.
    """

    #: The numbers of the cases it has shown, from one session to the next,
    #: where the app keeps them (see scholar_numbers).
    numbers = None

    def __init__(
        self,
        cache_path: Path = _CACHE_PATH,
        delay: float = _DEFAULT_DELAY,
        db=None,
        name_scorer=None,
        name_min: float = 0.5,
        routes=("extension", "firefox"),
    ) -> None:
        self._delay = delay
        self._last_request: float = 0.0
        # When the last answer from Google came in — what a quick hop is
        # measured from (see _throttle) — and the lock that keeps two threads
        # from both reading the clock as free and asking at the same moment.
        self._last_response: float = 0.0
        self._throttle_lock = threading.Lock()
        # Serialize the actual trips, including time spent waiting for a browser.
        self._request_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_requests = {}
        # Quick hops granted to a thread for browser fetches. Honor any
        # quick-hop pause saved by an earlier version.
        self._hop = threading.local()
        self._quick_hop_off_wall = 0.0
        # Optional opinion_db.OpinionDB: the durable, searchable store.  When
        # set, every fetched opinion is recorded there, and an opinion already
        # present is served from there instead of being re-fetched — unless
        # Scholar may since have revised it (see current).
        self._opinion_db = db
        self._name_scorer = name_scorer
        self._name_min = name_min
        self._opinion_db_backfill_started = False
        self._opinion_db_backfill: Optional[threading.Thread] = None
        self._cache_closing = threading.Event()

        # Browser personas (TLS fingerprint + matching UA). Restore the
        # direct session's selection from the state file when available.
        self._personas = _build_personas()
        self._persona_ix = 0
        self._blocked_until = 0.0  # monotonic deadline of the fail-fast window
        # Start Firefox lazily. Keep using a browser for this session once
        # selected, including when the browser becomes temporarily unavailable.
        self._browser = None
        self._browser_lock = threading.Lock()
        self._browser_first = False
        self._browser_dead = False  # selenium/Firefox unavailable — stop trying
        self.routes = tuple(r for r in routes if r in SCHOLAR_ROUTES)
        # The order the startup search found the browsers to answer in
        # (find_route), with the reader's order it was found for:
        # (routes, order), or ((), ()) for the reader's order.
        self._learned_routes: tuple = ((), ())
        # How many pages have been asked for (_get): the startup search gives
        # way to the first.
        self._asked = 0
        self._window_retry_after = 0.0
        self._window_browser = scholar_window.BackgroundBrowser()
        self._firefox_retry_after = 0.0
        # How many lookups in a row Google has refused outright, and when it
        # is asked again once that has come to _REFUSALS_IN_A_ROW (wall
        # clock: it outlasts a restart).
        self._refusals = 0
        self._paused_until_wall = 0.0
        # Called, on whichever thread was asking, when something the reader
        # asked for first goes unanswered because of it, and not again until
        # Google has answered or the reader has said to try again.
        self.on_blocked = None
        self._told_blocked = False
        self._browser_first_wall = 0.0  # wall-clock end of the browser-first window
        state = self._load_state()
        self._browser_identity_applied_at = 0.0
        self._browser_failed = bool(state.get("browser_failed"))
        # Requests the reader has made (new_request), and the one every
        # browser last failed: its follow-ups give up, a new one tries the
        # browsers again (see _get_serialized).
        self._request_serial = 0
        self._failed_serial = 0
        self._follow_up = threading.local()
        # Case-law searches every browser was shown no case for: Scholar's
        # answer, not asked for again a while (url -> (monotonic, response)).
        self._caseless_answers: dict[str, tuple[float, object]] = {}
        saved_target = state.get("persona")
        for i, p in enumerate(self._personas):
            if p.target == saved_target:
                self._persona_ix = i
                break
        self._stored_cookies: dict = dict(state.get("cookies") or {})
        # Honor the full cooldown after restart, including a server delay
        # longer than the app's default.
        try:
            remaining = float(state.get("blocked_until_wall", 0)) - time.time()
        except (TypeError, ValueError):
            remaining = 0.0
        if remaining > 0 and math.isfinite(remaining):
            self._blocked_until = time.monotonic() + remaining
            print(f"[scholar] resuming block cooldown ({int(remaining)}s left)")
        try:
            self._paused_until_wall = float(state.get("paused_until_wall", 0))
        except (TypeError, ValueError):
            pass
        if self._pause_left() > 0:
            self._refusals = _REFUSALS_IN_A_ROW
        else:
            self._paused_until_wall = 0.0
        # Keep the browser route on a quick relaunch, even before the
        # extension reconnects or Firefox is ready.
        try:
            self._browser_first_wall = float(
                state.get("browser_first_until_wall", 0))
        except (TypeError, ValueError):
            self._browser_first_wall = 0.0
        if time.time() < self._browser_first_wall:
            self._browser_first = True
            print("[scholar] using the browser route from the previous session")
        try:
            self._quick_hop_off_wall = float(
                state.get("quick_hop_off_until_wall", 0))
        except (TypeError, ValueError):
            self._quick_hop_off_wall = 0.0
        # Only build the direct HTTP session if that route is selected.
        self._session = None
        print(f"[scholar] browser persona: "
              f"{self._personas[self._persona_ix].target or 'plain requests'}")

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(cache_path), check_same_thread=False)
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS opinions (
                cache_key  TEXT PRIMARY KEY,
                case_url   TEXT,
                text       TEXT,
                fetched_at REAL
            )
            """
        )
        try:
            self._db.execute("ALTER TABLE opinions ADD COLUMN html TEXT")
        except sqlite3.OperationalError:
            pass  # column already exists
        # Citations Scholar has answered it has no copy of (see note_miss),
        # with the case's year where it was known.
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS misses (
                citation  TEXT PRIMARY KEY,
                year      TEXT,
                missed_at REAL
            )
            """
        )
        self._db.commit()

        # Per-session memory cache for search-results pages (not persisted:
        # rankings change, and re-searching identical queries within a
        # session is the case worth optimizing).
        self._search_cache: dict[tuple[str, tuple[str, ...]], list[ScholarResult]] = {}
        # The results bearing each citation looked up (fetch_by_citation), kept
        # for the year their bylines give — see decision_year.
        self._cited_search_cache: dict[str, list[ScholarResult]] = {}
        # Pages of citing cases already read this session, by URL (see
        # citing_page): paging back, or a second window on the same case,
        # costs nothing.
        self._citing_cache: dict[str, CitingPage] = {}

        # The scholar_case URL found on the results page when the opinion page
        # then failed to load (search succeeded, case page didn't) — consumed
        # by take_post_search_failure() so a caller can fall back to
        # CourtListener and retry this exact opinion in the background.
        self._post_search_failure: Optional[str] = None

        # Why this thread's last lookup came back empty (see
        # last_fetch_absent) — kept per thread, as every window fetches on a
        # worker of its own.
        self._miss = threading.local()

        # "How cited" page headings already read, by Scholar's about= id (see
        # how_cited_heading).
        self._how_cited: dict[str, str] = {}

        # The searches that found nothing as typed and were answered by
        # Scholar's "Did you mean" instead, by search key: the words searched
        # (see search_cases, last_suggestion).
        self._suggested_for: dict[tuple[str, tuple[str, ...]], str] = {}

        # The stored opinions already checked against Scholar this session
        # for a newer version (see current), by Scholar id — each is asked
        # after once — with the newer version found, if one was.
        self._checked_current: dict[str, Optional[tuple[str, str]]] = {}
        self._checked_current_lock = threading.Lock()
        # Opinion-database rewrites under way on their own threads (see
        # current), the latest last.
        self._db_updates: list[threading.Thread] = []

        # The most recent results-page URL, sent as the Referer when a case
        # page is fetched — the way a browser navigates from a search.
        self._last_search_url: str = ""

        # Back up any opinions that were cached before they were stored in the
        # opinion database (e.g. served from the query cache, which short-circuits
        # before storage).  Runs once in the background; add_opinion de-dupes.
        self._backfill_opinion_db()

    def set_opinion_db(self, db) -> None:
        """Attach the durable opinion database after construction.

        The GUI may create the fetcher before the database has finished
        opening, so the first search can proceed without waiting. Once the DB
        is ready, later lookups and stores use it normally.
        """
        if db is None or db is self._opinion_db:
            return
        self._opinion_db = db
        self._backfill_opinion_db()

    def _backfill_opinion_db(self) -> None:
        """Copy every cached opinion (old query cache) into the opinion database
        in the background, so opinions loaded before the database existed — or
        served from the cache without being stored — are backed up.  Incremental
        and cheap on re-runs: a scholar id already in the database is skipped
        without re-parsing its HTML."""
        if self._opinion_db is None:
            return
        if self._opinion_db_backfill_started:
            return
        self._opinion_db_backfill_started = True

        def run() -> None:
            try:
                from opinion_db import scholar_id_from_url
                # URLs only first (cheap) — the HTML is fetched on demand below
                # just for the opinions still missing, so the cache's bulk never
                # loads into memory at once.
                urls = [
                    r[0] for r in self._db.execute(
                        "SELECT DISTINCT case_url FROM opinions "
                        "WHERE html IS NOT NULL AND html != ''"
                    ).fetchall()
                ]
            except Exception as exc:
                print(f"[scholar] opinion-DB backfill skipped: {exc}")
                return
            added = 0
            for url in urls:
                if self._cache_closing.is_set():
                    return
                sid = scholar_id_from_url(url or "")
                if not sid or self._opinion_db.get_by_scholar_id(sid) is not None:
                    continue  # no id, or already backed up — no HTML parse
                try:
                    row = self._db.execute(
                        "SELECT html FROM opinions WHERE case_url=? "
                        "AND html IS NOT NULL AND html != '' LIMIT 1",
                        (url,),
                    ).fetchone()
                    if row and row[0] and self._opinion_db.add_opinion(url, row[0]):
                        added += 1
                except Exception as exc:
                    print(f"[scholar] keeping {url} in the database: {exc}")
                    continue
            if added:
                print(f"[scholar] backed up {added} cached opinions into the database")

        self._opinion_db_backfill = threading.Thread(target=run, daemon=True)
        self._opinion_db_backfill.start()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch_by_citation(
        self, citation: str, case_name: str = "", year: str = "",
    ) -> Optional[tuple[str, str]]:
        """
        Fetch opinion HTML by citation string (e.g. "410 U.S. 113").

        A citation does not always name one opinion: two cases can begin on
        the same reporter page, as NetChoice, LLC v. Fitch and another case
        do at 145 S. Ct. 2658.  *case_name* — whatever of the name
        the citation came with, "NetChoice, LLC v. Fitch" or just "Fitch" —
        and the decision *year* then pick the case among those Scholar lists
        at the citation, and keep a page-mate already on hand (cached, or in
        the opinion database, from an earlier lookup) from being served in
        its place.  Without them the first result bearing the citation is
        taken, as it always was.

        Returns (scholar_url, opinion_html) or None if not found / blocked —
        :meth:`last_fetch_absent` tells the two apart.  Result is cached
        permanently on success.
        """
        self._post_search_failure = None
        self._note_absent(False)
        self._miss.page_mates = []
        citation = citation.strip()
        case_name = self._usable_name(case_name)
        year = str(year or "").strip()[:4]
        # "cite2:" (not the old "cite:"): earlier versions accepted the first
        # scholar_case link on the results page without checking it was the
        # cited case, so old "cite:" entries can hold an opinion that merely
        # cites the query.  A new prefix sidelines them rather than serving
        # them forever.
        key = f"cite2:{citation}"
        named_key = self._named_cite_key(citation, case_name)

        # A copy on hand is served only when its caption answers to the name
        # (with no name to go on, any copy does).  One that half answers —
        # just one side of a two-party name — is kept back as the answer for
        # when Scholar can't be reached; one naming a different case entirely
        # is the page-mate, and is passed over.
        cached, verdict = self._cached_cited(citation, case_name)
        if cached and verdict == _NAME_MATCH:
            cached = self.current(cached)
            self._store_opinion(*cached)  # back the cached opinion up in the DB
            return cached
        fallback = cached if verdict == _NAME_DOUBT else None

        # Search the database before Google Scholar: an opinion bearing this
        # citation is served from there, no network — when it is the only one
        # there, or the name picks it out from the others — unless Scholar
        # may since have revised it (see current).  (Otherwise the lookup
        # falls through so Scholar can disambiguate.)
        db_one, verdict = self._db_cited(citation, case_name, year)
        if db_one and verdict == _NAME_MATCH:
            return self.current(db_one)
        if fallback is None and verdict == _NAME_DOUBT:
            fallback = db_one

        # A recent case of the Supreme Court's, which Scholar need not have
        # by its page of the U.S. Reports, or by any: found by its day.
        recent = recent_scotus.case_cited(citation, case_name)
        if recent is not None:
            keys = [named_key or key]
            opened = self._kept_scotus(recent)
            if opened:
                return self.current(opened)
            if (recent_scotus.scholar_lacks_page(recent)
                    and recent_scotus.is_us_page(citation)):
                return self._open_recent_scotus(recent, keys) or fallback

        # A search made already this session — Spotlight's list, as the case
        # was being typed — may have listed the case itself: its page is then
        # fetched straight off that list, with no second search.  Only where
        # the name the citation came with is the result's own: a search by
        # words can list one of a page's cases and not the other.
        seen = self._seen_bearing(citation) if case_name else []
        pick = self._pick_cited(seen, case_name, year) if seen else None
        if pick is not None and self._verdict(self._name_closeness(
                case_name, pick.title or "")) == _NAME_MATCH:
            print(f"[scholar] {citation!r} was listed by an earlier search: "
                  f"{pick.url} ({pick.title!r})")
            return self._open_cited_pick(pick, seen, case_name, key,
                                         named_key)

        opened = self._open_numbered(citation, case_name, year, named_key)
        if opened is not None or self._post_search_failure:
            return opened or fallback

        # Wrap the citation in double quotes so Scholar treats it as an exact
        # phrase. (repr() here produced *single* quotes, which Scholar does not
        # treat as a phrase operator -- that returned arbitrary cases from the
        # same reporter volume, many of which 404/500 or lack an opinion div.)
        phrase = f'"{citation}"'
        search_url = (
            f"{SCHOLAR_BASE}/scholar?q={quote_plus(phrase)}&as_sdt=4"
        )
        print(f"[scholar] searching {search_url}")
        try:
            resp = self._get(search_url)
            self._last_search_url = search_url
        except Exception as exc:
            print(f"[scholar] search request failed: {exc}")
            return fallback

        # Take the result that itself bears the citation — never just the
        # first scholar_case link on the page.  A quoted-phrase search also
        # returns every opinion *citing* the phrase, so when Scholar lacks the
        # case the top link is some other case that quotes it; returning None
        # instead lets the caller fall back to CourtListener, which resolves
        # by citation exactly.  When several results bear it, several cases
        # begin on that page, and the name decides which is meant.
        bearing = self._cited_results(resp.text, citation)
        if _RESULTS_PAGE_RE.search(resp.text):
            self._cited_search_cache[citation] = bearing
            self._learn(bearing)
        # Several cases begin on the page and nothing came with the citation
        # to say which: handed back for the reader to choose (see
        # take_page_mates) rather than guessed at.
        if not case_name and not year and _different_cases(bearing):
            print(f"[scholar] {len(bearing)} cases begin at {citation!r} "
                  "and nothing says which: "
                  + "; ".join(repr(r.title) for r in bearing))
            self._miss.page_mates = list(bearing)
            return fallback
        pick = self._pick_cited(bearing, case_name, year)
        if pick is None:
            if not bearing:
                print("[scholar] no result bearing this citation on "
                      "results page")
            # A results page with nothing on it that is the case is Scholar's
            # answer; a page that is no results page at all is not.
            absent = bool(_RESULTS_PAGE_RE.search(resp.text))
            self._note_absent(absent)
            if absent and recent is not None:
                return self._open_recent_scotus(recent, keys) or fallback
            return fallback
        print(f"[scholar] found case url: {pick.url} ({pick.title!r})")
        return self._open_cited_pick(pick, bearing, case_name, key, named_key)

    def _kept_scotus(self, case) -> Optional[tuple[str, str]]:
        """The opinion database's copy of a recent Supreme Court *case*
        (scotus_index.Case), whatever citation it was saved with."""
        if self._opinion_db is None:
            return None
        try:
            hits = [hit for cite in case.cites
                    for hit in self._opinion_db.find(cite)]
            # By any word of its name, for one record's "Enters." is
            # another's "Enterprises": the day tells it from the others.
            hits += self._opinion_db.search_names(
                f"{case.name} {case.caption}", limit=200)
            hits = [hit for hit in hits
                    if str(hit.get("year") or "")[:4] == case.year
                    and hit.get("court") in ("scotus", "", None)]
            for hit in hits[:12]:
                rec = self._opinion_db.get_by_scholar_id(
                    hit["scholar_id"]) or {}
                if rec.get("html") and recent_scotus.is_page_of(
                        case, rec.get("url") or "", rec["html"]):
                    print(f"[scholar] opinion-DB has {case.cite} of "
                          f"{case.date}: {rec.get('name')!r}")
                    return rec.get("url") or "", rec["html"]
        except Exception as exc:
            print(f"[scholar] opinion-DB search failed: {exc}")
        return None

    #: How many pages are opened to find the one of the right day: a case of
    #: a single year may have an order or two beside its opinion.
    _DAYS_TRIED = 3

    def _open_recent_scotus(self, case,
                            keys: list) -> Optional[tuple[str, str]]:
        """A recent Supreme Court *case* (scotus_index.Case) that Scholar has
        under no page of the U.S. Reports: found by its S. Ct. page or its
        name, on the lists already had before any new search, and known by the
        day its own page gives.  Cached under *keys*."""
        self._note_absent(False)
        with self._pending_lock:
            before = [r for page in self._search_cache.values() for r in page]
        searches = [(f'"{cite}"', ()) for cite in case.cites[:1]]
        searches.append((recent_scotus.spoken_name(case), ("scotus",)))
        tried: set[str] = set()
        answered = True

        def right_page(results) -> Optional[tuple[str, str]]:
            listed = recent_scotus.may_list(case, results)
            listed.sort(key=lambda r: not any(
                bears_citation(r, cite) for cite in case.cites))
            for result in listed:
                number = _scholar_case_id(result.url) or result.url
                if number in tried or len(tried) >= self._DAYS_TRIED:
                    continue
                tried.add(number)
                page = self.fetch_by_url(result.url)
                if page and recent_scotus.is_page_of(case, *page):
                    print(f"[scholar] {case.cite} is {result.url} "
                          f"({result.title!r}), decided {case.date}")
                    self._cache_put_keys(keys, *page)
                    return page
                if page is None and not self.last_fetch_absent():
                    self._post_search_failure = result.url
                    break
            return None

        found = right_page(before)
        for query, courts in searches:
            if found or self._post_search_failure:
                return found
            results = self.search_cases(query, courts=courts,
                                        allow_db_fallback=False)
            answered = answered and self._miss.answered
            found = right_page(results)
        if not (found or self._post_search_failure):
            self._note_absent(answered)
        return found

    def _seen_bearing(self, citation: str) -> list["ScholarResult"]:
        """The results already listed this session that bear *citation* (see
        bears_citation) — by the citation's own search, or by any search by
        words, Spotlight's as a case is typed."""
        seen: dict[str, ScholarResult] = {}
        lists = [self._cited_search_cache.get(citation) or [],
                 *list(self._search_cache.values())]
        for results in lists:
            for result in results:
                if (result.url and result.url not in seen
                        and bears_citation(result, citation)):
                    seen[result.url] = result
        return list(seen.values())

    def forget_citing_page(self, url: str) -> None:
        """Have a page of citing cases asked for anew."""
        self._citing_cache.pop(url, None)

    def _learn(self, results: list) -> None:
        if self.numbers is not None:
            self.numbers.learn(results)

    def _open_numbered(self, citation: str, case_name: str, year: str,
                       named_key: str) -> Optional[tuple[str, str]]:
        """The case at *citation* by the number Scholar has shown it under
        before, if one is kept that surely is its — a name must say so, for
        others may begin on the page that Scholar has not shown."""
        if self.numbers is None or not case_name:
            return None
        pick = self._pick_cited(self.numbers.bearing(citation), case_name,
                                year)
        if pick is None or self._verdict(self._name_closeness(
                case_name, pick.title)) != _NAME_MATCH:
            return None
        print(f"[scholar] {citation!r} is known to be {pick.url} "
              f"({pick.title!r})")
        opened = self._open_cited_pick(pick, [], case_name, "", named_key)
        if opened is None and self.last_fetch_absent():
            self.numbers.forget(pick.url)
            self._note_absent(False)
        return opened

    def _open_cited_pick(self, pick: "ScholarResult",
                         bearing: list["ScholarResult"], case_name: str,
                         key: str, named_key: str) -> Optional[tuple[str, str]]:
        """The opinion page of *pick*, the result that is the cited case of
        those *bearing* the citation — from the database where it is there,
        else from Scholar — cached under the citation."""
        case_url = pick.url
        # A pick the name had to make among cases sharing the page is cached
        # under that name: the citation alone is no key to it.
        keys = [named_key] if named_key else []
        if len(bearing) == 1 or not case_name:
            keys.append(key)

        # Even after searching Scholar, prefer the database copy if we already
        # have this exact opinion (skip re-downloading the case page).
        db_hit = self._db_by_url(case_url)
        if db_hit:
            db_hit = self.current(db_hit)
            self._cache_put_keys(keys, *db_hit)
            return db_hit

        result = self._fetch_case_page(case_url)
        if result:
            self._cache_put_keys(keys, *result)
            return result
        # The search found the case but the opinion page didn't load (Google is
        # flaky) — record it so the caller can show CourtListener now and retry
        # this exact opinion in the background.  Not when the page answered
        # that there is no opinion there: asking again gets the same answer.
        if not self.last_fetch_absent():
            self._post_search_failure = case_url
        return None

    def decision_year(self, citation: str, case_name: str = "",
                      case_url: str = "") -> str:
        """The year Google Scholar's results give the case at *citation* —
        the end of its byline, "71 US 2, 18 L. Ed. 281 - Supreme Court, 1866"
        — for an opinion whose own page prints none ("71 U.S. 2 (____)").

        The results :meth:`fetch_by_citation` already had are used when there
        are some; otherwise the same search is made, once.  *case_url*, the
        case's own Scholar page, picks its result when several cases begin on
        the cited page, and a page Scholar lists under none of them gets no
        year rather than a neighbor's; without it *case_name* picks.  "" when
        Scholar gives no year (or can't be reached)."""
        citation = (citation or "").strip()
        if not citation:
            return ""
        bearing = self._cited_search_cache.get(citation)
        if bearing is None:
            phrase = f'"{citation}"'
            search_url = (
                f"{SCHOLAR_BASE}/scholar?q={quote_plus(phrase)}&as_sdt=4")
            print(f"[scholar] searching {search_url} (for the year)")
            try:
                resp = self._get(search_url)
            except Exception as exc:
                print(f"[scholar] search request failed: {exc}")
                return ""
            if not _RESULTS_PAGE_RE.search(resp.text):
                return ""               # no results page: no answer yet
            bearing = self._cited_results(resp.text, citation)
            self._cited_search_cache[citation] = bearing
        wanted = _scholar_case_id(case_url)
        if wanted:
            pick = next((r for r in bearing
                         if _scholar_case_id(r.url) == wanted), None)
        else:
            name = self._usable_name(case_name)
            pick = (self._pick_cited(bearing, name) if name
                    else bearing[0] if len(bearing) == 1 else None)
        return _byline_year(pick.source) if pick is not None else ""

    def cached_by_citation(
        self, citation: str, case_name: str = "",
    ) -> Optional[tuple[str, str]]:
        """The cached (url, opinion_html) for *citation* — from the cache only,
        never the network — or None.  With *case_name*, only a copy that
        answers to the name: one chosen by this very name when the lookup had
        to choose among cases sharing the page, or the citation's own copy
        when its caption is that case."""
        cached, verdict = self._cached_cited(
            citation.strip(), self._usable_name(case_name))
        return cached if verdict == _NAME_MATCH else None

    def kept_copy(self, citation: str, case_name: str = "",
                  year: str = "") -> Optional[tuple[str, str]]:
        """The (url, opinion_html) on this computer of the case at
        *citation*, from the cache or the opinion database, or None; never
        the network."""
        cached = self.cached_by_citation(citation, case_name)
        if cached:
            return cached
        kept, verdict = self._db_cited(
            citation.strip(), self._usable_name(case_name),
            str(year or "").strip()[:4])
        if kept and verdict == _NAME_MATCH:
            return kept
        recent = recent_scotus.case_cited(citation, case_name)
        return self._kept_scotus(recent) if recent is not None else None

    @contextlib.contextmanager
    def unseen(self):
        """What this thread asks for within it is asked for quietly: with no
        CAPTCHA shown and no retries."""
        self._miss.unseen = True
        try:
            yield
        finally:
            self._miss.unseen = False

    def pick_cited_result(
        self, results: list["ScholarResult"], citation: str,
        case_name: str = "", year: str = "",
    ) -> Optional["ScholarResult"]:
        """The result among *results* (say, from :meth:`search_cases`) that is
        the case cited as *citation*: one bearing the citation itself (see
        ``bears_citation``) and, when several do because several cases begin
        on that page, the one best answering to *case_name* and *year*.  None
        when none bears the citation, or the name answers to none of those
        that do."""
        return self._pick_cited(
            [r for r in results if bears_citation(r, citation)],
            self._usable_name(case_name), str(year or "")[:4])

    def fetch_by_name(
        self, case_name: str, year: Optional[str] = None
    ) -> Optional[tuple[str, str]]:
        """
        Fetch opinion HTML by case name, optionally scoped to a year.

        Returns (scholar_url, opinion_html) or None (see
        :meth:`last_fetch_absent`).
        """
        self._post_search_failure = None
        self._note_absent(False)
        q = f"{case_name} {year}".strip() if year else case_name
        # "name2:" — see fetch_by_citation: the old "name:" entries predate
        # result verification and may hold the wrong case.
        key = f"name2:{q}"
        cached = self._cache_get(key)
        if cached:
            print(f"[scholar] cache hit for {key!r}")
            cached = self.current(cached)
            self._store_opinion(*cached)  # back the cached opinion up in the DB
            return cached

        # Search the database before Google Scholar (by party name): a unique
        # match is served from there without a network call (unless Scholar
        # may since have revised it: see current).
        db_one = self._db_single(case_name)
        if db_one:
            return self.current(db_one)

        search_url = f"{SCHOLAR_BASE}/scholar?q={quote_plus(q)}&as_sdt=4"
        print(f"[scholar] searching {search_url}")
        try:
            resp = self._get(search_url)
            self._last_search_url = search_url
        except Exception as exc:
            print(f"[scholar] search request failed: {exc}")
            return None

        # Take the first result whose *title* is this case — never just the
        # first scholar_case link, which for a name Scholar lacks is some
        # other opinion that mentions the parties.
        case_url = self._matching_name_url(resp.text, case_name)
        if not case_url:
            print("[scholar] no result titled like this case on results page")
            self._note_absent(bool(_RESULTS_PAGE_RE.search(resp.text)))
            return None

        db_hit = self._db_by_url(case_url)
        if db_hit:
            db_hit = self.current(db_hit)
            self._cache_put(key, *db_hit)
            return db_hit

        result = self._fetch_case_page(case_url)
        if result:
            self._cache_put(key, *result)
            return result
        if not self.last_fetch_absent():
            self._post_search_failure = case_url
        return None

    def take_post_search_failure(self) -> Optional[str]:
        """The scholar_case URL found on the results page when the opinion page
        then failed to load (the search succeeded but the case page didn't),
        returned once and cleared.  ``None`` when the last fetch succeeded or
        failed at the search stage.  Lets a caller fall back to CourtListener
        and retry that exact Scholar opinion in the background."""
        url = self._post_search_failure
        self._post_search_failure = None
        return url

    def new_request(self) -> None:
        """The reader has asked for something new.  Browsers that all failed
        an earlier request are tried again for this one; until then, a
        failed request's follow-ups give up (see :meth:`_get_serialized`)."""
        self._request_serial += 1

    @contextlib.contextmanager
    def following_up(self):
        """Lookups made inside (on this thread) follow up a request — retry
        it, try the case's parallel citations — and give up, rather than
        take every browser through again, once every browser has failed."""
        before = getattr(self._follow_up, "on", False)
        self._follow_up.on = True
        try:
            yield
        finally:
            self._follow_up.on = before

    def following_up_now(self) -> bool:
        return bool(getattr(self._follow_up, "on", False))

    def browsers_gave_up(self) -> bool:
        """Whether every browser failed the last request that went through
        them all, and none has answered since: a follow-up need not wait to
        ask again."""
        return bool(self._browser_failed or self._pause_left() > 0)

    # -- Google refusing the network ------------------------------------------

    def _pause_left(self) -> float:
        """The seconds before Scholar may be asked anything, Google having
        refused _REFUSALS_IN_A_ROW lookups running; 0 when it may be now.
        Never more than a whole pause, should the clock be put back."""
        return min(_REFUSED_PAUSE,
                   max(0.0, self._paused_until_wall - time.time()))

    def block(self) -> Optional[NetworkBlock]:
        """How Google is refusing this network, or None when it is not: it
        answered last, or has not been asked."""
        if not self._refusals:
            return None
        left = self._pause_left()
        if left:
            return NetworkBlock(self._paused_until_wall)
        return NetworkBlock(0.0, self._refusals >= _REFUSALS_IN_A_ROW)

    def try_again(self) -> None:
        """The reader wants Scholar asked again now — they are on another
        network, say.  Everything held against it and its browsers is
        forgotten."""
        import scholar_extension
        self._refusals = 0
        self._paused_until_wall = 0.0
        self._told_blocked = False
        self._blocked_until = 0.0
        self._browser_failed = False
        self._window_retry_after = self._firefox_retry_after = 0.0
        scholar_extension.try_again()
        if self._browser is not None:
            self._browser.try_again()
        self._save_state()
        print("[scholar] the reader wants Google Scholar tried again")

    def _note_refused(self) -> None:
        """Google refused a lookup outright, in every browser that asked."""
        self._refusals += 1
        print("[scholar] Google is blocking this network "
              f"({self._refusals} lookups in a row)")
        if self._refusals >= _REFUSALS_IN_A_ROW:
            self._paused_until_wall = time.time() + _REFUSED_PAUSE
            self._save_state()
            print("[scholar] not asking Google Scholar again for "
                  f"{_REFUSED_PAUSE / 60:.0f} minutes")

    def _tell_blocked(self) -> None:
        """Something the reader asked for went unanswered because of it: the
        first time, they are told."""
        if self._told_blocked:
            return
        self._told_blocked = True
        if self.on_blocked is not None:
            try:
                self.on_blocked()
            except Exception as exc:
                print(f"[scholar] telling of the block: {exc}")

    def _keep_pause(self, quietly: bool) -> None:
        """Raise ScholarError while Scholar is not to be asked anything."""
        left = self._pause_left()
        if left > 0:
            if not quietly:
                self._tell_blocked()
            raise ScholarError("Google is blocking this network (asking "
                               f"again in {math.ceil(left / 60)} min)")

    def last_fetch_absent(self) -> bool:
        """Whether the last lookup on this thread came back empty because
        Google Scholar answered that it has no copy of the case — a "How
        cited" page where the opinion would be, a page not found, a results
        page with nothing on it bearing the citation or answering to the name
        — rather than because Scholar could not be asked: blocked, cooling
        down, a network failure, a page that is no answer of Scholar's at
        all.  Asking again can only help the second kind."""
        return bool(getattr(self._miss, "absent", False))

    def _note_absent(self, absent: bool) -> None:
        self._miss.absent = absent

    def last_suggestion(self) -> str:
        """The words the last :meth:`search_cases` on this thread searched
        instead of the query, taking Scholar's "Did you mean" ("United
        States v Touset" for "United States v Toussett") because the query
        found nothing — or "" when it searched the query itself."""
        return str(getattr(getattr(self, "_miss", None), "suggested", "")
                   or "")

    def _note_suggested(self, words: str) -> None:
        miss = self.__dict__.get("_miss")
        if miss is None:
            miss = self._miss = threading.local()
        miss.suggested = words

    def take_page_mates(self) -> list["ScholarResult"]:
        """The cases the last :meth:`fetch_by_citation` on this thread found
        beginning at the citation and could not choose among — no name or
        year came with it — returned once and cleared; [] otherwise.  The
        caller asks the reader which is meant: Scholar's first was opened
        before, whichever case it was."""
        mates = getattr(self._miss, "page_mates", None) or []
        self._miss.page_mates = []
        return list(mates)

    @staticmethod
    def _miss_key(citation: str) -> str:
        return re.sub(r"\s+", "", str(citation or "")).lower()

    def note_miss(self, citations, year: str = "") -> None:
        """Remember that Google Scholar answered it has no copy of the case at
        *citations* — a results page with nothing bearing them, a "How cited"
        page where the opinion would be — with its decision *year* where that
        is known.  Kept across runs, so a case Scholar has failed before can
        be given less of a head start the next time it is opened (see
        missed_before).  Only an answer is worth remembering: a block or a
        network failure says nothing about the case."""
        year = str(year or "").strip()[:4]
        rows = [(k, year, time.time())
                for k in dict.fromkeys(map(self._miss_key, citations or ()))
                if k]
        if not rows:
            return
        try:
            self._db.executemany(
                "INSERT OR REPLACE INTO misses (citation, year, missed_at) "
                "VALUES (?, ?, ?)", rows)
            self._db.commit()
        except sqlite3.Error as exc:
            print(f"[scholar] remembering a miss failed: {exc}")

    def missed_before(self, citations) -> Optional[str]:
        """The year remembered with Scholar's last miss at any of *citations*
        ("" when none was known), or None when it has not missed them."""
        keys = [k for k in dict.fromkeys(map(self._miss_key, citations or ()))
                if k]
        if not keys:
            return None
        try:
            rows = self._db.execute(
                "SELECT year FROM misses WHERE citation IN (%s)"
                % ",".join("?" * len(keys)), keys).fetchall()
        except sqlite3.Error:
            return None
        if not rows:
            return None
        return next((r[0] for r in rows if r[0]), "")

    def forget_miss(self, citations) -> None:
        """Scholar has the case after all: forget any miss at *citations*."""
        keys = [k for k in dict.fromkeys(map(self._miss_key, citations or ()))
                if k]
        if not keys:
            return
        try:
            self._db.execute(
                "DELETE FROM misses WHERE citation IN (%s)"
                % ",".join("?" * len(keys)), keys)
            self._db.commit()
        except sqlite3.Error:
            pass

    def how_cited_heading(self, url: str) -> str:
        """The heading of a "How cited" page (see :func:`is_how_cited_url`):
        the case as Scholar records it, "Commonwealth v. Pierce, 138 Mass.
        165 - 1884" — name, citation and year — or "" when the page can't be
        had.  Kept for the session, by the page's about= id."""
        m = re.search(r"[?&]about=(\d+)", url or "")
        if not m:
            return ""
        if m.group(1) in self._how_cited:
            return self._how_cited[m.group(1)]
        print(f"[scholar] reading the \"How cited\" page {url}")
        try:
            resp = self._get(url, referer=self._last_search_url)
        except Exception as exc:
            print(f"[scholar] \"How cited\" page request failed: {exc}")
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.find("h1")
        if soup.find(id="gs_howcited_ccl") is None or h1 is None:
            print("[scholar] not a \"How cited\" page")
            return ""
        heading = _WS_RE.sub(" ", h1.get_text()).strip()
        if heading:
            self._how_cited[m.group(1)] = heading
        return heading

    def search_cases(
        self, query: str, limit: int = 10, courts=None, *,
        allow_db_fallback: bool = True, citations: bool = False,
        _follow_suggestion: bool = True,
    ) -> list["ScholarResult"]:
        """
        Search Scholar case law and return parsed results: title, case URL,
        byline, and snippet. ``courts`` accepts the CourtListener court ids
        used by the application's jurisdiction picker.

        Results are cached in memory for the session.  When Google Scholar is
        unreachable or blocking the IP (the request raises, or the results page
        comes back empty), the search falls back to the local opinion database
        so an already-collected corpus still answers the query offline.
        ``allow_db_fallback=False`` returns only rows actually found on the
        Google results page; callers inspecting that page's parallel citations
        use it so a local record cannot masquerade as a fresh Scholar result.

        ``citations`` keeps, where they fall on the page, the rows of the
        cases Scholar knows only by their citation — "[CITATION] Palsgraf
        Case", with no opinion behind it (an empty ``url``) but its byline and
        "Cited by" count.  Without it only rows with an opinion come back,
        and a page of nothing else counts as no results at all.
        """
        selected_courts = tuple(sorted({
            str(court).strip().lower() for court in (courts or ()) if court
        }))
        key = (query.strip(), selected_courts)
        suggested_for = self.__dict__.setdefault("_suggested_for", {})
        self._note_suggested(suggested_for.get(key, ""))

        def shown(rows: list) -> list:
            return list(rows if citations else [r for r in rows if r.url])

        # Whether Google answered, for this thread: no results may mean that
        # it did not.
        self._miss.answered = key in self._search_cache
        if key in self._search_cache:
            return shown(self._search_cache[key])[:limit]
        jurisdiction = scholar_jurisdiction_value(selected_courts)
        if jurisdiction is None:
            results = []
        else:
            url = (
                f"{SCHOLAR_BASE}/scholar?q={quote_plus(query)}"
                f"&as_sdt={jurisdiction}"
            )
            print(f"[scholar] searching {url}")
            try:
                resp = self._get(url)
                self._last_search_url = url
                self._miss.answered = bool(
                    _RESULTS_PAGE_RE.search(resp.text))
                results = self._parse_results(resp.text, bare=True)
                print(f"[scholar] parsed {len(results)} case results "
                      f"({sum(1 for r in results if not r.url)} by "
                      f"citation only)")
                # Nothing for the words as typed, and Scholar's "Did you
                # mean: United States v Touset" for "United States v
                # Toussett": its suggestion is searched instead — once.
                suggestion = (
                    "" if any(r.url for r in results) or not _follow_suggestion
                    else did_you_mean(resp.text))
                if (suggestion
                        and suggestion.casefold() != query.strip().casefold()):
                    print(f"[scholar] nothing for {query!r}; Scholar "
                          f"suggests {suggestion!r}")
                    suggested = self.search_cases(
                        suggestion, limit=max(limit, 10), courts=courts,
                        allow_db_fallback=False, citations=True,
                        _follow_suggestion=False)
                    if any(r.url for r in suggested):
                        results = suggested
                        suggested_for[key] = suggestion
                        self._note_suggested(suggestion)
            except Exception as exc:
                print(f"[scholar] search request failed: {exc}")
                results = []
        if not any(r.url for r in results):
            if allow_db_fallback:
                # Scholar gave us nothing (blocked, rate-limited, or a
                # genuine miss): serve candidates from the local opinion
                # database instead.  These are deliberately not cached, so
                # a later online search — once the block clears —
                # supersedes them.
                db_results = self._db_search_results(
                    query, limit, selected_courts,
                )
                if db_results:
                    print(
                        f"[scholar] Google Scholar returned nothing; serving "
                        f"{len(db_results)} result(s) from the local opinion "
                        f"database"
                    )
                    return (db_results + shown(results))[:limit]
            # A page of citations alone is not kept either: searched again,
            # the words may yet find an opinion.
            return shown(results)[:limit]
        self._search_cache[key] = results
        self._learn(results)
        return shown(results)[:limit]

    def citing_page(self, cites_id: str, *, by_date: bool = False,
                    year_from: Optional[int] = None,
                    year_to: Optional[int] = None, courts=(),
                    start: int = 0, words: str = "",
                    quiet: bool = False) -> CitingPage:
        """A page of the cases citing the case Scholar lists under
        *cites_id* (see :func:`citing_url` for the options).  *quiet* is for
        one the reader did not ask for: no CAPTCHA is put to them for it.

        Raises when Scholar cannot be reached or answers with no results page
        (a challenge): an empty page is Scholar's answer that nothing cites
        the case — under those options — and is not to be confused with
        Scholar not answering."""
        url = citing_url(cites_id, by_date=by_date, year_from=year_from,
                         year_to=year_to, courts=courts, start=start,
                         words=words)
        if url is None:
            return CitingPage([], start=start, total=0)
        cached = self._citing_cache.get(url)
        if cached is not None:
            return cached
        print(f"[scholar] citing cases: {url}")
        resp = self._get(url, once=quiet, quiet=quiet)
        if not _RESULTS_PAGE_RE.search(resp.text):
            raise ScholarError("Google Scholar sent no results page")
        page = parse_citing_page(resp.text, start)
        self._citing_cache[url] = page
        self._learn(page.results)
        return page

    def find_citing_id(self, citation: str, case_name: str = "",
                       year: str = "") -> str:
        """The id Scholar lists the cases citing the case at *citation* under
        — read off the case's own "Cited by" link among the results for the
        citation, where Scholar shows a case it holds only the citation of as
        well as one it holds the opinion of.  *case_name* and *year* pick the
        case when several begin on the page (see :meth:`_pick_cited`).

        "" when no result is the case, or it shows no "Cited by" link
        (nothing Scholar holds cites it).  Raises when Scholar does not
        answer."""
        citation = (citation or "").strip()
        if not citation:
            return ""
        case_name = self._usable_name(case_name)
        year = str(year or "").strip()[:4]
        # A lookup of this citation earlier this session read the results
        # already (fetch_by_citation keeps those bearing it).
        bearing = self._cited_search_cache.get(citation) or []
        pick = self._pick_cited(bearing, case_name, year) if bearing else None
        if pick is None or not pick.cites_id:
            phrase = f'"{citation}"'
            url = f"{SCHOLAR_BASE}/scholar?q={quote_plus(phrase)}&as_sdt=4"
            print(f"[scholar] finding the citing list for {citation!r}: {url}")
            resp = self._get(url)
            if not _RESULTS_PAGE_RE.search(resp.text):
                raise ScholarError("Google Scholar sent no results page")
            bearing = [r for r in self._parse_results(resp.text, bare=True)
                       if bears_citation(r, citation)]
            pick = self._pick_cited(bearing, case_name, year)
        return pick.cites_id if pick is not None else ""

    @staticmethod
    def _db_summary_byline(hit: dict) -> str:
        """Build a Scholar-style byline ("410 U.S. 113 - Supreme Court, 1973")
        from an opinion-database summary, so the GUI helpers that parse a
        Scholar result's ``source`` recover the citation, court, and year for a
        database-sourced fallback result.  Only the unambiguous SCOTUS court id
        is mapped to a description; for other courts the byline carries just the
        citation and year, which is all the GUI needs to display the row."""
        cites = hit.get("cites") or ([hit["cite"]] if hit.get("cite") else [])
        court = (hit.get("court") or "").strip().lower()
        year = (hit.get("year") or "").strip()
        court_desc = "Supreme Court" if court == "scotus" else ""
        left = ", ".join(c for c in cites if c)
        right = ", ".join(p for p in (court_desc, year) if p)
        if left and right:
            return f"{left} - {right}"
        return left or right

    @staticmethod
    def _is_name_query(query: str) -> bool:
        """True when ``query`` is a party-name search rather than a Scholar id
        or a reporter citation — the case that benefits from fuzzy name
        ranking.  Mirrors :meth:`OpinionDB.find`'s own dispatch."""
        q = (query or "").strip()
        if not q or q.isdigit():
            return False
        return citations.find_case_citation(q, permissive=True) is None

    def _db_name_hits(self, query: str, limit: int) -> Optional[list[dict]]:
        """Database name candidates re-ranked by the injected name matcher, or
        ``None`` when no scorer is set / the query is not a name search (so the
        caller falls back to the exact :meth:`OpinionDB.find` dispatch).

        Casts a wide net with :meth:`OpinionDB.search_names` (any shared party
        token) and keeps those clearing ``self._name_min``, best first — the
        same name-closeness used to rank CourtListener/Scholar results, so a
        near-miss caption still surfaces from the local store."""
        if self._name_scorer is None or not self._is_name_query(query):
            return None
        try:
            cands = self._opinion_db.search_names(query, max(limit * 4, limit))
        except Exception as exc:
            print(f"[scholar] opinion-DB name search failed: {exc}")
            return None
        scored: list[tuple[float, dict]] = []
        for c in cands:
            try:
                s = self._name_scorer(query, c.get("name") or "")
            except Exception:
                s = 0.0
            if s >= self._name_min:
                scored.append((s, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [c for _s, c in scored]

    def _db_search_results(
        self, query: str, limit: int, courts=(),
    ) -> list["ScholarResult"]:
        """Search the local opinion database and adapt its hits into
        ``ScholarResult`` rows (the offline fallback for :meth:`search_cases`).

        Name queries are ranked with the injected name matcher (see
        :meth:`_db_name_hits`); Scholar-id and citation queries use the exact
        dispatch the "Find Opinion in Database" dialog uses.  Each hit's ``url``
        is a real ``scholar_case`` URL, so the caller's open path
        (``fetch_by_url``) serves the opinion straight from the database without
        a network round-trip."""
        if self._opinion_db is None:
            return []
        hits = self._db_name_hits(query, limit)
        if hits is None:
            try:
                hits = self._opinion_db.find(query)
            except Exception as exc:
                print(f"[scholar] opinion-DB search failed: {exc}")
                return []
        selected = {
            str(court).strip().lower() for court in (courts or ()) if court
        }
        if selected:
            hits = [
                hit for hit in hits
                if str(hit.get("court") or "").strip().lower() in selected
            ]
        out: list[ScholarResult] = []
        for hit in hits[:limit]:
            sid = hit.get("scholar_id") or ""
            url = hit.get("url") or ""
            if not url and sid:
                url = f"{SCHOLAR_BASE}/scholar_case?case={sid}"
            title = hit.get("name") or hit.get("cite") or sid
            out.append(
                ScholarResult(
                    title=title,
                    url=url,
                    source=self._db_summary_byline(hit),
                    snippet=str(hit.get("snippet") or ""),
                )
            )
        return out

    @staticmethod
    def _parse_results(html: str, bare: bool = False) -> list["ScholarResult"]:
        """Extract case-law rows from a Scholar results page.

        *bare* keeps the rows Scholar shows for a case it holds only the
        citation of — "[CITATION]", no opinion to link to, but often a
        "Cited by" list all the same — with an empty ``url``."""
        soup = BeautifulSoup(html, "html.parser")
        out: list[ScholarResult] = []
        seen: set[str] = set()
        for div in soup.find_all("div", class_="gs_r"):
            h3 = div.find("h3", class_="gs_rt")
            if not h3:
                continue
            a = h3.find("a", href=True)
            if a and "scholar_case" in a["href"]:
                href = a["href"]
                if href.startswith("/"):
                    href = SCHOLAR_BASE + href
                title = _WS_RE.sub(" ", a.get_text()).strip()
            elif a and _versions_link(div):
                # Linked to another source of the case — Burdick v. Takushi
                # to Cornell's — and listed where its citing cases put it;
                # opened, its versions page leads to Scholar's own copy
                # (see fetch_by_url).
                href = _versions_link(div)
                title = _WS_RE.sub(" ", a.get_text()).strip()
            elif bare:
                href = ""
                title = _bare_result_title(h3)
            else:
                continue
            gs_a = div.find("div", class_="gs_a")
            source = _WS_RE.sub(" ", gs_a.get_text()).strip() if gs_a else ""
            cited_by, cites_id = _cited_by_link(div)
            key = href or (f"cites:{cites_id}" if cites_id
                           else f"{title} ; {source}")
            if not title or key in seen:
                continue
            seen.add(key)
            rs = div.find("div", class_="gs_rs")
            snippet = _WS_RE.sub(" ", rs.get_text()).strip() if rs else ""
            out.append(ScholarResult(
                title=title,
                url=href,
                source=source,
                snippet=snippet,
                cited_by=cited_by,
                cites_id=cites_id,
            ))
        if not out:
            # Markup changed?  Fall back to bare scholar_case anchors.
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "scholar_case" not in href:
                    continue
                if href.startswith("/"):
                    href = SCHOLAR_BASE + href
                if href in seen:
                    continue
                seen.add(href)
                title = _WS_RE.sub(" ", a.get_text()).strip()
                if title:
                    out.append(ScholarResult(title=title, url=href))
        return out

    def get_cached(self, key: str) -> Optional[tuple[str, str]]:
        """Look up an arbitrary cache key; returns (url, opinion_html) or None.
        A copy Scholar may since have revised is checked first (see
        :meth:`current`)."""
        cached = self._cache_get(key)
        return self.current(cached) if cached else None

    def put_cached(self, key: str, url: str, html: str) -> None:
        """Store (url, opinion_html) under an arbitrary cache key."""
        self._cache_put(key, url, html)

    def fetch_by_url(self, url: str) -> Optional[tuple[str, str]]:
        """
        Fetch a scholar_case page directly by URL — e.g. a citation link
        embedded in another opinion's text.

        Returns (scholar_url, opinion_html) or None (see
        :meth:`last_fetch_absent`).  A "How cited" link (see
        :func:`is_how_cited_url`) is None at once: the page holds no opinion.
        """
        self._note_absent(False)
        if is_how_cited_url(url):
            self._note_absent(True)
            return None
        db_hit = self._db_by_url(url)
        if db_hit:
            return self.current(db_hit)

        key = f"url:{url}"
        cached = self._cache_get(key)
        if cached:
            print(f"[scholar] cache hit for {key!r}")
            cached = self.current(cached)
            self._store_opinion(*cached)  # back the cached opinion up in the DB
            return cached

        if is_versions_url(url):
            # A result linked to another source (see _versions_link): its
            # versions page names Scholar's own copy, which is what opens.
            own = self._own_version(url)
            if not own:
                self._note_absent(True)
                return None
            result = self.fetch_by_url(own)
            if result:
                self._cache_put(key, *result)
            return result

        result = self._fetch_case_page(url)
        if result:
            self._cache_put(key, *result)
        return result

    def _own_version(self, versions_url: str) -> str:
        """Scholar's own copy of a case, from its "All N versions" page
        (see :func:`scholar_version_url`): its URL, or "" where the page
        lists none or cannot be had.  Read once a session."""
        known = self.__dict__.setdefault("_own_versions", {})
        if versions_url not in known:
            print(f"[scholar] Scholar's own copy among {versions_url}")
            try:
                own = scholar_version_url(self._get(versions_url).text)
            except Exception as exc:
                print(f"[scholar] reading the versions failed: {exc}")
                return ""
            known[versions_url] = own
        return known[versions_url]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Opinion database (durable, searchable store; optional)
    # ------------------------------------------------------------------

    def current(self, stored: tuple[str, str]) -> tuple[str, str]:
        """*stored* — an opinion about to be served from the opinion
        database or the query cache — or, when that copy is one Scholar is
        still expected to revise (decided within the year and without a
        reporter's star pages: see :func:`opinion_db.awaiting_reporter_pages`),
        Scholar's current version of it, which then replaces the stored copy
        in both.  The stored copy is served as it is when Scholar is cooling
        down after a block, or when the one request made for the page fails.
        Each opinion is asked after once a session, and a newer version
        found is served for the rest of it."""
        url, html = stored
        try:
            from opinion_db import awaiting_reporter_pages, scholar_id_from_url
            sid = scholar_id_from_url(url or "")
            if not sid:
                return stored
            with self._checked_current_lock:
                if sid in self._checked_current:
                    return self._checked_current[sid] or stored
                self._checked_current[sid] = None
            if not awaiting_reporter_pages(html):
                return stored
        except Exception as exc:
            print(f"[scholar] checking the stored opinion failed: {exc}")
            return stored
        print(f"[scholar] stored opinion {sid} may have been revised — "
              "asking Scholar for its current version")
        absent = self.last_fetch_absent()
        fresh = self._fetch_case_page(url, once=True)
        self._note_absent(absent)   # a stored copy is no absent opinion
        if not fresh:
            print("[scholar] Scholar didn't answer — serving the stored copy")
            return stored
        new_html = fresh[1]
        if _opinion_substance(new_html) == _opinion_substance(html):
            print("[scholar] Scholar's version is unchanged")
            return stored
        with self._checked_current_lock:
            self._checked_current[sid] = (url, new_html)
        for key in self._cached_keys_for_opinion(url):
            self._cache_put(key, url, new_html)
        if self._opinion_db is not None:
            # Rewriting the database file takes seconds; the reader needn't
            # wait for it.
            update = threading.Thread(
                target=self._update_stored, args=(sid, url, new_html),
                daemon=True)
            self._db_updates.append(update)
            update.start()
        return (url, new_html)

    def _update_stored(self, sid: str, url: str, html: str) -> None:
        """Replace the opinion database's copy of *sid* with *html*."""
        try:
            if self._opinion_db.update_opinion(url, html):
                print(f"[scholar] updated stored opinion {sid} to "
                      "Scholar's current version")
        except Exception as exc:
            print(f"[scholar] opinion-DB update failed: {exc}")

    def _db_by_url(self, url: str) -> Optional[tuple[str, str]]:
        """(url, html) for this case from the opinion DB (matched on the Scholar
        ``case=`` id), or None — so an opinion already collected is served from
        the DB instead of being fetched again."""
        if self._opinion_db is None:
            return None
        try:
            rec = self._opinion_db.get_by_url(url)
            if rec and rec.get("html"):
                print(f"[scholar] opinion-DB hit for {rec.get('scholar_id')}")
                return (rec.get("url") or url, rec["html"])
        except Exception as exc:
            print(f"[scholar] opinion-DB lookup failed: {exc}")
        return None

    def _db_single(self, query: str) -> Optional[tuple[str, str]]:
        """(url, html) when the opinion DB holds **exactly one** opinion for
        this query (a citation or a party name), else None.  A unique hit is
        served straight from the DB without touching Scholar; an ambiguous one
        (two cases sharing a name or a reporter page) falls through so Scholar
        can disambiguate."""
        if self._opinion_db is None or not query:
            return None
        try:
            hits = self._opinion_db.find(query)
            if len(hits) == 1:
                rec = self._opinion_db.get_by_scholar_id(hits[0]["scholar_id"])
                if rec and rec.get("html"):
                    print(f"[scholar] opinion-DB unique hit for {query!r}")
                    return (rec.get("url") or "", rec["html"])
        except Exception as exc:
            print(f"[scholar] opinion-DB search failed: {exc}")
        return None

    def _db_cited(
        self, citation: str, case_name: str = "", year: str = "",
    ) -> tuple[Optional[tuple[str, str]], str]:
        """The opinion database's copy of the case at *citation*, with its
        :meth:`_verdict` against *case_name*, or ``(None, "")``.

        Without a name, :meth:`_db_single`'s rule: only an opinion that is
        alone at the citation.  With one, the stored opinion whose name best
        answers to it — so a database already holding both cases that begin
        on a page answers without the network — unless the name (and *year*)
        can't tell the best from the next, which Scholar is left to settle.
        A stored opinion naming another case entirely — the page-mate of the
        case wanted — is never returned."""
        if self._opinion_db is None or not citation:
            return None, ""
        if not case_name:
            one = self._db_single(citation)
            return (one, _NAME_MATCH) if one else (None, "")
        try:
            hits = self._opinion_db.find(citation)
            if not hits:
                return None, ""
            ranked = self._rank_named(
                hits, case_name, year,
                name_of=lambda h: h.get("name") or "",
                year_of=lambda h: str(h.get("year") or "")[:4],
            )
            score, year_hit, best = ranked[0]
            if len(ranked) > 1 and ranked[1][:2] == (score, year_hit):
                return None, ""  # the name doesn't choose — Scholar may
            verdict = self._verdict(score)
            if verdict == _NAME_OTHER:
                print(f"[scholar] opinion-DB holds {citation!r} only as "
                      f"{', '.join(repr(h.get('name')) for h in hits)} — "
                      f"not {case_name!r}")
                return None, ""
            rec = self._opinion_db.get_by_scholar_id(best["scholar_id"])
            if rec and rec.get("html"):
                print(f"[scholar] opinion-DB hit for {citation!r}: "
                      f"{best.get('name')!r} ({verdict})")
                return (rec.get("url") or "", rec["html"]), verdict
        except Exception as exc:
            print(f"[scholar] opinion-DB search failed: {exc}")
        return None, ""

    def _store_opinion(self, url: str, html: str) -> None:
        if self._opinion_db is None:
            return
        try:
            if self._opinion_db.add_opinion(url, html):
                print("[scholar] stored opinion in database")
        except Exception as exc:
            print(f"[scholar] opinion-DB store failed: {exc}")

    # ------------------------------------------------------------------
    # Fetch layer: browser persona, pacing, cooldown
    # ------------------------------------------------------------------

    def _persona(self) -> _Persona:
        return self._personas[self._persona_ix % len(self._personas)]

    def _build_session(self):
        """A fresh session wearing the current persona: curl_cffi impersonates
        the browser's TLS/HTTP2 fingerprint, the headers match its version,
        and the jar carries our persisted cookies plus whatever google.com
        cookies the user's Firefox holds (a returning-browser identity — and
        the CAPTCHA-exemption cookie once the user has cleared one)."""
        p = self._persona()
        if _curl_requests is not None and p.target:
            session = _curl_requests.Session(impersonate=p.target)
        else:
            session = requests.Session()
        session.headers.update({
            "User-Agent": p.ua,
            "Accept": _ACCEPT,
            "Accept-Language": p.accept_language,
        })
        # The reader's Chrome or Edge: its client hints too (curl_cffi's own
        # name another version, and macOS).
        session.headers.update(dict(p.headers))
        merged = dict(self._stored_cookies)
        merged.update(_browser_google_cookies())
        merged.update(dict(p.cookies))
        for name, value in merged.items():
            try:
                session.cookies.set(name, value, domain=".google.com")
            except Exception:
                pass
        return session

    def _load_state(self) -> dict:
        try:
            with open(_COOKIE_STORE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}               # none kept yet
        except Exception as exc:
            print(f"[scholar] reading the cookies kept: {exc}")
            return {}

    def _save_state(self) -> None:
        """Persist the working persona and the session's cookie jar, so the
        next run resumes as the same returning browser."""
        try:
            cookies = self._session.cookies.get_dict() if self._session is not None else {}
        except Exception:
            cookies = {}
        self._stored_cookies.update(cookies or {})
        remaining = self._blocked_until - time.monotonic()
        try:
            _COOKIE_STORE.parent.mkdir(parents=True, exist_ok=True)
            with open(_COOKIE_STORE, "w", encoding="utf-8") as fh:
                json.dump({
                    "persona": self._persona().target,
                    "cookies": self._stored_cookies,
                    "browser_failed": self._browser_failed,
                    "blocked_until_wall": (
                        time.time() + remaining if remaining > 0 else 0
                    ),
                    "paused_until_wall": self._paused_until_wall,
                    "browser_first_until_wall": self._browser_first_wall,
                    "quick_hop_off_until_wall": self._quick_hop_off_wall,
                }, fh)
        except Exception as exc:
            # persistence is best-effort
            print(f"[scholar] keeping the cookies: {exc}")

    def close(self) -> None:
        """Release the browsers the app started. Safe to call again on shutdown."""
        self._window_browser.close()
        browser, self._browser = self._browser, None
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass

    def close_cache(self) -> None:
        """Close the cache's database file, once the backfill has let go of
        it: SQLite crashes the process when a connection is closed while
        another thread is reading from it."""
        self._cache_closing.set()
        if self._opinion_db_backfill is not None:
            self._opinion_db_backfill.join()
        self._db.close()

    @staticmethod
    def _looks_blocked(resp) -> bool:
        """Google's bot challenge, including CAPTCHA pages served as HTTP 200.

        Scholar sometimes leaves the requested URL in place and serves its
        "unusual traffic" interstitial with a successful status.  Treating
        that as a results page skips the browser fallback and makes the
        caller report a misleading no-result answer.
        """
        try:
            final_url = str(getattr(resp, "url", "") or "")
        except Exception:
            final_url = ""
        if "/sorry/" in final_url or resp.status_code in (403, 429):
            return True
        try:
            body = str(getattr(resp, "text", "") or "")
        except Exception:
            body = ""
        return scholar_pages.is_challenge(final_url, body)

    def _throttle(self, *, direct: bool = False) -> bool:
        """Wait a full delay after the previous response, or a short one for
        a granted browser opinion fetch. Return whether it used a quick hop."""
        quick = self._take_quick_hop() and not direct
        with self._throttle_lock:
            now = time.monotonic()
            if quick:
                at = max(self._last_request, self._last_response) + (
                    _QUICK_HOP_DELAY * random.uniform(1.0, 1.2))
            else:
                last = max(self._last_request, self._last_response)
                at = last + self._delay * random.uniform(1.0, 1.5)
            at = max(at, now)
            self._last_request = at
        if at > now:
            time.sleep(at - now)
        if quick:
            print(f"[scholar] quick hop: opinion page "
                  f"{at - self._last_response:.1f}s after the last answer")
        return quick

    def grant_quick_hop(self) -> None:
        """Let the next browser opinion fetch go one second after
        Google last answered, rather than the usual three to four and a half.

        For opening a case: its search and then its opinion page, back to
        back.  Granted once per case opened, and spent by the first opinion
        page fetched, so everything else — a second search, a retry, another
        variant of the citation — keeps the usual pacing."""
        self._hop.granted = True

    def _take_quick_hop(self) -> bool:
        """Spend this thread's quick hop, if it holds one and is fetching an
        opinion page now (see _fetch_case_page)."""
        if not (getattr(self._hop, "granted", False)
                and getattr(self._hop, "page", False)):
            return False
        self._hop.granted = False
        return time.time() >= self._quick_hop_off_wall

    def _note_response(self) -> None:
        """Record when the previous attempt finished on either route."""
        with self._throttle_lock:
            self._last_response = max(self._last_response, time.monotonic())

    def _before_browser_retry(self) -> None:
        self._note_response()
        self._throttle()

    def _browser_usable(self) -> bool:
        """Whether the real Firefox can be asked: Selenium and Firefox both
        installed.  Once they are found missing, that is remembered."""
        if self._browser_dead:
            return False
        try:
            import scholar_browser
        except ImportError:
            self._browser_dead = True
            return False
        if not scholar_browser.available():
            self._browser_dead = True
            print("[scholar] real-Firefox fallback unavailable "
                  "(needs `pip install selenium` and Firefox)")
            return False
        return True

    def warm_browser(self) -> None:
        """Prepare the first usable browser in the reader's order (or the
        one the startup search found to answer) outside a search."""
        for route in self._route_order():
            if route == "builtin" and self._builtin_usable():
                return  # the built-in browser starts on the first actual lookup
            if self._blocked_until > time.monotonic() or self._pause_left():
                return
            if route == "extension":
                import scholar_extension
                if scholar_extension.warm():
                    return
            elif route == "firefox" and self._browser_usable():
                self._warm_firefox()
                return

    def _route_order(self) -> tuple:
        """The browsers in the order they are tried: the reader's
        (``routes``), or the one the startup search found (find_route)
        while the reader's order is still the one it was found for."""
        routes, order = self._learned_routes
        return order if order and routes == self.routes else self.routes

    def _learn_route_order(self, routes: tuple, found, failed: list) -> None:
        """Try *found* first, the browsers not yet known to fail next, and
        those that *failed* the startup search last (each in the reader's
        order, *routes*)."""
        order = tuple(([found] if found else [])
                      + [r for r in routes if r != found and r not in failed]
                      + [r for r in routes if r in failed and r != found])
        self._learned_routes = (routes, order) if order != routes else ((), ())

    def _forget_route_order(self, route: str) -> None:
        """*route* did not return a page.  If it is the browser the startup
        search put first, what that search found no longer holds: back to
        the reader's order."""
        routes, order = self._learned_routes
        if order and order[0] == route and routes == self.routes:
            self._learned_routes = ((), ())
            print(f"[scholar] {SCHOLAR_ROUTE_NAMES[route]} stopped answering: "
                  "back to the browser order in Settings")

    def find_route(self, query: str = "") -> Optional[str]:
        """Search Scholar's case law once as the app starts, through the
        browsers in the reader's order until one returns the page, and try
        that browser first from then on.  The reader's first search then
        goes straight to a browser that works, already started, rather than
        waiting for one to start and for those before it to fail.

        Nothing is put to the reader: a browser Google challenges or walls
        off is passed over, and moves behind those not known to fail, where
        a search of the reader's can still reach it (and its CAPTCHA).
        Chrome or Edge is started if need be, and sent the search as a quiet
        errand, which the extension closes rather than show (see
        :func:`scholar_extension.fetch_quietly`); an extension from before
        quiet errands is not sent it, and is trusted as before.  The search
        keeps Google's pacing, is not made while requests cool down, and
        gives way to the first page anything else asks for.

        Returns the browser that answered (or was started), or None."""
        routes = self.routes
        if not routes:
            return None
        if time.monotonic() < self._blocked_until or self._pause_left():
            print("[scholar] no startup search: Scholar requests are "
                  "cooling down")
            return None
        query = (query or random.choice(_ROUTE_TEST_QUERIES)).strip()
        url = (f"{SCHOLAR_BASE}/scholar?q={quote_plus(query)}"
               f"&as_sdt={scholar_jurisdiction_value()}")
        asked = self._asked
        found, failed, paced, stopped = None, [], False, False
        refused = False

        def give_way() -> bool:
            nonlocal stopped
            if self._asked == asked:
                return False
            print("[scholar] the startup search gives way to a lookup")
            stopped = True
            return True

        for route in routes:
            if give_way():
                break
            name = SCHOLAR_ROUTE_NAMES[route]
            if route == "extension":
                ready = self._ready_extension(give_way)
                if ready == "unusable":
                    continue
                if ready == "stopped":
                    break
                if ready != "quiet":
                    if ready == "old":
                        # It would show a CAPTCHA: started, and trusted.
                        print(f"[scholar] startup: {name} is ready; its "
                              "extension is too old to be sent the search "
                              "unseen (reload it: 1.5.4 on)")
                        found = route
                    else:
                        print(f"[scholar] startup: {name} could not be "
                              "started, or its extension never looked in")
                        failed.append(route)
                    self._learn_route_order(routes, found, failed)
                    if found:
                        break
                    continue
                fetch = self._extension_get_quietly
            else:
                # The built-in browser and Firefox as for a stored-copy
                # check: a CAPTCHA is not shown, and fails the browser.
                fetch = self._route_fetch(route, once=True)
                if not fetch:
                    continue
            with self._request_lock:
                if give_way():
                    break
                self._browser_first = True
                if not paced:
                    paced = True
                    self._throttle()
                print(f"[scholar] startup search for {query!r} through {name}")
                began = time.monotonic()
                try:
                    resp = fetch(url)
                except scholar_pages.Refused:
                    refused, resp = True, None
                except Exception as exc:
                    print(f"[scholar] {name} failed: {type(exc).__name__}")
                    resp = None
                finally:
                    self._note_response()
                if (resp is not None
                        and not scholar_pages.response_needs_browser(
                            url, resp.url or url, resp.text, resp.status_code)
                        and not scholar_pages.lists_no_cases(url, resp.text)):
                    found = route
                    self._mark_browser_working()
                    print(f"[scholar] startup: {name} answered in "
                          f"{time.monotonic() - began:.1f}s")
                    try:
                        results = self._parse_results(resp.text, bare=True)
                    except Exception as exc:
                        print(f"[scholar] reading a page of results: {exc}")
                        results = []
                    if any(r.url for r in results):
                        self._search_cache.setdefault((query, ()), results)
                else:
                    print(f"[scholar] startup: {name} did not return the page")
                    failed.append(route)
                # Before a lookup waiting on the lock goes through them.
                self._learn_route_order(routes, found, failed)
            if found:
                break
        if not found and not stopped:
            # No browser answered, with every one asked: none is put before
            # another, and the reader's searches go as they would have.
            self._learned_routes = ((), ())
            print("[scholar] startup: no browser returned the page; "
                  "the reader's searches will show any CAPTCHA")
            if refused:
                self._note_refused()
        if self._learned_routes[1]:
            print("[scholar] browsers now tried in this order: " + ", then ".join(
                SCHOLAR_ROUTE_NAMES[r] for r in self._learned_routes[1]))
        return found

    def _ready_extension(self, give_way) -> str:
        """Chrome or Edge made ready for the startup search: started if
        need be, and its extension waited for.  "quiet" when the extension
        is listening and takes quiet errands; "old" when it listens but
        would show a CAPTCHA; "failed" when the browser could not be started
        or its extension never looked in; "unusable" with no extension to
        ask; "stopped" when *give_way* says a lookup came first."""
        if not self._extension_usable():
            return "unusable"
        import scholar_extension
        if not scholar_extension.listening():
            if not scholar_extension.warm():
                return "failed"
            # A browser just started, or one whose extension it had put to
            # sleep, looks in within half a minute.
            deadline = time.monotonic() + _EXTENSION_WAKE
            while not scholar_extension.listening():
                if give_way():
                    return "stopped"
                if time.monotonic() >= deadline:
                    return "failed"
                time.sleep(0.25)
        return "quiet" if scholar_extension.listening(quiet=True) else "old"

    def _extension_get_quietly(self, url: str):
        """Fetch *url* in Chrome or Edge with nothing shown to the reader
        (:func:`scholar_extension.fetch_quietly`), and wear that browser's
        identity after, as :meth:`_extension_get` does."""
        import scholar_extension
        got = scholar_extension.fetch_quietly(url)
        if got is None:
            return None
        self._adopt_browser_identity()
        return _BrowserResponse(*got)

    def _warm_firefox(self) -> None:
        import scholar_browser
        with self._browser_lock:
            if time.monotonic() < self._firefox_retry_after:
                return
            if self._browser is None:
                self._browser = scholar_browser.ScholarBrowser(before_retry=self._before_browser_retry)
            try:
                self._browser.warm()
            except scholar_browser.BrowserUnavailable:
                self._firefox_retry_after = time.monotonic() + _BLOCK_COOLDOWN
                raise

    def _builtin_usable(self) -> bool:
        """Whether the built-in browser can be asked: its Qt runtime is
        installed, and it has not failed in the last few minutes."""
        return (time.monotonic() >= self._window_retry_after
                and scholar_window.available())

    def _builtin_get(self, url: str, solve: bool = True):
        """Fetch *url* in the app's built-in browser (:mod:`scholar_window`),
        which comes into sight only to put a CAPTCHA to the reader.  Returns a
        :class:`_BrowserResponse`, or ``None`` when it could not start or did
        not return the page: a wall with no CAPTCHA to answer (Google's
        sign-in), or a CAPTCHA closed or left unanswered.  It is then passed
        over for a few minutes, as Firefox and the extension are after an
        unanswered CAPTCHA, rather than asked again on every lookup.  Google's
        refusal of the network is raised (``scholar_pages.Refused``), as by
        every route."""
        import scholar_browser
        try:
            html, final_url = self._window_browser.fetch(
                url, solve=solve, on_step=scholar_browser.on_step)
        except scholar_window.Unavailable as exc:
            print(f"[scholar] built-in browser unavailable: {exc}")
            self._window_retry_after = time.monotonic() + _BLOCK_COOLDOWN
            return None
        except scholar_window.NoPage as exc:
            print(f"[scholar] built-in browser: {exc}")
            if solve:
                self._window_retry_after = time.monotonic() + _BLOCK_COOLDOWN
            return None
        return _BrowserResponse(html, final_url)

    def _route_fetch(self, route: str, once: bool, quiet: bool = False):
        """How *route* fetches a page now: None when it cannot, False when it
        is usable but sits this request out.  A stored-copy check (*once*)
        puts no CAPTCHA to the reader, and so does not use the extension,
        which may show one — unless it is *quiet*, when an extension that
        takes errands it closes rather than show is sent it as one."""
        if route == "builtin" and self._builtin_usable():
            return lambda url: self._builtin_get(url, solve=not once)
        if route == "extension" and self._extension_usable():
            if quiet:
                import scholar_extension
                return (scholar_extension.listening(quiet=True)
                        and self._extension_get_quietly)
            return not once and self._extension_get
        if route == "firefox" and self._browser_usable():
            return lambda url: self._browser_get(url, solve=not once)
        return None

    def _browser_get(self, url: str, solve: bool = True):
        """Fetch *url* through the user's real Firefox (:mod:`scholar_browser`)
        — a genuine Gecko TLS handshake plus their google.com cookies, the one
        combination that beats a hard IP flag on the search endpoint.  Should
        Google challenge that too, *solve* opens a Firefox window on the
        CAPTCHA for the user to answer and waits for them.  Returns a
        :class:`_BrowserResponse`, or ``None`` when the browser is unavailable
        or the challenge stands (so the caller falls back further)."""
        if not self._browser_usable():
            return None
        import scholar_browser
        try:
            with self._browser_lock:
                if time.monotonic() < self._firefox_retry_after:
                    return None
                if self._browser is None:
                    self._browser = scholar_browser.ScholarBrowser(before_retry=self._before_browser_retry)
                html, final_url = self._browser.fetch(url, solve=solve)
            return _BrowserResponse(html, final_url)
        except scholar_pages.Refused:
            raise
        except scholar_browser.BrowserBlocked:
            print("[scholar] real Firefox was also challenged"
                  + (" and the CAPTCHA went unanswered" if solve else ""))
            return None
        except scholar_browser.BrowserUnavailable as exc:
            print(f"[scholar] real-Firefox fallback unavailable: {exc}")
            self._browser_dead = True
            return None
        except Exception as exc:
            print(f"[scholar] real-Firefox fetch failed: {exc}")
            return None

    def _extension_usable(self) -> bool:
        """Whether a challenge can be put to the reader in Chrome or Edge,
        where the GetCases extension is (:mod:`scholar_extension`)."""
        try:
            import scholar_extension
            return scholar_extension.available()
        except Exception:
            return False

    def _extension_get(self, url: str):
        """Fetch *url* in Chrome or Edge and return the extension's page.

        The browser session retains any clearance from a check. The extension
        also shares cookies and headers that the fetcher can keep for reuse.
        """
        import scholar_extension
        got = scholar_extension.fetch(url)
        if got is None:
            return None
        html, final_url = got
        self._adopt_browser_identity()
        return _BrowserResponse(html, final_url)

    def _adopt_browser_identity(self) -> None:
        """Wear the identity of the reader's Chrome or Edge, as the extension
        last handed it over: Chrome's fingerprint, the browser's own
        User-Agent and client hints, and Google's cookies from it -- put
        first, so the next request goes out as the browser that answered the
        CAPTCHA.  The hidden Firefox, if one is used, starts with the
        cookies too."""
        import scholar_extension
        ident = scholar_extension.identity()
        if (ident is None or _curl_requests is None
                or ident.obtained <= self._browser_identity_applied_at):
            return
        chrome = sorted((t for t in _available_targets()
                         if re.fullmatch(r"chrome\d+", str(t))),
                        key=lambda t: int(str(t)[6:]))
        if not chrome:
            return
        persona = _Persona(
            str(chrome[-1]), ident.user_agent,
            ident.headers.get("accept-language", "en-US,en;q=0.9"),
            headers=tuple(sorted((k, v) for k, v in ident.headers.items()
                                 if k != "accept-language")),
            cookies=tuple(sorted(ident.cookies.items())))
        self._personas = [persona] + [p for p in self._personas
                                      if not p.cookies]
        self._persona_ix = 0
        self._session = self._build_session()
        self._browser_identity_applied_at = ident.obtained
        if self._browser is not None:
            self._browser._earned = [
                {"name": name, "value": value, "domain": ".google.com",
                 "path": "/", "secure": True}
                for name, value in ident.cookies.items()]
        print(f"[scholar] received Scholar cookies and headers from {ident.browser}")

    def _get(self, url: str, referer: str = "", once: bool = False,
             quiet: bool = False):
        if getattr(self._miss, "unseen", False):
            once = quiet = True
        # Multiple workers can ask for a URL before any of them has cached it.
        # Keep stored-copy checks separate because they cannot prompt the user.
        key = (url, "quiet" if quiet else once)
        with self._pending_lock:
            self._asked += 1
            pending = self._pending_requests.get(key)
            owner = pending is None
            if owner:
                pending = self._pending_requests[key] = Future()
        if not owner:
            self._take_quick_hop()
            return pending.result()
        try:
            with self._request_lock:
                response = self._get_serialized(url, referer, once, quiet)
            pending.set_result(response)
            return response
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with self._pending_lock:
                del self._pending_requests[key]

    def _get_serialized(self, url: str, referer: str, once: bool,
                        quiet: bool = False):
        """Fetch through the browsers, in the reader's order (``routes``),
        or with the browser the startup search found to answer first
        (:meth:`find_route`) until that one fails.

        Each browser puts a CAPTCHA to the reader and waits for it to be
        answered.  One that fails (it cannot start, Google walls it off with
        no CAPTCHA to answer, the reader closes the CAPTCHA unanswered, or a
        case-law search comes back without a case on it) passes the page on
        to the next; the cooldown begins only when all of them have failed.
        Once they all have, the request is given up: its follow-ups
        (:meth:`following_up`) fail at once, however long after, and other
        lookups wait out the cooldown — unless the reader has made a new
        request since (:meth:`new_request`), which tries the browsers again.
        Google's flat refusal of the network is counted apart: three lookups
        in a row meeting one, and nothing is asked for an hour, new request
        or not (:meth:`_note_refused`).
        Direct requests serve installations without a browser route.  A
        stored-copy check (*once*) skips CAPTCHA prompts and retries;
        a *quiet* one may go through Chrome or Edge too, unseen.
        """
        self._keep_pause(once)
        now = time.monotonic()
        if not once and self._browser_failed:
            # Every browser failed a request.  What follows from it — a
            # retry, a parallel citation — gives up; a new request of the
            # reader's tries them again.
            if self.following_up_now():
                raise ScholarError(
                    "every browser failed this request: given up")
            if self._request_serial != self._failed_serial:
                print("[scholar] a new request: trying the browsers again")
            elif now < self._blocked_until:
                raise ScholarError(
                    f"blocked (cooling down {int(self._blocked_until - now)}s)")
        elif once and now < self._blocked_until:
            raise ScholarError(
                f"blocked (cooling down {int(self._blocked_until - now)}s)")

        answered = self._caseless_answers.get(url)
        if answered is not None:
            if now - answered[0] < _CASELESS_TTL:
                print("[scholar] every browser was shown no case for this "
                      "search just now: Scholar's answer")
                return answered[1]
            del self._caseless_answers[url]

        tried = refused = False
        caseless = None
        for route in self._route_order():
            fetch = self._route_fetch(route, once, quiet)
            if fetch is None:
                continue
            # A usable browser keeps Scholar off the direct route, even when
            # it sits this request out.
            self._browser_first = True
            if fetch is False:
                continue
            if not tried:
                # Pace the lookup once. Each fallback is a different browser's
                # first attempt at this URL. Retries inside Firefox pace
                # themselves.
                tried = True
                self._throttle()
            name = SCHOLAR_ROUTE_NAMES[route]
            print(f"[scholar] using {name}")
            try:
                resp = fetch(url)
            except scholar_pages.Refused:
                refused, resp = True, None
            except Exception as exc:
                print(f"[scholar] {name} failed: {type(exc).__name__}")
                resp = None
            finally:
                self._note_response()
            if resp is None or scholar_pages.response_needs_browser(
                    url, resp.url or url, resp.text, resp.status_code):
                print(f"[scholar] {name} did not return the page")
                self._forget_route_order(route)
                continue
            if scholar_pages.lists_no_cases(url, resp.text):
                # Usually a browser Scholar shows no case law to — not the
                # search's answer; another browser may be shown it.
                print(f"[scholar] {name} was shown no case law")
                caseless = caseless or resp
                continue
            self._mark_browser_working()
            return resp
        if caseless is not None:
            # Every browser that answered was shown no case: Scholar's answer,
            # which asking again soon — a retry, the same citation followed
            # again — would only take every browser through again to hear.
            self._mark_browser_working()
            if len(self._caseless_answers) >= 64:
                self._caseless_answers.clear()
            self._caseless_answers[url] = (time.monotonic(), caseless)
            return caseless
        if not self._browser_first:
            print("[scholar] using direct requests (no browser available)")
            return self._get_direct(url, referer, once)
        if refused:
            self._note_refused()
        if once:
            raise ScholarError("the browser didn't return the page")
        self._browser_failed = True
        self._failed_serial = self._request_serial
        self._blocked_until = max(self._blocked_until,
                                  time.monotonic() + _BLOCK_COOLDOWN)
        self._save_state()
        if refused:
            self._tell_blocked()
            raise ScholarError("Google is blocking this network")
        print(_CAPTCHA_UNANSWERED_TIP)
        raise ScholarError("Scholar browser request blocked or unavailable")

    def _get_direct(self, url: str, referer: str, once: bool):
        """Send one direct attempt, following only ordinary Scholar redirects."""
        headers = {"Referer": referer} if referer else {}
        target = url
        for hop in range(_MAX_DIRECT_REDIRECTS + 1):
            remaining = self._blocked_until - time.monotonic()
            if remaining > 0:
                raise ScholarError(f"blocked (cooling down {math.ceil(remaining)}s)")
            self._throttle(direct=True)
            if self._browser_first:
                raise ScholarError("Scholar now uses the browser route")
            try:
                if self._session is None:
                    self._session = self._build_session()
                resp = self._session.get(target, headers=headers, timeout=20,
                                         allow_redirects=False)
            finally:
                self._note_response()

            status = resp.status_code
            response_headers = getattr(resp, "headers", None) or {}
            delay = _retry_after_seconds(response_headers.get("Retry-After", "") or "")
            blocked = scholar_pages.response_needs_browser(
                url, getattr(resp, "url", "") or target,
                getattr(resp, "text", "") or "", status)
            redirect = ""
            if status in _DIRECT_REDIRECTS:
                location = response_headers.get("Location", "")
                if location:
                    try:
                        redirect = urljoin(target, location)
                        parts = urlparse(redirect)
                        if (parts.scheme != "https"
                                or parts.hostname != "scholar.google.com"
                                or parts.port not in (None, 443)
                                or parts.username or parts.password
                                or scholar_pages.is_challenge(redirect, "")):
                            redirect = ""
                    except ValueError:
                        redirect = ""
                blocked = blocked or not redirect

            if blocked or (status >= 300 and delay > 0):
                self._browser_failed = False
                if blocked:
                    delay = max(_BLOCK_COOLDOWN, delay)
                self._blocked_until = max(self._blocked_until, time.monotonic() + delay)
                self._save_state()
                print(f"[scholar] direct requests paused for {math.ceil(delay)}s (HTTP {status})")
                if blocked:
                    print(_CAPTCHA_TIP)
                # With no browser to answer a CAPTCHA in, one is a refusal too.
                if status in (403, 429) or scholar_pages.is_challenge(
                        response_headers.get("Location", "")
                        or getattr(resp, "url", "") or "",
                        getattr(resp, "text", "") or ""):
                    self._note_refused()
                    if not once:
                        self._tell_blocked()
                raise ScholarError(f"HTTP {status} blocked or deferred for {math.ceil(delay)}s")
            if redirect and not once and hop < _MAX_DIRECT_REDIRECTS:
                target = redirect
                continue
            if 300 <= status < 400:
                raise ScholarError(f"HTTP {status} redirect")
            resp.raise_for_status()
            self._refusals = 0
            self._told_blocked = False
            self._save_state()
            return resp

    def _mark_browser_working(self) -> None:
        """Clear the cooldown and remember the browser route on relaunch."""
        self._refusals = 0
        self._told_blocked = False
        self._browser_first = True
        self._blocked_until = 0.0
        self._browser_failed = False
        self._browser_first_wall = time.time() + _BROWSER_FIRST_TTL
        self._save_state()

    def _matching_case_url(
        self, html: str, citation: str, case_name: str = "", year: str = "",
    ) -> Optional[str]:
        """The scholar_case URL of the result on a results page that itself
        bears *citation* (title or byline — see ``bears_citation``) and, when
        several do, best answers to *case_name* and *year* (see
        :meth:`_pick_cited`); None when no result is verifiably the cited
        case."""
        pick = self._pick_cited(
            self._cited_results(html, citation),
            self._usable_name(case_name), str(year or "")[:4])
        if pick is None:
            return None
        print(f"[scholar] found case url: {pick.url} ({pick.title!r})")
        return pick.url

    def _cited_results(self, html: str, citation: str) -> list[ScholarResult]:
        """The results on a results page that bear *citation* themselves, in
        Scholar's order — more than one when several cases begin on the cited
        page (or Scholar lists one case twice)."""
        return [r for r in self._parse_results(html)
                if bears_citation(r, citation)]

    def _pick_cited(
        self, bearing: list[ScholarResult], case_name: str = "",
        year: str = "",
    ) -> Optional[ScholarResult]:
        """The cited case among *bearing* — results that each bear the cited
        citation, in Scholar's order.

        With one, that one; with several, the one whose title best answers to
        *case_name*, the decision *year* breaking a tie, Scholar's order the
        next.  Without a name or year to go on, Scholar's first, as before.
        None when nothing bears the citation, or when the name matches no
        side of any of them: then Scholar lists only other cases at that page
        — not the one wanted — and the caller does better to look elsewhere
        than to open a stranger."""
        if not bearing:
            return None
        if not case_name and not year:
            return bearing[0]
        ranked = self._rank_named(
            bearing, case_name, year,
            name_of=lambda r: r.title, year_of=lambda r: _byline_year(r.source),
        )
        score, _year_hit, best = ranked[0]
        if case_name and self._verdict(score) == _NAME_OTHER:
            print(f"[scholar] no result at this citation is {case_name!r}: "
                  + "; ".join(repr(r.title) for r in bearing))
            return None
        if len(bearing) > 1:
            print(f"[scholar] {len(bearing)} results bear this citation; "
                  f"{best.title!r} best answers to {case_name or year!r}")
        return best

    def _rank_named(self, cands: list, case_name: str, year: str, *,
                    name_of, year_of) -> list[tuple[float, bool, object]]:
        """*cands* as ``(name score, year matches, candidate)``, best first:
        by how closely ``name_of(candidate)`` answers to *case_name*, then by
        whether ``year_of(candidate)`` is *year*, then in the order given."""
        year = str(year or "")[:4]
        scored = []
        for i, cand in enumerate(cands):
            score = (self._name_closeness(case_name, name_of(cand) or "")
                     if case_name else 0.0)
            year_hit = bool(year) and year_of(cand) == year
            scored.append((score, year_hit, -i, cand))
        scored.sort(key=lambda t: t[:3], reverse=True)
        return [(score, year_hit, cand) for score, year_hit, _i, cand in scored]

    def _name_closeness(self, case_name: str, caption: str) -> float:
        """How closely *caption* — a result's title, an opinion's caption, a
        stored record's name — answers to *case_name*, 0..1.  Scored by the
        injected name scorer (else :func:`_party_overlap_score`) on the names
        as written and on their Bluebook short forms (see
        :func:`_name_variants`), the best of them counting."""
        if not (case_name or "").strip() or not (caption or "").strip():
            return 0.0
        scorer = self._name_scorer or _party_overlap_score
        best = 0.0
        for query, cand in zip(_name_variants(case_name),
                               _name_variants(caption)):
            if not query or not cand:
                continue
            try:
                best = max(best, float(scorer(query, cand) or 0.0))
            except Exception:
                continue
        return best

    def _usable_name(self, case_name: str) -> str:
        """*case_name* with its spacing tidied — or "" when there is nothing in
        it to tell one case from another ("In re", "et al."): a name that
        cannot even answer to itself would only turn every result away."""
        name = _WS_RE.sub(" ", case_name or "").strip()
        if name and self._name_closeness(name, name) <= 0:
            return ""
        return name

    @staticmethod
    def _verdict(score: float) -> str:
        """How surely a caption scoring *score* is the named case: a match
        (served as is), in doubt (only one side of the name answers — kept as
        a fallback), or another case (no side answers)."""
        if score >= _NAME_CONFIRM:
            return _NAME_MATCH
        return _NAME_DOUBT if score > 0 else _NAME_OTHER

    def _caption_verdict(self, case_name: str, html: str) -> str:
        """:meth:`_verdict` for an opinion page against *case_name* — a match
        when there is no name to check.  A page whose caption can't be read
        is in doubt: nothing says it is another case, nothing that it isn't."""
        if not case_name:
            return _NAME_MATCH
        caption = opinion_caption(html)
        if not caption:
            return _NAME_DOUBT
        return self._verdict(self._name_closeness(case_name, caption))

    @staticmethod
    def _named_cite_key(citation: str, case_name: str) -> str:
        """The cache key for the case *case_name* names at *citation* — where
        a lookup that had to choose among cases sharing the page keeps its
        pick — or "" without a name."""
        words = re.findall(
            r"[a-z0-9]+", _APOSTROPHE_RE.sub("", (case_name or "").lower()))
        if not words:
            return ""
        return f"cite2:{citation.strip()} | {' '.join(words)}"

    def _cached_cited(
        self, citation: str, case_name: str,
    ) -> tuple[Optional[tuple[str, str]], str]:
        """The cached copy for *citation* with its :meth:`_verdict` against
        *case_name*: the pick made under this very name (a match by
        construction), else the citation's own copy, checked against the
        name — so a page-mate cached by an earlier lookup is not served for
        the case named now.  ``(None, "")`` when nothing is cached."""
        named_key = self._named_cite_key(citation, case_name)
        if named_key:
            cached = self._cache_get(named_key)
            if cached:
                print(f"[scholar] cache hit for {named_key!r}")
                return cached, _NAME_MATCH
        key = f"cite2:{citation}"
        cached = self._cache_get(key)
        if not cached:
            return None, ""
        verdict = self._caption_verdict(case_name, cached[1])
        if verdict == _NAME_MATCH:
            print(f"[scholar] cache hit for {key!r}")
        else:
            print(f"[scholar] cached copy for {key!r} "
                  f"({opinion_caption(cached[1])!r}) may not be "
                  f"{case_name!r} — asking Scholar")
        return cached, verdict

    def _matching_name_url(self, html: str, case_name: str) -> Optional[str]:
        """The scholar_case URL of the first result on a results page whose
        title matches *case_name* (via the injected fuzzy scorer when one is
        set, else a token-overlap test), or None."""
        for r in self._parse_results(html):
            title = (r.title or "").strip()
            if not title:
                continue
            if self._name_scorer is not None:
                if self._name_scorer(case_name, title) >= self._name_min:
                    print(f"[scholar] found case url: {r.url} ({title!r})")
                    return r.url
                continue
            qt = _name_tokens(case_name)
            if qt and len(qt & _name_tokens(title)) / len(qt) >= 0.6:
                print(f"[scholar] found case url: {r.url} ({title!r})")
                return r.url
        return None

    def _fetch_case_page(self, url: str,
                         once: bool = False) -> Optional[tuple[str, str]]:
        """Fetch a scholar_case page and extract the opinion HTML.  *once*:
        one attempt, the page not stored (see :meth:`_get`, :meth:`current`)."""
        print(f"[scholar] fetching case page {url}")
        self._note_absent(False)
        # An opinion page: what a quick hop granted this thread may be spent
        # on (see grant_quick_hop).
        self._hop.page = True
        try:
            # A browser reaches a case page from a results page — send that
            # Referer when we have one.
            resp = (self._get(url, referer=self._last_search_url, once=True)
                    if once else
                    self._get(url, referer=self._last_search_url))
        except Exception as exc:
            print(f"[scholar] case page request failed: {exc}")
            # A page Scholar says is not there is an answer; a block or a
            # timeout is not.
            self._note_absent(_http_status(exc) == 404)
            return None
        finally:
            self._hop.page = False

        soup = BeautifulSoup(resp.text, "html.parser")
        # Primary location Google uses for the opinion body
        opinion_div = soup.find(id="gs_opinion") or soup.find(
            "div", class_="gs_opinion"
        )
        if not opinion_div:
            if soup.find(id="gs_howcited_ccl") is not None:
                # Scholar knows the case only from the opinions citing it.
                print("[scholar] a \"How cited\" page — no opinion text")
                self._note_absent(True)
            else:
                print("[scholar] #gs_opinion div not found on page")
            return None

        html = str(opinion_div)
        print(f"[scholar] extracted {len(html):,} chars of opinion HTML")
        if self.numbers is not None:
            self.numbers.learn_page(html)
        if not once:
            self._store_opinion(url, html)
        return (url, html)

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------

    def _cached_keys_for_opinion(self, url: str) -> list[str]:
        """Every query-cache key whose stored opinion is the scholar_case at
        *url* (matched on the ``case=`` id)."""
        from opinion_db import scholar_id_from_url
        sid = scholar_id_from_url(url or "")
        if not sid:
            return []
        rows = self._db.execute(
            "SELECT cache_key, case_url FROM opinions"
        ).fetchall()
        return [k for k, u in rows
                if u and scholar_id_from_url(u) == sid]

    def purge_cached_opinion(self, url: str) -> int:
        """Drop every query-cache row holding this opinion, so a deleted
        opinion can't be resurrected from the cache — after this, only a
        fresh Google Scholar fetch brings it back.  Returns rows removed."""
        keys = self._cached_keys_for_opinion(url)
        if keys:
            self._db.executemany(
                "DELETE FROM opinions WHERE cache_key=?",
                [(k,) for k in keys],
            )
            self._db.commit()
        return len(keys)

    def refetch_by_url(self, url: str) -> Optional[tuple[str, str]]:
        """Fetch a scholar_case page straight from Google Scholar, bypassing
        the opinion database and the query cache — Refresh uses this to pick
        up a newer version of an opinion (say, reporter pagination added to
        a recent case).  On success every query-cache row holding the old
        copy is updated to the fresh one.  The opinion database is NOT
        updated here (add_opinion de-dupes); the caller replaces its record.
        """
        result = self._fetch_case_page(url)
        if result:
            new_url, html = result
            for key in self._cached_keys_for_opinion(url):
                self._cache_put(key, new_url, html)
            from opinion_db import scholar_id_from_url
            sid = scholar_id_from_url(url or "")
            if sid:
                # What current serves for the rest of the session.
                with self._checked_current_lock:
                    self._checked_current[sid] = result
        return result

    def _cache_get(self, key: str) -> Optional[tuple[str, str]]:
        row = self._db.execute(
            "SELECT case_url, html FROM opinions "
            "WHERE cache_key=? AND html IS NOT NULL AND html != ''",
            (key,),
        ).fetchone()
        return row  # (url, html) or None

    def _cache_put(self, key: str, url: str, html: str) -> None:
        self._cache_put_keys([key], url, html)

    def _cache_put_keys(self, keys: list[str], url: str, html: str) -> None:
        """Store (url, html) under each of *keys*, parsing the opinion once."""
        keys = [k for k in keys if k]
        if not keys:
            return
        text = blocks_to_text(parse_opinion_blocks(html))
        now = time.time()
        self._db.executemany(
            "INSERT OR REPLACE INTO opinions "
            "(cache_key, case_url, text, html, fetched_at) VALUES (?, ?, ?, ?, ?)",
            [(k, url, text, html, now) for k in keys],
        )
        self._db.commit()


if __name__ == "__main__":  # pragma: no cover - offline smoke test
    import sys

    failures: list[str] = []

    def check(cond: bool, msg: str) -> None:
        if not cond:
            failures.append(msg)
        print(("ok   " if cond else "FAIL ") + msg)

    # --- browser personas & block handling (offline) ---
    from types import SimpleNamespace

    personas = _build_personas()
    check(bool(personas), f"personas built: {[p.target for p in personas]}")
    if _curl_requests is not None:
        check(all(p.target for p in personas),
              "every persona impersonates a real browser")
        family = {"chrome": "Chrome/", "firefox": "Firefox/",
                  "safari": "Safari/", "edge": "Edg/"}
        ok_ua = all(
            family[re.match(r"[a-z]+", p.target).group(0)] in p.ua
            for p in personas
        )
        check(ok_ua, "each persona's UA matches its TLS fingerprint family")

    def fake(status=200, url="https://scholar.google.com/scholar?q=x"):
        return SimpleNamespace(status_code=status, url=url)

    lb = GoogleScholarFetcher._looks_blocked
    check(not lb(fake(200)), "200 results page is not a block")
    check(lb(fake(429)), "429 is a block")
    check(lb(fake(403)), "403 is a block")
    check(lb(fake(200, "https://www.google.com/sorry/index?continue=x")),
          "/sorry/ redirect is a block even at 200")

    ck = _browser_google_cookies()
    check(isinstance(ck, dict) and not any(k.startswith("__Host-") for k in ck),
          f"browser cookies readable ({len(ck)}) and __Host-* filtered")

    # The first refusal pauses subsequent direct requests.
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _td:
        f = GoogleScholarFetcher(cache_path=Path(_td) / "t.db", delay=0)
        f._browser_dead = True  # don't launch Firefox in the offline test
        f._browser_first = False
        f._blocked_until = 0.0
        f._save_state = lambda: None  # keep the live app's state untouched
        calls = {"n": 0}

        class _StubSession:
            headers: dict = {}
            cookies = SimpleNamespace(
                set=lambda *a, **k: None, get_dict=lambda: {})

            def get(self, url, **kw):
                calls["n"] += 1
                return fake(429)

        f._session = _StubSession()
        try:
            f._get("https://scholar.google.com/scholar?q=test")
            check(False, "blocked _get should raise")
        except ScholarError as exc:
            check("blocked" in str(exc), f"first refusal raises: {exc}")
        check(calls["n"] == 1, f"one direct attempt ({calls['n']})")
        before = calls["n"]
        try:
            f._get("https://scholar.google.com/scholar?q=test")
            check(False, "cooldown _get should raise")
        except ScholarError as exc:
            check("cooling down" in str(exc), f"cooldown fails fast: {exc}")
        check(calls["n"] == before, "cooldown makes no network attempts")
        f.close_cache()

    # CourtListener marks reporter page breaks with
    # <span class="star-pagination">*N</span>, sometimes twice in a row.
    # parse_opinion_blocks should turn those into page markers (de-duped) so a
    # combined CourtListener opinion reads like a Google Scholar one.
    cl_html = (
        "<div><center>505 U.S. 1003</center>"
        '<p><span class="star-pagination">*1005</span> '
        '<span class="star-pagination">*1005</span> '
        "Scalia, J., delivered the opinion of the Court.</p>"
        '<p>Coastal land at issue, <span class="star-pagination">*1007</span> '
        "in South Carolina.</p></div>"
    )
    blocks = parse_opinion_blocks(cl_html)
    pages = [s.text for b in blocks for s in b.spans if s.pagenum]
    check(pages == ["*1005", "*1007"],
          f"star-pagination -> page markers, de-duped: {pages}")
    # The markers are flagged pagenum (rendered into the gutter); the body
    # prose — the spans the main text flow uses — is intact without them.
    prose = "".join(
        s.text for b in blocks for s in b.spans if not s.pagenum
    )
    check("*1005" not in prose and "*1007" not in prose,
          "page markers are page spans, separate from the prose flow")
    check("Scalia, J., delivered the opinion of the Court." in prose,
          "surrounding prose preserved")

    # Scholar's own gsl_pagenum markers must still work (no regression).
    sch_html = (
        '<div id="gs_opinion"><p>Before '
        '<a class="gsl_pagenum2" href="#">*152</a> after.</p></div>'
    )
    spages = [s.text for b in parse_opinion_blocks(sch_html)
              for s in b.spans if s.pagenum]
    check(spages == ["*152"], f"Scholar gsl_pagenum still works: {spages}")

    # Stored Scholar pages can begin with an escaped internal marker like
    # "&lt;179928" before the caption.  It is not part of the opinion.
    noisy_html = (
        '<div id="gs_opinion"><html><head>&lt;179928\r\n\r\n'
        '<center><h3 id="gsl_case_name">TRUMP,<br/>v.<br/>COOK</h3></center>'
        '<p>ON APPLICATION FOR STAY.</p></head></html></div>'
    )
    noisy_blocks = parse_opinion_blocks(noisy_html)
    noisy_texts = [b.text().strip() for b in noisy_blocks[:3]]
    check(noisy_texts and noisy_texts[0].startswith("TRUMP"),
          f"leading Scholar control marker dropped: {noisy_texts}")

    # link_footnotes_by_marker: a <sup>[N]</sup> reference and a [N]-led body
    # (CourtListener's combined-opinion style) get matching anchor ids so the
    # viewer links them like a Scholar page.
    fn_html = (
        "<div><center>1 U.S. 1</center>"
        "<p>Smith, J., delivered the opinion of the Court.</p>"
        "<p>Some reasoning<sup>[1]</sup> and more<sup>[2]</sup>.</p>"
        "<p>[1] First note.</p><p>[2] Second note, longer.</p></div>"
    )
    fparts = segment_blocks(parse_opinion_blocks(fn_html))
    link_footnotes_by_marker(fparts)
    fnrefs = sorted(s.fnref for p in fparts for b in p.blocks
                    for s in b.spans if s.fnref)
    fndefs = sorted(s.fndef for p in fparts for fb in p.footnotes
                    for s in fb.spans if s.fndef)
    check(len(fnrefs) == 2 and fnrefs == fndefs,
          f"[N] footnotes linked: refs={fnrefs} defs={fndefs}")
    # the body marker is split into its own "[N]" span (so only it is clickable)
    marker_spans = [fb.spans[0].text for p in fparts for fb in p.footnotes
                    if fb.spans and fb.spans[0].fndef]
    check(all(re.fullmatch(r"\[.+\]", t) for t in marker_spans) and marker_spans,
          f"body marker split to its own span: {marker_spans}")
    # idempotent: a second pass doesn't double-link or change ids
    link_footnotes_by_marker(fparts)
    fnrefs2 = sorted(s.fnref for p in fparts for b in p.blocks
                     for s in b.spans if s.fnref)
    check(fnrefs2 == fnrefs, "link_footnotes_by_marker is idempotent")

    # Result verification: a quoted-phrase citation search also returns
    # opinions merely *citing* the phrase; only a result bearing the cite in
    # its own title/byline may be opened (snippets don't count).
    check(_cite_keys("410 U. S. 113") == _cite_keys("410 US 113")
          == {("410", "us", "113")}, "cite keys normalize spacing/periods")
    check(("8", "f4th", "557") in _cite_keys("8 F.4th 557"), "F.4th key")
    check(("529", "nw2d", "155") in _cite_keys("529 NW 2d 155"), "NW 2d key")
    _r_citing = ScholarResult(
        title="Doe v. Citing Case", url="u1",
        source="555 F. 2d 100 - Court of Appeals, 2d Circuit, 1977",
        snippet="… quoting Roe v. Wade, 410 U.S. 113, 93 S. Ct. 705 …",
    )
    _r_roe = ScholarResult(
        title="Roe v. Wade", url="u2",
        source="410 US 113, 93 S. Ct. 705 - Supreme Court, 1973",
        snippet="Jane Roe instituted this action …",
    )
    check(not bears_citation(_r_citing, "410 U.S. 113"),
          "snippet-only mention of the cite doesn't count")
    check(bears_citation(_r_roe, "410 U.S. 113"),
          "byline cite counts (US vs U.S. normalized)")
    check(bears_citation(_r_roe, "93 S.Ct. 705"),
          "parallel byline cite counts")

    _results_html = (
        '<div class="gs_r"><h3 class="gs_rt">'
        '<a href="/scholar_case?case=111">Doe v. Citing Case</a></h3>'
        '<div class="gs_a">555 F. 2d 100 - Court of Appeals, 2d Circuit, '
        "1977</div>"
        '<div class="gs_rs">… quoting Roe v. Wade, 410 U.S. 113 …</div></div>'
        '<div class="gs_r"><h3 class="gs_rt">'
        '<a href="/scholar_case?case=222">Roe v. Wade</a></h3>'
        '<div class="gs_a">410 US 113, 93 S. Ct. 705 - Supreme Court, '
        "1973</div>"
        '<div class="gs_rs">Jane Roe instituted this action …</div></div>'
    )

    # search_cases falls back to the local opinion database when Google Scholar
    # is unreachable/blocking (the request raises or the page parses empty).  A
    # tiny stub stands in for opinion_db.OpinionDB.find() so this stays offline.
    import tempfile as _tempfile

    def _toks(s):  # crude party tokeniser for the stub
        return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower())
                if len(w) > 1 and w not in {"the", "of", "and", "v", "vs"}}

    class _StubDB:
        """Minimal stand-in for opinion_db.OpinionDB exercising both retrieval
        paths: exact ``find`` (id/citation) and lenient ``search_names``."""

        def __init__(self, hits):
            self._hits = hits

        def find(self, query):
            q = (query or "").lower()
            return [h for h in self._hits
                    if q in h["name"].lower() or q in (h.get("cite") or "").lower()]

        def search_names(self, query, limit=40):
            qt = _toks(query)
            scored = [(len(qt & _toks(h["name"])), h) for h in self._hits]
            scored = [(n, h) for n, h in scored if n]
            scored.sort(key=lambda x: x[0], reverse=True)
            return [h for _n, h in scored][:limit]

    def _stub_scorer(query, name):  # token-overlap stand-in for _name_match_score
        qt, nt = _toks(query), _toks(name)
        return (len(qt & nt) / len(qt)) if qt else 0.0

    roe_hit = {
        "scholar_id": "12345678901234567890",
        "name": "Roe v. Wade",
        "cite": "410 U.S. 113",
        "cites": ["410 U.S. 113", "93 S. Ct. 705"],
        "court": "scotus",
        "year": "1973",
        "url": "https://scholar.google.com/scholar_case?case=12345678901234567890",
    }
    # Stored under the Bluebook-abbreviated caption; a query spelling the word
    # out in full must still match via the injected fuzzy scorer.
    brown_hit = {
        "scholar_id": "98765432109876543210",
        "name": "Brown v. Board of Ed.",
        "cite": "347 U.S. 483",
        "cites": ["347 U.S. 483"],
        "court": "scotus",
        "year": "1954",
        "url": "https://scholar.google.com/scholar_case?case=98765432109876543210",
    }
    with _tempfile.TemporaryDirectory() as _d:
        f = GoogleScholarFetcher(
            cache_path=Path(_d) / "cache.db", delay=0.0,
            db=_StubDB([roe_hit, brown_hit]),
            name_scorer=_stub_scorer, name_min=0.5,
        )

        def _boom(url):  # simulate Google blocking the IP
            raise ScholarError("403 blocked")

        f._get = _boom  # type: ignore[assignment]
        hits = f.search_cases("Roe v. Wade", limit=10)
        check(len(hits) == 1 and hits[0].title == "Roe v. Wade",
              f"blocked search falls back to opinion DB: {[h.title for h in hits]}")
        check(bool(hits) and "case=12345678901234567890" in hits[0].url,
              "fallback result keeps the scholar_case URL")
        check(bool(hits) and hits[0].source.startswith("410 U.S. 113")
              and "Supreme Court" in hits[0].source and "1973" in hits[0].source,
              f"fallback byline parses (cite/court/year): {hits[0].source!r}")

        # Fuzzy name match: "...Board of Education" finds stored "Board of Ed.",
        # which the DB's all-tokens find_by_party would miss.
        bhits = f.search_cases("Brown v. Board of Education", limit=10)
        check(len(bhits) == 1 and bhits[0].title.startswith("Brown"),
              f"fuzzy name match via injected scorer: {[h.title for h in bhits]}")

        # A citation query still routes through the exact dispatch.
        chits = f.search_cases("347 U.S. 483", limit=10)
        check(len(chits) == 1 and chits[0].title.startswith("Brown"),
              f"citation query uses exact dispatch: {[h.title for h in chits]}")

        check(f.search_cases("nonesuch matter", limit=10) == [],
              "blocked search with no DB match returns empty")

        # The result pickers skip the citing-only first result and land on
        # the one bearing the cite / titled as the case.
        m_url = f._matching_case_url(_results_html, "410 U.S. 113")
        check(bool(m_url) and m_url.endswith("case=222"),
              f"citation match is to the result, not the page: {m_url}")
        check(f._matching_case_url(_results_html, "999 U.S. 1") is None,
              "no result bearing the cite -> None (fall back to CL)")
        n_url = f._matching_name_url(_results_html, "Roe v. Wade")
        check(bool(n_url) and n_url.endswith("case=222"),
              f"name match is to the result title: {n_url}")

        # End-to-end: fetch_by_citation must select the bearing result (the
        # case page fetch then fails offline, leaving it as the post-search
        # failure URL), and must reject a page with no bearing result.
        class _CannedResults:
            status_code = 200
            url = SCHOLAR_BASE + "/scholar?q=x"
            text = _results_html

        f._get = lambda url, **kw: _CannedResults()  # type: ignore[assignment]
        check(f.fetch_by_citation("419 U.S. 345") is None
              and f.take_post_search_failure() is None,
              "fetch_by_citation rejects a results page of citing cases")
        got = f.fetch_by_citation("410 U.S. 113")
        psf = f.take_post_search_failure() or ""
        check(got is None and psf.endswith("case=222"),
              f"fetch_by_citation picks the result bearing the cite: {psf}")

        # With no database attached, a blocked search degrades to empty cleanly.
        f2 = GoogleScholarFetcher(cache_path=Path(_d) / "c2.db", delay=0.0, db=None)
        f2._get = _boom  # type: ignore[assignment]
        check(f2.search_cases("Roe v. Wade") == [],
              "blocked search with no DB returns empty")
        n2 = f2._matching_name_url(_results_html, "Roe v. Wade")
        check(bool(n2) and n2.endswith("case=222"),
              "name match works without an injected scorer (token overlap)")
        # Close the sqlite handles so Windows lets the TemporaryDirectory go.
        f.close_cache()
        f2.close_cache()

    if failures:
        print(f"\n{len(failures)} FAILED")
        sys.exit(1)
    print("\nOK: google_scholar smoke test passed")
