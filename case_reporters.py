"""Which abbreviations name a reporter of court decisions.

A citation's shape does not say what it cites.  "50 F. T. C. 555" is a trade
commission's order, "50 Am. Jur. 802" an encyclopedia, "1890 Ga. Laws 134" a
statute, "1771 U.N.T.S. 107" a treaty and "96 Civ. 9742" a docket number, all
written just as "50 F.2d 555" is.  Naming what is *not* a case never ends —
an opinion may cite any journal, agency or session law there is — so a link is
made only for a reporter known to print court decisions.

A reporter goes by its key: its letters and digits alone, in lowercase ("N.
C. App." and "N.C.App." are "ncapp").  Known are

* those static.case.law scanned (``case_law_reporters.YEARS``),
* a state's courts' under any of the usual names for state and court
  (:data:`STATE_REPORTER_KEY_RE`), and
* the rest of the courts' reporters, by name (:data:`OTHER_REPORTERS`).

:mod:`citations` adds the reporters it knows more about.  An agency's
decisions are left out though some call the agency a court, and so are the
English and Commonwealth reports: Google Scholar, CourtListener and
static.case.law hold neither.  (An English case the English Reports reprint is
found by :mod:`eng_rep`, whatever this module says.)

The module is pure: no network, no GUI.
"""

from __future__ import annotations

import re

import case_law_reporters

#: The states and territories as reporters abbreviate them, now and formerly.
_STATES = (
    "ala|alabama|alaska|ariz|arizona|ark|arkansas|cal|calif|california|colo"
    "|colorado|conn|connecticut|dak|dakota|dc|del|delaware|fla|florida|ga"
    "|georgia|guam|haw|hawaii|ida|idaho|ill|illinois|ind|indiana|ia|iowa|kan"
    "|kans|kansas|kas|ky|kentucky|la|louisiana|md|maryland|mass"
    "|massachusetts|me|maine|mich|michigan|minn|minnesota|miss|mississippi"
    "|mo|missouri|mont|montana|mt|nc|ncar|northcarolina|nd|ndak|northdakota"
    "|neb|nebraska|nev|nevada|nh|newhampshire|nj|newjersey|nm|nmex|newmexico"
    "|ny|newyork|ohio|okl|okla|oklahoma|or|ore|oreg|oregon|pa|penn|penna"
    "|pennsylvania|pr|ri|rhodeisland|sc|scar|southcarolina|sd|sdak"
    "|southdakota|tenn|tennessee|tex|texas|utah|va|virginia|vi|vt|vermont|wn"
    "|wash|washington|wva|westva|westvirginia|wis|wisc|wisconsin|wyo|wyoming"
)
#: The courts below or beside a state's highest whose reports take its name.
_COURTS = (
    "app|apps|appct|appdiv|appdec|appcas|ctapp|ctofapp|civapp|crimapp|crapp"
    "|ctcrimapp|crim|cr|super|superct|superior|superiorct|supct|sup|supr|supp"
    "|appsupp|eq|ch|chan|commw|commwct|comm|cmwlth|cir|circt|cirdec|ctcl"
    "|misc|tax|cas|dist|distct|distco|unrep|unrepcas|slipop"
)
#: A state's reporter by its key: "ncapp", "texcrim", "calapp4thsupp".  Only
#: the states that numbered a new series of their reports have one: "O.R.3d"
#: is Ontario's, not a third series of Oregon's.
STATE_REPORTER_KEY_RE = re.compile(
    r"(?:" + _STATES + r")(?:" + _COURTS + r")?"
    r"|(?:cal|calif|ill|ny|utah|wash|wn|wis)(?:2d|3d|4th|5th|6th)"
    r"|(?:cal|calif|ill|kan|ohio|wash|wn)app(?:2d|3d|4th|5th|6th)(?:supp)?"
    r"|ny(?:appdiv|misc)(?:2d|3d)|flasupp2d|ohiomisc2d")

