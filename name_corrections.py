"""Case names the citation rules get wrong, put right.

bluebook_names cites a case by rules read off its caption, and a few captions
no rule can read: the reporter misspelled one ("CHRUCH"), another names the
party only as a parcel of land, another a person whose given name is no one
else's.  :func:`corrected_name` gives such a case the name it is cited by —
as though the user had edited its citation, and with the user's own edits (see
citation_overrides) still put over it — from two sources:

* a list of names looked up one at a time (``_CORRECTED``), by any citation
  or, for a case not in the reports yet, its docket number;
* for the Supreme Court, the app's own list of its cases (scotus_index),
  whose names were checked against the opinions and, for the latest volumes,
  the Court's dockets.  It is followed wherever the two names are plainly the
  same case's, but for what the opinion has the better: an old spelling, a
  "the", a relator (see :func:`_side_as_listed`, :func:`_side_in_list`).
"""

from __future__ import annotations

import difflib
import re
from typing import Iterable, NamedTuple, Optional

import scotus_index
from bluebook_names import (
    _place_in_full,
    abbreviate_case_name,
    is_given_name,
    is_institution_word,
    is_state_name,
    normal_case_caption,
    word_in_full,
)

#: The names, unabbreviated, by what each case is known by.
_CORRECTED = {
    # The opinion has "M'Culloch", and no one since.
    "McCulloch v. Maryland": ("17 U.S. 316", "4 Wheat. 316", "4 L. Ed. 579"),
    "The Western Maid": ("257 U.S. 419", "42 S. Ct. 159", "66 L. Ed. 299"),
    "The Jefferson": ("215 U.S. 130", "30 S. Ct. 54", "54 L. Ed. 125"),
    "St. Paul Mercury Indemnity Co. v. Red Cab Co.": (
        "303 U.S. 283", "58 S. Ct. 586", "82 L. Ed. 845"),
    "Ex parte Endo": ("323 U.S. 283", "65 S. Ct. 208", "89 L. Ed. 243"),
    # "JEFERSON", in the U.S. Reports.
    "Jefferson v. Fink": ("247 U.S. 288", "38 S. Ct. 516", "62 L. Ed. 1117"),
    "Levy v. Louisiana": ("391 U.S. 68", "88 S. Ct. 1509", "20 L. Ed. 2d 436"),
    # "A PARCEL OF LAND, BUILDINGS, … KNOWN AS 92 BUENA VISTA AVENUE".
    "United States v. 92 Buena Vista Avenue": (
        "507 U.S. 111", "113 S. Ct. 1126", "122 L. Ed. 2d 469"),
    "Director of Revenue of Missouri v. CoBank ACB": (
        "531 U.S. 316", "121 S. Ct. 941", "148 L. Ed. 2d 830"),
    "Adkins v. Children's Hospital": (
        "261 U.S. 525", "43 S. Ct. 394", "67 L. Ed. 785"),
    "NLRB v. Noel Canning": (
        "573 U.S. 513", "134 S. Ct. 2550", "189 L. Ed. 2d 538"),
    "M & K Employee Solutions, LLC v. Trustees of the IAM National Pension "
    "Fund": ("608 U.S. 264", "No. 23-1209"),
    # "CHRUCH", in the opinion's own caption.
    # "The Governor of Georgia, Claimant … SUNDRY AFRICAN SLAVES".
    "Governor of Georgia v. Madrazo": ("26 U.S. 110", "7 L. Ed. 73"),
    "Mullin v. Friends of the Ruidosa Church": ("610 U.S. 7", "No. 26A560"),
    "FCC v. Brown": ("No. 26A476",),
}

#: …and those the rules would shorten wrongly: Noel Canning is a company.
_CITED_WHOLE = frozenset({"NLRB v. Noel Canning"})


def _key(cite: str) -> str:
    """*cite* compared without its spacing, periods or case."""
    return re.sub(r"[\s.]+", "", str(cite or "")).lower()


_CORRECTED_BY_CITE = {
    _key(cite): name for name, cites in _CORRECTED.items() for cite in cites}


class Correction(NamedTuple):
    #: The name as a citation gives it, abbreviated.
    cited: str
    #: …and in full, as a caption would.
    caption: str
    #: The name in a textual sentence, where it is not to be read from the
    #: caption by the rules.
    in_text: str = ""


def _by_hand(cites: Iterable[str]) -> Optional[Correction]:
    for cite in cites:
        full = _CORRECTED_BY_CITE.get(_key(cite))
        if full:
            return Correction(full if full in _CITED_WHOLE
                              else abbreviate_case_name(full), full, full)
    return None


