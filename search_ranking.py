"""What a search shows first.

A query is read as a case's name, a phrase or either; results from different
sources are merged and capped; and the Supreme Court's opinions on the merits
come before its orders and before the opinions of the courts below.
"""

from __future__ import annotations

import datetime as _dt
import html as _html
import re
import urllib.parse
from typing import Optional

from case_matching import (
    match_tier,
    NAME_MATCH_MIN,
    name_match_score,
    name_tokens,
)
from citations import HAND_TYPED_CITE_RE
from cl_parse import parse_cl_html
from court_hints import (
    detect_jurisdiction,
    scholar_source_segments,
    scholar_source_to_court_id,
    scholar_source_year,
    SCOTUS_COURT_ID,
)
from courtlistener import CourtListenerClient


# How many *distinct* cases each spotlight source/court-tier may display.  A
# source over-fetches a couple of spare candidates beyond its cap so that, when
# one of its results duplicates a case already shown by another source, the
# next-best result takes the slot and the source still shows its full quota.
BUCKET_CAPS: dict[str, int] = {
    "index": 3,       # the Supreme Court index on this machine
    "scholar": 6,     # Google Scholar (best of the first results page)
    # Cases on the same page Scholar has only the citation of, opened from
    # static.case.law (see _scholar_citation_case_law_cite).
    "caselaw": 3,
    "opiniondb": 3,   # already-saved Google Scholar opinions
    "exact": 3,       # strict AND match of two distinctive parties
    "ranked": 4,      # CourtListener name matches, ranked by citation count
    "reversed": 2,    # heavily-cited swapped-caption ("Texas v. United States")
    "scotus": 3,      # dedicated Supreme Court pass (catches recent/uncited)
    "juris": 3,       # a single jurisdiction named in the query
    "cl": 3,          # CourtListener citation-lookup results
    "engrep": 1,      # English Reports
    # Google Scholar's first page read as a subject search, shown only when
    # the name filters left the dropdown empty — so it may fill it.
    "phrase": 10,
}

#: The buckets CourtListener's searches fill (see BUCKET_CAPS).
COURTLISTENER_BUCKETS = frozenset(
    {"exact", "ranked", "reversed", "scotus", "juris", "cl"})


#: How few rows count as "the filters left nothing".  One survivor is as much
#: a miss as none: a subject query that happens to share a word with one case
#: name should not be answered by that case alone.
SPOTLIGHT_PHRASE_MAX_ROWS = 1

#: The longest a Supreme Court row from the saved-opinion database or
#: CourtListener waits for Google Scholar's merits-first page before it is
#: shown anyway (see spotlight_rows).  Scholar usually answers in a
#: second or two; a search spaced out behind an earlier request (the fetcher
#: waits about three seconds between them) takes nearer five.
SPOTLIGHT_SCOTUS_HOLD_MS = 6000

#: How long a query read as a phrase waits for Google Scholar's page before
#: CourtListener's full text is searched for it as well.  Scholar answers in
#: a second or two, nearer five when it spaces a search out behind an earlier
#: one; past this it is blocked or stuck, and CourtListener answers instead.
SPOTLIGHT_PHRASE_CL_WAIT_S = 8.0


# --- Reading a Spotlight query: a case's name, or a phrase -----------------
#
# Spotlight searches a case *name* by ranking every source's hits on how
# close their captions are to it, and asks CourtListener three name searches
# that take two or three seconds cold.  A subject or a quotation ("qualified
# immunity clearly established") is none of that: it is Google Scholar's
# full-text page, as Scholar ranked it, that answers it.  A query plainly
# one or the other is read so from the start; one that might be either is
# searched as a name, and read as a phrase the moment Scholar's page shows
# that no case is called that (see spotlight_rows).
#
# Checked against the names of the saved opinions, the English Reports and
# the reprinted volumes as a reader would type them — without the "v.", or
# one side alone, six words at most: 196 of 66,619 are read as phrases,
# nearly all of them old English captions ("Lateward, an Infant", "Hall
# was heard"); of the saved opinions' names, 7 of 3,373.

#: Quotation marks around words: an exact phrase, in Google Scholar's syntax.
QUOTED_PHRASE_RE = re.compile(r'["“”„][^"“”„]*[A-Za-z][^"“”„]*["“”„]')

