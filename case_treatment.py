"""What a passage of a later opinion says has become of a case: that it was
overruled, abrogated, superseded by a statute or reversed, or that a court
disapproved it or would not follow it.

:func:`read` takes the passage's own words for it.  "Overruled" near a case's
name is seldom about the case: a court overrules objections, a party asks for
a precedent to be overruled, an opinion says that one was not, and another
case's history follows a parenthetical that mentions this one ("(citing
Miranda), overruled on other grounds by …").  So a passage counts only where
its grammar says that the case is what was overruled:

* its citation's own history: "X v. Y, 1 U.S. 2 (1800), overruled by …";
* a verb it is the object of: "overruling X", "we overrule our decision in X";
* a sentence it is the subject of: "X was overruled", "X is no longer good
  law".

It reads no more than what is said.  Which court said it, and whether it could
overrule the case, are for the reader.

Tkinter-free, and asks nothing of the network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Iterable, Optional

from bluebook_names import abbreviate_case_name
from case_matching import is_common_party, name_tokens

OVERRULED = "overruled"
ABROGATED = "abrogated"
SUPERSEDED = "superseded"
NO_LONGER_LAW = "no longer good law"
REVERSED = "reversed"
VACATED = "vacated"
DISAPPROVED = "disapproved"
NOT_FOLLOWED = "not followed"
QUESTIONED = "questioned"

#: The gravest first.
KINDS = (OVERRULED, ABROGATED, SUPERSEDED, NO_LONGER_LAW, REVERSED, VACATED,
         DISAPPROVED, NOT_FOLLOWED, QUESTIONED)
#: Those that say the case, or some of it, is no longer the law.
GRAVE = frozenset((OVERRULED, ABROGATED, SUPERSEDED, NO_LONGER_LAW,
                   REVERSED, VACATED, DISAPPROVED))

IN_PART = "in part"
OTHER_GROUNDS = "on other grounds"


@dataclass(frozen=True)
class Sign:
    """What a passage says became of the case."""

    kind: str
    #: IN_PART, OTHER_GROUNDS or "" for neither.
    scope: str = ""
    #: What did it, as the passage cites it ("Lawrence v. Texas, 539 U.S.
    #: 558"), "statute", or "" where the passage does not say.
    by: str = ""
    #: The opinion says that it does so itself ("we overrule X").
    here: bool = False
    #: The words that say so: where they begin and end in the passage.
    start: int = 0
    end: int = 0

    @property
    def grave(self) -> bool:
        return self.kind in GRAVE

    @property
    def rank(self) -> tuple:
        """Sorts the gravest first, and the whole case before a part."""
        return (KINDS.index(self.kind), bool(self.scope), not self.by)


# ---------------------------------------------------------------------------
# The case, as an opinion mentions it
# ---------------------------------------------------------------------------

#: Words that open the names of too many parties to stand for one alone.
_VAGUE = frozenset("""
    american national first general united federal international new north
    south east west northern southern eastern western central state city
    town county village department board commissioner commission bank natural
    people commonwealth republic school district public great pacific atlantic
    association committee division bureau office secretary director local
    standard union real estate all one some certain the
