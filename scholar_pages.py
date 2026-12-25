"""Recognize usable Scholar search pages and Google's challenge responses.

The HTTP client, Firefox and browser extension must agree on what counts as
an answer. A successful status or an empty results container is insufficient:
Scholar must have supplied result titles or an explicit empty-search notice.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlparse

from bs4 import BeautifulSoup


_CHALLENGE_TEXT = re.compile(
    r"\bunusual\s+traffic\b|\bautomated\s+quer(?:y|ies)\b|"
    r"\bnot\s+(?:a\s+)?robot\b|\brecaptcha\b|"
    r"\b(?:verify|confirm|prove)\s+(?:that\s+)?(?:you(?:'re|\s+are)?\s+)?"
    r"(?:a\s+)?human\b",
    re.IGNORECASE,
)
_EMPTY_SEARCH = re.compile(
    r"\bdid\s+not\s+match\s+any\b|"
    r"\b(?:no|0)\s+(?:results|articles|cases|opinions|documents|citations)"
    r"\s+(?:(?:were\s+)?found|match(?:ed)?|for\s+(?:your\s+)?(?:search|query))\b|"
    r"\b(?:search|query)\s+(?:returned|yielded|produced)\s+"
    r"(?:no|0)\s+(?:results|articles|cases|opinions|documents)\b|"
    r"\b(?:search|query)\s+did\s+not\s+return\s+any\s+results\b",
    re.IGNORECASE,
)
#: Google's own words for a CAPTCHA it is about to put, on a page whose
#: widget a script has yet to add.
_CAPTCHA_WORDS = re.compile(
    r"\bnot\s+(?:a\s+)?robot\b|"
    r"\b(?:verify|confirm|prove)\s+(?:that\s+)?(?:you(?:'re|\s+are)?\s+)?"
    r"(?:a\s+)?human\b", re.IGNORECASE)
_TITLE_BADGE = re.compile(r"^\s*\[(?:citation|book|pdf|html|doc)\]\s*", re.IGNORECASE)


#: Google's bare error page for a client it will not serve: "Error 403
#: (Forbidden)!!1", "429. That's an error."
_ERROR_TITLE = re.compile(
    r"<title[^>]*>\s*(?:error\s+)?(?:403|429)\b", re.IGNORECASE)


class Refused(Exception):
    """Google would not answer this network at all, whichever browser asked:
    see :func:`is_refusal`."""


def page_key(url: str) -> tuple:
    """Identify the requested Scholar document across a verification redirect."""
    try:
        parts = urlparse(url)
        if (parts.scheme != "https" or parts.hostname != "scholar.google.com"
                or parts.port not in (None, 443) or parts.username or parts.password):
            return ()
    except (TypeError, ValueError):
        return ()
    return (parts.path, tuple(sorted(
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in {"google_abuse", "sgst"}
        and not (key == "ntpr" and not value))))


def is_search_url(url: str) -> bool:
    """Whether *url* names Scholar's search, citing list or versions list."""
    try:
        parts = urlparse(url or "")
        return (parts.scheme.lower() in {"http", "https"}
                and (parts.hostname or "").lower() == "scholar.google.com"
                and parts.path.rstrip("/") == "/scholar")
    except (TypeError, ValueError):
        return False


def _result_titles(soup: BeautifulSoup) -> bool:
    for title in soup.select(".gs_r .gs_rt"):
        text = title.get_text(" ", strip=True)
        previous = None
        while text != previous:
            previous, text = text, _TITLE_BADGE.sub("", text)
        if text.strip():
            return True
    return False


def _empty_notice(soup: BeautifulSoup) -> bool:
    # Scripts, comments and attributes are not a message from Scholar.
    text = soup.get_text(" ", strip=True)
    column = soup.find(id="gs_res_ccl")
    notices = [text]
    if column is not None:
        notices.append(column.get_text(" ", strip=True))
    return (bool(_EMPTY_SEARCH.search(text))
            or any(notice.casefold().strip(" .\t\r\n") in {"no results", "no articles"}
                   for notice in notices))


def has_search_content(html: str) -> bool:
    """A real result title (linked or citation-only), or a genuine no-match
    notice. An empty ``#gs_res_ccl`` shell and arbitrary ``.gs_r`` text fail.
    """
    if not isinstance(html, str) or not html.strip():
        return False
    soup = BeautifulSoup(html, "html.parser")
    return _result_titles(soup) or _empty_notice(soup)


def is_challenge(url: str, html: str) -> bool:
    """An explicit Google challenge, including those served with HTTP 200.

    Ordinary opinion text and result snippets may quote the same words as a
    challenge. Actual Scholar content takes precedence over phrases alone;
    a challenge URL or an actual CAPTCHA widget still takes precedence.
    """
    try:
        path = urlparse(url or "").path.lower()
        if path == "/sorry" or path.startswith("/sorry/"):
            return True
    except (TypeError, ValueError):
        pass
    if not isinstance(html, str) or not html.strip():
        return False
    soup = BeautifulSoup(html, "html.parser")
    captcha_script = False
    for tag in soup.find_all(True):
        ident = str(tag.get("id", "")).casefold()
        classes = {str(value).casefold() for value in tag.get("class", [])}
        if (ident in {"recaptcha", "recaptcha-form", "captcha-form"}
                or "g-recaptcha" in classes):
            return True
        if tag.name in {"form", "iframe", "script"}:
            address = str(tag.get("action" if tag.name == "form" else "src", "")).casefold()
            if "/sorry/" in address or "recaptcha" in address:
                if tag.name != "script":
                    return True
                captcha_script = True
    if (_result_titles(soup) or _empty_notice(soup)
            or any(node.get_text(" ", strip=True)
                   for node in soup.select("#gs_opinion, .gs_opinion, #gs_howcited_ccl"))):
        return False
    return captcha_script or bool(_CHALLENGE_TEXT.search(soup.get_text(" ", strip=True)))


