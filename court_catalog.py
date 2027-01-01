"""
Court catalog for CourtListener
===============================
Structured catalog of CourtListener court IDs:

  * ``COURT_BLUEBOOK`` — court ID → Bluebook (21st ed.) abbreviation,
    used for citations and filenames.  SCOTUS is absent intentionally —
    the court name is omitted for SCOTUS cites.
  * ``CATALOG`` — a nested tree for the court-picker UI.  A group is
    ``(label, [children])``; a leaf is ``(court_id, label)``.  The two are
    distinguished by the type of the second element (list vs str).
"""

from __future__ import annotations

import re

# --- Federal appellate -----------------------------------------------------

CIRCUIT_COURTS: dict[str, str] = {
    "ca1":   "1st Cir.",
    "ca2":   "2d Cir.",
    "ca3":   "3d Cir.",
    "ca4":   "4th Cir.",
    "ca5":   "5th Cir.",
    "ca6":   "6th Cir.",
    "ca7":   "7th Cir.",
    "ca8":   "8th Cir.",
    "ca9":   "9th Cir.",
    "ca10":  "10th Cir.",
    "ca11":  "11th Cir.",
    "cadc":  "D.C. Cir.",
    "cafc":  "Fed. Cir.",
}

_CIRCUIT_LABELS: list[tuple[str, str]] = [
    ("ca1", "First Circuit"),
    ("ca2", "Second Circuit"),
    ("ca3", "Third Circuit"),
    ("ca4", "Fourth Circuit"),
    ("ca5", "Fifth Circuit"),
    ("ca6", "Sixth Circuit"),
    ("ca7", "Seventh Circuit"),
    ("ca8", "Eighth Circuit"),
    ("ca9", "Ninth Circuit"),
    ("ca10", "Tenth Circuit"),
    ("ca11", "Eleventh Circuit"),
    ("cadc", "D.C. Circuit"),
    ("cafc", "Federal Circuit"),
]

# A court of appeals as its opinions' headers name it: "United States Court
# of Appeals, Sixth Circuit.", "… for the District of Columbia Circuit", and
# before 1948 "United States Circuit Court of Appeals, Ninth Circuit."
_CIRCUIT_LINE_RE = re.compile(
    r"\bcourt\s+of\s+appeals,?\s+(?:for\s+the\s+)?"
    r"(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"eleventh|federal|district\s+of\s+columbia|d\.\s?c\.)\s+circuit\b",
    re.IGNORECASE)
_CIRCUIT_LINE_IDS = {
    label.split()[0].lower(): cid for cid, label in _CIRCUIT_LABELS
    if cid not in ("cadc",)
}


def circuit_court_id(name: str) -> str:
    """The id of the federal court of appeals a court line names —
    "United States Court of Appeals, Sixth Circuit." is "ca6" — or ""."""
    m = _CIRCUIT_LINE_RE.search(re.sub(r"\s+", " ", name or ""))
    if not m:
        return ""
    word = m.group(1).lower()
    if word.startswith(("district", "d.")):
        return "cadc"
    return _CIRCUIT_LINE_IDS.get(word, "")


# --- Federal district courts ------------------------------------------------

DISTRICT_COURTS: dict[str, str] = {
    "akd":   "D. Alaska",
    "almd":  "M.D. Ala.",   "alnd":  "N.D. Ala.",   "alsd":  "S.D. Ala.",
    "ared":  "E.D. Ark.",   "arwd":  "W.D. Ark.",
    "azd":   "D. Ariz.",
    "cacd":  "C.D. Cal.",   "caed":  "E.D. Cal.",
    "cand":  "N.D. Cal.",   "casd":  "S.D. Cal.",
    "cod":   "D. Colo.",
    "ctd":   "D. Conn.",
    "ded":   "D. Del.",
    "dcd":   "D.D.C.",
    "flmd":  "M.D. Fla.",   "flnd":  "N.D. Fla.",   "flsd":  "S.D. Fla.",
    "gamd":  "M.D. Ga.",    "gand":  "N.D. Ga.",     "gasd":  "S.D. Ga.",
    "gud":   "D. Guam",
    "hid":   "D. Haw.",
    "idd":   "D. Idaho",
    "ilcd":  "C.D. Ill.",   "ilnd":  "N.D. Ill.",    "ilsd":  "S.D. Ill.",
    "innd":  "N.D. Ind.",   "insd":  "S.D. Ind.",
    "iand":  "N.D. Iowa",   "iasd":  "S.D. Iowa",
    "ksd":   "D. Kan.",
    "kyed":  "E.D. Ky.",    "kywd":  "W.D. Ky.",
    "laed":  "E.D. La.",    "lamd":  "M.D. La.",     "lawd":  "W.D. La.",
    "med":   "D. Me.",
    "mdd":   "D. Md.",
    "mad":   "D. Mass.",
    "mied":  "E.D. Mich.",  "miwd":  "W.D. Mich.",
    "mnd":   "D. Minn.",
    "msnd":  "N.D. Miss.",  "mssd":  "S.D. Miss.",
    "moed":  "E.D. Mo.",    "mowd":  "W.D. Mo.",
    "mtd":   "D. Mont.",
    "ned":   "D. Neb.",
    "nvd":   "D. Nev.",
    "nhd":   "D.N.H.",
    "njd":   "D.N.J.",
    "nmd":   "D.N.M.",
    "nmid":  "D.N. Mar. I.",
    "nyed":  "E.D.N.Y.",    "nynd":  "N.D.N.Y.",
    "nysd":  "S.D.N.Y.",    "nywd":  "W.D.N.Y.",
    "nced":  "E.D.N.C.",    "ncmd":  "M.D.N.C.",     "ncwd":  "W.D.N.C.",
    "ndd":   "D.N.D.",
    "ohnd":  "N.D. Ohio",   "ohsd":  "S.D. Ohio",
    "oked":  "E.D. Okla.",  "oknd":  "N.D. Okla.",   "okwd":  "W.D. Okla.",
    "ord":   "D. Or.",
    "paed":  "E.D. Pa.",    "pamd":  "M.D. Pa.",     "pawd":  "W.D. Pa.",
    "prd":   "D.P.R.",
    "rid":   "D.R.I.",
    "scd":   "D.S.C.",
    "sdd":   "D.S.D.",
    "tned":  "E.D. Tenn.",  "tnmd":  "M.D. Tenn.",   "tnwd":  "W.D. Tenn.",
    "txed":  "E.D. Tex.",   "txnd":  "N.D. Tex.",
    "txsd":  "S.D. Tex.",   "txwd":  "W.D. Tex.",
    "utd":   "D. Utah",
    "vtd":   "D. Vt.",
    "vaed":  "E.D. Va.",    "vawd":  "W.D. Va.",
    "vid":   "D.V.I.",
    "waed":  "E.D. Wash.",  "wawd":  "W.D. Wash.",
    "wvnd":  "N.D. W. Va.", "wvsd":  "S.D. W. Va.",
    "wied":  "E.D. Wis.",   "wiwd":  "W.D. Wis.",
    "wyd":   "D. Wyo.",
}

# --- Specialized federal courts ----------------------------------------------

SPECIAL_COURTS: dict[str, str] = {
    "cit":   "Ct. Int'l Trade",
    "uscfc": "Fed. Cl.",
    "tax":   "T.C.",
    "cavet": "Vet. App.",
    "caaf":  "C.A.A.F.",
    "bap1":  "B.A.P. 1st Cir.", "bap2": "B.A.P. 2d Cir.",
    "bap6":  "B.A.P. 6th Cir.", "bap8": "B.A.P. 8th Cir.",
    "bap9":  "B.A.P. 9th Cir.", "bap10": "B.A.P. 10th Cir.",
}

