"""Fetch U.S. Supreme Court case details from Oyez (oyez.org).

Oyez (a project of Cornell's LII, Justia, and Chicago-Kent) keeps the best
free, structured record of every argued Supreme Court case: a plain-English
summary, the question presented and the holding, the justice-by-justice vote
(who was in the majority, who dissented, and who wrote), and the oral-argument
audio.  The GUI's "Case details" pane uses this for SCOTUS opinions because
CourtListener's authorship data is sparse and often empty.

There is no documented API, but the oyez.org front-end (an AngularJS app) talks
to two stable public services, both used here:

  * Search  -- an Elasticsearch index:

        POST https://beta-search.oyez.org/elasticsearch_index_scotus_nodes/_search
        body {"query": {...}}

    Each hit's ``_source`` carries ``field_court_term``,
    ``field_docket_number`` (and ``field_additional_docket_numbers`` for
    cases decided together), ``field_citation:field_{volume,page,year}`` and
    a ``url`` pointing at the full record below.  A case is matched by its
    U.S. Reports volume and page -- but Oyez records the page only for the
    older volumes (from about 2009 most cases have the volume alone, and the
    newest no citation at all) -- else by the docket number the opinion
    gives, else by name among the cases of its volume or its term.  A name
    must name both parties (a Bluebook abbreviation, "Ent. Merchs. Ass'n",
    counts as the words it cuts short), and where two cases fit it equally
    well neither is taken: "Brown" and the year alone once picked McDaniel v.
    Brown for Brown v. Entertainment Merchants Association.

  * Case     -- the full JSON record:

        GET https://api.oyez.org/cases/{term}/{docket}

    Fields used: ``name``, ``citation`` (volume/page/year), ``description``
    (one-line holding summary), ``facts_of_the_case``, ``question``,
    ``conclusion`` (HTML prose), ``decided_by`` (the named Court),
    ``decisions`` -> ``votes`` (per-justice ``vote`` majority/minority and
    ``opinion_type``), and ``oral_argument_audio`` (recordings).

  * Web page -- https://www.oyez.org/cases/{term}/{docket}  (the human page,
    with the audio player + synchronized transcript; used for the links).

Public entry point: :func:`lookup`, which takes one or more citation strings
(e.g. ``"410 U.S. 113"``) plus the case name/year and returns an
:class:`OyezCase`, or ``None`` when there is no confident match or the network
is unavailable.  Results are cached in-process.

This module is self-contained (``requests`` only) and degrades to ``None`` on
any error, so the caller can fall back to its previous behaviour.  Run
``python -X utf8 oyez.py`` for offline + live tests.
"""

from __future__ import annotations

import hashlib
import html as _html
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import requests

# ---------------------------------------------------------------------------
# Endpoints / HTTP
# ---------------------------------------------------------------------------

API_HOST = "https://api.oyez.org"
SEARCH_URL = (
    "https://beta-search.oyez.org/elasticsearch_index_scotus_nodes/_search"
)
WEB_HOST = "https://www.oyez.org"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

_TIMEOUT = 15

_session: Optional[requests.Session] = None
_session_lock = threading.Lock()


def _get_session() -> requests.Session:
    global _session
    with _session_lock:
        if _session is None:
            s = requests.Session()
            s.headers.update(_HEADERS)
            _session = s
        return _session


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

# opinion_type (per vote) -> short parenthetical shown after a justice's name.
# Within the majority group "majority" means the justice wrote the opinion of
# the Court; within the dissent group "dissent" means they wrote the dissent --
# both read naturally as "(opinion)" because the groups are labelled.
_OPINION_TAGS = {
    "majority": "opinion",
    "plurality": "plurality",
    "concurrence": "concurrence",
    "special concurrence": "concurrence",
    "dissent": "opinion",
    "none": "",
    "": "",
}

# name suffixes to drop when reducing "William J. Brennan, Jr." to "Brennan"
_NAME_SUFFIX_RE = re.compile(
    r",?\s+(?:jr|sr|ii|iii|iv)\.?$", re.IGNORECASE
)


def _last_name(full: str) -> str:
    """'William J. Brennan, Jr.' -> 'Brennan'; 'Sandra Day O'Connor' ->
    'O'Connor'.  Falls back to the whole string if it can't be reduced."""
    name = _NAME_SUFFIX_RE.sub("", (full or "").strip()).rstrip(",")
    if not name:
        return (full or "").strip()
    return name.split()[-1]


# rank used to list the opinion's author ahead of the justices who merely
# joined, within each (majority / dissent) group
_OPINION_RANK = {"majority": 0, "plurality": 0, "concurrence": 1,
                 "special concurrence": 1, "dissent": 0}