""".split())
_LEAD_RE = re.compile(
    r"^(?:(?:in\s+re|ex\s+parte|in\s+the\s+matter\s+of|matter\s+of|the|"
    r"(?:city|town|village|county|borough|township|estate|marriage|state)"
    r"\s+of|"
    # "State ex rel. Oklahoma Bar Ass'n" is known by its relator.
    r"(?:state|people|commonwealth|com\.|united\s+states|u\.\s?s\.)"
    r"(?:\s+of\s+\w+)?\s+ex\s+rel\.?)\s+)+", re.I)
_WORD_RE = re.compile(r"[^\W\d_][\w.&'’-]*")


#: What leads up to a case of a court below the Supreme Court.
_BELOW_RE = re.compile(
    r"\b(?:Circuit|Court\s+of\s+Appeals|District\s+Court|panel)['’]s\s+"
    r"(?:[a-z]+\s+){0,2}?(?:decision|holding|opinion|judgment|ruling)\s+in\s+"
    r"$", re.I)


def _bare(word: str) -> str:
    return re.sub(r"['’]s?$|\.$|,$", "", word)


def _is_everyones(name: str) -> bool:
    """Whether *name* is that of a party to a great many cases: a state, the
    United States."""
    return is_common_party(set(name_tokens(name))) or name in (
        "U.S", "U. S", "N.Y", "N. Y")


def _openings(side: str) -> list[str]:
    """What an opinion calls a party for short: its first word, or its first
    two where the first says too little ("Cooling", "National League")."""
    side = _LEAD_RE.sub("", side.strip())
    words = _WORD_RE.findall(side)
    if not words or is_common_party(set(name_tokens(side))):
        return []
    first = _bare(words[0])
    if len(first) >= 3 and first.lower() not in _VAGUE:
        return [first]
    # "Nat'l League of Cities", "New York Times".
    longer = [_bare(w) for w in words[:3]
              if w.lower() not in ("of", "the", "for", "and", "v.")]
    return [" ".join(longer[:2])] if len(longer) > 1 else []


class NamedCase:
    """A case by the names and citations opinions know it by."""

    def __init__(self, names: Iterable[str], cites: Iterable[str],
                 year: "int | str" = 0) -> None:
        #: When it was decided, where that is known: nothing decided earlier
        #: overruled it.
        self.year = int(str(year)[:4]) if str(year)[:4].isdigit() else 0
        self.cites = [c for c in dict.fromkeys(
            re.sub(r"\s+", " ", c or "").strip() for c in cites)
            if re.match(r"\d+\s+\D|\d{4}-[A-Z]", c)]
        firsts: list[str] = []
        seconds: list[str] = []
        #: Every word of the parties' names, which a short name may go on
        #: into: "Cooling Systems".
        rest: list[str] = []
        #: One party's name and no "v.": "In re Gault".
        self.alone = False
        for name in names:
            name = re.sub(r"<[^>]+>|\s+", " ", name or "").strip()
            if not name:
                continue
            for form in (name, abbreviate_case_name(name) or ""):
                rest += [_bare(w) for w in _WORD_RE.findall(form)
                         if len(w) > 2]
                sides = re.split(r"\s+(?:v|vs)\.?\s+", form, maxsplit=1)
                firsts += _openings(sides[0])
                if len(sides) > 1:
                    seconds += _openings(sides[1])
        self.firsts = list(dict.fromkeys(firsts))
        self.seconds = [s for s in dict.fromkeys(seconds)
                        if s not in self.firsts]
        self._mention_re = self._mentions(list(dict.fromkeys(rest)))
        # Another case of the same first party: "Hill v. Medford" beside a
        # bare "Hill" is what the bare name stands for.
        alike = "|".join(re.escape(first) for first in self.firsts)
        self._rival_re = re.compile(
            rf"\b(?:{alike})\b(?:\s(?:[A-Z][\w.&'’-]*|&|of|the)){{0,4}}?"
            r",?\sv\.?\s[A-Z]"
        ) if alike else None

    @property
    def known(self) -> bool:
        return self._mention_re is not None

    @property
    def shorts(self) -> list[str]:
        """What it may be called for short, likeliest first.  "New York State
        Rifle & Pistol Ass'n v. Cuomo" is not called "New York"."""
        for names in (self.firsts, self.seconds):
            telling = [name for name in names if not _is_everyones(name)]
            if telling:
                return telling
        return self.firsts or self.seconds

    def _mentions(self, rest: list[str]) -> "Optional[re.Pattern]":
        def words(options: list[str]) -> str:
            return "|".join(re.escape(o).replace(r"\ ", r"\s+")
                            .replace("'", "['’]").replace("’", "['’]")
                            for o in sorted(options, key=len, reverse=True))

        # A name may be broken over a line of a scan ("Bow- ers").
        ways: list[str] = []
        # The rest of a party's name: words that are not a sentence's.
        party = (r"(?:,?\s(?:[A-Z][\w.'’&-]*|&|of|the|for|and|in|on|ex|rel\.|"
                 r"et|al\.|d/b/a)){0,14}?,?\s")
        # The rest of the last party's name, as far as it is capitalized.
        tail = (r"(?:,?\s(?:[A-Z][\w.&'’-]*|&|(?:of|for|the|and)"
                r"(?=(?:\sthe)?\s[A-Z])))*")
        first, second = words(self.firsts), words(self.seconds)
        if first and second:
            ways.append(rf"\b(?:{first})\b[.,]?{party}v\.?"
                        rf"{party}(?:{second})\b{tail}")
        elif first:
            ways.append(rf"\b(?:{first})\b[.,]?{party}v\.?\s[A-Z][\w.'’-]*{tail}")
        elif second:
            ways.append(rf"\b[A-Z][\w.'’]*(?:\s[\w.'’&]+){{0,6}}?\sv\.?"
                        rf"{party}(?:{second})\b{tail}")
        for cite in self.cites:
            ways.append(r"(?<!\d)" + r"\s?".join(
                # Scholar and New York leave the periods out.
                r"\.?" if p == "." else re.escape(p) for p in re.findall(r"\d+|[^\W\d]+|[^\w\s]", cite)
            ) + r"(?!\d)")
        full = "|".join(ways)
        either = self.firsts + self.seconds
        shorts = words([name for name in either if not _is_everyones(name)]
                       or either)
        # Not the name of another case that begins or ends with the word:
        # "Smith v. Jones" is not "Smith", nor "Doe v. Smith".
        short = (rf"(?<!\bv\.\s)(?<!\bv\s)\b(?:{shorts})\b"
                 rf"(?:\s(?:&\s)?(?:{words(rest)})\b\.?)*"
                 r"(?!\.?,?\s(?:(?:[A-Z][\w.&'’-]*,?|&|of|for|the|and)\s)"
                 r"{0,6}?v\.?\s)" if shorts else "")
        if not full and not short:
            return None
        parts = []
        if full:
            parts.append(f"(?P<full>{full})")
        if short:
            parts.append(f"(?P<short>{short})")
        return re.compile("|".join(parts))

    def mentions(self, text: str) -> "list[re.Match]":
        if not self.known:
            return []
        found = list(self._mention_re.finditer(text))
        if any(" U.S. " in cite for cite in self.cites):
            # "The Third Circuit's decision in Exxon Mobil", which the
            # Supreme Court's own reversed.
            found = [m for m in found if not _BELOW_RE.search(
                text, max(0, m.start() - 60), m.start())]
        others = [m for m in found if self._is_another(m, text)]
        found = [m for m in found if m not in others]
        full = [m for m in found if m.lastgroup == "full"]
        rivals = others + [m for m in self._rival_re.finditer(text)
                  if not any(m.start() < f.end() and f.start() < m.end()
                             for f in full)] if self._rival_re else []
        if rivals:
            def away(short, others) -> float:
                return min((abs(short.start() - o.start()) for o in others),
                           default=float("inf"))

            found = [m for m in found if m.lastgroup == "full"
                     or away(m, full) <= away(m, rivals)]
        return found

    def _is_another(self, mention: "re.Match", text: str) -> bool:
        """Whether the *mention* is of another case of the same name:
        "Diamond v. Bland, 3 Cal.3d 653 (1970)" is not the one at 11 Cal.3d
        331, nor "State v. Adams, 171 Md. App. 668 (2006)" the decision of
        2008 that reversed it."""
        if mention.lastgroup != "full" or " v" not in mention[0]:
            return False
        if re.search(r"\s(?:[Ii]n|and|as|by|from|under|with)\s[A-Z][^,]*\sv|"
                     r"^[^\s.]{3,}\.\s[A-Z][^,]*\sv", mention[0]):
            # "The reasoning of Hoyt in Taylor v. Louisiana", "overruled
            # Swain. In Batson v. Kentucky": no name at all.
            return False
        cited = _CITED_AT_RE.match(text, mention.end())
        own = [key.split(" ") for key in map(cause_key, self.cites) if key]
        if cited is None or not own:
            return False
        keys = [cause_key(cite).split(" ") for cite in
                re.split(r",\s", cited["cites"]) if cause_key(cite)]
        if not keys or any(key in own for key in keys):
            return False
        year = int(cited["year"] or 0)
        # A year out is a slip, or the term's year for the decision's.
        return (keys[0][1] in {key[1] for key in own}
                or bool(year and self.year and abs(year - self.year) > 1))