_SPECIAL_LABELS: list[tuple[str, str]] = [
    ("uscfc", "Court of Federal Claims"),
    ("cit", "Court of International Trade"),
    ("tax", "U.S. Tax Court"),
    ("cavet", "Court of Appeals for Veterans Claims"),
    ("caaf", "Court of Appeals for the Armed Forces"),
    ("bap1", "Bankruptcy Appellate Panel"),
    ("bap2", "Bankruptcy Appellate Panel"),
    ("bap6", "Bankruptcy Appellate Panel"),
    ("bap8", "Bankruptcy Appellate Panel"),
    ("bap9", "Bankruptcy Appellate Panel"),
    ("bap10", "Bankruptcy Appellate Panel"),
]

# --- Circuits ------------------------------------------------------------------

# Geographic circuit for each federal district (fixed by 28 U.S.C. §§ 41,
# 1294 — not available from the API: Court.appeals_to is unpopulated).
CIRCUIT_OF_DISTRICT: dict[str, str] = {}
for _cir, _dists in {
    "ca1": ("med", "mad", "nhd", "prd", "rid"),
    "ca2": ("ctd", "nyed", "nynd", "nysd", "nywd", "vtd"),
    "ca3": ("ded", "njd", "paed", "pamd", "pawd", "vid"),
    "ca4": ("mdd", "nced", "ncmd", "ncwd", "scd", "vaed", "vawd",
            "wvnd", "wvsd"),
    "ca5": ("laed", "lamd", "lawd", "msnd", "mssd", "txed", "txnd",
            "txsd", "txwd"),
    "ca6": ("kyed", "kywd", "mied", "miwd", "ohnd", "ohsd", "tned",
            "tnmd", "tnwd"),
    "ca7": ("ilcd", "ilnd", "ilsd", "innd", "insd", "wied", "wiwd"),
    "ca8": ("ared", "arwd", "iand", "iasd", "mnd", "moed", "mowd",
            "ned", "ndd", "sdd"),
    "ca9": ("akd", "azd", "cacd", "caed", "cand", "casd", "gud", "hid",
            "idd", "mtd", "nvd", "nmid", "ord", "waed", "wawd"),
    "ca10": ("cod", "ksd", "nmd", "oked", "oknd", "okwd", "utd", "wyd"),
    "ca11": ("almd", "alnd", "alsd", "flmd", "flnd", "flsd", "gamd",
             "gand", "gasd"),
    "cadc": ("dcd",),
}.items():
    for _d in _dists:
        CIRCUIT_OF_DISTRICT[_d] = _cir

# Specialized federal courts whose appeals go to a single circuit.
SPECIAL_UP: dict[str, str] = {
    "uscfc": "cafc", "cit": "cafc", "cavet": "cafc",
    "bap1": "ca1", "bap2": "ca2", "bap6": "ca6", "bap8": "ca8",
    "bap9": "ca9", "bap10": "ca10",
}

# --- State courts ------------------------------------------------------------
# Per state: (state name, [(court_id, bluebook abbr, display label), ...]).
# The first entry is the state's court of last resort.

STATE_COURTS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Alabama", [
        ("ala", "Ala.", "Supreme Court"),
        ("alacrimapp", "Ala. Crim. App.", "Court of Criminal Appeals"),
        ("alacivapp", "Ala. Civ. App.", "Court of Civil Appeals"),
    ]),
    ("Alaska", [
        ("alaska", "Alaska", "Supreme Court"),
        ("alaskactapp", "Alaska Ct. App.", "Court of Appeals"),
    ]),
    ("Arizona", [
        ("ariz", "Ariz.", "Supreme Court"),
        ("arizctapp", "Ariz. Ct. App.", "Court of Appeals"),
    ]),
    ("Arkansas", [
        ("ark", "Ark.", "Supreme Court"),
        ("arkctapp", "Ark. Ct. App.", "Court of Appeals"),
    ]),
    ("California", [
        ("cal", "Cal.", "Supreme Court"),
        ("calctapp", "Cal. Ct. App.", "Court of Appeal"),
    ]),
    ("Colorado", [
        ("colo", "Colo.", "Supreme Court"),
        ("coloctapp", "Colo. App.", "Court of Appeals"),
    ]),
    ("Connecticut", [
        ("conn", "Conn.", "Supreme Court"),
        ("connappct", "Conn. App. Ct.", "Appellate Court"),
    ]),
    ("Delaware", [
        ("del", "Del.", "Supreme Court"),
        ("delch", "Del. Ch.", "Court of Chancery"),
        ("delsuperct", "Del. Super. Ct.", "Superior Court"),
    ]),
    ("District of Columbia", [("dc", "D.C.", "Court of Appeals")]),
    ("Florida", [
        ("fla", "Fla.", "Supreme Court"),
        ("fladistctapp", "Fla. Dist. Ct. App.", "District Courts of Appeal"),
    ]),
    ("Georgia", [
        ("ga", "Ga.", "Supreme Court"),
        ("gactapp", "Ga. Ct. App.", "Court of Appeals"),
    ]),
    ("Hawaii", [
        ("haw", "Haw.", "Supreme Court"),
        ("hawapp", "Haw. Ct. App.", "Intermediate Court of Appeals"),
    ]),
    ("Idaho", [
        ("idaho", "Idaho", "Supreme Court"),
        ("idahoctapp", "Idaho Ct. App.", "Court of Appeals"),
    ]),
    ("Illinois", [
        ("ill", "Ill.", "Supreme Court"),
        ("illappct", "Ill. App. Ct.", "Appellate Court"),
    ]),
    ("Indiana", [
        ("ind", "Ind.", "Supreme Court"),
        ("indctapp", "Ind. Ct. App.", "Court of Appeals"),
    ]),
    ("Iowa", [
        ("iowa", "Iowa", "Supreme Court"),
        ("iowactapp", "Iowa Ct. App.", "Court of Appeals"),
    ]),
    ("Kansas", [
        ("kan", "Kan.", "Supreme Court"),
        ("kanctapp", "Kan. Ct. App.", "Court of Appeals"),
    ]),
    ("Kentucky", [
        ("ky", "Ky.", "Supreme Court"),
        ("kyctapp", "Ky. Ct. App.", "Court of Appeals"),
    ]),
    ("Louisiana", [
        ("la", "La.", "Supreme Court"),
        ("lactapp", "La. Ct. App.", "Courts of Appeal"),
    ]),
    ("Maine", [("me", "Me.", "Supreme Judicial Court")]),
    ("Maryland", [
        ("md", "Md.", "Supreme Court (Court of Appeals)"),
        ("mdctspecapp", "Md. Ct. Spec. App.", "Appellate Court (Court of Special Appeals)"),
    ]),
    ("Massachusetts", [
        ("mass", "Mass.", "Supreme Judicial Court"),
        ("massappct", "Mass. App. Ct.", "Appeals Court"),
    ]),
    ("Michigan", [
        ("mich", "Mich.", "Supreme Court"),
        ("michctapp", "Mich. Ct. App.", "Court of Appeals"),
    ]),
    ("Minnesota", [
        ("minn", "Minn.", "Supreme Court"),
        ("minnctapp", "Minn. Ct. App.", "Court of Appeals"),
    ]),
    ("Mississippi", [
        ("miss", "Miss.", "Supreme Court"),
        ("missctapp", "Miss. Ct. App.", "Court of Appeals"),
    ]),
    ("Missouri", [
        ("mo", "Mo.", "Supreme Court"),
        ("moctapp", "Mo. Ct. App.", "Court of Appeals"),
    ]),
    ("Montana", [("mont", "Mont.", "Supreme Court")]),
    ("Nebraska", [
        ("neb", "Neb.", "Supreme Court"),
        ("nebctapp", "Neb. Ct. App.", "Court of Appeals"),
    ]),
    ("Nevada", [
        ("nev", "Nev.", "Supreme Court"),
        ("nevapp", "Nev. Ct. App.", "Court of Appeals"),
    ]),
    ("New Hampshire", [("nh", "N.H.", "Supreme Court")]),
    ("New Jersey", [
        ("nj", "N.J.", "Supreme Court"),
        ("njsuperctappdiv", "N.J. Super. Ct. App. Div.",
         "Superior Court, Appellate Division"),
    ]),
    ("New Mexico", [
        ("nm", "N.M.", "Supreme Court"),
        ("nmctapp", "N.M. Ct. App.", "Court of Appeals"),
    ]),
    ("New York", [
        ("ny", "N.Y.", "Court of Appeals"),
        ("nyappdiv", "N.Y. App. Div.", "Appellate Division"),
    ]),
    ("North Carolina", [
        ("nc", "N.C.", "Supreme Court"),
        ("ncctapp", "N.C. Ct. App.", "Court of Appeals"),
    ]),
    ("North Dakota", [("nd", "N.D.", "Supreme Court")]),
    ("Ohio", [
        ("ohio", "Ohio", "Supreme Court"),
        ("ohioctapp", "Ohio Ct. App.", "Courts of Appeals"),
    ]),
    ("Oklahoma", [
        ("okla", "Okla.", "Supreme Court"),
        ("oklacrimapp", "Okla. Crim. App.", "Court of Criminal Appeals"),
        ("oklacivapp", "Okla. Civ. App.", "Court of Civil Appeals"),
    ]),
    ("Oregon", [
        ("or", "Or.", "Supreme Court"),
        ("orctapp", "Or. Ct. App.", "Court of Appeals"),
    ]),
    ("Pennsylvania", [
        ("pa", "Pa.", "Supreme Court"),
        ("pasuperct", "Pa. Super. Ct.", "Superior Court"),
        ("pacommwct", "Pa. Commw. Ct.", "Commonwealth Court"),
    ]),
    ("Rhode Island", [("ri", "R.I.", "Supreme Court")]),
    ("South Carolina", [
        ("sc", "S.C.", "Supreme Court"),
        ("scctapp", "S.C. Ct. App.", "Court of Appeals"),
    ]),
    ("South Dakota", [("sd", "S.D.", "Supreme Court")]),
    ("Tennessee", [
        ("tenn", "Tenn.", "Supreme Court"),
        ("tennctapp", "Tenn. Ct. App.", "Court of Appeals"),
        ("tenncrimapp", "Tenn. Crim. App.", "Court of Criminal Appeals"),
    ]),
    ("Texas", [
        ("tex", "Tex.", "Supreme Court"),
        ("texcrimapp", "Tex. Crim. App.", "Court of Criminal Appeals"),
        ("texapp", "Tex. App.", "Courts of Appeals"),
    ]),
    ("Utah", [
        ("utah", "Utah", "Supreme Court"),
        ("utahctapp", "Utah Ct. App.", "Court of Appeals"),
    ]),
    ("Vermont", [("vt", "Vt.", "Supreme Court")]),
    ("Virginia", [
        ("va", "Va.", "Supreme Court"),
        ("vactapp", "Va. Ct. App.", "Court of Appeals"),
    ]),
    ("Washington", [
        ("wash", "Wash.", "Supreme Court"),
        ("washctapp", "Wash. Ct. App.", "Court of Appeals"),
    ]),
    ("West Virginia", [("wva", "W. Va.", "Supreme Court of Appeals")]),
    ("Wisconsin", [
        ("wis", "Wis.", "Supreme Court"),
        ("wisctapp", "Wis. Ct. App.", "Court of Appeals"),
    ]),
    ("Wyoming", [("wyo", "Wyo.", "Supreme Court")]),
]