def listed_by_hand(*cites: str) -> str:
    """The name, abbreviated, of the case at one of *cites* in the list of
    them kept here, or ""."""
    found = _by_hand(cites)
    return found.cited if found else ""


def corrected_name(name: str, cites: Iterable[str], *, caption: str = "",
                   body: str = "") -> Optional[Correction]:
    """What the case the rules cite as *name* is to be cited as instead, or
    None where the rules have it right as far as is known.

    *cites* are the citations it is known by, and its docket number as "No.
    26A560".  *caption* is its caption's name in full and *body* the opinion's
    prose, which decide some of what the Supreme Court's list is asked."""
    cites = [str(cite) for cite in cites if cite]
    known = _by_hand(cites)
    if known is not None:
        return known
    listed = _listed(cites, caption or name)
    if listed is None or not name:
        return None
    return _as_listed(name, listed.name, caption or name, body,
                      trusted=scotus_index.is_shipped(listed),
                      printed=normal_case_caption(listed.caption))


def _listed(cites: "list[str]",
            name: str) -> "Optional[scotus_index.Case]":
    dockets = [m.group(1) for m in (
        re.fullmatch(r"No\.\s*(\S+)", cite) for cite in cites) if m]
    return (scotus_index.opinion_at(*cites, name=name)
            or scotus_index.opinion_docketed(*dockets))


_OLD_VERSUS_RE = re.compile(r"[,;]?\s+(?:versus|against)\s+(?:the\s+)?",
                            re.IGNORECASE)


def _as_listed(name: str, listed: str, caption: str, body: str,
               trusted: bool = True,
               printed: str = "") -> Optional[Correction]:
    """*name* with the sides of it the Court's list has better, or None.  A
    list that is not *trusted* is followed only for what a caption or our
    rules are known to get wrong.  *printed* is the list's own caption, which
    can spell out what the opinion's does not."""
    whole = _in_full(listed, f"{caption} {printed}")
    # A record that had no name to give (see cite_forms).
    if name.lower() in ("opinion", "ex parte", "in re"):
        return Correction(listed, whole, whole)
    # (The oldest reports have "versus" and "against".)
    ours, full = (
        (text if " v. " in text else _OLD_VERSUS_RE.sub(" v. ", text, count=1)
         ).split(" v. ") for text in (name, caption))
    theirs = listed.split(" v. ")
    caption = re.sub("[\"“”]", "", caption)       # 'The "Benefactor."'
    if len(theirs) == 1 and (
            _is_the_ship(caption, listed) if len(full) == 1 else
            # A ship's case with the parties' names after hers: "Scotland.
            # Dyer v. National Steam Navigation Co."
            trusted and listed.startswith("The ")
            and caption.startswith((listed + ".", listed[4:] + "."))):
        ship = abbreviate_case_name(listed)
        return Correction(ship, listed) if ship != name else None
    if trusted and len(theirs) != len(ours) and _another_title(name, listed):
        return Correction(listed, whole, whole)
    if trusted and len(theirs) == len(ours) == 1:
        return _one_party(name, listed, f"{caption} {printed}", body)
    if not len(ours) == len(theirs) == 2:
        return None
    if len(full) != 2:      # several cases' captions, one after another
        full = [_in_full(side, f"{caption} {printed}") for side in ours]
    better = [_side_as_listed(a, b, c, body)
              for a, b, c in zip(ours, theirs, full)]
    # The names of two cases, one of them cited wrongly, can share a side:
    # each must answer to the other's.
    if trusted and all(better[i] or _same_party(a, b, c) for i, (a, b, c)
                       in enumerate(zip(ours, theirs, full))):
        better = [new or _side_in_list(a, b, c, body) for new, a, b, c
                  in zip(better, ours, theirs, full)]
    if not any(better) and " v. " in name:
        return None
    return Correction(
        " v. ".join(new or a for new, a in zip(better, ours)),
        " v. ".join(_in_full(new, f"{c} {printed}") if new else c
                    for new, c in zip(better, full)))


def _another_title(name: str, listed: str) -> bool:
    """Whether a case that goes by *listed*, a title with no "v.", is cited so
    rather than as *name*, its parties: the License Cases, and "Ex parte First
    Nat'l Bank of Chi." for what the caption adds after it.  Or whether *name*
    is only the first of the two parties *listed* has: "Chisholm"."""
    if name.startswith(_PETITIONS) and " v. " not in name:
        return False
    if " v. " in listed:
        words, theirs = map(scotus_index.name_words, (name, listed))
        return bool(words) and (words == theirs[:len(words)] or
                                # Two cases' captions, run together.
                                name.count(" v. ") > 1
                                and set(theirs) <= set(words))
    if listed.startswith(_PETITIONS):
        return _same_party(name, listed.split(" ", 2)[2], name)
    return listed.endswith(" Cases") or _is_titled(name, listed)


