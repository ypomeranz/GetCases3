"""Bluebook-style case-name abbreviation.

Implements rule 10.2.2 (case names in citations): abbreviate any word
listed in table T6 and any geographic unit in table T10, except a
geographic unit that is the entire name of a party ("United States v.
Nixon" but "U.S. Dep't of Just.").  The Indigo Book (version 2) states the
same rule as R11.3, with tables T11/T12.

The word list below is transcribed from table T6 (21st ed.) and checked
against the Indigo Book's T11.

Abbreviating is idempotent: already-abbreviated tokens ("Ass'n", "Inc.")
contain a period or apostrophe and never match a table key, so a name can
safely pass through twice.
"""

from __future__ import annotations

import contextvars
import gzip
import os
import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Table T6 — case-name words (singular forms; plurals are derived below by
# the T6 plural rule: add "s" to the abbreviation, e.g. Cos., Ass'ns).
# Entries whose plural the table spells out differently are listed
# explicitly and suppress the derived form.
#
# Since the 21st edition T6 takes in the periodical-title words too (the old
# T13.2: Journal, Review, Annual, Reporter, Trust…), and they abbreviate a
# party's name as they do a journal's: Clark Cnty. Sch. Dist. v. Las Vegas
# Rev.-J., 429 P.3d 313 (Nev. 2018); Milkovich v. Lorain J. Co., 497 U.S. 1
# (1990).  "University" alone keeps its case-name form, "Univ." — "U." is
# for journal titles only.  "Law" is "L." but where it opens the name: "S.
# Poverty L. Ctr.", "Law Offs. of Doe" (see _abbreviate_party).
# ---------------------------------------------------------------------------

_T6_SINGULAR: dict[str, str] = {
    "academic": "Acad.", "academy": "Acad.",
    "account": "Acct.", "accountancy": "Acct.", "accountant": "Acct.",
    "accounting": "Acct.",
    "administration": "Admin.", "administrative": "Admin.",
    "administrator": "Adm'r", "administratrix": "Adm'x",
    "admiralty": "Adm.",
    "advertising": "Advert.",
    "advocacy": "Advoc.", "advocate": "Advoc.",
    "affair": "Aff.",
    "africa": "Afr.", "african": "Afr.",
    "agricultural": "Agric.", "agriculture": "Agric.",
    "alliance": "All.",
    "alternative": "Alt.",
    "amendment": "Amend.",
    "america": "Am.", "american": "Am.",
    "ancestry": "Anc.",
    "and": "&",
    "annual": "Ann.",
    "appellate": "App.",
    "arbitration": "Arb.", "arbitrator": "Arb.",
    "assembly": "Assemb.", "assemblyman": "Assemb.",
    "assemblymember": "Assemb.", "assemblywoman": "Assemb.",
    "associate": "Assoc.",
    "association": "Ass'n",
    "atlantic": "Atl.",
    "attorney": "Att'y",
    "australia": "Austl.", "australian": "Austl.",
    "authority": "Auth.",
    "automobile": "Auto.", "automotive": "Auto.",
    "avenue": "Ave.",
    "bankruptcy": "Bankr.",
    "behavior": "Behav.", "behavioral": "Behav.",
    "bioscience": "Biosci.",
    "biotechnology": "Biotech.",
    "board": "Bd.",
    "boulevard": "Blvd.",
    "british": "Brit.",
    "broadcast": "Broad.", "broadcaster": "Broad.", "broadcasting": "Broad.",
    "brotherhood": "Bhd.",
    "building": "Bldg.",
    "bulletin": "Bull.",
    "business": "Bus.",
    "canadian": "Can.",
    "capital": "Cap.",
    "casualty": "Cas.",
    "catholic": "Cath.",
    "center": "Ctr.", "centre": "Ctr.",
    "central": "Cent.",
    "chancery": "Ch.",
    "chemical": "Chem.",
    "children": "Child.",
    "chronicle": "Chron.",
    "circuit": "Cir.",
    "civil": "Civ.",
    "coalition": "Coal.",
    "college": "Coll.",
    "commentary": "Comment.",
    "commerce": "Com.", "commercial": "Com.",
    "commission": "Comm'n",
    "commissioner": "Comm'r",
    "committee": "Comm.",
    "communication": "Commc'n",
    "community": "Cmty.",
    "company": "Co.",
    "comparative": "Compar.",
    "compensation": "Comp.",
    "computational": "Comput.",
    "computer": "Comput.",
    "computing": "Comput.",
    "condominium": "Condo.",
    "conference": "Conf.",
    "congress": "Cong.", "congressional": "Cong.",
    "consolidated": "Consol.",
    "constitution": "Const.", "constitutional": "Const.",
    "construction": "Constr.",
    "contemporary": "Contemp.",
    "continental": "Cont'l",
    "contract": "Cont.",
    "conveyance": "Conv.", "conveyancer": "Conv.",
    "cooperation": "Coop.", "cooperative": "Coop.",
    "corporate": "Corp.", "corporation": "Corp.",
    "correction": "Corr.", "correctional": "Corr.",
    "cosmetic": "Cosm.",
    "counsel": "Couns.", "counselor": "Couns.",
    "counseling": "Couns.",
    "county": "Cnty.",
    "court": "Ct.",
    "criminal": "Crim.",
    "defender": "Def.", "defense": "Def.",
    "defensive": "Def.",
    "delinquency": "Delinq.", "delinquent": "Delinq.",
    "department": "Dep't",
    "detention": "Det.",
    "developer": "Dev.", "development": "Dev.",
    "digest": "Dig.",
    "digital": "Digit.",
    "director": "Dir.",
    "discount": "Disc.",
    "diplomacy": "Dipl.",
    "dispute": "Disp.",
    "distributing": "Distrib.", "distribution": "Distrib.",
    "distributor": "Distrib.",
    "district": "Dist.",
    "division": "Div.",
    "doctor": "Dr.",
    "east": "E.", "eastern": "E.",
    "economic": "Econ.", "economical": "Econ.", "economics": "Econ.",
    "economy": "Econ.",
    "editor": "Ed.", "editorial": "Ed.",
    "education": "Educ.", "educational": "Educ.",
    "educator": "Educ.",
    "electric": "Elec.", "electrical": "Elec.", "electricity": "Elec.",
    "electronic": "Elec.",
    "employee": "Emp.", "employer": "Emp.", "employment": "Emp.",
    "enforcement": "Enf't",
    "engineer": "Eng'r",
    "engineering": "Eng'g",
    "english": "Eng.",
    "enterprise": "Enter.",
    "entertainment": "Ent.",
    "environment": "Env't", "environmental": "Env't",
    "equality": "Equal.",
    "equipment": "Equip.",
    "estate": "Est.",
    "europe": "Eur.", "european": "Eur.",
    "examiner": "Exam'r",
    "exchange": "Exch.",
    "executive": "Exec.",
    "executor": "Ex'r", "executrix": "Ex'x",
    "exploration": "Expl.", "exploratory": "Expl.",
    "export": "Exp.", "exportation": "Exp.", "exporter": "Exp.",
    "faculty": "Fac.",
    "family": "Fam.",
    "federal": "Fed.",
    "federation": "Fed'n",
    "fidelity": "Fid.",
    "finance": "Fin.", "financial": "Fin.", "financing": "Fin.",
    "fortnightly": "Fort.",
    "forum": "F.",
    "foundation": "Found.",
    "general": "Gen.",
    "global": "Glob.",
    "government": "Gov't",
    "group": "Grp.",
    "guarantor": "Guar.", "guaranty": "Guar.",
    "hispanic": "Hisp.",
    "historical": "Hist.", "history": "Hist.",
    "hospital": "Hosp.", "hospitality": "Hosp.",
    "housing": "Hous.",
    "human": "Hum.",
    "humanities": "Human.", "humanity": "Human.",
    "immigration": "Immigr.",
    "import": "Imp.", "importation": "Imp.", "importer": "Imp.",
    "incorporated": "Inc.",
    "indemnity": "Indem.",
    "independence": "Indep.", "independent": "Indep.",
    "industrial": "Indus.", "industry": "Indus.",
    "inequality": "Ineq.",
    "information": "Info.",
    "injury": "Inj.",
    "institute": "Inst.", "institution": "Inst.",
    "insurance": "Ins.",
    "intellectual": "Intell.",
    "intelligence": "Intel.",
    "interdisciplinary": "Interdisc.",
    "interest": "Int.",
    "international": "Int'l",
    "investment": "Inv.", "investor": "Inv.",
    "journal": "J.",
    "judicial": "Jud.",
    "juridical": "Jurid.",
    "juridical": "Jurid.",
    "jurisprudence": "Juris.",
    "justice": "Just.",
    "juvenile": "Juv.",
    "labor": "Lab.",
    "laboratory": "Lab'y",
    "law": "L.",
    "lawyer": "Law.",
    "librarian": "Libr.", "library": "Libr.",
    "legislation": "Legis.", "legislative": "Legis.",
    "legislature": "Leg.",
    "liability": "Liab.",
    "limited": "Ltd.",
    "litigation": "Litig.",
    "local": "Loc.",
    "machine": "Mach.", "machinery": "Mach.",
    "magazine": "Mag.", "magistrate": "Mag.",
    "maintenance": "Maint.",
    "management": "Mgmt.",
    "manufacturer": "Mfr.",
    "manufacturing": "Mfg.",
    "maritime": "Mar.",
    "market": "Mkt.",
    "marketing": "Mktg.",
    "matrimonial": "Matrim.",
    "mechanic": "Mech.",
    "mechanical": "Mech.",
    "medical": "Med.", "medicinal": "Med.", "medicine": "Med.",
    "memorial": "Mem'l",
    "merchandise": "Merch.", "merchandising": "Merch.", "merchant": "Merch.",
    "metropolitan": "Metro.",
    "military": "Mil.",
    "mineral": "Min.",
    "miscellaneous": "Misc.",
    "modern": "Mod.",
    "mortgage": "Mortg.",
    "municipal": "Mun.", "municipality": "Mun.",
    "mutual": "Mut.",
    "national": "Nat'l",
    "nationality": "Nat'y",
    "natural": "Nat.",
    "negligence": "Negl.",
    "negotiation": "Negot.", "negotiator": "Negot.",
    "newsletter": "Newsl.",
    "north": "N.", "northern": "N.",
    "northeast": "Ne.", "northeastern": "Ne.",
    "northwest": "Nw.", "northwestern": "Nw.",
    "number": "No.",
    "office": "Off.", "official": "Off.",
    "opinion": "Op.",
    "order": "Ord.",
    "organization": "Org.", "organizing": "Org.",
    "pacific": "Pac.",
    "parish": "Par.",
    "partnership": "P'ship",
    "patent": "Pat.",
    "person": "Pers.",
    "personal": "Pers.", "personnel": "Pers.",
    "perspective": "Persp.",
    "pharmaceutical": "Pharm.", "pharmaceutics": "Pharm.",
    "philosophical": "Phil.", "philosophy": "Phil.",
    "planning": "Plan.",
    "political": "Pol.", "politics": "Pol.",
    "policy": "Pol'y",
    "practical": "Prac.", "practice": "Prac.", "practitioner": "Prac.",
    "preservation": "Pres.", "preserve": "Pres.",
    "privacy": "Priv.", "private": "Priv.",
    "probate": "Prob.", "probation": "Prob.",
    "problems": "Probs.",
    "procedure": "Proc.", "proceedings": "Proc.",
    "product": "Prod.", "production": "Prod.",
    "professional": "Pro.",
    "property": "Prop.",
    "protection": "Prot.",
    "psychological": "Psych.", "psychologist": "Psych.",
    "psychology": "Psych.",
    "public": "Pub.",
    "publication": "Publ'n",
    "publishing": "Publ'g",
    "quarterly": "Q.",
    "railroad": "R.R.", "railroads": "R.Rs.",
    "railway": "Ry.",
    "record": "Rec.",
    "referee": "Ref.",
    "refinement": "Refin.",
    "refining": "Refin.",
    "regional": "Reg'l",
    "register": "Reg.",
    "regulation": "Regul.", "regulator": "Regul.", "regulatory": "Regul.",
    "rehabilitation": "Rehab.", "rehabilitative": "Rehab.",
    "relation": "Rel.",
    "report": "Rep.", "reporter": "Rep.",
    "reproduction": "Reprod.", "reproductive": "Reprod.",
    "research": "Rsch.",
    "reservation": "Rsrv.", "reserve": "Rsrv.",
    "resolution": "Resol.",
    "resource": "Res.",
    "responsibility": "Resp.",
    "restaurant": "Rest.",
    "retirement": "Ret.",
    "review": "Rev.",
    "road": "Rd.",
    "savings": "Sav.",
    "school": "Sch.",
    "science": "Sci.", "scientific": "Sci.",
    "scottish": "Scot.",
    "secretary": "Sec'y",
    "security": "Sec.",
    "senator": "Sen.",
    "sentencing": "Sent'g",
    "service": "Serv.",
    "session": "Sess.",
    "shareholder": "S'holder", "stockholder": "S'holder",
    "social": "Soc.",
    "society": "Soc'y",
    "sociological": "Socio.", "sociology": "Socio.",
    "solicitor": "Solic.",
    "solution": "Sol.",
    "south": "S.", "southern": "S.",
    "southeast": "Se.", "southeastern": "Se.",
    "southwest": "Sw.", "southwestern": "Sw.",
    "special": "Spec.",
    "statistic": "Stat.",
    "statistical": "Stat.", "statistics": "Stat.",
    "steamship": "S.S.",
    "street": "St.",
    "studies": "Stud.",
    "subcommittee": "Subcomm.",
    "surety": "Sur.",
    "survey": "Surv.",
    "symposium": "Symp.",
    "system": "Sys.",
    "taxation": "Tax'n",
    "teacher": "Tchr.",
    "technical": "Tech.", "technique": "Tech.", "technological": "Tech.",
    "technology": "Tech.",
    "telecommunication": "Telecomm.",
    "telegraph": "Tel.", "telephone": "Tel.",
    "temporary": "Temp.",
    "township": "Twp.",
    "transcontinental": "Transcon.",
    "transnational": "Transnat'l",
    "transport": "Transp.", "transportation": "Transp.",
    "tribunal": "Trib.", "tribune": "Trib.",
    "trust": "Tr.", "trustee": "Tr.",
    "turnpike": "Tpk.",
    "uniform": "Unif.",
    "university": "Univ.",
    "urban": "Urb.",
    "utility": "Util.",
    "village": "Vill.",
    "week": "Wk.", "weekly": "Wkly.",
    "west": "W.", "western": "W.",
    "yearbook": "Y.B.",
}

# Plurals the table spells out itself (same abbreviation as the singular,
# or an irregular form) — these suppress the derived "add s" plural.
_T6_PLURAL: dict[str, str] = {
    "brothers": "Bros.",
    "businesses": "Bus.",
    "casualties": "Cas.",
    "children's": "Child.'s",   # the table's one possessive
    "corrections": "Corr.",
    "industries": "Indus.",
    "resources": "Res.",
    "journals": "J.",
    "persons": "Pers.",
    "rights": "Rts.",
    "securities": "Sec.",
    "steamships": "S.S.",
    "systems": "Sys.",
}

# T10 geographic units abbreviated inside a longer party name.  States whose
# names are never abbreviated (Alaska, Idaho, Iowa, Ohio, Utah) are absent.
_T10_WORDS: dict[str, str] = {
    "alabama": "Ala.", "arizona": "Ariz.", "arkansas": "Ark.",
    "california": "Cal.", "colorado": "Colo.", "connecticut": "Conn.",
    "delaware": "Del.", "florida": "Fla.", "georgia": "Ga.",
    "hawaii": "Haw.", "illinois": "Ill.", "indiana": "Ind.",
    "kansas": "Kan.", "kentucky": "Ky.", "louisiana": "La.",
    "maine": "Me.", "maryland": "Md.", "massachusetts": "Mass.",
    "michigan": "Mich.", "minnesota": "Minn.", "mississippi": "Miss.",
    "missouri": "Mo.", "montana": "Mont.", "nebraska": "Neb.",
    "nevada": "Nev.", "oklahoma": "Okla.", "oregon": "Or.",
    "pennsylvania": "Pa.", "tennessee": "Tenn.", "texas": "Tex.",
    "vermont": "Vt.", "virginia": "Va.", "washington": "Wash.",
    "wisconsin": "Wis.", "wyoming": "Wyo.",
}

# Multi-word units and T6 multi-word entries, matched before the word pass
# (longest first so "West Virginia" wins over "West" + "Virginia").
_PHRASES: list[tuple[str, str]] = [
    ("district of columbia", "D.C."),
    ("artificial intelligence", "A.I."),
    ("civil liberties", "C.L."),
    ("civil liberty", "C.L."),
    ("civil rights", "C.R."),
    ("new hampshire", "N.H."),
    ("new jersey", "N.J."),
    ("new mexico", "N.M."),
    ("new york city", "N.Y.C."),
    ("new york", "N.Y."),
    ("north carolina", "N.C."),
    ("north dakota", "N.D."),
    ("northern mariana islands", "N. Mar. I."),
    ("puerto rico", "P.R."),
    ("rhode island", "R.I."),
    ("south carolina", "S.C."),
    ("south dakota", "S.D."),
    ("supreme court", "Sup. Ct."),
    ("united states", "U.S."),
    ("virgin islands", "V.I."),
    ("west virginia", "W. Va."),
    ("year book", "Y.B."),
]

# T10's cities, abbreviated as the states are inside a longer party name —
# "Univ. of Chi.", "S.F. Arts & Athletics, Inc.", "Balt. & Ohio R.R." — and
# like them left whole when the city is the entire party ("Dallas v.
# Stanglin", "City of Chicago").  Kept apart from the states, whose tables
# they would muddle: Los Angeles's "L.A." reads the same as Louisiana's "La.".
_T10_CITY_WORDS: dict[str, str] = {
    "baltimore": "Balt.", "boston": "Bos.", "chicago": "Chi.",
    "dallas": "Dall.", "houston": "Hous.", "miami": "Mia.",
    "philadelphia": "Phila.", "phoenix": "Phx.",
}
_T10_CITY_PHRASES: list[tuple[str, str]] = [
    ("los angeles", "L.A."),
    ("san francisco", "S.F."),
]

# T10's countries (the Indigo Book's T12.3).  Most are also surnames, towns or
# parts of a firm's own name ("Poland v. Arkansas", "Panama City", "Air
# France", "Beth Israel"), so a country is read as one only where it closes a
# name after "of" or "de": "Bank of Can.", "Petroleos de Venez., S.A." — and
# not where it is the whole party, "Republic of Argentina" (see
# _countries_abbreviated).
_T10_COUNTRIES: dict[str, str] = {
    "argentina": "Arg.", "australia": "Austl.", "belgium": "Belg.",
    "bermuda": "Berm.", "bolivia": "Bol.", "brazil": "Braz.",
    "canada": "Can.", "colombia": "Colom.", "denmark": "Den.",
    "el salvador": "El Sal.", "england": "Eng.",
    "finland": "Fin.", "france": "Fr.", "germany": "Ger.",
    "great britain": "Gr. Brit.", "guatemala": "Guat.",
    "honduras": "Hond.", "hong kong": "H.K.", "hungary": "Hung.",
    "indonesia": "Indon.", "ireland": "Ir.", "israel": "Isr.",
    "italy": "It.", "jamaica": "Jam.", "lebanon": "Leb.",
    "mexico": "Mex.", "netherlands": "Neth.", "new zealand": "N.Z.",
    "nicaragua": "Nicar.", "norway": "Nor.", "pakistan": "Pak.",
    "panama": "Pan.", "paraguay": "Para.", "philippines": "Phil.",
    "poland": "Pol.", "portugal": "Port.", "romania": "Rom.",
    "russia": "Russ.", "scotland": "Scot.", "singapore": "Sing.",
    "sweden": "Swed.", "switzerland": "Switz.", "thailand": "Thai.",
    "turkey": "Turk.", "ukraine": "Ukr.", "united arab emirates": "U.A.E.",
    "united kingdom": "U.K.", "uruguay": "Uru.", "venezuela": "Venez.",
    "vietnam": "Viet.",
}

# Geographic units left untouched when they are the entire party name
# (rule 10.2.2 / Indigo R11.3): "United States v. Nixon", "Arizona v. Gant".
_GEO_PARTIES = (
    {"united states", "district of columbia", "puerto rico",
     "alaska", "idaho", "iowa", "ohio", "utah", "new york",
     "new hampshire", "new jersey", "new mexico", "north carolina",
     "north dakota", "rhode island", "south carolina", "south dakota",
     "west virginia", "washington",
     "american samoa", "northern mariana islands", "virgin islands"}
    | set(_T10_WORDS)
    | set(_T10_CITY_WORDS)
    | {p for p, _ in _T10_CITY_PHRASES}
)

# "State of X" / "Commonwealth of X" / "People of the State of X" are
# omitted from party names (rule 10.2.1(f)), leaving the protected
# geographic name: "State of Washington" -> "Washington".  The rule's one
# exception is the *deciding* court: a citation to a decision of that state's
# own courts keeps the bare designation instead — "People v. Zackowitz, 254
# N.Y. 192" for the New York Court of Appeals, but "New York v. Tanella, 374
# F.3d 141" for the Second Circuit.  Group 1 is the designation kept there.
_STATE_OF_RE = re.compile(
    r"^(?:the\s+)?(people|state|commonwealth)\s+of\s+"
    r"(?:the\s+(?:state|commonwealth|territory)\s+of\s+)?"
    # "Commonwealth of the Northern Mariana Islands".
    r"(?:the\s+)?",
    re.IGNORECASE,
)

# Relator construction "<party> ex rel. <relator>" (rule 10.2.1(b)): "on the
# relation of" and its synonyms are abbreviated "ex rel.".  The party named
# ahead of the phrase — a State, the United States, "People", … — is a named
# party to the suit, so rule 10.2.2 forbids abbreviating its geographic name:
# the cite reads "Indiana ex rel. Anderson", never "Ind. ex rel. Anderson".
# Matched case-insensitively and re-emitted in canonical lowercase form.
_EX_REL_RE = re.compile(
    r"[\s,]+(?:ex\s+rel(?:\.|atione)?"
    r"|(?:on|upon|at)\s+(?:the\s+)?rel(?:ation|\.)\s+"
    r"(?:and\s+(?:for|to)\s+the\s+use\s+)?of"
    # The rule's "similar expressions" (10.2.1(b)): one acting for the
    # party — "John GIESEKE, on behalf of DIVERSIFIED WATER DIVERSION,
    # INC." (844 N.W.2d 210), "D.J., by and through his next friend, R.J."
    # (707 S.W.3d 581) — but not a class's representative, "on behalf of
    # himself and all others similarly situated".
    # "on behalf of its members" (460 F. Supp. 56), "of a group of similarly
    # situated individuals" (578 F.3d 203) name no relator either.
    r"|on\s+behalf\s+of(?!\s+(?:himself|herself|itself|themselves|themself|"
    r"its|his|her|their|all|others|a|an|the\s+class|similarly|those|"
    r"members)\b)"
    r"|(?:for|to)\s+the\s+use\s+(?:(?:and|&)\s+benefit\s+)?of"
    # The whole of the role, however many words it runs to: "by her next
    # friend and mother, Heather Jackson" (146 S. Ct. 2356), "through her
    # next friend and guardian ad litem, Patrick T. Murphy" (914 F.2d 846).
    r"|(?:by\s+and\s+through|by|through)\s+(?:(?:his|her|their|its)\s+)?"
    r"(?:next\s+friends?|natural|legal|parents?|guardians?|mother|father)"
    r"(?:\s+(?:next\s+friends?|natural|legal|parents?|guardians?|ad\s+litem|"
    r"mother|father|and|&))*)"
    r"[\s,]+",
    re.IGNORECASE,
)


def split_relator(party: str) -> "tuple[str, str] | None":
    """A party written with its relator — "THE UNITED STATES, ON THE
    RELATION OF WILLIAM B. STOKES ET AL." — as ``(party, relator)``, or None
    when there is no relator clause.  Rule 10.2.1(b) cites both: United
    States ex rel. Stokes.

    A clause that names no one — "Vosburg, by guardian ad litem,
    Respondent" — is no relator either: ``(party, "")``, the party alone
    (see drop_nameless_relator)."""
    m = _EX_REL_RE.search(party or "")
    if not m:
        return None
    head, tail = party[:m.start()].strip(" ,"), party[m.end():].strip(" ,")
    if head and not _names_relator(tail):
        return head, ""
    return (head, tail) if head and tail else None


def drop_nameless_relator(party: str) -> str:
    """*party* less a relator clause that names no relator — "Vosburg, by
    guardian ad litem, Respondent" is Vosburg, and so is "Vosburg ex rel."
    once the role after it has gone — else *party* unchanged."""
    # The clause's connector may end the party, with nothing after it.
    m = _EX_REL_RE.search((party or "") + " ")
    if m and not _names_relator(party[m.end():]):
        head = party[:m.start()].strip(" ,")
        if head:
            return head
    return party


def _state_named_first(party: str) -> str:
    """A state named ahead of its designation — "Washington State", "New York
    State", "Wash. State" — as "State of …", which rule 10.2.1(f) then omits:
    the Ninth Circuit's "WASHINGTON State" is Washington v. Chimei Innolux
    Corp., 659 F.3d 842.  Only a party that is the state and nothing more (a
    relator tail aside); "Washington State Grange" passes through."""
    rel = _EX_REL_RE.search(party)
    head = (party[:rel.start()] if rel else party).strip(" ,")
    m = re.fullmatch(r"(.+?)\s+state", head, re.IGNORECASE)
    if not m or not _is_state(_place_words(m.group(1))):
        return party
    return f"State of {m.group(1)}" + (party[rel.start():] if rel else "")


def _norm_geo(s: str) -> str:
    """A geographic abbreviation's letters alone, uppercased ("D.C." /
    "D. C." -> "DC") — for telling which abbreviation a text already known
    to be one is, never whether it is one (see _geo_party_key)."""
    return re.sub(r"[^A-Za-z]", "", s).upper()


def _geo_party_key(s: str) -> str:
    """An abbreviation as spelled, for an exact lookup: "U.S.." -> "u.s.",
    "W. Va." -> "w.va.".  Only the space an abbreviation sets after one of
    its periods closes up.  A space between two words stays, and so do the
    periods: a person's "Ari Z." is not Arizona's "Ariz.", nor a "Cal"
    California's "Cal." — Zivotofsky ex rel. Zivotofsky v. Kerry, 576 U.S.
    1, sued "by his parents and guardians, Ari Z. and Naomi Siegman
    Zivotofsky", had been cited "Zivotofsky ex rel. Arizona v. Kerry"."""
    closed = re.sub(r"(?<=\.)\s+", "", s.strip().lower())
    return re.sub(r"\.+$", ".", re.sub(r"\s+", " ", closed))


# Reverse of the geographic abbreviations, by their spelling, to restore a
# named party that a source (e.g. CourtListener) already abbreviated: rule
# 10.2.2 keeps the party's full name, so "Ind. ex rel." must read "Indiana
# ex rel." and "U.S. ex rel." must read "United States ex rel.".
_GEO_EXPANSIONS: dict[str, str] = {
    _geo_party_key(_abbr): _full.title()
    for _full, _abbr in _T10_WORDS.items()
}
_GEO_EXPANSIONS.update({
    _geo_party_key(_abbr): _full for _abbr, _full in {
        "D.C.": "District of Columbia", "N.H.": "New Hampshire",
        "N.J.": "New Jersey", "N.M.": "New Mexico", "N.Y.": "New York",
        "N.C.": "North Carolina", "N.D.": "North Dakota",
        "P.R.": "Puerto Rico", "R.I.": "Rhode Island",
        "S.C.": "South Carolina", "S.D.": "South Dakota",
        "W. Va.": "West Virginia", "U.S.": "United States",
    }.items()
})


def _expand_geo_party(head: str) -> str:
    """Restore a geographic party a source abbreviated ("Ind." -> "Indiana",
    "U.S." -> "United States") so the no-abbreviation rule for a named
    geographic party (rule 10.2.2) applies; other heads pass through.

    The abbreviation is read as spelled (see _geo_party_key), less two
    slips a source makes: the last period dropped ("U.S"), and an
    initialism's periods left out of its capitals ("US", "NY").  A word
    that only has a state's letters is no slip of the kind: "Cal and Mary
    Smith" are not California."""
    text = head.strip()
    key = _geo_party_key(text)
    if re.fullmatch(r"[A-Z]{2}", text):
        key = ".".join(text.lower()) + "."
    elif "." in key and not key.endswith("."):
        key += "."
    return _GEO_EXPANSIONS.get(key, head)


# The same abbreviations, and the cities', for a party that is nothing else
# — "Olmstead v. U.S." as a name stored already abbreviated — which rule
# 10.2.2 names in full.  By their spelling, Los Angeles's "L.A." is never
# Louisiana's "La.".
_GEO_PARTY_ABBREVIATIONS: dict[str, str] = dict(_GEO_EXPANSIONS)
_GEO_PARTY_ABBREVIATIONS.update({
    _geo_party_key(_abbr): _full.title()
    for _full, _abbr in list(_T10_CITY_WORDS.items()) + _T10_CITY_PHRASES
})


def _place_in_full(place: str) -> str:
    """A geographic name a source abbreviated, spelled out again — "U.S." ->
    "United States", "N.Y." -> "New York", "L.A." -> "Los Angeles" — for a
    party that is that place and nothing more (rule 10.2.2); anything else
    passes through."""
    return _GEO_PARTY_ABBREVIATIONS.get(_geo_party_key(place.strip(" ,")),
                                        place)


def _same_state(place: str, state: str) -> bool:
    """Whether a party's geographic name and a deciding court's state are the
    same place.  Either side may be spelled out or abbreviated ("N.Y." /
    "New York"), so both are expanded to the full name before comparing."""
    if not place or not state:
        return False

    def key(s: str) -> str:
        return re.sub(r"[^a-z]", "",
                      _expand_geo_party(s.strip(" ,")).lower())

    return key(place) == key(state)


# A municipal party named "<Unit> of <Place>" — "City of New York", "Village
# of Arlington Heights", "County of Sacramento" — is itself one geographic
# unit and the entire party, so rule 10.2.2 leaves the whole name unabbreviated,
# the unit word included: "Village of Arlington Heights", not "Vill. of …".
# (This keeps Village/County/Township/Parish, which table T6 would otherwise
# shorten, consistent with City/Town/Borough, which no table abbreviates.)
# When more follows the place ("City of New York Department of Education") the
# party is a larger entity and abbreviates normally.
_UNIT_ALTERNATION = (
    r"(?:City|Town|Township|Twp\.|Village|Vill\.|Borough|County|Cnty\.|"
    r"Parish|Par\.)"
)
# …including the consolidated kind: "City and County of San Francisco".
_MUNICIPAL_RE = re.compile(
    r"^(" + _UNIT_ALTERNATION
    + r"(?:\s+(?:&|and)\s+" + _UNIT_ALTERNATION + r")?)\s+of\s+(.+)$",
    re.IGNORECASE,
)

# The unit words as table T6 abbreviates them, spelled out again when the
# unit is the whole party: a name stored already abbreviated ("Clayton
# Cnty.", "Twp. of Scott") cites as "Clayton County", "Township of Scott".
_SPELLED_UNITS = {
    "twp.": "Township", "vill.": "Village", "cnty.": "County",
    "par.": "Parish",
}


def _spelled_unit(word: str) -> str:
    """A municipal unit's words spelled out, a pair joined the Bluebook way:
    "Cnty." -> "County", "City and County" -> "City & County"."""
    return " & ".join(
        _SPELLED_UNITS.get(w.lower(), w)
        for w in re.split(r"\s+(?:&|and)\s+", word, flags=re.IGNORECASE))

# The same unit expressions in mid-name position are omitted (rule
# 10.2.1(f)): "Board of Education of the Borough of Hawthorne" -> "Board of
# Education of Hawthorne", "Mayor of the City of New York" -> "Mayor of New
# York".  The lookbehind confines the omission to mid-name — a party that
# *begins* with the expression ("City of New York") is untouched.
_MID_GEO_UNIT_RE = re.compile(
    r"(?<=\w)(\s+of)\s+(?:the\s+)?"
    r"(?:City|Town|Township|Village|Borough|County|Parish)\s+of\b",
    re.IGNORECASE,
)

# The suffix mirror of the same rule: "Cook County", "Jefferson Parish", "New
# York City" name a unit whose words together are the place's proper name, so
# the whole party stays unabbreviated ("Soldal v. Cook County", never "Cook
# Cnty.").  The '$' anchor limits the rule to a trailing unit word: when an
# institution follows ("Cook County Bd. of Rev.") the larger party
# abbreviates normally.
_GEO_SUFFIX_RE = re.compile(
    r"^(.+?)\s+(City|Town|Township|Twp\.|Village|Vill\.|Borough|County|"
    r"Cnty\.|Parish|Par\.)$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Rule 10.2.1(f), last part: "Omit all prepositional phrases of location not
# following 'City,' or like expressions, unless the omission would leave only
# one word in the name of a party or the location is part of a business name."
# So "Brown v. Bd. of Educ.", not "… of Topeka"; "Surrick v. Bd. of Wardens",
# not "… of the Port of Philadelphia"; "Planned Parenthood v. Casey"; but
# "Shapiro v. Bank of Harrisburg" (not "Bank") and "Standard Oil Co. of N.J."
# Designations of national or larger areas stay ("Boy Scouts of Am."), so no
# country is ever recognized as a place below.
# ---------------------------------------------------------------------------

# The states, the District of Columbia and the territories, spelled out...
_STATE_NAMES = frozenset(
    set(_T10_WORDS)
    | {p for p, a in _PHRASES
       if _geo_party_key(a) in _GEO_EXPANSIONS and p != "united states"}
    | {"alaska", "idaho", "iowa", "ohio", "utah", "guam", "virgin islands",
       "american samoa", "northern mariana islands"}
)

# ...and abbreviated, as table T10 does it and as captions commonly do.  An
# abbreviation is only ever read with its periods, so a word that happens to
# spell one ("Me", "Or", "Mass") is never taken for a state, nor is a
# professional association's "P.A." for Pennsylvania's "Pa.".
_STATE_ABBREVIATIONS = frozenset(
    _geo_party_key(a)
    for a in list(_T10_WORDS.values())
    + [a for p, a in _PHRASES if p in _STATE_NAMES]
) | {"calif.", "ore.", "kans.", "nebr.", "wisc."}

# A part of a state named ahead of it: "Southeastern Pennsylvania", "Se. Pa."
_REGION_WORDS = frozenset({
    "north", "south", "east", "west", "northern", "southern", "eastern",
    "western", "central", "northeast", "northwest", "southeast",
    "southwest", "northeastern", "northwestern", "southeastern",
    "southwestern", "upstate", "downstate", "greater", "upper", "lower",
    "middle", "n", "s", "e", "w", "ne", "nw", "se", "sw", "cent",
})

# Municipal units, spelled out or as table T6 abbreviates them, that make a
# place of the name beside them: "Bryan County", "the Borough of Hawthorne".
_UNIT_WORDS = frozenset({
    "city", "town", "township", "twp", "village", "vill", "borough",
    "county", "cnty", "parish", "par",
})

# Cities known by name alone, for a phrase that names no unit ("of Topeka"):
# table T10's cities, the state capitals, and the country's larger cities.
# Names that are also given names (Austin, Madison, Charlotte) or ordinary
# words (Providence, Concord, Mobile) are left out — a phrase naming one of
# those is kept, which is the safe way to be wrong.
_CITY_NAMES = frozenset({
    "akron", "albany", "albuquerque", "alexandria", "allentown", "anaheim",
    "anchorage", "ann arbor", "annapolis", "arlington", "atlanta", "augusta",
    "bakersfield", "baltimore", "baton rouge", "berkeley", "bethlehem",
    "binghamton", "birmingham", "bismarck", "boise", "boston", "bridgeport",
    "buffalo", "burlington", "cambridge", "camden", "charleston",
    "chattanooga", "cheyenne", "chicago", "chula vista", "cincinnati",
    "cleveland", "colorado springs", "columbus", "corpus christi", "dallas",
    "dayton", "denver", "des moines", "detroit", "dover", "duluth", "durham",
    "el paso", "evanston", "evansville", "fargo", "fort wayne", "fort worth",
    "frankfort", "fresno", "galveston", "glendale", "grand rapids",
    "greensboro", "harrisburg", "hartford", "hoboken", "honolulu", "houston",
    "huntsville", "indianapolis", "jackson", "jacksonville", "juneau",
    "knoxville", "lancaster", "lansing", "laredo", "las vegas", "lexington",
    "lincoln", "little rock", "long beach", "los angeles", "louisville",
    "lowell", "lubbock", "memphis", "mesa", "miami", "milwaukee",
    "minneapolis", "modesto", "montgomery", "montpelier", "nashville",
    "new haven", "new orleans", "newark", "norfolk", "oakland", "olympia",
    "omaha", "orlando", "pasadena", "paterson", "peoria", "philadelphia",
    "phoenix", "pittsburgh", "plano", "portland", "raleigh", "reno",
    "richmond", "rochester", "sacramento", "saint louis", "saint paul",
    "saint petersburg", "salem", "san antonio", "san diego",
    "san francisco", "san jose", "santa ana", "santa fe", "savannah",
    "schenectady", "scottsdale", "scranton", "seattle", "shreveport",
    "sioux falls", "south bend", "spokane", "springfield", "st louis",
    "st paul", "st petersburg", "stamford", "stockton", "syracuse",
    "tacoma", "tallahassee", "tampa", "toledo", "topeka", "trenton",
    "tucson", "tulsa", "utica", "virginia beach", "wichita", "wilkes-barre",
    "wilmington", "winston-salem", "worcester", "yonkers", "youngstown",
})
_CITY_ABBREVIATIONS = frozenset({
    "balt.", "bos.", "chi.", "dall.", "l.a.", "mia.", "phila.", "phx.",
    "s.f.",
})

# One word of a place's proper name: capitalized ("Prince George's",
# "Miami-Dade", "St."), or a particle ("Isle de France", "Coeur d'Alene").
_PLACE_NAME_TOKEN_RE = re.compile(
    r"[A-Z][A-Za-z'’.\-]*|de|la|le|du|del|des|di|da|van|von"
    r"|d['’][A-Z][A-Za-z'’\-]*"
)

# The word right before "of <place>" that makes the place part of a name
# rather than a location added to one: a unit or district, whose place is the
# thing it names ("City of New York", "Sch. Dist. of Abington Twp.", "S.
# Dist. of N.Y."), and an institution named for where it is ("Regents of
# Univ. of Cal.", "Sup. Ct. of Va.", "Roman Cath. Archdiocese of San Juan").
_INSTITUTION_WORDS = frozenset({
    "university", "univ", "college", "coll", "institute", "inst",
    "seminary", "academy", "acad", "hospital", "hosp", "court", "ct",
    "church", "diocese", "archdiocese",
})
_PLACE_NAMING_WORDS = (
    _UNIT_WORDS | _INSTITUTION_WORDS
    | {"port", "district", "dist", "division", "div"}
    # A tribe is named for where it is, too: "Seminole Tribe of Fla.",
    # "Kiowa Tribe of Okla.", "Miami Nation of Indians of Ind."
    | {"tribe", "tribes", "nation", "nations", "band", "indians", "pueblo",
       "rancheria"}
)

# An officer is named for the place whose office it is — "Att'y Gen. of
# N.Y.", "Sec'y of State of Md.", "Pers. Adm'r of Mass.", the Bluebook's own
# "Mayor of New York" — so an office heading the party keeps its place too,
# as does a court or a church whose place follows another word of its name.
_OFFICE_WORDS = frozenset({
    "attorney", "atty", "secretary", "secy", "administrator", "admr",
    "administratrix", "admx", "commissioner", "commr", "director", "dir",
    "superintendent", "supt", "governor", "gov", "mayor", "treasurer",
    "comptroller", "controller", "auditor", "assessor", "collector",
    "sheriff", "clerk", "registrar", "recorder", "warden", "prosecutor",
    "solicitor", "judge", "magistrate", "marshal", "coroner", "surveyor",
    "chief", "lieutenant",
})
_PLACE_KEEPING_HEADS = _OFFICE_WORDS | _INSTITUTION_WORDS

# Words that make a party a business, whose location is part of its name.
_BUSINESS_WORDS = frozenset({
    "co", "cos", "company", "companies", "corp", "corporation", "inc",
    "incorporated", "ltd", "limited", "llc", "llp", "lllp", "lp", "plc",
    "pllc", "na", "fsb", "bank", "banks", "bancorp", "banking", "trust",
    "insurance", "ins", "assurance", "mutual", "mut", "railroad", "rr",
    "railway", "ry", "telephone", "tel", "telegraph", "savings", "sav",
    "bros", "brothers", "mfg", "manufacturing", "exchange", "exch",
})

# "of" or "in" opening a phrase of location: "… of Topeka", "Sailor's Snug
# Harbour in the City of New York".
_LOCATION_PREP_RE = re.compile(r"\s+(?:of|in)\s+", re.IGNORECASE)


def _word_key(word: str) -> str:
    """A word's letters, lowercased: "Att'y" -> "atty", "Cnty." -> "cnty"."""
    return re.sub(r"[^a-z]", "", word.lower())


def _place_words(text: str) -> list[str]:
    """The words of a would-be place, less edge punctuation and a leading
    "the" ("the Port of Philadelphia")."""
    words = re.sub(r"\.{2,}$", ".", (text or "").strip(" ,;")).split()
    if words and words[0].lower() == "the":
        words = words[1:]
    return words


def _is_state(words: list[str]) -> bool:
    """A state, the District of Columbia or a territory, spelled out or
    abbreviated: "Kansas", "North Carolina", "Ky.", "W. Va."."""
    text = " ".join(words)
    if text.lower().rstrip(".") in _STATE_NAMES:
        return True
    return "." in text and _geo_party_key(text) in _STATE_ABBREVIATIONS


def _is_place_name(words: list[str]) -> bool:
    """One to four words that can be a place's own proper name — the part
    beside a unit word ("Bryan" County, City of "New York")."""
    return (1 <= len(words) <= 4
            and all(_PLACE_NAME_TOKEN_RE.fullmatch(w) for w in words)
            and _is_bare_place(" ".join(words)))


def _is_place(text: str) -> bool:
    """Whether *text* names a place smaller than a nation: a state (or a part
    of one), a county, city, town, township, village, borough, parish or
    port, or a city known by name."""
    words = _place_words(text)
    if not words:
        return False
    if _is_state(words):
        return True
    lead = _word_key(words[0])
    if len(words) >= 2 and lead in _REGION_WORDS and _is_place(
            " ".join(words[1:])):
        return True     # "Southeastern Pennsylvania", "Greater Kansas City"
    if len(words) >= 3 and words[1].lower() == "of" and lead in (
            "state", "commonwealth", "territory"):
        return _is_state(words[2:])
    # "City of New York", "the Port of Philadelphia", "City and County of
    # San Francisco"
    k = 0
    while k < len(words) and (_word_key(words[k]) in _UNIT_WORDS
                              or _word_key(words[k]) == "port"):
        k += 1
        if k < len(words) and words[k].lower() in ("&", "and"):
            k += 1
    if 0 < k < len(words) - 1 and words[k].lower() == "of":
        return _is_state(words[k + 1:]) or _is_place_name(words[k + 1:])
    if (len(words) >= 2 and _word_key(words[-1]) in _UNIT_WORDS
            and _is_place_name(words[:-1])):
        return True     # "Bryan County", "Abington Township", "Kansas City"
    name = " ".join(words).lower()
    return (name in _CITY_ABBREVIATIONS
            or name.replace(".", "") in _CITY_NAMES)


def _strip_trailing_places(p: str) -> str:
    """Drop the geographic designations a caption appends after a comma —
    "City of Arlington, Texas" -> "City of Arlington", "Board of Education
    of Topeka, Shawnee County, Kansas" -> "Board of Education of Topeka"."""
    while True:
        head, sep, tail = p.rpartition(",")
        if not sep or not head.strip() or not _is_place(tail):
            return p
        if (_norm_geo(tail) == "DC"
                and head.strip(" ,").lower() == "washington"):
            return p    # "Washington, D.C." is the city's own name
        p = head.rstrip(" ,")


def _location_phrase_start(name: str) -> int | None:
    """Where the phrase of location that ends *name* begins — the first
    "of"/"in" whose remainder is a place — or None when the name ends in no
    such phrase, or the one it ends in follows a unit or institution word
    that makes the place part of the name ("City of New York", "Regents of
    the University of California")."""
    for m in _LOCATION_PREP_RE.finditer(name):
        if not _is_place(name[m.end():]):
            continue
        before = name[:m.start()].split()
        if before and _word_key(before[-1]) in _PLACE_NAMING_WORDS:
            return None
        return m.start()
    return None


def _is_business_name(party: str) -> bool:
    """Whether a party is a business, whose location is part of its name
    ("Standard Oil Co. of N.J.", "Fed. Rsrv. Bank of N.Y.")."""
    if re.search(r"\b(?:board|bd\.)\s+of\s+trade\b", party, re.IGNORECASE):
        return True
    return any(_word_key(w) in _BUSINESS_WORDS for w in party.split())


def _omit_location(p: str, *, recognize_initials: bool) -> str:
    """Apply rule 10.2.1(f)'s omission of a phrase of location to one party.

    Only the party's own name — the part before any comma — is shortened;
    what a caption adds after a comma describes it and is left for the rules
    that deal with such matter, apart from trailing geographic designations,
    which go (:func:`_strip_trailing_places`).  An office or court at the head
    of the name keeps its place ("Att'y Gen. of N.Y.", "Sup. Ct. of Va."), as
    does a business ("Standard Oil Co. of N.J."), and so does a name that
    would otherwise be left one word long ("Bank of Harrisburg", "Mayor of
    New York") — a widely recognized institution's initials counting as one
    word, which is then what the party is called: "ACLU of Ky."."""
    # A caption can interleave the two kinds of trailing matter ("…, State of
    # R.I., Plaintiffs-Appellees, State of Haw., Plaintiff"), so peel them
    # off in turn until neither is left, as a second pass would.
    while True:
        q = _strip_party_designations(_strip_trailing_places(p))
        if q == p:
            break
        p = q
    name, comma, rest = p.partition(",")
    start = _location_phrase_start(name)
    if start is None:
        return p
    head = name[:start].strip()
    governing = re.split(r"\s+of\s+", head, maxsplit=1, flags=re.IGNORECASE)[0]
    if any(_word_key(w) in _PLACE_KEEPING_HEADS for w in governing.split()):
        return p
    # The name is a business's by its own words or by the designator set off
    # after it ("Nat'l Fed'n of the Blind of N.C., Inc."), not by another
    # party a caption lists after a comma.
    designator = rest.split(",", 1)[0].split()
    if _is_business_name(name) or (designator and all(
            _word_key(w) in _BUSINESS_WORDS for w in designator)):
        return p
    if recognize_initials:
        initials = _recognized_initialism(head)
        if initials:
            return initials + name[start:] + comma + rest
    if len(head.split()) <= 1:
        return p
    return head + comma + rest

# Personal-name suffixes, dropped along with the given name
_NAME_SUFFIX_RE = re.compile(r",?\s+(?:jr|sr|ii|iii|iv)\.?\s*$", re.IGNORECASE)

# Honorifics and ranks ahead of a personal name ("Dr. Theresa Swain Emory",
# "Sgt. William Brown").  The title itself is omitted (rule 10.2.1(e)), and
# its presence marks the party as a natural person, so an unrecognized
# middle name no longer blocks the surname reduction.  Stripping is gated on
# what follows still parsing as a personal name — the next word must be a
# recognized given name — so "Dr Pepper Bottling Co." and "General Motors
# Corp." are never truncated.
_PERSONAL_TITLE_RE = re.compile(
    r"^(?:dr|mr|mrs|ms|miss|messrs|prof(?:essor)?|rev(?:erend)?|"
    r"hon(?:orable)?|fr|sgt|sergeant|lt|lieutenant|capt(?:ain)?|"
    r"col(?:onel)?|maj(?:or)?|gen(?:eral)?|det(?:ective)?|officer|deputy|"
    r"sheriff|judge)\.?\s+",
    re.IGNORECASE,
)

# Particles kept with the surname: "Nathan Van Buren" -> "Van Buren"
# (compared against dot-stripped lowercase tokens)
_SURNAME_PARTICLES = {
    "van", "von", "der", "den", "de", "del", "della", "di", "da", "du",
    "la", "le", "lo", "mac", "mc", "st", "saint", "ter", "ten",
}

# Common business nouns that are NOT in T6 (Bluebook leaves them
# unabbreviated) but mark a party as an organization, so a leading
# given-name-like word is part of a firm name: "Chase Bank", "Sara Lee
# Foods".  Without this, the given-name pass would truncate them.
_ORG_WORDS = {
    "airlines", "airways", "apparel", "bakery", "bank", "brands",
    "brewery", "brewing", "builders", "church", "cinemas", "club",
    "dairy", "drug", "drugs", "farms", "foods", "furniture", "gas",
    "grocery", "hardware", "herald", "homes", "jewelers", "journal",
    "lines", "list", "lodge", "lumber", "media", "mill", "mills", "ministries",
    "motors", "news", "nursery", "oil", "optical", "outfitters", "packing",
    "pictures", "pizza", "post", "press", "realty", "records", "shop",
    "shops", "steel", "store", "stores", "studios", "supply", "temple",
    "theaters", "theatres", "times", "tribune", "trust", "works",
    # …and a business or a congregation, never a surname, whatever given
    # name opens it: "Glen Theatre", "Hope Clinic", "Crystal Springs".
    "brethren", "cinema", "clinic", "estates", "fellowship", "freight",
    "gardens", "labs", "mining", "outlet", "software", "springs",
    "storage", "theater", "theatre", "tobacco", "warehouse",
}


# ---------------------------------------------------------------------------
# Given names (rule 10.2.1(g)): "Ernestine Jackson" cites as "Jackson".
# Dropping is gated on the first token being a recognized given name so
# that two-word organizations with no T6 word ("Hobby Lobby", "Planned
# Parenthood", "Masterpiece Cakeshop") are never truncated; an unrecognized
# given name simply stays, which is the safe failure.  Names that are also
# U.S. place names (Virginia, Georgia, Charlotte, Austin, Madison) are
# included deliberately — the personal-name check runs before the
# geographic word pass, so "Virginia Smith" becomes "Smith", not "Va.
# Smith".
# ---------------------------------------------------------------------------

_GIVEN_NAMES = frozenset("""
aaron abigail abraham ada adam adrian adrienne agnes aiden aisha alan albert
alberto alejandro alex alexander alexandra alexis alfred alfreda alice alicia
alison allan allen allison alma alvin alyssa amanda amber amelia amos amy ana
andre andrea andres andrew andy angel angela angelica angelo angie anita ann
anna anne annette annie anthony antoine antonio april archibald archie arlene
arnold arthur ashley audrey austin barbara barney barry bartholomew beatrice
becky belinda ben benjamin bernadette bernard bernice bert bertha bertram
bessie beth bethany betsy betty beulah beverly bill billie billy blake
blanche bob bobbie bobby bonnie brad bradley brandi brandon brandy brenda
brent brett brian briana brianna bridget brittany brooke bruce bryan byron
caleb calvin cameron camille candace candice carl carla carlos carlton carmen
carol carole caroline carolyn carrie casey cassandra catherine cathy cecil
cecilia cedric celia cesar chad charlene charles charlie charlotte
chelsea cheryl chester chris christian christina christine christopher
christy cindy claire clara clarence claude claudia clayton cleo cletus
clifford clifton clint clinton clyde cody colin colleen connie conrad
cornelius corey cory courtney craig cristina crystal curtis cynthia cyrus
dale damon dan dana daniel danielle danny daphne darlene darnell darrell
darren darryl dave david dawn dean deanna debbie deborah debra delbert delia
della delores delmar denise dennis derek derrick desiree devin devon dewey
dexter diana diane dianne dolores dominic dominique don donald donna donnie
dora dred doreen doris dorothy doug douglas duane dustin dwayne dwight dylan earl
earnest ebony ed eddie edgar edith edmund edna eduardo edward edwin eileen
elaine elbert eleanor elena eli elias elijah elizabeth ella ellen elliot
elliott elmer eloise elsa elsie elvira elwood emanuel emil emily emma emmett
enrique eric erica erik erika erin ernest ernestine ernesto ervin ethan ethel
eugene eunice eva evan evelyn everett ezekiel ezra faith fannie felicia
felipe felix ferdinand fernando flora florence floyd forrest frances francis
francisco frank frankie franklin fred freda freddie frederick gabriel
gabriela gail garrett garry gary gavin gayle gene geneva genevieve geoffrey
george georgia gerald geraldine gerard gerardo gilbert gina ginger gladys
glen glenda glenn gloria gordon grace graham grant greg gregg gregory
gretchen grover guadalupe guillermo gus gustavo guy gwen gwendolyn hal hank
hannah harlan harold harriet harriett harry harvey hattie hazel heather
hector heidi helen henrietta henry herbert herman hilda hillary hiram holly homer
hope horace hortense howard hubert hugh hugo ian ida ignacio ike ina inez ira
irene iris irma irving isaac isabel isadore isaiah ismael israel ivan jack
jackie jacob jacqueline jaime jake james jamie jan jana jane janet janice
janie jared jasmine jason jasper javier jay jean jeanette jeanne jeff jeffery
jeffrey jenna jennie jennifer jenny jerald jeremiah jeremy jermaine jerome
jerry jesse jessica jessie jesus jethro jill jim jimmie jimmy jo joan joann
joanna joanne jodi jody joe joel joey john johnnie johnny jon jonathan jordan
jorge jose josefina joseph josephine josh joshua josie joy joyce juan juanita
judith judy julia julian julie julio julius june justin kaitlyn kara karen
kari karl karla kate katelyn katherine kathleen kathryn kathy katie katrina
kay kayla keith kelley kelli kellie kelly kelvin ken kendra kenneth kenny
kent kerry kevin kim kimberly kirk krista kristen kristi kristin kristina
kristine kristopher kristy kurt kyle lamar lance larry latasha latoya laura lauren
laurie lavern laverne lawrence leah lela leland lemuel lena leo leon
leonard leopold leroy lesley leslie lester leticia levi lewis lila lillian
lillie lily linda lindsay lindsey lionel lisa lloyd logan lois lola lonnie
lora loren lorena lorenzo loretta lori lorraine louis louise lucas lucia
lucille lucinda lucy luella luis luke luther lydia lyle lynda lyndon lynn
mabel mable mack madeline madison mae maggie malcolm mamie mandy manuel marc
marcella marcia marco marcos marcus margaret margarita margie marguerite
maria marian marianne marie marilyn mario marion marjorie mark marlene
marsha marshall martha martin marvin mary mathew matt matthew mattie maude
maureen maurice mavis max maxine megan meghan melanie melinda melissa melody
melvin mercedes meredith merle merton michael micheal michele michelle miguel
mike mildred miles millie milton mindy minerva minnie miranda miriam misty
mitchell molly mona monica monique morris mortimer moses muriel myra myron
myrtle nadine nancy naomi natalie natasha nathan nathaniel neal neil nellie
nelson nettie nicholas nick nicolas nicole nikki nina noah noel nora norma
norman obadiah olga olive oliver olivia ollie omar opal ophelia ora orville
oscar oswald otis otto owen pablo pam pamela pansy pat patricia patrick
patsy patti patty paul paula pauline pearl pearlie pedro peggy penny percy
perry pete peter phil philip phillip phineas phyllis preston priscilla
prudence rachael rachel rafael ralph ramon ramona randal randall randolph
randy raquel raul ray raymond rebecca regina reginald rene renee reuben rex
rhonda ricardo richard rick rickey ricky rita rob robert roberta roberto
robin robyn rocco rocky rod roderick rodney rodolfo rodrigo roger roland rolando
roman ron ronald ronnie roosevelt rosa rosalie roscoe rose rosemary rosetta
ross rowena roxanne roy ruben ruby rudolph rudy rufus rupert russell rusty
ruth ryan sabrina sadie sally salvador salvatore sam samantha sammy samuel
sandra sandy santos sara sarah saul scott sean sergio seth seymour shane
shannon shari sharon shaun shawn sheila shelby sheldon shelia shelley shelly
sheri sherman sherri sherry sheryl shirley sidney silas silvia simon sonia
sonya sophia spencer stacey stacy stan stanley stefanie stella stephanie
stephen steve steven stuart sue summer susan susannah susette susie suzanne sybil
sylvester sylvia tabitha tamara tami tammie tammy tanya tara tasha taylor
ted terence teresa teri terrance terrell terrence terri terry thaddeus
thelma theodora theodore theresa thomas tiffany tim timothy tina toby todd
tom tommie tommy toni tony tonya tracey traci tracy travis trevor tricia
trisha troy tyler tyrone ulysses ursula valerie vance vanessa valentino velma vera
verna vernon veronica vicki vickie vicky victor victoria vincent viola
violet virgil virginia vivian wade wallace walter wanda warren wayne wendell
wendy wesley wilbert xavier wilbur wilfred willa willard william willie willis
wilma winfield winifred winston woodrow yesenia yolanda yvette yvonne
zachary zelda
""".split()) | frozenset("""
ahmed ahmad aharon akiva ali amit anil ari arjun aviva avi avram baruch
boris chaim chana chaya devorah dimitri dmitri dov efraim eliezer elchanan
esther ezriel fatima francois giovanni gitel hans hassan henri hiroshi
hussein ibrahim igor jacques johan johanan jurgen kenji khalid klaus kofi
kwame lars leinani luigi malka meir menachem mendel mikhail minh mohamed mohammed
moshe mordechai muhammad naftali nikolai olaf pierre pinchas priya rajesh
ramesh reuven rivka sanjay sergei shira shlomo shmuel sunil svetlana takeshi
tatiana tova tzvi vijay vladimir werner wolfgang yaakov yael yehuda yehoshua
yisroel yitzchak yochanan yosef yuri zev
""".split()) | frozenset({
    # "First name unknown": the placeholder a charging document or a federal
    # caption puts where the given name would be ("FNU Tanzin").
    "fnu",
})


def is_recognized_given_name(token: str) -> bool:
    """Whether *token* is a given name recognized by the conservative
    personal-name heuristic used by this module.

    Ordinary title-case caption parsing uses this before discarding a leading
    word.  Mixed-case Scholar captions use :func:`is_personal_all_caps_run`.
    """
    key = re.sub(r"[^A-Za-z]", "", token or "").lower()
    return bool(key and key in _GIVEN_NAMES)


# ---------------------------------------------------------------------------
# Names the list above doesn't know ("Chad Everet Brackeen", "Javaid
# Iqbal").  Two readings stand in for it, both more cautious than the list:
#
#   * the opinion's own prose, which names a party by surname once the
#     caption has given the whole name ("Brackeen", "the Brackeens", "Mr.
#     Iqbal") — see _OpinionNames; and
#   * the Census Bureau's 1990 name files, shipped as person_names.tsv.gz:
#     a caption whose first word is a recorded given name and whose last is
#     a recorded surname reads as a person ("Susanne Richter").
#
# Neither reads a surname-first name ("Wong Kim Ark", "Chae Chan Ping"),
# which the Bluebook cites whole: its opening surname is recognized below.
# ---------------------------------------------------------------------------

PERSON_NAMES_FILENAME = "person_names.tsv.gz"
_CensusNames = tuple[frozenset[str], frozenset[str], frozenset[str]]
_CENSUS_NAMES: _CensusNames | None = None


def _census_names() -> _CensusNames:
    """(given names, surnames, names mostly given ones) from the shipped
    Census name files, loaded on first use; empty when the file is missing
    or unreadable.  "Robert" is mostly a given name; "Morgan", a surname
    far more often, is not — which is how "Morgan Stanley" reads."""
    global _CENSUS_NAMES
    if _CENSUS_NAMES is None:
        given: set[str] = set()
        surnames: set[str] = set()
        mostly_given: set[str] = set()
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            PERSON_NAMES_FILENAME)
        try:
            with gzip.open(path, "rt", encoding="ascii") as fh:
                for line in fh:
                    if line.startswith("#"):
                        continue
                    name, _tab, kinds = line.rstrip("\n").partition("\t")
                    if "f" in kinds or "F" in kinds:
                        given.add(name)
                    if "F" in kinds:
                        mostly_given.add(name)
                    if "s" in kinds:
                        surnames.add(name)
        except (OSError, EOFError, ValueError):
            given, surnames, mostly_given = set(), set(), set()
        _CENSUS_NAMES = (frozenset(given), frozenset(surnames),
                         frozenset(mostly_given))
    return _CENSUS_NAMES


def _is_known_given_name(word: str) -> bool:
    """Whether *word* is a given name on the curated list or in the Census
    files."""
    key = _word_key(word)
    return bool(key) and (key in _GIVEN_NAMES or key in _census_names()[0])


# Chinese, Korean, and Vietnamese surnames, which open a name written in
# its own order ("Wong Kim Ark", "Chin Bow", "Yick Wo", "Kwong Hai Chew"):
# the name is cited whole, so neither relaxed reading may take its last
# word for a surname.  ("Kim" and "Lee" are given names too, but a name
# they open is read only by the curated list, as before.)
_SURNAME_FIRST_NAMES = frozenset("""
ah bui chae chan chang chen cheng cheung chew chin cho choi chong choy chu
chung dang dinh do duong fong fung han ho hoang hom hong hsu hu huang hui
huynh hwang jeon jew jung kang kim ko kwan kwok kwon kwong lai lam lau le
lee lem leung li liang lim lin liu lo loo louie lu lum ly ma mak moy mui
ng ngo nguyen ong pak pang park pham phan poon quan quock quon seo shin
soo sun sung tam tan tang tong tran truong tsai tse tsang vo vu wai wan
wang wo wong woo wu yan yang yee yeh yep yick yip yong yoon yu yuen yung
zhang zhao zhou zhu
""".split())

# A ship's name is no person's, whatever given name it borrows ("Schooner
# Charming Betsy", "Brig Nancy", "S.S. Lucie Schulte").
_VESSEL_WORDS = frozenset({
    "schooner", "ship", "brig", "brigantine", "sloop", "steamer",
    "steamboat", "bark", "barque", "vessel", "yacht", "tug", "tugboat",
    "barge", "frigate", "packet", "privateer", "ketch", "scow", "boat",
})

# Accented letters folded to their bases, one for one so offsets agree: a
# caption set without accents ("Munoz", "Pena") still finds the prose's.
_FOLD_ACCENTS = str.maketrans(
    "ÀÁÂÃÄÅàáâãäåÈÉÊËèéêëÌÍÎÏìíîïÒÓÔÕÖØòóôõöøÙÚÛÜùúûüÝýÿÑñÇç",
    "AAAAAAaaaaaaEEEEeeeeIIIIiiiiOOOOOOooooooUUUUuuuuYyyNnCc",
)
_PREV_WORD_RE = re.compile(r"([A-Za-z][A-Za-z'’-]*)\.?[^\S\n]+$")
_NEXT_WORD_RE = re.compile(r"[^\S\n]+([A-Za-z][A-Za-z'’-]*)")


class _OpinionNames:
    """How an opinion's own prose names its parties.

    A court names a person in full once, if at all, and by surname after
    that — "Chad and Jennifer Brackeen", then "the Brackeens"; "Mr. Iqbal";
    "Iqbal's complaint" — so a caption word the prose uses on its own is
    the surname, and the words ahead of it, never used without it, are
    given names.  An entity is named in full every time ("Citizens United",
    "Sutter Health"), and so is a person whose name puts the surname first
    ("Chin Bow")."""

    # The parties are named within the first pages (and in the caption's
    # footnote, "*Together with … v. Alston", which a stored text may set
    # after a shorter opinion's end); reading no further keeps a long
    # opinion as quick to name as a short one.
    READ_CHARS = 100_000

    def __init__(self, text: str):
        self.text = (text or "")[:self.READ_CHARS].translate(_FOLD_ACCENTS)
        self._lowercase: dict[str, int] = {}

    def lowercase_uses(self, word: str) -> int:
        """How often *word* appears in lowercase — as a common word, which a
        name never is ("citizens", "health", "schooner")."""
        key = word.translate(_FOLD_ACCENTS).lower().strip(".,'’")
        if not key.isalpha():
            return 0
        if key not in self._lowercase:
            self._lowercase[key] = len(re.findall(
                r"(?<![A-Za-z'’-])%s(?![A-Za-z'’-])" % re.escape(key),
                self.text))
        return self._lowercase[key]

    def _uses(self, words: list[str]):
        """Prose uses of *words* in a row — capitalized, not the capitals of
        a heading or a caption — each with the words just before and after
        it, when only a space separates them."""
        pat = r"\s+".join(re.escape(w.translate(_FOLD_ACCENTS).strip(".,"))
                          for w in words)
        rx = re.compile(r"(?<![\w'’-])(%s)(?:['’]s|['’]|s|es)?(?![\w'’-])"
                        % pat, re.IGNORECASE)
        for m in rx.finditer(self.text):
            found = m.group(1)
            if not found[:1].isupper() or (len(found) > 2 and found.isupper()):
                continue
            prev = _PREV_WORD_RE.search(self.text[max(0, m.start() - 40):
                                                  m.start()])
            nxt = _NEXT_WORD_RE.match(self.text, m.end())
            yield (prev.group(1) if prev else "", nxt.group(1) if nxt else "")

    def surname_uses(self, tokens: list[str], i: int) -> int:
        """How often the prose names the party by ``tokens[i:]`` alone, or by
        its first given name and that alone (skipping middle names: "Hollis
        King" for "Hollis Deshaun King")."""
        given = {t.translate(_FOLD_ACCENTS).lower().strip(".,")
                 for t in tokens[:i]}
        first = tokens[0].translate(_FOLD_ACCENTS).lower().strip(".,")
        count = 0
        for prev, nxt in self._uses(tokens[i:]):
            # "Lee County", "Jackson Women's Health": a capitalized word
            # after it makes it part of another name.
            if nxt[:1].isupper() and nxt != "I":
                continue
            if prev.lower() in given and not (
                    i >= 2 and prev.lower() == first):
                continue
            count += 1
        return count

    def apart(self, first: str, second: str) -> bool:
        """Whether the prose names one of two people a caption joins without
        the other — "Guinn testified" — and never calls them a firm."""
        pair = r"%s\s+(?:and|&)\s+%s" % (re.escape(first), re.escape(second))
        if re.search(r"(?:firm|partnership|company)\s+of\s+" + pair
                     + r"|" + pair + r",?\s+(?:Inc|Co|Corp|Ltd|LL[CP]|a\s+"
                     r"(?:firm|partnership|corporation))\b", self.text,
                     re.IGNORECASE):
            return False
        rest = re.sub(pair, " ", self.text)
        return any(re.search(
            r"(?<![\w'’.-])(?<!v\.\s)%s(?!\w)(?!\s+v\.)" % re.escape(who), rest)
            for who in (first, second))

    def full_uses(self, tokens: list[str]) -> int:
        """How often the prose names the party with every caption word."""
        return sum(1 for _ in self._uses(tokens))


_NONPERSON_CAPS = frozenset({
    "USA", "US", "U.S.", "FBI", "SEC", "IRS", "EPA", "NLRB", "FCC", "FTC",
    "CATV", "LLC", "LLP", "LLLP", "PLLC", "PLC", "LP", "PC", "PA",
    "KAISHA",
})


_INITIAL_RE = re.compile(r"[A-Z]\.")


def _given_name_shaped(token: str) -> bool:
    """Whether *token* reads as a given name set in ordinary case — known or
    not ("Markwayne", "DeShawn", "D'Andre", "Mary-Kate").  Two capitals
    together ("NBCUniversal") or a possessive ("McDonald's") is a brand's
    spelling, and a business or place word ("Tribune", "National",
    "American") opens a firm's name unless it is a given name as well."""
    return bool(
        re.fullmatch(r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’-]*[a-zà-öø-ÿ]", token)
        and not re.search(r"[A-ZÀ-ÖØ-Þ]{2}|['’]s$", token)
        and (_is_known_given_name(token) or not (
            _word_key(token) in _ORG_WORDS
            or _word_key(token) in _T6_WORDS
            or _word_key(token) in _CAPTION_ORDINARY_ENTITY_WORDS)))


def is_personal_all_caps_run(
    capitalized_tokens: list[str], dropped_tokens: list[str]
) -> bool:
    """Whether an all-caps run safely represents a person's surname.

    This supports mixed Scholar captions such as ``Brent BREWBAKER`` while
    explicitly rejecting entity initialisms in ``McDonald's USA``.
    *dropped_tokens* are the words ahead of the run.
    """
    # Do not gate this on the given-name dictionary: no static list can cover
    # every litigant.  Instead require a capitalized, name-shaped prefix and
    # prove that every retained caps token is surname-like rather than an
    # organizational descriptor such as USA, MEDIA, or COMPANY.
    dropped = list(dropped_tokens)
    if len(dropped) >= 2 and [t.rstrip(".").lower() for t in dropped[:2]] == [
        "the", "honorable"
    ]:
        dropped = dropped[2:]
    # "A." is an initial ("Markwayne A. MULLIN"); only a bare "A" is the
    # article.
    if any(token.rstrip(".").lower() in {"a", "an", "the"}
           and not _INITIAL_RE.fullmatch(token) for token in dropped):
        return False

    # Scholar sets a person's surname in capitals and the given names in
    # ordinary case ("Markwayne MULLIN"), but an entity's whole name in
    # capitals ("GRACE CHURCH").  So a party of two or three words whose last
    # alone is set so — after a given name, known or not, and perhaps a
    # middle name or initial — is a person even where the word lists doubt
    # it: a business noun that is a recorded surname as well is the surname
    # ("Markwayne A. CHURCH", "Dequarius LAW").  A word no one bears as a
    # surname ("CORPORATION", "SAVINGS") still names a firm.
    lone_surname = (
        len(capitalized_tokens) == 1
        and "." not in capitalized_tokens[0]
        and _word_key(capitalized_tokens[0]) in _census_names()[1]
        and 1 <= len(dropped) <= 2
        and all(_INITIAL_RE.fullmatch(t) or _given_name_shaped(t)
                for t in dropped)
        and any(_given_name_shaped(t) for t in dropped))

    names: list[str] = []
    for k, token in enumerate(capitalized_tokens):
        display = token.replace("’", "'").strip(",.")
        key = re.sub(r"[^A-Za-z]", "", display).lower()
        if (display in _NONPERSON_CAPS
                or (key in _ORG_WORDS and not lone_surname)
                # …a word that is a surname too, closing the run, is the
                # surname: "Oliver NORTH".
                or (key in _T6_WORDS and not lone_surname and not (
                    key in _SURNAME_T6_WORDS
                    and k == len(capitalized_tokens) - 1))
                # An abbreviation reads as all caps because its letters are
                # capitals, not because a reporter set a surname in capitals:
                # "R.R." is Railroad, "Ry." Railway, "Cent." Central.  The
                # word sets above hold only spelled-out forms, so without
                # this the abbreviation becomes the "surname" and the words
                # ahead of it are discarded as given names — "Long Island
                # R.R. Co." would cite as "R.R. Co.".
                or (key in _TABLE_ABBREVIATIONS and not lone_surname)
                # A dotted initialism ("L.I.", "B.&O.") is the same kind of
                # evidence even when no table lists it; a surname never
                # carries an internal period.
                or "." in display):
            return False
        names.append(token)

    return bool(names) and bool(dropped) and all(
        bool(re.fullmatch(
            r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’-]*|[A-Z]\."
            r"|(?i:Mr|Mrs|Ms|Miss|Dr|Hon)\.",
            token,
        ))
        for token in dropped
    )


