"""Who wrote an opinion, read from its byline or a part's heading."""

from __future__ import annotations

import re


#: Judges' surnames whose capitals an all-caps byline hides and no rule can
#: put back — "DEMOSS" could as well be Demoss — keyed by their letters.
#: (The Supreme Court's need none: the rules below restore McReynolds,
#: O'Connor and Van Devanter.)
MIXED_CASE_SURNAMES: dict[str, str] = {
    re.sub(r"[^A-Z]", "", n.upper()): n for n in (
        "DeMoss", "VanDyke", "DiClerico", "MacKinnon", "DuBose", "DeGuilio",
    )
}

#: The short words of a name, which an all-caps byline prints in capitals:
#: "ST. EVE" is St. Eve, "JR." Jr., "VAN DEVANTER" Van Devanter.
NAME_SHORT_WORDS = {
    w.upper(): w for w in ("St", "Ste", "Jr", "Sr", "Mr", "Mrs", "Ms", "De",
                           "Du", "Da", "Di", "La", "Le", "Van", "Von", "Del")
}

ROMAN_NUMERAL_RE = re.compile(r"(?:I{1,3}|IV|VI{0,3}|IX|X)")


def fix_name_case(name: str) -> str:
    """Render an all-caps surname from an opinion header in normal case:
    REHNQUIST → Rehnquist, O'CONNOR (or O’CONNOR) → O'Connor, McAULIFFE →
    McAuliffe, DeMOSS → DeMoss, ST. EVE → St. Eve.  Words already in mixed
    case, initials and Roman numerals pass through."""
    def cap(run: "re.Match") -> str:
        s = run.group(0)
        return s[:1].upper() + s[1:].lower()

    def fix(wd: str) -> str:
        letters = "".join(c for c in wd if c.isalpha())
        if len(letters) <= 1 or ROMAN_NUMERAL_RE.fullmatch(letters):
            return wd                       # an initial, or "III"
        upper = sum(c.isupper() for c in letters)
        # The source's own capitals opening a name — "McREYNOLDS",
        # "DeMOSS", "MacKINNON", "VanDYKE" — say how it is written.
        lead = re.match(r"([A-Z][a-z]{1,2})([A-Z]{2,}.*)$", wd)
        if lead and upper > len(letters) // 2:
            return lead.group(1) + re.sub(r"[A-Za-z]+", cap, lead.group(2))
        if upper <= len(letters) // 2 or not letters.isupper():
            return wd                       # already mixed case (Wood)
        known = MIXED_CASE_SURNAMES.get(letters)
        if known and wd.upper().startswith(known.upper()):
            return known + wd[len(known):]
        short = NAME_SHORT_WORDS.get(letters)
        if short and wd.upper().startswith(short.upper()):
            return short + wd[len(short):]
        if len(letters) <= 2:
            return wd                       # "IN", "OF": no name's
        # Each run of letters between apostrophes (straight or curly) and
        # hyphens: O’CONNOR → O’Connor, SMITH-JONES → Smith-Jones — accented
        # ones among them: PÉREZ → Pérez (it had been "PÉRez").
        out = re.sub(r"[^\W\d_]+", cap, wd)
        if out.startswith("Mc") and len(out) > 2 and out[2].isalpha():
            out = "Mc" + out[2].upper() + out[3:]
        return out

    return " ".join(fix(w) for w in name.split())


#: A byline's title for the judges named before it: "Circuit Judges", "JJ.",
#: "Chief Judge", "Senior Circuit Judge", "United States District Judge".
BYLINE_TITLE_RE = re.compile(
    r"(?:the\s+)?(?:united\s+states\s+)?"
    r"(?:(?:chief|senior|presiding|associate|acting)\s+)*"
    r"(?:circuit\s+|district\s+|bankruptcy\s+|magistrate\s+)?"
    r"(?:judges?|justices?)"
    r"|c\.\s?j\.|ch\.\s?j\.|jj?\.|p\.\s?j\.",
    re.IGNORECASE)
BYLINE_CHIEF_RE = re.compile(r"(?:the\s+)?chief\b|c\.\s?j\.|ch\.\s?j\.",
                              re.IGNORECASE)

# A Justice's byline as Circuit Justice, deciding an application alone in
# chambers: "CHIEF JUSTICE ROBERTS, Circuit Justice." (Maryland v. King, 567
# U.S. 1301), "Chief Justice Rehnquist, Circuit Justice." (Morison v. United
# States, 486 U.S. 1306), "MR. JUSTICE DOUGLAS, Circuit Justice.".
JUSTICE_NAME = (r"(?:\*\d+[A-Za-z]{0,2}\s+)?(?:(?:MR|MRS|MS)\.\s+)?"
                 r"(?:THE\s+)?(?P<chief>CHIEF\s+)?JUSTICE\s+"
                 r"(?P<name>[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*)*?)")