#: What marks a query as a case's name whatever else it holds: the "v.", a
#: procedural opening ("In re", "Ex parte", "Matter of", "Estate of"), "ex
#: rel.", "et al.", a business's suffix ("Inc.", "Co.") or a Bluebook
#: contraction ("Ass'n", "Comm'n", "Nat'l", "Att'y", "Dep't", "Env't") —
#: but not a sentence's "don't" or "isn't".
CASE_NAME_MARK_RE = re.compile(
    r"\s+vs?\.?\s+"
    r"|^\s*(?:in\s+re|ex\s+parte|(?:in\s+(?:the\s+)?)?matter\s+of"
    r"|estate\s+of|petition\s+of|application\s+of|re:)(?!\w)"
    r"|\bex\s+rel\b|\bet\s+al\b"
    r"|(?<![\w'’-])(?:inc|corp|co|ltd|llc|l\.l\.c|llp|plc|bros|bd|univ"
    r"|cnty|twp|ry|r\.r)\.?(?![\w'’-])"
    r"|\b[A-Za-z]+['’](?:n|l|y|r|x|rs|ns)\b"
    r"|\b[A-Za-z]*[A-MO-Za-mo-z]['’]t\b",
    re.IGNORECASE)

#: Words a sentence or a subject is made of and a caption all but never
#: holds: the verbs of being and the modals, negation, pronouns, the
#: subordinating conjunctions.  Left out on purpose: the small words names
#: of every kind use ("of", "the", "and", "for", "to" — "Friends of the
#: Earth", "Right to Life"); words that are surnames as well ("May", "Will",
#: "More", "Do", "He", "How"); and words a Bluebook abbreviation reads as
#: once its period is gone ("Am.", "No.", "So.", "Can.").  "his", "her" and
#: "their" are in old captions ("by her Next Friend") and phrases hardly
#: need them.
PHRASE_WORDS = frozenset("""
is are was were be been being not nor but if unless whether because although
though whereas that which whose what when where why this these those it its
they them there must shall should would could cannot does did has have had
than then such very only also even just without within into onto she we our
you your
""".split())

#: Words of legal doctrine that no caption the corpora hold is made of.
SUBJECT_WORDS = frozenset("""
immunity immunities doctrine doctrines clause clauses scrutiny preemption
preempt preempts preempted abstention deference mootness ripeness
justiciability justiciable negligence negligent estoppel laches hearsay
admissibility admissible inadmissible warrantless probable suspicion
reasonableness unreasonable arbitrary capricious vagueness overbreadth
overbroad retroactivity retroactive harmless proximate foreseeability
foreseeable punitive irreparable injunctive exclusionary dormant enumerated
waiver forfeiture tolling textualism originalism stare decisis dicta dictum
overruled overruling balancing prong presumption rebuttable scienter
culpability recklessness reckless willful knowingly intentionally
indifference excessive custodial interrogation voluntariness coerced coercion
entrapment jeopardy incrimination ineffective prejudice pretext pretextual
animus heightened compelling narrowly tailored viewpoint takings
nondelegation unconstitutional unconstitutionally constitutionality
procedural substantive deprivation finality preclusion judicata plausibility
pleading pleadings remand jurisdictional conveniens purposeful availment
liability liable malicious clearly plainly reasonably necessarily
substantially materially objectively subjectively facially willfully
wilfully deliberately manifestly erroneous erroneously expressly impliedly
unlawfully lawfully unlawful lawful conscience malice nuisance enrichment
perpetuities restraint punishment threats discretion incitement imminent
warnings disparate unjust intelligible unusual cruel veil expectation
possession
""".split())

#: The last word of a subject search for a test or a rule of law ("felony
#: murder rule", "good faith exception"), in a query of three words or more
#: — of two it is as often a surname ("Strong Rule", "Deane Test").
SUBJECT_TAIL_WORDS = frozenset("""
rule rules test tests standard exception requirement requirements factors
analysis framework
""".split())

#: Latin a lawyer searches for and a caption does not hold.
LATIN_PHRASE_RE = re.compile(
    r"\b(?:mens\s+rea|actus\s+reus|de\s+novo|de\s+minimis|res\s+ipsa"
    r"|res\s+judicata|habeas\s+corpus|prima\s+facie|per\s+se|sua\s+sponte"
    r"|ultra\s+vires|ex\s+post\s+facto|voir\s+dire|nunc\s+pro\s+tunc"
    r"|in\s+pari\s+delicto|quantum\s+meruit|respondeat\s+superior"
    r"|parens\s+patriae|in\s+loco\s+parentis|ejusdem\s+generis"
    r"|expressio\s+unius|noscitur\s+a\s+sociis|contra\s+proferentem"
    r"|ab\s+initio|inter\s+alia)\b", re.IGNORECASE)