_CAPS_ENTITY_SUFFIX_RE = re.compile(
    r"(?:inc|incorporated|l\.?l\.?c|l\.?l\.?p|l\.?p|ltd|ltda|p\.?l\.?c|"
    r"p\.?c|s\.?a|s\.?p\.?a|a\.?g|n\.?v|s\.?l|gmbh|co|corp|n\.?a)\.?",
    re.IGNORECASE,
)


# A generational suffix closing a personal name: "… McKELVEY III", "…, Jr.".
_GENERATIONAL_SUFFIX_RE = re.compile(
    r"(?:jr|sr|ii|iii|iv)\.?,?", re.IGNORECASE)

# A "Mc"/"Mac" surname as Scholar capitalizes it: "McKELVEY", "MacDONALD".
_MC_CAPS_SURNAME_RE = re.compile(r"Ma?c[A-Z][A-Z'’-]+[.,]?")


def _caps_name_token(token: str) -> bool:
    """Whether *token* is set in capitals the way Scholar marks a surname —
    wholly ("THOMAS", "O'CONNOR") or after a "Mc"/"Mac" ("McKELVEY"), whose
    small "c" keeps it from reading as upper case."""
    if len(token.strip(".,'")) <= 1 or _GENERATIONAL_SUFFIX_RE.fullmatch(token):
        return False  # "III" is capitals, but never anyone's surname
    return token.isupper() or bool(_MC_CAPS_SURNAME_RE.fullmatch(token))


def collapse_personal_all_caps_run(text: str) -> str:
    """Keep only an all-caps personal-name run in a mixed-case caption.

    Scholar commonly renders a person as ``Corrine Morgan THOMAS``.  Entity
    captions can look similar (``McDonald's USA, LLC``), so organizational
    words and initialisms must not serve as evidence of a surname.

    A generational suffix is no part of the surname and is dropped with the
    given names: "John William McKELVEY III" is McKelvey.  (Left in, the
    all-caps "III" was the only run it could find, and the case was cited
    as "State v. I.I.I.")
    """
    tokens = text.split()
    if (len(tokens) >= 2
            and _GENERATIONAL_SUFFIX_RE.fullmatch(tokens[-1])
            and any(_caps_name_token(t) for t in tokens[:-1])
            # A given name in ordinary case marks a person; a caption all
            # in capitals ("ACME FUND II") may be an entity numbering itself.
            and not all(_caps_name_token(t) for t in tokens[:-1])):
        tokens = tokens[:-1]
        tokens[-1] = tokens[-1].rstrip(",")
        text = " ".join(tokens)
    kept_flags = [
        _caps_name_token(token)
        or token == "&"
        or token.rstrip(".,").isdigit()
        or bool(_CAPS_ENTITY_SUFFIX_RE.fullmatch(token.rstrip(",")))
        for token in tokens
    ]
    kept = [token for token, keep in zip(tokens, kept_flags) if keep]
    namey = [
        token for token in kept
        if _caps_name_token(token)
        and not _CAPS_ENTITY_SUFFIX_RE.fullmatch(token.strip(",."))
    ]
    dropped = [token for token, keep in zip(tokens, kept_flags) if not keep]
    first_kept = next((i for i, keep in enumerate(kept_flags) if keep), len(tokens))
    if any(not keep for keep in kept_flags[first_kept + 1:]):
        return text
    # A firm keeps the given names and initials in its name (rule
    # 10.2.1(g)): "S. H. KRESS & CO." is S.H. Kress & Co. (Adickes v. S.H.
    # Kress & Co., 398 U.S. 144 (1970)), whose initials — capitals in any
    # caption — had read as a person's given names set in ordinary case.
    if any(token == "&" or _CAPS_ENTITY_SUFFIX_RE.fullmatch(token.rstrip(","))
           for token in kept):
        return text
    if (namey and len(kept) < len(tokens)
            and is_personal_all_caps_run(namey, dropped)):
        return " ".join(kept).strip(" ,;&")
    return text


# Rule 8(a): articles, conjunctions and prepositions of four or fewer
# letters stay in lowercase inside a name — "Letter of Request from the
# Crown Prosecution Serv."
_CAPTION_SMALL_WORDS = frozenset({
    "of", "the", "and", "v", "vs", "in", "re", "for", "on", "a", "an",
    "to", "by", "at", "as", "or", "ex", "rel", "et", "al", "de", "la",
    "from", "with", "into", "onto", "upon",
})
_CAPTION_KEEP_CAPS = frozenset({
    "LLC", "LLP", "LLLP", "PLLC", "PLC", "LP", "PC", "PA", "N.A.",
    "U.S.", "USA", "FBI", "SEC", "IRS", "EPA", "NLRB", "FCC", "FTC",
    "NAACP", "II", "III", "IV",
})

# Acronyms that litigants go by, which a caption printed in capitals
# cannot tell from words: "RENO v. ACLU" is Reno v. ACLU, never "Aclu".
# Each is pronounceable, so the vowelless-token rule below
# (_is_caps_acronym) cannot find it.  None may double as a word or a name
# in a caption — "ICE", "NOW", "CASA", "DOE" are left out — nor as a
# table abbreviation, as "INS." (Insurance) and "SEC." (Section) are.
_KNOWN_ACRONYMS = frozenset("""
AARP ABC ACLU AFL AFSCME AFT AIG AIPAC ASCAP ASPCA BMI BMW CEO CIO CNN
CBS ESPN FAA FBI FCC FDA FDIC FEC FEMA FERC FHA FHFA FNU FTC HBO HHS HMO
HUD IBM IBEW ICC II III IRS IV LNU LLC LLLP LLP LULAC MALDEF MCA MCI
MGM NAACP NARAL NASA NCAA NFIB NIFLA NLRB NOAA NRA NRC NYSUT OSHA PLC
PLLC RCA SBA SEIU SSA TSA TVA TV TWA UAW UFCW UPS USA USAA USCIS USDA
USPS USPTO
""".split())

# Stems that read as vowelless capitals without being acronyms: honorifics
# and name or address abbreviations whose period a caption dropped ("MR",
# "ST PAUL", "WM"), and the one common surname with no vowel ("Ng").
_NOT_ACRONYMS = frozenset({
    "mr", "mrs", "ms", "messrs", "dr", "jr", "sr", "st", "ste", "mt", "ft",
    "wm", "ng", "chng", "pl", "pt", "sq", "ln", "hq", "mtn", "pkg", "svc",
    "svcs", "bd", "ct", "rd", "blvd", "pkwy", "hwy", "cr", "cv", "pp",
})


def _is_caps_acronym(part: str, *, dotted: bool = False) -> bool:
    """Whether one word (or one piece of a hyphenated word: "AFL-CIO") set in
    capitals is an acronym, whose capitals are its spelling rather than
    typography.  A known acronym is one, and so is a word with no vowel
    ("NLRB", "CBS", "SBC", "TV") — nothing else is spelled without one —
    unless a period marks it an abbreviation ("MGMT.") or it is an
    honorific or a table abbreviation that lost its period ("MR", "CNTY")."""
    if part in _KNOWN_ACRONYMS:
        return True
    if (dotted or len(part) < 2 or not part.isalpha() or not part.isupper()
            or re.search(r"[AEIOUY]", part)):
        return False
    low = part.lower()
    return low not in _NOT_ACRONYMS and low not in _TABLE_ABBREVIATIONS