# ---------------------------------------------------------------------------
# The words that say it
# ---------------------------------------------------------------------------

_VERBS = {
    "overrul": OVERRULED, "abrogat": ABROGATED, "supersed": SUPERSEDED,
    "supercede": SUPERSEDED, "superced": SUPERSEDED,
    "revers": REVERSED, "rev'd": REVERSED, "rev’d": REVERSED,
    "vacat": VACATED, "disapprov": DISAPPROVED, "repudiat": DISAPPROVED,
    "disavow": DISAPPROVED,
    # Florida's word for it.
    "reced": OVERRULED,
}


def _kind(verb: str) -> str:
    verb = verb.lower()
    return next(kind for stem, kind in _VERBS.items() if stem in verb)


_ADVERBS = (r"(?:(?:being|since|now|later|expressly|explicitly|"
            r"effectively|subsequently|itself|recently|implicitly|impliedly|"
            r"partially|largely|partly|thus|therefore|thereafter|hereby|"
            r"itself|long|finally|also|already|squarely|formally|directly|"
            r"and|essentially|specifically|clearly|necessarily|eventually|"
            r"in\s+(?:effect|turn|part)|sub\s+silentio)\s+)*")

# What may stand between a case's name and the word on its fate: the rest of
# its citation, piece by piece.  Parentheses are read whole, so that a case
# mentioned inside another's never takes the other's history.
_PIECE_RE = re.compile(
    r"\s*(?:\((?:[^()]|\([^()]*\)){0,400}\)|\[[^\[\]]{0,80}\]|"
    r",?\s*(?:(?:supra|infra|ante|post|cert\.\s+(?:denied|granted)|"
    r"reh['’]g\s+denied|aff['’]d|per\s+curiam)\b|"
    r"(?:at|nn?\.|and\s+n\.|pp?\.|¶+|slip\s+op\.)\s*[\d_*–—-]+|"
    r"\d+\s+[A-Z][\w.'’()& ]{0,28}?\s?(?:\d+|_+|—+|-+)(?![\w.])|"
    r"\d[\d*–—-]*(?:\s+n\.\s*\d+)?(?![\w.])))")


def _stops(text: str, at: int) -> list[int]:
    """Where the citation that goes on from *at* may end, the last first."""
    stops = [at]
    while len(stops) < 24:
        m = _PIECE_RE.match(text, stops[-1])
        if m is None or m.end() == stops[-1]:
            break
        stops.append(m.end())
    return stops[::-1]


def _after(pattern: "re.Pattern", text: str, at: int
           ) -> "Optional[re.Match]":
    """*pattern* after a citation that goes on from *at*."""
    return next((m for m in (pattern.match(text, stop)
                             for stop in _stops(text, at)) if m), None)


_HISTORY_RE = re.compile(
    # California once put it in brackets: "[disapproved on other grounds in".
    r"\s*[,;(\[]\s*(?:and\s+|but\s+)?" + _ADVERBS +
    r"(?P<verb>overruled|abrogated|superseded|superceded|disapproved|"
    r"disavowed|receded\s+from|repudiated|rev['’]d|reversed|vacated)\b"
    # The court "overruled the objection"; a citation's history is by, on
    # some grounds, in part, or stands alone.
    r"(?=\s+(?:by|on|in\s+(?:part|relevant|(?-i:[A-Z]))|as\s|per\s|sub\s|and\s|of\s+by|"
    r"for|\d|(?:only\s+)?to\s+the\s+extent|\()|\s*[,;.)\]…]|\s*$)", re.I)

_PASSIVE_RE = re.compile(
    r"\s*,?\s*(?:(?:which|that|itself|and\s+its\s+progeny|"
    r"(?:and|or)\s+[A-Z][\w'’.]+)\s+)?"
    r"(?:should\s+be\s+and\s+now\s+)?"
    r"(?:(?:has|have|had)\s+" + _ADVERBS + r"been|was|is|were|are)\s+"
    + _ADVERBS +
    r"(?P<verb>overruled|abrogated|superseded|superceded|disapproved|"
    r"disavowed|receded\s+from|repudiated|reversed|vacated)\b(?!\s+the\b)", re.I)

# "Not only has Conley been abrogated".
_INVERTED_RE = re.compile(
    r"\bbeen\s+" + _ADVERBS + r"(?P<verb>overruled|abrogated|superseded|"
    r"superceded|disapproved|disavowed|receded\s+from|repudiated)\b", re.I)

_DEAD_RE = re.compile(
    r"\s*,?\s*(?:(?:which|that)\s+)?(?:is|was|are|remains?)\s+"
    r"(?:clearly\s+|plainly\s+|therefore\s+|thus\s+|obviously\s+)?"
    r"(?P<verb>not\s+good\s+law|no\s+longer\s+(?:good\s+law|controlling|binding|viable|"
    r"valid|authoritative|the\s+law))\b", re.I)

_DOUBTED_RE = re.compile(
    r"\s*,?\s*(?:(?:has|have|was|were|is|been)\s+){1,2}" + _ADVERBS +
    r"(?P<verb>called\s+into\s+(?:question|doubt)|"
    r"(?:severely\s+|widely\s+|much\s+)?(?:criticized|undermined|"
    r"questioned|limited\s+to\s+its\s+facts))\b", re.I)

