"""Which court a few words name, as CourtListener's court id.

The words may be a query's own hint ("Doe v. Roe (7th Cir. 2009)"), the
header of an opinion from Google Scholar, or the source line of one of its
search results.  Nothing recognized gives an empty answer, never a guess.
"""

from __future__ import annotations

import re
from typing import Optional

from court_catalog import (
    bluebook_federal_trial_court,
    CIRCUIT_COURTS,
    COURT_BLUEBOOK,
    DISTRICT_COURTS,
    plain_state_names,
    FORMER_NAMES,
    RENAMED_COURTS,
    STATE_COURTS,
)


SCOTUS_COURT_ID = "scotus"


# --- Jurisdiction hint parsing ----------------------------------------------
# A query may pin the court itself — "Doe v. Roe (7th Cir. 2009)" — in which
# case the search is aimed straight at that jurisdiction.  Only a court hint
# set off from the name (a trailing parenthetical, a trailing clause after a
# comma, or a bare trailing "Nth Cir.") is recognized, so an ordinary party
# name is never mistaken for a jurisdiction.

CIRCUIT_ORDINAL_IDS = {
    "1st": "ca1", "2d": "ca2", "2nd": "ca2", "3d": "ca3", "3rd": "ca3",
    "4th": "ca4", "5th": "ca5", "6th": "ca6", "7th": "ca7", "8th": "ca8",
    "9th": "ca9", "10th": "ca10", "11th": "ca11",
    "first": "ca1", "second": "ca2", "third": "ca3", "fourth": "ca4",
    "fifth": "ca5", "sixth": "ca6", "seventh": "ca7", "eighth": "ca8",
    "ninth": "ca9", "tenth": "ca10", "eleventh": "ca11",
}

# Reverse lookup of a federal district court's Bluebook abbreviation, with
# periods/spaces removed ("S.D.N.Y." → "sdny", "N.D. Cal." → "ndcal").
DISTRICT_ABBR_IDS = {
    abbr.replace(".", "").replace(" ", "").lower(): cid
    for cid, abbr in DISTRICT_COURTS.items()
}

# State name → that state's court list, and every state court's Bluebook
# abbreviation (all levels) → its CourtListener court id, for resolving a
# state court hint ("Cal." → cal, "Cal. Ct. App." → calctapp).
STATE_NAME_COURTS = {state.lower(): courts for state, courts in STATE_COURTS}
STATE_COURT_ABBR_IDS = {
    abbr.replace(".", "").replace(" ", "").lower(): cid
    for _state, courts in STATE_COURTS for cid, abbr, _label in courts
}
# …and by the names some have taken since, "Md. App. Ct.", or went by before,
# "Cal. Dist. Ct. App."
STATE_COURT_ABBR_IDS.update(
    (renamed.replace(".", "").replace(" ", "").lower(),
     STATE_COURT_ABBR_IDS[abbr.replace(".", "").replace(" ", "").lower()])
    for abbr, (_day, renamed) in (*RENAMED_COURTS.items(),
                                  *FORMER_NAMES.items())
    if abbr.replace(".", "").replace(" ", "").lower()
    in STATE_COURT_ABBR_IDS)

CIRCUIT_HINT_RE = re.compile(
    r"(?P<ord>\d{1,2}(?:st|nd|rd|d|th)|first|second|third|fourth|fifth|"
    r"sixth|seventh|eighth|ninth|tenth|eleventh)\s+cir(?:cuit)?\.?",
    re.IGNORECASE,
)
DC_CIRCUIT_HINT_RE = re.compile(r"\bd\.?\s*c\.?\s+cir(?:cuit)?\.?", re.IGNORECASE)
FED_CIRCUIT_HINT_RE = re.compile(r"\bfed(?:eral)?\.?\s+cir(?:cuit)?\.?",
                                  re.IGNORECASE)
SCOTUS_HINT_RE = re.compile(
    r"\b(?:scotus|u\.?\s*s\.?\s+supreme\s+court|united\s+states\s+supreme\s+"
    r"court|supreme\s+court\s+of\s+the\s+united\s+states)\b",
    re.IGNORECASE,
)
YEAR_TAIL_RE = re.compile(r"[\s,]*(?:19|20)\d{2}\s*$")


