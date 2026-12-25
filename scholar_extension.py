"""Google Scholar's CAPTCHA answered in Chrome or Edge, with the GetCases
browser extension.

When the GetCases extension is available, the app fetches Scholar pages in
its Chrome or Edge profile from the first request. The page opens in a
minimized window. If a check needs attention, the window comes to the front
for the reader to answer it (see :class:`browser_bridge.Errand`).

Once the page loads past Google's check, the extension (``background.js``)
hands the app, through :mod:`browser_bridge`:

* Google's anti-abuse and preference cookies -- the CAPTCHA exemption among
  them, never the cookies that sign the reader in to Google -- with the
  headers the browser sent them under (``/clearance``,
  :func:`accept_clearance`); and
* the page itself, as the browser has it, for the fetch waiting on it
  (``/page``, :func:`deliver_page`).  A page loaded only so far as Scholar's
  own CAPTCHA is not taken: the fetch waits on, and the window comes to the
  front for the reader to answer it.

The tab the app opened is closed once its page is handed over, as the
Firefox window is; closed by the reader first, the fetch stops waiting.

Tkinter-free: the app sets :data:`bridge` (its browser bridge, to know the
extension can reach it) and the :data:`on_answered` hook.
"""

from __future__ import annotations

import threading
import time
import urllib.parse
from typing import NamedTuple, Optional

import eng_rep_pdf
import scholar_browser
import scholar_pages

#: The host whose pages the extension hands over.
SCHOLAR_HOST = "scholar.google.com"

#: The Google cookies the extension hands over (it reads no others): the
#: CAPTCHA exemption and the AEC anti-abuse token, the standing a returning
#: browser has (NID, __Secure-ENID), Scholar's preferences and the consent
#: cookies.  Never the ones that sign the reader in to Google.
COOKIES = ("GOOGLE_ABUSE_EXEMPTION", "AEC", "NID", "__Secure-ENID", "GSP",
           "SOCS", "CONSENT")

#: The headers the browser sent with them, which go with them.
HEADERS = eng_rep_pdf._BROWSER_HEADERS

#: The query parameters a page's address may gain or lose on its way past
#: Google's check without being another page.
_VOLATILE = frozenset(("hl", "gws_rd", "sei", "ei", "oi", "authuser",
                       "google_abuse", "sgst"))

#: The app's browser bridge (browser_bridge.BrowserBridge), set while it is
#: listening for the extension; None otherwise.
bridge = None

#: How long a quiet fetch (fetch_quietly) waits for its page: a little past
#: the extension's own limit for a quiet errand (QUIET_ERRAND_WAIT, 30 s),
#: which closes its tab and says so.
QUIET_TIMEOUT = 35.0

#: Called (from a server thread) as a page the reader answered for is handed
#: over: the app brings its next window to the front, the reader being in
#: the browser.
on_answered = None


class Identity(NamedTuple):
    """The browser the extension handed Google's cookies over from."""

    cookies: dict           # Google's cookies (COOKIES only)
    user_agent: str
    headers: dict           # its client hints and languages
    browser: str            # "Chrome", "Edge"
    obtained: float         # Unix seconds


class _Wait:
    """A fetch waiting for the extension to hand a page over."""

    def __init__(self, url: str, quiet: bool = False) -> None:
        self.url = url
        self.done = threading.Event()   # handed over, or its window closed
        self.html = ""
        self.final_url = ""
        #: Never shown to the reader (fetch_quietly).
        self.quiet = quiet
        #: Google refused the network, with no CAPTCHA to answer.
        self.refused = False


_lock = threading.Lock()
_identity: Optional[Identity] = None
_waiting: "dict[str, _Wait]" = {}
#: No browser is opened before this (monotonic): a page went unanswered.
_open_after = 0.0


def _tell(hook, *args) -> None:
    if hook is not None:
        try:
            hook(*args)
        except Exception:
            pass


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def handles(url: str) -> bool:
    """Whether what the extension hands over from *url* is Scholar's."""
    return _host(url) == SCHOLAR_HOST


def page_key(url: str) -> str:
    """*url* as the page it names: its path and its query, less what Google
    adds or drops on the way past its check, in order."""
    try:
        parts = urllib.parse.urlsplit(url or "")
    except ValueError:
        return ""
    query = sorted((k, v) for k, v in urllib.parse.parse_qsl(
        parts.query, keep_blank_values=True) if k not in _VOLATILE
        and not (k == "ntpr" and not v))
    return f"{(parts.hostname or '').lower()}{parts.path}?{urllib.parse.urlencode(query)}"


