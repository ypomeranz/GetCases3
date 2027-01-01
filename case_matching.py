"""Whether a case found is the case that was asked for.

Names are compared party by party, by their words, so that an abbreviation,
an added party or the sides the other way round still match, and a match on
"United States" alone counts for little.  Also here: whether two results are
one case, and which state's courts a citation belongs to.
"""

from __future__ import annotations

import difflib
import re
import urllib.parse

from citations import reporter_family, reporter_key
from cite_forms import CITE_PARSE_RE, REGIONAL_REPORTER_RE
from court_catalog import (
    is_federal_court,
    STATE_BLUEBOOK,
    STATE_COURTS,
    state_of_court,
)
from court_hints import SCOTUS_COURT_ID


#: Words of a party's name that say nothing of which party it is.
PARTY_FILLER_WORDS = frozenset({
    "of", "the", "and", "in", "for", "on", "a", "an", "ex", "rel", "by",
    "through", "his", "her", "their", "next", "friend", "inc", "llc", "llp",
    "lp", "co", "corp", "ltd", "et", "al", "na", "pc", "pllc",
})


def abbreviation_words() -> dict:
    """Each Bluebook-table abbreviation's letters → the words it stands for
    ("enters" → {"enterprises"}, "tenn" → {"tennessee"})."""
    words = getattr(abbreviation_words, "_cache", None)
    if words is None:
        import bluebook_names
        words = {}
        for full, abbr in bluebook_names._WORD_MAP.items():
            bare = full.rstrip("s")
            if bare.endswith("'") and bare[:-1] in bluebook_names._WORD_MAP:
                continue    # "Employer's" is "Employer", however it ends
            words.setdefault(re.sub(r"[^a-z]", "", abbr.lower()),
                             set()).add(full)
        abbreviation_words._cache = words
    return words


_MATTER_AFTER_RE = re.compile(
    r"\s*\((?:in\s+re|(?:in\s+the\s+)?matter\s+of)\b"
    r"(?:(?!\svs?\.?\s).)*$", re.IGNORECASE | re.DOTALL)


def without_matter(name: str) -> str:
    """A case's *name* less the bankruptcy it is part of, which another
    source's name for it may leave out: "Arrol v. Broach (In re Arrol)" is
    CourtListener's "Arrol v. Broach"."""
    return _MATTER_AFTER_RE.sub("", name or "")


def party_word_choices(side: str) -> list:
    """The words that identify one side of a case name, each as the set of
    spellings it may take: lowercased, and a Bluebook abbreviation with the
    words it stands for ("Werner Enters., Inc." → {werner}, {enters,
    enterprises}; "Acad." → {acad, academy, academic}).  Initials ("D.J."),
    filler and designators go."""
    out = []
    table = abbreviation_words()
    for raw in re.findall(r"[A-Za-z][A-Za-z'’.]*", without_matter(side)):
        word = re.sub(r"[^a-z]", "", raw.lower())
        if word not in table and re.search(r"['’]", raw):
            # "O'Connor", "Children's": the piece a search's index keeps.
            word = max(re.split(r"['’]", re.sub(r"[^a-z'’]", "", raw.lower())),
                       key=len)
        if (len(word) <= 2 or word in PARTY_FILLER_WORDS
                or re.fullmatch(r"(?:[A-Za-z]\.)+", raw)):
            continue
        out.append(frozenset({word} | table.get(word, set())))
    return out


def party_initials(side: str) -> list:
    """The initials a party goes by, as letters ("D.J. ex rel. R.J." → dj,
    rj): how a minor or a protected party is named."""
    return [re.sub(r"\W", "", m).lower() for m in re.findall(
        r"(?<![\w.])(?:[A-Z]\.\s?){2,4}(?!\w)", side or "")]