#: The other reporters of American court decisions, as they are written.
OTHER_REPORTERS = (
    # The national and federal series, by spellings old and mistaken.
    "U.S.", "U.S. App.", "U.S. Appx.", "U.S. App. D.C.", "D.C. App.",
    "S. Ct.", "Sup. Ct.", "Sup. Ct. Rep.", "Sup. Ct. R.", "L. Ed.", "Law Ed.",
    "L. Ed. 2d", "L.E.2d", "L. Ed. 3d", "F. Sup.", "F. Sup. 2d", "Fed. Supp.",
    "Fed. Supp. 2d", "Fed. App.", "Fed. App'x", "Fed. Cas.", "Fed. Cas. No.",
    "F. Cas. No.", "Fed. Cl.", "Ct. Cl.", "Ct. Cls.", "C. Cls.", "C. Cl.",
    "Cl. Ct.", "Cust. Ct.", "C.C.P.A.", "Ct. Cust. App.", "Ct. Cust. Appls.", "C.I.T.",
    "Ct. Int'l Trade", "I.T.R.D.", "C.C.A.", "U.S. C.C.A.", "Vet. App.",
    "M.J.", "C.M.R.", "C.M.A.", "U.S.C.M.A.", "T.C.", "T.C.M.", "B.T.A.",
    "Emer. Ct. App.", "Temp. Emer. Ct. App.", "F.R.D.", "B.R.", "Bankr.",
    "U.S.L.W.", "L.W.", "Law. Adv. Op.", "U.S. Law Week", "Cond. Rep.", "Peters' Condens.",
    "Peters' Cond.", "Peters' Con.", "Peters' Condensed",
    # The regional reporters, and their longer names.
    "A.", "A.2d", "A.3d", "F.", "F.2d", "F.3d", "F.4th", "P.", "P.2d", "P.3d",
    "N.E.", "N.E.2d", "N.E.3d", "N.W.", "N.W.2d", "S.E.", "S.E.2d", "S.W.",
    "S.W.2d", "S.W.3d", "So.", "So. 2d", "So. 3d",
    "Atl.", "Atl. 2d", "Atl. 3d", "Atl. Rep.", "Pac.", "Pac. 2d", "Pac. 3d",
    "Pac. Rep.", "N.W.3d", "N. East.", "N. West.", "South. Rep.",
    "S. East.", "S. West.", "N.Y. Supp.", "N.Y. Supp. 2d", "N.Y.S.",
    "Cal. Rptr.", "Cal. Rptr. 2d", "Cal. Rptr. 3d", "Ill. Dec.",
    # The annotated and selective reports of the courts' cases.
    "L.R.A.", "L.R.A. (N.S.)", "L.R.A.N.S.", "Am. Dec.", "Am. Rep.",
    "Am. St.", "Am. St. Rep.", "Am. State Rep.", "Ann. Cas.",
    "Am. Ann. Cas.", "A. & E. Ann. Cas.", "Am. & Eng. Ann. Cas.",
    "Am. & Eng. R. Cas.", "Am. Crim. Rep.", "Am. Cr. Rep.", "Neg. & Comp. Cas.",
    # The courts' decisions on one subject.
    "A.M.C.", "Am. Mar. Cas.", "U.S.P.Q.", "U.S. Pat. Q.", "U.S.P.Q.2d", "Media L. Rep.",
    "Media L. Rptr.", "Am. B.R.", "Am. Bankr. R.", "Bankr. Ct. Dec.", "Bankr. Crt. Dec.",
    "B.C.D.", "C.B.C.", "C.B.C.2d", "C.B.C.3d", "Collier Bankr. Cas.",
    "Collier Bankr. Cas. 2d", "Nat'l Bankr. Reg.", "N.B.R.",
    "Fair Empl. Prac. Cas.", "F.E.P. Cas.", "F.E.P.", "Empl. Prac. Dec.",
    "Lab. Cas.", "Lab. L. Rep.", "Trade Cas.", "Env't Rep. Cas.", "E.R.C.",
    "Envtl. L. Rep.", "Env. L. Rep.", "O.S.H. Cas.", "Wage & Hour Cas.",
    "Soc. Sec. Rep. Serv.", "Educ. L. Rep.", "Pub. Util. Rep.", "Mag. Cas.",
    "Fed. R. Serv.", "Fed. R. Serv. 2d", "Fed. R. Serv. 3d",
    "Fed. R. Evid. Serv.", "U.C.C. Rep. Serv.", "U.C.C. Rep. Serv. 2d",
    "A.F.T.R.", "A.F.T.R.2d", "Tax Cas.", "U.S. Tax Cas.", "Ins. Cas.",
    "Auto. Cas.", "Auto. Cas. 2d", "Copy. Dec.", "Race Rel.", "Race Rel. L. Rep.",
    "I.E.R. Cas.", "Am. Disabilities Cas.", "A.D. Cas.", "R.I.C.O. Bus. Disp.",
    "Av. Cas.", "Indian L. Rep.", "Am. Tribal Law", "L.R.R.M.",
    "Bankr. L. Rep.", "Fed. Sec. L. Rep.", "Prod. Liab. Rep.",
    # New York's and the states' own, by the spellings the state rule has not.
    "A.D.", "App. Div.", "App. Div. 2d", "App. Div. 3d", "Hun", "Misc.",
    "Misc. 2d", "Misc. 3d", "Abb. Pr.", "Abb. Pr. (N.S.)", "Abb. N. Cas.",
    "Abb. N.C.", "Abb. Ct. App.", "Abb. App. Dec.", "How. Pr.", "How. Prac.", "How. Pract.",
    "Barb.", "Barb. S.C.", "Barb. S.C.R.", "Barb. Ch.", "Bosw.", "Duer",
    "Sandf.", "Sandf. Ch.", "Sandford's S.C.", "Hall", "Hilt.", "Daly", "E.D. Smith", "Lans.",
    "Keyes", "Trans. App.", "T. & C.", "Thomp. & C.", "N.Y. Civ. Proc.",
    "N.Y. Crim. R.", "N.Y. St. Rep.", "N.Y. Leg. Obs.", "N.Y. Super. Ct.",
    "City Hall Rec.", "City H. Rec.", "Park. Crim. Rep.", "Park. Cr. Cas.",
    "Parker Cr. Cas.", "Parker Cr. R.", "Parker's Criminal Reports",
    "Parker C.C.", "Wheeler Cr. Cas.", "Wheel. Cr. Cas.", "Edm. Sel. Cas.",
    "Johns.", "Johnson", "John.", "Johns. Cas.", "Johns. Ch.", "Johns. Cha.",
    "Cai.", "Caines", "Cai. Cas.", "Caines' Cas.", "Cai. R.", "Cole. Cas.",
    "Cow.", "Cowen", "Wend.", "Wendell", "Hill", "Denio", "Den.", "Lalor",
    "Paige", "Paige Ch.", "Edw. Ch.", "Hopk. Ch.", "Hoff. Ch.", "Clarke Ch.",
    "Ohio St.", "Ohio St. 2d", "Ohio St. 3d", "O.S.", "O.S.2d", "O.S.3d",
    "O.O.", "O.O.2d", "O.O.3d", "Ohio Op.", "Ohio Op. 2d", "Ohio Op. 3d",
    "Ohio Ops.", "Ohio Ops. 2d", "Ohio Dec.", "Ohio Dec. Reprint",
    "Ohio C.C.", "Ohio C.C.R.", "Ohio C.C. (N.S.)", "Ohio C.D.", "Ohio Cir.",
    "Ohio N.P.", "Ohio N.P. (N.S.)", "Ohio L. Abs.", "Ohio Law Abs.",
    "Ohio Law Rep.", "Ohio B.", "Ohio B.R.", "Ohio Prob.", "Handy", "Disney", "Wkly. L. Bull.",
    "W.L. Bull.", "Weekly L. Bull.", "Cinc. Law Bull.", "Am. L. Rec.",
    "Pa. D. & C.", "Pa. D. & C.2d", "Pa. D. & C.3d", "Pa. D. & C.4th",
    "Pa. D. & C.5th", "Pa. Dist. & Co.", "Pa. Dist. & Co. 2d", "D. & C.",
    "D. & C.2d", "D. & C.3d", "Pa. St.", "Penn. St.", "Pa. State",
    "Penn. State", "Pa. Co. Ct.", "Pa. C.C.", "Phila.", "Pittsb.",
    "Pitts. Rep.", "Pears.", "Wkly. Notes Cas.", "W.N.C.", "Luz. Leg. Reg.",
    "Luz. Leg. Reg. R.", "Lanc. L. Rev.", "Binn.", "Binney", "S. & R.",
    "Serg. & R.", "Serg. & Rawle", "Rawle", "Whart.", "Wharton", "Watts",
    "Watts & S.", "Watts & Serg.", "W. & S.", "Pen. & W.", "P. & W.",
    "Penr. & W.", "Yeates", "Add.", "Addison", "Ashm.", "Browne", "Grant",
    "Brewst.", "Miles", "Parsons", "Walk.",
    "Mass. App. Ct.", "Mass. App. Dec.", "Mass. App. Div.", "Mass. L. Rptr.",
    "Mass. St.", "Tyng", "Thach. Cr. Cas.", "Quincy", "Cush.", "Gray",
    "N.J.L.", "N.J. Law", "N.J.L. Law", "Vroom", "Spencer", "Zab.",
    "Zabriskie", "Halst.", "Halsted", "Halst. Ch.", "Pen.", "Penn.",
    "Pennington", "Coxe", "South.", "Southard", "Green", "Green Ch.",
    "Harr. N.J.", "Saxt.", "Stockt.", "Beas.", "McCart.", "C.E. Green",
    "Stew. Eq.", "Dutch.",
    "Har. & McH.", "Har. & McHen.", "H. & McH.", "Harr. & McH.",
    "Harris & McHenry", "Har. & J.", "Harr. & J.", "H. & J.", "Harris & J.",
    "Har. & G.", "Harr. & G.", "H. & G.", "Harris & G.", "Harris & Gill",
    "Gill & J.", "G. & J.", "Gill & Johns.", "Gill", "Bland", "Bland Ch.",
    "Md. Ch.", "Del. Ch.", "Del. Cas.", "Harr. Del.", "Boyce", "Houst.",
    "S.C.L.", "S. Carolina", "So. Car.", "S.C. Eq.", "S.C. Law", "Bay", "Brev.", "Tread.",
    "Treadway's Const.", "Const. Rep.", "Mill", "Mill Const.", "Nott & M.",
    "Nott & McC.", "McCord", "M'Cord", "McCord Eq.", "Harp.", "Harper",
    "Harp. Eq.", "Bail.", "Bailey", "Bailey Eq.", "Hill Eq.", "Rich.",
    "Rich. L.", "Rich. Law", "Rich. Eq.", "Speers", "Spears", "Strob.",
    "Strob. L.", "Strob. Eq.", "Chev.", "Cheves", "Rice", "McMul.",
    "McMull.", "Desaus.", "DeSaus. Eq.", "Des.",
    "N.C.L. Rep.", "N. Carolina", "No. Car.", "Nor. Car.", "Hayw. N.C.", "Mart. N.C.", "Dev.", "Dev. L.", "Dev. Eq.",
    "Dev. N.C.", "Dev. & B.", "Dev. & Bat.", "Dev. & B. Eq.", "Hawks",
    "Murph.", "Murphey", "Ired. L.", "Busb.", "Busbee", "Jones Eq.",
    "Jones L.", "Phil.", "Phil. L.", "Phil. Eq.", "Win.", "Cam. & N.",
    "Taylor", "Conf. Rep.",
    "Va. App.", "Va. Dec.", "Va. Col. Dec.", "Virg. Cas.", "Va. Cas.",
    "Gratt.", "Grat.", "Leigh", "Munf.", "Hen. & M.", "Hen. & Munf.",
    "Henn. & Munf.", "Rand.", "Ran.", "Call", "Jeff.", "Patt. & H.", "Rob.",
    "T.U.P. Charlt.", "R.M. Charlt.", "Dud. Ga.", "Dudley Rep.", "Dudl.",
    "Kelly", "Cobb", "Ga. Dec.",
    "Port.", "Porter", "Stew.", "Stew. & P.", "Minor", "Ala. Sel. Cas.",
    "S. & M.", "Sm. & M.", "Smedes & M.", "Sm. & Marsh.", "Smedes & Marsh.",
    "S. & Marsh.", "S. & M. Ch.", "Freem. Ch.", "Walker", "How. Miss.",
    "Cushm.",
    "La. Ann.", "Louis. An.", "Rob. La.", "Mart. La.", "Mart. (N.S.)", "Mart.", "Martin",
    "McGl.", "Orleans App.", "Pelt.",
    "Yer.", "Yerg.", "Yerger", "Humph.", "Humphr.", "Hum.", "Sneed", "Head",
    "Cold.", "Coldw.", "Heisk.", "Baxt.", "Lea", "Pickle", "Swan", "Meigs",
    "Tenn. Ch.", "Shan. Cas.", "Mart. & Yer.", "Peck", "Cooke", "Overt.",
    "Bibb", "Litt.", "Litt. Sel. Cas.", "A.K. Marsh.", "J.J. Marsh.",
    "Marsh.", "Marsh. Kentucky", "Marshall's Kentucky", "T.B. Mon.", "B. Mon.", "B. Monr.", "Monr.", "Dana", "Metc.",
    "Met.", "Duv.", "Bush", "Hard.", "Ky. L. Rep.", "Ky. L. Rptr.",
    "Ky. Law Rep.", "Ky. L.R.", "Ky. Op.",
    "Blackf.", "Blackford", "Smith Ind.", "Ind. T.", "Ind. Terr.",
    "Indian Terr.", "Wils. Ind.", "Scam.", "Scamm.", "Gilm.", "Breese",
    "Ill. Ct. Cl.", "Doug.", "Dougl.", "Douglass", "Doug. Mich.", "Walk. Ch.",
    "Harr. Ch.", "Mich. N.P.", "Burnett", "Pin.", "Pinn.", "Chand.",
    "Greene", "G. Greene", "Morris", "Clarke", "Bradf.", "Gil.", "McCahon",
    "Dall. Tex.", "Posey", "Tex. Unrep. Cas.", "White & W.", "Willson",
    "Tex. L. Rep.", "Tex. St.",
    "Greenl.", "Greenleaf", "Shepley", "Fairf.", "Fairfield", "Root", "Day",
    "Kirby", "Aik.", "Aikens", "Tyl.", "Tyler", "D. Chip.", "N. Chip.",
    "Brayt.", "Smith N.H.", "Foster", "Post. & H.",
    "C.2d", "C.3d", "C.4th", "C.A.2d", "C.A.3d", "Cal. Unrep.",
    "Cal. Unrep. Cas.", "Labatt", "Coffey", "Myr. Prob.",
    "Fla. L. Weekly", "Tex. Sup. Ct. J.", "Conn. L. Rptr.",
    "N.Y. Slip Op.", "P.R. Offic. Trans.", "Nev. Adv. Op.", "WI App.", "UT App.", "IL App.", "Wash. Terr.", "Wash. St.", "Mor. St. Cas.",
    "Okla. Crim.", "Okl. Cr.", "D.P.R.", "P.R.R.", "P.R. Dec.", "P.R. Fed.",
    "Haw. Fed.", "D. Haw.", "Navajo Rptr.", "N. Mar. I.", "Am. Samoa",
    "App. D.C.", "MacArth.", "MacA.", "Mackey", "Tuck. & Cl.", "Hay. & Haz.",
    "D.C.2d", "Daily Wash. L. Rptr.", "Balt. C. Rep.",
    # The lower federal courts' reporters, before the Federal Reporter.
    "Cranch C.C.", "Cr. C.C.", "Wash. C.C.", "W.C.C.", "Wall. C.C.",
    "Wall. Jr.", "Pet. C.C.", "Peters C.C.", "Pet. Adm.", "Bald.", "Baldw.",
    "Baldwin", "Baldw. C.C.", "Gall.", "Gallis.", "Mason", "Mas.", "Sumn.",
    "Story", "Woodb. & M.", "W. & M.", "Woodb. & Min.", "Curt.", "Curt. C.C.",
    "Cliff.", "Holmes", "Low.", "Sprague", "Spr.", "Ware", "Paine", "Blatchf.",
    "Blatch.", "Blatchf. & H.", "Blatchf. Prize", "Bl. Pr. Cas.", "Ben.",
    "Olc.", "Betts", "Abb.", "Abb. U.S.", "Abb. Adm.", "Van Ness", "Bee",
    "Crabbe", "Gilp.", "Fish.", "Fish. Pat. Cas.", "Fish. Pat. R.", "Ban. & A.",
    "Bond", "Flip.", "McLean", "McL.", "Biss.", "Newb.", "Newb. Adm.",
    "Brown Adm.", "Dill.", "McCrary", "McCr.", "Hempst.", "Woolw.", "Wool.", "Wool. C.C.",
    "Deady", "Sawy.", "Woods", "Hughes", "Hugh.", "Brock.", "Brock. & M.",
    "Chase", "Marsh. C.C.", "Taney", "Hoff. Land Cas.", "McAll.", "Dall. C.C.",
    "N.Y. Leg. Obs.", "Am. L.T. Rep.",
    # The early Supreme Court reporters' other abbreviations ("Cr." is
    # read by its volume too: see citations._docket_number).
    "Dal.", "Dall.", "Dallas", "Cr.", "Cranch", "Wh.", "Wheat.", "Wheaton",
    "Pet.", "Peters", "How.", "Howard", "Black", "H. Black", "Wall.",
    "Wallace", "Otto",
)


