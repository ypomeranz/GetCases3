"""The bylines state courts and the older reports set over a separate opinion.

:mod:`google_scholar` knows a separate opinion by the bylines the Supreme
Court and the circuits print.  The states' are more various — "BREWER, P. J.,
concurring.", "GATES and SMITH, JJ. (concurring specially.)", "Dissenting
Opinion by Mr. Justice Linn:" — and as often as not the writing's first
sentence runs on from them: "Marshall, C. J., dissenting. The Industrial
Commission, by virtue of …".  :func:`role_byline` reads one off the head of a
paragraph, word by word: a byline has nothing in it but names, titles and who
joins, and a sentence that speaks of a judge has.
"""

from __future__ import annotations

import re
from typing import NamedTuple


class Byline(NamedTuple):
    #: The byline alone, as printed.
    text: str
    #: "dissent" or "concurrence".
    kind: str
    #: Where the writing's own words start in the paragraph.
    end: int


_J = r"(?:(?:Ch|C|P|A|S|V|Pres|Sp)\.,?\s?){0,3}JJ?\.(?:\s?P\.)?"
_RANK = (r"(?:(?:Chief|Senior|Presiding|Associate|Acting|Special|Specially|"
         r"Assigned|Circuit|District|Appellate|Bankruptcy|Vice|Magistrate|"
         r"Superior|Supernumerary|Retired|Trial|Court|United|States)\s+)*")
_OFFICE = r"(?:Judges?|Justices?|Commissioners?|Chancellor)"
_TITLE_RE = re.compile(
    rf"(?:(?<![\w.]){_J}|\b{_RANK}{_OFFICE}\b\.?)", re.IGNORECASE)

#: The word that says which way the writer goes.  A noun does only in
#: parentheses: "M. S. Coleman, J. (dissent)."  Print taken down by machine
#: breaks the word: "(con curring)", "(-dis-s-enting)".
_ROLE_RE = re.compile(
    r"(?P<paren>[(\[]\s*)?-?\b(?:(?:also|specially|additionally|separately|"
    r"respectfully|partially)\s+)?"
    r"(?P<role>dis-?\s?s-?\s?enting|con\s?-?\s?curr?ing|"
    r"(?<=[(\[])(?:dissents?|concurs|concurrence)\b)", re.IGNORECASE)
#: What may follow it, before the byline ends.
_TAIL_RE = re.compile(
    r"(?:\s*[)\]]|\s*,?\s*(?:in|from|with|as|and|to|specially|separately|"
    r"solely|only|by|joined\s+by|for|on|opinion|statement|part|partially|"
    r"dissenting|concurring|result)\b)", re.IGNORECASE)
_END_RE = re.compile(r"[.:]")
#: A period that ends no byline: an initial's, a title's, a number's.
_ABBREVIATION_RE = re.compile(
    r"(?:\b(?:[A-Z]|JJ|Ch|Nos?|Mr|Mrs|Ms|Jr|Sr|Me|pp?|v|vs|St|Pt|Art|Sec|"
    r"App|cf|al))$", re.IGNORECASE)
_NOTE_RE = re.compile(r"(?:\s*(?:\[[^\]\s]{1,6}\]|[*†‡]+|\d{1,2}(?=\s+[^\sa-z]|\s*$)))+")

#: The words a byline has besides names and titles, set small.
_SMALL = frozenset(
    "and with whom join joins joined joining by concur concurs concurred "
    "concurring agree agrees of the in on de da del della der di du la le van "
    "von st sitting designation assignment pro tem tempore tern part result "
    "judgment for retired assigned specially".split())
#: What opens a sentence, or a citation, and no judge's name.
_OPENERS = frozenset(
    "in as see but for and id cf the a an at on by it we i our his her their "
    "this that these those when while if after before because since although "
    "though compare accord e.g also under upon to of from with panel all "
    "opinion filed present affirmed reversed no nos both neither even here "
    "there thus he she they per argued decided".split())