def party_answers_to(wanted: str, side: str) -> bool:
    """Whether *side*, one side of a case name as a court record has it,
    answers to *wanted*, the same side as cited: every word of it there in
    one of its spellings (see :func:`party_word_choices`) — or the record's
    name the shorter, at least two words of it and every one cited
    ("Academy of Allergy & Asthma" for "Acad. of Allergy & Asthma in Primary
    Care").  A party cited by initials alone ("D.J. ex rel. R.J.") must have
    the record's initials."""
    asked_words = party_word_choices(wanted)
    if not asked_words:
        initials = party_initials(wanted)
        return bool(initials) and initials[0] in party_initials(side)
    theirs = party_word_choices(side)
    if not theirs:
        return False
    have = set().union(*theirs)
    if all(choices & have for choices in asked_words):
        return True
    asked = set().union(*asked_words)
    return len(theirs) >= 2 and all(choices & asked for choices in theirs)


#: The states whose courts' decisions each of West's regional reporters prints.
REGIONAL_REPORTER_STATES = {
    "a.": {"connecticut", "delaware", "district of columbia", "maine",
           "maryland", "new hampshire", "new jersey", "pennsylvania",
           "rhode island", "vermont"},
    "n.e.": {"illinois", "indiana", "massachusetts", "new york", "ohio"},
    "n.w.": {"iowa", "michigan", "minnesota", "nebraska", "north dakota",
             "south dakota", "wisconsin"},
    "p.": {"alaska", "arizona", "california", "colorado", "hawaii", "idaho",
           "kansas", "montana", "nevada", "new mexico", "oklahoma", "oregon",
           "utah", "washington", "wyoming"},
    "s.e.": {"georgia", "north carolina", "south carolina", "virginia",
             "west virginia"},
    "s.w.": {"arkansas", "kentucky", "missouri", "tennessee", "texas"},
    "so.": {"alabama", "florida", "louisiana", "mississippi"},
}


def reporter_holds_court(cite: str, court_id: str) -> bool:
    """Whether a decision of *court_id* could be printed in *cite*'s reporter:
    the Federal Reporter the courts of appeals', the Federal Supplement the
    district courts', the U.S. Reports the Supreme Court's, a regional
    reporter its own states' courts ("S.W.3d" Missouri's, not Georgia's),
    and a state's reporter the state courts'.  True where it can't tell."""
    m = CITE_PARSE_RE.match((cite or "").split("@", 1)[0].strip())
    if not m or not court_id:
        return True
    rep = re.sub(r"\s+", "", m.group(2)).lower()
    court = court_id.lower()
    if rep in ("u.s.", "s.ct.", "l.ed.", "l.ed.2d"):
        return court == SCOTUS_COURT_ID
    if re.fullmatch(r"f\.(?:2d|3d|4th)?|f\.app'?x", rep):
        return court.startswith("ca")
    if rep.startswith("f.supp"):
        return is_federal_court(court) and not court.startswith("ca")
    if is_federal_court(court):
        return False
    states = (REGIONAL_REPORTER_STATES.get(re.sub(r"(?:2d|3d|4th)$", "", rep))
              or {cite_state(cite)} - {""})
    state = state_of_court(court)
    return not (states and state) or state in states


# A close name match must clear this score (see name_match_score): a query
# whose single party fully matches a candidate party scores exactly 0.5, so
# "match one or both of the parties" is the floor for "reasonably close".
NAME_MATCH_MIN = 0.5

# Articles, conjunctions, the "v.", and corporate/procedural boilerplate are
# dropped before comparing names so they don't dominate the token overlap.
NAME_STOPWORDS = {
    "the", "of", "and", "a", "an", "in", "on", "for", "re", "ex", "parte",
    "matter", "v", "vs", "et", "al", "co", "cos", "corp", "inc", "ltd",
    "llc", "llp", "lp", "lllp", "plc", "company", "companies",
    "incorporated", "corporation", "no", "nos",
}

NAME_PARTY_SPLIT_RE = re.compile(r"\s+v(?:s)?\.?\s+", re.IGNORECASE)

