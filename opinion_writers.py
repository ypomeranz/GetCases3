"""Who wrote each part of an opinion, as a citation says it (rule 10.6.1).

:class:`OpinionWriters` reads the bylines of the parts on show: the writer
parenthetical a citation to one of them takes ("Rehnquist, J., dissenting"),
the author each part is labelled with, and what the front matter says of the
whole decision — that it was en banc, or a Justice's alone in chambers.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

import federal_judges
import separate_bylines
from bluebook_names import _is_known_given_name as is_given_name
from bluebook_parentheticals import decided_en_banc, judges_named
from bylines import (
    IN_CHAMBERS_BYLINE_RE,
    IN_CHAMBERS_HEADING_RE,
    JUSTICE_BYLINE_RE,
    byline_writers,
    fix_name_case,
    joint_writers,
)
from court_catalog import CIRCUIT_COURTS

_SEPARATE_KINDS = ("concurrence", "dissent", "separate")
_MR = r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
_PARTICLES = frozenset(("van", "von", "de", "del", "della", "der", "da", "di",
                        "du", "la", "le", "st.", "mac"))

#: The role a byline ends with.  A statement respecting an order neither
#: concurs nor dissents: "JOHN K. BUSH, Circuit Judge, respecting the denial
#: of rehearing en banc." is (statement of Bush, J., respecting the denial of
#: rehearing en banc), as the Court cites its own: "(statement of SOTOMAYOR,
#: J., respecting denial of certiorari)".
_ROLE_RE = re.compile(
    r"\b(?:concurring|dissenting)\b|\b(?:statement\s+)?"
    r"respecting\s+(?:the\s+)?(?:denial|grant|dismissal|"
    r"order|vacatur|disposition)\b", re.IGNORECASE)

#: A vote set as the heading of the voter's opinion (see
#: google_scholar._VOTE_LINE_RE): "Mr. Justice DANIEL dissented." is (Daniel,
#: J., dissenting); "LOBRANO, J., CONCURS IN THE RESULTS." (Lobrano, J.,
#: concurring in the result); "Nolan, P. J., dissents and votes to affirm,
#: with the following memorandum:" (Nolan, P.J., dissenting).
_VOTE_RE = re.compile(
    _MR + r"(?:(CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+)"
    r"|([A-Z][\w.'’-]+),\s*(?:(C\.|P\.)\s*)?JJ?\.)"
    r",?\s+(?:also\s+)?(dissent|concur)(?:ed|red|s)\b"
    r"(?:\s+(in\s+the\s+(?:result|judgment)|in\s+part))?", re.IGNORECASE)

#: The heading the Sixth Circuit sets between rules over each writing
#: ("CONCURRENCE", "STATEMENT").
_WRITING_HEADING_RE = re.compile(
    r"(?:_{3,}\s*)?(?:(?=[A-Z ]{0,80}(?:CONCUR|DISSENT|"
    r"STATEMENT|OPINION|ORDER))[A-Z][A-Z ]{0,80}?\s*"
    r"(?:_{3,})?|_{3,})")

#: A label that gives the type and author itself: the ones the assembler
#: builds from CourtListener's cluster ("Dissent (Brandeis)", "Concurrence in
#: Part (O'Connor)"), or a writing's own title, as segmentation labels one its
#: title alone heads, with the judge who signs it: "Dissenting Opinion (Paul
#: C. Wilson, Judge)", "Opinion Concurring in Part and Dissenting in Part (…)"
#: (google_scholar._TITLED_WRITING_RE).
_TITLED_LABEL_RE = re.compile(
    r"(Concurrence\s+in\s+Part\s+(?:&|and)\s+Dissent\s+in\s+Part"
    r"|Concurrence\s+in\s+Part|Concurrence|Dissent"
    r"|(?:Separate|Concurring|Dissenting|Concurring\s+and\s+"
    r"Dissenting)\s+Opinion"
    r"|(?:Opinion\s+)?(?:Concurring|Dissenting)\b[^()]*?"
    r"(?=\s*(?:\(|$)))\b"
    r"(?:.*?\(([^)]+)\))?\s*$")
_LABEL_ROLES = {
    "concurrence": "concurring",
    "concurrence in part": "concurring in part",
    "concurrence in part & dissent in part":
        "concurring in part and dissenting in part",
    "concurrence in part and dissent in part":
        "concurring in part and dissenting in part",
    "dissent": "dissenting",
    "separate opinion": "separate opinion",
}

# Labels that name a writer but not which way the writer went.
_SEPARATE_OPINION_OF_RE = re.compile(
    r"Separate\s+opinion\s+of\s+" + _MR + r"(CHIEF\s+)?JUSTICE\s+"
    r"([A-Z][\w.'’-]+)\s*[.:]?\s*$", re.IGNORECASE)
_BARE_JUSTICE_RE = re.compile(
    r"(Statement\s+of\s+)?" + _MR +
    r"(?:CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+?)\s*[.:]?\s*$", re.IGNORECASE)
_JOINED_BYLINE_RE = re.compile(
    _MR + r"(CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+)\s*,\s*with\s+whom\b",
    re.IGNORECASE)
_BARE_JUDGE_RE = re.compile(
    r"((?:[A-Z][\w.'’-]*\s+)?[A-Z][\w.'’-]+),\s*"
    r"(?:(C\.\s*J\.|Ch\.\s*J\.|Chief\s+(?:Justice|Judge))|"
    r"J\.|Justice|(?:(?:Senior\s+|Presiding\s+)?"
    r"(?:Circuit\s+|District\s+)?Judge))\s*[.:]?\s*$")
_DELIVERED_SEPARATE_RE = re.compile(
    _MR + r"(CHIEF\s+)?JUSTICE\s+"
    r"([A-Z][\w.'’-]+)\s+delivered\s+(?:the\s+following|a)\s+"
    r"(?:separate|concurring|dissenting)\s+opinion", re.IGNORECASE)

# Lines that name the author of a lead opinion.
_JUSTICE_DELIVERED_RE = re.compile(
    r"(?:(?:MR\.|MRS\.|MS\.)\s+)?(CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+)"
    r"\s*,?\s+(?:delivered|announced)", re.IGNORECASE)
#: A state court's: "E. RILEY ANDERSON, J., delivered the opinion of the
#: court, in which …" (Tennessee).
_JUDGE_DELIVERED_RE = re.compile(
    r"((?-i:[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3}))\s*,\s*"
    r"(C\.\s?J\.|P\.\s?J\.|J\.|Chief\s+Justice|Justice)\s*,?\s+"
    r"(?:delivered|announced)\b", re.IGNORECASE)
#: The byline alone — or, as CourtListener's text of a Sixth Circuit opinion
#: runs it on, before the first sentence: "MURPHY, Circuit Judge. The
#: plaintiff in this case …".
_JUDGE_BYLINE_RE = re.compile(
    r"([A-Z][\w.'’ -]{0,40}?),\s*((?:Chief\s+)?(?:Senior\s+)?"
    r"(?:Circuit\s+|District\s+)?Judge)\s*(?:[.:;]?\s*$|[.:]\s+"
    r"(?=[A-Z“\"]))", re.IGNORECASE)


def _comma_fixed(text: str) -> str:
    """*text* without the comma Scholar sets inside a title ("Justice,
    BREYER, concurring." — Alleyne's Scholar text)."""
    try:
        from google_scholar import fix_title_comma
    except ImportError:
        return text
    return fix_title_comma(text)


def _signer(blocks: list) -> str:
    """The judge whose signature ends *blocks*, or ""."""
    try:
        from google_scholar import signed_by
    except ImportError:
        return ""
    return signed_by(blocks)


def _byline_text(block) -> str:
    """A block read without the reporter's page markers, as segmentation
    reads the byline: a marker carrying a letter ("*55B", the page Perry Educ.
    Ass'n v. Perry Local Educators' Ass'n's dissent begins on) was read as
    part of the dissenter's name — "(*55B Justice Brennan, J.,
    dissenting)"."""
    spans = getattr(block, "spans", None)
    raw = ("".join(s.text for s in spans if not getattr(s, "pagenum", False))
           if spans is not None else block.text())
    text = _comma_fixed(re.sub(r"\s+", " ", raw).strip())
    # A marker left in the text itself (CourtListener's).
    return re.sub(r"^[’'\s]*(?:\*\d+(?:[A-Za-z]{0,2}\s+|(?=[A-Z][a-z.]|[A-Z]{2})))+"
                  r"|^[’']\s+", "", text)


def _cased(name: str) -> str:
    return fix_name_case(name.replace("’", "'"))


def _title(role: str) -> str:
    """How a judge's title is abbreviated: "C.J.", "P.J." or "J."."""
    if re.match(r"\s*(?:Chief\b|C\.)", role, re.IGNORECASE):
        return "C.J."
    if re.match(r"\s*(?:Presiding\b|P\.)", role, re.IGNORECASE):
        return "P.J."
    return "J."


def _vote(byline: str) -> str:
    """The parenthetical for a writing headed by its writer's vote."""
    m = _VOTE_RE.match(byline)
    if not m:
        return ""
    title = "C.J." if m.group(1) else _title(m.group(4) or "")
    role = "dissenting" if m.group(5).lower() == "dissent" else "concurring"
    if m.group(6):
        role += " " + re.sub(r"\s+", " ", m.group(6)).lower()
    return f"{_cased(m.group(2) or m.group(3))}, {title}, {role}"


def _from_titled_label(m: re.Match) -> str:
    """The parenthetical a label like "Dissent (Brandeis)" gives."""
    key = re.sub(r"\s+", " ", m.group(1)).strip().lower()
    phrase = _LABEL_ROLES.get(key) or re.sub(
        r"\bin (result|judgment)\b", r"in the \1",
        re.sub(r"^opinion |\s*opinion$", "", key))
    author = (m.group(2) or "").strip()
    if not author:
        return ""
    if re.search(r"per\s+curiam", author, re.IGNORECASE):
        return f"per curiam, {phrase}"
    name, _, role = author.partition(",")
    title = ("C.J." if re.match(r"\s*(?:Chief\b|C\.\s?J\.)", role,
                                re.IGNORECASE)
             else "P.J." if re.match(r"\s*(?:Presiding\b|P\.\s?J\.)", role,
                                     re.IGNORECASE)
             else "J.")
    return f"{_cased(name.split()[-1])}, {title}, {phrase}"


def _from_label(label: str, kind: str) -> str:
    """The parenthetical for a part whose text has no byline with a role in
    it: what its *label* says, and its *kind*, which was read from the
    opinion's opening lines when the part was segmented."""
    m = _TITLED_LABEL_RE.match(label)
    if m:
        return _from_titled_label(m)
    role = {"separate": "separate opinion",
            "dissent": "dissenting"}.get(kind, "concurring")

    def chief_or_not(m: re.Match, name: str) -> str:
        return f"{_cased(name)}, {'C.J.' if m.group(1) else 'J.'}, {role}"

    m = _SEPARATE_OPINION_OF_RE.match(label)
    if m:
        return chief_or_not(m, m.group(2).rstrip(".:"))
    # A bare attribution heading ("MR. JUSTICE HOLMES:", "Statement of Justice
    # Souter.") never says which way the author voted, so guessing
    # "concurring"/"dissenting" could misdescribe it.  Keep a statement
    # labeled as a statement; otherwise use the neutral "separate opinion".
    m = _BARE_JUSTICE_RE.match(label)
    if m:
        name = _cased(m.group(2))
        if m.group(1):
            return f"statement of {name}, J."
        return (f"{name}, J., {role}" if kind == "separate"
                else f"opinion of {name}, J.")
    # The kind is trustworthy where the header never names the role: a
    # joinder byline ("MR. JUSTICE BLACKMUN, with whom THE CHIEF JUSTICE and
    # MR. JUSTICE BLACK join." in Cohen), a bare state-court byline
    # ("TRAYNOR, J."), a spelled-out one ("CLINTON, Judge."), or an explicit
    # hand-off ("MR. JUSTICE FIELD delivered the following separate
    # opinion.").
    label = label.strip()
    m = _JOINED_BYLINE_RE.match(_comma_fixed(label))
    if m:
        return chief_or_not(m, m.group(2))
    m = _BARE_JUDGE_RE.match(label)
    if m:
        return (f"{_cased(m.group(1))}, {'C.J.' if m.group(2) else 'J.'}, "
                f"{role}")
    m = _DELIVERED_SEPARATE_RE.match(label)
    if m:
        return chief_or_not(m, m.group(2))
    return "separate opinion" if kind == "separate" else ""


def _role_phrase(text: str) -> str:
    """The role a byline gives, from where it starts: "concurring in the
    judgment"."""
    # The byline's own footnote mark goes before its closing colon:
    # "GRIFFITH, Circuit Judge, concurring in the judgment:[1]".
    phrase = re.sub(r"\s*\[[^\]]{1,6}\]$", "", text.rstrip())
    # The judges joining it are no part of the writer's parenthetical (rule
    # 10.6.1), even where the byline names them after the role: "FLAUM,
    # Circuit Judge, concurring, joined by CUMMINGS, BAUER (in No. 96-1361),
    # …" is (Flaum, J., concurring).
    phrase = re.sub(r",?\s+(?:joined\s+by|with\s+whom|in\s+which)\b.*$",
                    "", phrase, flags=re.IGNORECASE | re.DOTALL)
    phrase = re.sub(r",?\s+(?:with|for|and\s+assigns)\s+(?:the\s+following\s+|"
                    r"written\s+)?reasons(?:\s+assigned)?\b\W*$", "", phrase,
                    flags=re.IGNORECASE)
    phrase = re.split(r":\s", phrase, maxsplit=1)[0].rstrip(" .:;*")
    # A role the byline sets in parentheses closes them after it:
    # "ABRAHAMSON, J. (dissenting)." is (Abrahamson, J., dissenting).
    depth = 0
    for k, ch in enumerate(phrase):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth < 0:
            phrase = phrase[:k].rstrip(" .:;,")
            break
    # "HOWARD, Presiding Judge, CONCURRING:"
    return phrase.lower() if phrase.isupper() else phrase


def _statement_writer(head: str) -> str:
    """The writer's own designation in "Statement of JUSTICE SOTOMAYOR
    respecting …", "Statement of Circuit Judge TATEL respecting …"."""
    m = re.match(r"Statement\s+of\s+(?:(?:MR\.|MRS\.|MS\.)\s+)?"
                 r"(?:(Chief\s+)?(?:Circuit\s+|District\s+)?Judge\s+)?",
                 head, re.IGNORECASE)
    if not m:
        return head
    return head[m.end():] + (", Chief Judge" if m.group(1) else "")


def _label_author(label: str) -> tuple[str, str]:
    """The author a source's own label names — CourtListener's "Opinion
    (Kavanaugh)", static.case.law's "Opinion (KAREN NELSON MOORE, Circuit
    Judge)", "Opinion (Justice Thomas)", "(PER CURIAM.)" — as ``(name,
    title)``, or ``("", "")``."""
    m = re.search(r"\(([^()]+)\)\s*$", label or "")
    if not m:
        return "", ""
    inner = m.group(1).strip().rstrip(".")
    if re.fullmatch(r"per\s+curiam", inner, re.IGNORECASE):
        return "per curiam", ""
    m = re.fullmatch(_MR + r"(Chief\s+)?Justice\s+(.+)", inner,
                     re.IGNORECASE)
    if m:
        return m.group(2).strip(), "C.J." if m.group(1) else "J."
    name, _, role = inner.partition(",")
    role = role.strip()
    chief = bool(re.match(r"Chief\b", role, re.IGNORECASE)
                 or re.fullmatch(r"C\.\s?J", role, re.IGNORECASE))
    return name.strip(), "C.J." if chief else "J."


def _signature_author(signature: str) -> str:
    """The author a signature names: "Fischer, J." for "Zel M. Fischer,
    Judge".  It runs given names first, so the surname is the last, with any
    particle before it ("Willis Van Devanter")."""
    name, _, title = signature.rpartition(", ")
    words = [w for w in fix_name_case(name).split()
             if not re.fullmatch(r"(?:Jr|Sr|II|III|IV)\.?,?", w)]
    k = len(words) - 1
    while k > 0 and words[k - 1].lower() in _PARTICLES:
        k -= 1
    return f"{' '.join(words[k:]).rstrip(',')}, {_title(title)}"


class OpinionWriters:
    """The writers of the opinion's parts, which *parts* answers with — those
    of the copy on screen.  *court_id* answers with the court's id, once it
    is known, and *is_scotus* is whether it is the Supreme Court."""

    def __init__(self, parts: Callable[[], list], is_scotus: bool = False,
                 court_id: Callable[[], str] = str) -> None:
        self._parts = parts
        self._is_scotus = is_scotus
        self._court_id = court_id
        self._judges: Optional[set] = None
        # Read once for each set of parts on show: (their key, the answer).
        self._en_banc: tuple = (None, False)
        self._chambers: tuple = (None, "")

    # -- the front matter ---------------------------------------------------

    def _opening(self) -> tuple[tuple, list, list, list]:
        """The parts on show, as (their key, all of them, the header's
        blocks, the lead opinion's)."""
        parts = self._parts()
        header = [b for p in parts if p.kind == "header" for b in p.blocks]
        lead = next((p.blocks for p in parts if p.kind == "majority"), [])
        return tuple(id(p) for p in parts), parts, header, lead

    def _named(self) -> set:
        """The judges the opinion's front matter names, in lower case, read
        once."""
        if self._judges is None:
            _key, _parts, header, lead = self._opening()
            try:
                self._judges = judges_named(
                    b.text() for b in (header + lead[:30])[:60])
            except Exception:
                self._judges = set()
        return self._judges

    def en_banc(self) -> bool:
        """Whether this was its court's decision en banc, which its citation
        says: "(7th Cir. 2010) (en banc)" (rule 10.6.1(a)).  Never the
        Supreme Court's: it always sits as one."""
        if self._is_scotus:
            return False
        key, parts, header, lead = self._opening()
        if self._en_banc[0] == key:
            return self._en_banc[1]
        front = [b.text() for b in header + lead[:3]]
        # Each byline, under any heading the Sixth Circuit sets between rules
        # over the writing ("_____ CONCURRENCE _____").
        openings = [next((b.text() for b in p.blocks[:3]
                          if not re.fullmatch(r"[\s_]*(?:[A-Z][A-Z ]{0,80})?"
                                              r"[\s_]*", b.text())),
                         p.blocks[0].text())
                    for p in parts
                    if p.kind not in ("header", "majority") and p.blocks]
        found = decided_en_banc(
            front, openings,
            # The bench may follow a long list of counsel.
            benches=[b.text() for b in (header + lead)[:30]],
            panel_court=self._court_id() in CIRCUIT_COURTS)
        self._en_banc = (key, found)
        return found

    def in_chambers(self) -> str:
        """The writer parenthetical of an opinion a Justice wrote alone, in
        chambers — "Roberts, C.J., in chambers" for Maryland v. King, 567 U.S.
        1301 (2012), whose byline reads "CHIEF JUSTICE ROBERTS, Circuit
        Justice." (rule 10.6.1) — or "".  The byline says so, or a Justice's
        byline under the heading "Opinion in Chambers".  It is the whole
        decision's, so a citation carries it wherever it is taken from."""
        key, _parts, header, lead = self._opening()
        if self._chambers[0] == key:
            return self._chambers[1]
        lines = [re.sub(r"\s+", " ", b.text()).strip()
                 for b in header[:40] + lead[:6]]
        headed = any(IN_CHAMBERS_HEADING_RE.fullmatch(t) for t in lines)
        found = ""
        for line in lines:
            m = (IN_CHAMBERS_BYLINE_RE.match(line)
                 or (JUSTICE_BYLINE_RE.fullmatch(line) if headed else None))
            if m:
                surname = self._surname(_cased(m.group("name").rstrip(".:")))
                if surname:
                    found = (f"{surname}, "
                             f"{'C.J.' if m.group('chief') else 'J.'}, "
                             "in chambers")
                break
        self._chambers = (key, found)
        return found

    def _surname(self, name: str) -> str:
        """The name a judge is cited by, from the name a byline prints (cased
        already): the surname, or more where the bench needs it to tell
        judges apart.

        A circuit byline may print the judge's full name ("TOBY HEYTENS,
        Circuit Judge, …"); the writer parenthetical takes the surname alone,
        while disambiguating initials ("R. Nelson") stay."""
        tokens = name.split()
        if len(tokens) > 1:
            name = self._cited_name(name, tokens)
        # A surname of two letters keeps the byline's capitals through the
        # case fixing, which spares "IN" and "OF": "HO" is Ho.
        if re.fullmatch(r"[A-Z]{2}", name):
            name = name[0] + name[1].lower()
        return name

    def _cited_name(self, name: str, tokens: list[str]) -> str:
        """*name*, of more than one word, as far as a citation gives it."""
        known = self._named()
        # A bench that names its judges by surname, and this one in full,
        # names the judge so to tell her from another of the name: the Seventh
        # Circuit's "DIANE P. WOOD" (Judge Harlington Wood sat on it too), who
        # is cited (Diane P. Wood, J., …).  A bench that prints every name in
        # full says nothing of the kind.  Not where it names her by surname
        # too: Andrx Pharms., Inc. v. Biovail Corp. Int'l, 256 F.3d 799 (D.C.
        # Cir. 2001), sits "Before: HENDERSON, RANDOLPH and GARLAND", its list
        # of writings naming "KAREN LeCRAFT HENDERSON" in full.
        surnamed = sum(1 for k in known if " " not in k)
        if (name.lower() in known and surnamed > len(known) / 2
                and tokens[-1].lower() not in known):
            return name
        # The surname is the one the opinion's own bench and list of writings
        # give the judge, where they do: "KAREN LeCRAFT HENDERSON" sits as
        # Henderson.
        for k in range(1, len(tokens)):
            if " ".join(tokens[k:]).lower() in known:
                return " ".join(tokens[k:])
        # "M. S. Coleman": both given names, where one initial tells two judges
        # of a surname apart.
        if len(tokens) == 3 and all(re.fullmatch(r"[A-Z]\.", t)
                                    for t in tokens[:2]):
            return tokens[2]
        lone_initial = re.fullmatch(r"[A-Z]\.", tokens[0])
        # A federal judge the opinion names no other way goes by the surname
        # the Federal Judicial Center records: "DIANA GRIBBON MOTZ" is Motz,
        # Gribbon her maiden name; "PEDRO A. DELGADO HERNÁNDEZ" is Delgado
        # Hernández, "AMY J. ST. EVE" St. Eve (see federal_judges).  Not a
        # lone initial before the surname, which tells two judges of the name
        # apart: "R. NELSON" is R. Nelson.
        if not (lone_initial and len(tokens) == 2):
            federal = federal_judges.surname(tokens)
            if federal:
                return federal
        # Otherwise only the given names go, and the initials between them and
        # the surname: "ROSEMARY S. POOLER" is Pooler, not "S. Pooler"; "E.
        # RILEY ANDERSON" is Anderson; "Yvonne Gonzalez Rogers" is Gonzalez
        # Rogers.  A byline's given names are the Census files' too: "MYRNA
        # PÉREZ" is Pérez.
        if not (is_given_name(tokens[0])
                or (lone_initial and len(tokens) > 2
                    and is_given_name(tokens[1]))):
            return name
        k = 1
        while k < len(tokens) - 1 and (re.fullmatch(r"[A-Z]\.", tokens[k])
                                       or is_given_name(tokens[k])):
            k += 1
        return " ".join(tokens[k:])

    # -- one part's writer --------------------------------------------------

    def parenthetical(self, part) -> str:
        """The writer parenthetical for a citation to *part*: "Rehnquist, J.,
        dissenting", "Story, J., separate opinion" when the role is
        unresolved, or "per curiam" for unsigned opinions.  Empty for the
        header and signed majority opinions."""
        if part.kind == "majority":
            return self.in_chambers() or self._lead_parenthetical(part)
        if part.kind not in _SEPARATE_KINDS or not part.blocks:
            return ""
        lines = [_byline_text(b) for b in part.blocks[:4]]
        at = next((k for k, line in enumerate(lines[:3])
                   if not _WRITING_HEADING_RE.fullmatch(line)), 0)
        byline = lines[at]
        byline = (separate_bylines.restated(byline, " ".join(lines[at + 1:at + 2]))
                  or byline)
        # The writing's first sentence run on from it: "Marshall, C. J.,
        # dissenting. The Industrial Commission, by virtue of …".
        alone = separate_bylines.role_byline(byline)
        if alone:
            byline = alone.text
        role = _ROLE_RE.search(byline)
        if role:
            return self._byline_parenthetical(byline, role)
        found = _vote(byline) or _from_label(part.label or "", part.kind)
        # A name alone, the vote in the words under it: "Gary, P. J." / "I
        # dissent on the ground that …".
        if (part.kind in ("concurrence", "dissent")
                and found in ("", "separate opinion")
                and separate_bylines.named_alone(byline)):
            byline = re.sub(r"\s*,?\s*said\s*:?$|[\s:,]+$", "", byline)
            byline += (", dissenting" if part.kind == "dissent"
                       else ", concurring")
            return self._byline_parenthetical(byline, _ROLE_RE.search(byline))
        return found

    def by_byline(self, byline: str) -> str:
        """The same for an opinion known only by the line that opens it, or by
        the head of its pages."""
        if re.match(r"PER\s+CURIAM\b", byline, re.IGNORECASE):
            return "per curiam"
        role = _ROLE_RE.search(byline)
        if role:
            return self._byline_parenthetical(byline, role)
        alone = re.fullmatch(r"(Statement|Opinion) of\s*([\w'’]+),\s*"
                             r"((?:C\.\s*)?J\.)", byline)
        if not alone:
            return ""
        kind, name, title = alone.groups()
        name = f"{self._surname(fix_name_case(name))}, {title.replace(' ', '')}"
        return (f"statement of {name}" if kind == "Statement"
                else f"opinion of {name}")

    @staticmethod
    def _lead_parenthetical(part) -> str:
        for block in part.blocks[:3]:
            line = _byline_text(block)
            if re.match(r"PER\s+CURIAM\b", line, re.IGNORECASE):
                return "per curiam"
            # "JUSTICE O'CONNOR announced the judgment of the Court…" — a lead
            # opinion without a majority — unless it also delivered the
            # opinion of the Court for all but some of its parts: "JUSTICE
            # ALITO announced the judgment of the Court and delivered the
            # opinion of the Court with respect to all but Part III-A, and an
            # opinion with respect to Part III-A" (Mullin v. Doe (2026)).
            # That is cited as the Court's; what a passage is from one of its
            # plurality Parts takes is told by where it is (see pluralities).
            if re.search(r"announced the judgment of the Court", line,
                         re.IGNORECASE):
                if re.search(r"delivered\s+the\s+opinion\s+of\s+the\s+Court",
                             line, re.IGNORECASE):
                    return ""
                return "plurality opinion"
        # CourtListener sub-opinion parts carry the signal in the label.
        if re.search(r"\(per\s+curiam\)", part.label or "", re.IGNORECASE):
            return "per curiam"
        return ""

    def _byline_parenthetical(self, byline: str, role: re.Match) -> str:
        """The parenthetical for a *byline* that gives the writer's *role*."""
        phrase = _role_phrase(byline[role.start():])
        head = byline[:role.start()].rstrip(" ,:;([—-")
        # What the print runs into the byline: a signature's rule, the clerk's
        # stamp or the disposition ("VACATED and REMANDED. Wiener, Circuit
        # Judge, either dissenting …"), and the given names North Carolina
        # sets after a surname two judges share ("Judge MARTIN (Harry C.)").
        head = re.sub(r"^S/_*\s*|\s*\([A-Z][\w. ]{1,24}\)$|,\s*either$", "",
                      head)
        if re.search(r"\d|\b(?:affirmed|remanded|reversed|vacated)\.", head,
                     re.IGNORECASE):
            head = re.sub(r"^.*(?:\d|\.)\s+(?=[A-Z][\w'’-]+,\s*(?:C\.|P\.|J\.|"
                          r"(?:\w+\s+){0,2}Judge|Justice)[^,]*$)", "", head)
        head = re.sub(r"^(?:M[RE]\.|MRS\.|MS\.)\s+", "", head,
                      flags=re.IGNORECASE)
        of = ""
        if role.group(0)[:1].lower() in "sr":
            of = "statement of "
            phrase = re.sub(r"^statement\s+", "", phrase, flags=re.IGNORECASE)
            head = _statement_writer(head)
        # Judges writing together, each named: "WILKINSON and AGEE, Circuit
        # Judges, with whom NIEMEYER, Circuit Judge, joins, dissenting" is
        # (Wilkinson & Agee, JJ., dissenting); Dobbs's "JUSTICE BREYER,
        # JUSTICE SOTOMAYOR, and JUSTICE KAGAN, dissenting" (Breyer, Sotomayor
        # & Kagan, JJ., dissenting).
        writers = [(self._surname(fix_name_case(n)), chief)
                   for n, chief in byline_writers(head)]
        # (An initial is no judge: "OWEN, WILLIAM C., Jr., Senior Judge".)
        if writers and not any(re.fullmatch(r"(?:[A-Z]\.\s*)*", n)
                               for n, _chief in writers):
            return f"{of}{joint_writers(writers)}, {phrase}"
        # The chief-justice test must look only at the author's own
        # designation — "JUSTICE THOMAS, with whom THE CHIEF JUSTICE and
        # JUSTICE ALITO join, dissenting" is Thomas, J., not C.J.
        author, role_named = ([s.strip() for s in head.split(",")] + [""])[:2]
        if (re.match(r"(?:THE\s+)?CHIEF\s+JUSTICE\b", author, re.IGNORECASE)
                or re.fullmatch(r"(?:THE\s+)?(?:Chief\s+(?:Justice|Judge)"
                                r"|C\.\s?J\.?)", role_named, re.IGNORECASE)):
            title = "C.J."
        # "Chief Judge FULD (concurring)."; "Smith, P. J., dissenting."
        elif re.match(r"(?:Chief|Presiding)\s+(?:Justice|Judge)\s+\S", author,
                      re.IGNORECASE):
            title = _title(author)
        elif re.match(r"(?:Acting\s+)?(?:Presiding\s+(?:Justice|Judge)|"
                      r"P\.\s?J)\b", role_named, re.IGNORECASE):
            title = "P.J."
        elif re.fullmatch(r"JJ\.?", role_named, re.IGNORECASE):
            title = "JJ."
        else:
            title = "J."
        name = self._surname(fix_name_case(re.sub(
            r"^(?:THE\s+)?(?:(?:CHIEF|PRESIDING|ASSOCIATE|CIRCUIT|DISTRICT)"
            r"\s+)?(?:JUSTICE|JUDGE)\s+", "", author,
            flags=re.IGNORECASE).strip()))
        return f"{of}{name}, {title}, {phrase}" if name else ""

    # -- the lead opinion's label -------------------------------------------

    def lead_author(self, part) -> str:
        """The author of a lead opinion: 'Blackmun, J.', 'Sykes, C.J.', 'per
        curiam', or '' when no author is identified.  Google Scholar renders
        many opinions' attribution lines in mixed case ('Justice Barrett
        delivered the opinion…').

        The line that says who delivered the opinion can come after a court's
        caption ("CHIEF JUSTICE BLACKLOCK delivered the opinion of the Court"
        is the ninth paragraph of CourtListener's text of Werner Enters., Inc.
        v. Blake, 719 S.W.3d 525); a court that names its writer only where
        the writer signs (Missouri's "Zel M. Fischer, Judge") is read
        there."""
        for k, block in enumerate(part.blocks[:12]):
            text = block.text()
            # static.case.law may set the byline on two lines: "Mr. Justice
            # Black" / "delivered the opinion of the Court." (Youngstown).
            if k + 1 < len(part.blocks) and re.match(
                    r"\s*(?:delivered|announced)\b", part.blocks[k + 1].text()):
                text += " " + part.blocks[k + 1].text()
            line = _comma_fixed(re.sub(r"\s+", " ", text).strip())
            # The page mark may run into the name: "*116Mr. Justice Blackmun".
            line = re.sub(r"^(?:\*\d+\s*)+", "", line)
            # The heading a state court sets before the byline: "OPINION
            # WILLIAM M. BARKER, J., delivered the opinion of the court".
            line = re.sub(r"^OPINION\s+(?=[A-Z])", "", line)
            if k < 3 and re.match(r"PER\s+CURIAM\b", line, re.IGNORECASE):
                return "per curiam"
            m = _JUSTICE_DELIVERED_RE.match(line)
            if m:
                return (f"{fix_name_case(m.group(2))}, "
                        f"{'C.J.' if m.group(1) else 'J.'}")
            m = _JUDGE_DELIVERED_RE.match(line)
            if m:
                return (f"{self._surname(fix_name_case(m.group(1)))}, "
                        f"{_title(m.group(2))}")
            m = _JUDGE_BYLINE_RE.match(line) if k < 3 else None
            if m:
                name = fix_name_case(m.group(1).split(",")[0])
                return f"{self._surname(name)}, {_title(m.group(2))}"
        signature = _signer(part.blocks)
        return _signature_author(signature) if signature else ""

    def label_lead(self, parts: list) -> None:
        """Sharpen the label of the lead opinion among *parts*, in place.

        ``segment_blocks`` calls every lead opinion "Majority Opinion", but
        one that stands alone — no concurrences and no dissents — is simply
        the "Opinion" (as it is for a one-judge district court).  A Supreme
        Court lead opinion that only announces the judgment is a "Plurality
        Opinion".  Each type is then followed by its author, the way the
        concurrence and dissent headers already name theirs."""
        lead = next((p for p in parts if p.kind == "majority"), None)
        if lead is None or lead.label == "Order":
            return      # an order the court issued unsigned (segment_blocks)
        signal = self.parenthetical(lead)   # "" | per curiam | plurality
        if signal.endswith(", in chambers"):
            # "Opinion in Chambers (Roberts, C.J.)", as the reports head it.
            lead.label = f"Opinion in Chambers ({signal[:-13]})"
            return
        if signal == "plurality opinion" and self._is_scotus:
            base = "Plurality Opinion"
        elif not any(p.kind in _SEPARATE_KINDS for p in parts):
            base = "Opinion"
        else:
            base = "Majority Opinion"
        author = self.lead_author(lead)
        if not author:
            # No byline in the text: the author the source's own label names
            # (CourtListener's sub-opinions, static.case.law's opinions), as a
            # Scholar text's byline would give it — "KAREN NELSON MOORE,
            # Circuit Judge" is Moore, J.
            author, title = _label_author(lead.label)
            if title:
                author = f"{self._surname(fix_name_case(author))}, {title}"
        if "per curiam" in (signal, author):
            author = "Per Curiam"
        lead.label = f"{base} ({author})" if author else base