def available() -> bool:
    """Whether a page can be put to the reader in Chrome or Edge: the
    extension is installed there, and the app is listening for it."""
    return bool(getattr(bridge, "bound", False)
                and eng_rep_pdf.extension_browsers())


def identity() -> Optional[Identity]:
    """The browser identity the extension last handed over, if any."""
    with _lock:
        return _identity


def accept_clearance(data: dict) -> dict:
    """What the extension hands over as a Scholar page loads past Google's
    check (``/clearance``): its Google cookies and headers.  Replies whether
    they were taken, and whether the app is waiting for that page (the
    extension then hands it over too)."""
    global _identity
    url = str(data.get("url") or "")
    if not handles(url):
        return {"ok": False}
    cookies = {}
    for cookie in data.get("cookies") or ():
        if (isinstance(cookie, dict) and cookie.get("name") in COOKIES
                and isinstance(cookie.get("value"), str)):
            cookies[cookie["name"]] = cookie["value"]
    sent = data.get("headers") if isinstance(data.get("headers"), dict) else {}
    headers = {k.lower(): v for k, v in sent.items()
               if isinstance(k, str) and isinstance(v, str)
               and k.lower() in HEADERS}
    agent = headers.pop("user-agent", "")
    browser = str(data.get("browser") or "").strip() or "Chrome"
    taken = bool(cookies and agent)
    with _lock:
        if taken:
            _identity = Identity(cookies, agent, headers, browser, time.time())
        wanted = page_key(url) in _waiting
    return {"ok": taken, "page": wanted}


def deliver_page(data: dict) -> dict:
    """The page a fetch is waiting for, as the extension hands it over
    (``/page``).  Not a page that is still Google's CAPTCHA: the reader has
    not answered it yet, and the fetch waits on -- the reply says so
    (``"check"``), and the extension brings the page to the front for them.
    Nor Google's flat refusal of the network, which offers no CAPTCHA: there
    is nothing in it for the reader, so its tab closes unseen and the fetch
    is told.  For Google's own page the extension (1.5.5 on) gives the
    address it opened as ``"url"``, and the page's as ``"at"``.  Replies
    whether it was taken, and that the tab the app opened for it may
    close."""
    url, html = str(data.get("url") or ""), data.get("html")
    at = str(data.get("at") or url)
    if not handles(url) or not isinstance(html, str) or not html:
        return {"ok": False}
    with _lock:
        wait = _waiting.get(page_key(url))
    if wait is None:
        return {"ok": False}
    if scholar_pages.is_refusal(at, html):
        wait.refused = True
        wait.done.set()
        return {"ok": False, "close": True}
    if scholar_pages.response_needs_browser(wait.url, at, html):
        return {"ok": False, "check": True}
    wait.html, wait.final_url = html, url
    wait.done.set()
    if not wait.quiet:
        _tell(on_answered)          # (the reader was never in the browser)
    return {"ok": True, "close": True}


def _browser() -> "eng_rep_pdf.ExtensionBrowser":
    """The browser to open a page in: the one used last of those whose
    extension is listening for the app's errands now (it opens the page out
    of sight at once), or else the one used last."""
    browsers = eng_rep_pdf.extension_browsers()
    try:
        listening = set(bridge.listening())
    except Exception:
        listening = set()
    return next((b for b in browsers if b.name in listening), browsers[0])


def listening(quiet: bool = False) -> bool:
    """Whether the extension in Chrome or Edge is waiting for a page now --
    with *quiet*, an extension that can be sent one quietly (1.5.4 on)."""
    try:
        return bool(bridge.listening(quiet=True) if quiet
                    else bridge.listening())
    except Exception:
        return False