def _is_titled(name: str, listed: str) -> bool:
    """Whether *name* is *listed* and something after it that is no more of a
    name: "Yosemite Valley Case. [Hutchings v. Low.]"."""
    return bool(re.match(re.escape(listed) + r"\s*[.,:;\[(]", name))


_PETITIONS = ("In re ", "Ex parte ")


def _one_party(name: str, listed: str, caption: str,
               body: str) -> Optional[Correction]:
    """A case with no "v.", *name*, by the list's name for it: "Ex parte
    Watkins", for Tobias Watkins.  Which of "In re" and "Ex parte" it is, is
    the caption's to say."""
    if _is_titled(name, listed):
        whole = _in_full(listed, caption)
        return Correction(listed, whole, whole)
    kind = next((p for p in _PETITIONS if name.startswith(p)), "")
    if not kind or not listed.startswith(_PETITIONS):
        return None
    ours, theirs = name[len(kind):], listed.split(" ", 2)[2]
    if not _same_party(ours, theirs, caption):
        return None
    new = _side_in_list(ours, theirs, caption, body)
    return new and Correction(kind + new, kind + _in_full(new, caption))


#: Words that alone do not show two names to be one party's.
_SMALL_WORDS = frozenset("""
    the of and a an in for to et al co inc corp ltd llc llp lp de la v ex rel
    """.split())


def _same_party(ours: str, listed: str, caption: str) -> bool:
    """Whether *listed* can be the party *ours* is, or *caption* names in
    full: they share a word of it, or one is the other's initials, or the two
    are a misprint apart."""
    theirs = set(scotus_index.name_words(listed)) - _SMALL_WORDS
    words = scotus_index.name_words(ours)
    if theirs & {*words, *scotus_index.name_words(caption)}:
        return True
    # What our rules took for a word of the tables, in a caption with more to
    # it: "St.", of Street; "Sess., III, Att'y Gen."; "Wash., Mayor of Wash.".
    cut = [w.rstrip(",")[:-1].lower() for w in ours.split()
           if re.fullmatch(r"[A-Za-z]{2,}\.,?", w)]
    if _place_in_full(ours) == listed or any(
            listed.lower().startswith(w) for w in cut):
        return True
    initials = "".join(w[0] for w in words if w not in _SMALL_WORDS)
    return (len(theirs) == 1 and len(initials) > 2 and initials in theirs
            or difflib.SequenceMatcher(
                None, ours.lower(), listed.lower()).ratio() >= 0.75)


def _side_in_list(ours: str, listed: str, caption: str,
                  body: str) -> Optional[str]:
    """One party as the list gives it, or None where *ours* has all that is
    different in the two to its credit."""
    ours, listed = ours.replace("’", "'"), listed.replace("’", "'")
    # Whom it sues for, and which of several cases it is, are the caption's to
    # say: "Kansas ex rel. Johnston", "Texas (No. 1)".
    tail = re.search(r" ex (?:rel|dem)\. .+$| \(No\. \w+\)$", ours)
    if tail and tail.group(0).split()[1] not in listed.split():
        head = ours[:tail.start()]
        new = _side_in_list(head, listed, caption, body)
        return new + tail.group(0) if new else None
    # Which form of an ejectment party a case is cited by is asked of the
    # opinions citing it (see case_name_usage).
    if any("Lessee" in side or " ex dem. " in side for side in (ours, listed)):
        return None
    # What a caption gives and the list left out: "Bristol-Myers Squibb Co.",
    # "… Regul. Agency Procs. (SCRAP)".
    if ours.startswith(listed) and re.fullmatch(
            r",? (?:Co|Corp|Inc|Ltd|LLC|LLP|L\.L\.C|P\.C)\.?| \([A-Z]+\)",
            ours[len(listed):]):
        return None
    a, b = ours.split(), listed.split()
    differ = [(x.strip(".,"), y.strip(".,")) for x, y in zip(a, b)
              if _loose(x) != _loose(y)]
    # A name the opinion spells our way throughout.
    if (len(a) == len(b) and len(differ) == 1
            and all(w.isalpha() for w in differ[0])
            and not any(y.endswith(".") for y in b)
            and re.search(rf"\b{re.escape(differ[0][0])}\b", body)
            and not re.search(rf"\b{re.escape(differ[0][1])}\b", body)):
        return None
    new = _spelled_as_ours(ours, listed)
    return new if new != ours else None