def is_refusal(url: str, html: str) -> bool:
    """A challenge with nothing on it to answer: "We're sorry... but your
    computer or network may be sending automated queries. To protect our
    users, we can't process your request right now."  Or its bare error page:
    "403. That's an error. Your client does not have permission to get URL
    /scholar from this server."

    Google blocks a network so when it will not even offer it a CAPTCHA.
    There is no use showing the reader that page; one with a CAPTCHA, or any
    sign that one is coming, is theirs to answer.
    """
    if not isinstance(html, str) or not html.strip():
        return False
    if _ERROR_TITLE.search(html[:4096]):
        return True
    if not is_challenge(url, html):
        return False
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(True):
        marks = [tag.get("id"), tag.get("name"), *tag.get("class", [])]
        if tag.name in {"form", "iframe", "script"}:
            marks += [tag.get("action"), tag.get("src")]
        if any("captcha" in str(mark or "").casefold() for mark in marks):
            return False
    for script in soup.find_all(["script", "style"]):
        script.decompose()
    return not _CAPTCHA_WORDS.search(soup.get_text(" ", strip=True))


def _case_law_filter(href: str) -> bool:
    """Whether a link of Scholar's own leads to a search of case law."""
    try:
        parts = urlparse(href or "")
        params = dict(parse_qsl(parts.query))
    except (TypeError, ValueError):
        return False
    if parts.path.rstrip("/") != "/scholar":
        return False
    return params.get("as_sdt", "").split(",")[0].strip() not in ("", "0", "1")


def searched_case_law(html: str) -> bool:
    """Scholar's own word that the page is a search of case law: the kind of
    search it marks as chosen ("Case law", or a set of courts) in its menus.

    A page Scholar listed books and articles on, having ignored the case-law
    filter, marks "Articles" there, or offers no case law at all.
    """
    if not isinstance(html, str) or not html.strip():
        return False
    soup = BeautifulSoup(html, "html.parser")
    return _searched_case_law(soup)


def _searched_case_law(soup: BeautifulSoup) -> bool:
    chosen = [*soup.select("#gs_res_ab_tmn-d a.gs_res_ab_sel[href]"),
              *soup.select(".gs_hdr_drw_sec a.gs_sel[href]")]
    sidebar = soup.select_one("#gs_bdy_sb ul.gs_bdy_sb_sec")
    if sidebar is not None:   # its first list: the kind of search
        chosen.extend(sidebar.select("li.gs_bdy_sb_sel a[href]"))
    return any(_case_law_filter(link["href"]) for link in chosen)


def lists_no_cases(requested_url: str, html: str) -> bool:
    """A search for case law answered with rows none of which is a case.

    Scholar lists books and articles instead ("[BOOK] A history of
    Pennsylvania") when it ignores the case-law filter, as it does in an
    interface language it offers no case law in.  The page is otherwise a
    good one, so this is not a challenge: no browser should put it to the
    reader as one.  Scholar's own word that nothing matched is an answer,
    and a page with no rows at all is :func:`response_needs_browser`'s.

    So is a page Scholar marks as a search of case law: the rows it found
    are what case law has to show, though none is a case Scholar holds —
    for "132 F.3d 950", only a copy elsewhere of another court's opinion
    quoting the citation.
    """
    try:
        parts = urlparse(requested_url or "")
        params = dict(parse_qsl(parts.query))
    except (TypeError, ValueError):
        return False
    courts = params.get("as_sdt", "").split(",")[0].strip()
    if (not is_search_url(requested_url) or not params.get("q", "").strip()
            or courts in ("", "0", "1")):
        return False
    if not isinstance(html, str) or not html.strip():
        return False
    soup = BeautifulSoup(html, "html.parser")
    if (not _result_titles(soup) or _empty_notice(soup)
            or _searched_case_law(soup)):
        return False
    return not any("scholar_case" in link["href"]
                   for link in soup.select(".gs_r .gs_rt a[href]"))


def response_needs_browser(requested_url: str, final_url: str, html: str,
                           status_code: int = 200) -> bool:
    """Whether a response should enter the browser/CAPTCHA fallback.

    Server errors retain their normal retry handling. For a successful search
    request, redirects to a consent/interstitial page or a content-free search
    shell need the browser just as an explicit challenge does.
    """
    if (status_code in (403, 429) or is_challenge(final_url, html)
            or is_refusal(final_url, html)):
        return True
    if status_code != 200 or not is_search_url(requested_url):
        return False
    return (not is_search_url(final_url or requested_url)
            or not has_search_content(html))