# A party that is *only* the United States abbreviation, in any spelling
# ("US", "U.S.", "U. S.", "USA", "U.S.A.").  Such a side stands for the United
# States as a party, so it is mapped to the spelled-out tokens and "U.S. v.
# Texas" matches "United States v. Texas".  Matched against the whole side, so
# an embedded "Chevron U.S.A. Inc." is left alone.
US_PARTY_RE = re.compile(r"^\s*u\.?\s*s\.?\s*a?\.?\s*$", re.IGNORECASE)


#: A Bluebook abbreviation that splitting a name at its punctuation would
#: break apart: a run of initials ("N.Y.", "R.R.", "U. S."), West Virginia's
#: "W. Va.", or a contraction ("Ass'n", "Dep't", "Int'l").
ABBREVIATION_RUN_RE = re.compile(
    r"(?<![\w.'’])(?:(?:[A-Za-z]\.\s?)+[A-Za-z]\.(?![A-Za-z])"
    r"|W\.\s?Va\.(?!\w)|[A-Za-z]+['’][A-Za-z]+\b)")


def abbreviated_places() -> dict:
    """The places of several words tables T6 and T10 abbreviate to initials,
    by the initials' letters ("ny" → "new york", "wva" → "west virginia",
    "us" → "united states")."""
    places = getattr(abbreviated_places, "_cache", None)
    if places is None:
        import bluebook_names
        places = {}
        for words, abbr in (bluebook_names._PHRASES
                            + bluebook_names._T10_CITY_PHRASES):
            places.setdefault(re.sub(r"[^a-z]", "", abbr.lower()), words)
        abbreviated_places._cache = places
    return places


def spell_abbreviations(name: str) -> str:
    """*name* with the Bluebook abbreviations a word split would break apart
    put back together: one tables T6 and T10 make of a word is written as its
    letters ("Ass'n" → "Assn", "R.R." → "RR"), which :func:`token_close`
    takes for the word, and one they make of a place of several words as the
    place ("N.Y." → "new york", "W. Va." → "west virginia").  Any other
    ("O'Brien", "J.P.") is left as it is."""
    words, places = abbreviation_words(), abbreviated_places()

    def spell(m: "re.Match") -> str:
        run = m.group(0)
        letters = re.sub(r"[^a-z]", "", run.lower())
        if "." in run and letters in places:
            return f" {places[letters]} "
        return letters if letters in words else run

    return ABBREVIATION_RUN_RE.sub(spell, name or "")


def name_tokens(name: str) -> list[str]:
    """Significant lowercased word tokens of a case (or party) name, with
    HTML, punctuation, articles, bare numbers and one-letter tokens removed.
    A Bluebook abbreviation stays one token, or becomes the place it stands
    for (see :func:`spell_abbreviations`)."""
    name = spell_abbreviations(re.sub(r"<[^>]+>", " ", name or ""))
    name = re.sub(r"[^\w\s]", " ", name.lower())
    return [
        t for t in name.split()
        if len(t) > 1 and not t.isdigit() and t not in NAME_STOPWORDS
    ]


def name_parties(name: str) -> list[set[str]]:
    """Token sets for each side of a case name ("A v. B" → [{a}, {b}]).  A side
    that is just the United States abbreviation becomes {united, states} (see
    :data:`US_PARTY_RE`)."""
    out: list[set[str]] = []
    for side in NAME_PARTY_SPLIT_RE.split(without_matter(name), maxsplit=1):
        toks = {"united", "states"} if US_PARTY_RE.match(side) else set(name_tokens(side))
        if toks:
            out.append(toks)
    return out


def token_close(a: str, b: str) -> bool:
    """Two name tokens match when equal, one is a prefix of the other, one is
    the other's Bluebook abbreviation ("techs" for "technologies", "assn" for
    "association": see :func:`abbreviation_words`), or they are
    near-identical spellings (handles plurals and minor variants)."""
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4 and (a.startswith(b) or b.startswith(a)):
        return True
    words = abbreviation_words()
    if b in words.get(a, ()) or a in words.get(b, ()):
        return True
    if len(a) >= 5 and len(b) >= 5:
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85
    return False