# Court IDs CourtListener uses that don't belong in the picker tree —
# historical courts and the busier state trial courts — but that should
# still produce a proper Bluebook abbreviation in citations.
EXTRA_BLUEBOOK: dict[str, str] = {
    "alactapp": "Ala. Ct. App.",       # Court of Appeals (1911-1969)
    "calappdeptsuper": "Cal. App. Dep't Super. Ct.",
    "connsuperct": "Conn. Super. Ct.",
    "gasuperct": "Ga. Super. Ct.",
    "masssuperct": "Mass. Super. Ct.",
    "massdistct": "Mass. Dist. Ct.",
    "mesuperct": "Me. Super. Ct.",
    "njch": "N.J. Ch.",                # Court of Chancery (pre-1948)
    "njeanda": "N.J.",                 # Court of Errors and Appeals (highest, pre-1948)
    "njsuperctchdiv": "N.J. Super. Ct. Ch. Div.",
    "njsuperctlawdiv": "N.J. Super. Ct. Law Div.",
    "nysupct": "N.Y. Sup. Ct.",        # the trial court, despite the name
    "nyappterm": "N.Y. App. Term",
    "nysurct": "N.Y. Sur. Ct.",
    "nyfamct": "N.Y. Fam. Ct.",
    "nycivct": "N.Y. Civ. Ct.",
    "nycrimct": "N.Y. Crim. Ct.",
    "ohioctcl": "Ohio Ct. Cl.",
    "risuperct": "R.I. Super. Ct.",
    "tennsuperct": "Tenn. Super. Ct.",
    "delfamct": "Del. Fam. Ct.",
    "guam": "Guam",
    "indsuperct": "Ind. Super. Ct.",
    "indtc": "Ind. T.C.",
    "kyctapphigh": "Ky.",              # Court of Appeals (highest, pre-1976)
    "massdistctapp": "Mass. Dist. Ct. App. Div.",
    "navajo": "Navajo",
    "amsamoa": "Am. Samoa",
    "ariztaxct": "Ariz. Tax Ct.",
    "ctappindterr": "Indian Terr.",    # Court of Appeals, 1895-1907
    "dakotasup": "Dakota",             # the Territory's Supreme Court
    "dcorphanct": "D.C. Orphans' Ct.",
    "delorphct": "Del. Orphans' Ct.",
    "mdgenct": "Md. Gen. Ct.",
    "ndctapp": "N.D. Ct. App.",
    "nmariana": "N. Mar. I.",
    "nycommnapp": "N.Y. Comm'n App.",  # beside the Court of Appeals, 1870-75
    "nymarct": "N.Y. Marine Ct.",
    "superctguam": "Guam Super. Ct.",
    "vagensess": "Va. Gen. Ct.",
    "wvactapp": "W. Va. Ct. App.",     # the Intermediate Court, from 2022
    "ncbizct": "N.C. Super. Ct.",      # the Business Court, a part of it
    "ncsuperct": "N.C. Super. Ct.",
    "nhsuperct": "N.H. Super. Ct.",
    "njtaxct": "N.J. Tax Ct.",
    "nycfamct": "N.Y. Fam. Ct.",
    "nychanct": "N.Y. Ch.",
    "nyclaimsct": "N.Y. Ct. Cl.",
    "nycountyct": "N.Y. Cnty. Ct.",
    "nyctcompl": "N.Y. Ct. Com. Pl.",
    "nycterr": "N.Y.",                 # Court for the Correction of Errors
    "ohcirct": "Ohio Cir. Ct.",
    "ohctcompl": "Ohio Ct. Com. Pl.",
    "ortc": "Or. T.C.",
    "pactcompl": "Pa. Ct. Com. Pl.",
    "paorphct": "Pa. Orphans' Ct.",
    "prapp": "P.R. Ct. App.",
    "prsupreme": "P.R.",
    "superctny": "N.Y. Super. Ct.",
    "texbizct": "Tex. Bus. Ct.",
    "texcommnapp": "Tex. Comm'n App.",
    "virginislands": "V.I.",
    "visuper": "V.I. Super. Ct.",
    "vtsuperct": "Vt. Super. Ct.",
    # The attorneys general, whose opinions CourtListener has beside the
    # courts'.
    **{cid: f"{state} Att'y Gen." for cid, state in {
        "arkag": "Ark.", "calag": "Cal.", "coloag": "Colo.", "kanag": "Kan.",
        "laag": "La.", "mdag": "Md.", "minnag": "Minn.", "moag": "Mo.",
        "nebag": "Neb.", "oklaag": "Okla.", "texag": "Tex.",
        "washag": "Wash.", "wisag": "Wis.", "nyag": "N.Y.",
        "flaag": "Fla."}.items()},
}