#: A word as the reader typed it: not a piece of a hyphenated or slashed
#: one ("Match-e-be-nash-she-wish", "d/b/a").
QUERY_WORD_RE = re.compile(
    r"(?<![/\w'’-])[A-Za-z]+(?:['’][A-Za-z]+)*(?![/\w'’-])")


def spotlight_query_kind(query: str) -> str:
    """How Spotlight is to search *query*: ``"name"`` for a case's name or
    citation, ``"phrase"`` for a subject or a quotation — Google Scholar's
    full-text page, shown as it comes — and ``"either"`` for words that
    could be both ("qualified immunity", "Citizens United"), searched as a
    name and read as a phrase as soon as Scholar finds no case called that.

    A citation, a "v." or another mark of a caption makes a name, whatever
    else the query holds; quotation marks make a phrase.  Otherwise a phrase
    is told by a word no caption uses (see :data:`PHRASE_WORDS`,
    :data:`SUBJECT_WORDS`, :data:`LATIN_PHRASE_RE`), and a single word is
    always a name ("Miranda", "Chevron")."""
    q = re.sub(r"\s+", " ", query or "").strip()
    if not q or HAND_TYPED_CITE_RE.search(q):
        return "name"
    if CASE_NAME_MARK_RE.search(q) or detect_jurisdiction(q):
        return "name"
    if QUOTED_PHRASE_RE.search(q):
        return "phrase"
    if len(re.findall(r"[A-Za-z]+", q)) < 2:
        return "name"
    if LATIN_PHRASE_RE.search(q):
        return "phrase"
    words = QUERY_WORD_RE.findall(q)
    if len(words) >= 3 and words[-1].lower() in SUBJECT_TAIL_WORDS:
        return "phrase"
    for i, word in enumerate(words):
        low = word.lower().replace("’", "'")
        if low in PHRASE_WORDS or low in SUBJECT_WORDS or low.endswith("n't"):
            return "phrase"
        # "a" and "an" typed in lower case ("A" may be an initial), and not
        # a name's "for a" ("Citizens for a Better Environment").
        if word in ("a", "an") and not (i and words[i - 1].lower() == "for"):
            return "phrase"
    return "either"


def has_meaning(query: str) -> bool:
    """Whether *query* says something to search by the meaning of: not a
    case's name or citation alone, which finds cases of no relation
    ("Monroe v. Pape", Glossip v. Oklahoma), but a question that holds one
    does ("when does Terry v. Ohio allow a frisk")."""
    return (spotlight_query_kind(query) != "name"
            or any(word.lower() in PHRASE_WORDS
                   for word in QUERY_WORD_RE.findall(query)))


def spotlight_phrase_page(scholar_page: list, rows_shown: int,
                          is_reporter_cite: bool,
                          top_listed: bool = False) -> list:
    """Google Scholar's first results page, to be shown as a subject search —
    or nothing, when the dropdown should be left as it is.

    Spotlight ranks Scholar and CourtListener hits on how close each case
    *name* is to the query, and drops the rest.  That is right when the query
    is a caption and wrong when it is a subject ("qualified immunity clearly
    established"), where every hit is dropped and the dropdown comes back all
    but empty.  So when the name pass leaves at most
    :data:`SPOTLIGHT_PHRASE_MAX_ROWS` rows, Scholar's own page is offered as
    it stands — the query read as a phrase, which is what it turned out to be.
    For a query that might not be a name (see :func:`spotlight_query_kind`)
    that is decided as soon as Scholar's page is in; for a name, once every
    source has answered.

    A query carrying a reporter citation is exempt: it pins one case, so
    finding none of it is a genuine miss rather than a filtering accident.
    So is a name whose one row is Scholar's own first result (*top_listed*,
    which the caller gives only for a query read as a name): Scholar put the
    case of that name first — "Palsgraf", whose page opens with the case's
    citation, and which CourtListener, when it does not answer, adds no rows
    to.  Words that may be either ("Terry stop") still read as a phrase:
    there the case the words begin with is often Scholar's first result.
    """
    if is_reporter_cite or rows_shown > SPOTLIGHT_PHRASE_MAX_ROWS:
        return []
    if rows_shown and top_listed:
        return []
    return list(scholar_page or [])