def key(reporter: str) -> str:
    """The reporter's letters and digits, in lowercase."""
    return re.sub(r"[^a-z0-9]+", "", (reporter or "").lower())


#: "Cranch's Rep." and "Peters' Reports" are Cranch and Peters.
_POSSESSIVE_RE = re.compile(r"(?<=[A-Za-z])['’]s?(?=\s|$)")
_REPORTS_RE = re.compile(r"\s+(?:R|Rs|Rep|Reps|Rept|Repts|Reports)\.?$")

#: The reporters known by name, as keys.
REPORTER_KEYS = frozenset(
    [key(name) for name in OTHER_REPORTERS]
    + [key(_POSSESSIVE_RE.sub("", name)) for name in OTHER_REPORTERS]
    + [key(slug) for slug in case_law_reporters.YEARS])


def _without_reports(reporter: str) -> str:
    """*reporter* without a "Rep." or "R." after it.  A bare "R." after
    initials is the last of them — "W. L. R.", "S. C. R." — and after an
    edition it is a court rule: "134 Ill. 2d R. 412"."""
    m = _REPORTS_RE.search(reporter)
    if m is None:
        return reporter
    base = reporter[:m.start()]
    if m.group(0).strip() in ("R", "R.") and re.fullmatch(
            r"(?:[A-Z]\.\s?)+|.*\d(?:d|th)\.?", base.strip()):
        return reporter
    return base


def reporter_keys(reporter: str) -> list[str]:
    """The keys *reporter* may be known by: as written, and without the
    possessive or the "Rep." the old reports write — "Cranch's Rep." is
    "cranch"."""
    plain = _POSSESSIVE_RE.sub("", reporter or "").strip()
    out: list[str] = []
    for form in (reporter, plain, _without_reports(plain)):
        if key(form) and key(form) not in out:
            out.append(key(form))
    return out


def is_case_reporter(reporter: str, also: "frozenset[str]" = frozenset()
                     ) -> bool:
    """Whether *reporter* is known as a reporter of court decisions, here or
    among the keys *also*."""
    return any(k in REPORTER_KEYS or k in also
               or STATE_REPORTER_KEY_RE.fullmatch(k)
               for k in reporter_keys(reporter))