_ACTIVE_RE = re.compile(
    r"\b(?P<verb>overrul(?:ed|ing|es|e)|abrogat(?:ed|ing|es)|"
    r"supersed(?:ed|ing|es)|"
    r"disapprov(?:ed|ing|es|e)(?:\s+of)?|disavow(?:ed|ing|s)?|repudiat(?:ed|ing|es)|"
    r"reced(?:ed|ing|es|e)\s+from)\s+", re.I)

_SPURNED_RE = re.compile(
    r"\b(?P<verb>(?:declin(?:ed|ing|es|e)|refus(?:ed|ing|es|e))\s+to\s+"
    r"(?:follow|adopt|apply)|not\s+follow(?:ing|ed)?(?!\s+(?:from|that))|"
    r"reject(?:ed|ing|s)|disagree(?:d|ing|s)?\s+with|"
    r"criticiz(?:ed|ing|es)|question(?:ed|ing|s)|"
    r"cast(?:s|ing)?\s+(?:serious\s+|some\s+|considerable\s+|grave\s+)?"
    r"doubt\s+(?:up)?on|call(?:ed|s|ing)?\s+into\s+(?:question|doubt)|"
    r"limit(?:ed|ing|s))\s+", re.I)

# Between such a verb and the case: "our holding in", "the infamous decision
# in", "in part".
_LEADING_IN = frozenset("""
    the our its this that their his a an both court courts supreme circuit
    circuits own panel panels prior previous earlier contrary infamous former
    old well-known holding holdings decision decisions rule rules test tests
    case cases precedent precedents ruling rulings opinion opinions result
    results reasoning approach standard doctrine framework dicta dictum
    language portion part parts aspect conclusion analysis majority as well
    in of from set forth announced established adopted articulated stated
    laid down such so-called see expressly explicitly sub silentio line two
    three several cited
""".split())
# Other cases with it: "Aguilar v. Texas, 378 U.S. 108 (1964), and Spinelli".
_OTHERS_RE = re.compile(
    r"(?:[A-Z][\w'’-]*(?:\s[A-Z&][\w'’-]*){0,4}|[A-Z][^;()]{1,60}\sv\.?\s"
    r"[^;()]{1,90}(?:\([^()]{0,80}\)[^;()]{0,40})?)(?:,|,?\s(?:and|or|&))"
    r"(?:\sin)?")


def _leads_in(between: str) -> bool:
    """Whether *between*, from the verb to the case, keeps the case its
    object."""
    words = between.split()
    if words[:1] == ["in"] and words[1:2] != ["part"]:
        return False        # "overruled in Feist"
    while words:
        word = re.sub(r"['’]s?$", "", words[0].strip("“”\"'‘’,")).lower()
        if word and word not in _LEADING_IN and not (
                word.isdigit() or word.endswith("-year-old")):
            break
        words.pop(0)
    rest = " ".join(words)
    return not rest or _OTHERS_RE.fullmatch(rest) is not None


# What the word on its fate is not said of the case after.
_ASKED_RE = re.compile(
    r"\b(?:not|never|nor|neither|cannot|\w+n['’]t|without|declin\w*|refus\w*|"
    r"whether|if|unless|until|would|should|could|might|may|can|either|"
    r"ask\w*|urg\w*|invit\w*|argu\w*|contend\w*|contention\w*|suggest\w*|"
    r"request\w*|seek\w*|sought|reluctan\w*|rather\s+than|instead\s+of|"
    r"short\s+of|against|favor\w*|consider\w*|call\w*\s+(?:for|on|upon)|"
    r"necessary|power|prerogative|authority\s+to|purport\w*|vote[ds]?|"
    r"propos\w*|claim\w*|assert\w*|petition\w*|warrant\w*|justif\w*|"
    r"reason\w*\s+(?:for|to)|no\s+(?:basis|cause|occasion|need|intention)|"
    r"interpreted\s+as|read\s+as|constru\w+|threat\w*|wish\w*|prepared|"
    r"tantamount|amount\w*\s+to|before|believ\w*|think|eager\w*|"
    r"attempt\w*|reject\w*|fail\w*|tried|try\w*|effort\w*|advocat\w*|"
    r"possib\w*|potential\w*|question\s+of|dissent\w*\s+from|"
    r"purposes?\s+of|inten[dt]\w*|aim\w*|design\w*)\b", re.I)
# "Whether", "if" and the like, before a sentence the case is subject of.
_SUPPOSED_RE = re.compile(
    r"\b(?:whether|if|unless|until|argu\w*|contend\w*|contention|claim\w*|"
    r"suggest\w*|assert\w*|as\s+though|assum\w*|believ\w*|urg\w*|insist\w*|"
    r"not(?!\s+only)|deny|denie[sd]|nor|neither)\s"
    r"(?:[^.;]{0,60}\s)?(?:that\s+)?$", re.I)

# Parties too are overruled: their objections and points of error.
_PARTYS_RE = re.compile(
    r"\s*(?:['’]s?\s+)?(?:\w+\s+){0,3}?(?:objections?|motions?|challenges?|"
    r"exceptions?|assignments?|issues?|points?|demurrers?|pleas?|requests?|"
    r"grounds?\s+(?:of|for)|warnings?|appeals?|contentions?|claims?|"
    r"arguments?|complaints?|petitions?|counsel|testimony)\b", re.I)
_OWN_WORDS_RE = re.compile(
    r"['’]s?\s+(?:[\w-]+\s+){0,3}?(?:holdings?|rules?|tests?|standards?|"
    r"approach|framework|reasoning|progeny|decision|interpretation|"
    r"conclusions?|requirements?|analysis|doctrine|dict(?:a|um)|deference|"
    r"language|formulation|principles?|construction|core|presumption|"
    r"result|limits?|limitations?|ban|prohibition|view|reading|statement|"
    r"definition|exception)\b", re.I)