def is_acronym_of(acro: set[str], words: set[str]) -> bool:
    """True if a one-token party *acro* is the initialism of multi-word party
    *words*: "nrdc" ↔ {natural, resources, defense, council}, "fec" ↔ {federal,
    election, commission}, "cfpb" ↔ {consumer, financial, protection, bureau}.

    Lets an agency acronym match its spelled-out name.  The initials are
    compared as a sorted multiset (party word order is already lost to the set),
    so it also matches when the words are listed in another order; the exact
    letter-count match keeps an ordinary short word from matching a party with a
    different number of words."""
    if len(acro) != 1 or not (2 <= len(words) <= 6):
        return False
    (a,) = acro
    return 2 <= len(a) <= 6 and sorted(a) == sorted(w[0] for w in words)


def party_overlap(query_party: set[str], cand_party: set[str]) -> float:
    """Fraction of a query party's tokens found (token-close) in a candidate
    party — how completely that side of the query name is present."""
    if not query_party:
        return 0.0
    # An agency-style acronym and its spelled-out name are a full match.
    if (is_acronym_of(query_party, cand_party)
            or is_acronym_of(cand_party, query_party)):
        return 1.0
    hit = sum(1 for t in query_party
              if any(token_close(t, c) for c in cand_party))
    return hit / len(query_party)


# Frequent party names — every state, "United States", and the generic
# government plaintiffs — that are too common to identify a case on their own.
# A match on such a name *alone* (one side of the query) is the weakest kind of
# hit and is shown only when nothing better turns up; as one side of a genuine
# two-party match it still counts, so "U.S. v. Texas" matches "United States v.
# Texas".  Keyed by the party's token set so "New York" → {new, york} is
# recognized while a distinctive name that merely contains a state word
# ("Texas Instruments" → {texas, instruments}) is not.
COMMON_PARTY_NAMES: set[frozenset[str]] = {
    frozenset(name_tokens(_n)) for _n in (
        [_state for _state, _courts in STATE_COURTS]
        + ["United States", "United States of America",
           "People", "State", "Commonwealth"]
    )
} - {frozenset()}


def is_common_party(party: set[str]) -> bool:
    """True when *party* is a frequent name (a state, "United States", or a
    generic government plaintiff) — see :data:`COMMON_PARTY_NAMES`."""
    return frozenset(party) in COMMON_PARTY_NAMES


# A real party name is short.  A consolidated caption merges dozens of parties
# into one side ("Foltz, Consumer Action, United Policyholders, Texas Watch … v.
# State Farm, …"); such a giant blob contains so many tokens it matches almost
# any query, so a side longer than this is not treated as a clean party.
MAX_CLEAN_PARTY = 8

# A reverse-caption match (parties on swapped sides — tier 2) is normally
# outranked by the case as typed (tier 3) and dropped when a tier-3 match
# exists.  But a reverse-caption case cited at least this often is a major
# precedent in its own right and is shown alongside the tier-3 match.
REVERSED_PARTY_MIN_CITES = 1000


def name_match_score(query: str, candidate: str) -> float:
    """Closeness (0..1) of a candidate case name to the query name, scored on
    how well the query's parties match the candidate's.  Matching one party
    well scores ~0.5; matching both scores near 1.0."""
    q_parties = name_parties(query)
    c_parties = name_parties(candidate)
    if not q_parties or not c_parties:
        # One-sided name ("In re Gault"), or an unparseable caption: compare
        # the whole token sets directly.
        q = set(name_tokens(query))
        c = set(name_tokens(candidate))
        return party_overlap(q, c) if q else 0.0
    if len(q_parties) == 2 and len(c_parties) == 2:
        # Each side of the query against a side of its own, as captioned or
        # swapped: one candidate party cannot answer for both.  Matched
        # freely, "Pleasants v. Pleasants" found itself twice in "Pleasant
        # Grove City v. Summum" and scored it a perfect match.
        (qa, qb), (ca, cb) = q_parties, c_parties
        per_side = max(
            [party_overlap(qa, ca), party_overlap(qb, cb)],
            [party_overlap(qa, cb), party_overlap(qb, ca)],
            key=sum)
    else:
        per_side = [max(party_overlap(qp, cp) for cp in c_parties)
                    for qp in q_parties]
    avg = sum(per_side) / len(per_side)
    # Reward a both-sides hit so an exact "A v. B" outranks a one-party match.
    bonus = 0.15 if sum(1 for s in per_side if s >= 0.6) >= 2 else 0.0
    # Require at least one party to match solidly, so two weak half-matches
    # don't masquerade as a close hit.
    if max(per_side) < 0.6:
        return 0.0
    return min(1.0, avg + bonus)