@dataclass
class Justice:
    name: str            # full name, e.g. "Harry A. Blackmun"
    vote: str            # "majority", "minority", or "" (other/recused)
    opinion_type: str    # "majority", "concurrence", "dissent", "none", ...
    portrait: str = ""   # Oyez's picture of the justice, a small PNG

    @property
    def last(self) -> str:
        return _last_name(self.name)

    @property
    def wrote(self) -> str:
        """The kind of opinion the justice wrote, "" for one who only joined:
        "special concurrence" and "coauthored concurrence" are concurrences."""
        return next((kind for kind in ("majority", "plurality",
                                       "concurrence", "dissent")
                     if kind in (self.opinion_type or "").lower()), "")

    @property
    def _rank(self) -> int:
        return _OPINION_RANK.get((self.opinion_type or "").lower().strip(), 2)

    @property
    def label(self) -> str:
        """Last name with a parenthetical for the opinion they wrote, e.g.
        'Blackmun (opinion)', 'Douglas (concurrence)', or just 'Burger'."""
        tag = _OPINION_TAGS.get((self.opinion_type or "").lower().strip())
        if tag is None:  # unknown but non-empty type -> show it verbatim
            tag = (self.opinion_type or "").strip()
        return f"{self.last} ({tag})" if tag else self.last


# written_opinion ``type.value`` -> normalized opinion kind (None = skip, e.g.
# "syllabus", "case").  Used only as a fallback when per-justice votes are
# absent: it names who *wrote* each opinion, not everyone who joined.
_WRITTEN_KIND = {
    "majority": "majority",
    "plurality": "majority",
    "concurring": "concurrence",
    "special concurring": "concurrence",
    "dissenting": "dissent",
}


@dataclass
class Opinion:
    """An authored opinion from ``written_opinion`` (fallback line-up)."""
    kind: str            # "majority", "concurrence", or "dissent"
    author: str          # full name

    @property
    def last(self) -> str:
        return _last_name(self.author)


@dataclass
class OralArgument:
    title: str           # "Oral Argument - December 13, 1971"
    url: str             # Oyez web page carrying the player + transcript


@dataclass
class Decision:
    """One holding's vote.  A fractured case can have several, each with its own
    description and alignment (e.g. Citizens United decided the main First
    Amendment question and the disclosure question with different majorities),
    so the per-justice split is kept per-decision, never merged."""
    description: str = ""      # the specific holding this vote resolved
    decision_type: str = ""    # e.g. "majority opinion", "plurality opinion"
    winning_party: str = ""
    majority_count: Optional[int] = None
    minority_count: Optional[int] = None
    justices: list[Justice] = field(default_factory=list)

    @property
    def majority(self) -> list[Justice]:
        # author(s) of the opinion first, then the justices who joined
        return sorted((j for j in self.justices if j.vote == "majority"),
                      key=lambda j: j._rank)

    @property
    def dissent(self) -> list[Justice]:
        return sorted((j for j in self.justices if j.vote == "minority"),
                      key=lambda j: j._rank)

    @property
    def other(self) -> list[Justice]:
        """Justices who neither joined the majority nor dissented (did not
        participate / recused), where Oyez records them at all."""
        return [j for j in self.justices
                if j.vote not in ("majority", "minority")]

    @property
    def has_votes(self) -> bool:
        return any(j.vote in ("majority", "minority") for j in self.justices)

    @property
    def vote_line(self) -> str:
        """'7–2' style split, blank if the counts aren't recorded."""
        if self.majority_count is None and self.minority_count is None:
            return ""
        maj = self.majority_count if self.majority_count is not None else "?"
        minr = self.minority_count if self.minority_count is not None else "?"
        return f"{maj}–{minr}"