def _names_only(head: str) -> bool:
    """Whether *head*, the byline up to its role, is names and titles."""
    # The number a public-domain opinion gives the paragraph, set after the
    # name: "N. PATRICK CROOKS, J. ¶ 84. (dissenting)."
    head = re.sub(r"¶\s*\d{1,4}\.?", " ", head)
    if (re.search(r"\b(?:concurs?|concurred|agrees?)\b", head, re.IGNORECASE)
            and not re.search(r"\bwh(?:om|ich)\b", head, re.IGNORECASE)):
        return False        # "De Vries and Martin, Judges, concur, …"
    words = re.findall(r"[^\s,;()]+", head)
    if not words or len(words) > 60:
        return False
    first = re.sub(r"\W+$", "", words[0]).lower()
    if first in _OPENERS and not re.match(
            r"\s*the\s+chief\s+justice\b", head, re.IGNORECASE):
        return False
    title = _TITLE_RE.search(head)
    if not title:
        return False
    # A name, before the title or after it: "Justice Brown", "Brown, J."
    before, after = head[:title.start()], head[title.end():]
    if not re.search(r"[A-Z][\w.'’-]", before) and not re.match(
            r"\s*,?\s*[A-Z][\w'’-]", after):
        return False
    for word in words:
        bare = re.sub(r"^\W+|\W+$", "", word)
        if not bare or re.fullmatch(r"[\d-]+", bare):
            if re.search(r"\d", bare):
                return False
            continue
        if bare[:1].isupper() or bare[1:2].isupper():
            continue
        if bare.lower() not in _SMALL and not _TITLE_RE.fullmatch(bare):
            return False
    return True


def _close(text: str, at: int) -> int:
    """Where the byline whose role ends at *at* closes: past its period or
    colon and any note's mark, or -1."""
    for m in _END_RE.finditer(text, at, at + 260):
        if m.group() == "." and _ABBREVIATION_RE.search(text[:m.start()]):
            # "… joined by SMITH, J." may end the byline all the same.
            if text[m.end():].strip():
                continue
        end = m.end()
        break
    else:
        shut = re.match(r"[^()]{0,80}[)\]]", text[at:])
        if shut:
            end = at + shut.end()
        elif len(text) - at <= 200:
            end = len(text)
        else:
            return -1
    closing = re.compile(r"\s*[)\].:;—-]+").match(text, end)
    if closing:
        end = closing.end()
    note = _NOTE_RE.match(text, end)
    return note.end() if note else end


_BY_RE = re.compile(
    r"\W{0,3}(?P<title>(?:Special\s+|Separate\s+)?(?:Dissenting|Concurring)"
    r"(?:\s+and\s+(?:Dissenting|Concurring))?\s+(?:Opinion|Statement))"
    r"\s*(?:,?\s*by\b|of\b|,|\.|:|—|-|$)\s*",
    re.IGNORECASE)
_BY_NAME_RE = re.compile(
    r"\s*(?P<name>(?:M[rse]{1,2}\.\s+)?(?:" + _RANK + _OFFICE
    + r"\s+(?-i:[A-Z])[\w.'’-]+(?:\s+(?-i:[A-Z])[\w'’-]+)?"
    r"|(?-i:[A-Z])[\w.'’-]+(?:\s+(?-i:[A-Z])[\w.'’-]+){0,3},\s*(?:" + _J
    + r"|" + _RANK + _OFFICE + r"\b)))"
    r"\s*,?\s*(?:[.:;]|$)\s*(?:\[?\d{1,2}\]?(?=\s|$))?\s*", re.IGNORECASE)