# Historical and low-traffic federal courts, generated from CourtListener's
# own court names via bluebook_federal_trial_court (plus hand entries for
# specials and two CL misspellings): the old circuit courts abolished in
# 1912 ("circtsdny" -> "C.C.S.D.N.Y." for United States v. Cohn, 128 F.
# 615), the pre-split single-district courts ("ald" -> "D. Ala."), every
# bankruptcy court, and the familiar boards.  Without these a case loaded
# from CourtListener printed the raw id in its parenthetical.
HISTORICAL_FEDERAL_BLUEBOOK: dict[str, str] = {
    "akb": "Bankr. D. Alaska",
    "ald": "D. Ala.",
    "almb": "Bankr. M.D. Ala.",
    "alnb": "Bankr. N.D. Ala.",
    "alsb": "Bankr. S.D. Ala.",
    "arb": "Bankr. D. Ariz.",
    "ard": "D. Ark.",
    "areb": "Bankr. E.D. Ark.",
    "arwb": "Bankr. W.D. Ark.",
    "acca": "A. Ct. Crim. App.",
    "usafctmilrev": "A.F.C.M.R.",      # the Courts of Military Review, until
    "usarmymilrev": "A.C.M.R.",        # the Courts of Criminal Appeals (1994)
    "cgcomilrev": "C.G.C.M.R.",
    "usnmcmilrev": "N.M.C.M.R.",
    "mc": "U.S.C.M.C.R.",              # Court of Military Commission Review
    "tecoa": "Temp. Emer. Ct. App.",
    "reglrailreorgct": "Reg'l Rail Reorg. Ct.",
    "fisc": "FISA Ct.",
    "fiscr": "FISA Ct. Rev.",
    "afcca": "A.F. Ct. Crim. App.",
    "armfor": "C.A.A.F.",
    "asbca": "A.S.B.C.A.",
    "bia": "B.I.A.",
    "bpai": "B.P.A.I.",
    "bta": "B.T.A.",
    "bva": "Bd. Vet. App.",
    "cacb": "Bankr. C.D. Cal.",
    "caeb": "Bankr. E.D. Cal.",
    "californiad": "D. Cal.",
    "canalzoned": "D.C.Z.",
    "canb": "Bankr. N.D. Cal.",
    "casb": "Bankr. S.D. Cal.",
    "cavc": "Vet. App.",
    "cc": "Ct. Cl.",
    "ccpa": "C.C.P.A.",
    "cma": "C.M.A.",
    "eca": "Emer. Ct. App.",
    "jpml": "J.P.M.L.",
    "nmcca": "N-M. Ct. Crim. App.",
    "olc": "O.L.C.",
    "uscgcoca": "C.G. Ct. Crim. App.",
    "circtcapefearnc": "C.C.D.N.C.",
    "circtdal": "C.C.D. Ala.",
    "circtdalb": "C.C.D.N.C.",
    "circtdalbanyny": "C.C.D.N.Y.",
    "circtdar": "C.C.D. Ark.",
    "circtdca": "C.C.D. Cal.",
    "circtdco": "C.C.D. Colo.",
    "circtdct": "C.C.D. Conn.",
    "circtddc": "C.C.D.D.C.",
    "circtdedenton": "C.C.D.N.C.",
    "circtdel": "C.C.D. Del.",
    "circtdga": "C.C.D. Ga.",
    "circtdia": "C.C.D. Iowa",
    "circtdid": "C.C.D. Idaho",
    "circtdil": "C.C.D. Ill.",
    "circtdin": "C.C.D. Ind.",
    "circtdks": "C.C.D. Kan.",
    "circtdky": "C.C.D. Ky.",
    "circtdla": "C.C.D. La.",
    "circtdma": "C.C.D. Mass.",
    "circtdmd": "C.C.D. Md.",
    "circtdme": "C.C.D. Me.",
    "circtdmi": "C.C.D. Mich.",
    "circtdmn": "C.C.D. Minn.",
    "circtdmo": "C.C.D. Mo.",
    "circtdms": "C.C.D. Miss.",
    "circtdmt": "C.C.D. Mont.",
    "circtdnd": "C.C.D.N.D.",
    "circtdne": "C.C.D. Neb.",
    "circtdnewbern": "C.C.D.N.C.",
    "circtdnh": "C.C.D.N.H.",
    "circtdnj": "C.C.D.N.J.",
    "circtdnv": "C.C.D. Nev.",
    "circtdoh": "C.C.D. Ohio",
    "circtdor": "C.C.D. Or.",
    "circtdpa": "C.C.D. Pa.",
    "circtdpamptico": "C.C.D.N.C.",
    "circtdri": "C.C.D.R.I.",
    "circtdsc": "C.C.D.S.C.",
    "circtdsd": "C.C.D.S.D.",
    "circtdtx": "C.C.D. Tex.",
    "circtdut": "C.C.D. Utah",
    "circtdva": "C.C.D. Va.",
    "circtdvt": "C.C.D. Vt.",
    "circtdwa": "C.C.D. Wash.",
    "circtdwi": "C.C.D. Wis.",
    "circtdwilm": "C.C.D.N.C.",
    "circtdwv": "C.C.D. W. Va.",
    "circtdwy": "C.C.D. Wyo.",
    "circtedar": "C.C.E.D. Ark.",
    "circtedil": "C.C.E.D. Ill.",
    "circtedky": "C.C.E.D. Ky.",
    "circtedla": "C.C.E.D. La.",
    "circtedmi": "C.C.E.D. Mich.",
    "circtedmo": "C.C.E.D. Mo.",
    "circtednc": "C.C.E.D.N.C.",
    "circtedny": "C.C.E.D.N.Y.",
    "circtedok": "C.C.E.D. Okla.",
    "circtedpa": "C.C.E.D. Pa.",
    "circtedsc": "C.C.E.D.S.C.",
    "circtedtn": "C.C.E.D. Tenn.",
    "circtedtx": "C.C.E.D. Tex.",
    "circtedva": "C.C.E.D. Va.",
    "circtedwa": "C.C.E.D. Wash.",
    "circtedwi": "C.C.E.D. Wis.",
    "circtmdal": "C.C.M.D. Ala.",
    "circtmdpa": "C.C.M.D. Pa.",
    "circtmdtn": "C.C.M.D. Tenn.",
    "circtnc": "C.C.D.N.C.",
    "circtndal": "C.C.N.D. Ala.",
    "circtndca": "C.C.N.D. Cal.",
    "circtndfl": "C.C.N.D. Fla.",
    "circtndga": "C.C.N.D. Ga.",
    "circtndil": "C.C.N.D. Ill.",
    "circtndms": "C.C.N.D. Miss.",
    "circtndny": "C.C.N.D.N.Y.",
    "circtndoh": "C.C.N.D. Ohio",
    "circtndtx": "C.C.N.D. Tex.",
    "circtndwv": "C.C.N.D. W. Va.",
    "circtnia": "C.C.N.D. Iowa",
    "circtny": "C.C.D.N.Y.",
    "circtsdal": "C.C.S.D. Ala.",
    "circtsdca": "C.C.S.D. Cal.",
    "circtsdfl": "C.C.S.D. Fla.",
    "circtsdga": "C.C.S.D. Ga.",
    "circtsdia": "C.C.S.D. Iowa",
    "circtsdil": "C.C.S.D. Ill.",
    "circtsdms": "C.C.S.D. Miss.",
    "circtsdny": "C.C.S.D.N.Y.",
    "circtsdoh": "C.C.S.D. Ohio",
    "circtsdtex": "C.C.S.D. Tex.",
    "circtsdwv": "C.C.S.D. W. Va.",
    "circttenn": "C.C.D. Tenn.",
    "circtwdar": "C.C.W.D. Ark.",
    "circtwdky": "C.C.W.D. Ky.",
    "circtwdla": "C.C.W.D. La.",
    "circtwdmi": "C.C.W.D. Mich.",
    "circtwdmo": "C.C.W.D. Mo.",
    "circtwdnc": "C.C.W.D.N.C.",
    "circtwdny": "C.C.W.D.N.Y.",
    "circtwdok": "C.C.W.D. Okla.",
    "circtwdpa": "C.C.W.D. Pa.",
    "circtwdtex": "C.C.W.D. Tex.",
    "circtwdtn": "C.C.W.D. Tenn.",
    "circtwdva": "C.C.W.D. Va.",
    "circtwdwa": "C.C.W.D. Wash.",
    "circtwdwi": "C.C.W.D. Wis.",
    "cob": "Bankr. D. Colo.",
    "com": "Comm. Ct.",
    "ctb": "Bankr. D. Conn.",
    "cusc": "Cust. Ct.",
    "dcb": "Bankr. D.D.C.",
    "deb": "Bankr. D. Del.",
    "fld": "D. Fla.",
    "flmb": "Bankr. M.D. Fla.",
    "flnb": "Bankr. N.D. Fla.",
    "flsb": "Bankr. S.D. Fla.",
    "gad": "D. Ga.",
    "gamb": "Bankr. M.D. Ga.",
    "ganb": "Bankr. N.D. Ga.",
    "gasb": "Bankr. S.D. Ga.",
    "gub": "Bankr. D. Guam",
    "hib": "Bankr. D. Haw.",
    "iad": "D. Iowa",
    "ianb": "Bankr. N.D. Iowa",
    "iasb": "Bankr. S.D. Iowa",
    "idb": "Bankr. D. Idaho",
    "ilcb": "Bankr. C.D. Ill.",
    "illinoisd": "D. Ill.",
    "illinoised": "E.D. Ill.",
    "ilnb": "Bankr. N.D. Ill.",
    "ilsb": "Bankr. S.D. Ill.",
    "indianad": "D. Ind.",
    "innb": "Bankr. N.D. Ind.",
    "insb": "Bankr. S.D. Ind.",
    "ksb": "Bankr. D. Kan.",
    "kyd": "D. Ky.",
    "kyeb": "Bankr. E.D. Ky.",
    "kywb": "Bankr. W.D. Ky.",
    "lad": "D. La.",
    "laeb": "Bankr. E.D. La.",
    "lamb": "Bankr. M.D. La.",
    "lawb": "Bankr. W.D. La.",
    "mab": "Bankr. D. Mass.",
    "mdb": "Bankr. D. Md.",
    "meb": "Bankr. D. Me.",
    "michd": "D. Mich.",
    "mieb": "Bankr. E.D. Mich.",
    "missd": "D. Miss.",
    "miwb": "Bankr. W.D. Mich.",
    "mnb": "Bankr. D. Minn.",
    "mod": "D. Mo.",
    "moeb": "Bankr. E.D. Mo.",
    "mowb": "Bankr. W.D. Mo.",
    "msnb": "Bankr. N.D. Miss.",
    "mspb": "M.S.P.B.",
    "mssb": "Bankr. S.D. Miss.",
    "mtb": "Bankr. D. Mont.",
    "ncd": "D.N.C.",
    "nceb": "Bankr. E.D.N.C.",
    "ncmb": "Bankr. M.D.N.C.",
    "ncwb": "Bankr. W.D.N.C.",
    "ndb": "Bankr. D.N.D.",
    "nebraskab": "Bankr. D. Neb.",
    "nhb": "Bankr. D.N.H.",
    "njb": "Bankr. D.N.J.",
    "nmb": "Bankr. D.N.M.",
    "nmib": "Bankr. D. N. Mar. I.",
    "nvb": "Bankr. D. Nev.",
    "nyd": "D.N.Y.",
    "nyeb": "Bankr. E.D.N.Y.",
    "nynb": "Bankr. N.D.N.Y.",
    "nysb": "Bankr. S.D.N.Y.",
    "nywb": "Bankr. W.D.N.Y.",
    "ohiod": "D. Ohio",
    "ohnb": "Bankr. N.D. Ohio",
    "ohsb": "Bankr. S.D. Ohio",
    "okd": "D. Okla.",
    "okeb": "Bankr. E.D. Okla.",
    "oknb": "Bankr. N.D. Okla.",
    "okwb": "Bankr. W.D. Okla.",
    "orb": "Bankr. D. Or.",
    "paeb": "Bankr. E.D. Pa.",
    "pamb": "Bankr. M.D. Pa.",
    "pawb": "Bankr. W.D. Pa.",
    "pennsylvaniad": "D. Pa.",
    "prb": "Bankr. D.P.R.",
    "ptab": "P.T.A.B.",
    "rib": "Bankr. D.R.I.",
    "scb": "Bankr. D.S.C.",
    "sdb": "Bankr. D.S.D.",
    "southcarolinaed": "E.D.S.C.",
    "southcarolinawd": "W.D.S.C.",
    "tennessed": "D. Tenn.",
    "tennesseeb": "Bankr. D. Tenn.",
    "texd": "D. Tex.",
    "tneb": "Bankr. E.D. Tenn.",
    "tnmb": "Bankr. M.D. Tenn.",
    "tnwb": "Bankr. W.D. Tenn.",
    "ttab": "T.T.A.B.",
    "txeb": "Bankr. E.D. Tex.",
    "txnb": "Bankr. N.D. Tex.",
    "txsb": "Bankr. S.D. Tex.",
    "txwb": "Bankr. W.D. Tex.",
    "utb": "Bankr. D. Utah",
    "vad": "D. Va.",
    "vaeb": "Bankr. E.D. Va.",
    "vawb": "Bankr. W.D. Va.",
    "vib": "Bankr. D.V.I.",
    "vtb": "Bankr. D. Vt.",
    "waeb": "Bankr. E.D. Wash.",
    "washd": "D. Wash.",
    "wawb": "Bankr. W.D. Wash.",
    "wieb": "Bankr. E.D. Wis.",
    "wisd": "D. Wis.",
    "wiwb": "Bankr. W.D. Wis.",
    "wvad": "D. W. Va.",
    "wvnb": "Bankr. N.D. W. Va.",
    "wvsb": "Bankr. S.D. W. Va.",
    "wyb": "Bankr. D. Wyo.",
}