IN_CHAMBERS_BYLINE_RE = re.compile(
    JUSTICE_NAME + r",?\s+(?:as\s+)?Circuit\s+Justice\b", re.IGNORECASE)
# …or a bare byline, "MR. JUSTICE DOUGLAS.", under the heading the reports
# give such an opinion: "Opinion in Chambers", "IN CHAMBERS".
JUSTICE_BYLINE_RE = re.compile(JUSTICE_NAME + r"\s*[.:]?", re.IGNORECASE)
IN_CHAMBERS_HEADING_RE = re.compile(
    r"(?:\*\d+[A-Za-z]{0,2}\s+)?(?:Opinion\s+)?in\s+chambers\.?",
    re.IGNORECASE)


def byline_writers(head: str) -> "list[tuple[str, bool]]":
    """The judges a byline names as writing together, each with whether
    the Chief: "WILKINSON and AGEE, Circuit Judges, with whom NIEMEYER,
    Circuit Judge, joins" is [("WILKINSON", False), ("AGEE", False)];
    "JUSTICE BREYER, JUSTICE SOTOMAYOR, and JUSTICE KAGAN" the three.
    *head* is the byline up to its role ("dissenting").  [] for a byline of
    one writer, or one not read as names and titles alone."""
    head = re.split(r",?\s+(?:with\s+whom|joined\s+by|in\s+which)\b", head,
                    maxsplit=1, flags=re.IGNORECASE)[0]
    writers: list = []
    pending: list = []      # [name, chief, styled "JUSTICE"], title to come
    for seg in re.split(r"\s*,\s*", head):
        seg = re.sub(r"^(?:and|&)\s+", "", seg.strip(), flags=re.IGNORECASE)
        # "MILAN D. SMITH, JR., Circuit Judge": the name's own, no writer.
        if not seg or re.fullmatch(r"(?:Jr|Sr)\.?|I{2,3}|IV", seg,
                                   re.IGNORECASE):
            continue
        # "KETHLEDGE, Circuit Judge. concurring." closes its title so.
        if (BYLINE_TITLE_RE.fullmatch(seg)
                or BYLINE_TITLE_RE.fullmatch(seg.rstrip("."))):
            # "KING, Chief Judge, and …": the title is the name's before it.
            if pending and BYLINE_CHIEF_RE.match(seg):
                pending[-1][1] = True
            writers += pending
            pending = []
            continue
        # A comma the printer dropped, "Wilson, Chief Justice Lockwood and
        # Browne, Justices": the title is the name's before it.
        lost = re.match(r"Chief\s+Justice\s+(?=[A-Z])", seg)
        if lost and len(pending) == 1 and not any(pending[0][1:]):
            writers.append([pending.pop()[0], True, False])
            seg = seg[lost.end():]
        for piece in re.split(r"\s+(?:and|&)\s+", seg, flags=re.IGNORECASE):
            m = re.fullmatch(r"(?:(?:MR|MRS|MS)\.\s+)?(?:(THE\s+)?(CHIEF\s+)?"
                             r"(JUSTICE)\s+)?([A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*)*)",
                             piece.strip(), re.IGNORECASE)
            if (not m or not m.group(4)[:1].isupper()
                    or re.search(r"\b(?:judges?|justices?)\b", m.group(4),
                                 re.IGNORECASE)):
                return []
            pending.append([m.group(4), bool(m.group(2)),
                            bool(m.group(3))])
    # A name no title follows is a writer only as "JUSTICE KAGAN" is —
    # "BIRCH, J., Separate Dissenting Opinion." is Birch's alone.
    if pending and not all(styled for _n, _c, styled in pending):
        return []
    writers += pending
    return ([(name, chief) for name, chief, _styled in writers]
            if len(writers) > 1 else [])


def joint_writers(writers: "list[tuple[str, bool]]") -> str:
    """Judges writing together as rule 10.6.1 names them: "Wilkinson &
    Agee, JJ.", "Breyer, Sotomayor & Kagan, JJ." — an ampersand before the
    last, no comma before it — and a Chief first, apart: "Roberts, C.J.,
    Thomas & Gorsuch, JJ.", "Rehnquist, C.J., & White, J."."""
    def amp(names: list) -> str:
        return (names[0] if len(names) == 1
                else ", ".join(names[:-1]) + " & " + names[-1])

    chiefs = [name for name, chief in writers if chief]
    rest = [name for name, chief in writers if not chief]
    if not chiefs:
        return f"{amp(rest)}, JJ."
    lead = ", ".join(f"{name}, C.J." for name in chiefs)
    if not rest:
        return lead
    if len(rest) == 1:
        return f"{lead}, & {rest[0]}, J."
    return f"{lead}, {amp(rest)}, JJ."