def _spelled_as_ours(ours: str, listed: str) -> str:
    """*listed* with what the opinion prints and the list does not: "M'Intosh"
    for "McIntosh", "Bank of the U.S." for "Bank of U.S."."""
    a, words = ours.split(), listed.split()
    old = {_loose(w): w.rstrip(",") for w in a if re.match(r"M'[A-Z]", w)}
    words = [old.get(_loose(w), w) if w.startswith("Mc") else w for w in words]
    out: "list[str]" = []
    for word in words:
        if out and any(_loose(x) == _loose(out[-1]) and the == "the"
                       and _loose(y) == _loose(word)
                       for x, the, y in zip(a, a[1:], a[2:])):
            out.append("the")
        out.append(word)
    return " ".join(out)


def _is_the_ship(caption: str, listed: str) -> bool:
    """Whether *listed* is a ship, "The Marianna Flora", and *caption* names
    it.  A record that leaves out the "The" would have its name read as a
    person's, and cited as "Flora"; and an old report may go on, after the
    ship, to who claimed her."""
    if not listed.startswith("The "):
        return False
    ours, ship = ([w for w in scotus_index.name_words(name)
                   if w not in ("the", "and")] for name in (caption, listed))
    return bool(ship) and (
        ours[:len(ship)] == ship
        # ("Steam-Boat", in the reports.)
        or "".join(ours).startswith("".join(ship))
        or difflib.SequenceMatcher(
            None, " ".join(ours), " ".join(ship)).ratio() >= 0.9)


def _loose(word: str) -> str:
    """*word* as two spellings of it compare: "M'Donald" is "McDonald"."""
    return re.sub(r"^m['’]", "mc", word.replace("’", "'").lower()).strip(".,")


_PARTICLES = frozenset({"de", "del", "della", "la", "le", "van", "von", "der",
                        "den", "du", "di", "da", "st", "ten", "ter", "el"})
#: A party named by its office or its side alone, which says whose nowhere.
_BARE_OFFICES = frozenset({
    "Mayor", "President", "Bd. of Comm'rs", "Comm'rs", "Governor"})


def _side_as_listed(ours: str, listed: str, caption: str,
                    body: str) -> Optional[str]:
    """One party as the Court's list gives it, where that is the better name
    for it than *ours*, or None.  *caption* is that party in full."""
    ours, listed = ours.replace("’", "'"), listed.replace("’", "'")
    if ours == listed:
        return None
    a, b = ours.split(), listed.split()
    # Capitals a caption set all in capitals had lost: "DEBENEDICTIS", "AL-KIDD".
    if ours.lower() == listed.lower():
        # (An initialism our copy of the opinion settled stays one: CASA.)
        # ("INC." and "CORP." are only a caption's capitals.)
        lost = any(re.fullmatch(r"[A-Z]{3,}[.,]*", x) and x != y
                   and x.strip(".,") not in ("INC", "CORP", "LTD", "BROS")
                   for x, y in zip(a, b))
        return None if lost or listed.isupper() else listed
    # Two people, where a caption's "and" may join a firm's name: "United
    # States v. Hudson and Goodwin".  A firm's "&" is its own: Ernst & Young.
    if (" & " in ours and " and " in caption.lower() and "&" not in caption
            and len(b) == 1 and not any(map(is_institution_word, a))
            and _loose(ours.split(" & ")[0].split()[-1]) == _loose(b[0])):
        return ours.split(" & ")[0].split()[-1]
    # A person's given names, which our lists of them do not have: "Perez
    # Pacard", "Heirs of Eleazer Waterman".
    kept = _without_given_names(a, b)
    if kept:
        return kept
    # …or what was taken for one: "Van Schaick", "Long Jim".
    if (len(a) == 1 and len(b) == 2 and _loose(a[0]) == _loose(b[1])
            and (b[0].lower() in _PARTICLES or not is_given_name(b[0]))
            and re.search(r"\b" + re.escape(b[0]) + r"\s", body + " " + caption,
                          re.IGNORECASE)):
        return listed
    # A name cut off at its first comma ("Macdonald, Sommer & Frates"), and an
    # officer or a board that is not said to be anyone's ("Mayor of N.Y.").
    if len(a) == 1 and listed.startswith(ours + ",") and "&" in listed:
        return listed
    if ours in _BARE_OFFICES and listed.startswith(ours + " of "):
        return listed
    # Only a state's own courts cite it "State" (rule 10.2.1(f)).
    if ours in ("State", "People", "Commonwealth") and is_state_name(listed):
        return listed
    # One word misspelled, in a scan or by the reporter, that the opinion
    # itself spells as the list does.
    if len(a) == len(b):
        differ = [(x, y) for x, y in zip(a, b) if _loose(x) != _loose(y)]
        if len(differ) == 1:
            (x, y), = differ
            x, y = x.strip(".,"), y.strip(".,")
            if (min(len(x), len(y)) >= 5 and x.isalpha() and y.isalpha()
                    and difflib.SequenceMatcher(None, x, y).ratio() >= 0.8
                    and re.search(rf"\b{re.escape(y)}\b", body)
                    and not re.search(rf"\b{re.escape(x)}\b", body)):
                return listed
    return None