# --- Merged Bluebook map (same content the GUI used previously) ---------------

COURT_BLUEBOOK: dict[str, str] = {}
COURT_BLUEBOOK.update(CIRCUIT_COURTS)
COURT_BLUEBOOK.update(DISTRICT_COURTS)
COURT_BLUEBOOK.update(SPECIAL_COURTS)
COURT_BLUEBOOK.update(EXTRA_BLUEBOOK)
COURT_BLUEBOOK.update(HISTORICAL_FEDERAL_BLUEBOOK)
for _state, _courts in STATE_COURTS:
    for _cid, _abbr, _label in _courts:
        COURT_BLUEBOOK[_cid] = _abbr

# --- Hawaiʻi, spelled with its ʻokina -----------------------------------------
# The state's courts write their name "Hawaiʻi", and the ʻokina comes through
# as whatever the source had to hand: Google Scholar sets it as a backtick
# ("Supreme Court of Hawai`i"), others as an apostrophe or a curly quote.
# Every table here is keyed on plain "Hawaii", and a court named any other
# way went unrecognized: no court in the parenthetical, and the State's own
# courts not known for its own ("State of Hawai`i" cited as "Hawai'i").
_HAWAII_OKINA_RE = re.compile(
    r"\bhawai[`'‘’ʻʼ]i\b", re.IGNORECASE)