def _is_caps_code(part: str) -> bool:
    """Whether one word (or a piece of a hyphenated one) set in capitals is a
    code of letters and digits — "SD3", "3M", "B2B", "H2O" — whose capitals
    are its spelling, as no word's are.  An ordinal ("42ND", "1ST", "2D") is
    a number, and title-cases."""
    return bool(re.fullmatch(r"[A-Z0-9]+", part)
                and re.search(r"\d", part) and re.search(r"[A-Z]", part)
                and not re.fullmatch(r"\d+(?:ST|ND|RD|TH|D)", part))


def _restore_acronym_case(name: str) -> str:
    """Put back the capitals of acronyms a title-casing pass took away —
    "Reno v. Aclu", "McDonald's Usa, LLC", "Afl-cio", "Cnbc, Llc" — and of
    dotted initials it lowercased ("U.s.", "N.y.", "L.l.c.", "T.m.").  Acronyms are those :func:`_is_caps_acronym` accepts; a word
    carrying a period is left alone ("Cia.", "Mfg."), since that marks an
    abbreviation."""
    def acronym(m: re.Match) -> str:
        word = m.group(0)
        pieces = word.split("-")
        lowered = pieces[0].islower() and (
            m.string[m.start() - 1:m.start()] == "/"
            or any(p.isupper() for p in pieces[1:]))
        if ((pieces[0].istitle() or lowered)
                and all(p.islower() or p.istitle() or p.isupper()
                        for p in pieces[1:])
                and all(_is_caps_acronym(p.upper()) for p in pieces)):
            return word.upper()
        return word

    name = re.sub(
        r"(?<![\w'’&.-])[A-Za-z]+(?:-[A-Za-z]+)*(?![\w'’&.-])", acronym, name)
    # A code of letters and digits whose letters spell no word: "Sd3, LLC"
    # is SD3 (801 F.3d 412), "3m Co." 3M, "B2b" B2B — but "42nd", and "H2o"
    # whose letters could be a word's.
    name = re.sub(
        r"(?<![\w'’&.-])(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]+"
        r"(?![\w'’&.-])",
        lambda m: (m.group(0).upper()
                   if (_is_caps_code(m.group(0).upper())
                       and not re.search(r"[AEIOUYaeiouy]", m.group(0)))
                   else m.group(0)),
        name)
    # A firm's "&" initialism: "A&m Records" is A&M, "At&t" AT&T.
    name = re.sub(r"(?<![\w'’&.-])[A-Z][a-z]?&[A-Za-z]{1,2}(?![\w'’&.-])",
                  lambda m: m.group(0).upper(), name)
    return re.sub(r"(?<![\w'’.])[A-Z]\.(?:[a-z]\.)+",
                  lambda m: m.group(0).upper(), name)


def _capitalize_component(piece: str) -> str:
    """Capitalize a lowercased caption-word component, reaching the first
    letter through any opening quote or bracket — the old reports set an in
    rem vessel's name in quotation marks ('THE “SCOTLAND.”', 105 U.S. 24),
    and capitalizing the quote character itself would leave '“scotland.”'.
    A digit-led component ("42nd", "3rd") is an ordinal, not a name, and
    keeps its lowercased tail."""
    m = re.search(r"[0-9A-Za-z]", piece)
    if m and piece[m.start()].isalpha():
        i = m.start()
        return piece[:i] + piece[i].upper() + piece[i + 1:]
    return piece


_SLASH_CONNECTORS = frozenset({
    "a/k/a", "d/b/a", "f/k/a", "n/k/a", "c/o", "t/a", "w/o",
})