def names_a_consolidated_case(query: str, full_name: str) -> bool:
    """Whether *query* is one of the cases a record's full name lists
    together — as CourtListener runs them on: "Chadbourne & Parke LLP v.
    Troice Willis of Colorado Inc. v. Troice and Proskauer Rose LLP v.
    Troice", the one entry on a page of orders (568 U.S. 1140) granting all
    three petitions.  Each party of "Willis of Colo. Inc. v. Troice" must be
    in its place, in the words either side of one of the name's "v."s."""
    parties = name_parties(query)
    seps = list(re.finditer(r"\s+vs?\.\s+", full_name or ""))
    if len(parties) != 2 or len(seps) < 2:
        return False    # a name of one case: the ordinary match decides
    for k, sep in enumerate(seps):
        left = full_name[seps[k - 1].end() if k else 0:sep.start()]
        right = full_name[sep.end():seps[k + 1].start()
                          if k + 1 < len(seps) else len(full_name)]
        if (party_overlap(parties[0], set(name_tokens(left))) >= 0.6
                and party_overlap(parties[1],
                                   set(name_tokens(right))) >= 0.6
                and not all(is_common_party(p) for p in parties)):
            return True
    return False


def match_tier(query: str, candidate: str) -> int:
    """How strongly *candidate*'s name matches *query*, as a coarse priority
    tier (higher wins); only the best tier present is shown — see
    :func:`filter_to_best_tier`:

      3 — both parties match on the *same* sides as the query ("Roe v. Wade" →
          "Roe v. Wade"): the case as captioned; frequent names count here, so
          "U.S. v. Texas" matches "United States v. Texas".
      2 — both parties match but on *swapped* sides ("Roe v. Wade" → "Wade v.
          Roe"): usually a related or reverse-caption case.
      1 — exactly one party matches and it is distinctive.
      0 — the only matching party is a frequent name (a state, "United States",
          a generic government plaintiff), which alone is too weak to mean much
          — shown only when nothing better was found.

    Returns -1 when the names don't match (the 0.6 per-side floor mirrors
    :func:`name_match_score`)."""
    q_parties = name_parties(query)
    c_parties = name_parties(candidate)
    if not q_parties or not c_parties:
        # One-sided name ("In re Gault") or unparseable caption: a whole-set
        # overlap stands in, treated as a distinctive one-party hit.
        q = set(name_tokens(query))
        c = set(name_tokens(candidate))
        return 1 if q and party_overlap(q, c) >= 0.6 else -1

    def m(qp: set[str], cp: set[str]) -> bool:
        return len(cp) <= MAX_CLEAN_PARTY and party_overlap(qp, cp) >= 0.6

    # Two-party match: the parties must land on *different* candidate sides
    # (requiring opposite sides stops both matching inside one long name —
    # "United States Dist. Court for W. Texas" is not "U.S. v. Texas").  Same
    # orientation as the query (tier 3) beats the swapped caption (tier 2).
    if len(q_parties) == 2 and len(c_parties) == 2:
        (qa, qb), (ca, cb) = q_parties, c_parties
        if m(qa, ca) and m(qb, cb):
            return 3
        if m(qa, cb) and m(qb, ca):
            return 2

    matched = [qp for qp in q_parties if any(m(qp, cp) for cp in c_parties)]
    if not matched:
        return -1
    # One side matched (or both, but on the same candidate party): distinctive
    # unless every matched party is a frequent name.
    return 0 if all(is_common_party(qp) for qp in matched) else 1