def titled_by(text: str) -> "tuple[str, str, int] | None":
    """The writing's title, its writer and where its words start, for one
    headed by both: "Dissenting Opinion by Mr. Justice Linn:", "Concurring
    opinion, Barber, Judge."."""
    m = _BY_RE.match(text)
    if not m:
        return None
    name = _BY_NAME_RE.match(text, m.end())
    if not name:
        return None
    return (m.group("title"), name.group("name").strip(), name.end())


#: "Caton, Justice, delivered the following dissenting opinion:"
_DELIVERED_RE = re.compile(
    r"(?P<who>[^\n:]{2,120}?),?\s+delivered\s+the\s+following\s+"
    r"(?P<kind>dissenting|concurring)\s+opinion\s*[.:]", re.IGNORECASE)
#: "CORNISH, Judge, specially concurs:"
_VERB_ALONE_RE = re.compile(
    r"(?P<who>[^\n:]{2,120}?),?\s+(?:(?:also|specially|respectfully|"
    r"additionally)\s+)?(?P<kind>dissents|concurs)(?:\s+specially)?"
    r"(?:\s+in\s+(?:part|(?:the\s+)?(?:result|judgment)))?\s*:",
    re.IGNORECASE)


def role_byline(text: str) -> "Byline | None":
    """The separate opinion's byline *text* opens with, or None."""
    # Missouri's list of who sat: "Nancy Steffen Rahmeyer, P.J. – Dissenting
    # Opinion Author".
    if re.search(r"\bOpinion\s+Author\b", text[:160], re.IGNORECASE):
        return None
    for form in (_DELIVERED_RE, _VERB_ALONE_RE):
        m = form.match(text)
        if m and _names_only(m.group("who")):
            return Byline(m.group(0).strip(), "dissent" if m.group("kind")
                          .lower().startswith("dissent") else "concurrence",
                          m.end())
    by = titled_by(text)
    if by:
        kind = "dissent" if "dissent" in by[0].lower() else "concurrence"
        return Byline(text[:by[2]].strip(), kind, by[2])
    m = _ROLE_RE.search(text, 0, 420)
    if not m or not _names_only(text[:m.start()]):
        return None
    after = text[m.end():]
    if after.strip() and not re.match(r"\s*[.:;—]", after) and not (
            _TAIL_RE.match(after)):
        return None
    # A parenthesis that closes and was never opened is a citation's, wrapped.
    head = text[:m.end()]
    opened = head.count("(") + head.count("[")
    shut = re.match(r"[^().]*[)\]]", after)
    if shut and opened <= head.count(")") + head.count("]"):
        return None
    end = _close(text, m.end())
    if end < 0:
        return None
    whole = text[:end].strip()
    kind = ("dissent" if re.search(r"dis-?\s?s-?\s?ent", whole, re.IGNORECASE)
            else "concurrence")
    return Byline(whole, kind, end)


#: Print that has a byline's name on one line and its role at the head of the
#: next: "Justice SUTTELL," / "dissenting."; "PATIENCE DRAKE ROGGENSACK, J." /
#: "¶ 44. (concurring). There is one remaining issue …".
_ROLE_FIRST_RE = re.compile(
    r"[\s.]*(?:¶?\s*\d{1,4}\.?\s*)?(?:Sitting\s+by\s+designation,\s*)?[(\[]?"
    r"(?:dissenting|con\s?curring)\b", re.IGNORECASE)


def split_byline(line: str, below: str) -> "Byline | None":
    """The byline *line* and the start of the paragraph *below* make, where
    the one breaks off at the name and the other has the role."""
    if len(line) > 120 or not _ROLE_FIRST_RE.match(below):
        return None
    below = re.sub(r"^[\s.]*(?:¶?\s*\d{1,4}\.?\s*)?", "", below)
    return role_byline(f"{line.rstrip(' :,')}, {below}")