def normal_case_caption(text: str) -> str:
    """Normal-case the all-caps words in a case caption without damaging
    apostrophe or ``Mc`` surnames.

    Mixed-case words (including brands such as ``NBCUniversal``) pass through
    exactly as supplied.  When a source supplies only all caps, conventional
    forms such as ``O'BRIEN`` and ``MCFADDEN`` become ``O'Brien`` and
    ``McFadden``; truly unusual brand casing is later recoverable from the
    reporter's authoritative metadata.
    """
    # The earliest reports print the apostrophe as a turned comma, which
    # OCR renders U+2018 ("M‘INTOSH"): normalize it to the plain apostrophe
    # every downstream pattern understands.
    text = (text or "").replace("‘", "'")
    out: list[str] = []
    words = text.split()
    for i, word in enumerate(words):
        letters = [c for c in word if c.isalpha()]
        # Ordinary mixed case passes through, but a mostly-uppercase OCR form
        # such as McFADDEN is still an all-caps word for normalization purposes.
        if (not letters
                or (any(c.islower() for c in letters)
                    and sum(c.isupper() for c in letters) <= len(letters) // 2)):
            out.append(word)
            continue
        stripped = word.replace("’", "'").strip(".,;:()'\"“”")
        # An all-caps word containing "&" is a firm's initialism (AT&T,
        # A&M, S&P, H&R) — English words never carry one, so caps are safe.
        # The dotted-initialism check tolerates a final letter left bare by
        # the strip above ("L.L.C." arrives here as "L.L.C"), and the strip
        # takes a party list's semicolon too ("N.Y.;" is still N.Y.).  So
        # is an acronym, each piece of a hyphenated one ("AFL-CIO").
        dotted = word.rstrip(",;:)'\"”’").endswith(".")
        pieces = stripped.split("-")
        if (stripped in _CAPTION_KEEP_CAPS
                or "&" in stripped
                # …and so is one of single letters and slashes — "Novo
                # Nordisk A/S", "K/S", "S/A" — but for the connectors
                # written in lowercase ("D/B/A", "A/K/A", "C/O").
                or (re.fullmatch(r"[A-Z](?:/[A-Z])+", stripped)
                    and stripped.lower() not in _SLASH_CONNECTORS)
                or re.fullmatch(r"(?:[A-Z]\.)+[A-Z]?", stripped)
                # A lone letter rides along with an acronym ("R-II"), and a
                # number too ("WD-40", "FBL-585"); a code of letters and
                # digits is spelled so ("SD3, LLC", 801 F.3d 412).
                or (any(_is_caps_acronym(p, dotted=dotted) or _is_caps_code(p)
                        for p in pieces)
                    and all(_is_caps_acronym(p, dotted=dotted)
                            or _is_caps_code(p) or p.isdigit()
                            or re.fullmatch(r"[A-Z]", p) for p in pieces))):
            out.append(word)
            continue
        # A single dotted initial ("SAMUEL A. WORCESTER", "R. A. V.,
        # PETITIONER", "U. S. A., INC.") collides with the small-word list
        # ("a", "v") and must keep its capital.  A lone "V." is the versus
        # separator unless it continues a chain of initials — the article
        # "A" never prints a period, so the period is the initial's mark.
        if re.fullmatch(r"[A-Z]", stripped) and "." in word:
            # A capital "V." where the caption already has its lowercase
            # "v." is a middle initial too: "Beatrice V. Dittus v. Alan
            # Cranston" (Dittus v. Cranston, 53 Cal. 2d 284).
            if stripped != "V" or (
                i and re.fullmatch(
                    r"[A-Z]\.[,;]?", words[i - 1].replace("’", "'"))
            ) or any(w in ("v.", "vs.") for w in words):
                out.append(word)
                continue
        low = word.lower()
        if (i and low.strip(".,()'\"“”") in _CAPTION_SMALL_WORDS
                or stripped.lower() in _SLASH_CONNECTORS):
            out.append(low)     # "of", "the" — and "d/b/a", "c/o"
            continue

        # Capitalize each apostrophe/hyphen component independently so Python's
        # ordinary str.capitalize() does not produce O'brien — and each side
        # of a slash, a brand's "RE/MAX" being Re/Max (173 F.3d 995).  Then
        # apply the conventional internal capital after Mc.
        pieces = re.split(r"(['’/-])", low)
        fixed = "".join(
            _capitalize_component(piece) if j % 2 == 0 and piece else piece
            for j, piece in enumerate(pieces)
        )
        fixed = re.sub(r"((?:^|-)Mc)([a-z])",
                       lambda m: m.group(1) + m.group(2).upper(), fixed)
        # A caption set in capitals keeps a surname's own lowercase letters
        # — "DeCOTEAU", "MacDONALD", "DuPRE" — which say where its second
        # capital falls.
        inner = re.match(r"([A-Z][a-z]{1,2})[A-Z]{2}", word)
        if inner and fixed[:len(inner.group(1))] == inner.group(1):
            at = len(inner.group(1))
            fixed = fixed[:at] + fixed[at].upper() + fixed[at + 1:]
        # A possessive or plural 'S is not an O'Brien-style surname prefix:
        # WASSERMAN'S → Wasserman's, never Wasserman'S.
        fixed = re.sub(r"(['’])S(?=[^A-Za-z]*$)", r"\1s", fixed)
        # …nor is what a contraction ends in: COMM’N, COMM’RS, DEP’T.
        fixed = re.sub(r"(?<=[A-Za-z]{2})(['’])(N|Rs?|T|L|Y|X|Ns|Rx)"
                       r"(?=[^A-Za-z]*$)",
                       lambda m: m.group(1) + m.group(2).lower(), fixed)
        out.append(fixed)
    return " ".join(out)


def _caption_token_case_votes(
    tokens: list[str], cores: list[str], i: int, body_text: str,
) -> tuple[dict[str, int], bool]:
    """Return prose spellings for one caption token and whether they are
    unanchored.

    Keeping this evidence collection separate lets both local refinement and
    the external-fallback gate apply exactly the same reliability rules.
    """
    core = cores[i]
    votes: dict[str, int] = {}
    # A small word the caption sets in lowercase ("of", "the", "re") counts
    # the prose's lowercase uses for itself, so a sentence's opening "The" or
    # a heading's "OF" can't outvote them — while "Di re" still becomes the
    # "Di Re" the prose always writes.
    keep_lower = core.islower() and core in _CAPTION_SMALL_WORDS
    for j in (i - 1, i + 1):
        if not 0 <= j < len(tokens):
            continue
        nb = cores[j]
        if len(nb) < 2 or nb.lower() in ("v", "vs"):
            continue
        # The caption may abbreviate what the prose spells out
        # ("Corp." / "Corporation"): let the anchor run on in lowercase.
        nb_pat = re.escape(nb) + r"[a-z]*"
        if j < i:
            pat = re.compile(
                r"\b(%s)[\W_]{1,3}(%s)\b" % (nb_pat, re.escape(core)),
                re.IGNORECASE)
            g_tok, g_nb = 2, 1
        else:
            pat = re.compile(
                r"\b(%s)[\W_]{1,3}(%s)\b" % (re.escape(core), nb_pat),
                re.IGNORECASE)
            g_tok, g_nb = 1, 2
        for m in pat.finditer(body_text):
            if not re.search(r"[a-z]", m.group(g_nb)) and not (
                    # …unless the neighbor is an initialism the caption
                    # keeps too, in the run of a sentence: "executives at FCA
                    # US, LLC and its parent" (Gen. Motors, LLC v. FCA US,
                    # LLC, 44 F.4th 548).
                    cores[j].isupper() and len(cores[j]) >= 2
                    and _in_running_prose(body_text, m.start(), m.end())):
                continue  # all-caps context: no casing signal
            spelling = m.group(g_tok)
            if (keep_lower or not spelling.islower()) and not _caps_typography(
                    spelling, body_text, m.start(g_tok)):
                votes[spelling] = votes.get(spelling, 0) + 1
    unanchored = not votes
    if unanchored:
        for m in re.finditer(r"\b%s\b" % re.escape(core), body_text,
                             re.IGNORECASE):
            spelling = m.group(0)
            if (keep_lower or not spelling.islower()) and not _caps_typography(
                    spelling, body_text, m.start()):
                votes[spelling] = votes.get(spelling, 0) + 1
    # A word the prose also writes in lowercase is a word, whatever a
    # heading or a caption sets in capitals: "Jovan WILL" is Mr. Will.
    if len(core) >= 3 and any(v.isupper() for v in votes) and re.search(
            r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(core.lower()),
            body_text):
        votes = {v: n for v, n in votes.items() if not v.isupper()}
    return votes, unanchored


def _in_running_prose(body_text: str, start: int, end: int) -> bool:
    """Whether ``body_text[start:end]`` stands in a sentence — a lowercase
    word just before it on its line, or just after it — rather than in a
    heading or a caption, which set everything in capitals."""
    line_start = body_text.rfind("\n", 0, start) + 1
    before = _PROSE_BEFORE_RE.search(body_text[line_start:start])
    if before and before.group(1).islower():
        return True
    after = _PROSE_AFTER_RE.match(body_text[end:end + 40])
    return bool(after and after.group(1).islower())


def _caps_typography(spelling: str, body_text: str, start: int) -> bool:
    """Whether a capitalized occurrence is a surname Scholar set in capitals
    after the given names ("David KING", "Corrine Morgan THOMAS", "John Q.
    SMITH") — typography, not an acronym's spelling."""
    # "McCARTHY", "DeCOTEAU": capitals, but for a prefix that keeps its own.
    if re.fullmatch(r"[A-Z][a-z]{1,2}[A-Z]{3,}", spelling):
        return True
    if len(spelling) < 2 or not spelling.isupper():
        return False
    # So are the capitals of a page's running head, "PITCHFORD v. CAIN", with
    # both its parties set in them.  (An agency's are its own wherever it is
    # named, and tell nothing of the other's: "End Citizens United PAC v.
    # FEC".)
    other = (re.search(r"\b([A-Z][A-Z'’]+)[.,]*\s+v\.\s+$",
                       body_text[max(0, start - 40):start])
             or re.match(r"\s+v\.\s+([A-Z][A-Z'’]+)\b",
                         body_text[start + len(spelling):][:40]))
    if other and other.group(1) not in _NONPERSON_CAPS | set(
            _WIDELY_RECOGNIZED_INITIALS_RAW):
        return True
    prev = _PREV_WORD_RE.search(body_text[max(0, start - 40):start])
    if not prev:
        return False
    word = prev.group(1)
    return bool(re.fullmatch(r"[A-Z]", word)) or (
        word[:1].isupper() and not word.isupper()
        and _is_known_given_name(word))


def _defined_acronym(spelling: str, body_text: str) -> bool:
    """Whether the opinion defines *spelling* as an acronym — "National
    Institute of Family and Life Advocates (NIFLA)", "(hereinafter
    “NYSUT”)" — which no surname set in capitals ever is."""
    return bool(re.search(
        r"\(\s*(?:hereinafter\s+)?[“\"']?%s[”\"']?\s*\)" % re.escape(spelling),
        body_text or ""))


_PROSE_BEFORE_RE = re.compile(r"(?:^|[ \t])([A-Za-z]+)[ \t]+$")
_PROSE_AFTER_RE = re.compile(r"^(?:['’]s)?[,;:]?[ \t]+([A-Za-z]+)")


def _initialism_in_prose(spelling: str, body_text: str) -> bool:
    """Whether the opinion writes *spelling* — all capitals — only in the
    run of its prose, where the capitals are the word's own.

    "…grants to KQED and other media greater access to the Santa Rita Jail"
    is the one place KQED, Inc. v. Houchins, 546 F.2d 284 (9th Cir. 1976),
    names the station outside its caption: between ordinary words (a
    lowercase word just before it on the line, mixed case after), which a
    heading, a byline ("JOHNSON, Circuit Judge") or the caption itself never
    is.  A name is not taken this way — some opinions set a party's surname in
    capitals as they go ("denied ROE's motion") — so a word the Census name
    files record, as a given name or a surname, still needs the repeated
    evidence."""
    if not body_text or not spelling.isupper():
        return False
    key = spelling.lower()
    given, surnames, _mostly_given = _census_names()
    if key in given or key in surnames or key in _GIVEN_NAMES:
        return False
    found = False
    for m in re.finditer(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(spelling),
                         body_text):
        line_start = body_text.rfind("\n", 0, m.start()) + 1
        before = _PROSE_BEFORE_RE.search(body_text[line_start:m.start()])
        line_end = body_text.find("\n", m.end())
        after = _PROSE_AFTER_RE.match(
            body_text[m.end():line_end if line_end >= 0 else None])
        if not (before and before.group(1).islower()
                and after and re.search(r"[a-z]", after.group(1))):
            return False
        found = True
    return found


def _caps_in_running_prose(spelling: str, body_text: str) -> bool:
    """Whether the opinion writes *spelling*, all capitals, in the run of its
    sentences again and again — "petitioner CBOCS West, Inc.", "rejecting
    CBOCS’ argument" in CBOCS West, Inc. v. Humphries, 553 U.S. 442 (2008) —
    which makes the capitals the name's own spelling, long as it is.

    An occurrence counts when an ordinary lowercase word stands just before
    it on its line: a caption, a running head or a heading is set in
    capitals throughout and never does.  Unlike :func:`_initialism_in_prose`
    the word may appear outside the prose too (the scan's running heads
    repeat the caption on every page), so it must appear in the prose at
    least twice.  A name the Census files record is never taken this way: an
    opinion can set a party's surname in capitals as it goes ("denied ROE's
    motion", "SMITH argues")."""
    if not body_text or not spelling.isupper():
        return False
    key = spelling.lower()
    given, surnames, _mostly_given = _census_names()
    if key in given or key in surnames or key in _GIVEN_NAMES:
        return False
    in_prose = 0
    for m in re.finditer(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(spelling),
                         body_text):
        line_start = body_text.rfind("\n", 0, m.start()) + 1
        before = _PROSE_BEFORE_RE.search(body_text[line_start:m.start()])
        if before and before.group(1).islower():
            in_prose += 1
            if in_prose >= 2:
                return True
    return False


def _reliable_caption_spelling(
    core: str, votes: dict[str, int], unanchored: bool, body_text: str = "",
) -> str:
    """The spelling supported strongly enough to use, or an empty string."""
    if not votes:
        return ""
    # A tie goes to the spelling the opinion writes more often anywhere —
    # "HCTEC Partners" once and "HCTec Partners" once, but "HCTec" 161 times
    # (HCTec Partners, LLC v. Crawford, 676 S.W.3d 619) — and then to mixed
    # case over the capitals a heading sets.
    def everywhere(spelling: str) -> int:
        return len(re.findall(r"(?<![A-Za-z])%s(?![A-Za-z])"
                              % re.escape(spelling), body_text or ""))
    top = max(votes.values())
    tied = [s for s in votes if votes[s] == top]
    best = (max(tied, key=lambda s: (everywhere(s), not s.isupper()))
            if len(tied) > 1 else tied[0])
    cur = votes.get(core, 0)
    if best != core and votes[best] <= cur:
        best = core
    if best.isupper():
        # Long caps are typography, not acronym spelling — unless the
        # opinion defines the acronym ("… Advocates (NIFLA)") or writes it
        # so in its sentences ("rejecting CBOCS’ argument").
        if len(core) > 4 and not (_defined_acronym(best, body_text)
                                  or _caps_in_running_prose(best, body_text)):
            return ""
        # Fewer times than that will do when the prose writes it no other
        # way and names it in a parenthesis — "Opposition to Application in
        # No. 24A884 (CASA)", the only places Trump v. CASA, Inc., 145 S. Ct.
        # 2540 (2025), names CASA — or in the run of a sentence.
        if unanchored and (votes[best] < 3 or votes[best] <= 2 * cur) and not (
                cur == 0 and len(votes) == 1
                and (_defined_acronym(best, body_text)
                     or _initialism_in_prose(best, body_text))):
            return ""
        # One occurrence is enough when an adjacent caption word anchors it
        # in ordinary mixed-case prose ("GMAC Mortgage").  The stricter
        # repeated-evidence rule remains for bare occurrences, where an
        # opinion's small-caps treatment of a surname could look identical.
    elif unanchored and votes[best] < 2:
        return ""
    return best


def _hyphens_restored(name: str, body_text: str) -> str:
    """*name* with a hyphen its caption lost at a line's end put back, where
    the opinion writes the word only with one: "AMERICANARAB
    ANTI-DISCRIMINATION COMMITTEE" (525 U.S. 471) is American-Arab."""
    for word in re.findall(r"(?<![\w'’-])[A-Z][a-z]{8,}(?![\w'’-])", name):
        if re.search(r"\b%s\b" % word, body_text, re.IGNORECASE):
            continue
        for m in re.finditer(r"\b([A-Z][a-z]+(?:an|ese|ish))-([A-Z][a-z]{2,})\b",
                             body_text):
            if (m.group(1) + m.group(2)).lower() == word.lower():
                name = name.replace(word, m.group())
                break
    return name


def refine_caption_case(name: str, body_text: str) -> str:
    """Correct title-casing guesses for an all-caps caption by consulting
    the opinion's own mixed-case prose.

    An all-caps caption destroys the case information: "US DOMINION, INC.
    v. BYRNE" title-cases to "Us Dominion…" because nothing in the caption
    says whether US is the word (Toys R Us) or an initialism (US Dominion).
    The body settles it — the parties are named in ordinary prose
    ("Plaintiffs US Dominion, Inc. …").  Each purely alphabetic caption
    token is searched in *body_text*, preferably anchored to an adjacent
    caption token (so the lookup finds this party, not a stray "us"
    elsewhere); the anchor may continue in lowercase, so the caption's
    "Corp." still matches the body's "Corporation".  A token with no
    anchored evidence — a single-word party such as "IBM v. …" — falls
    back to unanchored occurrences under stricter thresholds.  A body
    spelling that outvotes the guess is adopted.  Guards:

      * a match whose anchoring neighbor has no lowercase letter (an
        all-caps heading, or the caption itself) carries no casing signal
        and is ignored;
      * an all-lowercase spelling is never adopted — prose legitimately
        lowercases articles ("the Boeing Company") that a caption keeps;
      * an ALL-CAPS spelling is adopted only for initialism-length tokens.
        One occurrence suffices when a mixed-case adjacent party-name word
        anchors it; otherwise repeated evidence is required because opinions
        may set party surnames in caps.
    """
    if not name or not body_text:
        return name
    if len(name.split()) < 2:
        return name
    name = _hyphens_restored(name, body_text)
    # Each word of a caption is weighed on its own, and so is each piece of
    # a hyphenated one ("Afl-cio", "Pena-irala"), its neighbors being the
    # pieces beside it — a number among them too: "Barge Fbl-585" (364 U.S.
    # 19) is the opinion's "FBL-585", which, weighed whole, no prose could
    # spell, as no word of letters alone.
    tokens: list[str] = []
    joins: list[str] = []      # what follows each piece: " ", "-" or ""
    for word in name.split():
        stem = word.strip(".,;:()'\"“”")
        if (re.fullmatch(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+", stem)
                and re.search(r"[A-Za-z]", stem)):
            lead = word[:word.index(stem)]
            tail = word[word.index(stem) + len(stem):]
            pieces = stem.split("-")
            pieces[0] = lead + pieces[0]
            pieces[-1] += tail
            tokens.extend(pieces)
            joins.extend(["-"] * (len(pieces) - 1) + [" "])
        else:
            tokens.append(word)
            joins.append(" ")
    cores = [re.sub(r"[^A-Za-z]", "", t) for t in tokens]
    # A word of letters and digits is weighed whole: "Sd3, LLC" is the
    # opinion's "SD3" (SD3, LLC v. Black & Decker (U.S.) Inc., 801 F.3d 412
    # (4th Cir. 2015)), which no prose spells as letters alone.
    for i, tok in enumerate(tokens):
        stem = tok.strip(".,;:()'\"“”")
        if (re.fullmatch(r"[A-Za-z0-9]+", stem) and re.search(r"\d", stem)
                and re.search(r"[A-Za-z]", stem)
                and not re.fullmatch(r"\d+(?:st|nd|rd|th|d)", stem,
                                     re.IGNORECASE)):
            cores[i] = stem
        # So is a word with a period inside it, a web address's: "Pls.com,
        # LLC" is the opinion's "PLS.com" (32 F.4th 824).
        elif re.fullmatch(r"[A-Za-z]{2,}(?:\.[A-Za-z]{2,})+", stem):
            cores[i] = stem
    for i, tok in enumerate(tokens):
        core = cores[i]
        stem = tok.strip(".,;:()'\"“”")
        if (len(core) < 2 or core.lower() in ("v", "vs")
                or not (stem.isalpha() or stem == core)):
            continue
        # A table abbreviation keeps its own spelling: the prose's "LA" or
        # "INC." never makes "La." or "Inc." capitals.
        if (tok.rstrip(",;:)'\"”").endswith(".")
                and core.lower() in _TABLE_ABBREVIATIONS):
            continue
        votes, unanchored = _caption_token_case_votes(
            tokens, cores, i, body_text)
        best = _reliable_caption_spelling(core, votes, unanchored, body_text)
        if best and best != core:
            tokens[i] = tok.replace(core, best)
    return "".join(t + j for t, j in zip(tokens, joins)).rstrip()


_HISTORICAL_BANK_WRAPPER_RE = re.compile(
    r"^(?:the\s+)?(?:president|governor)\s*,?\s+"
    r"(?:directors?|dirs?\.?|trustees?)\s*,?\s+"
    r"(?:and|&)\s+(?:company|co\.?|corporation)\s+of\s+"
    r"(?P<entity>(?:the\s+)?bank\s+of\s+.+?)"
    r"(?:,\s*(?:appellants?|appellees?|petitioners?|respondents?|"
    r"plaintiffs?|defendants?)\.?)?$",
    re.IGNORECASE,
)


def simplify_historical_entity_caption(name: str, body_text: str) -> str:
    """Remove a charter-era corporate wrapper when the opinion proves the
    embedded institution is the party's working name.

    Early reports sometimes style a bank as ``President, Directors, and
    Company of the Bank of ...`` even though the opinion itself repeatedly
    calls the litigant ``Bank of ...``.  This is not a metadata substitution:
    the shorter entity must occur inside the caption and must also appear at
    least twice in the opinion's own mixed-case prose.  Other formal names
    (for example, ``President and Fellows of Harvard College``) and a wrapper
    lacking that internal evidence pass through unchanged.
    """
    if not name or not body_text:
        return name

    sides = _V_SPLIT_RE.split(name, maxsplit=1)
    changed = False
    for i, side in enumerate(sides):
        m = _HISTORICAL_BANK_WRAPPER_RE.fullmatch(side.strip(" ,.;"))
        if not m:
            continue
        entity = re.sub(r"^the\s+", "", m.group("entity"),
                        flags=re.IGNORECASE).strip(" ,.;")
        if not entity:
            continue
        pattern = re.compile(
            r"\b" + r"\s+".join(re.escape(w) for w in entity.split()) + r"\b",
            re.IGNORECASE,
        )
        evidence = [match.group(0) for match in pattern.finditer(body_text)]
        evidence = [text for text in evidence
                    if any(c.islower() for c in text)
                    and text[:1].isupper()]
        if len(evidence) < 2:
            continue
        # Retain the caption's words and punctuation; the opinion supplies
        # only confirmation that the embedded entity is independently used.
        entity = _lowercase_small_words(entity[:1].upper() + entity[1:])
        sides[i] = entity
        changed = True
    return " v. ".join(sides) if changed else name


_CAPTION_ENTITY_MARKERS = frozenset({
    "association", "associates", "authority", "bank", "board", "company",
    "co", "communications", "corp", "corporation", "enterprises",
    "foundation", "group", "holdings", "hospital", "inc", "industries",
    "insurance", "limited", "llc", "llp", "lp", "media", "mortgage",
    "network", "partners", "plc", "products", "services", "systems",
    "technologies", "technology", "trust", "university",
})
_CAPTION_ORDINARY_ENTITY_WORDS = _CAPTION_ENTITY_MARKERS | frozenset({
    "american", "central", "city", "county", "department", "east",
    "eastern", "federal", "first", "general", "health", "international",
    "medical", "mutual", "national", "new", "north", "northeast",
    "northern", "northwest", "public", "resources", "school", "south",
    "southeast", "southern", "southwest", "state", "states", "the",
    "united", "west", "western",
})


def caption_case_reference_tokens(name: str, body_text: str) -> tuple[str, ...]:
    """Return entity-name tokens whose capitalization remains unresolved.

    The fallback is intentionally narrow: a token must have been reduced to
    ordinary title case, look like an organization-specific word, and lack
    reliable mixed-case evidence in the opinion itself.  Ordinary party names
    therefore do not cause an external lookup merely because the caption was
    printed in capitals.
    """
    tokens = name.split()
    cores = [re.sub(r"[^A-Za-z]", "", t) for t in tokens]
    result: list[str] = []
    start = 0
    parties: list[range] = []
    for i, core in enumerate(cores):
        if core.lower() in ("v", "vs"):
            parties.append(range(start, i))
            start = i + 1
    parties.append(range(start, len(tokens)))

    for party in parties:
        party_words = {cores[i].lower() for i in party if cores[i]}
        entity_context = bool(party_words & _CAPTION_ENTITY_MARKERS)
        for i in party:
            core = cores[i]
            low = core.lower()
            if (len(core) < 5 or not core[:1].isupper()
                    or not core[1:].islower()
                    or not tokens[i].strip(".,;:()'\"“”").isalpha()
                    or low in _CAPTION_ORDINARY_ENTITY_WORDS):
                continue
            # A long apparent compound containing an organization word (as
            # in Nbcuniversal) is entity-like even when no suffix survived.
            compound_entity = len(core) >= 8 and any(
                marker in low[2:] for marker in (
                    "media", "network", "systems", "tech", "universal",
                    "global", "communications", "entertainment",
                )
            )
            if not (entity_context or compound_entity):
                continue
            votes, unanchored = _caption_token_case_votes(
                tokens, cores, i, body_text or "")
            if _reliable_caption_spelling(core, votes, unanchored,
                                          body_text or ""):
                continue
            if low not in result:
                result.append(low)
    return tuple(result)


def apply_caption_case_reference(
    name: str, reference_name: str, unresolved: tuple[str, ...],
) -> str:
    """Copy casing for unresolved *existing* words from a reference caption.

    This cannot substitute a case name: only case-insensitively identical
    tokens are changed, so words, punctuation, party order, and caption length
    remain those derived from the opinion.
    """
    wanted = set(unresolved)
    if not name or not reference_name or not wanted:
        return name
    words = list(re.finditer(r"[A-Za-z]+", reference_name))

    def mixed(word: str) -> bool:
        return word[:1].isupper() and any(ch.islower() for ch in word[1:])

    spellings: dict[str, set[str]] = {}
    for k, m in enumerate(words):
        spelling = m.group(0)
        key = spelling.lower()
        if key not in wanted or spelling.islower():
            continue
        # Long ALL-CAPS words in metadata may be display typography rather
        # than an entity's spelling: a caption set in capitals throughout
        # ("In re NATIONAL PRESCRIPTION OPIATE LITIGATION").  Mixed case is
        # the useful brand signal — and so is one word in capitals among
        # mixed-case ones ("CBOCS West, Inc."), unless it is a name.
        if spelling.isupper() and len(spelling) > 4:
            beside = [words[j].group(0) for j in (k - 1, k + 1)
                      if 0 <= j < len(words)]
            given, surnames, _mostly_given = _census_names()
            if (not any(mixed(w) for w in beside)
                    or key in given or key in surnames):
                continue
        spellings.setdefault(key, set()).add(spelling)
    donors = {
        key: next(iter(values)) for key, values in spellings.items()
        if len(values) == 1
    }
    if not donors:
        return name
    return re.sub(
        r"[A-Za-z]+",
        lambda m: donors.get(m.group(0).lower(), m.group(0)),
        name,
    )


def courtlistener_case_name(record: dict) -> str:
    """Return CourtListener's best case-name field without changing its case.

    API endpoints use different key styles.  The abbreviated name is preferred
    because it is closest to the form needed for a citation; the full caption
    remains a fallback.  Callers that use this metadata for matching need the
    source spelling preserved even though it must not replace an opened
    opinion's own caption.
    """
    if not isinstance(record, dict):
        return ""
    for key in ("case_name", "caseName", "case_name_full", "caseNameFull"):
        value = re.sub(r"<[^>]+>", "", str(record.get(key) or ""))
        value = re.sub(r"\s+", " ", value).strip()
        if value:
            return value
    return ""

def _plural(word: str, abbr: str) -> tuple[str, str] | None:
    """Derive the plural entry per T6 ("add s"), or None when the
    abbreviation is an initialism or compass point that takes no plural."""
    if abbr.count(".") > 1 or len(abbr.rstrip(".")) <= 1 or abbr == "&":
        return None
    if word.endswith("y"):
        pword = word[:-1] + "ies"
    elif word.endswith(("s", "x", "ch", "sh")):
        pword = word + "es"
    else:
        pword = word + "s"
    if abbr.endswith("s."):
        pabbr = abbr    # already a plural's: Couns., Sess., Indus.
    elif abbr.endswith("."):
        pabbr = abbr[:-1] + "s."
    else:
        pabbr = abbr + "s"
    return pword, pabbr


# T6 words that are also common surnames, read as the surname when they
# close a person's name ("Oliver North", "Della Street", "Glenn English")
# — given names and all, the name cites by that surname alone (rule
# 10.2.1(g)), and a party named by one word is never abbreviated.
_SURNAME_T6_WORDS = frozenset({
    "english", "justice", "law", "mechanic", "north", "person", "persons",
    "record", "street", "week", "weekly", "west",
})


def _possessives(words: dict[str, str]) -> dict[str, str]:
    """The possessive of each of *words*, the abbreviation taking the same
    ending the word does (Indigo T11): "Employer's" -> "Emp.'s", "Teachers'"
    -> "Tchrs.'".  Not of a word that is a surname as often ("West's"), nor
    of one whose abbreviation has an apostrophe or is an initial already."""
    plurals = {p[0] for w, a in _T6_SINGULAR.items() if (p := _plural(w, a))}
    return {
        word + end: abbr + end for word, abbr in words.items()
        if "'" not in word + abbr and len(abbr) > 2
        and word not in _SURNAME_T6_WORDS - {"mechanic"}
        for end in ("'" if word in plurals or word in _T6_PLURAL else "'s",)
        if word + end not in words}


def _build_word_map() -> dict[str, str]:
    words = dict(_T6_SINGULAR)
    for w, a in _T6_SINGULAR.items():
        p = _plural(w, a)
        if p and p[0] not in words and p[0] not in _T6_PLURAL:
            words[p[0]] = p[1]
    words.update(_T6_PLURAL)
    words.update(_possessives(words))
    words.update(_T10_WORDS)
    words.update(_T10_CITY_WORDS)
    # "Weeks" in a party's name is all but always a surname, never Week's
    # plural: Weeks v. United States, 232 U.S. 383; Weeks Marine, Inc.
    del words["weeks"]
    return words


_WORD_MAP = _build_word_map()

# A party named by one word keeps it whole ("West v. Atkins", "Street v.
# New York") — except the Commissioner of Internal Revenue, whom the
# Bluebook itself cites "Comm'r" (Comm'r v. Glenshaw Glass Co., 348 U.S.
# 426 (1955)).
_ONE_WORD_PARTIES_ABBREVIATED = frozenset({"commissioner"})

# T6 words signal an organization, blocking given-name dropping ("George
# Washington University").  T10 place names are excluded from that signal:
# they double as given names and surnames far too often (Virginia, Georgia,
# Houston).
_T6_WORDS = (frozenset(_WORD_MAP) - frozenset(_T10_WORDS)
             - frozenset(_T10_CITY_WORDS))

# The same tables read from the other side: the *abbreviated* forms the tables
# produce ("R.R.", "Ry.", "Cent.", "N.Y."), keyed like a caption token.  A
# source that already abbreviated a party writes those instead of the
# spelled-out words above, and they are organizational or geographic
# descriptors just the same — which matters wherever a rule asks whether a
# token could be a party's own name.
_TABLE_ABBREVIATIONS = frozenset(
    re.sub(r"[^A-Za-z]", "", _abbr).lower() for _abbr in _WORD_MAP.values()
)
# …of which T6's alone are organizational: "Dep't", "Bd.", "Comm'n".
_T6_ABBREVIATION_KEYS = frozenset(
    re.sub(r"[^A-Za-z]", "", _abbr).lower()
    for _word, _abbr in _WORD_MAP.items() if _word in _T6_WORDS
)

# A token is a run of letters with internal apostrophes/periods, so already-
# abbreviated forms ("Ass'n", "Inc.") come through as single tokens that miss
# the table and pass unchanged, and possessives ("Teachers'") as tokens too.
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’.]*")

_PHRASE_RE = re.compile(
    r"\b(" + "|".join(p.replace(" ", r"\s+")
                      for p, _ in _PHRASES + _T10_CITY_PHRASES) + r")\b",
    re.IGNORECASE,
)
_PHRASE_MAP = {p: a for p, a in _PHRASES + _T10_CITY_PHRASES}

# A case name in a textual sentence abbreviates only widely known acronyms
# (rule 6.1(b)) and these eight words (rule 10.2.1(c)); tables T6 and T10 are
# for citations alone (rule 10.2.2).  "Corporate", "Companies" and the like
# are written out.  Set while abbreviate_case_name(…, textual=True) runs.
_TEXTUAL_WORD_MAP = {
    "and": "&", "association": "Ass'n", "brothers": "Bros.",
    "company": "Co.", "corporation": "Corp.", "incorporated": "Inc.",
    "limited": "Ltd.", "number": "No.",
}
_TEXTUAL = contextvars.ContextVar("bluebook_textual", default=False)

_ET_AL_RE = re.compile(r",?\s+et\s+als?\.?\s*$", re.IGNORECASE)
_V_SPLIT_RE = re.compile(r"\s+vs?\.\s+")

# A parenthesized cross-reference to the underlying case — Alabama-style
# certiorari captions read "Ex parte MURPHY. (Re Murphy v. State)." — names
# a different case and is no part of this one's name.
_RELATED_CASE_NOTE_RE = re.compile(
    r"\s*\(\s*(?:in\s+)?re[:.\s][^()]*\)[.,;]?", re.IGNORECASE)


# The bankruptcy a dispute between parties arose in, set after their names:
# "Penrod v. Arone (In re Penrod)".
_IN_MATTER_RE = re.compile(
    r"(?P<case>\S.*?\sv\.\s+\S.*?),?\s*\((?P<matter>(?:in\s+re|(?:in\s+the\s+)?"
    r"matter\s+of)\b(?:(?!\sv\.\s)[^()]|\([^()]*\))+)\)\s*[.,;]?\s*",
    re.IGNORECASE)
# …or set ahead of them, as the caption has it: "In re Richard J. PENROD,
# Debtor. Richard J. PENROD, Movant, v. Frank A. ARONE, Respondent".
_BANKRUPT_FIRST_RE = re.compile(
    r"(?P<matter>(?:in\s+re|(?:in\s+the\s+)?matter\s+of)\b(?:(?!\sv\.\s).)+?"
    r"[\s,(](?-i:(?:Reorganized\s+|REORGANIZED\s+)?(?:Debtor|Bankrupt|DEBTOR|"
    r"BANKRUPT)(?:s|S|\(s\)|\(S\))?)(?:[\s-]+in[\s-]+possession)?)\)?"
    r"\s*[.,;:]*\s*(?:<br\s*/?>\s*)*"
    r"(?P<case>(?:(?-i:[A-Z0-9“\"])|in\s+(?:re|the\s+matter)\b)"
    r".*?\sv\.\s+\S.*)", re.IGNORECASE)


def case_and_matter(name: str) -> tuple[str, str]:
    """The case between parties a *name* or a caption has, and the bankruptcy
    it is part of, however the two are set: "Penrod v. Arone (In re Penrod)"
    is ("Penrod v. Arone", "In re Penrod").  Rule 10.2.1(a) cites the
    parties' names first and the bankruptcy's in parentheses after them, as
    the courts do.  (*name*, "") for a name with only the one."""
    text = re.sub(r"\s+", " ", name or "").strip()
    if not re.search(r"\b(?:re|matter)\b", text, re.IGNORECASE):
        return name, ""
    m = _IN_MATTER_RE.fullmatch(text)
    if m and not _PROCEDURAL_PREFIX_RE.match(text):
        return m["case"], m["matter"]
    m = _BANKRUPT_FIRST_RE.fullmatch(text)
    if not m:
        return name, ""
    matter, case = m["matter"], m["case"]
    # Several bankruptcies heard together, and the first is the matter: "In
    # the Matter of DANIELE LAUNDRIES, INC., Debtor. in the Matter of DANIELE
    # LINEN SUPPLY, INC., Debtor. BEST MANUFACTURING, INC. …".
    while (again := _BANKRUPT_FIRST_RE.fullmatch(case)):
        case = again["case"]
    if _PROCEDURAL_PREFIX_RE.match(case):
        return name, ""
    return case, matter


# A certified question's caption leads with the court that certified it:
# "CERTIFICATION FROM THE UNITED STATES DISTRICT COURT FOR THE WESTERN
# DISTRICT OF WASHINGTON IN MICHAEL O. BRADLEY, ET AL, Plaintiffs, v. …".
# The case is the one named after "in" (Bradley v. Am. Smelting & Refin. Co.,
# 104 Wash. 2d 677).  Taken only when an adversary caption follows, so the
# cut can never leave a caption with no parties.
_CERTIFICATION_PREAMBLE_RE = re.compile(
    r"^\s*(?:(?:on|upon)\s+)?"
    r"(?:certification|certified\s+questions?|questions?\s+certified)"
    r"\b[^()]{0,200}?\s+in\s*[:,]?\s+(?=\S.*\s(?:v|vs)\.\s)",
    re.IGNORECASE | re.DOTALL,
)


def strip_certification_preamble(text: str) -> str:
    """Drop a certified question's "Certification from <court> in" lead,
    leaving the case's own caption; others pass through unchanged."""
    return _CERTIFICATION_PREAMBLE_RE.sub("", text or "", count=1)


def strip_related_case_note(text: str) -> str:
    """Remove a "(Re <underlying case>)" caption cross-reference, leaving
    the case's own name: "Ex parte MURPHY. (Re Murphy v. State)." ->
    "Ex parte MURPHY.".  A certified question's "Certification from <court>
    in" lead goes too (:func:`strip_certification_preamble`).  Captions
    without either pass through unchanged."""
    text = strip_certification_preamble(text or "")
    return _RELATED_CASE_NOTE_RE.sub("", text).strip()


# Abbreviations whose period never ends a listed case: honorifics,
# geography ("St. Paul"), and mid-name business words ("Marine Ins. Co.").
# "al" is deliberately absent — "…, et al." routinely closes the first case.
_CUT_NEVER_ENDS = frozenset({
    "st", "ste", "mt", "ft", "mr", "mrs", "ms", "dr", "hon", "rev",
    "sgt", "lt", "capt", "col", "gen", "jr", "sr", "ins", "mfg",
    "no", "nos",
    # Given names as the older reports abbreviate them, which end a party's
    # name mid-caption and never a case ("The Wm. The Fourth" is one ship,
    # "Wm. Smith & Co." one firm).
    "wm", "geo", "chas", "jas", "thos", "robt", "benj", "saml",
})
# Entity designators that usually *close* a party name — the period after
# one is a case boundary ("… v. LUXSHARE, LTD. AlixPartners, LLP, et al.,
# Petitioners v. …" in ZF Automotive) unless the name visibly continues
# ("Acme Co. of America", "INS. CO. OF HARTFORD").
_CUT_ENTITY_ENDS = frozenset({
    "co", "cos", "corp", "inc", "ltd", "bros", "llc", "llp", "lp",
    "lllp", "plc", "pllc", "pc", "na", "sa", "ag", "nv", "ry", "rr",
})
_NAME_CONTINUATIONS = frozenset({
    "of", "the", "and", "for", "in", "de", "la", "du", "von", "van",
    "a", "an", "d",
})

# Firm-name tail words beyond _APPOSITIVE_ENTITY_TERMS: a conjoined name
# ending in one of these is a single business, not a party list ("New York
# & Cuba Mail Steamship Co.", "Baltimore & Ohio Railroad").
_FIRM_TAIL_WORDS = frozenset({
    "ry", "rr", "railroad", "railway", "steamship", "ss", "insurance",
    "ins", "telegraph", "telephone", "tel",
})


_JOINED_MATTER_RE = re.compile(
    r"\s*(?:[;,]\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+)"
    r"(?=(?:ex\s+parte|in\s+re|(?:in\s+the\s+)?matter\s+of)\b)",
    re.IGNORECASE)


# A caption's party separator as Scholar sets it — a lowercase "v." or
# "agt." within a line, or a line to itself in any case, where alone a
# "versus" or "against" can be nothing else ("Citizens against Rent Control
# v. Berkeley" is one case) — and the lines that carry on the party above
# them rather than begin another: a line after a comma, an "and" or an "&",
# and one opening with its own lowercase word, an "&", a word that ties it
# to the name above ("OF THE CITY OF NEW YORK", "d/b/a …") or the party's
# role.
_CAPTION_SEPARATOR_RE = re.compile(
    r"(?:^|(?<=\s))(?:vs?\.|ags?t\.)(?=\s|$)")
_CAPTION_SEPARATOR_LINE_RE = re.compile(
    r"(?i:vs?\.|versus|against|ags?t\.)|vs?")
_CAPS_SEPARATOR_RE = re.compile(r"(?<=\s)VS?\.(?=\s)")
_PARTY_RUNS_ON_RE = re.compile(
    r"(?:[,;&(\-–—]|\b(?:and|of|the|for|et|de|del|la|von|van))\s*$",
    re.IGNORECASE)
_PARTY_CARRIED_RE = re.compile(
    r"(?:[a-z&(]|(?i:and|et\s+al|jr|sr|inc|ltd|llc|co|corp|of|for|as|"
    r"[adfn]/k/a|d/?b/?a|formerly|individually)\b|"
    r"(?i:(?:cross[- ])?(?:plaintiffs?|defendants?|appell(?:ants?|ees?)|"
    r"petitioners?|respondents?|intervenors?|claimants?|relators?|"
    r"movants?|garnishees?|libell?ants?|libell?ees?|complainants?)\b))")


def middle_initial_v(before: str) -> bool:
    """Whether a capital "V." after *before* (its line up to the "V.") is
    a middle initial: the word ahead of it a given name or an initial, with
    no comma to end a party there."""
    words = before.split()
    if not words or words[-1].endswith(","):
        return False
    word = words[-1]
    return (bool(re.fullmatch(r"[A-Z]\.", word))
            or word.rstrip(".").lower() in _GIVEN_NAMES)


def first_case_lines(text: str) -> str:
    """A caption's lines (*text*, a line to each "\\n"), cut to its first case
    where it heads more than one with no period between them for
    :func:`cut_companion_cases` to cut at.  The second case begins at the
    first line after the first case's opponent that carries on no party
    above it: "HOBBINS / v. / ATTORNEY GENERAL / PEOPLE / v. / KEVORKIAN NO
    2" (205 Mich. App. 194) is Hobbins v. Attorney General.  Where no line
    begins one — "ALUMNI ASSOCIATION … / v. / Van Kingsley SULLIVAN … / v.
    / KAPPA CHAPTER …", a third party's claim joined to the case (535 A.2d
    1095) — it ends at the second separator: only the first party on each
    side of the first is cited (rule 10.2.1(a))."""
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    seps = [(i, m.start(), m.end()) for i, ln in enumerate(lines)
            for m in _CAPTION_SEPARATOR_RE.finditer(ln)]
    seps += [(i, 0, len(ln)) for i, ln in enumerate(lines)
             if _CAPTION_SEPARATOR_LINE_RE.fullmatch(ln)
             and (i, 0, len(ln)) not in seps]
    if not seps:
        # A source that capitalizes its separators ("JOHN DOE, PLAINTIFF,
        # V. RICHARD ROE"), unless the "V." is a middle initial — after a
        # given name or another initial: "Francis V. LORENZO", "LAW OFFICES
        # OF CURTIS V. TRINKO" (540 U.S. 398), "J. V. SMITH".  Scholar sets
        # its separators lowercase, so there a capital "V." is an initial.
        seps = [(i, m.start(), m.end()) for i, ln in enumerate(lines)
                for m in _CAPS_SEPARATOR_RE.finditer(ln)
                if m.group() == "VS." or not middle_initial_v(ln[:m.start()])]
    seps.sort()
    if len(seps) < 2:
        return text
    joined = " ".join(lines)
    if cut_companion_cases(joined) != joined:
        return text           # a period marks where the second case begins
    (l1, _s1, e1), (l2, s2, _e2) = seps[0], seps[1]
    first_right = l1 if lines[l1][e1:].strip() else l1 + 1
    last_left = l2 if lines[l2][:s2].strip() else l2 - 1
    for k in range(first_right + 1, last_left + 1):
        if not (_PARTY_RUNS_ON_RE.search(lines[k - 1])
                or _PARTY_CARRIED_RE.match(lines[k])):
            return "\n".join(lines[:k])
    head = lines[l2][:s2].rstrip()
    return "\n".join(lines[:l2] + ([head] if head else []))


def cut_companion_cases(text: str) -> str:
    """Keep only the first-listed case of a consolidated caption (Bluebook
    rule 10.2.1(b)).

    Strategy one cuts where a period is followed by a new case — one with
    its own "v.", a "SAME", or an in-re style caption — never at an entity
    abbreviation's period ("… v. Acme Co. of America" has no case after
    it).  Its lookahead cannot span a companion party whose *own name*
    holds periods ("CLAYTON COUNTY, GEORGIA. Altitude Express, Inc., et
    al., Petitioners v. Zarda" — Bostock), so when a later separator proves
    a companion case exists, strategy two cuts at the first sentence period
    before it, skipping initials and abbreviations.  Strategy three is for a
    caption with no party in it at all — two vessels libelled and appealed
    together, "THE PAQUETE HABANA. THE LOLA." — where neither of the others
    has a "v." to look ahead to or cut back from.  Any strategy can fire at
    a *later* boundary than the true one (Olmstead's "… v. SAME." line
    defeats one at the first boundary but not the second), so the earliest
    cut wins.

    Before any of them, a matter heard with another of its kind ends where
    the other's own "Ex parte" or "In re" begins, after an "and", "&" or a
    semicolon: "EX PARTE BOLLMAN AND EX PARTE SWARTWOUT" is Ex parte
    Bollman, 8 U.S. (4 Cranch) 75 (1807)."""
    head = _PROCEDURAL_PREFIX_RE.match(text)
    if head:
        joined = _JOINED_MATTER_RE.search(text, head.end())
        if joined:
            text = text[:joined.start()]
        # …and where the parties appealing follow it, each with its own
        # docket number: "IN RE: 2016 PRIMARY ELECTION. Hamilton County Board
        # of Elections (16-3350); Ohio Secretary Of State (16-3352); …,
        # Appellants." is In re 2016 Primary Election, 836 F.3d 584.
        listed = re.search(r"\.\s+(?=[A-Z][^()]{0,120}\(\d{1,2}-\d{3,6}\))",
                           text[head.end():])
        if listed:
            text = text[:head.end() + listed.start() + 1]
    cuts: list[int] = []
    for cm in re.finditer(
        r"\.\s+(?=[^.]*?\s+vs?\.\s+|SAME\b|IN\s+RE\b|EX\s+PARTE\b"
        r"|(?:IN\s+THE\s+)?MATTER\s+OF\b)",
        text, re.IGNORECASE,
    ):
        before = text[: cm.start()]
        wm = re.search(r"([A-Za-z]+)$", before)
        if wm and (len(wm.group(1)) <= 1
                   or wm.group(1).lower() in _CUT_NEVER_ENDS):
            continue  # an initial ("Ronald C. Unterberger v."), "Jr.", a "v."
        if before.count("(") > before.count(")"):
            continue  # inside a parenthesis: "(Nat. Mother) v. …"
        cuts.append(cm.start())
        break
    m2 = re.search(r"\s+(?:vs?\.|(?i:versus|against))\s+", text)
    if m2:
        head = text[: m2.start()]
        for c2 in re.finditer(r"\.(?:\[[^\]]{1,6}\])?\s+(?=[A-Z0-9(*])",
                              head):
            before = head[: c2.start()]
            wm = re.search(r"([A-Za-z]+)$", before)
            word = (wm.group(1) if wm else "").lower()
            if (head[c2.end():c2.end() + 1].isdigit()
                    and (len(word) <= 4 or word in _TABLE_ABBREVIATIONS)):
                continue  # "86 Fed. Reg. 61402" — a citation's period
            if before.endswith(".") or before[-1:].isdigit():
                # A sentence's period after an abbreviation's ("U.S..") or
                # after a number ("61402. Mass. Bldg. …").
                cuts.append(c2.start())
                break
            if len(word) <= 1 or word in _CUT_NEVER_ENDS:
                continue  # an abbreviation's period, not a case boundary
            if word in _CUT_ENTITY_ENDS:
                nxt = re.match(r"[A-Za-z]+", head[c2.end():])
                if nxt and nxt.group(0).lower() in _NAME_CONTINUATIONS:
                    continue  # "Acme Co. of America" — same party's name
            elif word in _TABLE_ABBREVIATIONS:
                # A caption already abbreviated is full of these, and they
                # end no case: "Perez v. Mortg. Bankers Ass'n et al.
                # Nickols …" is not cut after "Mortg.".
                continue
            cuts.append(c2.start())
            break
    # Three: an in rem caption naming a second res.  The Paquete Habana and
    # the Lola were condemned as prize and appealed together, and the reports
    # head the case with both ships — but the citation is to the first alone
    # (rule 10.2.1(b)).  Neither strategy above sees that boundary: there is
    # no party, and so no separator anywhere to key on.  What marks it is the
    # second name opening the way the first did, with the "The" rule 10.2.1(d)
    # keeps on a vessel — so the cut is offered only for a caption that itself
    # begins that way, and never at an abbreviation's period, which would read
    # a single ship's "The Wm. The Fourth" as two of them.  Nor is a claimant
    # any more of the name than a second ship: "THE JOSEFA SEGUNDA. ROBERTS
    # and others, Claimants." (23 U.S. (10 Wheat.) 312) is The Josefa Segunda
    # — had been "The Josefa Segunda. Roberts" — so with no party to the
    # case, whatever sentence follows the res ends it.
    # (Some print the claimant after a dash, "The Dos Hermanos-Green,
    # Claimant", 15 U.S. 76, or after another article, "La Conception. The
    # Spanish Consul, Claimant", 19 U.S. 235.)
    claimed = re.match(
        r"\s*((?:THE|The|LA|La|EL|El|LE|Le|L['’])\s*[^.,–—-]*[^\W\d]{3})"
        r"(?:\.\s*[–—-]*|[–—-]+)\s*\S.*\bClaimants?\b", text, re.IGNORECASE)
    if claimed and not re.search(r"\sv\.\s", text):
        return claimed.group(1).strip() + "."
    if (re.match(r"\s*(?:THE|The)\s+\S", text)
            and not re.search(r"\s+(?:vs?\.|versus|against)\s+", text,
                              re.IGNORECASE)):
        for c3 in re.finditer(r"\.\s+(?=[A-Z])", text):
            wm = re.search(r"([A-Za-z]+)$", text[: c3.start()])
            word = (wm.group(1) if wm else "").lower()
            # (An abbreviation's period ends nothing — a relator's "ex rel."
            # least of all: "THE STATE OF KANSAS EX REL. COLEMAN".)
            if (len(word) > 1 and word not in _CUT_NEVER_ENDS
                    and word not in _TABLE_ABBREVIATIONS
                    and word != "rel"):
                cuts.append(c3.start())
                break
    if cuts:
        return text[: min(cuts) + 1]
    return text

# Procedural party designations from a reporter caption — "…, Plaintiff,"
# "…, et al., Defendants.", "…, Defendant-Appellant" — describe the party's
# role and are no part of the name (rule 10.2.1).  Stripped from the right,
# alternating with "et al." (rule 10.2.1(a)), until neither remains.  The
# leading comma is required so a party whose own name ends in one of these
# words is never clipped.
_ROLE_WORD = (
    r"(?:cross-|counter-|third-party )?"
    r"(?:appell(?:ants?|ees?)|plaintiffs?|defendants?|petitioners?|"
    r"respondents?|relators?|interven[oe]rs?|movants?|claimants?|"
    r"garnishees?|complainants?|libell?ants?|libell?ees?|"
    # the capacity partners sue in, which names no firm ("Russell et al.,
    # Co-Partners")
    r"(?:co-?)?partners?)"
    r"(?:\s+in\s+error)?"
)
_PARTY_ROLE_RE = re.compile(
    r",\s*" + _ROLE_WORD + r"(?:\s*[-–—/]\s*" + _ROLE_WORD + r")*\.?\s*$",
    re.IGNORECASE,
)

# What can follow a relator clause without naming a relator: the rest of the
# role ("ad litem"), the party's own designation ("Respondent"), "et al.".
# "Vosburg, by guardian ad litem, Respondent, vs. Putney, by guardian ad
# litem, Appellant" (80 Wis. 523) names neither child's guardian, and is
# Vosburg v. Putney — not "Vosburg ex rel. Respondent" (see split_relator).
_NAMELESS_RELATOR_RE = re.compile(
    r"(?:[\s,.;&/–—-]|\bet\s+als?\b|\bad\s+litem\b|\b(?:and|next|friends?|"
    r"guardians?|parents?|natural|legal|mother|father)\b|\b" + _ROLE_WORD
    + r"\b)*",
    re.IGNORECASE,
)


def _names_relator(tail: str) -> bool:
    """Whether *tail*, what follows a relator clause's connector, names
    someone (see _NAMELESS_RELATOR_RE)."""
    return not _NAMELESS_RELATOR_RE.fullmatch(tail or "")


# A description of the party already named — "…, a Del. Corp.", "…, an
# individual", "…, a political subdivision of the State of Wash.", "…, his
# wife" — is no part of its name (rule 10.2.1(e)).  Without its comma only
# a corporate description is recognized ("Action Apartment Ass'n a Cal.
# Corp."), as the article can otherwise begin more of a name ("Citizens for
# a Better Environment").
_PARTY_DESCRIPTION_RE = re.compile(
    r"(?:,\s*(?:an?|his|her|their)\s+[^,;]+"
    r"|\s+an?\s+(?:[\w.'’-]+\s+){0,3}(?:corp\.?|corporation)"
    # A vessel's appurtenances ("S.S. Lucie Schulte, her engines, boilers,
    # etc.") and a bare "etc." are no part of the name either.
    r"|,\s*(?:her|its)\s+(?:engines?|boilers?|tackle|apparel|cargo|"
    r"furniture|equipment|appurtenances)\b[^;]*"
    r"|,?\s+etc\.?)\s*$",
    re.IGNORECASE,
)


# Matter after a party's name, and all that follows it on its side, which
# says what the party is or does and names no more of it (rules 10.2.1(a),
# (e)): "NEW ET AL., RECEIVERS OF THE MISSOURI, OKLAHOMA & GULF RAILWAY
# COMPANY" (243 U.S. 332) is New, "STRAUS AND STRAUS, COMPOSING THE FIRM OF
# R. H. MACY & COMPANY" (231 U.S. 222) Straus, "FINN AND OTHERS AS RAILROAD
# COMMISSION OF KENTUCKY" (235 U.S. 601) Finn.
_DESCRIBED_AS_RE = re.compile(
    r"(?:,?\s+(?:and|&)\s+others\b(?=\s+\S)"
    r"|(?:,?\s+et\s+als?\b\.?)?,\s*(?:"
    r"(?:composing|constituting|comprising)\s"
    r"|(?:trading|doing\s+business|carrying\s+on)\s"
    r"|(?:otherwise|also|formerly)\s+(?:known|called)\s"
    r"|(?:co-?|ancillary\s+|surviving\s+|substituted\s+)?"
    r"(?:receivers?|trustees?|executors?|executrix|administrators?|"
    r"administratrix|assignees?)\s+(?:of|for|in|under)\s)).*$",
    re.IGNORECASE)


def cut_description(side: str) -> str:
    """One *side* of a caption less what describes its party and lists the
    others with it (see _DESCRIBED_AS_RE)."""
    m = _DESCRIBED_AS_RE.search(side or "")
    return side[:m.start()].rstrip(" ,") if m and m.start() else side


# A union's own name can hold commas, listing its trades — "INTERNATIONAL
# UNION, UNITED AUTOMOBILE, AEROSPACE & AGRICULTURAL IMPLEMENT WORKERS OF
# AMERICA, UAW" (499 U.S. 187), "AMERICAN FEDERATION OF STATE, COUNTY, AND
# MUNICIPAL EMPLOYEES, COUNCIL 31" (585 U.S. 878) — and what stands before
# the first is no name at all.  The name goes to the end of the list (Indigo
# Book R11.5.14: what comes after the first full designation goes).
_UNION_OPENING_RE = re.compile(
    r"(?:the\s+)?(?:.*\b(?:international|int'l|national|nat'l|amalgamated)\s+"
    r"union(?:\s+(?:of\s+)?(?:united\s+)?(?:automobile|auto\.|electrical|"
    r"elec\.))?"
    r"|united\s+(?:automobile|auto\.|electrical|elec\.|food|paper|steel)"
    r"|.*\b(?:federation|fed'n)\s+of\s+state)",
    re.IGNORECASE)
_UNION_TRADES_RE = re.compile(
    r"(?:(?:and|&)\s|.*\s(?:and|&)\s).*\b(?:workers|wkrs|employees|emps|"
    r"helpers|operators|clerks|engineers|eng'rs)\b\.?(?:\s+of\s+"
    r"(?:north\s+|n\.\s?)?(?:america|am\.))?",
    re.IGNORECASE)


def union_name(side: str) -> str:
    """The whole name of the union that opens one *side* of a caption, where
    it lists the union's trades with commas, or ""."""
    segs = [seg.strip() for seg in (side or "").replace("’", "'").split(",")]
    if len(segs) < 2 or not _UNION_OPENING_RE.fullmatch(segs[0]):
        return ""
    for n, seg in enumerate(segs[1:5], 2):
        m = _UNION_TRADES_RE.match(seg)
        if m:
            segs[n - 1] = m.group()
            return ", ".join(segs[:n])
    return ""


# The railway clerks' trades follow their first full designation without a
# trade word to end them on: "BROTHERHOOD OF RAILWAY, AIRLINE & STEAMSHIP
# CLERKS, FREIGHT HANDLERS, EXPRESS & STATION EMPLOYES" (466 U.S. 435).
_CLERKS_TRADES_RE = re.compile(
    r"((?:&|and)\s+(?:steamship|s\.\s?s\.)\s+clerks),\s*freight\s+handlers\b.*$",
    re.IGNORECASE)

# An intervener named in a sentence of its own after the party: "OKLAHOMA v.
# TEXAS. UNITED STATES, INTERVENER" (266 U.S. 298).
_INTERVENER_AFTER_RE = re.compile(
    r"(?<=[A-Za-z]{4})\.\s+[A-Z][^.]*,\s*interven[oe]rs?\.?\s*$", re.IGNORECASE)

# People joined by the initials they do not share, before the surname they do
# — "J. & T. BARR" (14 U.S. 151), "N. AND J. DICK AND COMPANY" (46 U.S. 7).
# It is one name, and the first initial alone is nobody's.
_INITIALS_JOINED_RE = re.compile(
    r"(?:[A-Z]\.\s?)+(?:,?\s*(?:&|and)\s+(?:[A-Z]\.\s?)+)+[A-Z][A-Za-z'’-]+")

# Several people named by surname alone, an "and" after the last comma as no
# firm's name has: "MURRAY, McSWEEN, AND PATTON" (213 U.S. 151).
_SURNAMES_LISTED_RE = re.compile(
    r"([A-Z][\w'’-]+)(?:,\s+[A-Z][\w'’-]+)*,\s+and\s+[A-Z][\w'’-]+",
    re.IGNORECASE)

# A town whose name opens with a point of the compass, as the whole party:
# "Salt Co. v. East Saginaw" (80 U.S. 373).  ("Eastern Cherokees" are a people,
# and abbreviated.)
_COMPASS_TOWN_RE = re.compile(r"(?:East|West|North|South)\s+([A-Z][a-z]+)")


def _strip_party_designations(p: str) -> str:
    """Peel role designations, "et al.", and descriptions of the party off
    the right in turn (rules 10.2.1, 10.2.1(a), 10.2.1(e)) until none
    remains."""
    while True:
        q = _ET_AL_RE.sub("", p.rstrip(" ,;")).rstrip(" ,;")
        q = _PARTY_ROLE_RE.sub("", q)
        q = _PARTY_DESCRIPTION_RE.sub("", q)
        if q == p:
            return p
        p = q


# A role designation in mid-caption closes the first party and opens the
# next: "Lockheed Martin Logistics Mgmt., Inc., Defendant-Appellee, Equal
# Emp. Opportunity Comm'n, Amicus …", "Nat'l Lab. Rels. Bd., Respondent. S.
# Cal. Painters …".  A joined designation ("Plaintiff-Appellant") is never
# part of a name, so it closes the party even without a comma ("Suburban
# Restoration Co. Plaintiff-Appellant").
_ROLE_RUN = _ROLE_WORD + r"(?:\s*[-–—/]\s*" + _ROLE_WORD + r")*"
_JOINED_ROLE = _ROLE_WORD + r"(?:\s*[-–—/]\s*" + _ROLE_WORD + r")+"
_PARTY_LIST_BREAK_RE = re.compile(
    r"(?:,\s*" + _ROLE_RUN + r"|\s+" + _JOINED_ROLE + r")\.?(?![\w'’-])"
    # …and so does one role word set with a capital after the name, comma
    # or no ("Frigaliment Importing Co. Plaintiff", "NBC Europe
    # Appellants"), which a name never ends in.
    r"|\s+(?-i:(?:Appell(?:ants?|ees?)|Plaintiffs?|Defendants?|"
    r"Petitioners?|Respondents?|Complainants?|"
    # (Wisconsin's Public Intervenor is an officer, 501 U.S. 597.)
    r"(?<!Public )(?<!PUBLIC )(?<!Pub\. )Interven[oe]rs?))"
    r"(?![\w'’-])",
    re.IGNORECASE,
)


_ENTITY_LIST_BREAK_RE = re.compile(
    r"(?:,\s+(?:(?:&|and)\s+)?|\s+(?:&|and)\s+)(?=(?:[Tt]he\s+)?[A-Z])")
_LIST_CLOSING_DESIGNATORS = frozenset({
    "co", "cos", "corp", "inc", "ltd", "llc", "llp", "lllp", "lp", "plc",
    "pllc", "pc",
    # …and as a caption spells them out, before anything is abbreviated:
    # "Republic Steel Corporation, International Harvester Company, and
    # Interlake Iron Co" is three defendants.
    "company", "companies", "corporation", "incorporated", "limited",
})


# A department of a county's, named straight after one of the state's.
_NEXT_DEPARTMENT_RE = re.compile(
    r"\b(?:Department|Dep't|Dept\.?)\s+of\s.*?(?=\s+[A-Z][a-z]+\s+(?:County|"
    r"Cnty\.)\s+(?:Department|Dep't|Dept\.?|Board|Bd\.)\s+of\b)")
# "Lehman, John J., Individually": the surname first, as a docket has it.
_SURNAME_FIRST_RE = re.compile(
    r"(?P<last>[A-Z][\w'’-]+),\s+(?P<given>[A-Z][a-z]+)\s+[A-Z]\.(?=,|$)")


def _before_the_next(side: str) -> str:
    """One *side* of a caption up to the second of the parties it lists with
    nothing between them, as CourtListener has the Fourth Circuit's
    unpublished cases: "Centralina Council of Governments James Lentz Ralph
    Austin C. David Ward Thomas Loudermilk Frances L. Murdock" is the
    Council.  A middle initial somewhere shows that they are people."""
    m = _SURNAME_FIRST_RE.match(side)
    if m and is_given_name(m["given"]):
        return m["last"]
    m = _NEXT_DEPARTMENT_RE.search(side)
    if m:
        side = side[:m.end()]
    words = side.split(",")[0].split()
    if len(words) < 6 or re.search(r"\bex\s+(?:rel|dem)\b", side):
        return side

    def person(k: int) -> bool:
        """Whether a person's name begins at the *k*th word."""
        return (k + 1 < len(words) and words[k][-1:].isalpha()
                and is_given_name(words[k])
                and words[k + 1][:1].isupper()
                and not (k and words[k - 1].lower() in _NAME_CONTINUATIONS
                         | {"&", "by"})
                and (k + 2 < len(words)
                     or not re.fullmatch(r"[A-Z]\.", words[k + 1])))

    starts: list[int] = []
    for k in range(len(words)):
        # (A surname may be a given name too: "Merlin J. Harris Margaret R.
        # Harris" is two people, not three.)
        if person(k) and not (starts and k < starts[-1] + 2) and not (
                k and re.fullmatch(r"[A-Z]\.", words[k - 1])):
            starts.append(k)
    full = [k for k in starts if re.fullmatch(r"[A-Z]\.", words[k + 1])]
    later = [k for k in starts if k >= 2]
    if not full or not later or {"and", "&"} & set(
            words[starts[0]:later[0]]):
        return side
    # One person alone after an institution, and the last thing named.
    alone = (len(starts) == 1 and later[0] + 3 == len(words)
             and _names_institution(" ".join(words[:later[0]])))
    return (" ".join(words[:later[0]]).rstrip(" ,")
            if len(starts) > 1 or alone else side)


def _first_listed_party(side: str) -> str:
    """The first party named on one side of an adversary caption (rule
    10.2.1(a)).  A caption separates the parties it lists with semicolons
    ("Jason Wolford; Alison Wolford; Atom Kasprzycki; Haw. Firearms Coal.")
    or closes one with its role ("…, Inc., Defendant-Appellee, Equal Emp.
    Opportunity Comm'n, Amicus …").  An in-re matter title is not a party
    list, and its caller leaves it alone ("In re MCP No. 165, … Rule:
    Covid-19 Vaccination & Testing; Emergency Temp. Standard")."""
    side = _INTERVENER_AFTER_RE.sub("", cut_description(side.split(";", 1)[0]))
    side = _before_the_next(_CLERKS_TRADES_RE.sub(r"\1", side))
    m = _NAMED_TWICE_RE.match(side)
    if m:
        # (Its last period may end an abbreviation: "Corp. Electronic …".)
        side = side[:m.end("party") + (side[m.end("party")] == ".")]
    m = _AFTER_DESIGNATOR_RE.search(side)
    if m:
        side = side[:m.end()].rstrip()
    union = union_name(side)
    if union:
        return union
    m = _PARTY_LIST_BREAK_RE.search(side)
    if m:
        side = side[:m.start()]
    # "…, et al." closes the first party wherever it stands ("Am. Tel. &
    # Tel. Co. et al. Appeal of John E. Moss, …").
    m = re.search(r",?\s+et\s+als?\.?(?=\s)", side, re.IGNORECASE)
    if m:
        side = side[:m.start()]
    # A cut inside a parenthetical ends the party before it: "Indus.
    # Comm'n (Kay Whitis, Appellee)".
    while side.count("(") > side.count(")"):
        side = side[:side.rindex("(")]
    # A person named after a comma is the next party: "Ill. State Police,
    # Terrance W. Gainer, …", "N.J. Educ. Ass'n, Betty Kraemer, …" — but
    # not the relator a clause names, after the clause's own comma: "Marie
    # Paquet Bernier, by her father and next friend, Joseph N. Paquet" is
    # Bernier ex rel. Paquet (80 N.H. 245).
    rel = _EX_REL_RE.search(side)
    for m in re.finditer(r",\s+(?:(?:&|and)\s+)?(?=[A-Z])", side):
        if rel and rel.start() <= m.start() < rel.end():
            continue
        nxt = re.split(r",|\s+(?:&|and)\s+", side[m.end():], maxsplit=1)[0]
        if (len(nxt.split()) >= 2
                and _strip_given_names(nxt, relaxed=False) is not None):
            side = side[:m.start()]
            break
    # …and so is one after an institution's "&" or "and", comma or no:
    # "Trustees of Indiana University & Teresa Dobrzykowski" is the Trustees
    # (Isabell v. Trs. of Ind. Univ., 432 F. Supp. 3d 786).  A firm named
    # for people opens with a person's name, not an institution's, and
    # keeps its "&" ("Booz Allen & Hamilton", "Arnold & Porter Kaye
    # Scholer"); "John & Mary Smith" is one party.  So are a relator and the
    # one who shares that relator's surname — "Smith ex rel. John Z. and
    # Mary Smith" — whom the cut would leave "John Z." (see _shared_surname).
    for m in re.finditer(r"\s+(?:&|and)\s+(?=[A-Z])", side):
        head = side[:m.start()]
        nxt = re.split(r",|\s+(?:&|and)\s+", side[m.end():], maxsplit=1)[0]
        if (len(nxt.split()) >= 2
                and not _INITIALS_JOINED_RE.match(side)
                and _strip_given_names(nxt, relaxed=False) is not None
                and _names_institution(head)
                and _shared_surname(
                    [_EX_REL_RE.split(head)[-1], nxt]) is None):
            side = head
            break
    # A firm's designator closes its name, so a comma or a conjunction after
    # one opens the next party ("Acmat Corp., Laborers' Int'l Union …",
    # "McDonald's USA, LLC, & McDonald's Corp.", "McDonald's Corp. &
    # Needham, Harper & Steers") — unless another designator follows ("Bear
    # Stearns & Co., Inc.").
    # ("L. P. & J. A. SMITH", 256 U.S. 11, is no limited partnership.)
    joined = _INITIALS_JOINED_RE.match(side)
    for m in _ENTITY_LIST_BREAK_RE.finditer(side, joined.end() if joined else 0):
        before = _word_key(side[:m.start()].rsplit(None, 1)[-1])
        # Initials a reporter spaces out read as one word: "U. S. A.".
        after = _word_key(re.sub(r"(?<=\b[A-Z]\.)\s+(?=[A-Z]\.)", "",
                                 side[m.end():]).split(None, 1)[0])
        if (before in _LIST_CLOSING_DESIGNATORS
                and after not in _APPOSITIVE_ENTITY_TERMS):
            side = side[:m.start()]
            break
    return re.sub(r"\s+(?:&|and)$", "", side.strip(" ,—–-")).strip(" ,")


def _anonymized_initials(p: str) -> str | None:
    """*p* closed up when it is a person a caption names by initials alone —
    a minor, a victim: "J.K.J." in "J.K.J. and M.J.J., Plaintiffs-
    Appellees" (J.K.J. v. Polk County, 960 F.3d 367 (7th Cir. 2020) (en
    banc)) — or None.  Two letters at least, and no table abbreviation
    ("N.Y.", "R.R."), which is a place's or a firm's."""
    p = p.strip(" ,;")
    if not re.fullmatch(r"(?:[A-Z]\.\s?){2,}", p + " "):
        return None
    closed = re.sub(r"\s+", "", p)
    if _word_key(closed) in _TABLE_ABBREVIATIONS:
        return None
    return closed


#: Firms known by their founders' initials and a surname alone, which keep
#: their initials (see _strip_given_names), by their letters.
_INITIALED_FIRMS = frozenset({
    "jcrew", "jcpenney", "jpmorgan", "hjheinz", "rjreynolds", "ahrobins",
    "wrgrace", "jmsmucker", "scjohnson", "hbfuller", "aosmith", "jbhunt",
    "crbard", "agedwards", "llbean", "jicase", "rhmacy", "fwwoolworth",
    "sskresge", "wtgrant", "abdick", "bfgoodrich", "hphood", "efhutton",
    "rrdonnelley", "jdedwards", "gdsearle", "ahbelo", "ewscripps",
    "jwalterthompson", "hrblock", "tjmaxx", "jmhuber", "ajcanfield",
})


def _strip_given_names(p: str, *, person: bool = False,
                       names: _OpinionNames | None = None,
                       relaxed: bool = True) -> str | None:
    """Surname-only form of a personal party name (rule 10.2.1(g)), or
    None when the party does not safely read as an individual's name.

    *person* is outside evidence that the party is a natural person — an
    office named after it ("Austin Reeve Jackson, Judge") — which lets an
    unrecognized given or middle name pass, as a suffix or honorific does.
    *names* is the opinion's prose, which settles a name the given-name
    list doesn't know (see :func:`_relaxed_surname_start`); *relaxed*
    False reads the list alone."""
    suffixed = bool(_NAME_SUFFIX_RE.search(p))
    p = _NAME_SUFFIX_RE.sub("", p)
    if "," in p or "&" in p or re.search(r"\bof\b", p, re.IGNORECASE):
        return None
    titled = False
    while True:
        m = _PERSONAL_TITLE_RE.match(p)
        if not m:
            break
        p = p[m.end():]
        titled = True
    tokens = p.split()
    # A table abbreviation's period is its own, not a caption's: "Clayton
    # Cnty." is a county, never a Mr. Cnty.
    if (tokens and tokens[-1].endswith(".")
            and len(_word_key(tokens[-1])) > 1
            and _word_key(tokens[-1]) in _TABLE_ABBREVIATIONS):
        return None
    # A caption's sentence period ("Ex parte Anthony P. MURPHY.") is
    # punctuation, not part of the surname; an initial's own period stays
    # ("Susan B."), as does an internal-dot abbreviation ("U.S.").
    if (tokens and len(tokens[-1]) > 2 and tokens[-1].endswith(".")
            and "." not in tokens[-1][:-1]):
        tokens[-1] = tokens[-1][:-1]
    # A surname standing alone before its suffix ("McKelvey III") is a
    # person all the same — the suffix proves it — and cites as the surname.
    if (suffixed and len(tokens) == 1 and not titled
            and re.fullmatch(r"[A-Z][A-Za-z'’-]+", tokens[0])
            and (tokens[0].lower() not in _T6_WORDS
                 or tokens[0].lower() in _SURNAME_T6_WORDS)
            and tokens[0].lower() not in _ORG_WORDS):
        return tokens[0]
    if not 2 <= len(tokens) <= 4:
        return None
    low = [t.translate(_FOLD_ACCENTS).replace("’", "'").lower().rstrip(".")
           for t in tokens]
    # Every token must look like a name part: a capitalized word, an
    # initial ("W." or "F.A."), or a surname particle — and none may be an
    # organizational word ("George Washington University" abbreviates
    # instead) or a business-entity term ("Katherine Inc." is a firm, not
    # a person) — unless it is a word that is a surname too, closing the
    # name ("Oliver North"), where only the given-name list may read it.
    t6_surname = low[-1] in _SURNAME_T6_WORDS
    for k, (t, tl) in enumerate(zip(tokens, low)):
        if ((tl in _T6_WORDS and not (t6_surname and k == len(tokens) - 1))
                or tl in _ORG_WORDS
                or re.sub(r"[^a-z]", "", tl) in _APPOSITIVE_ENTITY_TERMS
                or not re.fullmatch(
                    r"(?:[A-Z]\.)+|[A-ZÀ-ÖØ-Þ](?:[A-Za-zÀ-ÖØ-öø-ÿ'’-]+|\.)?",
                    t)):
            return None
    if re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]", tokens[-1]):
        return None  # anonymized party ("Susan B.", "B. J. F.")
    # An acronym is nobody's surname: "Philip Morris USA" is a firm.
    if tokens[-1].isupper() and _is_caps_acronym(tokens[-1]):
        return None
    # Structural evidence can stand in for the given-name list: a stripped
    # Jr./Sr. suffix, or a middle initial ("Okello T. Chatrie", "John
    # F.A. Sandford") — organizations never reduce a middle word to a
    # single letter, and the entity/T6 vetoes above still reject firms
    # named for people.  An honorific is deliberately NOT enough here: it
    # relaxes only the middle tokens ("Dr. Theresa Swain Emory"), or
    # "Mrs. Fields Cookies" would truncate to "Cookies".
    person_shaped = (suffixed or person or any(
        re.fullmatch(r"(?:[A-Z]\.)+", t) for t in tokens[1:-1]))
    # Surname = last token plus any particles ("Nathan Van Buren")
    i = len(tokens) - 1
    while i > 1 and low[i - 1] in _SURNAME_PARTICLES:
        i -= 1
    # Everything before the surname must itself be a given name, an
    # initial, or a particle ("John W. Smith" — but not "Chase Manhattan
    # Bank", whose middle token flunks this check).  A stripped honorific
    # already establishes a natural person, so under one any name-shaped
    # middle token passes ("Dr. Theresa Swain Emory" -> "Emory").
    # Initials before a surname are an individual's (rule 10.2.1(g) omits
    # "given names or initials of individuals"): "J. MANRO and others", 23
    # U.S. (10 Wheat.) 473, is Manro.  A firm named for its founder's initials
    # keeps them — a caption mostly says it is one ("J.C. Penney Co."), and
    # the firms known without a word of the kind are listed.
    initialed = (i >= 1
                 and all(re.fullmatch(r"(?:[A-Z]\.)+", t) for t in tokens[:i])
                 and re.sub(r"[^a-z]", "", "".join(low))
                 not in _INITIALED_FIRMS)
    if ((low[0] in _GIVEN_NAMES
            or (t6_surname and low[0] in _census_names()[2])
            or (person_shaped and re.fullmatch(
                r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’-]+", tokens[0]))
            # An office names a person even by initials: "W.M. Riddle,
            # Sup't" is Riddle.
            or (person and re.fullmatch(r"(?:[A-Z]\.)+", tokens[0]))
            or initialed)
            and all(titled or suffixed or person or tl in _GIVEN_NAMES
                    or tl in _SURNAME_PARTICLES
                    or re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]\.?", t)
                    for t, tl in zip(tokens[1:i], low[1:i]))):
        return _surname_text(tokens, i)
    if t6_surname:
        return None     # "Wall Street", "Equal Justice": no given name
    i = _relaxed_surname_start(tokens, low, names) if relaxed else None
    return None if i is None else _surname_text(tokens, i)


def _surname_text(tokens: list[str], i: int) -> str:
    """``tokens[i:]`` as the surname — in ordinary case when the caption set
    it in capitals after mixed-case given names, the way Scholar marks a
    surname ("David KING" -> "King")."""
    surname = tokens[i:]
    if (any(re.search(r"[a-z]", t) for t in tokens[:i])
            and all(t.isupper() for t in surname if len(t.strip(".")) > 1)
            and any(len(t.strip(".")) > 1 for t in surname)):
        return normal_case_caption(" ".join(surname))
    return " ".join(surname)


_NAME_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’-]+")
_INITIALS_RE = re.compile(r"(?:[A-Z]\.)+")