def classify_court_hint(hint: str) -> Optional[tuple[str, str]]:
    """Resolve a court-hint string ("7th Cir.", "S.D.N.Y.", "Cal.") to
    (space-separated court ids, label), or None when it names no known court."""
    h = YEAR_TAIL_RE.sub("", (hint or "").strip()).strip(" ,.;()[]")
    if not h:
        return None
    low = h.lower()

    if SCOTUS_HINT_RE.search(low):
        return SCOTUS_COURT_ID, "U.S. Supreme Court"
    m = CIRCUIT_HINT_RE.search(low)
    if m:
        cid = CIRCUIT_ORDINAL_IDS.get(m.group("ord").lower())
        if cid:
            return cid, CIRCUIT_COURTS.get(cid, cid)
    if DC_CIRCUIT_HINT_RE.search(low):
        return "cadc", CIRCUIT_COURTS["cadc"]
    if FED_CIRCUIT_HINT_RE.search(low):
        return "cafc", CIRCUIT_COURTS["cafc"]

    # Federal district court, by its Bluebook abbreviation.
    key = low.replace(".", "").replace(" ", "")
    cid = DISTRICT_ABBR_IDS.get(key)
    if cid:
        return cid, DISTRICT_COURTS[cid]

    # State court by its Bluebook abbreviation, any level ("Cal." → cal,
    # "Cal. Ct. App." → calctapp, "Tex. App." → texapp).
    cid = STATE_COURT_ABBR_IDS.get(key)
    if cid:
        return cid, COURT_BLUEBOOK.get(cid, cid)

    # State named in full ("California", "California Court of Appeal"):
    # identify the state, then classify the specific court it names.
    for state_low, courts in STATE_NAME_COURTS.items():
        if low == state_low or low.startswith(state_low + " "):
            cid = classify_state_court(low, courts)
            return cid, COURT_BLUEBOOK.get(cid, cid)
    return None


def detect_jurisdiction(query: str) -> Optional[tuple[str, str, str]]:
    """If *query* pins a court — "Doe v. Roe (7th Cir. 2009)", "Smith, 9th
    Cir." — return (court_ids, name_without_hint, label).  None otherwise."""
    q = (query or "").strip()

    # 1. A trailing parenthetical: "... (7th Cir. 2009)".
    m = re.search(r"[(\[]([^)\]]*)[)\]]\s*$", q)
    if m:
        hit = classify_court_hint(m.group(1))
        if hit:
            name = q[:m.start()].strip(" ,;-–—")
            return hit[0], name, hit[1]

    # 2. A trailing clause after the last comma: "..., 9th Cir.".
    if "," in q:
        head, tail = q.rsplit(",", 1)
        if tail.strip() and len(tail.split()) <= 4:
            hit = classify_court_hint(tail)
            if hit:
                return hit[0], head.strip(" ,;-–—"), hit[1]

    # 3. A bare trailing circuit, with no delimiter: "... 7th Cir.".
    for rx in (CIRCUIT_HINT_RE, DC_CIRCUIT_HINT_RE, FED_CIRCUIT_HINT_RE):
        m = rx.search(q)
        if m and YEAR_TAIL_RE.sub("", q[m.end():]).strip() == "":
            hit = classify_court_hint(q[m.start():])
            if hit:
                return hit[0], q[:m.start()].strip(" ,;-–—"), hit[1]
    return None


STATE_HIGH_COURT_IDS = {
    courts[0][0] for _state, courts in STATE_COURTS if courts
}