@dataclass
class OyezCase:
    name: str
    citation: str        # "410 U.S. 113 (1973)" (best effort)
    term: str
    docket: str
    web_url: str
    description: str = ""     # one-line holding summary
    question: str = ""        # the question presented (plain text)
    facts: str = ""           # facts of the case (plain text)
    conclusion: str = ""      # the holding/reasoning (plain text)
    court: str = ""           # e.g. "Burger Court (1972-1975)"
    # Every recorded holding, each with its own vote split (usually one).
    decisions: list[Decision] = field(default_factory=list)
    # Authors of each opinion (from written_opinion).  Used to show the line-up
    # when Oyez has no per-justice vote record (common for very recent cases).
    opinions: list[Opinion] = field(default_factory=list)
    oral_arguments: list[OralArgument] = field(default_factory=list)
    justia_url: str = ""

    # -- derived views -----------------------------------------------------

    @property
    def voted_decisions(self) -> list[Decision]:
        """Decisions for which Oyez recorded the per-justice split."""
        return [d for d in self.decisions if d.has_votes]

    @property
    def has_votes(self) -> bool:
        """True when Oyez recorded the per-justice split (who joined whom)."""
        return any(d.has_votes for d in self.decisions)

    @property
    def is_substantive(self) -> bool:
        """True when the record carries something worth showing over the
        caller's existing data (a summary, a line-up, or audio) -- a bare
        name+citation stub returns False so the caller can fall back."""
        return bool(self.has_votes or self.opinions or self.description
                    or self.question or self.oral_arguments)

    def opinions_of(self, kind: str) -> list[Opinion]:
        return [o for o in self.opinions if o.kind == kind]


# ---------------------------------------------------------------------------
# HTML / citation helpers
# ---------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")