def _shared_surname(segs: list[str], *,
                    names: _OpinionNames | None = None) -> str | None:
    """The surname that people joined by "and" share, written once after
    the last of them, or None when *segs* are not that: "Ari Z. and Naomi
    Siegman Zivotofsky" are Ari Z. Zivotofsky and Naomi Siegman Zivotofsky.
    The first of them is the party cited, by that surname (rules 10.2.1(a),
    (g)): Zivotofsky ex rel. Zivotofsky v. Kerry, 576 U.S. 1, not "ex rel.
    Ari Z.".

    Each name before the last is then given names and initials alone, and
    the last a person's in full, a given name opening it.  A middle initial
    among them is what shows people — no firm cuts a word of its name to a
    letter — so the last one's middle names need not be known ("Naomi
    Siegman").  Without one the names stay as they are: a firm takes two
    given names too ("Bill & Melinda Gates Found."), and "John & Mary Smith"
    is left one party."""
    if len(segs) < 2:
        return None
    census_given, _surnames, mostly_given = _census_names()

    def key(token: str) -> str:
        return (token.translate(_FOLD_ACCENTS).replace("’", "'").lower()
                .rstrip("."))

    initialed = False
    for seg in segs[:-1]:
        tokens = seg.strip(" ,;").split()
        if not 1 <= len(tokens) <= 3:
            return None
        if not (_NAME_WORD_RE.fullmatch(tokens[0])
                and (key(tokens[0]) in _GIVEN_NAMES
                     or key(tokens[0]) in mostly_given)):
            return None
        for t in tokens[1:]:
            if _INITIALS_RE.fullmatch(t):
                initialed = True
            elif not (_NAME_WORD_RE.fullmatch(t)
                      and (key(t) in _GIVEN_NAMES or key(t) in census_given)):
                return None
    last = segs[-1].strip(" ,;")
    tokens = last.split()
    if not tokens or not (key(tokens[0]) in _GIVEN_NAMES
                          or key(tokens[0]) in census_given):
        return None
    if not (initialed
            or any(_INITIALS_RE.fullmatch(t) for t in tokens[1:-1])):
        return None
    return _strip_given_names(last, person=True, names=names)


def _relaxed_surname_start(tokens: list[str], low: list[str],
                           names: _OpinionNames | None) -> int | None:
    """Where the surname begins in a name whose given names the curated list
    doesn't know, or None when it can't be told safely.

    The opinion's prose decides first: the surname is the run of closing
    words it uses on its own most often ("Chad Everet Brackeen" ->
    "Brackeen", "Pedro Vasquez Perdomo" -> "Vasquez Perdomo").  Without
    such uses the Census files may: a recorded given name (and middle
    names), then a recorded surname ("Susanne Richter" -> "Richter").
    Either way the name must read as one — every word ahead of the surname
    capitalized even in prose (a given name never appears as "citizens" or
    "schooner"), none a possessive ("Whole Woman's Health") or a word that
    names a place or a people ("Santa Clara Pueblo"), and the surname no
    common word ("Sutter Health").  A name that opens with an East Asian
    surname is written surname first and is never shortened ("Wong Kim
    Ark")."""
    if low[0] in _SURNAME_FIRST_NAMES:
        return None
    if any(re.search(r"['’]s?$", t) for t in tokens[:-1]):
        return None
    if any(tl in _PLACE_NAMING_WORDS or tl in _VESSEL_WORDS
           or _word_key(t) in ("ss", "mv", "sv")
           for t, tl in zip(tokens, low)):
        return None
    # …nor may the name open with a place: "Florida Star", "Dallas Morning
    # News" (Florida and Dallas are recorded given names too).
    if any(_is_place(" ".join(tokens[:k])) for k in range(1, len(tokens))):
        return None
    if names is not None and any(
            names.lowercase_uses(t) for t, tl in zip(tokens[:-1], low[:-1])
            if tl not in _SURNAME_PARTICLES and not re.fullmatch(
                r"(?:[A-Z]\.)+|[A-Z]\.?", t)):
        return None
    census_given, census_surnames, mostly_given = _census_names()

    def given(tl: str) -> bool:
        return tl in _GIVEN_NAMES or tl in census_given

    # A hyphenated surname is recorded by its halves ("Pena-Irala").
    recorded_surname = any(piece in census_surnames for piece in
                           re.split(r"[-–]", tokens[-1].lower().strip(".")))

    if names is not None:
        best, best_uses = None, 0
        for i in range(1, len(tokens)):
            # Particles belong to the surname after them ("Van Buren"), and
            # begin it only after a given name: "Montoya de Hernandez" is
            # one surname, never "de Hernandez".
            if low[i - 1] in _SURNAME_PARTICLES or (
                    low[i] in _SURNAME_PARTICLES and not given(low[i - 1])):
                continue
            uses = names.surname_uses(tokens, i)
            if uses > best_uses:
                best, best_uses = i, uses
        # One use is enough for a name the Census files know as a surname,
        # or after a known given name; otherwise the prose must say it
        # twice — a lone "the Cakeshop" doesn't make a person.
        needed = 1 if given(low[0]) or recorded_surname else 2
        if (best is not None and best_uses >= needed
                and names.lowercase_uses(tokens[-1]) <= best_uses // 2):
            return best
    i = len(tokens) - 1
    while i > 1 and low[i - 1] in _SURNAME_PARTICLES:
        i -= 1
    if low[i - 1] in _SURNAME_PARTICLES:
        return None     # all surname: "Van Ness", "De La Rosa"
    # The name must open with a given name — without prose to check it
    # against, one mostly used as one when nothing follows it but the
    # surname: a firm is often two surnames ("Morgan Stanley", "Hunter
    # Douglas").  The surname must be a recorded one — or, where there is
    # prose, a word it never writes in lowercase ("Aubrey Elenis").
    if (not (low[0] in _GIVEN_NAMES or low[0] in mostly_given
             or ((i >= 2 or names is not None) and low[0] in census_given))
            or not (recorded_surname or names is not None)
            or not all(given(tl) or tl in _SURNAME_PARTICLES
                       or re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]\.?", t)
                       for t, tl in zip(tokens[1:i], low[1:i]))):
        return None
    # The prose, when there is some, can still veto: a surname it uses as
    # a common word, or a name it gives in full again and again without
    # ever shortening it — a firm ("Morgan Stanley"), not a person.
    if names is not None and (
            names.lowercase_uses(tokens[-1])
            or (names.full_uses(tokens) >= 4
                and not names.surname_uses(tokens, i))):
        return None
    return i


# A comma-separated appositive beginning with one of these corporate or
# organizational designators marks the party as a firm whose name merely ends
# in that designator ("Sara Lee, Inc."; "Dean Witter Reynolds, Inc.") rather
# than a natural person followed by a title, so the surname reduction below is
# suppressed.  Compared after stripping every non-letter ("L.L.C." -> "llc").
_APPOSITIVE_ENTITY_TERMS = {
    "inc", "incorporated", "corp", "corporation", "co", "cos", "company",
    "companies", "llc", "llp", "lllp", "lp", "pllc", "plc", "pc", "pa",
    "na", "fsb", "ltd", "limited", "gmbh", "ag", "sa", "nv",
    # The company forms of other countries ("Aerel, S.R.L.", 448 F.3d 899),
    # and the country a company's own name ends with: "Exxon Co., U.S.A."
    # (517 U.S. 830).
    "srl", "sarl", "spa", "sas", "bv", "kk", "pty", "oy", "oyj", "usa",
    "assn", "assoc", "assocs", "associates", "association",
    "bros", "brothers", "sons", "partners", "partnership",
    "group", "grp", "holding", "holdings", "trust", "bank", "fund",
    "foundation",
}


# The words that open a description of a party already named — its office,
# or the capacity it is sued in — rather than more of its name (rule
# 10.2.1(e)): "Bowers, Att'y Gen. of Ga.", "Printz, Sheriff/Coroner",
# "Sandoval, Individually & on Behalf of …", "Brand, Tr.".
_DESCRIPTIVE_WORDS = _OFFICE_WORDS | frozenset({
    "individually", "personally", "trustee", "tr", "executor", "exr",
    "executrix", "exx", "receiver", "guardian", "conservator", "officer",
    "deputy", "chairman", "chairperson", "chair", "president", "member",
    "postmaster", "justice", "acting", "former", "inspector", "custodian",
    "senator", "sen", "representative", "congressman", "congresswoman",
})


def _describes_party(rest: str) -> bool:
    """Whether the matter after a party's comma opens with its office or
    capacity — a descriptive word among the first few of its first segment
    ("Corr. Dir.", "Dist. Att'y", "Acting Sec'y", "Sheriff/Coroner"), or a
    capacity it is sued in ("as Trustee", "by Next Friend", "on behalf of
    himself", "in her capacity as Ex'r")."""
    first = rest.split(",", 1)[0]
    words = [w for w in re.split(r"[\s/\-]+", first) if w][:3]
    if words and words[0].lower() in ("as", "by", "on"):
        return True
    if words and words[0].lower() == "in" and re.search(
            r"\bcapacit(?:y|ies)\b", first, re.IGNORECASE):
        return True
    return any(_word_key(w) in _DESCRIPTIVE_WORDS for w in words)


# What follows a party's comma when it names who acts for the party, or the
# capacity it is sued in, rather than more of its name.
_REPRESENTATION_RE = re.compile(
    r"(?:by\s+(?:&|and)\s+through|(?:by|through)\s+(?:its|his|her|their)\s"
    r"|on\s+behalf\s+of\s|as\s|individually\b"
    r"|an?\s+(?:minor|infant|incompetent)\b"
    r"|in\s+(?:its|his|her|their)\s+(?:[\w.'’-]+\s+){0,2}capacit(?:y|ies)\b)",
    re.IGNORECASE,
)


def _lone_surname(head: str) -> str | None:
    """A party named by surname alone ("Bowers") — asked only once what
    follows its comma has shown it to be a person."""
    name = head.strip()
    if not re.fullmatch(r"[A-Z][A-Za-z'’\-]+", name):
        return None
    key = name.replace("’", "'").lower()
    if ((key in _T6_WORDS and key not in _SURNAME_T6_WORDS)
            or key in _ORG_WORDS or key in _GEO_PARTIES
            or _word_key(name) in _APPOSITIVE_ENTITY_TERMS):
        return None
    return name


# Office titles a caption sets after a name with no comma between.
_TRAILING_OFFICE_WORDS = frozenset({
    "warden", "sheriff", "superintendent", "commissioner", "director",
    "secretary", "administrator", "treasurer", "mayor", "governor",
})


def _office_holder_surname(p: str, *,
                           names: _OpinionNames | None = None) -> str | None:
    """Surname of a natural person named with a following office or descriptive
    title — "Gayle Franzen, Dir., Dep't of Corr., State of Ill." -> "Franzen".
    A named individual is cited by surname alone: given names drop (rule
    10.2.1(g)), the office describes the person and is omitted (10.2.1(e)), and
    only the first party is kept (10.2.1(a)).  A caption that names the person
    by surname alone reads the same once the office shows it to be one:
    "Bowers, Att'y Gen. of Ga." -> "Bowers".  Returns None when the text
    before the first comma is not a personal name, or when the appositive
    begins with a corporate designator that is really part of a firm's name
    ("Sara Lee, Inc."; "Dean Witter Reynolds, Inc.")."""
    head, sep, rest = p.partition(",")
    if not sep:
        return None
    # A government described after a comma is itself, and no Mr. States:
    # "United States, by and through Administrator", "New Hampshire, by
    # Wyman, Attorney General".  (A railroad's cities are not: "New York,
    # Chicago & St. Louis R.R.")
    if head.strip().lower() in _GEO_PARTIES:
        return (head.strip() if _describes_party(rest) or re.match(
            r"\s*(?:by|as|acting|on|in|through)\b", rest, re.IGNORECASE)
            else None)
    lead = re.search(r"[A-Za-z][\w'’.&-]*", rest)
    if lead and re.sub(r"[^a-z]", "", lead.group(0).lower()) in _APPOSITIVE_ENTITY_TERMS:
        return None
    # Only the given-name list reads the words before the comma until what
    # follows it shows them to be a person: the words before a firm's first
    # comma can look like one's name ("Merrill Lynch, Pierce, Fenner &
    # Smith, Inc.").
    surname = _strip_given_names(head, relaxed=False)
    if surname is not None:
        return surname
    # An office title that lost its comma closes the name: "Terry Royal
    # Warden, Okla. State Penitentiary" is Warden Royal.
    words = head.split()
    if (len(words) >= 3 and _word_key(words[-1]) in _TRAILING_OFFICE_WORDS):
        surname = _strip_given_names(" ".join(words[:-1]), person=True)
        if surname is not None:
            return surname
    if not _describes_party(rest):
        return None
    return (_strip_given_names(head, names=names)
            or _strip_given_names(head, person=True)
            or _lone_surname(head))


# Offices only a natural person holds, as a caption sets them after the
# name.  A trustee, receiver or executor may be a bank, and a party "by and
# through its" officers a firm, so those are no evidence of a person here.
_PERSONAL_OFFICE_WORDS = _OFFICE_WORDS | frozenset({
    "president", "vice", "senator", "sen", "representative", "congressman",
    "congresswoman", "chairman", "chairwoman", "chairperson", "officer",
    "deputy", "inspector", "justice", "acting",
})
# …and the capacities only a person is sued in: "individually", "in his
# official capacity".
_PERSONAL_CAPACITY_RE = re.compile(
    r"(?:individually|personally|in\s+(?:his|her)\s+(?:[\w.'’-]+\s+){0,2}"
    r"capacit(?:y|ies))\b",
    re.IGNORECASE,
)


def described_person_surname(name: str, description: str) -> str | None:
    """The surname of the person *name* — a caption's party, ahead of its
    comma — when *description*, what follows the comma, shows it to be a
    person: a generational suffix ("Jr.", "III"), an office only a person
    holds, or a capacity only a person is sued in.  That shows it even where
    the given-name lists don't know the given name: "MARKWAYNE MULLIN,
    SECRETARY, DEPARTMENT OF HOMELAND SECURITY" and "MARKWAYNE MULLIN, JR."
    are Mullin (rules 10.2.1(e), (g)).  None otherwise, or when *name*
    doesn't read as a person's name ("Acme Corp.", "Board of Education",
    "Acme Fund, II")."""
    first = description.split(",", 1)[0].strip()
    if _GENERATIONAL_SUFFIX_RE.fullmatch(first):
        return _strip_given_names(f"{name} {first}")
    words = [_word_key(w) for w in re.split(r"[\s/\-]+", first) if w][:3]
    if not (any(w in _PERSONAL_OFFICE_WORDS for w in words)
            or _PERSONAL_CAPACITY_RE.match(first)):
        return None
    return _strip_given_names(name, person=True)


# Bluebook rule 10.2.1(c): the name of a widely recognized institution is
# abbreviated to its initials.  Google Scholar prints the full name, so map
# the formal long form back to the initials practitioners actually use.  Keyed
# on the full party name (matched exactly) to avoid clobbering longer names
# that merely contain one of these phrases; cabinet departments are left to
# the ordinary "Dep't of …" abbreviation per the Bluebook's own practice.
_WIDELY_RECOGNIZED_INITIALS_RAW: dict[str, tuple[str, ...]] = {
    "SEC": ("Securities and Exchange Commission",),
    "NLRB": ("National Labor Relations Board",),
    "FCC": ("Federal Communications Commission",),
    "FTC": ("Federal Trade Commission",),
    "FEC": ("Federal Election Commission",),
    "FERC": ("Federal Energy Regulatory Commission",),
    "FMC": ("Federal Maritime Commission",),
    "FPC": ("Federal Power Commission",),
    "ICC": ("Interstate Commerce Commission",),
    "CFTC": ("Commodity Futures Trading Commission",),
    "CPSC": ("Consumer Product Safety Commission",),
    "EEOC": ("Equal Employment Opportunity Commission",),
    "NRC": ("Nuclear Regulatory Commission",),
    "NMB": ("National Mediation Board",),
    "NTSB": ("National Transportation Safety Board",),
    "STB": ("Surface Transportation Board",),
    "CFPB": ("Consumer Financial Protection Bureau",),
    "FDIC": ("Federal Deposit Insurance Corporation",),
    "EPA": ("Environmental Protection Agency",),
    "NASA": ("National Aeronautics and Space Administration",),
    "TVA": ("Tennessee Valley Authority",),
    "OPM": ("Office of Personnel Management",),
    "MSPB": ("Merit Systems Protection Board",),
    "FBI": ("Federal Bureau of Investigation",),
    "IRS": ("Internal Revenue Service",),
    "INS": ("Immigration and Naturalization Service",),
    "DEA": ("Drug Enforcement Administration",),
    "FDA": ("Food and Drug Administration",),
    "FAA": ("Federal Aviation Administration",),
    "OSHA": ("Occupational Safety and Health Administration",),
    "CIA": ("Central Intelligence Agency",),
    "SSA": ("Social Security Administration",),
    "USPS": ("Postal Service",),
    "NAACP": ("National Association for the Advancement of Colored People",),
    "ACLU": ("American Civil Liberties Union",),
    "NCAA": ("National Collegiate Athletic Association",),
}


def _initials_key(s: str) -> str:
    """Normalize a party name for the recognized-initials lookup: drop
    punctuation, fold '&' to 'and', and lowercase."""
    s = s.replace("&", " and ")
    s = re.sub(r"[.,'’]", "", s)
    return re.sub(r"\s+", " ", s).strip().lower()


_WIDELY_RECOGNIZED_INITIALS: dict[str, str] = {
    _initials_key(_name): _acr
    for _acr, _names in _WIDELY_RECOGNIZED_INITIALS_RAW.items()
    for _name in _names
}


def _recognized_initialism(party: str) -> str:
    """Rule 10.2.1(c) initials for a widely recognized institution (SEC,
    NLRB, FCC, EPA…), or '' if the party isn't one.  A leading 'United
    States'/'U.S.' is ignored so 'United States Environmental Protection
    Agency' resolves to EPA the same as the bare name."""
    _add_initials_variants()
    key = _initials_key(party)
    # ("National Association for the Advancement of Colored People, Inc." is
    # the NAACP too, 360 U.S. 471.)
    acr = _WIDELY_RECOGNIZED_INITIALS.get(re.sub(r"\s+inc$", "", key))
    if acr:
        return acr
    stripped = re.sub(r"^(?:united states|us)\s+", "", key)
    if stripped != key:
        return _WIDELY_RECOGNIZED_INITIALS.get(stripped, "")
    return ""


# A party identified only by initials — an anonymized individual such as a
# minor ("D.L.", "J.G.G.", "B.J.F.").  Matches 2-4 single capital letters
# however the source spaced or punctuated them ("DL", "D. L.", "J. G. G.").
_INITIALS_ONLY_RE = re.compile(r"[A-Z](?:\s*\.?\s*[A-Z]){1,3}\s*\.?")

# Widely recognized acronym institutions keep bare initials (rule 10.2.1(c)),
# so they're excluded from the anonymized-initials reformatting below.
_RECOGNIZED_ACRONYMS = frozenset(_WIDELY_RECOGNIZED_INITIALS_RAW)


def _format_anonymous_initials(party: str) -> str | None:
    """Privacy practice: a party given only as initials is set with periods
    and no spaces — "DL"/"D. L." -> "D.L.".  Returns None when the party
    isn't a bare run of initials, or is a recognized acronym (SEC, NLRB…)."""
    p = party.strip().strip(",")
    if not _INITIALS_ONLY_RE.fullmatch(p):
        return None
    # Three or four capitals run together are a firm's initials — "IBM",
    # "UPMC" (West Penn Allegheny Health Sys., Inc. v. UPMC, 627 F.3d 85,
    # had become "v. U.P.M.C.") — where a person's are printed apart or with
    # periods ("J. D. B.", "J.G.G.").  Two run together are still a person's:
    # "DL".
    if re.fullmatch(r"[A-Z]{3,4}", p):
        return None
    letters = re.findall(r"[A-Z]", p)
    if "".join(letters) in _RECOGNIZED_ACRONYMS:
        return None
    return "".join(f"{c}." for c in letters)


# Procedural captions (rule 10.2.1(b)): "In re", "Ex parte", "In the Matter
# of".  The prefix is normalized to canonical Bluebook form regardless of the
# source's casing ("Ex Parte Young" -> "Ex parte Young"), and "Matter of" /
# "In the Matter of" fold to "In re".  The party after the prefix is
# abbreviated normally, so an anonymized party still reformats to initials
# ("In re JW" -> "In re J.W.").
# "In the Interest of", a child's case in many states' courts, is one of the
# "similar expressions" rule 10.2.1(b) cites as "In re": "In the Interest of
# J.W." is In re J.W., 645 S.W.3d 726 (Tex. 2022) — and so is Nebraska's "In
# re Interest of Jordon B.".
_PROCEDURAL_PREFIX_RE = re.compile(
    r"^(in\s+re(?:\s+(?:the\s+)?interest\s+of)?|ex\s+parte"
    r"|in\s+the\s+(?:matter|interest)\s+of|matter\s+of)\b[\s,:]*",
    re.IGNORECASE,
)
_PROCEDURAL_CANON = {
    "in re": "In re",
    "ex parte": "Ex parte",
    "in the matter of": "In re",
    "matter of": "In re",
    "in re interest of": "In re",
    "in re the interest of": "In re",
    "in the interest of": "In re",
}


# What a procedural caption says of the proceeding is not the party's name:
# California's "In re Jesse L. Ferguson et al. on Habeas Corpus" (55 Cal. 2d
# 663) is In re Ferguson, and "In re the Application of Jesse L. Ferguson for a
# Writ of Habeas Corpus" is too — an application or a petition is what "In
# re" already says (rule 10.2.1(b)).
_WRIT_TAIL_RE = re.compile(
    r",?\s+(?:on|upon|for)\s+"
    r"(?:(?:an?\s+)?(?:petition|application)\s+for\s+)?"
    r"(?:an?\s+)?(?:writs?\s+of\s+)?habeas\s+corpus\b.*$",
    re.IGNORECASE,
)
_APPLICANT_RE = re.compile(
    r"^(?:the\s+)?(?:application|petition)\s+of\s+", re.IGNORECASE)

# …and so is what a coordinated or consolidated proceeding's caption says of
# the proceeding before naming the matter: "In re Coordinated Pretrial
# Proceedings in Western Liquid Asphalt Cases" is In re W. Liquid Asphalt
# Cases, 487 F.2d 191 (9th Cir. 1973), and "… in Antibiotic Antitrust
# Actions" In re Antibiotic Antitrust Actions.  The proceedings must be
# described as such — coordinated, consolidated, multidistrict or pretrial:
# "In re Grand Jury Proceedings" is the matter's own name.
_PROCEEDING_RE = re.compile(
    r"^(?:the\s+)?(?:(?P<joined>coordinated|consolidated|multi-?district)\s+)?"
    r"(?:(?P<pretrial>pre-?trial)\s+)?proceedings\s+"
    r"(?:in|of|involving|concerning|re:?)\s+(?:the\s+)?(?=[A-Z0-9])",
    re.IGNORECASE)

# Scholar sets the name of an "In re" matter in capitals and the rest of its
# caption in ordinary case — given names, a description of the proceeding,
# a party's role, a companion case's parties, a note: "In re: AIMSTER
# COPYRIGHT LITIGATION. Appeal of: John Deep, Defendant." is In re Aimster
# Copyright Litig.; "In re Coordinated Pretrial Proceedings In WESTERN
# LIQUID ASPHALT CASES." In re W. Liquid Asphalt Cases.
_IN_RE_CAPS_PREFIX_RE = re.compile(
    r"(in\s+re|ex\s+parte|in\s+the\s+matter\s+of|matter\s+of)\b[\s:,]*",
    re.IGNORECASE)
# The small words Scholar leaves in ordinary case inside a capitalized name:
# "LETTER OF REQUEST FROM the CROWN PROSECUTION SERVICE OF the UNITED
# KINGDOM".
_CAPS_RUN_SMALL_WORDS = frozenset({
    "a", "an", "and", "at", "by", "de", "del", "der", "di", "du", "for",
    "from", "in", "la", "le", "of", "on", "the", "to", "van", "von",
})
# What may stand in ordinary case ahead of the name and stays: the kind of
# matter a family or probate court names ("In re Adoption of T.R.M.", "In
# re Estate and Guardianship of TRIESTINA DI CARLO").
_IN_RE_KIND_RE = re.compile(
    r"(?:the\s+)?((?:estate|marriage|adoption|guardianship|custody|welfare|"
    r"parentage|paternity|conservatorship|dependency|detention|commitment)"
    r"(?:\s+(?:and|&)\s+(?:the\s+)?[A-Za-z]+)?\s+of)",
    re.IGNORECASE)
# …and what goes: what "In re" already says (rule 10.2.1(b)).
_IN_RE_LEAD_DROPPED_RE = re.compile(
    r"(?:the\s+)?(?:(?:application|petition)\s+of|(?:(?:coordinated|"
    r"consolidated|multi-?district)\s+)?(?:pre-?trial\s+)?proceedings\s+"
    r"(?:in|of|involving|concerning|re:?))(?:\s+the)?",
    re.IGNORECASE)
_CAPS_RUN_NUMBER_RE = re.compile(r"[#(]?\d[\d,.\-–/]*\)?[,;:]?")


def _caps_run_word(token: str) -> bool:
    """Whether *token* is a word of a capitalized name: "LITIGATION.",
    "INC.,", "T.R.M.", "McCARDLE", "O'BRIEN"."""
    core = token.strip("()[]\"'“”‘’,.;:")
    if not re.search(r"[A-Za-z]", core):
        return False
    return core.upper() == core or bool(_MC_CAPS_SURNAME_RE.fullmatch(core))


def _caps_run_sentence_end(token: str) -> bool:
    """Whether the period *token* ends on closes a sentence — "CASES." —
    rather than an abbreviation or an initial ("INC.", "NO.", "L.",
    "U.S.")."""
    tok = token.rstrip(",;:")
    if not tok.endswith("."):
        return False
    core = tok.strip("()[]\"'“”‘’").rstrip(".")
    if not re.search(r"[A-Za-z]", core):
        return True    # "#156." — a number's sentence period
    return not ("." in core or len(core) == 1
                or core.lower() + "." in _ABBR_PERIOD_TOKENS
                or core.lower() in _TABLE_ABBREVIATIONS)


_ALIAS_CLAUSE_RE = re.compile(
    r",?\s+(?:[adfnpt]/k?/?[aw](?:/k/a)?)\s.*?(?=,?\s+Debtors?\b|\.\s+(?-i:[A-Z])|"
    r"\s+v\.\s|$)", re.IGNORECASE)


def in_re_caps_name(caption: str) -> str | None:
    """The name of a mixed-case "In re" (or "Ex parte") caption whose matter
    Scholar set in capitals — "In re WESTERN LIQUID ASPHALT CASES" — with
    the capitals as the caption gives them, for the caller to case; or
    None when the caption isn't one such."""
    m = _IN_RE_CAPS_PREFIX_RE.match(caption or "")
    if not m:
        return None
    prefix = _PROCEDURAL_CANON.get(re.sub(r"\s+", " ", m.group(1).lower()))
    # Another name the same party goes by is not its name: "In re Carl T.
    # MITCHELL, P/K/A Twista, Debtor".
    body = _ALIAS_CLAUSE_RE.sub("", caption[m.end():])
    # The kind of matter in capitals with the name, the given names between in
    # ordinary case: "In re the DETENTION OF Donald HENRICKSON".
    kind = _IN_RE_KIND_RE.match(body)
    if (kind and kind.group(1).split()[0].isupper()
            and re.match(r"\s+(?:[A-Z][a-z][\w'’-]*\s+|[A-Z]\.\s*)+[A-Z]{2}",
                         body[kind.end():])):
        lead = re.sub(r"\bOf\b", "of", re.sub(r"\bAnd\b", "and",
                                              kind.group(1).title()))
        rest = re.sub(r"^\s+(?:[A-Z][a-z][\w'’-]*\s+|[A-Z]\.\s*)+", " ",
                      body[kind.end():])
        body = lead + rest
    tokens = body.split()
    # A lone initial opens no name: "Felix M. PALACIOS" is Palacios.
    start = next((i for i, t in enumerate(tokens) if _caps_run_word(t)
                  and len(re.sub(r"[^A-Za-z]", "", t)) >= 2), None)
    if prefix is None or start is None:
        return None
    # A number can open the name: "IN RE: 2016 PRIMARY ELECTION".
    while start > 0 and re.fullmatch(r"\d[\d,.\-–/]*", tokens[start - 1]):
        start -= 1
    end = start
    while end < len(tokens):
        tok = tokens[end]
        if (_caps_run_word(tok) or tok == "&"
                or _CAPS_RUN_NUMBER_RE.fullmatch(tok)):
            end += 1
            if _caps_run_sentence_end(tok):
                break
        elif (tok.lower() in _CAPS_RUN_SMALL_WORDS
              and end + 1 < len(tokens)
              and (_caps_run_word(tokens[end + 1])
                   or _CAPS_RUN_NUMBER_RE.fullmatch(tokens[end + 1]))):
            end += 1
        else:
            break
    while end > start and (tokens[end - 1] == "&"
                           or tokens[end - 1].lower() in _CAPS_RUN_SMALL_WORDS):
        end -= 1
    run, lead = tokens[start:end], " ".join(tokens[:start])
    after = " ".join(tokens[end:])
    # A caption all in capitals can't say which of them is the name.
    if not re.search(r"[a-z]", lead + " " + after):
        return None
    # A relator is the party's own (rule 10.2.1(b)), left to the reading
    # that knows one; who a party acts on behalf of goes with the rest
    # ("NONHUMAN RIGHTS PROJECT, INC., on Behalf of HAPPY").
    if re.match(r"ex\s+rel\b", after, re.IGNORECASE):
        return None
    firm = any(t == "&" or _CAPS_ENTITY_SUFFIX_RE.fullmatch(t.rstrip(","))
               for t in run)
    kind = _IN_RE_KIND_RE.fullmatch(lead)
    if kind:
        lead = kind.group(1) + " "
    elif (not lead or lead.lower() == "the"
          or _IN_RE_LEAD_DROPPED_RE.fullmatch(lead)):
        lead = ""
    elif not firm and all(re.fullmatch(r"[A-Z][a-z'’-]+\.?|(?:[A-Z]\.)+|[A-Z]",
                                       t) for t in lead.split()):
        lead = ""       # a person's given names: the capitals are the surname
    else:
        return None     # words this can't account for: the old reading
    name = " ".join(run).strip(" ,;:")
    if _caps_run_sentence_end(run[-1]):
        name = name[:-1].rstrip(" ,;:")
    name = in_re_title(name)
    return f"{prefix} {lead}{name}" if name else None


def in_re_title(name: str) -> str:
    """An in-re matter's title without what the caption runs on with after it:
    its docket designation — "BEEF INDUSTRY ANTITRUST LITIGATION, MDL DOCKET
    NO. 248" (600 F.2d 1148) — or the first party of the case brought under
    it — "DUAL-DECK VIDEO CASSETTE RECORDER ANTITRUST LITIGATION, GO-VIDEO,
    INC." (11 F.3d 1460).  A litigation's title ends with the word."""
    name = re.sub(r"\s*,\s*(?:MDL\s+(?:DOCKET\s+)?|DOCKET\s+)NOS?\.?\s.*$",
                  "", name or "", flags=re.IGNORECASE)
    return re.sub(r"^(.*?\bLITIGATION)\s*,\s*\S.*$", r"\1", name,
                  flags=re.IGNORECASE)


# A lowercase "and" or "&" opening a party in ordinary case: "… UNIVERSITY
# and Teresa Dobrzykowski", "… COLLEGE and Lexington Insurance Company".
# One in capitals ("SECURITIES AND EXCHANGE COMMISSION") is inside a name.
_CAPS_PARTY_LIST_BREAK_RE = re.compile(
    r",?\s+(?:and|&)\s+(?=(?:the\s+)?[A-Z][a-z])")


def _caps_name_word(token: str) -> bool:
    """Whether *token* names someone in capitals — "BECK", "GILL", "DOE" —
    rather than being a firm's legal form ("INC."), a suffix ("III") or
    initials ("M.D.", "U.S."), which ordinary case sets in capitals too."""
    core = token.strip("()[]\"'“”‘’,.;:")
    return (_caps_run_word(token) and "." not in core
            and len(re.sub(r"[^A-Za-z]", "", core)) >= 3
            and not _CAPS_ENTITY_SUFFIX_RE.fullmatch(core)
            and not re.fullmatch(r"[IVX]+", core))


def first_party_in_capitals(side: str) -> str:
    """One side of a caption, cut where the party set in capitals ends and
    the parties listed after it in ordinary case begin (rule 10.2.1(a)).

    The reporter sets the party a case is named by in capitals — a firm's
    or an institution's whole name, a person's surname — and the rest of the
    caption in ordinary case: "The TRUSTEES OF INDIANA UNIVERSITY and Teresa
    Dobrzykowski, Defendants." is the Trustees alone (Isabell v. Trs. of
    Ind. Univ., 432 F. Supp. 3d 786, had been cited "… & Teresa
    Dobrzykowski"), "CARTHAGE COLLEGE and Lexington Insurance Company" is
    Carthage College, and "Noah BANK and Edward Shin" is Bank.

    *side* is returned whole when it says nothing so plain: a caption in
    one case throughout, a firm's own "& Co." after its capitals ("MORGAN
    STANLEY & Co."), a name in capitals again after the "and" (persons,
    "Robert SMITH and Mary SMITH", whom other rules read, or a consolidated
    caption), or an in-re matter, whose capitals are the matter's
    (:func:`in_re_caps_name`)."""
    if _IN_RE_CAPS_PREFIX_RE.match(side):
        return side
    for m in _CAPS_PARTY_LIST_BREAK_RE.finditer(side):
        head = side[:m.start()].split()
        if (not head or not _caps_run_word(head[-1])
                or len(re.sub(r"[^A-Za-z]", "", head[-1])) < 2):
            continue
        rest = side[m.end():].split()
        # A vessel's name in quotation marks is the reporter's typography
        # for the res, not a party set in capitals: "Captain Manuel SALAZAR
        # and the Crew of the Vessel “ATLANTIC SUN” and Salem Port
        # Authority" is Salazar (881 F.2d 73).
        unquoted = re.sub(r"[“\"][^”\"]*[”\"]", " ", side[m.end():]).split()
        if (re.sub(r"[^a-z]", "", rest[0].lower()) in _APPOSITIVE_ENTITY_TERMS
                or any(_caps_name_word(t) for t in unquoted)):
            return side
        return side[:m.start()]
    return side


# A group of cases decided together that the reporter heads with a popular
# name — "SLAUGHTER-HOUSE CASES.", "CIVIL RIGHTS CASES.", "LEGAL TENDER
# CASES." — is cited by that name alone, not by the first of the captions
# set under it: Slaughter-House Cases, 83 U.S. (16 Wall.) 36 (1873); Civil
# Rights Cases, 109 U.S. 3 (1883); Legal Tender Cases, 79 U.S. (12 Wall.)
# 457 (1871).  The name is a title, not a party's, so table T6 has no word
# of it to abbreviate (never "C.R. Cases").
_COLLECTIVE_NAME_RE = re.compile(
    r"\s*(?:the\s+)?(?P<name>\S+(?:\s+\S+){0,7}?\s+cases)(?:\.|[;:]|$)",
    re.IGNORECASE)
# A single case's popular name is a title too, where it is the whole caption
# — "CHILD LABOR TAX CASE." (259 U.S. 20) is the Child Labor Tax Case, never
# "Child Lab. Tax Case".  As a heading over a party caption ("LOTTERY CASE.
# CHAMPION v. AMES.") it gives way to the caption.
_SINGLE_CASE_NAME_RE = re.compile(
    r"\s*(?:the\s+)?(?P<name>\S+(?:\s+\S+){0,7}?\s+case)\.?\s*$",
    re.IGNORECASE)
# A heading's first word that says how many cases, or that they were heard
# together, rather than naming them: "CONSOLIDATED CASES.", "SAME CASES."
_COLLECTIVE_GENERIC_WORDS = frozenset({
    "the", "all", "both", "these", "those", "other", "same", "such",
    "several", "related", "companion", "consolidated", "combined",
    "joined", "joint", "cross", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve",
})