def part_author(label: str, loose: bool = False) -> str:
    """The writer named in a part's heading — "MR. JUSTICE REHNQUIST,
    dissenting" → "Rehnquist" — or "per curiam" for an opinion issued in the
    Court's name.  "" when the heading names nobody.

    ``loose`` accepts any capitalised word as a last resort, for a heading
    whose wording none of the usual forms match."""
    text = re.sub(r"\s+", " ", label or "").strip()
    # Per curiam opinions are not written by a named justice; the surname
    # extraction below would otherwise produce the truncated "Per".
    if re.search(r"per\s+curiam", text, re.IGNORECASE):
        return "per curiam"
    m = (re.search(r"\b(?:[Cc]hief\s+)?(?:JUSTICE|Justice)\s+"
                   r"([A-Z][A-Za-z'’.]+)", text)
         or re.search(r"\b([A-Z][A-Za-z'’]{2,}),\s*(?:C\.\s*)?J\.", text)
         or re.search(r"\(([A-Z][A-Za-z'’.]+)", text))
    if not m:
        # A circuit byline names its judge in full as often as not: "KAREN
        # LeCRAFT HENDERSON, Circuit Judge, dissenting" is Henderson, and
        # "ST. EVE, Circuit Judge" St. Eve.
        judge = re.match(
            r"(?:\*\d+[A-Za-z]{0,2}\s+)*([A-Z][\w.'’ -]{1,60}?),\s*"
            r"(?:(?:Chief|Senior|Presiding)\s+)?(?:(?:Circuit|District)\s+)?"
            r"Judge\b", text)
        if judge:
            words = judge.group(1).split()
            surname = words[-1:]
            while (len(words) > len(surname)
                   and words[-len(surname) - 1].rstrip(".").lower() in (
                       "st", "van", "von", "de", "del", "della", "la", "le",
                       "da", "di", "du")):
                surname = words[-len(surname) - 1:]
            return " ".join(
                w[:1] + w[1:].lower() if w.isupper() and len(w) > 1 else w
                for w in surname)
        if loose:
            m = re.search(r"\b([A-Z][A-Za-z'’]{2,})\b", text)
    if not m:
        return ""
    name = m.group(1).rstrip(".")
    if name.isupper():      # THOMAS → Thomas
        name = name[:1] + name[1:].lower()
    return name


#: What each kind of writing is called in full, for a hover tip — a parts strip
#: has room for a surname at most, and colour alone does not say whether a
#: writing is a dissent or a concurrence.
PART_KIND_NAMES = {
    "majority": "Opinion of the Court",
    "concurrence": "Concurrence",
    "dissent": "Dissent",
    "separate": "Separate opinion",
    "syllabus": "Syllabus",
    "header": "Caption",
}


#: The kinds of part somebody signs.  A syllabus or a caption has no author,
#: so a capitalised word in its heading is its own name, not a judge's.
AUTHORED_PART_KINDS = frozenset(
    {"majority", "concurrence", "dissent", "separate"})


def part_tip_text(label: str, kind: str, page: object = None) -> str:
    """What the pointer resting on a part of the labelled strip says: the kind
    of writing and who wrote it, plus the page it starts on when that is
    known.  The slim rail that replaces that strip carries no tip — pointing
    at the scrollbar names every writing at once (see _PartNameFlash)."""
    name = PART_KIND_NAMES.get(kind, "Part")
    if kind == "majority" and label == "Order":
        # The unsigned order a court issues (google_scholar.segment_blocks).
        return f"Order of the court — p. {page}" if page else "Order of the court"
    if kind == "separate" and re.search(r"^\s*Statement\b|\brespecting\b",
                                        label or "", re.IGNORECASE):
        name = "Statement"      # respecting an order: neither concurs nor dissents
    author = part_author(label, loose=kind in AUTHORED_PART_KINDS)
    if author and author.lower() == name.lower():
        author = ""     # a heading that is only the word "Dissent" names nobody
    if author == "per curiam":
        text = f"{name} (per curiam)"
    elif author:
        text = f"{name} — {author}"
    else:
        text = name
    return f"{text} — p. {page}" if page else text


#: What the rail flashes for a writing whose heading names nobody — the kind
#: of writing itself, as short as it goes.
PART_FLASH_FALLBACKS = {
    "majority": "OPINION",
    "concurrence": "CONCURRENCE",
    "dissent": "DISSENT",
    "separate": "SEPARATE OPINION",
    "syllabus": "SYLLABUS",
}


def part_flash_name(label: str, kind: str) -> str:
    """The name the parts rail flashes for a writing while the scrollbar is in
    use: its author's surname set in caps, the way the reports print it —
    "REHNQUIST", "PER CURIAM" — or the kind of writing where the heading names
    nobody at all."""
    name = part_author(label, loose=kind in AUTHORED_PART_KINDS)
    if name and name.lower() == PART_KIND_NAMES.get(kind, "").lower():
        name = ""       # a heading that is only the word "Dissent" names nobody
    return (name or PART_FLASH_FALLBACKS.get(kind, "OPINION")).upper()