def is_the_named_case(name: str, candidate: str) -> bool:
    """Whether *candidate* is the case *name* names, on the names alone — a
    search hit that does not bear the citation asked for, taken for the case
    only on the strength of its caption.  Both parties of an "A v. B" name
    must answer to it: a hit sharing one party with it is another case
    ("Pleasant Grove City v. Summum" is no "Pleasants v. Pleasants"), and
    taking it opened that case in place of the one asked for."""
    if match_tier(name, candidate) < (2 if len(name_parties(name)) == 2
                                        else 1):
        return False
    return name_match_score(name, candidate) >= NAME_MATCH_MIN


#: The states by the words of their Bluebook abbreviation, longest first:
#: (("W", "Va"), "west virginia"), … (("Va",), "virginia").
STATE_ABBR_WORDS: list[tuple[tuple[str, ...], str]] = sorted(
    {(tuple(re.findall(r"[A-Za-z]+", abbr)), name)
     for name, abbr in STATE_BLUEBOOK.items()
     if name != "hawai'i"},
    key=lambda pair: -len(pair[0]))


def state_of_abbreviation(abbr: str) -> str:
    """The state a reporter's or court's abbreviation opens with — "Va." and
    "Va. App." → "virginia", "N.Y.S.2d" → "new york", "W Va" → "west
    virginia" — or "" for a regional, federal or nominative reporter.  The
    words must match whole: "Mont." is no "Mo."."""
    family = reporter_family(abbr or "")
    words = re.findall(r"[A-Za-z]+", family.canonical if family else abbr or "")
    for state_words, name in STATE_ABBR_WORDS:
        if tuple(words[:len(state_words)]) == state_words:
            return name
    return ""


def cite_state(cite: str) -> str:
    """The state whose reports *cite* is to ("2 Va. 319" → "virginia")."""
    m = CITE_PARSE_RE.match((cite or "").strip())
    return state_of_abbreviation(m.group(2)) if m else ""


def state_court_cite(cite: str) -> bool:
    """Whether *cite* is to a state court's reports — a state's own ("43
    Mass. 329", "53 Cal. 2d 284") or a regional reporter ("543 P.3d 440")."""
    return bool(cite_state(cite) or REGIONAL_REPORTER_RE.match(cite or ""))