def prefer_source(new_bucket: str, shown_bucket: str) -> bool:
    """Whether a *new* result should take over an already-shown duplicate from
    *shown_bucket*.  The Google Scholar opinion page is the app's first-choice
    source, so a Scholar hit replaces a CourtListener row for the same case
    rather than being dropped; every other collision keeps the row already
    shown (first arrival wins).

    A case Scholar lists by its citation alone (``caselaw``, opened from
    static.case.law) takes over a CourtListener row of it: Scholar has said
    it has no text, so the row opens without asking it."""
    if new_bucket == "scholar" and shown_bucket == "opiniondb":
        return True
    if new_bucket == "caselaw":
        return shown_bucket in COURTLISTENER_BUCKETS
    scholar_sources = {"scholar", "opiniondb"}
    return (
        new_bucket in scholar_sources
        and shown_bucket not in scholar_sources
    )


def rank_scholar_spotlight_results(
    query: str, results: list, limit: int,
) -> list:
    """Rank a Scholar name-search page, each Supreme Court case led by its
    merits opinion.

    Match tier and caption closeness remain authoritative: rows are ordered by
    them, Scholar's own order breaking ties, and only the best tier present is
    kept.  Within that order :func:`scotus_merits_first` then moves each
    Supreme Court case's merits opinion ahead of the orders filed under its
    caption, and ahead of the decisions below it, and drops a second listing
    of one writing.
    """
    scored = [
        (
            match_tier(query, getattr(result, "title", "") or ""),
            name_match_score(
                query, getattr(result, "title", "") or "",
            ),
            index,
            result,
        )
        for index, result in enumerate(results)
    ]
    scored = [row for row in scored if row[1] >= NAME_MATCH_MIN]
    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    best_tier = scored[0][0] if scored else -1
    ranked = [
        result for tier, _score, _index, result in scored
        if tier == best_tier
    ]
    return scotus_merits_first(ranked)[:limit]


# A Supreme Court case reaches Google Scholar as a family of writings under one
# caption: the merits opinion, and the orders issued along the way — the grant
# of certiorari, a stay, argument and briefing motions, a recall of the
# judgment — some with a dissent of their own.  A caption search lists them in
# Scholar's relevance order, and that often puts an order first.  Citation
# counts do not settle it: a stay with a dissent, even a bare grant of
# certiorari that the courts below cite as "cert. granted", can be cited more
# often than a merits opinion only months old; and the orders of an earlier
# Term carry an earlier year than the merits opinion they led to.  So what
# gives an order away is what its snippet says.  Nor is the newest writing
# the merits opinion: one caption can name several cases ("United States v.
# Texas", 2023 and 2024), and Scholar's order among them is kept.

# What an order looks like in a Scholar snippet, which for a caption search is
# usually the head of the writing: the Supreme Court Reporter's heading with a
# bare date after the Court's name, where an opinion's reads "Argued … Decided
# …"; or the order's own operative words.
SCOTUS_ORDER_SNIPPET_RE = re.compile(
    r"Supreme\s+Court\s+of\s+(?:the\s+)?United\s+States\.?\s+"
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\b"
    r"|\bIT\s+IS\s+(?:HEREBY\s+)?ORDERED\b"
    r"|^[\W\d]*(?:the\s+)?(?:motions?|applications?|petitions?)\s+"
    r"(?:of|for|to|by)\b"
    r"|\b(?:motions?|applications?|petitions?)\b[^.]{0,160}?\b(?:is|are)\s+"
    r"(?:hereby\s+)?(?:granted|denied|dismissed)\b"
    r"|\b(?:is|are)\s+directed\s+to\s+file\b"
    r"|\bpresented\s+to\s+(?:the\s+Chief\s+)?Justice\b"
    r"|\b(?:certiorari|rehearing)\s+(?:granted|denied|dismissed)\b"
    r"|\bfor\s+further\s+consideration\s+in\s+light\s+of\b"
    r"|\b(?:dissent(?:s|ing)?|concur(?:s|ring)?|statement)\b[^.]{0,40}?"
    r"\b(?:from|in|respecting)\s+the\s+(?:denial|grant)\b"
    r"|\bdissent(?:s|ing)?\s+from\s+the\s+Court(?:'s|’s)\s+"
    r"(?:decision|order|refusal)\s+to\b"
    r"|\bthe\s+Court(?:'s|’s)?\s+(?:today\s+)?(?:issues|grants|denies)\b"
    r"[^.]{0,60}?\b(?:stay|application|certiorari|motion|petition|"
    r"rehearing|injunction)",
    re.IGNORECASE,
)