#: The judges who join, and no writing of theirs: "Justice WHICHARD joins in
#: this dissenting opinion.", "C. Brown, J., concurs only in the dissenting
#: portion of the foregoing opinion."
_JOINS_RE = re.compile(
    r"\b(?:joins?|joined|concurs?|authoriz\w+)\b.{0,90}?"
    r"\b(?:dissent|concurr\w+|opinion|statement|views?)\b",
    re.IGNORECASE | re.DOTALL)


def only_joins(text: str) -> bool:
    """Whether *text* notes who joins the writing above it."""
    if len(text) > 260 or re.search(
            r"\b(?:with\s+whom|in\s+wh(?:ich|om)|filed?s?)\b", text,
            re.IGNORECASE):
        return False
    m = _JOINS_RE.search(text)
    if not m:
        return False
    return not _ROLE_RE.search(text[:m.start()]) and bool(re.search(
        r"\b(?:this|th[eo]se|foregoing|above|his|her|expressed|the\s+dissent"
        r"(?:ing\s+(?:opinion|portion))?|the\s+concurr\w+)\b",
        text[m.start():], re.IGNORECASE))


#: A vote the writing is headed by: "MILLER, J., dissents and votes to
#: reverse the order … with the following memorandum:", "CRICHTON, J.,
#: additionally concurs with reasons."
_VOTES_RE = re.compile(
    r"\s*(?:All\s+concur,?\s+except\s+)?(?P<who>[^\n]{2,120}?),?\s+(?:who\s+)?"
    r"(?:also\s+|additionally\s+|respectfully\s+)?"
    r"(?P<verb>dissents?|concurs?|would\s+(?:grant|deny)|is\s+of\s+the\s+"
    r"opinion)\b", re.IGNORECASE)
_WITH_REASONS_RE = re.compile(
    r"\b(?:memorandum|as\s+follows|reasons|following\s+opinion)\b",
    re.IGNORECASE)


def vote_heading(text: str) -> "Byline | None":
    """The vote that heads its voter's own memorandum, whose words follow in
    the same paragraph or the next."""
    m = _VOTES_RE.match(text)
    if not m or not _names_only(m.group("who")):
        return None
    colon = re.search(r"(?:memorandum|as\s+follows|opinion)\b(?:[^:.]|(?<=\bJ)\.){0,80}:",
                      text[:600], re.IGNORECASE)
    if colon:
        end = colon.end()
    else:
        first = re.search(r"\breasons?\b[^.:]{0,60}[.:]", text[:300],
                          re.IGNORECASE)
        if not first:
            return None
        end = first.end()
    if not _WITH_REASONS_RE.search(text[:end]):
        return None
    kind = ("concurrence" if m.group("verb").lower().startswith("concur")
            and not re.search(r"\bdissent", text[:end], re.IGNORECASE)
            else "dissent")
    return Byline(text[:end].strip(), kind, end)


_NAME_THEN_RE = re.compile(
    r"(?P<who>[^\n]{2,90}?(?:" + _J + r"|" + _OFFICE + r"\b)[.:]?)\s*[—-]*\s+"
    r"(?=I\s+(?:(?:respectfully|must|also)\s+)?(?P<kind>dissent|concur)\b)",
    re.IGNORECASE)


def name_then_role(text: str) -> "Byline | None":
    """The name a writing opens with, its writer's role the first thing said:
    "SHENK, J. I dissent. The precise question …"."""
    m = _NAME_THEN_RE.match(text)
    if not m or not _names_only(m.group("who")):
        return None
    kind = "dissent" if m.group("kind").lower() == "dissent" else "concurrence"
    return Byline(m.group("who").strip(), kind, m.end())


#: The first words of a writing whose byline has no role in it: "MIKVA,
#: Circuit Judge:" / "I concur in Parts I and II of Judge Bork's opinion".
_OWN_ROLE_RE = re.compile(
    r"\W{0,3}(?:\d{1,3}\s*)?(?:(?!\b(?:I|we)\b)[\w,’']+\s+){0,12}?"
    r"\b(?:I|we)\s+(?:(?:must|respectfully|therefore|also|fully|reluctantly|"
    r"cannot|can\s+not|do\s+not)\s+){0,3}(?P<role>dissent|concur|agree)\b"
    r"(?!\s*:)", re.IGNORECASE)