def filter_to_best_tier(query: str,
                        tagged: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """Across all sources, keep only the best match tier present (see
    :func:`match_tier`): the case as captioned if found, else the swapped
    caption, else distinctive one-party matches, else frequent-name ones.
    Applied to the combined results so a strong hit found by *any* pass
    suppresses the weaker fillers of *every* pass — otherwise the Supreme Court
    pass, searching by relevance, pads a clean query with one-sided state-name
    matches ("Smith v. Arizona" for "Miranda v. Arizona").

    One exception: when the best tier is the as-captioned match (3), a
    swapped-caption match (2) that is itself heavily cited
    (:data:`REVERSED_PARTY_MIN_CITES`) is kept alongside it — a major
    precedent shouldn't vanish just because its caption runs the other way."""
    rated = [
        (match_tier(query, re.sub(
            r"<[^>]+>", "",
            it.get("caseName") or it.get("case_name") or "").strip()),
         bucket, it)
        for bucket, it in tagged
    ]
    best = max((t for t, _b, _it in rated), default=-1)
    out: list[tuple[str, dict]] = []
    for t, bucket, it in rated:
        if t == best:
            out.append((bucket, it))
        elif (best == 3 and t == 2
              and (it.get("citeCount") or 0) >= REVERSED_PARTY_MIN_CITES):
            # Re-tag the heavily-cited swapped-caption match into its own bucket
            # so the as-captioned matches don't crowd it out of the display.
            out.append(("reversed", it))
    return out


def scholar_result_identity(url: str) -> str:
    """Stable opinion identity carried by a Scholar ``case=`` URL."""
    try:
        values = urllib.parse.parse_qs(
            urllib.parse.urlparse(url or "").query
        ).get("case") or []
    except Exception:
        values = []
    sid = str(values[0]).strip() if values else ""
    return f"scholar:{sid}" if sid.isdigit() else ""


def case_signature(name: str, cite: str, year: str, court: str = "",
                   *, include_name: bool = True,
                   opinion_id: str = "") -> dict:
    """Structured identity of a case for spotlight de-duplication:

    * ``cites``  — exact reporter citations as (series, volume, page) tuples;
    * ``series`` — the reporter series those citations belong to;
    * ``nk``     — a name key (order-insensitive party tokens + the decision
      year), or ``None`` when the name is suppressed (a reverse-caption match);
    * ``court``  — the normalized court id, or "" when the source doesn't say.

    Reporter spelling is normalized ("410 U.S. 113" and "410 US 113" collapse),
    and a citation string carrying parallel cites ("59 N.W.2d 336, 157 Neb.
    226") contributes all of them.  :func:`same_case` compares two signatures."""
    cites: set[tuple[str, str, str]] = set()
    series: set[str] = set()
    for part in re.split(r"[;,]", re.sub(r"<[^>]+>", "", cite or "")):
        m = CITE_PARSE_RE.match(part.strip())
        if m:
            rep = reporter_key(m.group(2))
            if rep:
                cites.add((rep, m.group(1), m.group(3)))
                series.add(rep)
    nk = None
    if include_name:
        toks = name_tokens(name)
        if toks:
            nk = "n:" + " ".join(sorted(set(toks)))
            yr = re.sub(r"\D", "", year or "")
            if yr:
                nk += ":" + yr
    return {
        "nk": nk, "cites": cites, "series": series,
        "court": re.sub(r"[^a-z0-9]", "", (court or "").lower()),
        "opinion_id": str(opinion_id or "").strip().lower(),
        "name": re.sub(r"<[^>]+>", "", name or "").strip()
        if include_name else "",
    }


def same_case(a: dict, b: dict) -> bool:
    """Whether two case signatures (see :func:`case_signature`) denote one
    case.  An exact shared reporter citation settles it outright.  Otherwise the
    names-with-year must match *and* the two must not actively disagree: two
    known-but-different courts, or two distinct citations within the same
    reporter series, mark genuinely different cases (a common caption like
    "McGuire v. McGuire" recurs across jurisdictions and even years).  A court
    known to one side but not the other is not a disagreement — the cases may
    still be one, so name-and-year still merges them.  Parallel citations in
    different series ("59 N.W.2d 336" and "157 Neb. 226") do not disagree, so a
    case reported two ways still collapses to one row.

    A shared citation is not proof when the two names have no party in
    common: a page can open more than one case, and a reporter normalized
    past its nominatives files several under one cite — CourtListener has
    Pleasants v. Pleasants, Commonwealth v. Carter and Swope v. Chambers all
    at "2 Va. 319", which came out as a single row.  A shared frequent name
    ("Commonwealth") is no party in common; one source's "Com." for
    another's "Commonwealth" still is, by the other party."""
    if (
        a.get("opinion_id")
        and a["opinion_id"] == b.get("opinion_id")
    ):
        return True
    if a["cites"] & b["cites"]:
        na, nb = a.get("name") or "", b.get("name") or ""
        return not (na and nb and max(match_tier(na, nb),
                                      match_tier(nb, na)) <= 0)
    if a["nk"] and a["nk"] == b["nk"]:
        if a["court"] and b["court"] and a["court"] != b["court"]:
            return False
        # A recent Supreme Court caption/year can cover the merits opinion,
        # separate writings, and several orders before any reporter cite has
        # been assigned.  Keep those rows distinct unless the exact Scholar
        # opinion id above proves they are the same writing.
        if (
            "scotus" in {a["court"], b["court"]}
            and (not a["cites"] or not b["cites"])
        ):
            return False
        if a["series"] & b["series"]:
            return False
        return True
    return False