def _html_to_text(value: str) -> str:
    """Oyez prose fields are small HTML fragments (<p>…</p>).  Reduce to plain
    text: block tags become paragraph breaks, other tags are dropped, entities
    decoded, runs of whitespace collapsed."""
    if not value:
        return ""
    text = re.sub(r"(?i)</(?:p|div|li|h[1-6]|blockquote|tr)>", "\n\n", value)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = _TAG_RE.sub("", text)
    text = _html.unescape(text)
    text = _WS_RE.sub(" ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# "410 U.S. 113", "384 U. S. 436", "143 S. Ct. 1322" -> (vol, reporter, page)
_CITE_RE = re.compile(r"(\d+)\s+([A-Za-z.][A-Za-z. ]*?[A-Za-z.])\s+(\d+)")
# "602 U.S. ___": a volume whose pages are not out yet
_BLANK_PAGE_RE = re.compile(r"(\d+)\s+U\.\s?S\.\s+_{2,}")


def _parse_us_citation(cite: str) -> Optional[tuple[str, str]]:
    """Return (volume, page) when *cite* is a U.S. Reports citation, else None;
    the page is "" for a volume not yet paginated ("602 U.S. ___").  Only the
    official reporter (``U.S.``) keys the Oyez citation index; parallel
    reporters (S. Ct., L. Ed.) are skipped so name search handles those."""
    if not cite:
        return None
    m = _CITE_RE.search(cite)
    if m:
        vol, reporter, page = m.group(1), m.group(2), m.group(3)
        if re.sub(r"[ .]", "", reporter).upper() == "US":
            return vol, page
        return None
    m = _BLANK_PAGE_RE.search(cite)
    return (m.group(1), "") if m else None


_PARTY_STOP = {
    "the", "of", "v", "vs", "and", "a", "an", "et", "al", "in", "re",
    "ex", "rel", "on", "behalf", "for", "to", "at", "by",
}

#: Words so common in parties' names that sharing one says nothing about
#: whether two names are one case's: the United States alone is a party to
#: hundreds.  (Their Bluebook abbreviations -- "Ass'n", "Dep't", "Educ." --
#: count as these words too; see _word_matches.)
_COMMON_WORDS = {
    "united", "states", "state", "people", "commonwealth", "city",
    "county", "town", "township", "village", "board", "commission",
    "commissioner", "department", "secretary", "director", "attorney",
    "general", "governor", "warden", "school", "district", "education",
    "university", "college", "company", "corporation", "incorporated",
    "inc", "co", "ltd", "llc", "association", "national", "american",
    "federal", "government", "authority", "agency", "council",
    "committee", "trustees", "president", "fellows", "bank", "insurance",
    "international", "public", "service", "services",
}


def _name_words(name: str) -> list[str]:
    """The words of a case name, lower-cased and in order, minus connective
    words.  An apostrophe closes up, so a Bluebook contraction stays one word
    ("Ass'n" -> "assn"), and a run of initials is one word ("J.G.G." ->
    "jgg"); any other single letter is dropped."""
    raw = re.sub(r"['’]", "", (name or "").lower())
    words: list[str] = []
    initials = ""
    for t in re.sub(r"[^a-z]", " ", raw).split():
        if len(t) == 1 and t != "v":
            initials += t
            continue
        if len(initials) > 1:
            words.append(initials)
        initials = ""
        words.append(t)
    if len(initials) > 1:
        words.append(initials)
    return [w for w in words if w not in _PARTY_STOP]


def _sides(name: str) -> list[list[str]]:
    """The words of each party of a case name ("v." between them)."""
    parts = re.split(r"\s+vs?\.?\s+", name or "", maxsplit=1,
                     flags=re.IGNORECASE)
    return [_name_words(p) for p in parts]


def _word_matches(a: str, b: str) -> bool:
    """Whether two words of case names are one word, the one perhaps cut
    short as the Bluebook cuts it: "ent" for "entertainment", "merchs" for
    "merchants", "assn" for "association".  The shorter begins as the longer
    does and runs through it in order -- and, of two letters, is its first
    and last ("bd" for "board", but not "co" for "commission")."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    if len(short) < 2 or short[0] != long_[0]:
        return False
    if len(short) == 2:
        return short[1] == long_[-1]
    rest = iter(long_)
    return all(ch in rest for ch in short)


def _initials(words: list[str]) -> str:
    return "".join(w[0] for w in words)


def _word_in(word: str, words: list[str]) -> bool:
    """Whether *word* is one of *words*, or the initials of a run of them
    ("epa": "environmental protection agency")."""
    return (any(_word_matches(word, w) for w in words)
            or (len(word) >= 3 and word in _initials(words)))


def _is_common(word: str) -> bool:
    return any(_word_matches(word, c) for c in _COMMON_WORDS)


def _party_in(party: list[str], words: list[str]) -> bool:
    """Whether the party whose name has the words *party* is named by
    *words*: a telling word of its name is among them -- or they are the
    initials of its name ("fcc") -- or, for a party named in common words
    alone ("United States"), every one of those is there."""
    telling = [w for w in party if not _is_common(w)]
    if not telling:
        return all(_word_in(w, words) for w in party)
    return (any(_word_in(w, words) for w in telling)
            or any(len(w) >= 3 and w in _initials(party) for w in words))


#: The least share of a case name's words an Oyez title must have.
_NAME_FLOOR = 0.5


def _name_fit(name: str, title: str) -> Optional[float]:
    """How well the Oyez *title* fits the case *name*: the share of the
    name's words the title has -- or None when it names another case, one
    party of the name missing from it, or too few of the name's words there.
    The parties are compared in order where both name two."""
    ours, theirs = _sides(name), _sides(title)
    title_words = [w for side in theirs for w in side]
    words = [w for side in ours for w in side]
    if not words or not title_words:
        return None
    paired = len(ours) == 2 and len(theirs) == 2
    for i, party in enumerate(ours):
        if party and not _party_in(party, theirs[i] if paired else title_words):
            return None
    share = sum(_word_in(w, title_words) for w in words) / len(words)
    return share if share >= _NAME_FLOOR else None


# ---------------------------------------------------------------------------
# Search (Elasticsearch) + record fetch
# ---------------------------------------------------------------------------

def _get_json(url: str, post_body: Optional[dict] = None):
    """GET (or POST when *post_body* is given) and return parsed JSON.  Raises
    on any network/HTTP/JSON error so the caller can distinguish a transient
    failure (don't cache) from a genuine no-match (do cache)."""
    session = _get_session()
    if post_body is None:
        resp = session.get(url, timeout=_TIMEOUT)
    else:
        resp = session.post(url, json=post_body, timeout=_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _es_search(body: dict) -> list[dict]:
    """POST a query to the Oyez search index; return the list of ``_source``
    dicts.  Raises on transport failure (see :func:`_get_json`)."""
    data = _get_json(SEARCH_URL, post_body=body)
    hits = (data.get("hits") or {}).get("hits") or []
    return [h.get("_source") or {} for h in hits]


def _hit_citation(src: dict) -> tuple[str, str, str]:
    """A hit's U.S. Reports (volume, page, year), "" where Oyez has none."""
    return tuple(str(src.get(f"field_citation:field_{part}") or "")
                 for part in ("volume", "page", "year"))


def _hit_year(src: dict) -> Optional[int]:
    """The year a hit was decided, or failing that the year of its term."""
    return (_year_int(src.get("field_citation:field_year"))
            or _year_int(src.get("field_court_term")))


def _cited_elsewhere(src: dict, vol: str, page: str) -> bool:
    """Whether Oyez files *src* at another place in the U.S. Reports than
    *vol* U.S. *page* -- so it is another case."""
    hv, hp, _ = _hit_citation(src)
    return bool(vol and hv and (hv != vol or (page and hp and hp != page)))


def _norm_docket(value) -> str:
    return re.sub(r"[‐-―−]", "-", str(value or "")).strip().upper()


def _volume_cases(vol: str) -> list[dict]:
    """Every case Oyez files under volume *vol* of the U.S. Reports: a few
    dozen at most, the argued cases."""
    body = {"size": 500,
            "query": {"term": {"field_citation:field_volume": str(vol)}}}
    return [src for src in _es_search(body)
            if _hit_citation(src)[0] == str(vol)]


def _at_page(cases: list[dict], page: str, name: str) -> Optional[dict]:
    """The case of one volume's *cases* at *page*: unique to it, where Oyez
    records the page at all."""
    here = [src for src in cases if page and _hit_citation(src)[1] == page]
    if len(here) > 1 and name:
        here.sort(key=lambda src: -(_name_fit(name, src.get("title") or "")
                                    or 0.0))
    return here[0] if here else None


def _find_by_docket(dockets, vol: str, page: str,
                    year: str) -> Optional[dict]:
    """The case filed under one of *dockets* ("08-1448") -- its own number,
    or one of the others of cases decided with it -- unless its citation or
    year says it is another case."""
    wanted = sorted({d for d in map(_norm_docket, dockets or ()) if d})
    if not wanted:
        return None
    body = {"size": 10, "query": {"bool": {
        "should": [{"terms": {"field_docket_number": wanted}},
                   {"terms": {"field_additional_docket_numbers": wanted}}],
        "minimum_should_match": 1}}}
    yr = _year_int(year)
    for src in _es_search(body):
        own = {_norm_docket(src.get("field_docket_number"))} | {
            _norm_docket(d)
            for d in src.get("field_additional_docket_numbers") or ()}
        hyr = _hit_year(src)
        if (own & set(wanted) and not _cited_elsewhere(src, vol, page)
                and not (yr and hyr and abs(hyr - yr) > 1)):
            return src
    return None


def _best_by_name(cases: list[dict], name: str, year: str) -> Optional[dict]:
    """The one case of *cases* the case name *name* picks out (see
    _name_fit), decided within a year of *year* where both are known -- in
    that very year, of two that fit alike (Brown v. Board of Education in
    1954, not its sequel of 1955).  None when none fits, or two fit equally
    well: better no details than another case's."""
    yr = _year_int(year)
    scored: dict[str, tuple[tuple[float, bool], dict]] = {}
    for src in cases:
        hyr = _hit_year(src)
        if yr and hyr and abs(hyr - yr) > 1:
            continue
        fit = _name_fit(name, src.get("title") or "")
        if fit is not None:
            scored[src.get("url") or src.get("title") or ""] = (
                (fit, bool(yr and hyr == yr)), src)
    ranked = sorted(scored.values(), key=lambda pair: pair[0], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[1][0] == ranked[0][0]):
        return None
    return ranked[0][1]


def _find_by_name(name: str, year: str, vol: str = "",
                  page: str = "") -> Optional[dict]:
    """The case the name picks out among those of the term it was decided in
    (or the term before: a term runs October to June), else among the
    index's best matches for the name -- of those decided within a year of
    it, where the year is known: Oyez gives the older cases a span of terms
    ("1940-1955").  A case Oyez files at another place in the U.S. Reports
    than *vol* U.S. *page* is never taken."""
    if not _name_words(name):
        return None
    yr = _year_int(year)
    queries = []
    by_name: dict = {"multi_match": {
        "query": name,
        "type": "cross_fields",
        "fields": ["title^3", "field_first_party^2", "field_second_party^2"],
    }}
    if yr:
        queries.append({"size": 500, "query": {"terms": {
            "field_court_term": [str(yr - 1), str(yr)]}}})
        # Oyez's Elasticsearch is too old for a "filter" clause; a second
        # "must" does the same.
        by_name = {"bool": {"must": [by_name, {"terms": {
            "field_citation:field_year": [str(yr - 1), str(yr),
                                          str(yr + 1)]}}]}}
    queries.append({"size": 25, "query": by_name})
    for body in queries:
        hit = _best_by_name(
            [src for src in _es_search(body)
             if not _cited_elsewhere(src, vol, page)],
            name, year)
        if hit is not None:
            return hit
    return None


def _year_int(value) -> Optional[int]:
    m = re.search(r"\d{4}", str(value or ""))
    return int(m.group(0)) if m else None


# ---------------------------------------------------------------------------
# Build an OyezCase from the full JSON record
# ---------------------------------------------------------------------------

def _as_obj(value):
    """Oyez sometimes returns a single-element list where a dict is expected
    (e.g. ``decided_by``); normalize to the dict, or None."""
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else None


def _build_citation(d: dict) -> str:
    cit = _as_obj(d.get("citation")) or {}
    vol, page, year = cit.get("volume"), cit.get("page"), cit.get("year")
    text = ""
    if vol and page:
        text = f"{vol} U.S. {page}"
    elif vol:
        text = f"{vol} U.S. ___"
    if year:
        text = f"{text} ({year})" if text else f"({year})"
    return text


def _build_justices(decision: dict) -> list[Justice]:
    out: list[Justice] = []
    for v in decision.get("votes") or []:
        if not isinstance(v, dict):
            continue
        member = _as_obj(v.get("member")) or {}
        name = (member.get("name") or "").strip()
        if not name:
            continue
        out.append(Justice(
            name=name,
            vote=(v.get("vote") or "").strip().lower(),
            opinion_type=(v.get("opinion_type") or "").strip().lower(),
            portrait=(_as_obj(member.get("thumbnail")) or {}).get("href")
            or "",
        ))
    return out


def _build_decisions(d: dict) -> list[Decision]:
    """Every recorded holding with its own vote split.  Fractured cases have
    more than one, each potentially with a different majority -- they are kept
    separate so the line-up is never wrongly merged."""
    out: list[Decision] = []
    for dec in d.get("decisions") or []:
        if not isinstance(dec, dict):
            continue
        out.append(Decision(
            description=_html_to_text(dec.get("description") or ""),
            decision_type=(dec.get("decision_type") or "").strip(),
            winning_party=(dec.get("winning_party") or "").strip(),
            majority_count=_int_or_none(dec.get("majority_vote")),
            minority_count=_int_or_none(dec.get("minority_vote")),
            justices=_build_justices(dec),
        ))
    return out


def _build_opinions(d: dict) -> list[Opinion]:
    """Authored opinions from ``written_opinion`` (majority/concurrence/dissent
    only).  Each is one author; syllabus/case entries are skipped."""
    out: list[Opinion] = []
    seen: set[tuple[str, str]] = set()
    for w in d.get("written_opinion") or []:
        if not isinstance(w, dict):
            continue
        type_obj = _as_obj(w.get("type")) or {}
        kind = _WRITTEN_KIND.get((type_obj.get("value") or "").strip().lower())
        author = (w.get("judge_full_name") or "").strip()
        if not kind or not author:
            continue
        key = (kind, author)
        if key in seen:
            continue
        seen.add(key)
        out.append(Opinion(kind=kind, author=author))
    return out


def _build_oral_arguments(d: dict, web_url: str) -> list[OralArgument]:
    out: list[OralArgument] = []
    seen: set[str] = set()
    for a in d.get("oral_argument_audio") or []:
        if not isinstance(a, dict) or a.get("unavailable"):
            continue
        title = (a.get("display_title") or a.get("title") or "Oral Argument").strip()
        # Consolidated cases list the same argument once per docket; the link is
        # the case page either way, so keep one row per distinct title.
        if title in seen:
            continue
        seen.add(title)
        out.append(OralArgument(title=title, url=web_url))
    return out


def _build_case(d: dict) -> Optional[OyezCase]:
    if not isinstance(d, dict):
        return None
    term = str(d.get("term") or "").strip()
    docket = str(d.get("docket_number") or "").strip()
    web_url = (
        f"{WEB_HOST}/cases/{term}/{docket}" if term and docket
        else d.get("justia_url") or WEB_HOST
    )
    decided_by = _as_obj(d.get("decided_by")) or {}

    return OyezCase(
        name=(d.get("name") or "").strip(),
        citation=_build_citation(d),
        term=term,
        docket=docket,
        web_url=web_url,
        description=_html_to_text(d.get("description") or ""),
        question=_html_to_text(d.get("question") or ""),
        facts=_html_to_text(d.get("facts_of_the_case") or ""),
        conclusion=_html_to_text(d.get("conclusion") or ""),
        court=(decided_by.get("name") or "").strip(),
        decisions=_build_decisions(d),
        opinions=_build_opinions(d),
        oral_arguments=_build_oral_arguments(d, web_url),
        justia_url=(d.get("justia_url") or "").strip(),
    )


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Public entry point (with caching)
# ---------------------------------------------------------------------------

_CACHE: dict[str, Optional[OyezCase]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(cites, name: str, year: str, dockets=()) -> str:
    cites_part = "|".join(cites) if cites else ""
    return (f"{cites_part}#{(name or '').lower().strip()}#{year or ''}"
            f"#{','.join(dockets)}")


def lookup(
    cites=None,
    name: str = "",
    year: str = "",
    dockets=None,
) -> Optional[OyezCase]:
    """Find a Supreme Court case on Oyez and return an :class:`OyezCase`.

    *cites* is a citation string or an iterable of them (the caller may pass
    every parallel reporter from the opinion header); the first that parses as
    a ``U.S.`` citation drives the lookup.  *dockets* are the docket numbers
    the opinion gives ("08-1448"): the newest cases have no citation in Oyez.
    Without either, a name + year search is tried.  Returns ``None`` if
    nothing matches confidently or the network is unavailable.  Results
    (including misses) are cached for the process lifetime.
    """
    if isinstance(cites, str):
        cites = [cites]
    cites = [c for c in (cites or []) if c]
    if isinstance(dockets, str):
        dockets = [dockets]
    dockets = [d for d in (dockets or []) if d]

    key = _cache_key(cites, name, year, dockets)
    with _CACHE_LOCK:
        if key in _CACHE:
            return _CACHE[key]

    try:
        result = _lookup_uncached(cites, name, year, dockets)
    except Exception as exc:
        # Transient failure (network/HTTP/JSON) -- return None but do NOT cache,
        # so a later attempt can succeed once connectivity is back.
        print(f"[oyez] lookup failed: {exc}")
        return None

    with _CACHE_LOCK:
        _CACHE[key] = result
    return result


def _lookup_uncached(cites: list[str], name: str, year: str,
                     dockets=()) -> Optional[OyezCase]:
    vol, page = next((p for p in map(_parse_us_citation, cites) if p),
                     ("", ""))
    volume = _volume_cases(vol) if vol else []
    hit = (
        # 1) The U.S. Reports volume and page: one case's, where Oyez records
        #    the page.  It has none for most cases decided since 2009.
        _at_page(volume, page, name)
        # 2) The docket number the opinion gives: the newest cases have no
        #    citation in Oyez at all.
        or _find_by_docket(dockets, vol, page, year)
        # 3) The name, among the cases of the volume Oyez has no page for.
        or _best_by_name([src for src in volume if not _hit_citation(src)[1]],
                         name, year)
        # 4) The name, among the cases of the term.
        or _find_by_name(name, year, vol, page)
    )

    if hit is None:
        return None  # genuine no-match -- safe to cache

    # The index hands us the api case URL directly; else build it from
    # term + docket.
    url = hit.get("url") or hit.get("search_api_url")
    if not url:
        term = str(hit.get("field_court_term") or "").strip()
        docket = str(hit.get("field_docket_number") or "").strip()
        if not (term and docket):
            return None
        url = f"{API_HOST}/cases/{term}/{docket}"
    return _build_case(_get_json(url))


#: Where the justices' pictures are kept once downloaded.
PORTRAITS_DIR = Path.home() / ".cache" / "getcases_portraits"


def portrait_file(url: str, folder: Optional[Path] = None) -> str:
    """The path of the justice's picture at *url* (``Justice.portrait``),
    downloaded unless it was before; "" where there is none.  Nothing is
    fetched from anywhere but Oyez."""
    if not url.startswith(API_HOST + "/"):
        return ""
    folder = folder or PORTRAITS_DIR
    path = folder / (hashlib.sha1(url.encode()).hexdigest() + ".png")
    if path.is_file():
        return str(path)
    try:
        answer = _get_session().get(url, timeout=_TIMEOUT)
        answer.raise_for_status()
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{threading.get_ident()}.part")
        part.write_bytes(answer.content)
        os.replace(part, path)
    except Exception as exc:
        print(f"[oyez] portrait: {exc}")
        return ""
    return str(path)


# ---------------------------------------------------------------------------
# Tests:  python -X utf8 oyez.py   (offline checks + a few live lookups)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    failed = 0

    def check(cond: bool, what: str) -> None:
        global failed
        failed += not cond
        print(("ok   " if cond else "FAIL ") + what)

    # --- offline: citation parsing ---
    check(_parse_us_citation("410 U.S. 113") == ("410", "113"), "parse 410 U.S. 113")
    check(_parse_us_citation("384 U. S. 436") == ("384", "436"), "parse spaced U. S.")
    check(_parse_us_citation("Roe v. Wade, 410 U.S. 113") == ("410", "113"),
          "parse cite with name prefix")
    check(_parse_us_citation("143 S. Ct. 1322") is None, "S. Ct. is not U.S.")
    check(_parse_us_citation("576 U.S. 644 (2015)") == ("576", "644"),
          "parse with trailing year")
    check(_parse_us_citation("") is None, "empty cite")

    # --- offline: name reduction ---
    check(_last_name("Harry A. Blackmun") == "Blackmun", "last name plain")
    check(_last_name("William J. Brennan, Jr.") == "Brennan", "last name Jr.")
    check(_last_name("Sandra Day O'Connor") == "O'Connor", "last name O'Connor")

    # --- offline: HTML to text ---
    check(_html_to_text("<p>Hello &amp; bye</p>") == "Hello & bye", "html unescape")
    check("\n\n" in _html_to_text("<p>One</p><p>Two</p>"), "html paragraph break")

    # --- offline: justice label ---
    check(Justice("Harry A. Blackmun", "majority", "majority").label
          == "Blackmun (opinion)", "label majority author")
    check(Justice("Byron R. White", "minority", "dissent").label
          == "White (opinion)", "label dissent author")
    check(Justice("Warren E. Burger", "majority", "none").label == "Burger",
          "label joiner (no parenthetical)")

    if "--offline" in sys.argv:
        print(f"\n{'all offline tests passed' if not failed else str(failed)+' FAILED'}")
        raise SystemExit(failed)

    # --- live lookups (require network) ---
    print("\n--- live ---")

    def show(case: Optional[OyezCase], label: str) -> None:
        if case is None:
            print(f"FAIL {label}: no match")
            return
        print(f"ok   {label}: {case.name} | {case.citation} | term {case.term} "
              f"docket {case.docket}")
        print(f"        court: {case.court}")
        if case.has_votes:
            multi = len(case.voted_decisions) > 1
            for dec in case.voted_decisions:
                if multi:
                    print(f"        holding: {dec.description[:90]}")
                print(f"        decision: {dec.vote_line} {dec.decision_type}"
                      f"  winner: {dec.winning_party}")
                print(f"          majority: {', '.join(j.label for j in dec.majority)}")
                print(f"          dissent : {', '.join(j.label for j in dec.dissent) or '—'}")
                if dec.other:
                    print(f"          other  : {', '.join(j.label for j in dec.other)}")
        else:
            print("        (no per-justice votes; opinion authors from "
                  "written_opinion)")
            for kind in ("majority", "concurrence", "dissent"):
                ops = case.opinions_of(kind)
                if ops:
                    print(f"        {kind:9}: "
                          f"{', '.join(o.last for o in ops)}")
        print(f"        about  : {case.description[:120]}")
        for oa in case.oral_arguments:
            print(f"        audio  : {oa.title} -> {oa.url}")
        print(f"        web    : {case.web_url}")

    # Roe: reargued (decision year 1973 != term 1971), 7-2, two arguments.
    roe = lookup("410 U.S. 113", "Roe v. Wade", "1973")
    check(roe is not None and roe.docket == "70-18", "Roe by citation")
    show(roe, "Roe v. Wade")

    # Miranda: companion-docketed, unanimous-ish split.
    show(lookup("384 U.S. 436", "Miranda v. Arizona", "1966"), "Miranda")

    # Citizens United: fractured -- TWO decisions with different majorities.
    # Each must keep its own line-up (the bug that prompted per-decision votes).
    cu = lookup("558 U.S. 310", "Citizens United v. FEC", "2010")
    check(cu is not None and len(cu.voted_decisions) >= 2,
          "Citizens United has multiple decisions")
    if cu is not None:
        # The main-holding decision (corporate speech) must be Kennedy-led with
        # the conservative majority, not the liberal bloc.
        main = next((d for d in cu.voted_decisions
                     if "corporate" in d.description.lower()
                     or "free speech" in d.description.lower()), None)
        if main is not None:
            maj_last = {j.last for j in main.majority}
            check({"Kennedy", "Roberts", "Scalia", "Thomas", "Alito"} <= maj_last,
                  "Citizens United main holding: conservative 5 in majority")
            check("Stevens" in {j.last for j in main.dissent},
                  "Citizens United main holding: Stevens dissents")
    show(cu, "Citizens United")

    # Dobbs: recent -- page may be null in the index, exercising name fallback.
    dobbs = lookup(["597 U.S. 215"], "Dobbs v. Jackson Women's Health Org.", "2022")
    check(dobbs is not None, "Dobbs (citation or name fallback)")
    show(dobbs, "Dobbs")

    # Name-only path (no citation supplied).
    show(lookup(name="Brown v. Board of Education", year="1954"), "Brown (name only)")

    # Negative: a citation that isn't a real SCOTUS case should not match.
    bogus = lookup("999 U.S. 99999", "Nonexistent v. Nobody", "1700")
    check(bogus is None, "bogus citation -> None")

    print(f"\n{'all tests passed' if not failed else str(failed)+' checks FAILED'}")
    raise SystemExit(1 if failed else 0)