def collective_case_name(caption: str) -> str | None:
    """The popular name a caption opens with when it heads a group of cases
    — "SLAUGHTER-HOUSE CASES. THE BUTCHERS' BENEVOLENT ASSOCIATION … v. …"
    is "SLAUGHTER-HOUSE CASES" — without its "The" (rule 10.2.1(d): "The
    Prize Cases" are Prize Cases) and in the caption's own casing, for the
    caller to case; or None when the caption opens with no such name."""
    m = (_COLLECTIVE_NAME_RE.match(caption or "")
         or _SINGLE_CASE_NAME_RE.match(caption or ""))
    if not m:
        return None
    name = m.group("name")
    words = name.split()
    # A name the caption gives "v." in, or that a procedural prefix opens
    # ("In re Marriage Cases"), is the party caption's own.
    if (any(w.lower() in ("v.", "vs.", "v", "vs") for w in words)
            or _PROCEDURAL_PREFIX_RE.match(name)
            or words[0].lower().strip(",.") in _COLLECTIVE_GENERIC_WORDS
            or not re.search(r"[^\W\d_]{3}", " ".join(words[:-1]))):
        return None
    # …and a sentence ends nowhere in it ("…ET AL. GRAIN CASES" would be
    # another caption's tail).
    if any(_caps_run_sentence_end(w) for w in words[:-1]):
        return None
    return name


# Groups of cases decided together and cited by the group's name, which a
# caption source may leave out altogether: Google Scholar heads 109 U.S. 3
# with the five cases' own captions — "United States v. Stanley. U.S. v.
# Ryan. U.S. v. Nichols. …" — and the name they are cited by, Civil Rights
# Cases, 109 U.S. 3 (1883), nowhere.  (A caption that opens with the name
# is read by collective_case_name.)  Each by every citation of its report.
_GROUP_CASE_NAMES = {
    "Civil Rights Cases": ("109 U.S. 3", "3 S. Ct. 18", "27 L. Ed. 835"),
}


def _group_cite_key(cite: str) -> str:
    """*cite* compared without its spacing, periods or case: "109 U. S. 3"
    is "109 U.S. 3"."""
    return re.sub(r"[\s.]+", "", cite or "").lower()


_GROUP_CASE_NAME_BY_CITE = {
    _group_cite_key(cite): name
    for name, cites in _GROUP_CASE_NAMES.items() for cite in cites
}


def word_in_full(abbreviation: str, words: "list[str]") -> str | None:
    """The one of *words* that the tables abbreviate as *abbreviation*
    ("Refining" for "Refin."), or the only word they abbreviate so
    ("Railway"), or None.  A company's designator, "Co.", is not spelled out
    even in a sentence, and "St." is as often a saint as a street."""
    if (not re.search(r"[.'’]", abbreviation) or abbreviation in (
            "Co.", "Corp.", "Inc.", "Ltd.", "Bros.", "St.")):
        return None
    for word in words:
        low = word.lower()
        for table in (_T6_PLURAL, _T6_SINGULAR, _T10_WORDS, _T10_CITY_WORDS):
            if table.get(low) == abbreviation:
                return word
        # (A plural is its singular's abbreviation and an "s".)
        one = _T6_SINGULAR.get(low[:-1]) if low.endswith("s") else None
        if one and abbreviation in (one[:-1] + "s.", one + "s"):
            return word
    only = {word for table in (_T6_SINGULAR, _T10_WORDS, _T10_CITY_WORDS)
            for word, short in table.items() if short == abbreviation}
    return only.pop().title() if len(only) == 1 else None


def group_case_name(*cites: str) -> str | None:
    """The name a group of cases reported together is cited by, when one
    of *cites* is the group's report (see _GROUP_CASE_NAMES) — "Civil
    Rights Cases" for "109 U.S. 3" — or None.  Two cases can begin on one
    page of the other reporters, and a U.S. Reports citation then tells which
    it is: Osborne v. Adams County, 109 U.S. 1, is at 27 L. Ed. 835 too."""
    cites = tuple(str(cite or "") for cite in cites)
    cites = tuple(c for c in cites if re.match(r"\d+ U\. ?S\. \d", c)) or cites
    for cite in cites:
        name = _GROUP_CASE_NAME_BY_CITE.get(_group_cite_key(cite))
        if name:
            return name
    return None


# Ejectment cases whose claimant the courts settled on citing by a form
# of its party the caption does not set (see ejectment_case_names), and
# settled so plainly that the count of citing opinions is not asked: Scholar
# captions 59 U.S. 272 "JOHN DEN, ex dem. JAMES B. MURRAY …" and the case is
# Murray's Lessee v. Hoboken Land & Improvement Co., 59 U.S. (18 How.) 272
# (1856).  The first party each is cited by, by every citation of its
# report.
_SETTLED_FIRST_PARTIES = {
    "Murray's Lessee": ("59 U.S. 272", "18 How. 272", "15 L. Ed. 372"),
}
_SETTLED_FIRST_PARTY_BY_CITE = {
    _group_cite_key(cite): party
    for party, cites in _SETTLED_FIRST_PARTIES.items() for cite in cites
}


def settled_case_name(name: str, *cites: str) -> str | None:
    """*name*, a case name in any of its forms, with the first party the
    courts cite it by when one of *cites* is the report of a case in
    _SETTLED_FIRST_PARTIES — "Den v. Hoboken Land & Improvement Co." at
    "59 U.S. 272" is "Murray's Lessee v. Hoboken Land & Improvement Co."
    — or None."""
    for cite in cites:
        party = _SETTLED_FIRST_PARTY_BY_CITE.get(
            _group_cite_key(str(cite or "")))
        if party:
            sides = _V_SPLIT_RE.split(name or "", maxsplit=1)
            return f"{party} v. {sides[1]}" if len(sides) == 2 else None
    return None


# Cases a source dates by the term of court they were decided in, where the
# year of decision is what is cited (rule 10.5): Scholar heads 59 U.S. 272
# "(1855)", its December Term, and Murray's Lessee was decided in 1856.  By
# every citation of the report.
_DECISION_YEAR_BY_CITE = {
    _group_cite_key(cite): year
    for cites, year in (
        (("59 U.S. 272", "18 How. 272", "15 L. Ed. 372"), "1856"),
    ) for cite in cites
}


def settled_year(*cites: str) -> str | None:
    """The year a case was decided, when one of *cites* is the report of a
    case its source dates otherwise (see _DECISION_YEAR_BY_CITE), or None."""
    for cite in cites:
        year = _DECISION_YEAR_BY_CITE.get(_group_cite_key(str(cite or "")))
        if year:
            return year
    return None


# A caption that names one party, as the petitioner or the applicant, and no
# adversary — "NIELSEN, Petitioner." (131 U.S. 176) — is that party's
# petition or application, which rule 10.2.1(b) cites "In re" ("petition
# of", "application of" and similar expressions): In re Nielsen, 131 U.S.
# 176 (1889), as Brown v. Ohio, 432 U.S. 161, 168 (1977), cites it.
_LONE_PETITIONER_RE = re.compile(
    r"^(?P<party>[^,].*?),?\s+(?:petitioners?|applicants?)\b[.,;:]?"
    r"(?:\s*(?:on|for\s+(?:a\s+)?writ\s+of)\s+habeas\s+corpus\b\.?)?\s*$",
    re.IGNORECASE)


def cut_in_re_companions(caption: str) -> str:
    """An "In re" or "Ex parte" *caption* cut at its "et al.", which closes
    the matter's name whatever comes after: "Ex parte Quirin et al.[1] and
    United States ex rel. Quirin et al." (317 U.S. 1) is Ex parte Quirin."""
    if not re.match(r"\s*(?:in\s+re|ex\s+parte|(?:in\s+the\s+)?matter\s+of)\b",
                    caption or "", re.IGNORECASE):
        return caption
    return re.sub(r",?\s+et\s+als?\b\.?(?:\s*\[[^\]]{1,6}\])?"
                  r"(?:\s+(?:and|&)\s.*)?$", "", caption, count=1,
                  flags=re.IGNORECASE)


def in_re_for_petition(caption: str) -> str | None:
    """*caption* as the "In re" matter it is when it names a lone
    petitioner or applicant and no adversary — "NIELSEN, Petitioner." is
    "In re NIELSEN, Petitioner." — for the procedural-caption reading to
    finish; or None for any other caption."""
    text = re.sub(r"\s+", " ", caption or "").strip()
    if (not text or _V_SPLIT_RE.search(text)
            or re.search(r"\b(?:versus|against|respondents?|appellees?|"
                         r"defendants?)\b", text, re.IGNORECASE)
            or _PROCEDURAL_PREFIX_RE.match(text)):
        return None
    m = _LONE_PETITIONER_RE.match(text)
    if not m or not re.search(r"[^\W\d_]{2}", m.group("party")):
        return None
    return "In re " + text


# Where the one party a procedural caption is cited by ends (rule 10.2.1(a),
# (b)): at an appositive describing it — "a Pennsylvania Corporation", "an
# Infant" — or its role in the proceeding, "Bankrupt", "Debtor", after which a
# bankruptcy caption runs on to the creditors: "In the Matter of Lenrick
# Sales, Inc., a Pennsylvania Corporation, Bankrupt, James Talcott, Inc., …,
# Factors" is In re Lenrick Sales, Inc.  ("a/k/a" is no appositive.)
_PROCEDURAL_PARTY_END_RE = re.compile(
    r",\s*(?:an?\s+(?=[A-Za-z])"
    r"|(?:alleged\s+|involuntary\s+)?(?:bankrupts?|debtors?"
    r"(?:[\s-]+in[\s-]+possession)?)\b)",
    re.IGNORECASE)


_SPOUSES_RE = re.compile(
    r"(?P<kind>(?:the\s+)?marriage\s+of)\s+(?P<one>[^,&]+?),?\s+(?:and|&)\s+"
    r"(?P<other>[^,&]+)$", re.IGNORECASE)


def _spouses(matter: str) -> str:
    """A "Marriage of" two people by the surname they share, or by each one's:
    "Marriage of Gloria Loucille and Robert William Brown" is the Marriage of
    Brown."""
    m = _SPOUSES_RE.fullmatch(matter.strip())
    if not m:
        return matter
    one, other = m.group("one").split(), m.group("other").split()
    # One surname between them says so, whatever their given names:
    # "Matthew R. Severin and Bouaphan S. Severin".
    if (len(one) > 1 and len(other) > 1 and is_given_name(one[0])
            and one[-1].lower() == other[-1].lower()):
        return f"{m.group('kind')} {other[-1]}"
    if len(other) < 2 or not is_given_name(other[0]):
        return matter
    last = _strip_given_names(m.group("other").strip(), relaxed=False)
    if last is None:
        return matter
    if one[-1].lower() == other[-1].lower() or (
            is_given_name(one[0])
            and (len(one) == 1 or not _strip_given_names(
                m.group("one").strip(), relaxed=False)
                 or is_given_name(one[-1]))):
        return f"{m.group('kind')} {last}"
    first = _strip_given_names(m.group("one").strip(), relaxed=False)
    return f"{m.group('kind')} {first} & {last}" if first else matter


def _first_of_firms(matter: str) -> str:
    """The first of the firms an "In re" caption lists as petitioners — "In re
    Burlington Northern, Inc., Burlington Northern Railroad Co., Union
    Pacific Corp., …" (822 F.2d 518) — and not a title that runs on past a
    firm's name to say what the matter is ("In re Enron Corp. Securities
    Litigation")."""
    if re.search(r"\b(?:litig(?:ation|\.)?|cases?|proceedings?|rules?|"
                 r"investigation|arbitration|between|sec(?:urities|\.)|antitrust|liab(?:ility|\.)|"
                 r"patents?|claims?|derivative|bankr(?:uptcy|\.)?)\b", matter,
                 re.IGNORECASE):
        return matter
    for m in _ENTITY_LIST_BREAK_RE.finditer(matter):
        before = _word_key(matter[:m.start()].rsplit(None, 1)[-1])
        after = [_word_key(w) for w in matter[m.end():].split()]
        if (before in _LIST_CLOSING_DESIGNATORS and after
                and after[0] not in _APPOSITIVE_ENTITY_TERMS
                and (any(w in _LIST_CLOSING_DESIGNATORS for w in after)
                     or re.fullmatch(r"\s*(?:[A-Z]\.\s?)+", matter[m.end():]))):
            return matter[:m.start()]
    return matter


def _format_procedural(party: str, *, recognize_initials: bool,
                       names: _OpinionNames | None = None) -> str | None:
    """Canonicalize a procedural-phrase prefix and abbreviate the party that
    follows: "Ex Parte Young" -> "Ex parte Young", "In Re JW" -> "In re J.W.",
    "In the Matter of Smith" -> "In re Smith".  Returns None when the party
    carries no such prefix."""
    m = _PROCEDURAL_PREFIX_RE.match(party)
    if not m:
        return None
    rest = party[m.end():].strip()
    # Every procedural phrase but the first is omitted (rule 10.2.1(b)):
    # "Ex parte In re Smith" is Ex parte Smith, "In re Matter of Smith" In
    # re Smith.
    again = _PROCEDURAL_PREFIX_RE.match(rest)
    while again and rest[again.end():].strip():
        rest = rest[again.end():].strip()
        again = _PROCEDURAL_PREFIX_RE.match(rest)
    end = _PROCEDURAL_PARTY_END_RE.search(rest)
    if end:
        rest = rest[:end.start()].strip(" ,")
    writ = _WRIT_TAIL_RE.search(rest)
    if writ:
        rest = _APPLICANT_RE.sub("", rest[:writ.start()]).strip(" ,")
    applicant = _APPLICANT_RE.match(rest)
    # "Application of" a person is that person's matter; one of the United
    # States "for an Order …" is cited as the application it is.
    if applicant and _strip_given_names(
            _strip_party_designations(rest[applicant.end():]),
            relaxed=False) is not None:
        rest = rest[applicant.end():]
    proceeding = _PROCEEDING_RE.match(rest)
    if (proceeding and (proceeding.group("joined")
                        or proceeding.group("pretrial"))
            and rest[proceeding.end():].strip(" ,.")):
        rest = rest[proceeding.end():]
    if not rest:
        return None
    rest = _first_of_firms(_spouses(rest))
    prefix = _PROCEDURAL_CANON[re.sub(r"\s+", " ", m.group(1).lower())]
    party = _abbreviate_party(rest, recognize_initials=recognize_initials,
                              names=names)
    return f"{prefix} {party}"


def _is_bare_place(place: str) -> bool:
    """Whether a municipal unit's place part ("<Unit> of <place>") is just the
    place's proper name rather than a place followed by an institution.  A
    trailing institution shows up as a nested "… of …" phrase ("Department of
    Parks") or as a T6 word sitting after the place name — i.e. after a word
    that is not itself a T6 word ("New York Police Department").  A T6 word that
    *leads* the name is part of the place, not a descriptor, and is kept:
    "Commerce" (the city), "Central Falls".  A conjunction or a comma joins
    two parties, never two words of one place ("Ky. & Pike County")."""
    if re.search(r"\bof\b|\band\b|[&,]", place, re.IGNORECASE):
        return False
    seen_plain = False
    for w in place.split():
        if w.replace("’", "'").lower().rstrip(".,'") in _T6_WORDS:
            if seen_plain:
                return False
        else:
            seen_plain = True
    return True


# Rule 10.2.1(d)'s in rem exception can also reach a party inside an
# adversary caption ("United States v. The Amistad", 40 U.S. 518).  A vessel
# in that position cannot be told from an ordinary entity's article ("v. The
# Boeing Co."), so the known ships are listed by name, mapped to their
# canonical citation form.
_IN_REM_ADVERSARY_PARTIES = {
    "the amistad": "The Amistad",
}

# …and a caption may say so itself.  The reporter sets a vessel's name in
# quotation marks, and lists her appurtenances after it: "The “ATLANTIC
# SUN,” Her Engines, Boilers, etc." (Salazar v. The Atlantic Sun, 881 F.2d 73)
# is the res, which "Atl. Sun" lost.  The names a caption marks so, while
# abbreviate_case_name reads it (see _in_rem_res_names).
_IN_REM_RES: contextvars.ContextVar = contextvars.ContextVar(
    "bluebook_in_rem_res", default=frozenset())
_QUOTED_RES_RE = re.compile(r"the\s+[“\"]\s*([^”\"]+?)[\s.,;]*[”\"]",
                            re.IGNORECASE)
_APPURTENANCED_RES_RE = re.compile(
    r"the\s+([^,;]+?),?\s+(?:her|its)\s+(?:engines?|boilers?|tackle|apparel|"
    r"cargo|furniture|equipment|appurtenances)\b", re.IGNORECASE)


def _res_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def _in_rem_res_names(name: str, body_text: str = "") -> frozenset:
    """The parties of a "v." caption marked as the res of an in rem action —
    by the caption's own words, "The" before a quoted name or a name her
    appurtenances follow, or by the opinion's, which calls it a vessel: "The
    schooner Little Charles, with her tackle …" (United States v. The Little
    Charles, 26 F. Cas. 979) — by their comparison keys ("atlantic sun")."""
    sides = re.split(r"\s+vs?\.\s+", name or "")
    if len(sides) < 2:
        return frozenset()
    found = set()
    for side in sides:
        side = side.strip()
        m = _QUOTED_RES_RE.match(side) or _APPURTENANCED_RES_RE.match(side)
        if m:
            found.add(_res_key(m.group(1)))
            continue
        named = re.match(r"the\s+([^,;]+?)[\s.]*(?:[,;]|$)", side,
                         re.IGNORECASE)
        if named and body_text and re.search(
                r"\b(?:%s)\s+%s\b" % (_VESSEL_WORD_ALT,
                                      r"\s+".join(map(re.escape,
                                                      named.group(1).split()))),
                body_text, re.IGNORECASE):
            found.add(_res_key(named.group(1)))
    return frozenset(found)


_VESSEL_WORD_ALT = "|".join(sorted(_VESSEL_WORDS | {"steamship"},
                                   key=len, reverse=True))


def _institution_word(word: str) -> bool:
    """Whether *word* is one an institution's name is made of — a T6 word
    spelled out or abbreviated ("University", "Trs.", "Dep't") or a
    business's ("Bank", "Studios")."""
    key = _word_key(word)
    return (word.replace("’", "'").lower().rstrip(".") in _T6_WORDS
            or (bool(key) and key in _T6_ABBREVIATION_KEYS)
            or word.lower() in _ORG_WORDS)


def is_institution_word(word: str) -> bool:
    """Whether *word* is one an institution's or a business's name is made
    of, for name_corrections."""
    return _institution_word(word.strip(","))


def is_given_name(word: str) -> bool:
    """Whether *word* is a given name, or an initial."""
    return bool(_INITIAL_RE.fullmatch(word)) or _is_known_given_name(word)


def is_state_name(text: str) -> bool:
    """Whether *text* is a state's name, in full."""
    return _is_state(_place_words(text))


def _names_institution(text: str) -> bool:
    """Whether *text* names an institution, not a person: "Trustees of
    Indiana University", "Warner Bros." — never "Oliver North", whose T6
    word is his surname — nor one named for a person, whose name may go on
    past an "&" ("Law Offices of John Doe & Jane Roe")."""
    named_for = re.split(r"\s+of\s+", text)[-1]
    return (any(_institution_word(w) for w in text.split())
            and _strip_given_names(text, relaxed=False) is None
            and _strip_given_names(named_for, relaxed=False) is None)


def _continues_party(rest: str) -> bool:
    """Whether what follows a party's comma goes on naming that party — a
    department or board of it, "City of L.A., Dep't of Water & Power" —
    rather than naming another party ("Doe Crupi") or describing this one
    ("a Mun. Corp.")."""
    words = rest.split(",", 1)[0].split()
    if not words or words[0].lower() in ("a", "an"):
        return False
    return any(_institution_word(w) for w in words[:2])


def _municipal_party(p: str) -> str | None:
    """*p* as the whole of a municipal unit, its unit word spelled out —
    "City of New York", "Village of Arlington Heights", "Clayton County" — or
    None when *p* is something more.

    Such a party is one geographic unit, which rule 10.2.2 leaves
    unabbreviated.  A unit in suffix form ("Cook County", "New York City",
    "Atlantic City") is identified by its trailing unit word, so the words
    ahead are always the place's proper name — a T6 word among them
    ("Atlantic", "Central") belongs to that name, not to an institution.  A
    larger entity puts the unit word mid-name ("Cook County Bd. of Rev."),
    where the '$' anchor no longer matches, and an institution can end in one
    ("Sch. Dist. of Abington Twp."), which the bare-place test turns away."""
    p = p.strip()
    m = _MUNICIPAL_RE.match(p)
    if m and _is_bare_place(m.group(2)):
        return (f"{_spelled_unit(m.group(1))} of "
                f"{_place_in_full(m.group(2))}")
    suffix = _GEO_SUFFIX_RE.match(p)
    if suffix and _is_bare_place(suffix.group(1)):
        return (f"{_place_in_full(suffix.group(1))} "
                f"{_spelled_unit(suffix.group(2))}")
    return None


# A firm's legal form, as it closes the firm's name ("Inc.", "L.L.C.",
# "A/S", "S.p.A."), keyed by its letters and slashes.
_LEGAL_FORM_KEYS = frozenset({
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc",
    "llp", "lllp", "lp", "pllc", "ltd", "limited", "plc", "pc", "na", "fsb",
    "sa", "spa", "ag", "nv", "bv", "gmbh", "ab", "oy", "kk", "pty",
    "a/s", "k/s", "s/a", "i/s",
})


def _complete_firm_name(segment: str) -> bool:
    """Whether *segment* is a whole firm's name: a name, then its legal
    form ("Novo Nordisk A/S", "Novo Nordisk, Inc.")."""
    words = segment.strip(" ,;").split()
    if len(words) < 2:
        return False
    key = re.sub(r"[^a-z/]", "", words[-1].lower())
    return key in _LEGAL_FORM_KEYS and any(
        re.search(r"[A-Za-z]", w) for w in words[:-1])


# A national bank's legal form spelled out, closing its name: after a comma,
# or straight after a bank's or trust company's own name.  Leading a name it
# is none ("National Association of Realtors").
_NATIONAL_ASSOCIATION_RE = re.compile(
    r"(?<=\S)(,\s*|(?:(?<=bank)|(?<=trust))\s+)national\s+association\.?$",
    re.IGNORECASE)


_NUMBERED_PARTY_RE = re.compile(r"(.+?),?\s+(\(?No\.\s?\d+\)?)")
_STATE_BETWEEN_RE = re.compile(
    r"^((?:[\w.'’-]+\s+){1,3}(?:County|Parish|City)|"
    r"(?:City|Town|County)\s+of(?:\s+[\w.'’-]+){1,3}),\s*([^,]+),\s*"
    r"(?=(?:Board|School|Department|Dep['’]t|Commission|Police|Sheriff['’]s)"
    r"\b)", re.IGNORECASE)


def county_board_joined(party: str) -> str:
    """*party* without the state a caption sets between a county or a city
    and its board (see _STATE_BETWEEN_RE)."""
    m = _STATE_BETWEEN_RE.match(party)
    if m and _is_state(_place_words(m.group(2).lower())):
        return f"{m.group(1)} {party[m.end():]}"
    return party


# States' postal codes, as a docket clerk's caption writes them ahead of an
# institution's name — "IL BD. OF ELECTIONS" — less those that are words or
# another abbreviation ("In", "Or.", "Co.", "Me").
_POSTAL_STATES = {
    "il": "Illinois", "ks": "Kansas", "tx": "Texas", "wi": "Wisconsin",
    "fl": "Florida", "ct": "Connecticut", "tn": "Tennessee",
    "mn": "Minnesota", "mt": "Montana", "az": "Arizona", "ak": "Alaska",
    "ca": "California", "ny": "New York", "nj": "New Jersey",
    "nv": "Nevada", "nh": "New Hampshire", "nm": "New Mexico",
    "nc": "North Carolina", "nd": "North Dakota", "sc": "South Carolina",
    "sd": "South Dakota", "wv": "West Virginia", "wy": "Wyoming",
    "ky": "Kentucky", "va": "Virginia", "ga": "Georgia", "md": "Maryland",
    "mi": "Michigan", "ut": "Utah", "ri": "Rhode Island", "ar": "Arkansas",
}


def _postal_state_spelled(p: str) -> str:
    m = re.match(r"([A-Z][A-Za-z])\.?\s+(?=(\S+))", p)
    state = _POSTAL_STATES.get(m.group(1).lower()) if m else None
    if not state or not (_institution_word(m.group(2))
                         or m.group(2).lower() == "state"):
        return p
    return f"{state} {p[m.end():]}"


def _parenthetical_settled(p: str) -> str:
    """*p* less a place set in parentheses after it, which describes the
    party ("PENNSYLVANIA (CITY OF JEANNETTE)", 319 U.S. 105; "CORPORACIÓN
    CIMEX, S. A. (CUBA)"), and with the capitals of the initials it is known
    by ("Students Challenging Regulatory Agency Procedures (Scrap)", 412
    U.S. 669, is SCRAP)."""
    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)\s*", p)
    if not m:
        return p
    name, inside = m.group(1), m.group(2).strip()
    if _is_place(inside) or inside.lower() in _FOREIGN_PLACES:
        return name.rstrip(" ,")
    if re.fullmatch(r"[A-Z][A-Za-z]{2,7}", inside):
        initials = "".join(w[0] for w in re.findall(r"[A-Za-z][\w'’]*", name)
                           if w.lower() not in _SMALL_MIDWORD)
        if initials.lower().endswith(inside.lower()):
            return f"{name} ({inside.upper()})"
    return p


#: Countries a foreign company's name has in parentheses after it.
_FOREIGN_PLACES = frozenset({
    "cuba", "canada", "mexico", "panama", "france", "germany", "italy",
    "japan", "china", "hong kong", "india", "israel", "spain", "ireland",
    "england", "great britain", "u.k", "u.k.", "uk", "bermuda", "bahamas",
})


def _first_of_two(first: str, second: str, joint: str,
                  names: _OpinionNames | None) -> str | None:
    """The one of two parties joined in a caption that the case is cited by
    (rule 10.2.1(a)), where neither's words alone show there are two; or
    None where they are one name.

    A person and an officer, "TRUAX AND THE ATTORNEY GENERAL OF THE STATE OF
    ARIZONA" (239 U.S. 33); an agency and a person, "INTERSTATE COMMERCE
    COMMISSION AND YOUNG" (219 U.S. 498); the United States and its own
    corporation (263 U.S. 341).  And two people named by surname, "GUINN AND
    BEAL" (238 U.S. 347): a firm's name has the "&" its sign had ("DAMES &
    MOORE", 453 U.S. 654), but many a report spells that out too, so only an
    opinion that names one of them without the other shows them to be two."""
    person = _lone_surname(first)
    if person and re.match(r"(?:the\s+)?(?:attorney\s+general|att['’]y\s+gen|"
                           r"governor|secretary\s+of|commissioner\s+of)\b",
                           second, re.IGNORECASE):
        return person
    other = _lone_surname(second)
    if other and _recognized_initialism(first):
        return _recognized_initialism(first)
    if (_place_in_full(first).lower() == "united states"
            and re.match(r"(?:United States|U\.\s?S\.)\s", second)):
        return "United States"
    if (person and other and joint.lower() == "and" and names is not None
            and not _is_place(first) and not _is_place(second)
            and names.apart(person, other)):
        return person
    return None


# A ship named for someone: a given name, or initials after it, and a surname.
_SHIP_NAMED_FOR_RE = re.compile(
    r"[A-Z][A-Za-z]+(?:\s+[A-Z]\.?){0,2}\s+[A-Z][A-Za-z'’]+")
# The T6 words that can be someone's or some firm's own name.
_NAMES_OWN_WORDS = _SURNAME_T6_WORDS | {"forum"}
# The one a party of this kind is named for: "Est. of Law", "Succession of
# Israel".
_NAMED_FOR_RE = re.compile(
    r"(?:.*\s)?(?:est\.|(?:estate|succession|guardianship|conservatorship|"
    r"marriage|adoption|interest|matter|will|custody|parentage|paternity|"
    r"welfare|appeal|petition|claim))\s+of\s+(?:\S+\s+)?", re.IGNORECASE)


def _own_name_word(word: str, m: re.Match, p: str) -> bool:
    """Whether *word*, one table T6 abbreviates, is part of a name of its own
    where *m* finds it in the party *p*."""
    before, after = p[:m.start()], p[m.end():]
    if word == "forum":
        # "Forum Ins. Co.", "W. Forum Corp.": "F." would read as an initial.
        return (not before and not re.match(r"\s+(?:for|of|on)\b", after)
                or bool(re.search(r"\b(?:[A-Z]\.|(?:north|south|east|west)"
                                  r"(?:ern)?)\s*$", before, re.IGNORECASE)))
    if word == "law" and (not before or before.endswith("-")):
        return True     # "Law Offs. of Doe"; "Mother-in-Law"
    if not before and re.match(r",|\s+C(?:ounty|nty\.)", after):
        return True     # "Record, Adm'r"; "Person Cnty. Bd. of Educ."
    if after:
        return False
    if _NAMED_FOR_RE.fullmatch(before):
        return True
    # "Hermes Law", "Old Person", beside "Howard Univ. Sch. of L."
    return word == "person" or word == "law" and not (
        re.search(r"(?:\.|\b(?:of|for))\s+$", before)
        or _word_key(before.split()[-1]) in _T6_WORDS)


_COUNTRY_RE = re.compile(
    r"\b(de|of\s+the|of)\s+(" + "|".join(
        c.replace(" ", r"\s+") for c in _T10_COUNTRIES) + r")(?=\s*(?:$|[,(]))",
    re.IGNORECASE)
_NATION_RE = re.compile(
    r"(?:^|.*\s)(?:republic|kingdom|state|commonwealth|government|"
    r"gov't|dominion|province)", re.IGNORECASE)


def _countries_abbreviated(p: str) -> str:
    """*p* with the country that closes its name abbreviated — "Royal Bank of
    Scot.", "Petroleos de Venez., S.A." — unless the party is the country:
    "Islamic Republic of Pakistan"."""
    m = _COUNTRY_RE.search(p)
    if not m or (_NATION_RE.fullmatch(p[:m.start()].strip())
                 or _NAMED_FOR_RE.fullmatch(p[:m.start(2)])):
        return p
    country = re.sub(r"\s+", " ", m.group(2).lower())
    return p[:m.start(2)] + _T10_COUNTRIES[country] + p[m.end():]


def _abbreviate_party(party: str, *, recognize_initials: bool = True,
                      court_state: str = "",
                      names: _OpinionNames | None = None) -> str:
    p = _strip_party_designations(re.sub(r"\s+", " ", party).strip())
    # A relator clause naming no one goes, and with it no "ex rel.":
    # "Vosburg, by guardian ad litem" is Vosburg.
    p = drop_nameless_relator(p)
    # The bank's legal form is cited by its initials, as rule 10.2.1(h)
    # names it, not word by word from table T6 ("Nat'l Ass'n"): "Wachovia
    # Bank, National Association" is Wachovia Bank, N.A. (546 U.S. 303), and
    # "U.S. Bank National Association" U.S. Bank N.A. (583 U.S. 387).  Rule
    # 10.2.1(h) then drops it beside a firm word, as it does "N.A." itself.
    p = _NATIONAL_ASSOCIATION_RE.sub(
        lambda m: (", " if "," in m.group(1) else " ") + "N.A.", p)
    # A recognized agency's initials a title-casing pass lowered, as the
    # whole party ("Ins v. Chadha", "Sec v. Jarkesy") — alone it is no
    # abbreviation for Insurance or Section.
    if (re.fullmatch(r"[A-Z][a-z]{1,4}", p)
            and p.upper() in _RECOGNIZED_ACRONYMS):
        return p.upper()
    # Rule 10.2.1(d): a party's leading "The" is omitted — except when "The
    # King" or "The Queen" is the party, where the article is part of the
    # name.  (The rule's other exception, the object of an in rem action,
    # is an adversary-less caption and is handled in abbreviate_case_name.)
    crown = re.fullmatch(r"the\s+(king|queen)", p, flags=re.IGNORECASE)
    if crown:
        return "The " + crown.group(1).capitalize()
    vessel = _IN_REM_ADVERSARY_PARTIES.get(p.strip(" ,.").lower())
    if vessel:
        return vessel
    res = re.match(r"the\s+(.+?)[\s,.]*$", p, flags=re.IGNORECASE)
    if res and _res_key(res.group(1)) in _IN_REM_RES.get():
        # The res keeps its article and its name whole, as an in rem
        # caption's own does (see abbreviate_case_name).
        return _lowercase_small_words("The " + res.group(1))
    # "The" ahead of a whole personal name is a ship's: "Davey v. The Mary
    # Frost", 7 F. Cas. 11 — no person is called so.
    if (res and _SHIP_NAMED_FOR_RE.fullmatch(res.group(1))
            and _is_known_given_name(res.group(1).split()[0])
            and _strip_given_names(res.group(1), names=names) is not None):
        return "The " + res.group(1)
    p = re.sub(r"^the\s+", "", p, flags=re.IGNORECASE)  # rule 10.2.1(d)
    p = re.sub(r"\bUnited States of America\b", "United States", p,
               flags=re.IGNORECASE)
    p = _parenthetical_settled(p)
    # The first of two cases between the same parties is told from the other
    # by a number after the party, which stays a place named in full (rule
    # 10.2.2): "Waters-Pierce Oil Co. v. Texas (No. 1)", 212 U.S. 86, "Steele
    # v. United States No. 1", 267 U.S. 498.
    numbered = _NUMBERED_PARTY_RE.fullmatch(p)
    if numbered:
        place = _abbreviate_party(numbered.group(1),
                                  recognize_initials=recognize_initials,
                                  court_state=court_state, names=names)
        if place.lower() in _GEO_PARTIES:
            return f"{place} {numbered.group(2)}"
    # A county's or a city's board, its state set between them: "DOUGHERTY
    # COUNTY, GEORGIA, BOARD OF EDUCATION" (439 U.S. 32) is Dougherty Cnty.
    # Bd. of Educ.
    p = county_board_joined(p)
    p = _postal_state_spelled(p)
    p = _state_named_first(p)
    # Rule 10.2.1(f): "State of Washington" -> "Washington" — unless the
    # citation is to a decision of that state's own courts, where the
    # designation alone survives and the state name drops instead ("People
    # of the State of New York" -> "People", in the New York Court of
    # Appeals).  A relator tail rides along either way: "People of the State
    # of New York ex rel. Spitzer" -> "People ex rel. Spitzer".
    state_m = _STATE_OF_RE.match(p)
    if state_m:
        p = p[state_m.end():]
        rel = _EX_REL_RE.search(p)
        place = (p[:rel.start()] if rel else p).strip(" ,")
        if _same_state(place, court_state):
            designation = state_m.group(1).capitalize()
            if not rel:
                return designation
            relator = p[rel.end():].strip(" ,")
            if relator:
                return f"{designation} ex rel. " + _abbreviate_party(
                    relator, recognize_initials=recognize_initials,
                    names=names)
            return designation

    # Relator construction (rule 10.2.1(b)): split "<party> ex rel. <relator>".
    # The named party keeps its full geographic name (rule 10.2.2) — restored
    # if the source abbreviated it — while the relator abbreviates normally and
    # its given name drops (rule 10.2.1(g)): "Ind. Ex Rel. John Anderson" ->
    # "Indiana ex rel. Anderson".
    #
    #
    # Two initials can be a person's instead, a minor's: "S.C., by and
    # through her next friend, J.C." is S.C. ex rel. J.C., not South
    # Carolina's suit.  No state sues by a next friend, a parent or a
    # guardian, nor on the relation of someone named by initials alone, so
    # there the initials stay as written, as they do when they are the whole
    # party (below).  ("U.S." is no one's.)  With a relator named in full
    # they are still read as the state a source abbreviated: "N.C. ex rel.
    # Morrow v. Califano", 445 F. Supp. 532, is North Carolina's.
    rel_m = _EX_REL_RE.search(p)
    if rel_m is None:
        # A state sues and is sued through its agency in Louisiana: "LEVY v.
        # LOUISIANA THROUGH THE CHARITY HOSPITAL …" (391 U.S. 68).
        through = re.search(r"\s+through\s+(?:the\s+)?(?=[A-Z])", p,
                            re.IGNORECASE)
        if through and _is_state(_place_words(p[:through.start()])):
            rel_m = through
    if rel_m:
        head = p[:rel_m.start()].strip(" ,")
        tail = p[rel_m.end():].strip(" ,")
        full = _expand_geo_party(head)
        if full == "United States" or not (
                _INITIALS_ONLY_RE.fullmatch(head)
                and (re.match(r"[\s,]*(?:by|through)\b", rel_m.group(),
                              re.IGNORECASE)
                     or _INITIALS_ONLY_RE.fullmatch(tail))):
            head = full
        if head and tail:
            lhs = _abbreviate_party(head, recognize_initials=recognize_initials,
                                    court_state=court_state, names=names)
            # The relator's office is that state's own: "Patterson v.
            # Colorado ex rel. Att'y Gen.", 205 U.S. 454.
            office = re.match(
                r"(.+?)\s+of\s+(?:the\s+)?(?:state|commonwealth)\s+of\s+(.+)$",
                tail, re.IGNORECASE)
            if (office and len(office.group(1).split()) > 1
                    and _same_state(office.group(2), lhs)):
                tail = office.group(1)
            rhs = _abbreviate_party(
                tail, recognize_initials=recognize_initials, names=names)
            return f"{lhs} ex rel. {rhs}"

    if recognize_initials:  # rule 10.2.1(c): SEC, NLRB, FCC…
        initials = _recognized_initialism(p)
        if initials:
            return initials
    # "U.S." as a whole party is the United States, never a person's
    # initials, and rule 10.2.2 names it in full.  A two-letter state ("N.C.")
    # could be an anonymized party's initials, and is left to the next step.
    if _geo_party_key(p) == "u.s.":
        return "United States"
    anon = _format_anonymous_initials(p)
    if anon is not None:
        return anon
    procedural = _format_procedural(p, recognize_initials=recognize_initials,
                                    names=names)
    if procedural is not None:
        return procedural
    # Rule 10.2.1(f): a phrase of location drops — "Bd. of Educ. of Topeka"
    # -> "Bd. of Educ." — as do the designations a caption appends after a
    # comma ("Clayton County, Georgia" -> "Clayton County").
    p = _omit_location(p, recognize_initials=recognize_initials)
    # Rule 10.2.1(f): "city of," "county of," and like expressions are
    # omitted unless they begin the party name — "Mayor of the City of New
    # York" -> "Mayor of New York", while "City of New York" as the whole
    # party keeps its prefix (handled below).  After the phrase of location
    # above, which has to see the unit word to leave the place it names.
    p = _MID_GEO_UNIT_RE.sub(r"\1", p)
    if p.strip(" ,.").lower() in _GEO_PARTIES:
        return p
    # …and one a source abbreviated is named in full all the same: a stored
    # "Olmstead v. U.S." cites as "Olmstead v. United States".
    full = _place_in_full(p)
    if full != p:
        return full

    # So is a territory: "Vail v. Territory of Arizona", 207 U.S. 201.
    if re.fullmatch(r"territory\s+of\s+.+", p.strip(" ,"),
                    re.IGNORECASE) and _is_place(p):
        return p.strip(" ,")

    # What a caption lists after the United States is another party, and no
    # more of its name: "UNITED STATES, READING COMPANY, ET AL." (259 U.S.
    # 156).
    if re.match(r"(?:United States|U\.\s?S\.)\s*,", p):
        return "United States"

    # A municipal unit that is the whole party stays whole — named first,
    # too, with other parties or its own description after a comma ("City of
    # Los Angeles, Doe Crupi, …", "City of Los Angeles, a Mun. Corp."): the
    # unit is then the party, and the rest goes (rules 10.2.1(a), (e)).
    unit = _municipal_party(p)
    if unit is None and "," in p:
        first, _comma, rest = p.partition(",")
        # (A firm can be called one: "Barking Hound Village, LLC".)
        if not (_continues_party(rest)
                or _word_key(rest) in _BUSINESS_WORDS):
            unit = _municipal_party(first)
    if unit is not None:
        return unit

    # Rule 10.2.1(a): only the first-listed party on a side is kept.  The
    # split applies only when *every* '&'/'and'-joined segment reads as an
    # individual's name ("Charles Ward & Mary Ward" → "Ward"), so a firm
    # name containing '&' ("Jones & Laughlin Steel Corp.") or an
    # institutional pairing stays intact.
    listed = _SURNAMES_LISTED_RE.fullmatch(p)
    if listed and _lone_surname(listed.group(1)):
        return listed.group(1)
    segs = re.split(r"\s+(?:&|and)\s+", p, flags=re.IGNORECASE)
    if len(segs) > 1 and not _INITIALS_JOINED_RE.match(p):
        joint = re.search(r"\s+(&|and)\s+", p, re.IGNORECASE)
        lead = _first_of_two(p[:joint.start()].strip(" ,"),
                             p[joint.end():].strip(" ,"), joint.group(1),
                             names)
        if lead is not None:
            return lead
        # A complete geographic party at the head of a joined caption list is
        # necessarily the first listed party, not the opening words of the
        # following institution.  Keep it whole under rule 10.2.2 and omit
        # the later parties under rule 10.2.1(a): "United States and Federal
        # Communications Commission" -> "United States".  Expanding first
        # also repairs sources that print "U.S. and FCC".  A business name
        # such as "Jones & Laughlin Steel Corp." does not have a bare
        # geographic first segment and therefore continues through unchanged
        # — but a firm can also merely *open* with a place ("New York &
        # Cuba Mail Steamship Co.", "Texas & Pacific Ry. Co."), recognized
        # by the trailing entity designator: then the conjunction is inside
        # one name and nothing is omitted.
        tail = segs[-1].split()
        tail_word = re.sub(r"[^a-z]", "", tail[-1].lower()) if tail else ""
        first = _expand_geo_party(segs[0].strip(" ,;"))
        if (first.strip(" ,.").lower() in _GEO_PARTIES
                and tail_word not in _APPOSITIVE_ENTITY_TERMS
                and tail_word not in _FIRM_TAIL_WORDS):
            return first
        # So does a municipal unit ("Oakland Cnty. & Andrew Meisner").
        unit = _municipal_party(segs[0].strip(" ,;"))
        if (unit is not None and tail_word not in _APPOSITIVE_ENTITY_TERMS
                and tail_word not in _FIRM_TAIL_WORDS):
            return unit
        # Firms, each complete with its legal form, are as many parties:
        # "Novo Nordisk A/S & Novo Nordisk, Inc." is Novo Nordisk A/S.  A
        # firm that joins two names in its own ("Jones & Laughlin Steel
        # Corp.", "S.H. Kress & Co.") has no legal form ahead of its "&".
        if all(_complete_firm_name(s) for s in segs):
            return _abbreviate_party(segs[0].strip(" ,;"),
                                     recognize_initials=recognize_initials,
                                     court_state=court_state, names=names)
        surnames = [_strip_given_names(s, names=names)
                    or _anonymized_initials(s) for s in segs]
        if all(surnames):
            return surnames[0]
        # …and so do people who share a surname the caption writes once:
        # "Ari Z. and Naomi Siegman Zivotofsky" is Zivotofsky.
        shared = _shared_surname(segs, names=names)
        if shared is not None:
            return shared

    surname = _strip_given_names(p, names=names)
    if surname is not None:
        return surname

    office_surname = _office_holder_surname(p, names=names)
    if office_surname is not None:
        return office_surname

    # A party acting through another, or sued in a capacity, is the party
    # alone (rule 10.2.1(e)): "La., by & Through its Att'y Gen., Jeff
    # Landry" is Louisiana; "U.S. Bank, as Trustee" is U.S. Bank.
    head, comma, rest = p.partition(",")
    if comma and head.strip() and _REPRESENTATION_RE.match(rest.strip()):
        return _abbreviate_party(head, recognize_initials=recognize_initials,
                                 court_state=court_state, names=names)

    # A party named by one word — "The" gone — is not abbreviated: it is
    # most often a surname ("West v. Atkins", "Weeks v. United States").
    word = p.strip(" ,")
    if (re.fullmatch(r"\S+", word)
            and _word_key(word) not in _ONE_WORD_PARTIES_ABBREVIATED):
        # (A period the printer let fall after a surname is none of it:
        # "WALLACE. v. JOHNSTONE", 129 U.S. 58.  A hyphenated word may end
        # in an abbreviation: "Tri-Cnty.")
        if (re.fullmatch(r"[A-Za-z'’]{4,}\.", word)
                and _word_key(word) not in _TABLE_ABBREVIATIONS):
            word = word[:-1]
        return word
    town = _COMPASS_TOWN_RE.fullmatch(word)
    if (town and town.group(1).lower() not in _T6_WORDS
            and town.group(1).lower() not in _ORG_WORDS
            and _word_key(town.group(1)) not in _TABLE_ABBREVIATIONS):
        return word

    textual = _TEXTUAL.get()
    word_map = _TEXTUAL_WORD_MAP if textual else _WORD_MAP
    if not textual:
        p = _PHRASE_RE.sub(
            lambda m: _PHRASE_MAP[re.sub(r"\s+", " ", m.group(0).lower())], p
        )
        p = _countries_abbreviated(p)

    # A state or city right after a given name is part of a person's name,
    # not a geographic unit: "George Washington University" keeps
    # "Washington", "Sam Houston State University" keeps "Houston" (rule
    # 10.2.2 abbreviates only geographic units).  So is a city's name that a
    # people shares, ahead of "Tribe" or "Nation": "Miami Tribe of Okla.".
    protected: set[int] = set()
    tokens = list(_TOKEN_RE.finditer(p))
    for prev, tok in zip(tokens, tokens[1:]):
        word = tok.group(0).lower()
        # (Right after it: the states of "Washington, Virginia & Maryland
        # Coach Co." and "Virginia-Colorado Dev. Corp." are no one's name.)
        if ((word in _T10_WORDS or word in _T10_CITY_WORDS)
                and prev.group(0).lower() in _GIVEN_NAMES
                and p[prev.end():tok.start()].isspace()):
            protected.add(tok.start())
        if (prev.group(0).lower() in _T10_CITY_WORDS
                and word.rstrip(".") in ("tribe", "tribes", "nation",
                                         "indians")):
            protected.add(prev.start())

    def _sub(m: re.Match) -> str:
        if m.start() in protected:
            return m.group(0)
        word = m.group(0).replace("’", "'").lower()
        if word in _NAMES_OWN_WORDS and _own_name_word(word, m, p):
            return m.group(0)
        abbr = word_map.get(word)
        if (abbr is None and m.end() == len(p) and word.endswith(".")
                and "." not in word[:-1]):
            # A caption's closing period rides on its last word ("Dallas
            # County.", "Magnavox Co. of Tennessee.") and would otherwise
            # keep the word from its abbreviation until a second pass,
            # once the period is gone.
            abbr = word_map.get(word[:-1])
        return m.group(0) if abbr is None else abbr

    # The District keeps no article once it is initials ("of D.C."), nor do
    # the Virgin Islands.
    return re.sub(r"\b(of|for|in)\s+the\s+(D\.C\.|V\.I\.)(?=[\s,]|$)",
                  r"\1 \2", _TOKEN_RE.sub(_sub, p), flags=re.IGNORECASE)