# A case cited in full, its name in capitalized words: what did it.
_CAPITAL = r"[A-Z][\w.'’&,-]*"
_BY_NAME = (
    r"(?P<by>(?:In\s+re\s+|Ex\s+parte\s+)?" + _CAPITAL +
    r"(?:\s(?:" + _CAPITAL + r"|&|v\.?|of|the|for|and|ex|rel\.|re|on|to|in|"
    r"d/b/a|de|la|von|\d{1,4}(?=,\s\d))){0,18}?,?\s"
    r"(?:(?:\d+|—|-+|_+)\s+[A-Z][\w.'’ ]{0,24}?\s?(?:\d[a-z]{1,2}\s)?"
    r"(?:\d+|_+|—+|-+)|\d{4}-[A-Z]\w+-\d+)(?:[^;()]{0,120}\((?P<year>[^()]*\d{4})\))?)")
_BY_RE = re.compile(
    r"\s*(?:(?:,\s*)?(?:in\s+(?:relevant\s+)?part|on\s+(?:an)?other\s+grounds?|"
    r"on\s+[^.;()]{1,60}?grounds?|in\s+(?:its\s+)?entirety|en\s+banc|"
    r"(?:only\s+)?to\s+the\s+extent[^.;()]{0,80}?|of|sub\s+silentio)"
    r"\s*,?\s*)*(?:by|in)\s+(?:the\s+)?(?:(?P<statute>statute|constitutional|"
    r"[^.;()]{0,40}?\b(?:Act|Amendment|regulation|rule|legislation|"
    r"Pub\.|§|U\.\s?S\.\s?C|Stat\.))\b|"
    r"(?:(?:this|the)\s+Court['’]s\s+decision\s+in\s+|"
    r"(?:(?:our|this)\s+)?(?:[A-Z][a-z]+\s+){0,2}[Cc]ourt(?:\s+of\s+(?:Criminal\s+)?"
    r"Appeals)?\s+in\s+)?" + _BY_NAME + ")")
_NAMED_ALONE_RE = re.compile(
    r"\s*(?:by|in)\s+(?P<by>[A-Z][^;()\[\],]{1,60}?\sv\.?\s[^;()\[\],]{2,60})")
# A case cited whole, its two parties and all.
_WHOLE_RE = re.compile(
    r"(?<![\w.])(?P<by>" + _CAPITAL + r"(?:\s(?:" + _CAPITAL +
    r"|&|of|the|for|and|ex|rel\.|on)){0,8}?\sv\.?\s" + _CAPITAL + r"(?:\s(?:"
    + _CAPITAL + r"|&|of|the|for|and|ex|rel\.|on)){0,8}?,?\s\d+\s[A-Z]"
    r"[\w.'’ ]{0,14}?\s?(?:\d[a-z]{1,2}\s)?\d+)"
    r"(?:[^;()]{0,120}\((?P<year>[^()]*\d{4})\))?")
# "overruled on other grounds, Unger v. State, 427 Md. 383 (2012)".
_ON_GROUNDS_RE = re.compile(
    r"\s*(?:in\s+part\s+)?on\s+(?:an)?other\s+grounds?,?\s+" + _BY_NAME)
# "overruled by Dobbs, 142 S. Ct. at 2242", "overruled in Ring,".
_NOT_A_CASE = (r"(?!(?:Court|Congress|Supreme|Circuit|State|Legislature|Judge|"
               r"Justice|Chief|Nos?|Act|Section|Rule|Title|Part|Appeals|"
               r"District|January|February|March|April|May|June|July|August|"
               r"September|October|November|December|Ante|Post|Id|See|"
               # What opens a sentence.
               r"\w+ly|Therefore|Thus|Then|However|Moreover|Hence|Indeed|"
               r"Instead|Rather|Later|Today|Here|There|Because|Since|When|"
               r"While|Although|Though|After|Before|Once|Until|Whether|What|"
               r"Who|Which|Where|Having|The|This|That|These|Those|Its?|Our|"
               r"We|He|She|They|His|Her|Their|In|On|At|By|To|For|From|With|"
               r"Without|Under|And|But|Or|Nor|Neither|As|If|Such|Some|Other|"
               r"Both|All|Any|Each|Also|Not|No|First|Second|Third|Fourth|"
               r"Fifth|Next|Last|President|Governor|Senator|Professor)\b)")
_SHORT = (_NOT_A_CASE + r"[A-Z][\w'’-]{2,}(?:\s(?:&\s)?" + _NOT_A_CASE +
          r"[A-Z][\w'’-]{2,}){0,2}")
_SHORT_BY_RE = re.compile(
    r"\s*(?:(?:on\s+other\s+grounds|in\s+part)\s+)?(?:by|in)\s+"
    r"(?:(?:the|this)\s+(?:Supreme\s+)?Court['’]s\s+(?:\w+\s+)?"
    r"(?:decision|opinion|holding)\s+in\s+|"
    r"(?:the|this|our)\s+(?:[A-Z][a-z]+\s+){0,2}?[Cc]ourt\s+in\s+)?"
    r"(?P<by>" + _SHORT + r")(?=\s*(?:…|$)|,\s|\s*[.;)]|\s(?!v\b)[a-z]|"
    r"\s+v\.?\s*(?:…|$))")
# "Ring overruled Walton", "In Ring, the Court explicitly overruled Walton".
_SHORT_DID_RE = re.compile(
    r"(?<!v\.\s)(?<![A-Z]\.\s)(?<!and\s)(?<!or\s)(?<!of\s)(?<!under\s)\b"
    r"(?P<by>" + _SHORT + r")"
    # "In Pruneyard, supra, 23 Cal.3d 899, we overruled Diamond".
    r"(?:(?:,\ssupra)?,\s(?P<cite>\d+\s[A-Z][\w.'’ ]{0,20}?\s?"
    r"(?:\d[a-z]{1,2}\s)?\d+)(?![\w.]))?"
    r"(?:,?\s(?:the|this|our)\s"
    r"(?:[A-Z][a-z]+\s){0,3}?(?:high\s)?[Cc]ourt|,\s(?:we|it))?"
    r"(?:,?\s(?:then|later|subsequently|expressly|explicitly|specifically|"
    r"effectively|implicitly|recently|itself|also|has|had|"
    r"reconsidered\sand|squarely|finally)){0,3},?\s$")