# A U.S. Reports citation in a Scholar byline: "607 US 71", or "608 US __" for
# a decision whose page is not yet fixed.  Of two listings of one writing (the
# slip opinion and the reported one) it marks the one to keep.
US_REPORTS_CITE_RE = re.compile(
    r"\b\d{1,3}\s+U\.?\s?S\.?\s+(?:\d{1,4}\b|_{2,})")

# How many years before the Supreme Court's decision a lower-court decision
# under the same caption may be and still be taken for the decision below it.
SCOTUS_BELOW_YEARS = 5


def looks_like_scotus_order(snippet: str) -> bool:
    """Whether a Supreme Court writing's Scholar snippet reads as an order —
    see :data:`SCOTUS_ORDER_SNIPPET_RE`.  A per curiam opinion does not."""
    text = re.sub(r"\s+", " ", snippet or "").strip()
    if not text or re.search(r"\bper\s+curiam\b", text, re.IGNORECASE):
        return False
    return bool(SCOTUS_ORDER_SNIPPET_RE.search(text))


def scholar_year(result) -> int:
    year = scholar_source_year(getattr(result, "source", "") or "")
    return int(year) if year.isdigit() else 0


def scholar_cited_by(result) -> int:
    return int(getattr(result, "cited_by", 0) or 0)


def same_caption(a: str, b: str) -> bool:
    """Whether two case names are one caption as written, allowing for the
    abbreviations and trimmed parties Scholar's titles vary by ("Bost v.
    Illinois State Bd. of Elections" / "... Board of Elections")."""
    ta, tb = set(name_tokens(a)), set(name_tokens(b))
    if ta and ta == tb:
        return True
    return match_tier(a, b) == 3 or match_tier(b, a) == 3


def index_of(rows: list, row) -> int:
    """Position of *row* itself in *rows* (Scholar results are dataclasses,
    which compare equal field by field)."""
    return next(i for i, other in enumerate(rows) if other is row)


def scotus_merits_first(rows: list) -> list:
    """Reorder ranked Scholar rows so each Supreme Court case leads with its
    merits opinion.

    A case's writings are its Supreme Court rows under one caption, of any
    year.  The one to lead them is the first that does not read as an order
    (:func:`looks_like_scotus_order`) — or, of the writings from that one's
    year, the most cited, since the orders beside a merits opinion are cited
    far less once it has been out a while.  It moves to the first of the
    case's places and, unless it reads as an order itself, ahead of the
    lower-court rows under that caption from the years just before it: the
    decisions it reviewed.  Every other row keeps its place and order.
    Scholar lists some writings twice, as the slip opinion and as reported;
    the second listing, with the same year and snippet, is dropped.
    """
    def court(row) -> str:
        return scholar_source_to_court_id(getattr(row, "source", "") or "")

    def title(row) -> str:
        return getattr(row, "title", "") or ""

    def is_order(row) -> bool:
        return looks_like_scotus_order(getattr(row, "snippet", "") or "")

    def reported(row) -> bool:
        segs = scholar_source_segments(getattr(row, "source", "") or "")
        return len(segs) >= 2 and bool(US_REPORTS_CITE_RE.search(segs[0]))

    groups: list[list] = []
    for row in rows:
        if court(row) != SCOTUS_COURT_ID:
            continue
        for group in groups:
            if same_caption(title(group[0]), title(row)):
                group.append(row)
                break
        else:
            groups.append([row])

    dropped: set[int] = set()
    for group in groups:
        seen: set[tuple] = set()
        kept_first = sorted(
            group, key=lambda r: (reported(r), scholar_cited_by(r)),
            reverse=True,
        )
        for row in kept_first:
            snippet = re.sub(
                r"[\W_]+", " ", getattr(row, "snippet", "") or "",
            ).strip().lower()
            if len(snippet) < 60:
                continue
            key = (scholar_year(row), snippet)
            if key in seen:
                dropped.add(id(row))
            else:
                seen.add(key)
    out = [row for row in rows if id(row) not in dropped]

    for group in groups:
        members = [row for row in group if id(row) not in dropped]
        candidates = [row for row in members if not is_order(row)] or members
        year = scholar_year(candidates[0])
        lead = max(
            (row for row in candidates if scholar_year(row) == year),
            key=lambda r: (scholar_cited_by(r), -index_of(out, r)),
        )
        target = min(index_of(out, row) for row in members)
        if year and not is_order(lead):
            for i in range(target):
                row = out[i]
                below = scholar_year(row)
                if (court(row) != SCOTUS_COURT_ID and below
                        and year - SCOTUS_BELOW_YEARS <= below <= year
                        and same_caption(title(row), title(lead))):
                    target = i
                    break
        at = index_of(out, lead)
        if at != target:
            out.insert(target, out.pop(at))
    return out