def spotlight_court_priority(court_id: str) -> int:
    """Coarse authority order for saved opinions lacking a citation count.

    CourtListener's broad name pass uses citation count as its authority
    signal and adds a dedicated Supreme Court pass.  The local opinion store
    has no citation counts, so court level is the stable equivalent tie-break:
    SCOTUS, then federal circuits/state high courts, then other known courts.
    Name tier and name closeness still control before this value.
    """
    cid = (court_id or "").strip().lower()
    if cid == SCOTUS_COURT_ID:
        return 4
    if cid in CIRCUIT_COURTS or cid in STATE_HIGH_COURT_IDS:
        return 3
    if cid in DISTRICT_COURTS or cid in COURT_BLUEBOOK:
        return 2
    return 1 if cid else 0


CIRCUIT_ORDINALS = {
    # Spelled-out (opinion headers) and digit ordinals (results bylines).
    "first": "ca1", "second": "ca2", "third": "ca3", "fourth": "ca4",
    "fifth": "ca5", "sixth": "ca6", "seventh": "ca7", "eighth": "ca8",
    "ninth": "ca9", "tenth": "ca10", "eleventh": "ca11",
    "1st": "ca1", "2nd": "ca2", "3rd": "ca3", "4th": "ca4", "5th": "ca5",
    "6th": "ca6", "7th": "ca7", "8th": "ca8", "9th": "ca9", "10th": "ca10",
    "11th": "ca11",
}

# Google Scholar prefixes a state result's court with the state's Bluebook
# abbreviation minus periods/spaces ("N.D." → "ND", "Cal." → "Cal").  Map
# that key to the state's court list (court of last resort first) so the
# prefix selects the right CourtListener court ids.
SCHOLAR_STATE_PREFIX: dict[str, list[tuple[str, str, str]]] = {
    _courts[0][1].replace(".", "").replace(" ", "").lower(): _courts
    for _state, _courts in STATE_COURTS
}


def classify_state_court(text: str, courts: list[tuple[str, str, str]]) -> str:
    """Pick a state's CourtListener court id from a court description,
    matching against the catalog's court labels (rule of last resort first).
    "" for a trial court CourtListener has no id for: it is not the state's
    highest court."""
    t = re.sub(r"\s+", " ", text or "").strip().lower()
    high = courts[0][0]
    # Not Texas's Court of Criminal Appeals, which hears no others.
    inter = next((cid for cid, _abbr, label in courts[1:]
                  if "criminal" not in label.lower()), "")

    def known(cid: str) -> str:
        return cid if cid in COURT_BLUEBOOK else ""

    def by_label(*keywords: str) -> str:
        for cid, _abbr, label in courts:
            ll = label.lower()
            if any(k in ll for k in keywords):
                return cid
        return ""

    # Most specific named courts first, matched to the catalog's labels.
    if "criminal" in t:
        hit = by_label("criminal")
        if hit:
            return hit
    if "civil" in t:
        hit = by_label("civil")
        if hit:
            return hit
    if "appellate div" in t:        # Scholar's bylines cut it so
        return "nyappdiv" if high == "ny" else (by_label("appellate division")
                                                or inter or high)
    if "special appeals" in t:
        return by_label("special") or inter or high
    if "commonwealth" in t:
        return by_label("commonwealth") or inter or high
    if high == "nj" and re.search(r"\b(?:law|chancery) div", t):
        return known("njsuperctlawdiv" if "law" in t else "njsuperctchdiv")
    if "superior" in t:
        return by_label("superior") or known(f"{high}superct")
    if "chancery" in t:
        return by_label("chancery") or known(f"{high}ch")
    # Generic intermediate appellate court (its name varies by state:
    # "Court of Appeal(s)", "Appeals Court", "Appellate Court", "District
    # Court of Appeal").  Maryland, New York, and D.C. name their highest
    # court this way instead.
    if (re.search(r"courts? of appeal", t) or "appeals court" in t
            or "appellate court" in t):
        # Maryland's are its Supreme Court and Appellate Court since 2022.
        if high in ("ny", "dc") or high == "md" and "appellate" not in t:
            return high
        return inter or high
    if high == "ny" and "appellate term" in t:
        return "nyappterm"
    if "supreme" in t:
        # New York's is its trial court.
        return "nysupct" if high == "ny" else high
    if high == "ny":
        for word, cid in (("surrogate", "nysurct"), ("family", "nyfamct"),
                          ("civil", "nycivct"), ("criminal", "nycrimct")):
            if word in t:
                return cid
    if re.search(r"common pleas|(?:county|city|municipal|circuit|district|"
                 r"justice|probate|family|magistrate|juvenile|claims)\s+court|"
                 r"court of claims|dist\. court", t):
        return ""
    return high