_THEN_RE = re.compile(
    r"\s*,?\s*(?:sub\s+nom\.?|on\s+other\s+grounds,?|in\s+part,?)?\s*"
    + _BY_NAME)
# "Lawrence v. Texas, 539 U.S. 558 (2003) (overruling Bowers)".
# or "In Lawrence v. Texas, …, the Court overruled Bowers": but not a case
# that quotes another as having done it ("(“Erie overruled Swift”)").
_BEFORE_RE = re.compile(
    # Not from the middle of its citation: "88 S. Ct. 1620, 20 L. Ed. 2d 476".
    r"(?<!\d\s)(?<![\w.])" + _BY_NAME +
    r"(?:,\s\d+\s[A-Z][\w.]*(?:\s[A-Z][\w.]*)?(?:\s?\d[a-z]{1,2})?\s\d+)*"
    r"\s*[,(]\s*(?:(?:the|this|Supreme|Court|[a-z]+)\s+){0,8}$")
# A reversal's cause is seldom named: "rev'd on other grounds, 500 U.S. 1".
_CITE_ALONE_RE = re.compile(
    r"[^.;()\d]{0,60}?,?\s(?P<by>\d+\s+(?:U\.\s?S\.|S\.\s?Ct\.|F\.\s?"
    r"(?:2d|3d|4th)|[A-Z][\w.'’ ]{0,20}?)\s\d+)(?![\w.])"
    r"(?:[^;()]{0,80}\((?P<year>[^()]*\d{4})\))?")
_SCOPE_RE = re.compile(
    r"[^.;)]{0,60}?\b(?P<scope>in\s+(?:relevant\s+)?part|"
    r"on\s+(?:an)?other(?:\s+grounds?|\s*(?:…|$))|on\s*(?:…|$)|"
    r"on\s+(?:unrelated|different)\s+grounds?|"
    r"to\s+the\s+extent|insofar|only\s+(?:as\s+to|with\s+respect)|"
    r"with\s+respect\s+to\s+its|as\s+to\b)", re.I)
_WE_RE = re.compile(
    r"\b(?:we|today|hereby|this\s+court\s+now)\b[^.;:()]{0,50}$", re.I)
_BARE_VERB_RE = re.compile(r"(?:overrule|disapprove|disavow|recede)\b",
                           re.I)
_ACTS_RE = re.compile(
    r"(?:\b(?:we|today|hereby|now|therefore|thus|accordingly)\b[^.;:()]{0,40}"
    r"|(?<!\ba\s)\bdecision\s+to\s+)$", re.I)


def tidy(text: str) -> str:
    """*text* with a scan's and a web page's leavings out of the way: star
    pages, words broken over a line, odd spaces."""
    text = re.sub(r"\s*\*\d+(?:\*\d+)?\s*", " ", text)
    text = re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", text)
    text = re.sub(r"(?<=\bU\.)\s(?=S\.)", "", text)
    return re.sub(r"\s+", " ", text)


# The citations after a case's name, with their pin cites, and the year.
_CITED_AT_RE = re.compile(
    r",?\s(?P<cites>\d+\s[A-Z][^()\[\];]{2,120}?)"
    r"(?=\s?[;(\[]|[.,]?\s[a-z]|$)"
    r"(?:\s\((?:[^()]{0,40}?\b)?(?P<year>\d{4})\))?")
_CITE = r"\d+ [A-Z][\w.'’]*(?: [A-Z][\w.'’]*){0,2}(?: ?\d[a-z]{1,2})? \d+"
# California's "People v. Diaz (2015) 60 Cal.4th 1176".
_YEAR_FIRST_RE = re.compile(rf"(?<=[A-Za-z.)] )(\(\d{{4}}\)) ({_CITE})(?![\w.])")
# New York's "People v Bing (76 NY2d 331 [1990])".
_CITE_WITHIN_RE = re.compile(
    rf"(?<=[A-Za-z.]) \(({_CITE}(?:, \d+)*)( \[[^\[\]()]*\d{{4}}\])?\)")
_YEAR_BRACKETED_RE = re.compile(r"(?<=\d) \[(\d{4})\]")


def _in_order(text: str) -> str:
    """*text* with California's citations and New York's put in the order of
    the others', to be read; not a letter longer or shorter, so that what is
    found is in the same place."""
    text = _YEAR_FIRST_RE.sub(r"\2 \1", text)
    text = _CITE_WITHIN_RE.sub(
        lambda m: f", {m[1]}" + (m[2] or "").replace("[", "(")
        .replace("]", ")") + " ", text)
    return _YEAR_BRACKETED_RE.sub(r" (\1)", text)


def _scope(text: str, at: int) -> str:
    m = _SCOPE_RE.match(text, at)
    if m is None:
        return ""
    said = m["scope"].lower()
    return OTHER_GROUNDS if said[:3] in ("on ", "on…") else IN_PART


_NAME_LEAD_RE = re.compile(
    r"^.*\b(?:[Cc]ompare|[Ss]ee(?:,?\s+e\.\s?g\.,?|\s+also)?|[Cc]f\.|[Ii]n|[Aa]ccord|"
    r"[Cc]iting|[Qq]uoting|[Bb]ut|[Tt]hat|[Bb]y|[Uu]nder|[Aa]nd|[Ss]ince|"
    r"[Aa]fter|[Ww]ith|[Uu]ntil)\s+(?=[A-Z])")