def supreme_court_writing_urls(results: list, name: str, decided: str,
                               writing: str = "merits") -> list:
    """The Google Scholar pages that may be one Supreme Court writing — the
    one decided *decided* (an ISO date) — from a search for its case's name,
    likeliest first.

    A caption search lists the whole family — the merits opinion and the
    orders around it, over more than one Term — and a Scholar result shows
    only a year.  So the year narrows it; then a snippet that prints the
    exact date leads, and after it the merits opinion
    (:func:`rank_scholar_spotlight_results`) — or, for *writing* "order",
    the writings that read as orders.  Only the page itself can say which
    day it was decided (:func:`page_decided_on`): a writing Scholar has not
    got yet leaves the others of its year in the list."""
    year = (decided or "")[:4]
    if not year.isdigit():
        return []
    ranked = rank_scholar_spotlight_results(name, results, len(results))
    rows = [r for r in ranked
            if scholar_source_to_court_id(getattr(r, "source", "") or "")
            == SCOTUS_COURT_ID and scholar_year(r) == int(year)]
    try:
        day = _dt.date.fromisoformat(decided[:10])
        printed = f"{day:%B} {day.day}, {day.year}"
    except ValueError:
        printed = ""

    def dated(r) -> bool:
        return bool(printed) and printed in (r.snippet or "")

    def order(r) -> bool:
        return looks_like_scotus_order(r.snippet)

    if writing == "order":
        rows.sort(key=lambda r: (not dated(r), not order(r)))
    else:
        rows.sort(key=lambda r: (not (dated(r) and not order(r)), order(r)))
    return [r.url for r in rows]


def page_decided_on(fetched, decided: str) -> bool:
    """Whether a fetched opinion page, ``(url, html)``, prints *decided* (an
    ISO date) as the day it was decided."""
    try:
        import opinion_db
        record = opinion_db.extract_record(*fetched) or {}
    except Exception as exc:
        print(f"[cite-pdf] reading the decision date failed: {exc}")
        return False
    return bool(decided) and \
        str(record.get("date_filed") or "")[:10] == decided[:10]


def is_scotus_order_item(item: dict) -> bool:
    """True for a SCOTUS "order" entry — a docket/order with no real opinion —
    which the main search routes out of the primary results and the spotlight
    likewise drops.  A genuine opinion is recognized by either having been
    cited by other cases (the top-level ``citeCount``) or citing cases itself
    (its main opinion's outbound ``cites``); an order does neither.

    The inbound ``citeCount`` check is essential: CourtListener leaves the
    outbound ``cites`` array empty in *search* payloads even for foundational
    opinions (Marbury v. Madison, cited ~6000 times, comes back with
    ``cites == []``), so keying on outbound cites alone wrongly discards them —
    which made name searches for such cases return nothing at all."""
    court_val = str(item.get("court_id") or item.get("court") or "")
    if "scotus" not in court_val.lower():
        return False
    if (item.get("citeCount") or 0) > 0:
        return False
    opinions = item.get("opinions") or []
    main_op = max(opinions, key=lambda o: len(o.get("cites") or []),
                  default=None)
    cites_count = len(main_op.get("cites") or []) if main_op else 0
    return cites_count <= 2


def courtlistener_main_opinion(item: dict) -> dict:
    """The opinion represented most strongly by a CourtListener search hit."""
    return max(
        item.get("opinions") or [],
        key=lambda opinion: len(opinion.get("cites") or []),
        default={},
    )


def courtlistener_result_snippet(item: dict, limit: int = 300) -> str:
    """Plain-text search snippet carried by a CourtListener result."""
    main_op = courtlistener_main_opinion(item)
    raw = (
        main_op.get("snippet")
        or item.get("snippet")
        or item.get("text")
        or ""
    )
    text = _html.unescape(re.sub(r"<[^>]+>", " ", str(raw)))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        return text[:limit].rstrip() + "…"
    return text