#: Federal courts outside the circuits, the districts and the states, as a
#: Scholar header names them, by CourtListener id — courts whose citations
#: still name them: "Brown v. United States, 524 F.2d 693 (Ct. Cl. 1975)".
#: A header line must open with the name; one that only mentions the court
#: ("On appeal from the United States Court of Claims") is about another.
SCHOLAR_FEDERAL_COURTS = (
    ("united states court of federal claims", "uscfc"),
    ("united states court of claims", "cc"),
    ("court of claims of the united states", "cc"),
    ("united states court of international trade", "cit"),
    ("united states customs court", "cusc"),
    ("united states court of customs and patent appeals", "ccpa"),
    ("united states tax court", "tax"),
    ("tax court of the united states", "tax"),
    ("united states court of appeals for veterans claims", "cavet"),
    ("united states court of appeals for the armed forces", "caaf"),
)


def scholar_court_id(blocks) -> str:
    """CourtListener court ID inferred from the Scholar header's court line
    (used when a case was opened from Scholar with no CourtListener record)."""
    for b in blocks[:8]:
        if b.kind != "center":
            continue
        # "Supreme Court of Hawai`i" is the Hawaii Supreme Court.
        t = re.sub(r"\s+", " ", plain_state_names(b.text())
                   ).strip().rstrip(".").lower()
        if not t or "court" not in t or "district court" in t or "bankruptcy" in t:
            continue
        # …and so is a federal circuit court of old, which names its state:
        # "Circuit Court, D. Virginia." (26 F. Cas. 979) is C.C.D. Va.
        # (scholar_trial_court), not Virginia's own courts.
        if bluebook_federal_trial_court(re.sub(r"\s+", " ", b.text()).strip()):
            continue
        # The caption is no court line, though its parties may name a state
        # and a "court" — "WP Company LLC, d/b/a The Washington Post" put a
        # Fourth Circuit case in the Supreme Court of Washington.  A court
        # line is short and names no adversaries.
        if len(t) > 160 or re.search(r"\svs?\.\s", t):
            continue
        if "supreme court" in t and "united states" in t:
            return "scotus"
        for court_name, court_id in SCHOLAR_FEDERAL_COURTS:
            if t.startswith(court_name):
                return court_id
        m = re.search(
            r"court of appeals,? (?:for the )?(\w+(?: of columbia)?) circuit", t
        )
        if m:
            word = m.group(1)
            if word == "federal":
                return "cafc"
            if "columbia" in word:
                return "cadc"
            return CIRCUIT_ORDINALS.get(word, "")
        for state, courts in STATE_COURTS:
            if state.lower() not in t:
                continue
            return classify_state_court(t, courts)
    return ""


def scholar_trial_court(blocks) -> str:
    """The federal district or bankruptcy court a Scholar header names, as
    the Bluebook abbreviates it ("United States District Court N. D.
    Illinois, E. D." → "N.D. Ill."), or "".  :func:`scholar_court_id`
    leaves those to this: an F. Supp. or B.R. citation says nothing of the
    court, so its parenthetical has to (rule 10.4(a))."""
    for b in blocks[:8]:
        if b.kind != "center":
            continue
        abbr = bluebook_federal_trial_court(
            re.sub(r"\s+", " ", b.text()).strip())
        if abbr:
            return abbr
    return ""


def scholar_header_court(blocks) -> str:
    """The court a Scholar page's header names, as a CourtListener court id
    where there is exactly one for it ("ca11", "ilnd"), else as the
    Bluebook abbreviation — "" when the header names none."""
    court = scholar_court_id(blocks)
    if court:
        return court
    abbr = scholar_trial_court(blocks)
    ids = [cid for cid, bb in COURT_BLUEBOOK.items() if bb == abbr]
    return ids[0] if abbr and len(ids) == 1 else abbr