def _cited(m: "re.Match") -> str:
    """The case a passage names as the cause, tidied: its name, its first
    citation and its year."""
    said = m["by"]
    head, _v, rest = said.partition(" v")
    if _v and rest[:1] in ". ":
        said = _NAME_LEAD_RE.sub("", head) + _v + rest
    cite = re.match(r"(.*?,?\s(?:\d+|—|-+|_+)\s+[A-Z][\w.'’ ]*?\s?(?:\d[a-z]{1,2}\s)?"
                    r"(?:\d+|_+|—+|-+)(?![\w.])|.*?,?\s\d{4}-[A-Z]\w+-\d+)",
                    said)
    if cite is None or re.search(r"\bat\s+\d+$", cite[1]):
        # A short form: "Bruen, 597 U.S. at 70".
        return re.split(r",\s*\d", said, maxsplit=1)[0].strip(" ,")
    year = (m.groupdict().get("year") or "")[-4:]
    if not year and re.match(r"\s\(\d{4}\)", m.string[m.end():]):
        year = m.string[m.end() + 2:m.end() + 6]
    # The comma that California leaves out.
    name = re.sub(r"(?<=[a-z.)])\s(?=\d+\s\S+(?:\s\S+){0,3}$)", ", ",
                  cite[1].strip(" ,"))
    return name + (f" ({year})" if year.isdigit() else "")


def _by_after(text: str, at: int, kind: str) -> str:
    """What did it, from the words after the one that says it was done."""
    for pattern in (_BY_RE, _ON_GROUNDS_RE, _NAMED_ALONE_RE, _SHORT_BY_RE):
        m = pattern.match(text, at)
        if m is not None:
            if m.groupdict().get("statute"):
                return "statute"
            return _cited(m)
    if kind in (REVERSED, VACATED):
        m = _THEN_RE.match(text, at)
        if m is not None:
            return _cited(m)
        m = _CITE_ALONE_RE.match(text, at)
        if m is not None:
            year = (m["year"] or "")[-4:]
            return m["by"] + (f" ({year})" if year.isdigit() else "")
    return ""


def _object_of(text: str, m: "re.Match", mention: "re.Match") -> bool:
    """Whether the verb *m* is said of the case at *mention*, after it."""
    between = text[m.end():mention.start()]
    if len(between) > 230 or not _leads_in(between):
        return False
    after = text[mention.end():mention.end() + 60]
    if mention.lastgroup == "short":
        if re.match(r"['’]", after) and not _OWN_WORDS_RE.match(after):
            return False
        if _PARTYS_RE.match(after):
            return False
    return True


def _clause_before(text: str, at: int, reach: int = 90) -> str:
    """The words before *at*, back to where its sentence begins."""
    before = text[max(0, at - reach):at]
    cut = max((m.end() for m in re.finditer(
        r"(?<![A-Z])(?<!\bv)(?<!\bNo)[.;:?]\s+(?=[A-Z“\"(])|\)\s*[,;]", before)),
        default=0)
    return before[cut:]


def read(text: str, case: NamedCase, *, tidied: bool = False
         ) -> Optional[Sign]:
    """The gravest thing *text* says became of *case*, or None."""
    signs = read_all(text, case, tidied=tidied)
    return min(signs, key=lambda sign: sign.rank, default=None)


def read_all(text: str, case: NamedCase, *, tidied: bool = False
             ) -> list[Sign]:
    """Everything *text* says became of *case*, in order.  The places the
    signs give are in :func:`tidy`'s text, which *tidied* says this is."""
    if not tidied:
        text = tidy(text)
    text = _in_order(text)
    signs: list[Sign] = []
    mentions = case.mentions(text)
    for mention in mentions:
        signs += _said_after(text, mention)
    if mentions:
        signs += _said_before(text, mentions)
    # "6 F.3d 1447, rev'd on other grounds, 6 F.3d 1447": not by itself.
    own = {cause_key(cite) for cite in case.cites}
    # "229 App. Div. 581, reversed 225 N.Y. 170" for 255 N.Y. 170: a slip in
    # the volume, and it is the case that did the reversing.
    slips = {key.split(" ", 1)[1] for key in own if key}
    signs = [sign for sign in signs if not (
        key := cause_key(sign.by)) or key in own
        or key.split(" ", 1)[1] not in slips]
    signs = [replace(sign, by="") if sign.by and cause_key(sign.by) in own
             else sign for sign in signs]
    signs = [replace(sign, by=_in_full(sign.by, text, case)) if sign.by
             else sign for sign in signs]
    if case.year:
        # What an earlier case did was done to another case than this one.
        signs = [sign for sign in signs
                 if not 0 < _year_of(sign.by) < case.year
                 and not _joined(text[sign.start:sign.end], case.year)]
    return sorted(set(signs), key=lambda sign: sign.start)


def _in_full(by: str, text: str, case: NamedCase) -> str:
    """*by* as *text* cites it, where it is a short name cited somewhere in
    it: "Acevedo" is California v. Acevedo, 500 U.S. 565 (1991).  "" for the
    case itself."""
    if by == "statute" or cause_key(by):
        return by
    if by in case.shorts or by in case.seconds or _is_everyones(by):
        return ""
    if " v" in by:
        return by
    for k, at in enumerate(re.finditer(rf"\b{re.escape(by)}\b", text)):
        if k == 8:
            break
        low = max(0, at.start() - 70)
        for m in _WHOLE_RE.finditer(text, low, min(len(text), at.end() + 160)):
            if m.start() <= at.start() < m.end():
                cited = _cited(m)
                if re.search(rf"\b{re.escape(by)}\b", cited) and not (
                        0 < _year_of(cited) < case.year) and cause_key(cited):
                    return cited
    return by


def _joined(said: str, year: int) -> bool:
    """Whether what is left out of *said* parts the case, of *year*, from
    what follows: "Fyock, 779 F.3d 991 (9th … 2017), abrogated"."""
    m = re.search(r"…[^…]*?(\d{4})\),?\s[^()…]*$", said)
    return m is not None and int(m[1]) != year


def _year_of(by: str) -> int:
    m = re.search(r"\((\d{4})\)$", by)
    return int(m[1]) if m else 0