def plain_state_names(text: str) -> str:
    """*text* with every ʻokina spelling of Hawaiʻi made plain "Hawaii", for
    matching against the state names the court tables are keyed on."""
    return _HAWAII_OKINA_RE.sub("Hawaii", text or "")


# --- Bluebook abbreviation from a court's full name ---------------------------
# CourtListener knows thousands of courts; COURT_BLUEBOOK maps only the ids
# the picker offers (plus EXTRA_BLUEBOOK).  For everything else the GUI falls
# back to the court *name* CourtListener supplies ("Court of Appeals of Ohio,
# Twelfth Appellate District") — bluebook_court_from_name turns that into the
# proper T1/T10 form ("Ohio Ct. App.") instead of printing the name raw.

STATE_BLUEBOOK: dict[str, str] = {
    "alabama": "Ala.", "alaska": "Alaska", "arizona": "Ariz.",
    "arkansas": "Ark.", "california": "Cal.", "colorado": "Colo.",
    "connecticut": "Conn.", "delaware": "Del.",
    "district of columbia": "D.C.", "florida": "Fla.", "georgia": "Ga.",
    "hawai'i": "Haw.", "hawaii": "Haw.", "idaho": "Idaho",
    "illinois": "Ill.", "indiana": "Ind.", "iowa": "Iowa",
    "kansas": "Kan.", "kentucky": "Ky.", "louisiana": "La.",
    "maine": "Me.", "maryland": "Md.", "massachusetts": "Mass.",
    "michigan": "Mich.", "minnesota": "Minn.", "mississippi": "Miss.",
    "missouri": "Mo.", "montana": "Mont.", "nebraska": "Neb.",
    "nevada": "Nev.", "new hampshire": "N.H.", "new jersey": "N.J.",
    "new mexico": "N.M.", "new york": "N.Y.", "north carolina": "N.C.",
    "north dakota": "N.D.", "ohio": "Ohio", "oklahoma": "Okla.",
    "oregon": "Or.", "pennsylvania": "Pa.", "rhode island": "R.I.",
    "south carolina": "S.C.", "south dakota": "S.D.",
    "tennessee": "Tenn.", "texas": "Tex.", "utah": "Utah",
    "vermont": "Vt.", "virginia": "Va.", "washington": "Wash.",
    "west virginia": "W. Va.", "wisconsin": "Wis.", "wyoming": "Wyo.",
    "puerto rico": "P.R.", "guam": "Guam", "virgin islands": "V.I.",
    "northern mariana islands": "N. Mar. I.", "american samoa": "Am. Samoa",
}

# Court-type phrase → Bluebook abbreviation, first match wins (specific
# phrases before the generic ones they contain).  An empty abbreviation
# means the state abbreviation alone names the court (its court of last
# resort — "Supreme Court of Ohio" cites as just "Ohio").
_COURT_TYPE_BLUEBOOK: list[tuple[str, str]] = [
    # Courts of last resort first — several contain "court of appeals"
    # ("Supreme Court of Appeals of West Virginia"), which must not fall
    # through to the intermediate-court mapping below.
    ("supreme judicial court", ""),
    ("supreme court of appeals", ""),
    ("supreme court of errors", ""),
    ("court of errors and appeals", ""),
    ("supreme court", ""),
    ("court of criminal appeals", "Crim. App."),
    ("court of civil appeals", "Civ. App."),
    ("court of special appeals", "Ct. Spec. App."),
    ("district court of appeals", "Dist. Ct. App."),
    ("district court of appeal", "Dist. Ct. App."),
    ("intermediate court of appeals", "Ct. App."),
    ("courts of appeals", "Ct. App."),
    ("court of appeals", "Ct. App."),
    ("court of appeal", "Ct. App."),
    ("appellate division", "App. Div."),
    ("appellate term", "App. Term"),
    ("appellate court", "App. Ct."),
    ("appeals court", "App. Ct."),
    ("superior court", "Super. Ct."),
    ("court of chancery", "Ch."),
    ("chancery court", "Ch."),
    ("commonwealth court", "Commw. Ct."),
    ("court of claims", "Ct. Cl."),
    ("court of common pleas", "Ct. Com. Pl."),
    ("surrogate's court", "Sur. Ct."),
    ("surrogate’s court", "Sur. Ct."),
    ("family court", "Fam. Ct."),
    ("orphans' court", "Orphans' Ct."),
    ("tax court", "T.C."),
    ("land court", "Land Ct."),
    ("probate court", "Prob. Ct."),
    ("circuit court", "Cir. Ct."),
    ("district court", "Dist. Ct."),
    ("county court", "Cnty. Ct."),
    ("municipal court", "Mun. Ct."),
    ("city court", "City Ct."),
    ("justice court", "Just. Ct."),
]


# Spelled-out federal district prefixes ("for the Eastern District of
# Pennsylvania") beside the abbreviated caption forms ("E.D. Pennsylvania").
_FED_DISTRICT_WORD = {
    "northern": "N.D.", "southern": "S.D.", "eastern": "E.D.",
    "western": "W.D.", "middle": "M.D.", "central": "C.D.",
}


def bluebook_federal_trial_court(name: str) -> str:
    """Bluebook abbreviation for a federal trial court from its caption
    name — "United States District Court, M.D. North Carolina, Greensboro
    Division" → "M.D.N.C.", "United States Bankruptcy Court, S.D. Texas,
    Houston Division" → "Bankr. S.D. Tex.", "District Court, E. D.
    Pennsylvania" → "E.D. Pa.", and the old federal circuit courts
    (abolished 1912): "Circuit Court, S. D. New York" → "C.C.S.D.N.Y." —
    or "" when the name isn't one (a "District Court of Appeal", a state
    trial "district court", a county "Circuit Court").

    Adjacent single-capital abbreviations close up (rule 6.1(b)):
    "S.D.N.Y.", "D.D.C.", "C.C.S.D.N.Y.", but "E.D. Pa.", "C.C.D. Mass.".
    """
    import re

    t = re.sub(r"\s+", " ", (name or "")).strip()
    low = t.lower()
    if "court of appeal" in low:
        return ""
    is_bankr = "bankruptcy court" in low
    is_circt = not is_bankr and "circuit court" in low
    if not (is_bankr or is_circt or "district court" in low):
        return ""
    state = ""
    spos = -1
    for sname in sorted(STATE_BLUEBOOK, key=len, reverse=True):
        m = re.search(r"\b" + re.escape(sname) + r"\b", low)
        if m:
            state = STATE_BLUEBOOK[sname]
            spos = m.start()
            break
    if not state:
        return ""
    # Only text before the state can carry the district ("N.D. Illinois,
    # Eastern Division" — the division tail after the state never matters,
    # and old single-district captions put a division there: "United States
    # District Court, South Dakota, C. D." is D.S.D., not C.D.S.D.).
    # CourtListener inverts some historical names ("U.S. Circuit Court for
    # the District of Southern New York"), hence the third alternative.
    head = low[:spos]
    dm = (re.search(r"\b([nsewmc])\.?\s?d\.(?=\s|$)", head)
          or re.search(r"\b(northern|southern|eastern|western|middle|central)"
                       r"\s+district\b", head)
          or re.search(r"\bdistrict\s+of\s+"
                       r"(northern|southern|eastern|western|middle|central)\b",
                       head))
    # A bare state "district court" or "circuit court" without a federal
    # marker is a state trial court ("District Court, City and County of
    # Denver, Colorado"; "Circuit Court for Baltimore County, Maryland").
    # A bare "D." immediately before the state is the federal single-
    # district form ("District Court, D. Alabama") — no state court
    # writes its name that way.
    if not (is_bankr or "united states" in low or "u.s." in low
            or "u. s." in low or dm or re.search(r"\bdistrict of\b", head)
            or re.search(r"\bd\.\s*$", head)):
        return ""
    prefix = "D."
    if dm:
        g = dm.group(1)
        prefix = g.upper() + ".D." if len(g) == 1 else _FED_DISTRICT_WORD[g]
    if re.fullmatch(r"(?:[A-Z]\.)+", state):
        abbr = prefix + state       # S.D.N.Y., M.D.N.C., D.D.C., D.P.R.
    else:
        abbr = f"{prefix} {state}"  # E.D. Pa., D. Mass., S.D. W. Va.
    if is_bankr:
        return f"Bankr. {abbr}"
    if is_circt:
        # "C.C." closes against the district group: C.C.S.D.N.Y., C.C.D. Mass.
        return f"C.C.{abbr}"
    return abbr