def _without_given_names(ours: "list[str]",
                         listed: "list[str]") -> Optional[str]:
    """*ours* less the given names the list leaves out, where they are all it
    leaves out."""
    if len(listed) >= len(ours) or any(
            is_institution_word(w) for w in ours if w not in ("Heirs",)):
        return None
    kept, dropped, rest = [], [], list(listed)
    for word in ours:
        if rest and _loose(word) == _loose(rest[0]):
            # (But "Al-Kidd", as the list has it, is "al-Kidd".)
            same = word.lower() == rest[0].lower()
            kept.append(rest[0] if same else word)
            rest.pop(0)
        else:
            dropped.append(word)
    if rest or not kept or len(kept) != len(listed):
        return None
    # What is left out is a run of names before the surname, not after it.
    if ours[-1] != kept[-1] or not all(
            re.fullmatch(r"[A-Z][\w'-]*\.?|de|la|del|van|von", w)
            for w in dropped):
        return None
    lone = len(kept) == 1
    if lone and not (any(is_given_name(w) for w in dropped)
                     or len(dropped) == 1):
        return None
    if not lone and not all(is_given_name(w) or w.lower() in _PARTICLES
                            or re.fullmatch(r"[A-Z]\.", w) for w in dropped):
        return None
    return " ".join(kept)


#: The abbreviations a side taken from the list can hold, in full.
_IN_FULL = {
    "Bd.": "Board", "Comm'rs": "Commissioners", "Cnty.": "County",
    "N.Y.": "New York", "Balt.": "Baltimore", "Phila.": "Philadelphia",
    "Chi.": "Chicago", "Bos.": "Boston", "Pa.": "Pennsylvania",
    "Ill.": "Illinois", "Off.": "Office",
    "D.C.": "the District of Columbia",
    "U.S.": "the United States",
}


def _in_full(side: str, caption: str = "") -> str:
    """*side* with its abbreviations spelled out: by the word of *caption*
    each is short for, where it has it."""
    words = re.findall(r"[\w'’-]+", caption)

    def spelled(word: str) -> str:
        bare = word.rstrip(",")
        if bare in ("U.S.", "D.C."):
            whole = _IN_FULL[bare]
            if re.search(rf"\b[Tt]he {re.escape(bare)}", side):
                whole = whole[4:]
        elif len(bare) == 2 and bare.endswith("."):     # "W.", of a region
            whole = next((w for w in words if w in _COMPASS
                          and w[0] == bare[0]), None)
        else:
            whole = _IN_FULL.get(bare) or word_in_full(bare, words)
        return (whole or bare) + word[len(bare):]

    return " ".join(map(spelled, side.split()))


_COMPASS = frozenset({"North", "South", "East", "West", "Northern",
                      "Southern", "Eastern", "Western"})


def corrected_for_item(name: str, item: dict, *cites: str) -> str:
    """*name*, or what it is corrected to, for a case known by its record
    alone — a search result, a scan."""
    dockets = item.get("docketNumber") or item.get("docket_number") or ""
    found = corrected_name(
        name, [*cites, *_docket_keys(str(dockets), item)],
        caption=normal_case_caption(str(
            item.get("caseName") or item.get("case_name") or "")))
    return found.cited if found else name


def _docket_keys(dockets: str, item: dict) -> "list[str]":
    """A Supreme Court case's docket numbers as :func:`corrected_name` takes
    them: another court's "24-568" is another case."""
    court = f"{item.get('court_id') or ''} {item.get('court') or ''}".lower()
    if not ("scotus" in court or re.search(
            r"supreme court of the united states|united states supreme court",
            court)):
        return []
    return [f"No. {n}" for n in re.findall(r"\b\d{2}[-A]\d{1,5}\b", dockets)]