def fetch_quietly(url: str, timeout: float = QUIET_TIMEOUT
                  ) -> "Optional[tuple[str, str]]":
    """Open *url* in Chrome or Edge out of sight, as :func:`fetch` does,
    but put nothing to the reader: a page that needs them -- Google's
    CAPTCHA or consent -- is closed by the extension instead.  For learning
    whether the browser gets Scholar's pages by itself.  Only through an
    extension listening now that takes quiet errands
    (``listening(quiet=True)``).  Returns ``(html, final_url)``, or None,
    or raises ``scholar_pages.Refused`` when Google blocks the network;
    unlike :func:`fetch`, a page not had does not keep the browser from the
    reader's own fetches."""
    if not available():
        return None
    try:
        names = set(bridge.listening(quiet=True))
    except Exception:
        names = set()
    browser = next((b for b in eng_rep_pdf.extension_browsers()
                    if b.name in names), None)
    if browser is None:
        return None
    key = page_key(url)
    with _lock:
        if key in _waiting:
            return None         # the reader's own fetch of it is under way
        wait = _waiting[key] = _Wait(url, quiet=True)
    outcome = []

    def on_event(state: str) -> None:
        if state in ("declined", "closed", "cancelled"):
            outcome.append(state)
            wait.done.set()

    try:
        if not eng_rep_pdf.open_in_extension_browser(
                url, browser, bridge, on_event, quiet=True):
            return None
        print(f"[scholar] asking {browser.name} for the page, out of sight "
              "and with no CAPTCHA shown")
        if wait.done.wait(timeout) and wait.html:
            return wait.html, wait.final_url
        if wait.refused:
            raise scholar_pages.Refused()
    finally:
        with _lock:
            _waiting.pop(key, None)
    why = {"declined": "Google wanted a CAPTCHA answered",
           "cancelled": "the extension did not take the page",
           "closed": "the page did not load in time"}
    print(f"[scholar] {browser.name} did not return the page: "
          f"{why.get(outcome[0] if outcome else '', 'no answer in time')}")
    return None


def warm() -> bool:
    """Wake the extension without sending it a page to open."""
    if time.monotonic() < _open_after or not available():
        return False
    browser = _browser()
    return (browser.name in bridge.listening()
            or eng_rep_pdf._launch_extension_browser(browser))


def try_again() -> None:
    """Forget that a page went unanswered: the reader wants it asked for."""
    global _open_after
    _open_after = 0.0


def fetch(url: str) -> "Optional[tuple[str, str]]":
    """Open *url* in Chrome or Edge, where the extension is, and wait (up
    to scholar_browser's five minutes) for the extension to hand the page
    over once it loads past Google's check -- the reader answering a
    CAPTCHA there, if Google asks for one.  The page opens out of sight,
    and comes to the front only then.  Returns ``(html, final_url)``, or
    None when the page wasn't handed over (or the reader closed it); for
    ten minutes after that, None at once, so an unanswered challenge does
    not come back on every fetch.  Raises ``scholar_pages.Refused`` when
    Google blocks the network, having shown the reader nothing."""
    global _open_after
    if time.monotonic() < _open_after or not available():
        return None
    browser = _browser()
    key = page_key(url)
    with _lock:
        wait = _waiting.get(key)
        mine = wait is None
        if mine:
            wait = _waiting[key] = _Wait(url)

    def on_event(state: str) -> None:
        if state == "shown":
            _tell(scholar_browser.on_step,
                  f"Google Scholar wants a CAPTCHA answered — it is open in "
                  f"{browser.name}: answer it there…")
        elif state == "fallback":
            _tell(scholar_browser.on_step,
                  f"Google Scholar wants to check that a person is asking — "
                  f"the page has opened in {browser.name}: answer the CAPTCHA "
                  f"there if it shows one…")
        elif state == "closed":
            wait.done.set()                 # the reader closed it unanswered

    try:
        if mine:
            if not eng_rep_pdf.open_in_extension_browser(
                    url, browser, bridge, on_event):
                return None
            print(f"[scholar] waiting for the page in {browser.name} "
                  "(a CAPTCHA there, if Google asks for one)")
            _tell(scholar_browser.on_step,
                  f"Loading Google Scholar in {browser.name}, out of sight…")
        if wait.done.wait(scholar_browser._SOLVE_TIMEOUT) and wait.html:
            return wait.html, wait.final_url
        if wait.refused:
            raise scholar_pages.Refused()
    finally:
        if mine:
            with _lock:
                _waiting.pop(key, None)
    print(f"[scholar] the page in {browser.name} was not answered")
    _open_after = time.monotonic() + scholar_browser._SOLVE_SNOOZE
    return None
