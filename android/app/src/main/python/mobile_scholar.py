"""Google Scholar for the Android app, through a web view of the phone's own.

It takes the place of the desktop's built-in browser (scholar_window), which
is a Qt program, and is asked the same way.  The app loads the page in an
ordinary web view, out of sight; where Google wants a CAPTCHA answered it is
shown to the reader, who may answer it or close it.  This module only says
what a page is, by the desktop's own rules (scholar_pages)."""

from __future__ import annotations

import json

from bs4 import BeautifulSoup

import scholar_pages
import scholar_window
from google_scholar import GoogleScholarFetcher


def page_state(requested: str, url: str, html: str) -> str:
    """What the web view shows, having been sent to *requested*: "page" (what
    was asked for), "challenge", "refused", "blocked" (sent elsewhere: to sign
    in, say), or "wait" while it is still filling in."""
    if scholar_pages.is_refusal(url, html):
        return "refused"
    if scholar_pages.is_challenge(url, html):
        return "challenge"
    if scholar_pages.page_key(url) != scholar_pages.page_key(requested):
        return "blocked"
    if scholar_pages.is_search_url(requested):
        ready = scholar_pages.has_search_content(html)
    else:
        ready = any(node.get_text(" ", strip=True)
                    for node in BeautifulSoup(html, "html.parser").select(
                        "#gs_opinion, .gs_opinion, #gs_howcited_ccl"))
    return "page" if ready else "wait"


class WebViewBrowser:
    """What GoogleScholarFetcher fetches pages through.  *web* is the app's
    ScholarWeb: ``fetch(url, solve)`` waits for the page and answers with
    ``{"state", "html"}`` as JSON."""

    def __init__(self, web) -> None:
        self._web = web

    def fetch(self, url, *, solve, on_step=None):
        key = scholar_pages.page_key(url)
        if not key or key[0] not in ("/scholar", "/scholar_case"):
            raise scholar_window.NoPage("Unsupported Scholar URL")
        url_asked = scholar_window._in_english(url)
        answer = json.loads(str(self._web.fetch(url_asked, bool(solve))))
        state = answer.get("state")
        if state == "page":
            return answer["html"], url
        if state == "refused":
            raise scholar_pages.Refused("Google Scholar refused the lookup")
        raise scholar_window.NoPage(
            f"Google Scholar did not return the page ({state})")

    def close(self) -> None:
        pass


def make_fetcher(web, db=None, name_scorer=None,
                 name_min: float = 0.5) -> GoogleScholarFetcher:
    """The desktop's fetcher, reading its pages through *web*; with none, it
    has only the opinions kept from before."""
    fetcher = GoogleScholarFetcher(
        db=db, name_scorer=name_scorer, name_min=name_min,
        routes=("builtin",) if web is not None else ())
    if web is not None:
        fetcher._window_browser = WebViewBrowser(web)
        fetcher._builtin_usable = lambda: True
    return fetcher