CL_OPINION_ID_RE = re.compile(r"/opinions?/(\d+)(?:/|$)")
CL_FRONT_MATTER_RE = re.compile(
    r"^(?:"
    r"(?:chief\s+)?justice\s+\S+.*(?:delivered|announced|filed|concurring|"
    r"dissenting)|"
    r"per\s+curiam\.?|"
    r"(?:argued|submitted|decided|filed)\b|"
    r"(?:no\.?|nos\.?|docket\s+no\.?)\s+\S+|"
    r"(?:appeal|certiorari)\s+from\b|"
    r"(?:before|present):\s|"
    r"(?:counsel|attorneys?)\s+for\b"
    r")",
    re.IGNORECASE,
)


def courtlistener_opinion_id(item: dict) -> Optional[int]:
    """Return the main nested opinion ID from a search-shaped result."""
    opinion = courtlistener_main_opinion(item)
    for value in (
        opinion.get("id"),
        opinion.get("resource_uri"),
        opinion.get("absolute_url"),
        opinion.get("download_url"),
    ):
        if isinstance(value, int):
            return value
        value = str(value or "").strip()
        if value.isdigit():
            return int(value)
        match = CL_OPINION_ID_RE.search(value)
        if match:
            return int(match.group(1))
    return None


def courtlistener_opinion_preview(raw: str, limit: int = 300) -> str:
    """Extract the first real prose paragraph from a full CL opinion.

    Search snippets highlight the matching text.  For a case-name search that
    is usually the caption, so Spotlight instead fetches the opinion itself
    and skips captions, court/date headings, and opinion-author bylines.
    """
    raw = str(raw or "").strip()
    if not raw:
        return ""

    paragraphs: list[tuple[str, str]] = []
    if re.search(r"<[A-Za-z][^>]*>", raw):
        blocks, _footnotes = parse_cl_html(raw)
        paragraphs = [
            (str(getattr(block, "kind", "para")), block.text())
            for block in blocks
        ]
    else:
        # CourtListener's plain_text field uses blank lines for paragraph
        # breaks and single newlines for hard wrapping within a paragraph.
        for chunk in re.split(r"(?:\r?\n\s*){2,}", raw):
            paragraphs.append(("para", re.sub(r"\s*\r?\n\s*", " ", chunk)))

    fallback = ""
    for kind, paragraph in paragraphs:
        text = _html.unescape(re.sub(r"<[^>]+>", " ", str(paragraph)))
        text = re.sub(r"\s+", " ", text).strip()
        if not text or kind in {"center", "heading"}:
            continue
        if not fallback and len(text) >= 30:
            fallback = text
        # Skip the common front matter that is not opinion prose.
        if CL_FRONT_MATTER_RE.search(text):
            continue
        if re.search(r"\b(?:v\.?|versus)\s+", text, re.IGNORECASE):
            caption_probe = re.sub(
                r"\b(?:v\.?|versus)\s+", " versus ", text,
                flags=re.IGNORECASE,
            )
            if not re.search(r"[.!?]", caption_probe):
                continue
        letters = [char for char in text if char.isalpha()]
        if letters and len(text.split()) < 20:
            upper_ratio = sum(char.isupper() for char in letters) / len(letters)
            if upper_ratio > 0.78:
                continue
        # A substantive paragraph normally has at least a short sentence.  We
        # still retain the first longer candidate as a fallback for unusually
        # terse or poorly segmented source material.
        if len(text) < 40 or len(text.split()) < 7:
            continue
        return text[:limit].rstrip() + ("…" if len(text) > limit else "")

    if fallback:
        return fallback[:limit].rstrip() + ("…" if len(fallback) > limit else "")
    return ""


def courtlistener_full_opinion_preview(
    client: CourtListenerClient, item: dict, limit: int = 300,
) -> str:
    """Fetch and summarize the main opinion for one Spotlight result."""
    opinion_ids: list[int] = []
    direct_id = courtlistener_opinion_id(item)
    if direct_id is not None:
        opinion_ids.append(direct_id)

    if not opinion_ids:
        cluster_id = item.get("cluster_id") or item.get("id")
        if cluster_id:
            cluster = client.get_cluster(int(cluster_id), fields="sub_opinions")
            for ref in cluster.get("sub_opinions") or []:
                if isinstance(ref, int):
                    opinion_ids.append(ref)
                    continue
                match = CL_OPINION_ID_RE.search(str(ref or ""))
                if match:
                    opinion_ids.append(int(match.group(1)))

    for opinion_id in opinion_ids:
        preview = courtlistener_opinion_preview(
            client.get_opinion_text(opinion_id), limit=limit,
        )
        if preview:
            return preview
    return ""