def named_alone(text: str) -> bool:
    """Whether *text* is a judge's name and title, or several judges', and
    nothing else: "Wilson, Chief Justice, Lockwood and Browne, Justices:"."""
    if len(text) > 200:
        return False
    text = re.sub(r"\s*,?\s*(?:said|delivered\s+the\s+following)\s*:$", ":",
                  text.strip())
    return bool(re.search(r"(?:[:.,]|\bjoins?|" + _OFFICE + r")$", text,
                          re.IGNORECASE)
                and not _ROLE_RE.search(text) and _names_only(text)
                and not re.search(r"\b(?:concur\w*|agree\w*|sitting|before)\b",
                                  text, re.IGNORECASE))


def own_role(text: str) -> str:
    """The kind of writing one that opens with *text* is by its first words,
    or ""."""
    if len(text) < 60:
        return ""
    m = _OWN_ROLE_RE.match(text[:300])
    if not m:
        return ""
    against = re.search(r"\b(?:cannot|can\s+not|do\s+not)\s", m.group(0),
                        re.IGNORECASE)
    if m.group("role").lower() == "agree" and not against:
        return ""
    return ("dissent" if against or m.group("role").lower() == "dissent"
            else "concurrence")


#: The verb of a vote, and how far it goes: "concurs in part and dissents in
#: part", "(Concurs)".
_VOTE_SAID_RE = re.compile(
    r"\s*(?:All\s+concur,?\s+except\s+)?(?P<who>[^\n]{2,120}?)[\s,:(]+(?:who\s+)?"
    r"(?:(?:also|additionally|respectfully|specially)\s+)?"
    r"(?P<said>(?:dissents?|concurs?)\b(?:\s+in\s+(?:part|(?:the\s+)?"
    r"(?:result|judgment)(?:\s+only)?))?(?:\s*,?\s+(?:and|but)\s+"
    r"(?:(?:also|respectfully)\s+)?(?:dissents?|concurs?)\b"
    r"(?:\s+in\s+(?:part|(?:the\s+)?(?:result|judgment)))?)?)", re.IGNORECASE)


def restated(line: str, below: str = "") -> str:
    """A byline that says its writer's role another way, as the bylines that
    end on it do, for :mod:`opinion_writers` to read: "Dissenting Opinion by
    Mr. Justice Linn:" is "Mr. Justice Linn, dissenting"; "DOWLING, J.,
    concurs in part and dissents in part" is "DOWLING, J., concurring in part
    and dissenting in part".  With the name alone on the *line*, the role is
    the first of the paragraph *below*.  "" for a byline that needs none of
    this."""
    by = titled_by(line)
    if not by and below and len(line) < 60:
        by = titled_by(f"{line} {below[:120]}")
    if by:
        role = re.sub(r"^(?:Special|Separate)\s+|\s+(?:Opinion|Statement)$", "",
                      by[0], flags=re.IGNORECASE).lower()
        return f"{by[1].rstrip(' .:,')}, {role}"
    m = _DELIVERED_RE.match(line)
    if m and _names_only(m.group("who")):
        return f"{m.group('who').strip(' ,')}, {m.group('kind').lower()}"
    m = _VOTE_SAID_RE.match(line)
    if m and _names_only(m.group("who")):
        role = re.sub(r"\b(dissent|concur)s?\b", lambda v: (
            "dissenting" if v.group(1) == "dissent" else "concurring"),
            re.sub(r"\s+", " ", m.group("said").lower()))
        return f"{m.group('who').strip(' ,:(')}, {role}"
    if below and not _ROLE_RE.search(line):
        split = split_byline(line, below)
        if split:
            return split.text
    return ""