def bluebook_court_from_name(name: str) -> str:
    """Bluebook abbreviation for a state court from its full name
    ("Court of Appeals of Ohio" → "Ohio Ct. App.", "Supreme Court of
    California" → "Cal."), or "" when the name isn't recognized (the caller
    then keeps whatever it had).  Handles the high-court quirks: New York's
    and (historically) Maryland's and D.C.'s "Court of Appeals" are courts
    of last resort, and New York's "Supreme Court" is its trial court."""
    import re

    t = re.sub(r"\s+", " ", plain_state_names(name)).strip()
    if not t:
        return ""
    low = t.lower()
    state = ""
    # Longest name first with word boundaries, so "West Virginia" isn't
    # taken for "Virginia" (nor "Arkansas" for "Kansas").
    for sname in sorted(STATE_BLUEBOOK, key=len, reverse=True):
        if re.search(r"\b" + re.escape(sname) + r"\b", low):
            state = STATE_BLUEBOOK[sname]
            break
    if not state:
        return ""
    if state in ("N.Y.", "Md.", "D.C.") and "court of appeals" in low:
        return state  # the court of last resort, not an intermediate court
    if state == "N.Y." and "supreme court" in low:
        if "appellate division" in low:
            return "N.Y. App. Div."
        if "appellate term" in low:
            return "N.Y. App. Term"
        return "N.Y. Sup. Ct."  # New York's trial court
    if "superior court" in low and "appellate division" in low:
        return f"{state} Super. Ct. App. Div."
    for phrase, abbr in _COURT_TYPE_BLUEBOOK:
        if phrase in low:
            return f"{state} {abbr}".strip()
    return ""


# --- Whose courts decided it (rule 10.2.1(f)) --------------------------------
# "State of," "Commonwealth of," and "People of" drop out of a party name —
# except when the citation is to a decision of *that state's own* courts,
# where the bare designation is what survives: a New York Court of Appeals
# decision is "People v. Zackowitz, 254 N.Y. 192", while the Second Circuit's
# is "New York v. Tanella, 374 F.3d 141".  Deciding that needs the state whose
# judiciary the deciding court belongs to, which is never the state a federal
# court happens to sit in — S.D.N.Y. is a court of the United States, not of
# New York — so the federal maps above are deliberately excluded below.

# State abbreviation -> the state's name.  Later spellings win, which picks
# the plain "hawaii" over "hawai'i" for the same "Haw.".
_STATE_BY_BLUEBOOK: dict[str, str] = {
    abbr: name for name, abbr in STATE_BLUEBOOK.items()
}


def _norm_court_id(court_id: str) -> str:
    """Comparison key for a court id.  CAP slugs hyphenate where
    CourtListener ids run together ("ny-app-div" / "nyappdiv"), so the
    separators come out."""
    return re.sub(r"[^a-z0-9]", "", (court_id or "").strip().lower())


def _state_of_bluebook_abbr(abbr: str) -> str:
    """The state named by the leading element of a Bluebook court
    abbreviation ("N.Y. App. Div." -> "new york", "W. Va." -> "west
    virginia"), or "" when it does not open with one."""
    a = re.sub(r"\s+", " ", (abbr or "")).strip()
    for sabbr in sorted(_STATE_BY_BLUEBOOK, key=len, reverse=True):
        if a == sabbr or a.startswith(sabbr + " "):
            return _STATE_BY_BLUEBOOK[sabbr]
    return ""


# --- Picker tree --------------------------------------------------------------
# Group: (label, [children]); leaf: (court_id, label).

#: The states as the picker's State branch names them, by their Bluebook
#: abbreviation — so a state's district courts are filed under the same name.
_STATE_NAME_BY_ABBR: dict[str, str] = {
    STATE_BLUEBOOK[name.lower()]: name
    for name, _courts in STATE_COURTS if name.lower() in STATE_BLUEBOOK
}

# The district a district court's abbreviation opens with: "M.D." in "M.D.
# Ala.", "S.D." in "S.D.N.Y.", the bare "D." in "D. Alaska" and "D.D.C.".
_DISTRICT_PREFIX_RE = re.compile(r"^(?:[NSEWMC]\.)?D\.\s*")


def _district_state(abbr: str) -> str:
    """The state or territory a federal district court sits in, from its
    Bluebook abbreviation — "M.D. Ala." → "Alabama", "S.D.N.Y." → "New
    York", "D.D.C." → "District of Columbia", "D.N. Mar. I." → "Northern
    Mariana Islands" — or "" when the abbreviation names none."""
    place = _DISTRICT_PREFIX_RE.sub("", (abbr or "").strip(), count=1)
    if place in _STATE_NAME_BY_ABBR:
        return _STATE_NAME_BY_ABBR[place]
    name = _STATE_BY_BLUEBOOK.get(place, "")
    return " ".join(word if word in ("of", "the") else word[:1].upper()
                    + word[1:] for word in name.split())


def _circuit_groups() -> list[tuple]:
    """The lower federal courts, a group to each circuit — so one click
    takes in every court in it: its court of appeals; its district courts, in
    the alphabetical order of their states and territories, a state's
    several districts in a group of their own ("California": C.D., E.D.,
    N.D., S.D. Cal.) and a state's one district by the state's name ("Maine
    (D. Me.)"); then the specialized courts whose appeals go to that circuit
    alone (see SPECIAL_UP) — its bankruptcy appellate panel, or for the
    Federal Circuit the Court of Federal Claims, the Court of International
    Trade and the Court of Appeals for Veterans Claims."""
    special_labels = dict(_SPECIAL_LABELS)
    groups = []
    for circuit, name in _CIRCUIT_LABELS:
        by_state: dict[str, list[tuple[str, str]]] = {}
        for cid, abbr in sorted(DISTRICT_COURTS.items(), key=lambda kv: kv[1]):
            if CIRCUIT_OF_DISTRICT.get(cid) == circuit:
                by_state.setdefault(_district_state(abbr), []).append(
                    (cid, abbr))
        courts: list[tuple] = [
            (circuit, f"Court of Appeals ({CIRCUIT_COURTS[circuit]})")]
        for state, districts in sorted(by_state.items()):
            if len(districts) == 1:
                cid, abbr = districts[0]
                courts.append((cid, f"{state} ({abbr})"))
            else:
                courts.append((state, districts))
        courts += sorted(
            ((cid, f"{label} ({SPECIAL_COURTS[cid]})")
             for cid, label in special_labels.items()
             if SPECIAL_UP.get(cid) == circuit),
            key=lambda court: court[1])
        groups.append((name, courts))
    return groups


CATALOG: list[tuple] = [
    ("Federal", [
        ("scotus", "Supreme Court of the United States"),
        *_circuit_groups(),
        ("Specialized", [
            (cid, label) for cid, label in _SPECIAL_LABELS
            if cid not in SPECIAL_UP
        ]),
    ]),
    ("State", [
        (state, [(cid, f"{label} ({abbr})") for cid, abbr, label in courts])
        for state, courts in STATE_COURTS
    ]),
]