# Also recognize each institution's *abbreviated* form — "Sec. & Exch. Comm'n",
# "Nat'l Lab. Rels. Bd." — not just the spelled-out name.  Generate those keys
# by running the long form through the ordinary abbreviator (with the
# initials lookup itself disabled), so the variants always track table T6
# instead of being hand-maintained.  Done on first use rather than at import,
# which would read the Census name files for every program that imports
# this module.
_INITIALS_VARIANTS_ADDED = False


def _add_initials_variants() -> None:
    global _INITIALS_VARIANTS_ADDED
    if _INITIALS_VARIANTS_ADDED:
        return
    _INITIALS_VARIANTS_ADDED = True
    # The citation forms, however the first caller is abbreviating.
    citation_form = _TEXTUAL.set(False)
    try:
        for acr, long_names in _WIDELY_RECOGNIZED_INITIALS_RAW.items():
            for long_name in long_names:
                abbr = _abbreviate_party(long_name, recognize_initials=False)
                _WIDELY_RECOGNIZED_INITIALS.setdefault(
                    _initials_key(abbr), acr)
    finally:
        _TEXTUAL.reset(citation_form)


# Rule 10.2.1(h): omit "Inc.", "Ltd.", "L.L.C.", "L.L.P.", "N.A.", "F.S.B.",
# and similar business-entity terms when the name *also* contains a word like
# "Ass'n", "Bros.", "Co.", "Corp." or "R.R." that already marks it as a
# business firm — and "Ry.", the railway's: "Great Western Railway, Limited"
# is Great W. Ry.  Without one, the term stays, abbreviated: "Canadian
# Aviator, Limited" is Can. Aviator, Ltd. (324 U.S. 215).
_FIRM_MARKERS = {"ass'n", "assn", "bros", "co", "cos", "corp", "corps",
                 "r.r", "rr", "ry"}
_REDUNDANT_ENTITY_TERMS = {
    "inc", "ltd", "llc", "l.l.c", "llp", "l.l.p", "lllp", "pllc", "p.l.l.c",
    "plc", "pc", "p.c", "pa", "p.a", "na", "n.a", "f.s.b", "fsb", "lp", "l.p",
}


def _norm_entity_token(tok: str) -> str:
    """A token's comparison key: lowercase, no surrounding punctuation, with
    a trailing entity period removed ('Inc.,' → 'inc', 'L.L.C.' → 'l.l.c')."""
    t = tok.replace("’", "'").strip().lower().strip(",")
    if t.endswith("."):
        t = t[:-1]
    return t


def _drop_redundant_entity(name: str) -> str:
    """Apply rule 10.2.1(h): if the party name contains a firm marker
    ('Co.', 'Corp.', 'Ass'n', 'Bros.'), drop any redundant entity suffix
    ('Inc.', 'LLC', 'Ltd.', …) and tidy the comma it left behind.

    Only a designator that *trails* the firm marker is dropped: redundant
    corporate forms are suffixes, so a token earlier in the name is part of
    the name proper.  This keeps a leading geographic abbreviation that
    happens to collide with an entity term — "Pa." (Pennsylvania) normalizes
    to "pa", which also denotes a Professional Association — so
    "Pa. Coal Co." is not mangled into "Coal Co."."""
    words = name.split()
    norm = [_norm_entity_token(w) for w in words]
    firm_idxs = [i for i, n in enumerate(norm) if n in _FIRM_MARKERS]
    if not firm_idxs:
        return name
    first_firm = firm_idxs[0]
    kept: list[str] = []
    for i, (w, n) in enumerate(zip(words, norm)):
        # "Ritz-Craft Corp. of PA, Inc." is Pennsylvania's.
        if n == "pa" and words[i - 1] == "of":
            kept.append("Pa.")
            continue
        if i > first_firm and n in _REDUNDANT_ENTITY_TERMS:
            if kept and kept[-1].endswith(","):
                kept[-1] = kept[-1][:-1]
            continue
        kept.append(w)
    return " ".join(kept).strip().rstrip(",")


# Abbreviation tokens that legitimately end in a period ("Co.", "Corp.",
# "Inc.", "No.", "Ala."…), taken straight from the T6/T10 tables and the
# multi-word phrase abbreviations, so a trailing period following one of them
# is kept rather than mistaken for stray punctuation.
_ABBR_PERIOD_TOKENS = (
    {v.lower() for v in _WORD_MAP.values() if v.endswith(".")}
    | {v.lower() for v in _PHRASE_MAP.values() if v.endswith(".")}
    | {v.lower() for v in _T10_COUNTRIES.values()}
)


def _strip_trailing_period(name: str) -> str:
    """Drop the stray sentence-ending period some sources append to a case
    name ("Ex parte Young." -> "Ex parte Young"), while keeping a period that
    belongs to a trailing abbreviation ("Pennsylvania Coal Co.") or an
    initialism ("In re J.G.G.", "Doe v. J.")."""
    if not name.endswith("."):
        return name
    tok = name.rsplit(None, 1)[-1]  # last whitespace-delimited token
    # …or the last piece of a hyphenated one: "Las Vegas Rev.-J." ends in
    # the abbreviation "J.".
    tok = tok.rsplit("-", 1)[-1]
    stem = tok[:-1]
    if "." in stem or len(stem) == 1 or tok.lower() in _ABBR_PERIOD_TOKENS:
        return name  # initialism, single initial, or real abbreviation
    return name[:-1]


_SMALL_MIDWORD = frozenset({
    "of", "the", "and", "in", "for", "at", "by", "to", "on", "or",
    "from", "with", "into", "onto", "upon",
})


def _lowercase_small_words(name: str) -> str:
    """Lowercase a capitalized small word amid mixed-case text ("District
    Of Columbia", "Tax Comm'n OF N.Y.") — a partially mixed-case caption
    bypasses ``normal_case_caption``'s all-caps handling, so these survive
    it.  A party-leading "The" ("v. The Boeing Co.") and words inside an
    all-caps run ("CITIZENS FOR A BETTER ENVIRONMENT") stay untouched, as
    does an abbreviation that spells one of the words: "Or." is Oregon."""
    tokens = name.split(" ")
    out: list[str] = []
    for i, tok in enumerate(tokens):
        core = re.sub(r"[^A-Za-z'’]", "", tok)
        prev_core = re.sub(r"[^A-Za-z'’]", "", tokens[i - 1]) if i else ""
        if (i > 0
                and core.lower() in _SMALL_MIDWORD
                and core[:1].isupper()
                # "(The Benzene Case)"
                and not (tok.startswith("(") and i + 1 < len(tokens))
                and not tok.rstrip(",;:").endswith(".")
                and prev_core.lower() not in ("v", "vs", "re", "parte")
                and any(c.islower() for c in prev_core)):
            out.append(tok.replace(core, core.lower(), 1))
        else:
            out.append(tok)
    return " ".join(out)


# ---------------------------------------------------------------------------
# Ejectment captions
# ---------------------------------------------------------------------------
# Until the fiction was abolished, ejectment was brought in the name of the
# claimant's lessee, and the old reports caption the plaintiff in one of three
# ways: a nominal plaintiff suing on the lessor's demise ("John Den, ex dem.
# James B. Murray", "James Jackson, on the demise of Harman V. Hart", "John
# Doe, lessee of Jacob Cheesman"), the lessee of the lessor ("The Lessee of
# Edward Livingston"), or the lessor's lessee ("Hunter's Lessee", "John
# Pollard et al., Lessee").  How a case so captioned is cited afterwards is
# settled case by case, not by rule: "Murray's Lessee v. Hoboken Land &
# Improvement Co." but "Doe v. Considine" and "Jackson v. Lamphire",
# "Pollard's Lessee v. Hagan" but "Johnson v. M'Intosh".  So the caption
# yields every form of the party (see :func:`ejectment_case_names`) for
# case_name_usage to ask the citing opinions about; until it has, the party
# is cited as the caption puts it, with given names dropped and only the
# first lessor kept (rule 10.2.1(a), (g)).

_DEMISE_MARKER_RE = re.compile(
    r"(?:,\s*|\s+)(?:ex\.?\s*-?\s*dem(?:ise|\.)?,?(?:\s+of)?"
    r"|on\s+the\s+demise\s+of|(?P<lessee>lessees?)\s+of)\s+",
    re.IGNORECASE)
_LESSEE_OF_RE = re.compile(r"^(?:the\s+)?lessees?\s+of\s+", re.IGNORECASE)
# "Leffee" is the long s ("Sims Leſſee") read as an f.
_LESSEE_TAIL_RE = re.compile(r"\s+le[sf]{2}ees?\.?$", re.IGNORECASE)
# What a corporate or public party names itself by — never the fiction's
# nominal plaintiff, nor a lessor whose "and" joins two people: "New York
# Central Railroad Company, Lessee" and "Pennsylvania Railroad Company, Lessee
# of the Northern Central Railway Company" are a railroad's real leases.
_EJECTMENT_ENTITY_RE = re.compile(
    r"\b(?:company|companies|corporation|incorporated|co|corp|inc|ltd|"
    r"railroad|railway|r\.\s?r|ry|bank|society|association|ass'n|church|"
    r"college|university|trustees?|trs|treasurer|directors|dirs|president|"
    r"mayor|aldermen|council|city|county|township|twp|people|state|"
    r"commonwealth|united\s+states|board|commissioners?)\b\.?",
    re.IGNORECASE)
_EJECTMENT_SEPARATOR_RE = re.compile(r"\s+(?:against|versus)\s+",
                                     re.IGNORECASE)
_LESSOR_SUFFIX_RE = re.compile(
    r",?\s+(?:jun(?:ior)?|sen(?:ior)?|jr|sr|the\s+(?:younger|elder))\.?$",
    re.IGNORECASE)
# What the old reports say of the tenant in possession after its name — the
# capacity it holds in ("Martin, Heir at law and devisee of Fairfax", "Lucius
# B. Otis Administrator") or the Latin "& al." — describes the party already
# named and is omitted (rule 10.2.1(a)); "Fairfax's Devisee" is the party.
_ADVERSE_DESCRIPTION_RE = re.compile(
    r",\s*(?:heirs?\s+at\s+law|devisees?\s+of|executors?\s+of|assignees?\s+of"
    r"|administrat(?:or|rix)|adm'r|tenants?|guardians?|by\s+(?:his|her|their)"
    r")\b.*$"
    r"|(?<=[a-z])\s+(?:administrat(?:or|rix)|adm'r)\b.*$"
    r"|,?\s+(?:&|and)\s+al\b\.?.*$"
    r"|,?\s+the\s+(?:younger|elder)\b.*$",
    re.IGNORECASE)


@dataclass(frozen=True)
class EjectmentNames:
    """The ways a case with an ejectment party may be cited.

    *parties* maps each form to the ejectment party as that form cites it —
    ``"demise"`` "Den ex dem. Murray", ``"nominal"`` "Den", ``"lessor"``
    "Murray", ``"lessee"`` "Murray's Lessee", ``"lessee_of"`` "Lessee of
    Livingston" — for the forms the caption allows; *names* maps them to the
    whole case name.  *default* is the caption's own form.  *other* is the
    adverse party, abbreviated as usual; *side* is 0 when the ejectment party
    is named first."""

    side: int
    default: str
    other: str
    parties: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)

    def anchor(self) -> str:
        """The adverse party's word beside the "v." — what a citing
        opinion's phrase for any form shares with every other's.  A person
        the caption still names in full ("Joseph Addison Braden") is cited
        by surname, so that is the word beside it."""
        other = self.other
        people = re.split(r"\s+(?:&|and)\s+", other)
        if (self.side == 0 and len(people[0].split()) > 1
                and all(_person_like(p) for p in people)):
            other = _strip_given_names(people[0], person=True) or people[0]
        words = other.split()
        if not words:
            return ""
        return (words[0] if self.side == 0 else words[-1]).strip(",;")


def _person_like(text: str) -> bool:
    """Whether *text* reads as a person's name — the fiction's nominal
    plaintiff ("John Den", "Doe", "Old Grant") — rather than a body's."""
    tokens = text.split()
    return (1 <= len(tokens) <= 4
            and not _EJECTMENT_ENTITY_RE.search(text)
            and all(re.fullmatch(r"[A-Z][\w'’.-]*", t) for t in tokens)
            and not any(t.lower().strip(".") in _ORG_WORDS for t in tokens))


def _ejectment_surname(person: str, court_state: str,
                       names: _OpinionNames | None) -> str:
    """*person* as a party is cited: a surname ("Harman V. Hart" -> "Hart",
    "Lot Clark" -> "Clark"), or a body's abbreviated name.  The fiction
    itself is the evidence that a lessor or nominal plaintiff named like a
    person is one, so a given name no list knows still drops."""
    person = _LESSOR_SUFFIX_RE.sub(
        "", _strip_trailing_period(person.strip(" ,;")))
    cited = _abbreviate_party(person, court_state=court_state, names=names)
    if len(cited.split()) > 1 and _person_like(person):
        surname = _strip_given_names(cited, person=True)
        if surname:
            return surname
    return cited


def _first_lessor(lessors: str) -> str:
    """The first lessor a demise names (rule 10.2.1(a)): "James B. Murray
    and John C. Kayser, Plaintiffs" -> "James B. Murray", "William Pollard's
    heirs, &c." -> "William Pollard", "Hallett & Walker, Executors of Joshua
    Kennedy" -> "Hallett".  A body's name is kept whole, commas and all
    ("the President, Directors and Company of the Bank of the United
    States")."""
    t = _strip_party_designations(lessors.strip(" ,;"))
    t = t.split(";", 1)[0]
    if not _EJECTMENT_ENTITY_RE.search(t):
        t = re.split(r",|\s+(?:and|&)\s+|\s+et\.?\s+als?\b", t, maxsplit=1,
                     flags=re.IGNORECASE)[0]
    t = re.sub(r"['’]s\s+heirs\b.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^heirs\s+of\s+", "", t, flags=re.IGNORECASE)
    return _strip_trailing_period(t.strip(" ,"))


def _possessive(name: str, apostrophe: str = "") -> str:
    """*name*'s possessive: as the caption spelled it, when it did
    ("Simms's", "Edwards'"), else "'s" — or a bare apostrophe after s."""
    if apostrophe:
        return name + apostrophe
    return name + ("'" if name.endswith("s") else "'s")


def _ejectment_party(side: str, court_state: str,
                     names: _OpinionNames | None):
    """``(default form, {form: party})`` for one side of a caption that
    names an ejectment party, or None for any other party."""
    side = _strip_party_designations(side.strip(" ,;"))
    # A nominal plaintiff on the lessor's demise: "John Den, ex dem. James B.
    # Murray", "Doe, Lessee of Poor".
    m = _DEMISE_MARKER_RE.search(side)
    if m and side[:m.start()].strip(" ,") and not _LESSEE_OF_RE.match(side):
        nominal = side[:m.start()].strip(" ,")
        lessor = _first_lessor(side[m.end():])
        # A railroad's lease of another's line is a real one.  So is a
        # person's lease from a body — the fiction's lessors are claimants
        # ("ex dem. the People of the State of New-York" is the fiction).
        if (not _person_like(nominal) or not lessor
                or (m.group("lessee") and not _person_like(lessor))):
            return None
        n = _ejectment_surname(nominal, court_state, names)
        lsr = _ejectment_surname(lessor, court_state, names)
        return "demise", {
            "demise": f"{n} ex dem. {lsr}", "nominal": n, "lessor": lsr,
            "lessee": _possessive(lsr) + " Lessee",
        }
    # The lessee of the lessor: "The Lessee of Edward Livingston".
    m = _LESSEE_OF_RE.match(side)
    if m:
        lessor = _first_lessor(side[m.end():])
        if not lessor:
            return None
        lsr = _ejectment_surname(lessor, court_state, names)
        return "lessee_of", {
            "lessee_of": f"Lessee of {lsr}", "lessor": lsr,
            "lessee": _possessive(lsr) + " Lessee",
        }
    # The lessor's lessee: "Hunter's Lessee", "Johnson and Graham's Lessee",
    # "John Pollard et al., Lessee", the OCR's "Joshua Barney s Lessee".
    m = _LESSEE_TAIL_RE.search(side)
    if not m:
        return None
    who = side[:m.start()].strip(" ,")
    apostrophe = ""
    pm = re.search(r"['’]s$|['’]$", who)
    if pm:
        apostrophe = pm.group(0).replace("’", "'")
        who = who[:pm.start()]
    elif re.search(r"\s+s$", who):
        apostrophe, who = "'s", who[:-2]
    else:
        em = re.search(r",?\s+et\.?\s+als?\.?$", who, re.IGNORECASE)
        if em:
            who = who[:em.start()]
        elif not re.fullmatch(r"[A-Z][a-z]+s", who):   # "Sims Leffee"
            return None
    who = who.strip(" ,")
    if not who or _EJECTMENT_ENTITY_RE.search(who):
        return None
    lsr = _ejectment_surname(_first_lessor(who), court_state, names)
    if re.search(r"\s(?:and|&)\s", who):
        holder = _abbreviate_party(who, court_state=court_state, names=names)
    else:
        holder = _ejectment_surname(who, court_state, names)
    return "lessee", {
        "lessee": _possessive(holder, apostrophe) + " Lessee", "lessor": lsr,
    }


def _ejectment_names(name: str, court_state: str,
                     body_text: str) -> EjectmentNames | None:
    """Every form of a cleaned caption's ejectment party, with the adverse
    party abbreviated as usual (see :class:`EjectmentNames`); None when the
    caption names no ejectment party."""
    if (not re.search(r"(?i)\bdem(?:ise)?\b|\ble[sf]{2}ees?\b", name)
            or _PROCEDURAL_PREFIX_RE.match(name)):
        return None
    sides = _V_SPLIT_RE.split(name, maxsplit=1)
    if len(sides) != 2:
        sides = _EJECTMENT_SEPARATOR_RE.split(name, maxsplit=1)
    if len(sides) != 2:
        return None
    sides[1] = cut_companion_cases(sides[1])
    names = _OpinionNames(body_text) if body_text else None
    for k in (0, 1):
        found = _ejectment_party(sides[k], court_state, names)
        if found is None:
            continue
        default, parties = found
        adverse = _ADVERSE_DESCRIPTION_RE.sub(
            "", _strip_party_designations(sides[1 - k].strip(" ,;")))
        adverse = _first_listed_party(adverse) or adverse
        other = _drop_redundant_entity(
            _abbreviate_party(adverse, court_state=court_state, names=names))
        if not other:
            return None
        whole = {
            form: _finish_case_name(
                f"{party} v. {other}" if k == 0 else f"{other} v. {party}")
            for form, party in parties.items()
        }
        # The finishing pass may recase the party itself; keep what it made.
        cited = {form: _V_SPLIT_RE.split(n, maxsplit=1)[k]
                 for form, n in whole.items()}
        other = _V_SPLIT_RE.split(whole[default], maxsplit=1)[1 - k]
        return EjectmentNames(k, default, other, cited, whole)
    return None


def ejectment_party_caption(side: str) -> str:
    """One side of a caption, its role designations off, when it names an
    ejectment party ("JOHN DEN, ex dem. JAMES B. MURRAY AND JOHN C. KAYSER,
    PLAINTIFFS" -> "JOHN DEN, ex dem. JAMES B. MURRAY AND JOHN C. KAYSER");
    "" for any other party.  For a caption reader that would otherwise cut
    the demise away at its comma as a co-party: the side is one party, which
    :func:`abbreviate_case_name` reads whole."""
    side = _strip_party_designations(re.sub(r"\s+", " ", side).strip(" ,;"))
    return side if _ejectment_party(side, "", None) is not None else ""


def ejectment_case_names(name: str, *, court_state: str = "",
                         body_text: str = "",
                         textual: bool = False) -> EjectmentNames | None:
    """The forms a caption's ejectment party may be cited in, for a caller
    that will ask which the courts use (see case_name_usage), or None when
    *name* names no ejectment party.  :func:`abbreviate_case_name` gives
    the caption's own form, ``names[default]``; the arguments are its."""
    if textual != _TEXTUAL.get():
        mode = _TEXTUAL.set(textual)
        try:
            return ejectment_case_names(name, court_state=court_state,
                                        body_text=body_text, textual=textual)
        finally:
            _TEXTUAL.reset(mode)
    name = _clean_caption(name)
    return _ejectment_names(name, court_state, body_text) if name else None


def _finish_case_name(joined: str) -> str:
    """The last pass over a case name whose parties are each abbreviated:
    casing slips a title-casing pass left, a sentence period, initials."""
    # A stray capital after a possessive apostrophe ("Sailor'S") is a
    # title-casing artifact, never a name; all-caps runs (MCDONALD'S USA,
    # kept caps by design) are left whole.
    joined = re.sub(r"(?<=[a-z])(['’])S(?=\W|$)", r"\1s", joined)
    # (Restored again once a sentence period is off the end: "v. Aclu.")
    return _restore_acronym_case(_close_up_initials(_capitalize_compounds(
        _strip_trailing_period(_lowercase_small_words(joined)))))


# The early reports' "and others": "Glass and al. v. The Sloop Betsey and
# al." (3 Dall. 6), "Penhallow & al. v. Doane's Administrators" — "et al." by
# another spelling, and dropped as it is (rule 10.2.1(a)).  Only where it
# closes a party, so the "Al." of a name ("Harlow and Al. Kane") is left be.
_OLD_ET_AL_RE = re.compile(
    r"(?<![A-Za-z])(?:&|and)\s+(als?)\.(?=\s*(?:$|[,;:)\]]|vs?\.\s))",
    re.IGNORECASE)


def normalize_et_al(name: str) -> str:
    """*name* with the old reports' "& al.", "and al." and "et. al." written
    "et al.", as every later rule reads it."""
    name = re.sub(r"(?<![\w.])(et)(?:\.\s+|(?=al\.))(als?)\b", r"\1 \2",
                  name or "", flags=re.IGNORECASE)
    return _OLD_ET_AL_RE.sub(lambda m: f"et {m.group(1).lower()}.", name)


_COURT_SHORT_FORMS = tuple((re.compile(pattern), word) for pattern, word in (
    (r"\bDept\b\.?", "Department"),
    # ("Nat." is Natural to table T6, "El Paso Nat. Gas Co.": only before
    # what is never natural.)
    (r"\bNat\.(?=\s+(?:Bank|Pension|Exch|Lab|Union|League|Ass['’o]|Fed|"
     r"Collegiate|Rifle|Football|Ins\.|Insurance|Life|R\.\s?R|Railroad)"
     r"[\w.'’]*)", "National"),
    (r"\bNatl\b\.?", "National"),
    (r"\bCty\.?(?=[\s,]|$)", "County"),
    (r"\bElection\s+Comm['’]n\b", "Election Commission"),
    (r"\bExchange\s+Comm['’]n\b", "Exchange Commission"),
    (r"\bTrade\s+Comm['’]n\b", "Trade Commission"),
    (r"\bCommerce\s+Comm['’]n\b", "Commerce Commission"),
    (r"(?<=[A-Za-z][a-z.]\s)(?<!R\.\s)R\.\s+(?=Co\b|CO\b)", "Railroad "),
))


#: What a clerk, or CourtListener after one, puts after a case's name: the
#: day it was decided, which the citation gives; how it was decided; the party
#: a prisoner's number stands for; its docket number before the day ("State v.
#: Higbee, 07-Ca-13 (11-16-2007)"); and the division of the California Court of
#: Appeal ("People v. Smith CA2/5").
_CLERKS_NOTE_RE = re.compile(
    r"(?:(?:,\s*(?:Unpublished\s+Decision|(?:No\.\s*)?[A-Z]\w-\w{2}\s\d[\w.-]*"
    r"(?:\s\d+)*|(?:No\.\s*)?[\w.-]*\d[\w.-]*(?:\s[A-Z]\w{1,2}(?=\s\d))?(?:\s\d+)*))?"
    r"\s*\((?:"
    r"(?:[A-Z][A-Za-z.]*\s)?\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?"
    r"\s\d{1,2},\s\d{4}|(?:1[6-9]|20)\d\d|"
    r"mem\.\s?dec\.|slip\sopinion|record\simpounded|consolidated|"
    r"inmate\s\d+|(?:lead\s)?mag\+?|apps|consent|[^()]*\bredacted\b[^()]*"
    r")\))+$|\sCA\d(?:/\d)?$", re.IGNORECASE)


# The looseleaf services' cites that Federal Reporter pages of the 1980s and
# '90s set over the caption, and CourtListener's names run into the first
# party: "98 Cal. Daily Op. Serv. 6767, 98 Daily Journal D.A.R. 9430 Chong
# Kook Kim", "54 Soc.Sec.Rep.Ser. 571, Medicare & Medicaid Guide P 45,775".
_LOOSELEAF_CITE_RE = re.compile(
    r"\s*(?:\d{1,4}(?:-\d)?\s+)?(?P<service>[A-Z][\w.&'’() -]{2,60}?)\s*"
    r"(?:\b(?:P|Par\.?|CCH|No\.)\s*|¶+\s*)?"
    r"(?:\d{1,3}(?:,\d{3})+|\d{2,6}[A-Z]?)(?:\s*,\s*|\s+|$)", re.IGNORECASE)
_LOOSELEAF_SERVICE_RE = re.compile(
    r"\((?:BNA|CCH|P-?H|RIA|MB|West)\)|Daily\s+(?:Op|Journal)|D\.\s?A\.\s?R\.|"
    r"\bDec\.|Rep\.?\s?Ser|R\.\s?Serv|Soc\.\s?Sec|Lab\.\s?Cas|Trade\s+(?:Cas|Reg)|"
    r"Trade\s+Reg|\bL\.\s?Rep|\bGuide\b|\bCas(?:es|\.)|U\.\s?S\.\s?L\.\s?W|"
    r"A\.\s?F\.\s?T\.\s?R|\bU\.?S\.?T\.?C\b|U\.\s?S\.\s?P\.\s?Q|Evid\.\s?Serv|"
    r"Envtl|\bE\.\s?R\.\s?C|L\.\s?R\.\s?R\.\s?M|\bRep(?:orts?|\.|\s*$)|Bankr\.",
    re.IGNORECASE)


def without_looseleaf_cites(caption: str) -> str:
    """*caption* less the looseleaf cites it opens with."""
    text = caption or ""
    while True:
        m = _LOOSELEAF_CITE_RE.match(text)
        if (not m or not _LOOSELEAF_SERVICE_RE.search(m.group("service"))
                or not re.search(r"[A-Za-z]{2}", text[m.end():])):
            return text
        text = text[m.end():]


# A district court's docket number a court's own caption sets beside the "v."
# and its text runs into the party: "v. 3:14-cr-00388-MMA-2 RAVNEET SINGH".
_RUN_IN_DOCKET_RE = re.compile(
    r"(?<!\w)\d{1,2}:\d{2}-[A-Za-z]{2}-\d{3,6}(?:-[A-Za-z0-9]{1,4})*(?=\s|$)")

# An office set after a name with the comma lost: "Gary R. McCaughtry Warden".
# (Only after a middle initial, which shows the name to be a person's.)
_OFFICE_AFTER_NAME_RE = re.compile(
    r"((?:^|\sv\.\s+)[A-Z][\w'’-]+\s+(?:[A-Z]\.\s*)+[A-Z][\w'’-]+)\s+"
    r"(?:Warden|Sheriff|Superintendent|Secretary|Commissioner|Director|"
    r"Administrator|Trustee|Executor|Executrix)(?=\s*$|\s+v\.\s|,)")

# A party the caption names twice over: "Amalgamated Transit Union Amalgamated
# Transit Union, Local 1005" is the Union and then its Local.
_NAMED_TWICE_RE = re.compile(
    r"^(?P<party>\S+\s+\S.{8,}?)[.,;]?\s+(?P=party)(?!\w).*$", re.IGNORECASE)

# …and a person who follows a firm's designator with nothing between: "Home
# Depot, Inc. Mary A. Coleman, Home Depot U.S.A., Inc."
_AFTER_DESIGNATOR_RE = re.compile(
    r"\b(?:Inc|Corp|Ltd|LLC|L\.L\.C|Co)\.?\s+(?=[A-Z][a-z]+\s+[A-Z]\.\s)")