def courtlistener_search_pages(
    client: CourtListenerClient,
    query: str,
    *,
    max_results: Optional[int],
    **search_kwargs,
):
    """Yield cursor-paginated search pages capped at an exact result total.

    CourtListener's search endpoint pages at no more than 20 results and may
    return 20 even when a smaller ``page_size`` is requested.  The main-window
    selector therefore controls the total locally: pages are followed until
    the requested count is reached, and the last page is sliced as needed.

    Each yielded tuple is ``(page, done, exhausted)``.  ``done`` means the UI
    should stop loading; ``exhausted`` distinguishes reaching the end of the
    API result set from intentionally stopping at the user's limit.
    """
    if max_results is not None and max_results <= 0:
        return

    loaded = 0
    cursor = None
    seen_cursors: set[str] = set()
    while True:
        data = client.search(
            query,
            cursor=cursor,
            page_size=20,
            **search_kwargs,
        )
        api_results = list(data.get("results") or [])
        results = api_results
        if max_results is not None:
            remaining = max_results - loaded
            results = api_results[:remaining]
        loaded += len(results)

        next_url = data.get("next") or ""
        next_cursor = None
        if next_url:
            parsed = urllib.parse.urlparse(next_url)
            next_cursor = urllib.parse.parse_qs(
                parsed.query
            ).get("cursor", [None])[0]

        exhausted = (
            not next_cursor
            or next_cursor in seen_cursors
            or not api_results
        )
        limit_reached = (
            max_results is not None and loaded >= max_results
        )
        done = exhausted or limit_reached
        page = dict(data)
        page["results"] = results
        yield page, done, exhausted
        if done:
            break

        seen_cursors.add(next_cursor)
        cursor = next_cursor


def main_view_scotus_order(
    item: dict, today: Optional[_dt.date] = None,
) -> bool:
    """Whether the main search should put a SCOTUS row in its orders pane.

    CourtListener's inbound ``citeCount`` is the stronger minor-order signal
    once an opinion has had time to be cited. Decisions from the trailing
    twelve months retain the former outbound-citation heuristic because even a
    merits opinion can legitimately have no inbound citations yet.
    """
    court_val = str(item.get("court_id") or item.get("court") or "").lower()
    if "scotus" not in court_val:
        return False

    current = today or _dt.date.today()
    try:
        cutoff = current.replace(year=current.year - 1)
    except ValueError:  # February 29
        cutoff = current.replace(year=current.year - 1, day=28)
    filed_raw = str(item.get("dateFiled") or item.get("date_filed") or "")[:10]
    try:
        filed = _dt.date.fromisoformat(filed_raw)
    except ValueError:
        filed = None

    if filed is not None and filed >= cutoff:
        opinions = item.get("opinions") or []
        main_op = max(
            opinions,
            key=lambda opinion: len(opinion.get("cites") or []),
            default=None,
        )
        return (
            main_op is not None
            and len(main_op.get("cites") or []) <= 2
        )
    return is_scotus_order_item(item)


#: A saved Supreme Court writing at least this long (its stored record, in
#: bytes) is an opinion: an order runs to a kilobyte or so, one with a dissent
#: to a few, a merits opinion with its separate writings to tens.  Shorter
#: ones may be either — a summary per curiam can be as short as a dissent.
SAVED_SCOTUS_OPINION_BYTES = 20_000


def saved_merits_first(hits: list[dict]) -> list[dict]:
    """Saved Supreme Court writings under one caption, the merits opinion
    first.

    The writing first in line keeps its place unless another under its
    caption is at least four times its length (the stored record's ``size``):
    a merits opinion beside an order, which the year and name ordering can
    put first — an order after the decision is from the same year.  The
    longest then leads.  Two opinions of like length are two cases under one
    caption, and stay as they are; so does every other hit."""
    groups: list[list[dict]] = []
    for hit in hits:
        if str(hit.get("court") or "").strip().lower() != SCOTUS_COURT_ID:
            continue
        name = str(hit.get("name") or "")
        for group in groups:
            if same_caption(str(group[0].get("name") or ""), name):
                group.append(hit)
                break
        else:
            groups.append([hit])
    out = list(hits)

    def size(hit: dict) -> int:
        return int(hit.get("size") or 0)

    for group in groups:
        first = group[0]
        lead = max(group, key=size)
        if size(lead) < 4 * size(first) or lead is first:
            continue
        at, target = index_of(out, lead), index_of(out, first)
        out.insert(target, out.pop(at))
    return out