def scholar_source_segments(source: str) -> list[str]:
    """A Scholar result byline reads "<citations> - <court>, <year> -
    Google Scholar"; split it on the dashes and drop the publisher tail —
    Scholar's own, or the site a result links to instead ("504 US 428, 112
    S. Ct. 2059, … - Supreme Court, 1992 - law.cornell.edu" is Burdick v.
    Takushi's, which had been dated by its S. Ct. page, 2059)."""
    segs = [s.strip() for s in re.split(r"\s+-\s+", source or "") if s.strip()]
    while segs and (segs[-1].lower() == "google scholar"
                    or re.fullmatch(r"[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}",
                                    segs[-1].lower())):
        segs.pop()
    return segs


def scholar_court_desc_to_id(desc: str) -> str:
    """Map a Scholar court description to a CourtListener court id.  Handles
    state-prefixed bylines ("Cal: Court of Appeal", "La: Court of Appeals,
    4th Circuit") and federal ones ("Supreme Court", "Court of Appeals, 9th
    Circuit"), keeping a state's own appellate circuits out of the federal
    circuits."""
    desc = re.sub(r"\s+", " ", desc or "").strip().rstrip(".")
    if not desc:
        return ""
    # State-prefixed: a Bluebook state abbreviation, then a colon.
    m = re.match(r"([A-Za-z][A-Za-z.]{0,5}):\s*(.+)$", desc)
    if m:
        key = m.group(1).replace(".", "").lower()
        courts = SCHOLAR_STATE_PREFIX.get(key)
        if courts:
            return classify_state_court(m.group(2), courts)
        desc = m.group(2)  # unknown prefix — classify the remainder generically
    low = desc.lower()
    if low in ("supreme court", "us supreme court", "u.s. supreme court",
               "united states supreme court") or (
            "supreme court" in low and "united states" in low):
        return "scotus"
    m = re.search(
        r"court of appeals,?\s*(?:for the\s+)?(\w+(?: of columbia)?)\s+circuit", low
    )
    if m:
        word = m.group(1)
        if word == "federal":
            return "cafc"
        if "columbia" in word or word == "dc":
            return "cadc"
        return CIRCUIT_ORDINALS.get(word, "")
    return ""


def scholar_source_to_court_id(source: str) -> str:
    """Parse a Scholar result's source byline into a CourtListener court id."""
    segs = scholar_source_segments(source)
    if not segs:
        return ""
    court_year = re.sub(r",?\s*(1[6-9]\d{2}|20\d{2})\s*$", "", segs[-1])
    return scholar_court_desc_to_id(court_year)


def scholar_byline_trial_court(desc: str) -> str:
    """A federal trial court as Scholar's byline names it, in Bluebook form
    — "Dist. Court, WD Texas" → "W.D. Tex.", "Dist. Court, Dist. of
    Columbia" → "D.D.C." — or "" for any other court."""
    m = re.match(r"(Dist\.|District|Bankr\.|Bankruptcy)\s+Court,\s*(.+)$",
                 (desc or "").strip())
    if not m:
        return ""
    kind = ("Bankruptcy Court" if m.group(1).startswith("Bankr")
            else "District Court")
    place = re.sub(r"\b([NSEWMC])D\b", r"\1.D.", m.group(2))
    place = re.sub(r"\bDist\.\s+of\b", "District of", place)
    return bluebook_federal_trial_court(f"United States {kind}, {place}")


def scholar_source_year(source: str) -> str:
    """Extract the decision year from a Scholar source byline (preferring the
    year trailing the court segment over any stray year in the citations)."""
    segs = scholar_source_segments(source)
    if segs:
        m = re.search(r"(1[6-9]\d{2}|20\d{2})\s*$", segs[-1])
        if m:
            return m.group(1)
    m = re.search(r"\b(1[6-9]\d{2}|20\d{2})\b", source or "")
    return m.group(1) if m else ""