def _said_after(text: str, mention: "re.Match") -> list[Sign]:
    """What the words after a *mention* of the case say of it."""
    signs = []
    at = mention.end()
    full = mention.lastgroup == "full"
    m = _after(_HISTORY_RE, text, at)
    # A short name takes a history only with its citation after it.
    if m is not None and (full or re.search(r"\d", text[at:m.start("verb")])):
        kind = _kind(m["verb"])
        signs.append(Sign(kind, _scope(text, m.end()),
                          _by_after(text, m.end(), kind), False,
                          mention.start(), m.end()))
        return signs
    supposed = _SUPPOSED_RE.search(_clause_before(text, mention.start()))
    if supposed:
        return signs
    m = _after(_PASSIVE_RE, text, at)
    if m is None and re.search(r"\b(?:has|have|had)\s$",
                               text[:mention.start()]):
        m = _INVERTED_RE.match(text, at + 1)
    if m is not None:
        kind = _kind(m["verb"])
        # The parties' judgment, not the case, is reversed.
        if kind not in (REVERSED, VACATED) or full:
            signs.append(Sign(
                kind, _scope(text, m.end()), _by_after(text, m.end(), kind),
                bool(re.search(r"\b(?:is|are)\s+(?:hereby\s+|now\s+|"
                               r"therefore\s+)*\w+$", m[0])),
                mention.start(), m.end()))
        return signs
    m = _after(_DEAD_RE, text, at)
    if m is not None and "good law" in m["verb"].lower():
        signs.append(Sign(NO_LONGER_LAW, "", "", False, mention.start(),
                          m.end()))
    elif m is not None:
        signs.append(Sign(QUESTIONED, "", "", False,
                          mention.start(), m.end()))
    m = _after(_DOUBTED_RE, text, at)
    if m is not None:
        signs.append(Sign(QUESTIONED, "", "", False,
                          mention.start(), m.end()))
    return signs


def _said_before(text: str, mentions: "list[re.Match]") -> list[Sign]:
    """What the words before the case's *mentions* say of it."""
    signs = []

    def first_after(m: "re.Match") -> "Optional[re.Match]":
        # Only the first: past it, the verb has its object already.
        first = next((x for x in mentions if x.start() >= m.end()), None)
        return first if first and _object_of(text, m, first) else None

    for m in _ACTIVE_RE.finditer(text):
        mention = first_after(m)
        if mention is None:
            continue
        before = _clause_before(text, m.start())
        if _ASKED_RE.search(before) or re.search(
                r"(?:\bas|\bFor)\s$", before):
            continue
        if m["verb"][0].isupper() and re.search(r"[,“\"]\s?$", before):
            continue        # an article's title: "Sherry, Overruling Erie"
        if any(x.lastgroup == "full" and x.end() <= m.start()
               and re.fullmatch(r"\s*[,(]?\s*(?:[a-z]+\s+){0,2}",
                                text[_stops(text, x.end())[0]:m.start()])
               for x in mentions):
            continue        # "X, 423 U.S. 3 (1975), overruling …": it is X
        if _BARE_VERB_RE.fullmatch(m["verb"].split()[0]) and not (
                _ACTS_RE.search(before)):
            continue
        kind = _kind(m["verb"])
        by = ""
        cause = _BEFORE_RE.search(text[max(0, m.start() - 330):m.start()])
        if cause is not None:
            by = _cited(cause)
            if " v" not in by and re.search(r"…\s*$", text[:max(
                    0, m.start() - 330) + cause.start()]):
                by = ""     # "Brown v. Board of … Education, 347 US 483"
        if not by:
            did = _SHORT_DID_RE.search(text, max(0, m.start() - 90), m.start())
            by = ", ".join(filter(None, did.group("by", "cite"))
                           ) if did else ""
        signs.append(Sign(
            kind, _scope(text, mention.end())
            or (IN_PART if re.match(
                r"in\s+part|(?:\w+\s+){0,2}(?:parts?|portions?|aspects?)\s+of",
                text[m.end():]) else ""),
            by, bool(_WE_RE.search(before)), m.start(), mention.end()))
    for m in _SPURNED_RE.finditer(text):
        mention = first_after(m)
        if mention is None or _ASKED_RE.search(
                _clause_before(text, m.start(), 50)):
            continue
        verb = m["verb"].lower()
        if verb.startswith("limit"):
            if not re.match(r"[^.;]{0,30}\bto\s+(?:its|the)\s+"
                            r"(?:particular\s+)?facts", text[mention.end():]):
                continue
        elif (mention.lastgroup == "short"
              and re.match(r"reject|disagree|question|not", verb)
              and text[m.end():mention.start()].strip() == ""):
            # "The court rejected Smith" and "we disagree with Smith" are
            # as often of the party.
            if not re.match(r"['’]s?\s|\s+(?:court|panel|majority)\b",
                            text[mention.end():]) or not (
                    _OWN_WORDS_RE.match(text[mention.end():])):
                continue
        elif (mention.lastgroup == "short"
              and text[m.end():mention.start()].strip().lower() == "the"
              and not re.match(
                  r"\s+(?:court|panel|majority|decision|holding|rule|test|"
                  r"approach|standard|framework|reasoning|doctrine|line)\b",
                  text[mention.end():])):
            continue        # "disagrees with the FCC": the agency
        follows = re.search(r"follow|adopt|apply|reject|disagree", verb)
        signs.append(Sign(NOT_FOLLOWED if follows else QUESTIONED, "", "",
                          bool(_WE_RE.search(_clause_before(text, m.start()))),
                          m.start(), mention.end()))
    return signs


# ---------------------------------------------------------------------------
# What several opinions say between them
# ---------------------------------------------------------------------------

_CITE_KEY_RE = re.compile(
    r"(\d+)\s+([A-Z][\w.'’ ]*?(?:\d[a-z]{1,2})?)\s+(\d+)(?!\w)|"
    r"\b(\d{4})-([A-Z]\w+)-(\d+)\b")


def cause_key(by: str) -> str:
    """What two citations of one case have in common."""
    m = _CITE_KEY_RE.search(by)
    if m is None:
        return ""
    if m[4]:
        return f"{m[4]} {m[5].lower()} {m[6]}"
    return f"{m[1]} {re.sub(r'[^A-Za-z0-9]', '', m[2]).lower()} {m[3]}"