def _clean_caption(name: str) -> str:
    """*name* stripped of what is never part of a cited case name — the
    reporter's typography, footnote markers, cross-references, descriptive
    parentheticals, "et ux."-style words, spouses and aliases — before
    its parties are read."""
    # OCR renders the early reports' turned-comma apostrophe as U+2018
    # ("M‘Intosh"); normalize so name patterns and casing rules see it.
    name = re.sub(r"\s+", " ", (name or "").replace("‘", "'")).strip()
    name = without_looseleaf_cites(name)
    name = re.sub(r"\s+", " ", _RUN_IN_DOCKET_RE.sub("", name)).strip()
    name = normalize_et_al(name)
    # The Court's own short form of "Association", which the tables would
    # leave as it is: "National Collegiate Athletic Assn." is the NCAA.
    name = re.sub(r"\bAssn(s?)\b\.?", r"Association\1", name)
    # …and of "Department", "National", "County" and "Commission", as its
    # own list of its opinions gives a case's name: "Landor v. Louisiana Dept
    # of Corrections", "Thomas v. Humboldt Cty.", "Federal Election Comm’n".
    for short, word in _COURT_SHORT_FORMS:
        name = short.sub(word, name)
    # Rule 10.2.1(j): the Commissioner of Internal Revenue is cited simply as
    # the Commissioner.
    name = re.sub(
        r"((?:^|\sv\.\s+)Comm(?:issione|['’])r)\s+of\s+Int(?:ernal|'l|\.)\s+"
        r"Rev(?:enue|\.)(?=\s*(?:,|$|\sv\.|\set\s+al\b))", r"\1", name,
        flags=re.IGNORECASE)
    # A docket clerk's short way with an officer of an agency: "SEC., DHS
    # MULLIN" is Secretary Mullin (No. 25A952), and no Mr. Dhs.
    name = re.sub(r"(^|\sv\.\s+)S(?:EC|ec)\.,\s+[A-Z]{2,5}\s+(?=[A-Z])",
                  r"\1", name)
    # Acronyms a title-casing pass lowered go back to capitals first, so
    # the party rules below see "USA", not a surname "Usa" — and spaced
    # initials close up, so they see "U.S.", not "U. S.".
    name = _close_up_initials(_restore_acronym_case(name))
    # The old reports set an in rem vessel's name in quotation marks
    # (THE "SCOTLAND.", 105 U.S. 24) — the quotes are the reporter's
    # typography, never part of the Bluebook name.
    name = re.sub(r"[“”\"]", "", name)
    # The New York reports set "agt." (against) where others set "v." —
    # "Lowber agt. Wells", 13 How. Pr. 454 — and the Bluebook writes "v."
    # (rule 10.2.1).  Lowercase only: a capitalized "Agt." is an agent's
    # ("Smith, Gen. Agt.").
    name = re.sub(r"\s+ags?t\.\s+", " v. ", name)
    # …and the Michigan reports a "v" without its period ("People v
    # Kevorkian", 447 Mich 436), as CAP prints them.
    name = re.sub(r"(?<=\S)\s+vs?\s+(?=\S)", " v. ", name)
    # CourtListener has the earliest North Carolina and New York cases with a
    # period to spare — "State v. . Haywood", "Hinton v. . Whitehurst, Adm'r.
    # ," — and some of others' with no space before their "v.".
    name = re.sub(r"\sv\.\s+\.\s*(?=\S)", " v. ", name)
    name = re.sub(r"\.\s+,\s*$", ".", name)
    name = re.sub(r"\b(Petitioner|Respondent|Defendant|Plaintiff)v\.\s*"
                  r"(?=[A-Z])", r"\1 v. ", name)
    name = re.sub(r"\sV[Ss]\.\s+(?=\S)", " v. ", name)
    name = re.sub(r"^in\s+re:?\s+(?:the\s+)?matter\s+of\s+", "In re ", name,
                  flags=re.IGNORECASE)
    name = _CLERKS_NOTE_RE.sub("", name)
    # The Appellate Division's list has the party first: "CARR, JR.,
    # GLENWOOD E., PEOPLE v".
    listed = re.fullmatch(r"([^,]+),.*?\b(PEOPLE|People) v\.?", name)
    if listed:
        name = f"People v. {listed[1].title()}"
    # A bracket closed by a brace, or a brace by a bracket, is a scan's
    # garbling, never a name's: "CHIRAC and Others {VV] against REINICKER."
    # (24 U.S. 280).
    name = re.sub(r"\s*(?:\{[^{}\[\]]{0,6}\]|\[[^{}\[\]]{0,6}\})", "", name)
    # A caption's footnote marker clings to the end of the name — a
    # reference symbol ("THE EUGENE F. MORAN.*"), Scholar's bracketed form
    # ("The Eugene F. Moran.[1]", same token shape google_scholar's
    # _FN_MARK_RE reads), or a superscript digit that OCR sets as a plain
    # digit right after the sentence period ("THE EUGENE F. MORAN.1").  A
    # digit reached through a space ("Apollo 13", "No. 12") is part of the
    # name and stays.
    name = re.sub(
        # (One mark at a time: a run of them read as marks and as runs of
        # marks takes for ever to be found not to end a name, as in the
        # stars the Court of Federal Claims boxes its captions with.)
        r"(?:\s*(?:\[[^\]\s]{1,6}\]|[*†‡§¶#¹²³⁴⁵⁶⁷⁸⁹⁰]))+$", "", name)
    name = re.sub(r"(?<=\.)\d{1,2}$", "", name)
    # Strip any "(Re <underlying case>)" cross-reference before splitting:
    # its own " v. " would otherwise masquerade as this case's separator.
    name = strip_related_case_note(name)
    # Descriptive parentheticals are given-name-style baggage, not part of
    # the party's name: "Coca Cola Bottling Co. of Fresno (a Corporation)",
    # "Triestina Di Carlo (a Minor)".
    name = re.sub(r"\s*\(\s*an?\s+[^)]{0,40}\)", "", name, flags=re.IGNORECASE)
    name = _OFFICE_AFTER_NAME_RE.sub(r"\1", name)
    # The capacity a party sues in, its comma lost: "Jeanorah Williams
    # Individually and as Personal Representative and Next Friend to …"; whom
    # a bank holds for: "Bank of the Ozarks for the Registered Owners of …".
    name = re.sub(r"(?<!,)\s+individually\s+(?:and|&)\s+as\s.*?(?=\s+vs?\.\s|$)",
                  ", individually", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+for\s+the\s+registered\s+(?:owners|holders)\s+of\s.*?"
                  r"(?=\s+vs?\.\s|$)", "", name, flags=re.IGNORECASE)
    # "James Rowland and his successor in Office James H. Gomez".
    name = re.sub(r",?\s+(?:and|&)\s+(?:his|her|their)\s+successors?\s+in\s"
                  r".*?(?=\s+vs?\.\s|$)", "", name, flags=re.IGNORECASE)
    # Iowa's marriages, and who asked: "In re the Marriage of Matthew R.
    # Severin and Bouaphan S. Severin Upon the Petition of Matthew R. Severin".
    name = re.sub(r"(?<=\S),?\s+upon\s+the\s+petition\s+of\s.*$", "", name,
                  flags=re.IGNORECASE) if re.match(
                      r"in\s+(?:re|the)\b", name, re.IGNORECASE) else name
    # Oregon's workers' claims, whose parties a caption goes on to name: "In
    # the Matter of the Compensation of Lois J. Schoch, Claimant. Lois J.
    # SCHOCH, Petitioner, v. LUEPOLD & STEVENS".
    name = re.sub(r"^(?:in\s+re|(?:in\s+the\s+)?matter\s+of)\s+(?:the\s+)?"
                  r"comp(?:ensation|\.)\s+of\s+[^,]+,\s*claimants?\b[.,]?\s+"
                  r"(?=\S.*\sv\.\s)", "", name, flags=re.IGNORECASE)
    # A number the clerk or the grand jury gave the matter, and the parties
    # named after it: "…, (Gjp-86-2) Norman Perl, Richard Hunegs and …".
    if re.match(r"in\s+re\b", name, re.IGNORECASE):
        name = re.sub(r",?\s+\([A-Za-z]{2,4}-\d\d-\d+\)\s+[A-Z].*$", "", name)
    # Others who sue as a body, and what the body is: "FINN AND OTHERS AS
    # RAILROAD COMMISSION OF KENTUCKY".
    name = re.sub(r",?\s+(?:and|&)\s+others,?\s+as\s.*?(?=\s+vs?\.\s|$)", "",
                  name, flags=re.IGNORECASE)
    # Words indicating multiple parties are omitted (rule 10.2.1(a)):
    # "Calder et Wife", "Troxel et vir", "Brown and Others", "Wayman &
    # another".  ("et al." itself is handled with the party structure.)
    name = re.sub(
        r",?\s+(?:et|and|&)\s+(?:ux(?:or)?|vir|wife|husband|others?|another)"
        r"\.?(?=[\s,.;]|$)",
        "", name, flags=re.IGNORECASE)
    # …as is a spouse named and described together: "John P. Van Ness &
    # Marcia His Wife", "Charles Ward and Mary, his wife".
    name = re.sub(
        r"\s+(?:and|&)\s+[A-Z][\w'’-]*,?\s+(?:his|her)\s+(?:wife|husband)"
        r"(?=[\s,.]|$)",
        "", name, flags=re.IGNORECASE)
    # A d/b/a or a/k/a clause names an alias, not the party; when the alias
    # is the citation name it replaced the party upstream, so a surviving
    # clause drops: "…Life Advocates, dba NIFLA, et al." / "Robertson
    # a/k/a Mitchell Robinson a/k/a …".  Once an alias marker begins, the
    # remainder of that party is alias/designation matter; consuming it as a
    # unit avoids leaving corporate-suffix debris from a chain of aliases.
    # Bare "aka" is left alone — it is a real surname (Aka v. Wash. Hosp.
    # Ctr.).
    name = re.sub(
        r"(?:,?\s+(?:d/b/a|d\.b\.a\.|dba|a/k/a|a\.k\.a\.|f/k/a|f\.k\.a\.|"
        r"fka|n/k/a|nka|t/a|doing\s+business\s+as|also\s+known\s+as|"
        r"formerly\s+known\s+as)|,\s*aka)\s+"
        r".*?(?=\s+vs?\.\s+|$)",
        "", name, flags=re.IGNORECASE)
    return name


# What makes a matter's own name of what follows "Matter of": the person or
# thing a court is asked to do something about, not a party against another.
_MATTER_KIND_RE = re.compile(
    r"\b(?:estate|marriage|adoption|guardianship|custody|welfare|parentage|"
    r"paternity|conservatorship|dependency|detention|commitment|interest|"
    r"termination|discipline|will|trust|debtors?|bankrupts?|litigation)\b",
    re.IGNORECASE)


def _one_matter(name: str) -> str:
    """A procedural caption that names adversaries too, as it is cited (rule
    10.2.1(b)).  New York's proceedings against an officer or a board, and the
    claims and family matters it captions like them, are their parties' —
    "Matter of Engels v. DiNapoli" is Engels v. DiNapoli — since a case with
    adversaries takes no procedural phrase; a matter of someone's estate or
    debts is the matter's alone, whoever came to be heard in it: "In re James
    Vickers, Debtor. … v. Vickers" is In re Vickers."""
    parts = _V_SPLIT_RE.split(name, maxsplit=1)
    m = _PROCEDURAL_PREFIX_RE.match(name)
    if len(parts) != 2 or not m or not parts[0][m.end():].strip():
        return name
    if (re.match(r"(?:in\s+the\s+)?matter\s+of\b", name, re.IGNORECASE)
            and not _MATTER_KIND_RE.search(parts[0])
            and re.search(r"[A-Za-z]{2}", parts[1])):
        sides = [re.sub(r"^(?:the\s+)?(?:claim|application|petition)\s+of\s+",
                        "", parts[0][m.end():].strip(), flags=re.IGNORECASE),
                 parts[1]]
        return " v. ".join(_first_listed_party(p) or p for p in sides)
    return parts[0]


def abbreviate_case_name(name: str, *, court_state: str = "",
                         body_text: str = "", textual: bool = False) -> str:
    """Abbreviate a case name for use in a citation or filename per
    Bluebook rule 10.2.2 (= Indigo Book R11.3), dropping given names of
    individuals (rule 10.2.1(g)) and "State of" prefixes (10.2.1(f)).
    Safe to call twice.

    *textual* names the case as a textual sentence does (rule 10.2.1(c)):
    every rule of 10.2.1 applies, but only widely known acronyms and eight
    words are abbreviated — "&", "Ass'n", "Bros.", "Co.", "Corp.", "Inc.",
    "Ltd.", "No." — so "Guaranty Trust Company of New York v. York" is
    "Guaranty Trust Co. v. York", not "Guar. Tr. Co. v. York".  Give it the
    name as the caption has it: a name already abbreviated keeps its
    abbreviations, which cannot all be read back ("Tr." is Trust or
    Trustee).

    *court_state* is the state whose own courts decided the case (any
    spelling: "new york", "N.Y."), which rule 10.2.1(f) needs to finish the
    job on a "State of"/"Commonwealth of"/"People of" party: cited to that
    state's own courts the designation is what survives ("People v.
    Zackowitz"), cited to anyone else's the state name is ("New York v.
    Tanella").  Left empty — the court is unknown, or is a federal one —
    the state name is kept, as it is for every court but that state's own.
    See :func:`court_catalog.state_of_court`, which derives it from a court
    id or a court name.

    *body_text* is the opinion's own text, when the caller has it.  Its
    prose settles a personal name the given-name lists don't know — the
    party it calls "Iqbal" is Javaid Iqbal's surname (rule 10.2.1(g)).
    Without it, those names fall back to the Census name files."""
    if textual != _TEXTUAL.get():
        mode = _TEXTUAL.set(textual)
        try:
            return abbreviate_case_name(name, court_state=court_state,
                                        body_text=body_text, textual=textual)
        finally:
            _TEXTUAL.reset(mode)
    # A res the caption or the opinion marks as one (the quotes are cleaned
    # away below).
    res = _in_rem_res_names(name, body_text)
    if res and not res <= _IN_REM_RES.get():
        marked = _IN_REM_RES.set(_IN_REM_RES.get() | res)
        try:
            return abbreviate_case_name(name, court_state=court_state,
                                        body_text=body_text, textual=textual)
        finally:
            _IN_REM_RES.reset(marked)
    # A dispute inside a bankruptcy is cited by its parties, the bankruptcy
    # in parentheses after them.
    case, matter = case_and_matter(name)
    if matter:
        case, matter = (abbreviate_case_name(
            part, court_state=court_state, body_text=body_text,
            textual=textual) for part in (case, matter))
        return f"{case} ({matter})" if matter.startswith("In re ") else case
    name = _clean_caption(name)
    if not name:
        return name
    collective = collective_case_name(name)
    if collective:
        return _finish_case_name(collective)
    name = in_re_for_petition(name) or cut_in_re_companions(name)
    # An ejectment party is cited as the caption puts it — "Den ex dem.
    # Murray", "Lessee of Livingston", "Hunter's Lessee" — until the citing
    # opinions say otherwise (see ejectment_case_names).
    eject = _ejectment_names(name, court_state, body_text)
    if eject is not None:
        return eject.names[eject.default]
    # Only the first-listed case of a consolidated caption is cited (rule
    # 10.2.1(b)).  The caption readers cut the others off, but a name that
    # comes another way — a stored record, a CourtListener caseName — can
    # still carry them: "Bostock v. Clayton County, Georgia. Altitude
    # Express, Inc., et al., Petitioners v. Zarda …".  An in-re caption has
    # no "v." of its own, so any in it belongs to a companion.
    parts = _V_SPLIT_RE.split(name, maxsplit=1)
    # A middle initial "V." that a title-casing pass lowered reads as the
    # separator: "Francis v. Lorenzo, Petitioner v. SEC" is Francis V.
    # Lorenzo's case — a lone given name ahead of it, and a party's role
    # before the true "v." still to come, give it away.
    if (len(parts) == 2 and re.fullmatch(r"[A-Z][a-z]+", parts[0])
            and parts[0].lower() in _GIVEN_NAMES):
        rest = _V_SPLIT_RE.split(cut_companion_cases(parts[1]), maxsplit=1)
        if len(rest) == 2 and re.search(
                r",\s*" + _ROLE_RUN + r",?$", rest[0], re.IGNORECASE):
            name = f"{parts[0]} V. {parts[1]}"
            parts = _V_SPLIT_RE.split(name, maxsplit=1)
    if len(parts) == 2 and not _PROCEDURAL_PREFIX_RE.match(parts[0]):
        parts[1] = cut_companion_cases(parts[1])
        # …and only the first party of each side (rule 10.2.1(a)) — unless
        # the side names a plaintiff before another "v.", when the caption
        # has lost what joined its first two names ("Jackson v. Hart,
        # Plaintiff in Error v. Elias Lamphire" is Jackson ex dem. Hart's
        # case against Lamphire) and cutting it would name another case.
        rest = _V_SPLIT_RE.split(parts[1].split(";", 1)[0], maxsplit=1)
        if not (len(rest) == 2 and re.search(
                r",\s*(?:plaintiffs?|petitioners?|appellants?|complainants?|"
                r"libell?ants?|relators?)(?:\s+in\s+error)?,?$",
                rest[0], re.IGNORECASE)):
            parts = [_first_listed_party(p) or p for p in parts]
    else:
        name = _one_matter(cut_companion_cases(name))
        parts = _V_SPLIT_RE.split(name, maxsplit=1)
    # Rule 10.2.1(d) keeps "The" when it is part of the name of the object of
    # an in rem action: an adversary-less caption opening with "The" names
    # the res itself — an admiralty vessel ("The Silvia", "The Paquete
    # Habana") — and the ship's proper name survives whole, since party
    # rules would misread it as a litigant ("The Daniel Ball" is not
    # Mr. Ball).  Grouped-litigation popular names ("The Prize Cases") and a
    # bare business name ("The Boeing Company") are not in rem objects and
    # still shed the article through the ordinary party path.
    if len(parts) == 1:
        res = _strip_party_designations(parts[0])
        art = re.match(r"the\s+(?=\S)", res, flags=re.IGNORECASE)
        if art:
            last = re.sub(r"[^a-z]", "", res.split()[-1].lower())
            if (last not in _APPOSITIVE_ENTITY_TERMS
                    and not re.fullmatch(r"cases?", last)):
                return _strip_trailing_period(
                    _lowercase_small_words("The " + res[art.end():]))
    names = _OpinionNames(body_text) if body_text else None
    joined = " v. ".join(
        _drop_redundant_entity(
            _abbreviate_party(p, court_state=court_state, names=names))
        for p in parts
    )
    return _finish_case_name(joined)


def _close_up_initials(name: str) -> str:
    """Close up adjacent single capitals (rule 6.1(a)): "Home Depot U. S.
    A., Inc." -> "U.S.A.", "Purdue Pharma L. P." -> "L.P." — unless a
    longer abbreviation follows the run, as in "S. S. N. Am." (the steamship
    North America), where the initials may belong to it.  A firm's legal
    form ends its name and is no such abbreviation: "Chevron U. S. A. Inc."
    is Chevron U.S.A. Inc. (467 U.S. 837)."""
    def close(m: re.Match) -> str:
        after = name[m.end():]
        if (re.match(r"\s+[A-Z][a-z]+\.", after)
                and not re.match(r"\s+(?:Inc|Co|Cos|Corp|Ltd|Bros)\.",
                                 after)):
            return m.group(0)
        return re.sub(r"\s+", "", m.group(0))
    return re.sub(r"(?<![\w.])[A-Z]\.(?:\s+[A-Z]\.)+(?![\w])", close, name)


def _capitalize_compounds(name: str) -> str:
    """Capitalize each word of a hyphenated compound, as a title-cased
    caption does — "Take-two" and "Mont.-dakota" are casing slips for
    "Take-Two" and "Mont.-Dakota".  Short pieces and small words keep their
    case ("Co-op", "Mother-in-Law", "Match-e-Be-Nash-She-Wish")."""
    def cap(m: re.Match) -> str:
        pieces = m.group(0).split("-")
        if not pieces[0][:1].isupper():
            return m.group(0)
        return "-".join(pieces[:1] + [
            p[0].upper() + p[1:]
            if (len(p) >= 3 and p.isalpha() and p.islower()
                and p not in _CAPTION_SMALL_WORDS
                and p not in _SURNAME_PARTICLES)
            else p
            for p in pieces[1:]])
    return re.sub(r"[^\W\d_][\w.'’]*(?:-[^\W\d_][\w'’]*)+", cap, name)


def name_persons_by_surname(name: str, body_text: str) -> str:
    """*name* with each party the opinion's prose shows to be a person cut
    to the surname (rule 10.2.1(g)) — "Haaland v. Chad Everet Brackeen" ->
    "Haaland v. Brackeen" — and nothing else changed.

    For a caller that keeps a caption unabbreviated for later use but has
    the opinion's text only now: a party changes only where the prose
    changes how :func:`abbreviate_case_name` reads it, so the caption
    abbreviates later, without the text, to what it would have with it."""
    if not name or not body_text:
        return name
    sides = _V_SPLIT_RE.split(name, maxsplit=1)
    if len(sides) != 2 or _PROCEDURAL_PREFIX_RE.match(sides[0]):
        return name
    names = _OpinionNames(body_text)
    changed = False
    for k, side in enumerate(sides):
        party = _strip_party_designations(side.strip())
        read = _abbreviate_party(party, names=names)
        if (read != _abbreviate_party(party)
                and re.search(r"(?<!\w)%s$" % re.escape(read),
                              party.strip(" .,"), re.IGNORECASE)):
            sides[k] = read
            changed = True
    return " v. ".join(sides) if changed else name


if __name__ == "__main__":
    _CASES = [
        ("United States v. Nixon", "United States v. Nixon"),
        ("United States of America v. Smith", "United States v. Smith"),
        ("California v. Texas", "California v. Texas"),
        ("New York Times Company v. Sullivan",
         "N.Y. Times Co. v. Sullivan"),
        ("National Labor Relations Board v. "
         "Jones and Laughlin Steel Corporation",
         "NLRB v. Jones & Laughlin Steel Corp."),
        # Rule 10.2.1(a): only the first-listed party on each side is kept —
        # but only when every '&'-joined segment reads as an individual, so
        # firm names containing '&' stay whole.
        ("Charles Ward & Mary Ward v. Johanan Zelikovsky",
         "Ward v. Zelikovsky"),
        ("Charles Ward and Mary Ward v. Johanan Zelikovsky",
         "Ward v. Zelikovsky"),
        # …and a person named by initials alone is one too.
        ("J.K.J. and M.J.J. v. Polk County and Darryl L. Christensen",
         "J.K.J. v. Polk County"),
        ("John Smith & Acme Corp. v. Jane Doe",
         "John Smith & Acme Corp. v. Doe"),
        ("United States v. Carolene Products Company",
         "United States v. Carolene Prods. Co."),
        ("Natural Resources Defense Council, Inc. v. "
         "United States Environmental Protection Agency",
         "Nat. Res. Def. Council, Inc. v. EPA"),
        ("Department of Homeland Security v. "
         "Regents of the University of California",
         "Dep't of Homeland Sec. v. Regents of the Univ. of Cal."),
        ("Mercy Hospital, Inc. v. Jackson", "Mercy Hosp., Inc. v. Jackson"),
        ("Law v. Siegel", "Law v. Siegel"),
        ("In re Standard Jury Instructions",
         "In re Standard Jury Instructions"),
        ("Doctor's Associates, Inc. v. Casarotto",
         "Doctor's Assocs., Inc. v. Casarotto"),
        ("West Virginia v. Environmental Protection Agency",
         "West Virginia v. EPA"),
        # A leading geographic abbreviation must survive rule 10.2.1(h): "Pa."
        # (Pennsylvania) collides with the "P.A." entity term but is part of the
        # name, not a trailing corporate suffix.
        ("Pennsylvania Coal Co. v. Mahon", "Pa. Coal Co. v. Mahon"),
        ("Pennsylvania Coal Company v. Mahon et al.", "Pa. Coal Co. v. Mahon"),
        # A redundant designator that *does* trail the firm marker is still
        # dropped.
        ("Acme Coal Corp., Inc. v. Smith", "Acme Coal Corp. v. Smith"),
        # Anonymized party by initials: periods, no spaces (rule 10.2.1(b)).
        ("The Florida Star v. B. J. F.", "Fla. Star v. B.J.F."),
        ("DL v. Huebner", "D.L. v. Huebner"),
        ("Trump v. J. G. G.", "Trump v. J.G.G."),
        ("In re JW", "In re J.W."),
        ("Ex parte D. L.", "Ex parte D.L."),
        ("In the Matter of JW", "In re J.W."),
        ("In re Gault", "In re Gault"),
        ("Nat'l Lab. Rels. Bd. v. Jones & Laughlin Steel Corp.",
         "NLRB v. Jones & Laughlin Steel Corp."),
        # Given names (rule 10.2.1(g))
        ("Mercy Hospital, Inc. v. Ernestine Jackson",
         "Mercy Hosp., Inc. v. Jackson"),
        ("Jane Roe v. Henry Wade", "Roe v. Wade"),
        ("John W. Smith, Jr. v. Acme Corporation", "Smith v. Acme Corp."),
        ("Nathan Van Buren v. United States", "Van Buren v. United States"),
        ("Virginia Smith v. Texas", "Smith v. Texas"),
        ("Burwell v. Hobby Lobby Stores, Inc.",
         "Burwell v. Hobby Lobby Stores, Inc."),
        ("Planned Parenthood of Southeastern Pennsylvania v. Robert Casey",
         "Planned Parenthood v. Casey"),
        ("George Washington University v. Violet Aldridge",
         "George Washington Univ. v. Aldridge"),
        ("Chase Bank v. Mary McCoy", "Chase Bank v. McCoy"),
        # Geographic parties (rules 10.2.1(f), 10.2.2)
        ("State of Washington v. Glucksberg", "Washington v. Glucksberg"),
        ("People of the State of Illinois v. Gates", "Illinois v. Gates"),
        # A municipal unit that is the entire party keeps its full name in
        # either word order (rule 10.2.2): the unit word — City/County/Village/
        # Township/Parish — is not abbreviated, matching City/Town/Borough,
        # which no table abbreviates anyway.
        ("City of New York v. United States Department of Defense",
         "City of New York v. U.S. Dep't of Def."),
        ("Village of Arlington Heights v. "
         "Metropolitan Housing Development Corporation",
         "Village of Arlington Heights v. Metro. Hous. Dev. Corp."),
        ("County of Sacramento v. Lewis", "County of Sacramento v. Lewis"),
        ("Township of Willingboro v. Doe", "Township of Willingboro v. Doe"),
        ("Parish of Jefferson v. Doe", "Parish of Jefferson v. Doe"),
        ("Town of Greece v. Susan Galloway", "Town of Greece v. Galloway"),
        # Rule 10.2.1(f): a prepositional phrase of location is omitted —
        # a "borough of" or "township of" phrase along with the rest — unless
        # that leaves the party one word, or the place is part of a business,
        # office or institution's name.  A "city of" expression that survives
        # drops ("Mayor of New York"), and one *beginning* a party is kept
        # (see the City/Village/Township cases above).
        ("Brown v. Board of Education of Topeka", "Brown v. Bd. of Educ."),
        ("Surrick v. Board of Wardens of the Port of Philadelphia",
         "Surrick v. Bd. of Wardens"),
        ("Shapiro v. Bank of Harrisburg", "Shapiro v. Bank of Harrisburg"),
        ("Mayor of the City of New York v. Clark", "Mayor of N.Y. v. Clark"),
        ("Doremus v. Board of Education of the Borough of Hawthorne",
         "Doremus v. Bd. of Educ."),
        ("Board of Education of Township of Piscataway v. Taxman",
         "Bd. of Educ. v. Taxman"),
        ("Board of Education of Kiryas Joel Village School District "
         "v. Grumet",
         "Bd. of Educ. of Kiryas Joel Vill. Sch. Dist. v. Grumet"),
        ("Standard Oil Co. of New Jersey v. United States",
         "Standard Oil Co. of N.J. v. United States"),
        ("School District of Abington Township v. Schempp",
         "Sch. Dist. of Abington Twp. v. Schempp"),
        # …and a caption's trailing ", <State>" goes the same way.
        ("Kelo v. City of New London, Connecticut",
         "Kelo v. City of New London"),
        ("McCreary County, Kentucky v. "
         "American Civil Liberties Union of Kentucky",
         "McCreary County v. ACLU of Ky."),
        ("Seminole Tribe of Florida v. Florida",
         "Seminole Tribe of Fla. v. Florida"),
        # Table T10's cities abbreviate inside a longer name (rule 10.2.2)
        # and stay whole as the entire party.
        ("Cannon v. University of Chicago", "Cannon v. Univ. of Chi."),
        ("San Francisco Arts & Athletics, Inc. v. United States Olympic "
         "Committee", "S.F. Arts & Athletics, Inc. v. U.S. Olympic Comm."),
        ("Terminiello v. Chicago", "Terminiello v. Chicago"),
        ("Lockyer v. City and County of San Francisco",
         "Lockyer v. City & County of San Francisco"),
        # An office after a lone surname describes the party and goes (rules
        # 10.2.1(e), (g)).
        ("Bowers, Attorney General of Georgia v. Hardwick",
         "Bowers v. Hardwick"),
        ("Roe v. Wade, District Attorney of Dallas County", "Roe v. Wade"),
        # A consolidated caption cites its first case alone (rule 10.2.1(b)),
        # however the name arrived.
        ("Bostock v. Clayton Cnty., Georgia. Altitude Express, Inc., et al., "
         "Petitioners v. Melissa Zarda", "Bostock v. Clayton County"),
        ("Olmstead v. U.S.. Green Et Al. v. Same. McInnis v. Same",
         "Olmstead v. United States"),
        ("Soldal v. Cook County", "Soldal v. Cook County"),
        ("Los Angeles County v. Humphries", "Los Angeles County v. Humphries"),
        ("Washington County v. Gunther", "Washington County v. Gunther"),
        ("Jefferson Parish v. Hyde", "Jefferson Parish v. Hyde"),
        ("Willingboro Township v. Doe", "Willingboro Township v. Doe"),
        ("New York City v. Doe", "New York City v. Doe"),
        ("Kansas City v. Doe", "Kansas City v. Doe"),
        # A T6 word inside the place's own proper name ("Atlantic", "Central",
        # "National", "Commerce") is part of the name, not a descriptor, so the
        # whole unit still stays whole rather than shortening to "Atl. City".
        ("Atlantic City v. Doe", "Atlantic City v. Doe"),
        ("Central City v. Doe", "Central City v. Doe"),
        ("National City v. Doe", "National City v. Doe"),
        ("City of Commerce v. Doe", "City of Commerce v. Doe"),
        ("City of Central Falls v. Doe", "City of Central Falls v. Doe"),
        # The unit word does abbreviate when an institution follows it and the
        # party is a larger entity rather than the bare place — whether the
        # institution is joined by "of" or trails the place directly.
        ("City of New York Department of Parks v. Doe",
         "City of N.Y. Dep't of Parks v. Doe"),
        ("City of New York Police Department v. Doe",
         "City of N.Y. Police Dep't v. Doe"),
        ("Atlantic City Board of Education v. Doe",
         "Atl. City Bd. of Educ. v. Doe"),
        ("Cook County Board of Review v. Smith",
         "Cook Cnty. Bd. of Rev. v. Smith"),
        ("Doe v. Cook County Department of Corrections",
         "Doe v. Cook Cnty. Dep't of Corr."),
        # Relator constructions (rule 10.2.1(b)): the named party ahead of
        # "ex rel." keeps its full geographic name (rule 10.2.2), even when the
        # source abbreviated it; the relator abbreviates normally.
        ("Indiana ex rel. Anderson v. Brand",
         "Indiana ex rel. Anderson v. Brand"),
        ("NAACP v. Alabama ex rel. Patterson",
         "NAACP v. Alabama ex rel. Patterson"),
        ("Ind. Ex Rel. Anderson v. Brand", "Indiana ex rel. Anderson v. Brand"),
        ("U.S. ex rel. John Turner v. Williams",
         "United States ex rel. Turner v. Williams"),
        ("United States ex rel. Skinner & Eddy Corp. v. McCarl",
         "United States ex rel. Skinner & Eddy Corp. v. McCarl"),
        ("State of Ohio ex rel. Smith v. Jones", "Ohio ex rel. Smith v. Jones"),
        ("People of the State of New York ex rel. Spitzer v. Grasso",
         "New York ex rel. Spitzer v. Grasso"),
        ("W. Va. ex rel. Discover Fin. Servs. v. Nibert",
         "West Virginia ex rel. Discover Fin. Servs. v. Nibert"),
        # A natural person named with an office/title is cited by surname alone
        # (rules 10.2.1(g), (e)); a firm ending in a corporate designator is
        # left intact.
        ("United States ex rel. Roger Grundset v. Gayle Franzen, "
         "Director, Department of Corrections, State of Illinois",
         "United States ex rel. Grundset v. Franzen"),
        ("Janet Reno, Attorney General v. American Civil Liberties Union",
         "Reno v. ACLU"),
        ("Sara Lee, Inc. v. Kraft Foods", "Sara Lee, Inc. v. Kraft Foods"),
        ("Dean Witter Reynolds, Inc. v. Byrd",
         "Dean Witter Reynolds, Inc. v. Byrd"),
        # An honorific or rank marks a natural person: the title drops (rule
        # 10.2.1(e)) and the surname reduction applies even through an
        # unrecognized middle name — but a brand or firm whose name merely
        # starts with such a word is never truncated.
        ("Pecos River Talc LLC v. Dr. Theresa Swain Emory",
         "Pecos River Talc LLC v. Emory"),
        ("Smith v. Sgt. William Brown, Jr.", "Smith v. Brown"),
        ("Doe v. Officer Daniel Pantaleo", "Doe v. Pantaleo"),
        ("Jones v. Lt. Col. James Wilson", "Jones v. Wilson"),
        ("Dr Pepper Bottling Co. v. Smith", "Dr Pepper Bottling Co. v. Smith"),
        ("Mrs. Fields Cookies v. Smith", "Mrs. Fields Cookies v. Smith"),
        ("Miss Universe L.P. v. Smith", "Miss Universe L.P. v. Smith"),
        # Party designations from a reporter caption strip from the right,
        # alternating with "et al." (rules 10.2.1, 10.2.1(a)).
        ("Pecos River Talc LLC, Plaintiff, v. Dr. Theresa Swain Emory, "
         "et al., Defendants.",
         "Pecos River Talc LLC v. Emory"),
        ("Standard Oil Co., Defendant-Appellant v. United States",
         "Standard Oil Co. v. United States"),
        # Stray trailing period from the source is dropped; a period that
        # belongs to a trailing abbreviation or initialism is kept.
        ("Ex parte Young.", "Ex parte Young"),
        ("Ex parte Merryman.", "Ex parte Merryman"),
        ("Youngstown Sheet & Tube Co. v. Sawyer.",
         "Youngstown Sheet & Tube Co. v. Sawyer"),
        ("Pennsylvania Coal Co.", "Pa. Coal Co."),
        ("In re J.G.G.", "In re J.G.G."),
        # Procedural-phrase prefix normalized to canonical form (rule
        # 10.2.1(b)) regardless of the source's casing.
        ("Ex Parte Young", "Ex parte Young"),
        ("In Re Gault", "In re Gault"),
        ("In Re Winship", "In re Winship"),
        ("Ex Parte Merryman.", "Ex parte Merryman"),
        ("In Re Gerald Gault", "In re Gault"),
        # Alabama-style certiorari caption: the "(Re <underlying case>)"
        # cross-reference drops, the sentence period is not part of the
        # surname, and the given names reduce (rule 10.2.1(g)).
        ("Ex parte Anthony P. Murphy. (Re Anthony Paul Murphy v. State).",
         "Ex parte Murphy"),
        ("Ex parte Anthony P. Murphy.", "Ex parte Murphy"),
        # A firm led by a given name is not a person (entity-term guard).
        ("Katherine Inc. v. Smith", "Katherine Inc. v. Smith"),
        ("Matter of Standard Jury Instructions",
         "In re Standard Jury Instructions"),
        # Rule 10.2.1(d): the object of an in rem action keeps its "The",
        # and the vessel's proper name is never reduced or abbreviated.
        ("The Silvia", "The Silvia"),
        ("The Paquete Habana", "The Paquete Habana"),
        ("The Western Maid", "The Western Maid"),
        ("The Thomas Jefferson", "The Thomas Jefferson"),
        ("The Silvia.", "The Silvia"),
        ("The Western Maid, et al.", "The Western Maid"),
        # The reporter may set the vessel's name in quotation marks
        # (THE "SCOTLAND.", 105 U.S. 24): the quotes are typography only.
        ("The “Scotland.”", "The Scotland"),
        ('The "Scotland."', "The Scotland"),
        # A footnote marker at the end of a reporter caption — a reference
        # symbol or an OCR-flattened superscript digit — is no part of the
        # name; a digit reached through a space is ("Apollo 13").
        ("The Eugene F. Moran.*", "The Eugene F. Moran"),
        ("The Eugene F. Moran.†", "The Eugene F. Moran"),
        ("The Eugene F. Moran.1", "The Eugene F. Moran"),
        ("The Eugene F. Moran.[1]", "The Eugene F. Moran"),
        ("The Eugene F. Moran.[*]", "The Eugene F. Moran"),
        ("Marbury v. Madison.[2]", "Marbury v. Madison"),
        ("Youngstown Sheet & Tube Co. v. Sawyer.*",
         "Youngstown Sheet & Tube Co. v. Sawyer"),
        # "The King" / "The Queen" as a party also keeps the article.
        ("The King v. Joyce", "The King v. Joyce"),
        ("The Queen v. Dudley", "The Queen v. Dudley"),
        # A listed in rem object keeps its "The" even inside an adversary
        # caption; an unlisted entity's article still drops there.
        ("United States v. The Amistad", "United States v. The Amistad"),
        ("United States v. The Amistad.", "United States v. The Amistad"),
        # A grouped-litigation popular name is not an in rem object, nor is
        # a bare business name: their leading article still drops.
        ("The Prize Cases", "Prize Cases"),
        ("The Pocket Veto Case", "Pocket Veto Case"),
        # A group's popular name is cited alone, its words unabbreviated.
        ("Civil Rights Cases", "Civil Rights Cases"),
        ("Legal Tender Cases. Knox v. Lee", "Legal Tender Cases"),
        ("The Boeing Company", "Boeing Co."),
        # Widely recognized initials (rule 10.2.1(c))
        ("Lorenzo v. Securities and Exchange Commission", "Lorenzo v. SEC"),
        ("Securities & Exchange Commission v. Edwards", "SEC v. Edwards"),
        ("Smith v. Federal Communications Commission", "Smith v. FCC"),
        ("Doe v. Federal Bureau of Investigation", "Doe v. FBI"),
        ("National Labor Relations Board v. Acme Corporation",
         "NLRB v. Acme Corp."),
        ("United States Environmental Protection Agency v. Smith",
         "EPA v. Smith"),
        ("The Equal Employment Opportunity Commission v. Abercrombie",
         "EEOC v. Abercrombie"),
        ("SEC v. Edwards", "SEC v. Edwards"),  # already-initialed: unchanged
        # Already-abbreviated long forms also fold to the initials
        ("Sec. & Exch. Comm'n v. Edwards", "SEC v. Edwards"),
        ("Nat'l Lab. Rels. Bd. v. Acme Corp.", "NLRB v. Acme Corp."),
        ("U.S. Env't Prot. Agency v. Smith", "EPA v. Smith"),
        ("Fed. Commc'ns Comm'n v. Smith", "FCC v. Smith"),
        # Rule 10.2.1(a) whatever separates a side's parties: semicolons, a
        # role, a firm's designator, a description (10.2.1(e)).
        ("Jason Wolford; Alison Wolford; Haw. Firearms Coal. v. Lopez",
         "Wolford v. Lopez"),
        ("Hill v. Lockheed Martin Corp., Defendant-Appellee, Equal "
         "Employment Opportunity Commission, Amicus",
         "Hill v. Lockheed Martin Corp."),
        ("Folkens v. Wyland Worldwide, LLC, a Cal. Corp.",
         "Folkens v. Wyland Worldwide, LLC"),
        # Acronyms and initials a title-casing pass lowered.
        ("Reno v. Aclu", "Reno v. ACLU"),
        ("Whittle v. U.s.", "Whittle v. United States"),
        ("Home Depot U. S. A., Inc. v. Jackson",
         "Home Depot U.S.A., Inc. v. Jackson"),
        # Given names the curated list lacks, from the Census files — but
        # never a name written surname first.
        ("Dulles v. Susanne Richter", "Dulles v. Richter"),
        ("United States v. Wong Kim Ark", "United States v. Wong Kim Ark"),
    ]
    # Rule 10.2.1(f)'s other half: cited to the deciding state's own courts,
    # "State"/"Commonwealth"/"People" is what survives instead of the state
    # name.  Third element is that state; the pairs above all cite it with no
    # court known, which keeps the state name.
    _STATE_COURT_CASES = [
        ("The People of the State of New York, Respondent, "
         "v. Joseph Zackowitz, Appellant.", "People v. Zackowitz", "new york"),
        # An abbreviated spelling of the same state reads the same.
        ("People of the State of New York v. Zackowitz",
         "People v. Zackowitz", "N.Y."),
        # Already in its state-court form: unchanged, so the pass is safe to
        # repeat.
        ("People v. Zackowitz", "People v. Zackowitz", "new york"),
        # A different state's courts, or a federal one (no state at all), cite
        # the state by name.
        ("People of the State of New York v. Zackowitz",
         "New York v. Zackowitz", "illinois"),
        ("People of the State of New York v. Tanella",
         "New York v. Tanella", ""),
        ("State of Washington v. Glucksberg", "State v. Glucksberg",
         "washington"),
        ("Commonwealth of Massachusetts v. John Smith", "Commonwealth v. Smith",
         "massachusetts"),
        ("People of the State of Illinois v. Gates", "People v. Gates",
         "illinois"),
        # The designation survives on either side of the "v.".
        ("John Stern v. State of Florida", "Stern v. State", "florida"),
        ("John Stern v. State of Florida", "Stern v. Florida", ""),
        # A relator tail rides along (rule 10.2.1(b)).
        ("People of the State of New York ex rel. Spitzer v. Grasso",
         "People ex rel. Spitzer v. Grasso", "new york"),
        ("State of Ohio ex rel. Smith v. Jones", "State ex rel. Smith v. Jones",
         "ohio"),
    ]
    failed = 0
    for raw, want in _CASES:
        got = abbreviate_case_name(raw)
        ok = got == want
        failed += not ok
        print(("ok   " if ok else "FAIL ") + f"{raw!r} -> {got!r}"
              + ("" if ok else f"  (want {want!r})"))
    for raw, want, state in _STATE_COURT_CASES:
        got = abbreviate_case_name(raw, court_state=state)
        ok = got == want
        failed += not ok
        print(("ok   " if ok else "FAIL ")
              + f"[{state or 'no court'}] {raw!r} -> {got!r}"
              + ("" if ok else f"  (want {want!r})"))
    raise SystemExit(1 if failed else 0)