def all_court_ids() -> set[str]:
    """Every court ID present in the picker catalog."""
    ids: set[str] = set()

    def walk(nodes) -> None:
        for node in nodes:
            label_or_id, payload = node
            if isinstance(payload, list):
                walk(payload)
            else:
                ids.add(label_or_id)

    walk(CATALOG)
    return ids


#: Court id -> the state whose judiciary it belongs to.  Built from the
#: state-court catalog, plus the extra state courts, whose Bluebook
#: abbreviations name their state.
COURT_STATE: dict[str, str] = {}
for _state, _courts in STATE_COURTS:
    for _cid, _abbr, _label in _courts:
        COURT_STATE[_norm_court_id(_cid)] = _state.lower()
for _cid, _abbr in EXTRA_BLUEBOOK.items():
    _s = _state_of_bluebook_abbr(_abbr)
    if _s:
        COURT_STATE[_norm_court_id(_cid)] = _s

#: Every federal court id, so a federal court is recognized as federal even
#: when its name or id looks state-ish ("nysd", "D. Mass.").
_FEDERAL_COURT_IDS: set[str] = {"scotus", "us", "ussupct"} | {
    _norm_court_id(_cid) for _cid in (
        set(CIRCUIT_COURTS) | set(DISTRICT_COURTS) | set(SPECIAL_COURTS)
        | set(HISTORICAL_FEDERAL_BLUEBOOK)
    )
}

# A court *name* that marks the court as federal.  "Circuit" alone cannot:
# "Circuit Court of Cook County" is an Illinois trial court, so only a
# numbered (or D.C./Federal) circuit counts.
_FEDERAL_COURT_NAME_RE = re.compile(
    r"\b(?:united\s+states|u\.\s?s\.|federal|bankruptcy)\b|"
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|"
    r"tenth|eleventh|d\.?\s?c\.?)\s+cir",
    re.IGNORECASE,
)


def is_federal_court(court_id: str) -> bool:
    """Whether CourtListener's *court_id* ("nysd", "ca2", "scotus") is a
    federal court's."""
    return _norm_court_id(court_id) in _FEDERAL_COURT_IDS


def state_of_court(court_id: str = "", court_name: str = "") -> str:
    """The state whose own courts decided the case, lowercased ("new york"),
    for rule 10.2.1(f); "" for a federal court, an unrecognized one, or no
    information at all.

    Either hint alone is enough: *court_id* is a CourtListener id or a
    Caselaw Access Project slug ("ny", "ny-app-div"), *court_name* the
    court's name or its Bluebook abbreviation ("Court of Appeals of New
    York", "N.Y. App. Div.").  The id is consulted first because it is
    unambiguous; the name carries the rest.
    """
    cid = _norm_court_id(court_id)
    if cid:
        if cid in _FEDERAL_COURT_IDS:
            return ""
        state = COURT_STATE.get(cid) or COURT_STATE.get(undivided_court(cid))
        if state:
            return state
    name = re.sub(r"\s+", " ", (court_name or "")).strip()
    if not name or _FEDERAL_COURT_NAME_RE.search(name):
        return ""
    if bluebook_federal_trial_court(name):
        return ""
    # A name already in Bluebook form passes through unchanged, so one pass
    # covers both "Court of Appeals of New York" and "N.Y.".
    return _state_of_bluebook_abbr(bluebook_court_from_name(name) or name)


# CourtListener has split some states' intermediate courts by district, each a
# court of its own: "calctapp4d1", "txctapp14", "ohctapp7".
_DISTRICT_COURT_RES = tuple(
    (re.compile(pattern), parent) for pattern, parent in (
        (r"calctapp\d\w*", "calctapp"), (r"txctapp\d+[ab]?", "texapp"),
        (r"ohctapp\d+\w*", "ohioctapp"), (r"kyctapphigh", "kyctapp"),
        (r"nysupct\w+", "nysupct"), (r"fladistctapp\d", "fladistctapp"),
        (r"nycivct\w+", "nycivct"), (r"nycrimct\w+", "nycrimct"),
        (r"nysurct\w+", "nysurct"), (r"nysuperct\w+", "superctny"),
        (r"ny\w+ctyct", "nycountyct"), (r"gasuperct\w+", "gasuperct"),
        (r"pactcompl\w+", "pactcompl"), (r"paorphct\w+", "paorphct"),
        (r"ohctcompl\w+", "ohctcompl"), (r"ohcirct\w+", "ohcirct")))


def undivided_court(court_id: str) -> str:
    """The court that *court_id* is one district of, or *court_id*."""
    return next((parent for pattern, parent in _DISTRICT_COURT_RES
                 if pattern.fullmatch(court_id or "")), court_id or "")


#: Courts with a new name: what a citation calls each, from what day it calls
#: it something else, and what.  Maryland's Court of Appeals and Court of
#: Special Appeals became its Supreme Court and Appellate Court; the first is
#: "Md." by either name.
RENAMED_COURTS = {
    "Md. Ct. Spec. App.": ("2022-12-14", "Md. App. Ct."),
}

#: Courts cited by an older name for what they decided before a day (table
#: T1, "previously").
FORMER_NAMES = {
    "Cal. Ct. App.": ("1966-11-08", "Cal. Dist. Ct. App."),
    "Ind. Ct. App.": ("1972-01-01", "Ind. App."),
    "C.C.P.A.": ("1929-03-02", "Ct. Cust. App."),
    "C.A.A.F.": ("1994-10-05", "C.M.A."),
}


def court_as_of(abbr: str, year: str, item: "dict | None" = None) -> str:
    """*abbr*, a court as a citation's parenthetical has it, by the name it
    went by when a case was decided: in *year*, on the day its record *item*
    says, if that is in the same year."""
    day, renamed = RENAMED_COURTS.get(abbr, ("", ""))
    item, year = item or {}, str(year or "")
    filed = str(item.get("dateFiled") or item.get("date_filed") or "")
    decided = filed if filed[:4] == year else year
    if day:
        return renamed if decided >= day else abbr
    until, former = FORMER_NAMES.get(abbr, ("", ""))
    # (A year alone is the new name's own only once the old one is over.)
    return former if decided and decided < until[:len(decided)] else abbr


def courts_of_same_state(court_id: str) -> "list[str]":
    """The appellate courts of the state *court_id* is a court of, the
    highest first; [] for a federal court."""
    state = state_of_court(undivided_court(court_id))
    return next(([court[0] for court in courts]
                 for name, courts in STATE_COURTS if name.lower() == state),
                [])


#: Court ids by their Bluebook abbreviations: of any that share one, a court
#: that sits today ("N.J." is the Supreme Court before it is the Court of
#: Errors and Appeals), or else the first.
_ID_BY_BLUEBOOK: dict[str, str] = {
    abbr.replace(" ", "").lower(): cid
    for _state, courts in STATE_COURTS for cid, abbr, _name in courts}
for _cid, _abbr in COURT_BLUEBOOK.items():
    _ID_BY_BLUEBOOK.setdefault(_abbr.replace(" ", "").lower(), _cid)


def court_id_named(court: str) -> str:
    """The CourtListener id of *court*, given as one ("calctapp"), as the
    Caselaw Access Project's slug ("cal-ct-app") or as the Bluebook
    abbreviates it ("Cal. Ct. App."); else *court* as it is, lowercased."""
    court = (court or "").strip().lower()
    if court in COURT_BLUEBOOK or undivided_court(court) != court:
        return court
    bare = _norm_court_id(court)
    return (_ID_BY_BLUEBOOK.get(court.replace(" ", ""))
            or (bare if bare in COURT_BLUEBOOK else court))
