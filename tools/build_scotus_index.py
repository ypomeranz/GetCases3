"""Build ``scotus_index.tsv.gz``: every Supreme Court opinion's name, citations
and date, for :mod:`scotus_index`.

    python tools/build_scotus_index.py crawl    # fetch what is not yet fetched
    python tools/build_scotus_index.py build    # write the index
    python tools/build_scotus_index.py pages    # only put in the S. Ct. pages
                                                # and the mended cases

The crawl keeps what it fetches in ``_scotus_build/raw`` (not tracked) and
skips what is already there; delete ``court-*.json`` and ``orders-*.json`` to
refresh the latest Terms.  Sources, all public:

* static.case.law's list of cases for each volume of the U.S. Reports
  (1–572, to June 2014) and of the Supreme Court Reporter (134–140);
* GovInfo's metadata for volumes 569–583 (2013–March 2018);
* the Court's own table of each Term's opinions from October Term 2017, and of
  the separate writings on its orders from October Term 2018, the first whose
  table gives their pages;
* the Court's "Dates of Decisions" for volumes 2–107, whose reports give only
  the term, with the short titles the Reporter of Decisions recommends;
* ``tools/sct_pages.tsv``, the S. Ct. pages of the cases since, which none of
  those gives (see ``tools/build_sct_pages.py``);
* ``tools/us_mended.tsv``, the cases static.case.law's list has wrong, checked
  against CourtListener's and the citations of the courts since: those it
  leaves out (Buckley v. Valeo), those it has a page late (The Charming Betsy,
  2 Cranch 64), and the opinions it gives no citation but the U.S. Reports',
  which pass here for writings on orders.

The Court takes a case off its Term's table once the volume it is in is bound:
the table for October Term 2017 begins with volume 584.  When a later one loses
its first volumes too, GOVINFO_VOLUMES is to reach as far as they do; the
build stops if a volume is left with no cases.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import sys
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bluebook_names  # noqa: E402
import name_corrections  # noqa: E402
import scotus_index  # noqa: E402

RAW = ROOT / "_scotus_build" / "raw"
OUT = ROOT / "scotus_index.tsv.gz"
SCT_PAGES = ROOT / "tools" / "sct_pages.tsv"
MENDED = ROOT / "tools" / "us_mended.tsv"
USER_AGENT = "GetCases/1.0 (legal research tool)"

CASE_LAW = "https://static.case.law"
GOVINFO = "https://www.govinfo.gov/metadata/pkg/USREPORTS-{vol}/mods.xml"
DATES = "https://www.supremecourt.gov/opinions/datesofdecisions.pdf"
SCT_VOLUMES = range(134, 141)
GOVINFO_VOLUMES = range(569, 584)
FIRST_COURT_TERM = 17
FIRST_ORDERS_TERM = 18

#: Words of text above which an entry the Supreme Court Database does not
#: list is a writing — an opinion respecting an order, or in chambers —
#: rather than a line of an order list.
WRITING_WORDS = 150
#: The page a volume's in-chambers opinions start at.
IN_CHAMBERS_PAGE = 1301

OPINION, SEPARATE, CHAMBERS = "o", "s", "c"


# ---------------------------------------------------------------------------
# Crawl
# ---------------------------------------------------------------------------

def _reduce(case: dict) -> dict:
    """What the index needs of a static.case.law record."""
    analysis = case.get("analysis") or {}
    return {
        "name": case.get("name") or "",
        "abbr": case.get("name_abbreviation") or "",
        "date": case.get("decision_date") or "",
        "docket": case.get("docket_number") or "",
        "first": case.get("first_page") or "",
        "cites": [c.get("cite") or "" for c in case.get("citations") or []],
        "words": analysis.get("word_count") or 0,
        "rank": (analysis.get("pagerank") or {}).get("percentile") or 0,
    }


def crawl() -> int:
    import requests

    import scotus_recent

    RAW.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    def get(url: str, kind: str):
        for attempt in range(4):
            try:
                r = session.get(url, timeout=90)
                r.raise_for_status()
                if kind not in r.headers.get("content-type", ""):
                    raise ValueError(f"not {kind}")
                return r
            except Exception as exc:
                error = exc
                time.sleep(2 * attempt + 1)
        raise error

    def save(name: str, fetch) -> str:
        """Keep what *fetch* returns; "" or what went wrong."""
        out = RAW / name
        if out.exists():
            return ""
        try:
            text = fetch()
        except Exception as exc:
            return f"{name}: {type(exc).__name__} {exc}"
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(text if isinstance(text, bytes)
                        else text.encode("utf-8"))
        tmp.replace(out)
        return ""

    def case_law(slug: str, vol: str) -> str:
        cases = get(f"{CASE_LAW}/{slug}/{vol}/CasesMetadata.json", "json")
        return json.dumps([_reduce(c) for c in cases.json()],
                          ensure_ascii=False)

    def court_term(term: int) -> str:
        rows = scotus_recent.fetch_term_opinions(term)
        return json.dumps([r.to_dict() for r in rows], ensure_ascii=False)

    def orders_term(term: int) -> str:
        rows = scotus_recent.group_order_opinions(
            scotus_recent.fetch_term_opinions(
                term, scotus_recent.RELATING_TO_ORDERS))
        return json.dumps([{"name": r.name, "citation": r.citation,
                            "date": r.date, "docket": r.docket}
                           for r in rows], ensure_ascii=False)

    volumes = get(f"{CASE_LAW}/us/VolumesMetadata.json", "json").json()
    jobs = [(f"cap-{v}.json", lambda v=v: case_law("us", v))
            for v in sorted({x["volume_folder"] for x in volumes})]
    jobs += [(f"sct-{v}.json", lambda v=v: case_law("s-ct", str(v)))
             for v in SCT_VOLUMES]
    jobs += [(f"gov-{v}.xml",
              lambda v=v: get(GOVINFO.format(vol=v), "xml").text)
             for v in GOVINFO_VOLUMES]
    jobs += [(f"court-{t}.json", lambda t=t: court_term(t))
             for t in range(FIRST_COURT_TERM,
                            scotus_recent.current_term() + 1)]
    jobs += [(f"orders-{t}.json", lambda t=t: orders_term(t))
             for t in range(FIRST_ORDERS_TERM,
                            scotus_recent.current_term() + 1)]
    jobs.append(("datesofdecisions.pdf", lambda: get(DATES, "pdf").content))
    with ThreadPoolExecutor(5) as pool:
        errors = [e for e in pool.map(lambda job: save(*job), jobs) if e]
    print(f"{len(jobs)} files, {len(errors)} failed")
    for error in errors:
        print(" ", error)
    return bool(errors)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

#: What tells a party printed at length from its name: an office or a
#: description after a comma that is not part of a firm's, "et al." left in
#: the middle, a given name or a claimant of an early report.
_AT_LENGTH_RE = re.compile(
    r"\bet\.? al\b|;| of$| of the \w+\.$|\b(?:Plaintiffs?|Defendants?|Appell(?:ant|ee)s?|"
    r"Petitioners?|Respondents?|Claimants?|Libellants?|Lessee|Error|deceased|"
    r"whose|his|her|their|himself|as|by|under|constituting|otherwise|same|"
    r"alias|mother|father|friend|guardian|person|(?:to|for) the use)\b"
    r"|, [^,]*\b(?:Adm'r|Sec'y|Att'y|Dir|Tr|Ex'r|Warden|Collector)\b"
    r"|, (?!(?:Inc|Ltd|LLC|LLP|L\.L\.C|L\.P|L\.L\.P|P\.A|P\.C|S\.A|N\.A|Co|"
    r"PLC|U\.S\.A)\b)[^,&]*$", re.IGNORECASE)


#: Parties that are themselves whatever is said of them after.
GOVERNMENTS = bluebook_names._GEO_PARTIES - {"washington", "houston"}
#: The front of a surname, which either source may have dropped: "[Von]
#: Raab", "[Le] Breton", "[North] Dakota".
_NAME_STARTS_RE = re.compile(
    r"^(?:(?:United|North|South|East|West|New|N\.|S\.|E\.|W\.|Le|La|Los|Las|De|Du|"
    r"Del|Van|Von|Der|Den|San|Santa|Saint|St\.|El) ?)+$", re.IGNORECASE)
#: Partners a firm's name ends with, as another party's does not.
_FIRM_ENDS_RE = re.compile(r"(?:\b(?:Sons?|Bros|Co|Corp|Inc|Ltd|R\.R|Ry|Ass'n)\b"
                           r"\.?)$")


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _cased(full: str, short: str) -> str:
    """*full* with the capitals of *short*: a caption printed in capitals
    does not show those of DeShaney, La Follette or CATV."""
    if short.isupper():
        return full
    known = {w.lower(): w for w in short.split()}
    return " ".join(known.get(w.lower(), w) for w in full.split())


def _party(short: str, full: str) -> str:
    """The party as the caption has it, *full*, unless that is more than its
    name; then *short*."""
    full = re.sub(r"\s*\([^)]*\)?$", "", full)
    if not short or not full:
        return full or short
    if _letters(short) == _letters(full):
        return full if short.isupper() and len(short) > 5 else short
    if short.startswith(full + " ex rel."):
        return full     # an office read as a relator: Connick v. Myers
    if short.lower() in GOVERNMENTS:
        return short    # and not its officers and agencies too
    if short.endswith(" " + full):
        return short if _NAME_STARTS_RE.match(short[:-len(full)]) else full
    if (full.lower().endswith(" " + short.lower()) and " " not in short
            and not short.isupper()):
        # "Gwenden Shaffer" by the surname, but "Le Breton" whole.
        return (_cased(full, short)
                if _NAME_STARTS_RE.match(full[:-len(short)]) else short)
    first, _and, second = full.partition(" & ")
    if (second and " " not in short and first.endswith(" " + short)
            and not re.match(r"(?:Sons?|Bros|Co)\b", second)):
        return short    # "Mike Wallace & James Abner Endress", not "Eli
                        # Lilly & Co."
    companion = (full.startswith(short + " & ") and "." not in short
                 and len(short.split()) < 3 and not _FIRM_ENDS_RE.search(full))
    at_length = (companion or _AT_LENGTH_RE.search(full)
                 or len(full.split()) > len(short.split()) + 9)
    return short if at_length else _cased(full, short)


#: Names no source has right, by volume and page: the misprints of the
#: Court's "Dates of Decisions" ("Perris v. Higley", "Unites States") and of
#: the lists of the later volumes ("Kansas v. Kansas"), each read against the
#: case's caption or its opinion; names those cut short; and the few captions
#: whose first party no rule finds.
CORRECTIONS = {
    (3, 321): "Wiscart v. Dauchy",
    (4, 7): "Turner v. Bank of N. Am.",
    (5, 309): "Hamilton v. Russell",
    (7, 97): "Lambert's Lessee v. Paine",
    (7, 298): "Douglass & Mandeville v. McAllister",
    (8, 29): "Rhinelander v. Ins. Co. of Pa.",
    (8, 60): "O'Neale v. Long",
    (8, 398): "Spires v. Willison",
    (9, 321): "Welsh v. Mandeville",
    (10, 183): "McKnight v. Craig's Adm'r",
    (11, 415): "Biays v. Chesapeake Ins. Co.",
    (13, 122): "Drummond's Adm'rs v. Magruder & Co.'s Trs.",
    (13, 191): "Thirty Hogsheads of Sugar v. Boyle",
    (13, 359): "Brig Alerta v. Moran",
    (13, 372): "Gettings v. Burch's Adm'x",
    (15, 66): "Coolidge v. Payson",
    (17, 1): "Trs. of Phila. Baptist Ass'n v. Hart's Ex'rs",
    (17, 225): "Eliason v. Henshaw",
    (18, 374): "Handly's Lessee v. Anthony",
    (21, 174): "Hunt v. Rousmanier's Adm'rs",
    (21, 543): "Johnson v. McIntosh",
    (22, 354): "McCreery's Lessee v. Somerville",
    (25, 40): "Clark v. Corp. of Wash.",
    (26, 151): "Buck v. Chesapeake Ins. Co.",
    (26, 386): "Conard v. Atl. Ins. Co. of N.Y.",
    (26, 578): "Bank of Columbia ex rel. Bank of the U.S. v. Lawrence",
    (27, 370): "Dandridge v. Washington's Ex'rs",
    (30, 248): "Lessee of Fisher v. Cockerell",
    (31, 41): "Davis v. Packard",
    (32, 625): "Heirs of Dubourg de St. Colombe v. United States",
    (33, 259): "Chesapeake & Ohio Canal Co. v. Union Bank of Georgetown",
    (34, 107): "Bradley v. Wash., Alexandria & Georgetown Steam Packet Co.",
    (34, 405): "Piatt v. Vattier",
    (35, 1): "Dubois v. Hepburn",
    (38, 88): "United States v. Heirs of de la Maza Arredondo",
    (38, 133): "United States v. Heirs of Arredondo",
    (39, 49): "Mitchell v. Lenox",
    (39, 524): "United States v. Stone",
    (40, 40): "Houseman v. Cargo of the Schooner North Carolina",
    (40, 518):
        "United States v. Libellants & Claimants of the Schooner Amistad",
    (44, 534): "Maryland ex rel. Washington County v. Balt. & Ohio R.R. Co.",
    (44, 693): "McDonogh v. Millaudon",
    (45, 127): "Brandon v. Loftus",
    (49, 451): "Le Roy v. Beard",
    (49, 565): "Williamson v. Irish Presbyterian Congregation",
    (51, 419): "Wash., Alexandria & Georgetown Steam Packet Co. v. Sickles",
    (53, 1): "Miners' Bank of Dubuque v. Iowa ex rel. Dist. Prosecuting Att'y",
    (53, 299): "Cooley v. Bd. of Wardens",
    (54, 71): "Richmond, Fredericksburg & Potomac R.R. Co. v. Louisa R.R. Co.",
    (54, 307): "Phila., Wilmington & Balt. R.R. Co. v. Howard",
    (56, 426): "Den ex dem. Russell v. Ass'n of the Jersey Co.",
    (58, 30): "York & Md. Line R.R. Co. v. Winans",
    (58, 591): "Ayres v. Carver",
    (59, 19): "Kissell v. Bd. of President & Dirs. of St. Louis Pub. Schs.",
    (59, 223): "Steamboat New York v. Rea",
    (59, 246): "York & Cumberland R.R. Co. v. Myers",
    (59, 570): "Steamer Oregon v. Rocca",
    (59, 581): "Crockett v. Steamboat Isaac Newton",
    (59, 584): "Culbertson v. Steamer Southern Belle",
    (59, 591): "Conner v. Elliott",
    (60, 182): "Steamer Virginia v. West",
    (61, 29): "Doswell v. De la Lanza",
    (61, 128): "Mattingly v. Boyd",
    (61, 506): "Selden v. Myers",
    (62, 1): "Steamer Louisiana v. Fisher",
    (62, 539): "Bd. of Comm'rs of Knox Cnty. v. Aspinwall",
    (62, 546): "Bd. of Comm'rs of Knox Cnty. v. Wallace",
    (63, 217): "Chaffee v. Bos. Belting Co.",
    (63, 364): "Aspinwall v. Bd. of Comm'rs of Daviess Cnty.",
    (63, 461):
        "N.Y. & Balt. Transp. Co. v. Phila. & Savannah Steam Navigation Co.",
    (64, 209):
        "Phila., Wilmington & Balt. R.R. Co. "
        "v. Phila. & Havre de Grace Steam Towboat Co.",
    (64, 381): "Zabriskie v. Cleveland, Columbus & Cincinnati R.R. Co.",
    (64, 401): "Orient Mut. Ins. Co. v. Wright ex rel. Maxwell, Wright & Co.",
    (64, 412): "Sun Mut. Ins. Co. v. Wright ex rel. Maxwell, Wright & Co.",
    (65, 300): "Rector of Christ Church of Phila. v. County of Philadelphia",
    (65, 303): "Wiggins v. Gray",
    (65, 333): "Wash., Alexandria & Georgetown Steam-Packet Co. v. Sickles",
    (65, 376): "Bd. of Comm'rs of Knox Cnty. v. Aspinwall",
    (66, 150): "Gregg v. Tesson",
    (67, 545): "Parker v. Winnipiseogee Lake Cotton & Woollen Co.",
    (67, 620): "New York ex rel. Bank of Com. v. Comm'rs of Taxes",
    (75, 533): "Veazie Bank v. Fenno",
    (79, 687): "Trebilcock v. Wilson",
    (81, 9): "Bank of W. Tenn. v. Citizens' Bank of La.",
    (81, 452): "Nicolson Pavement Co. v. Jenkins",
    (83, 1): "Dair v. United States",
    (83, 130): "Bradwell v. Illinois",
    (84, 460): "Philp v. Nock",
    (87, 375): "Ferris v. Higley",
    (91, 127): "Balt. & Potomac R.R. Co. v. Trs. of Sixth Presbyterian Church",
    (91, 206): "Mitchell v. Bd. of Comm'rs of Leavenworth Cnty.",
    (91, 690): "Warfield v. Chaffe",
    (93, 108): "Bd. of Comm'rs of Tippecanoe Cnty. v. Lucas",
    (93, 595): "W. Wis. Ry. Co. v. Bd. of Supervisors of Trempealeau Cnty.",
    (93, 619): "Bd. of Supervisors of Wood Cnty. v. Lackawana Iron & Coal Co.",
    (94, 86): "One Hundred & Ninety-Nine Barrels of Whiskey v. United States",
    (94, 253): "Selma & Meridian R.R. Co. v. La. Nat'l Bank",
    (95, 161): "Cont'l Improvement Co. v. Stead",
    (96, 153): "Kohlsaat v. Murphy",
    (98, 541): "R.R. Co. v. Comm'rs",
    (99, 378): "Van Norden v. Morton",
    (100, 138): "Brownsville v. Cavazos",
    (101, 341): "Langford v. United States",
    (102, 300): "Sims v. Everhardt",
    (102, 318): "Lanahan v. Sears",
    (102, 672): "Hartman v. Greenhow",
    (103, 516): "Water-Works Co. v. Barret",
    (103, 679): "Thacher's Distilled Spirits",
    (103, 714): "Penniman's Case",
    (103, 730): "The Adriatic",
    (105, 60): "Taylor v. Ypsilanti",
    (109, 110): "The Tornado",
    (109, 401): "Gilfillan v. Union Canal Co. of Pa.",
    (110, 321): "East St. Louis v. United States ex rel. Zebley",
    (112, 150): "Fort Scott v. Hickman",
    (112, 490): "Maryland ex rel. Markley v. Baldwin",
    (115, 321): "Cincinnati, New Orleans & Tex. Pac. R.R. v. Kentucky",
    (117, 288): "E. Band of Cherokee Indians v. United States",
    (117, 648): "Given v. Wright",
    (118, 507): "The Scotland",
    (118, 630): "Pa. R.R. Co. v. St. Louis, Alton & Terre Haute R.R. Co.",
    (118, 682): "Kan. City, Lawrence & S. Kan. R.R. Co. v. Att'y Gen.",
    (130, 581): "Chae Chan Ping v. United States",
    (137, 1): "The Max Morris v. Curry",
    (141, 332): "Magowan v. N.Y. Belting & Packing Co.",
    (148, 50): "Com. Bank of Pa. v. Armstrong",
    (153, 130): "The Britannia",
    (153, 380): "Marchant v. Pa. R.R. Co.",
    (154, 596): "United States v. Six Lots",
    (154, 657): "The Louisville v. Halliday",
    (168, 198): "Pueblo of Zia v. United States",
    (176, 459): "United States v. Mrs. Gue Lim",
    (180, 49): "Queen of the Pacific",
    (186, 1): "The Styria v. Morgan",
    (186, 168): "Lee Lung v. Patterson",
    (187, 553): "Lone Wolf v. Hitchcock",
    (188, 691): "Hyatt v. New York ex rel. Corkran",
    (190, 169): "Patterson v. Bark Eudora",
    (193, 146): "Giles v. Teasley",
    (194, 315): "J. Ribas y Hijo v. United States",
    (199, 233): "Att'y Gen. of Mich. ex rel. Kies v. Lowrey",
    (203, 151):
        "Nat'l Council of the Junior Ord. of United Am. Mechanics "
        "v. State Council of Va.",
    (203, 476): "United States ex rel. Lowry v. Allen",
    (204, 116): "Cleveland Elec. Ry. Co. v. Cleveland",
    (204, 349): "U.S. Fid. & Guar. Co. v. United States ex rel. Kenyon",
    (207, 61): "Ex parte First Nat'l Bank of Chi.",
    (207, 201): "Vail v. Territory of Arizona",
    (216, 167): "Alvarez y Sanchez v. United States",
    (216, 295): "Fraenkl v. Cerecedo Hermanos",
    (216, 531): "ICC v. Del., Lackawanna & W. R.R. Co.",
    (216, 538): "ICC v. N. Pac. Ry. Co.",
    (220, 224): "Perez y Fernandez v. Fernandez y Perez",
    (220, 481):
        "Sac & Fox Indians of the Miss. in Iowa "
        "v. Sac & Fox Indians of the Miss. in Okla.",
    (228, 335): "Sy Joc Lieng v. Sy Quia",
    (228, 634): "Merchs. Nat'l Bank of N.Y. v. Sexton",
    (229, 391): "Nat'l Safe Deposit, Sav. & Tr. Co. of D.C. v. Hibbs",
    (229, 586): "Lem Woon v. Oregon",
    (231, 237): "U.S. Fid. & Guar. Co. v. United States ex rel. Bartlett",
    (232, 371): "Calaf y Fugurul v. Calaf y Rivera",
    (233, 601):
        "Denver & Rio Grande R.R. Co. v. Ariz. & Colo. R.R. Co. of N.M.",
    (237, 662): "Hartford Life Ins. Co. v. Ibs",
    (238, 264): "McDonald v. Pless",
    (240, 564): "Detroit & Mackinac Ry. Co. v. Mich. R.R. Comm'n",
    (242, 468): "Berry v. Davis",
    (243, 291): "Lie v. S.F. & Portland S.S. Co.",
    (248, 9): "Watts, Watts & Co. v. Unione Austriaca di Navigazione",
    (248, 531): "Red Jacket, Jr., Coal Co. v. United Thacker Coal Co.",
    (254, 357): "Galveston, Harrisburg & San Antonio Ry. Co. v. Woodbury",
    (256, 11): "United States v. L.P. & J.A. Smith",
    (256, 70): "Oklahoma v. Texas",
    (258, 92): "Reed v. Dir. Gen. of R.Rs.",
    (260, 35): "Chi. & Nw. Ry. Co. v. Nye Schneider Fowler Co.",
    (263, 119):
        "St. Johns N.F. Shipping Corp. "
        "v. S.A. Companhia Geral Commercial do Rio de Janeiro",
    (264, 440): "Oliver Am. Trading Co. v. Gov't of the U.S. of Mexico",
    (264, 443): "Chung Fook v. White",
    (265, 438):
        "United States "
        "v. Ninety-Five Barrels, More or Less, Alleged Apple Cider Vinegar",
    (266, 144): "B. Fernandez & Bros. v. Ayllon y Ojeda",
    (268, 178): "Yee Hem v. United States",
    (269, 148):
        "Kan. City Structural Steel Co. v. Arkansas ex rel. Ashley County",
    (274, 466): "United States v. Freights, etc., of S.S. Mount Shasta",
    (274, 657): "Weedin v. Chin Bow",
    (274, 713): "Oklahoma v. Texas",
    (274, 714): "Oklahoma v. Texas",
    (275, 274): "Bothwell v. Buckbee, Mears Co.",
    (275, 372): "Barber Asphalt Paving Co. v. Standard Asphalt & Rubber Co.",
    (279, 553): "United States v. Cal. Coop. Canneries",
    (280, 534): "Nashville, Chattanooga & St. Louis Ry. Co. v. Morgan",
    (286, 272): "Balt. & Ohio R.R. Co. v. Berry",
    (287, 206): "Sgro v. United States",
    (288, 239): "N.Y. Cent. R.R. Co. v. The Talisman",
    (290, 534): "Burroughs v. United States",
    (307, 219): "United States v. One 1936 Model Ford V-8 De Luxe Coach",
    (309, 30): "Bell Tel. Co. of Pa. v. Pa. Pub. Util. Comm'n",
    (309, 157): "Ill. Cent. R.R. Co. v. Minnesota",
    (309, 543): "Puerto Rico v. Rubert Hermanos, Inc.",
    (310, 268): "Dampskibsselskabet Dannebrog v. Signal Oil & Gas Co. of Cal.",
    (317, 1): "Ex parte Quirin",
    (320, 249): "Consumers Imp. Co. v. Kabushiki Kaisha Kawasaki Zosenjo",
    (321, 730): "United States v. Blair",
    (329, 223): "FCC v. WOKO, Inc.",
    (330, 724): "United States v. Lem Hoy",
    (332, 480): "Clark v. Uebersee Finanz-Korporation, A.G.",
    (337, 498): "FPC v. Panhandle E. Pipe Line Co.",
    (337, 530): "Ragan v. Merchs. Transfer & Warehouse Co.",
    (339, 454): "Int'l Union of United Auto. Workers v. O'Brien",
    (348, 3): "Chandler v. Fretag",
    (352, 232): "Delli Paoli v. United States",
    (370, 607): "Cent. R.R. Co. of Pa. v. Pennsylvania",
    (382, 283): "Albanese v. N.V. Nederl. Amerik Stoomv. Maats.",
    (389, 926): "Alitalia-Linee Aeree Italiane, S.p.A. v. Lisi",
    (390, 455): "Alitalia-Linee Aeree Italiane, S.p.A. v. Lisi",
    (393, 74):
        "Int'l Terminal Operating Co. v. N.V. Nederl. Amerik Stoomv. Maats.",
    (394, 784): "United States v. An Article of Drug . . . Bacto-Unidisk",
    (404, 809): "Inmates of Attica Corr. Facility v. Rockefeller",
    (413, 345): "NAACP v. New York",
    (430, 308): "Okla. Publ'g Co. v. Dist. Ct. in & for Okla. Cnty.",
    (433, 25): "Miree v. DeKalb County",
    (447, 74): "PruneYard Shopping Ctr. v. Robins",
    (463, 1226): "Bos. Firefighters Union, Loc. 718 v. Bos. Chapter, NAACP",
    (470, 856): "Ball v. United States",
    (474, 909): "Pac. Emps. Ins. Co. v. M/V Capt. W.D. Cargill",
    (490, 93): "California v. ARC Am. Corp.",
    (490, 495): "Lauro Lines s.r.l. v. Chasser",
    (492, 408):
        "Brendale v. Confederated Tribes & Bands of the Yakima Indian Nation",
    (494, 56): "Reves v. Ernst & Young",
    (497, 199): "Kansas v. UtiliCorp United Inc.",
    (501, 797): "Ylst v. Nunnemaker",
    (504, 768): "Allied-Signal, Inc. v. Dir., Div. of Tax'n",
    (507, 170): "Reves v. Ernst & Young",
    (508, 1): "United States v. Idaho ex rel. Dir., Idaho Dep't of Water Res.",
    (537, 270): "United States v. Jimenez Recio",
    (542, 74): "United States v. Dominguez Benitez",
    (546, 356): "Cent. Va. Cmty. Coll. v. Katz",
    (547, 388): "eBay Inc. v. MercExchange, L.L.C.",
    (548, 81): "Woodford v. Ngo",
    (549, 84): "BP Am. Prod. Co. v. Burton",
    (552, 117): "Arave v. Hoffman",
    (552, 196): "N.Y. State Bd. of Elections v. Lopez Torres",
    (553, 550): "Regalado Cuellar v. United States",
    (560, 538): "Krupski v. Costa Crociere S.p.A.",
    (563, 754): "Glob.-Tech Appliances, Inc. v. SEB S.A.",
    (564, 721): "Ariz. Free Enter. Club's Freedom Club PAC v. Bennett",
    (568, 57): "Ryan v. Valencia Gonzales",
    (569, 88): "US Airways, Inc. v. McCutchen",
    (569, 184): "Moncrieffe v. Holder",
    (569, 251): "Dan's City Used Cars, Inc. v. Pelkey",
    (569, 267): "Bullock v. BankChampaign, N.A.",
    (569, 290): "City of Arlington v. FCC",
    (569, 383): "McQuiggin v. Perkins",
    (571, 49):
        "Atl. Marine Constr. Co. v. U.S. Dist. Ct. for the W. Dist. of Tex.",
    (571, 83): "UNITE HERE Loc. 355 v. Mulhall",
    (571, 161): "Mississippi ex rel. Hood v. AU Optronics Corp.",
    (572, 1): "Lozano v. Montoya Alvarez",
    (572, 489): "EPA v. EME Homer City Generation, L.P.",
    (572, 545): "Octane Fitness, LLC v. ICON Health & Fitness, Inc.",
    (573, 41): "Scialabba v. Cuellar de Osorio",
    (573, 102): "POM Wonderful LLC v. Coca-Cola Co.",
    (573, 149): "Susan B. Anthony List v. Driehaus",
    (573, 409): "Fifth Third Bancorp v. Dudenhoeffer",
    (573, 513): "NLRB v. Noel Canning",
    (574, 54): "Heien v. North Carolina",
    (574, 383): "Dep't of Homeland Sec. v. MacLean",
    (575, 254): "Ala. Legis. Black Caucus v. Alabama",
    (575, 306): "Grady v. North Carolina",
    (575, 373): "ONEOK, Inc. v. Learjet, Inc.",
    (575, 523): "Tibble v. Edison Int'l",
    (575, 665): "Wellness Int'l Network, Ltd. v. Sharif",
    (576, 1): "Zivotofsky ex rel. Zivotofsky v. Kerry",
    (576, 121): "Baker Botts L.L.P. v. ASARCO LLC",
    (576, 143): "Reyes Mata v. Lynch",
    (576, 200): "Walker v. Tex. Div., Sons of Confederate Veterans, Inc.",
    (576, 409): "City of Los Angeles v. Patel",
    (576, 446): "Kimble v. Marvel Ent., LLC",
    (577, 27): "OBB Personenverkehr AG v. Sachs",
    (577, 47): "DIRECTV, Inc. v. Imburgia",
    (577, 108): "Kansas v. Carr",
    (578, 452): "Luna Torres v. Lynch",
    (579, 115): "Puerto Rico v. Franklin Cal. Tax-Free Tr.",
    (579, 211): "Encino Motorcars, LLC v. Navarro",
    (579, 365): "Fisher v. Univ. of Tex. at Austin",
    (580, 26): "State Farm Fire & Cas. Co. v. United States ex rel. Rigsby",
    (580, 328):
        "SCA Hygiene Prods. Aktiebolag v. First Quality Baby Prods., LLC",
    (581, 87): "Coventry Health Care of Mo., Inc. v. Nevils",
    (581, 170):
        "Bolivarian Republic of Venezuela "
        "v. Helmerich & Payne Int'l Drilling Co.",
    (581, 246): "Kindred Nursing Ctrs. Ltd. P'ship v. Clark",
    (581, 258): "TC Heartland LLC v. Kraft Foods Grp. Brands LLC",
    (581, 420): "County of Los Angeles v. Mendez",
    (582, 255): "Bristol-Myers Squibb Co. v. Superior Ct. of Cal.",
    (582, 497): "Cal. Pub. Emps.' Ret. Sys. v. ANZ Sec., Inc.",
    (583, 366): "Merit Mgmt. Grp., LP v. FTI Consulting, Inc.",
    (584, 554): "Upper Skagit Indian Tribe v. Lundgren",
    (585, 87): "Lozman v. City of Riviera Beach",
    (585, 878): "Janus v. Am. Fed'n of State, Cnty., & Mun. Emps., Council 31",
    (586, 38): "City of Escondido v. Emmons",
    (586, 296): "Fourth Est. Pub. Benefit Corp. v. Wall-Street.com, LLC",
    (586, 310): "BNSF Ry. Co. v. Loos",
    (588, 1): "PDR Network, LLC v. Carlton & Harris Chiropractic, Inc.",
    (589, 327): "Comcast Corp. v. Nat'l Ass'n of Afr. Am.-Owned Media",
    (590, 255): "Georgia v. Public.Resource.Org, Inc.",
    (591, 1): "Dep't of Homeland Sec. v. Regents of the Univ. of Cal.",
    (591, 430): "Agency for Int'l Dev. v. All. for Open Soc'y Int'l, Inc.",
    (591, 549): "U.S. Pat. & Trademark Off. v. Booking.com B.V.",
    (592, 154): "City of Chicago v. Fulton",
    (592, 188): "Salinas v. U.S. R.R. Ret. Bd.",
    (592, 351): "Ford Motor Co. v. Mont. Eighth Judicial Dist. Ct.",
    (593, 330): "City of San Antonio v. Hotels.com, L.P.",
    (593, 522): "Fulton v. City of Philadelphia",
    (594, 338): "Yellen v. Confederated Tribes of the Chehalis Rsrv.",
    (594, 464): "Lombardo v. City of St. Louis",
    (596, 199): "Boechler, P.C. v. Comm'r",
    (596, 212): "Cummings v. Premier Rehab Keller, P.L.L.C.",
    (596, 243): "Shurtleff v. City of Boston",
    (596, 289): "FEC v. Ted Cruz for Senate",
    (596, 543): "Garland v. Aleman Gonzalez",
    (596, 619): "ZF Auto. US, Inc. v. Luxshare, Ltd.",
    (598, 339):
        "Fin. Oversight & Mgmt. Bd. for P.R. "
        "v. Centro de Periodismo Investigativo, Inc.",
    (598, 508): "Andy Warhol Found. for the Visual Arts, Inc. v. Goldsmith",
    (598, 739): "United States ex rel. Schutte v. SuperValu Inc.",
    (598, 771):
        "Glacier Nw., Inc. v. Int'l Bhd. of Teamsters Loc. Union No. 174",
    (600, 122): "Mallory v. Norfolk S. Ry. Co.",
    (601, 267): "Sheetz v. County of El Dorado",
    (602, 143): "Coinbase, Inc. v. Suski",
    (602, 487): "Off. of the U.S. Tr. v. John Q. Hammons Fall 2006, LLC",
    (602, 899): "Dep't of State v. Muñoz",
    (603, 799): "Corner Post, Inc. v. Bd. of Governors of the Fed. Rsrv. Sys.",
    (604, 20): "NVIDIA Corp. v. E. Ohman J:or Fonder AB",
    (604, 22): "Royal Canin U.S.A., Inc. v. Wullschleger",
    (604, 115): "Republic of Hungary v. Simon",
    (604, 458): "Bondi v. VanDerStok",
    (604, 542): "FDA v. Wages & White Lion Invs., L.L.C.",
    (605, 165): "Okla. Statewide Charter Sch. Bd. v. Drummond",
    (607, 71): "Bost v. Ill. State Bd. of Elections",
    (607, 438): "GEO Grp., Inc. v. Menocal",
    (608, 339): "Margolin v. Nat'l Ass'n of Immigr. Judges",
    (608, 531): "FCC v. AT&T, Inc.",
    (609, 371): "Monsanto Co. v. Durnell",
}


#: A firm's or a place's abbreviation without its period, which only the end
#: of a party's name loses: "Farmers & Mechs. Bank of Del", "Terr. of N. Mex".
_UNCLOSED_RE = re.compile(
    r"\b(Co|Cos|Corp|Inc|Bros|(?:of|of the) (?:"
    + "|".join(sorted((re.escape(a[:-1]) for a in
                       bluebook_names._T10_WORDS.values()
                       if a.endswith(".")), key=len, reverse=True))
    + r"))(?=$| v\. )")


def _closed(name: str) -> str:
    """*name* with the period its last abbreviation lost."""
    return _UNCLOSED_RE.sub(r"\1.", name)


#: "City of", as the Court's short titles leave it out of a party's name:
#: "Gelpcke v. Dubuque".
_UNIT_RE = re.compile(
    r"(?:City|Town|Township|Village|Borough|County) of (?P<place>.+)")


def _units_restored(name: str, full: str) -> str:
    """*name* with the "City of" that begins a party in *full*, the caption's
    own reading: the Bluebook omits it only inside a name (rule 10.2.1(f))."""
    ours, theirs = name.split(" v. "), full.split(" v. ")
    if len(ours) != 2 or len(theirs) != 2:
        return name
    for i, party in enumerate(theirs):
        unit = _UNIT_RE.fullmatch(party)
        if unit and _letters(unit["place"]) == _letters(
                bluebook_names._place_in_full(ours[i])):
            ours[i] = party
    return " v. ".join(ours)


# What the Court's list of the early cases cuts short in its own way, by the
# Bluebook's abbreviation for it.
_THE_LISTS_OWN = {"Soc.": "Soc'y", "Nav.": "Navigation", "Tele.": "Tel.",
                  "Teleg.": "Tel.", "Co": "Co.", "N.Y": "N.Y.",
                  "NY": "N.Y.", "Cent": "Cent."}


def _words_restored(name: str, full: str) -> str:
    """*name*, from the Court's list of the early cases, with the words that
    list cuts short its own way as *full*, the caption by our rules, has them:
    "Chi., M. & St. P. R.R. Co." for the Chicago, Milwaukee & St. Paul Railway.
    (It has "R. Co." for a railway and a railroad alike.)  It leaves out
    accents too, and a plural or two."""
    ours, theirs = name.split(" v. "), full.split(" v. ")
    for i, side in enumerate(ours):
        words = [_THE_LISTS_OWN.get(w, w) for w in side.split()]
        caption = (theirs[i].split() if len(theirs) == len(ours) else [])
        if len(caption) == len(words):
            words = [_word_restored(w, c) for w, c in zip(words, caption)]
        ours[i] = " ".join(words)
    return " v. ".join(ours)


def _word_restored(word: str, printed: str) -> str:
    """*word* of the Court's list as the caption has it, *printed*, where the
    two are one word (see _words_restored)."""
    bare = printed.rstrip(",") + ("," if word.endswith(",") else "")
    initial = re.fullmatch(r"([A-Z])\.?,?", word)
    if (initial and len(bare.rstrip(",.")) > 1 and bare[0] == initial.group(1)
            and "." not in bare[:-1]
            or (word, bare) in {("R.R.", "Ry."), ("West.", "W."),
                                ("Co.", "Cnty."), ("Com.", "Common"),
                                ("Adm'r", "Adm'rs"), ("Ex'r", "Ex'rs"),
                                ("Comm'r", "Comm'rs")}
            or not bare.isascii() and word == "".join(
                c for c in unicodedata.normalize("NFKD", bare)
                if not unicodedata.combining(c))
            or (word, bare) in {("Aetna", "Ætna"), ("Phx.", "Phœnix")}):
        return bare
    return word


def bluebook_name(short: str, caption: str, *cites: str,
                  court_state: str = "", spelled: bool = False) -> str:
    """The case's name as the Bluebook cites it: its *caption*, by the rules
    the app cites every case by.  static.case.law's *short* name, which leaves
    out too much ("Coppage v. State", "Weedin v. Bow"), stands in for a party
    the caption gives at length.  *court_state* is the state whose court
    decided it: "State v. Smith" there is "New Jersey v. Smith" elsewhere.
    A caption that is *spelled* shows capitals only where the name has them
    ("SAS Institute Inc. v. Iancu"), as the Court's own table does and the
    capitals of a printed caption do not."""
    group = bluebook_names.group_case_name(*cites)
    if group:
        return group

    def abbreviated(text: str, printed: bool = False) -> str:
        # "(No. 1)", "(City of Jeannette)", "(UAW-CIO)"
        text = re.sub(r"\s*\([^)]*\)(?=\s*(?:$|,|vs?\.|et al))", "", text)
        text = _closed(text.replace("’", "'").replace(", ltd.", ", Ltd.")
                       .replace("et. al.", "et al."))
        # A second vessel's case: "THE PAQUETE HABANA. THE LOLA."
        if not re.search(r"\sv\.?\s", text):
            text = re.sub(r"^(The .*?\w{3,})\.\s.+$", r"\1", text,
                          flags=re.IGNORECASE)
        if (printed and not spelled) or text.isupper():
            text = bluebook_names.normal_case_caption(text)
        return bluebook_names.abbreviate_case_name(
            text, court_state=court_state)

    name, full = abbreviated(short), abbreviated(caption or short, True)
    ours, theirs = name.split(" v. "), full.split(" v. ")
    if len(ours) == len(theirs) == 2:
        name = " v. ".join(_party(a, b) for a, b in zip(ours, theirs))
    elif len(ours) == 1 and (len(theirs) == 2 or not name
                             or not _AT_LENGTH_RE.search(full)):
        name = full     # "Savage, Petitioner" is In re Savage, not Savage
    name = _closed(name)
    return (name_corrections.listed_by_hand(*cites)
            or bluebook_names.settled_case_name(name, *cites) or name)


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

_CITE_RE = re.compile(r"^(\d+) ([A-Z][\w. ]*?) (\d+)$")
_KEPT_REPORTERS = {"S. Ct.", "L. Ed.", "L. Ed. 2d"}


def _parallels(cites: "list[str]", vol: int) -> "list[str]":
    """The Supreme Court Reporter and Lawyers' Edition citations of a case in
    volume *vol*.  (The early reporters' own, "1 Cranch 137", follow from the
    volume: see scotus_index.)  The Lawyers' Edition began its second series
    with 352 U.S., which static.case.law's list does not always keep to."""
    kept = []
    for cite in cites:
        m = _CITE_RE.match(cite)
        if not m or m.group(2) not in _KEPT_REPORTERS:
            continue
        reporter = m.group(2)
        if reporter.startswith("L. Ed."):
            reporter = "L. Ed. 2d" if vol >= 352 else "L. Ed."
        cite = f"{m.group(1)} {reporter} {m.group(3)}"
        if cite not in kept:
            kept.append(cite)
    return kept


_DATE_LINE_RE = re.compile(r"^(\d+)n?\s+(\S.*?)\s*\.{2,}")
_DATE_RE = re.compile(
    r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s*"
    r"(\d{1,2}),\s*(1[78]\d\d)\s*$")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug", "Sept",
           "Oct", "Nov", "Dec")


def _short_title(title: str) -> str:
    """A title of the Court's list, in full: the row of dots after it took
    the period of a last "Co.", it cuts "Railroad" to "R.", and it can have
    run into the days the case was argued."""
    title = re.sub(r"\s*\[.*$", "", title)
    title = re.sub(r"[.\s]*\b(?:Jan|Feb|Mar|Apr|May|June|July|Aug|Sept|Oct|Nov|"
                   r"Dec)\. \d.*$", "", title)
    title = re.sub(r"\.(?=(?:of|[A-Z][a-z]+)\b)", ". ", title)
    title = re.sub(r"(?<=[a-z]\.)(?=[A-Z]\.)", " ", title)     # "Va.S.S. Co."
    title = re.sub(r"\s*&(?!c\b)\s*", " & ", title)          # "F.& P. R.R."
    title = re.sub(r"\bProp\. of\b", "Proprietors of", title)
    title = re.sub(r"\bR\. (?=Co\b)", "Railroad ", title)
    return _closed(re.sub(r"\b(Ins|Bank of U\.S)$", r"\1.", title))


def decided_dates(path: Path) -> "dict[int, list[tuple[int, str, str]]]":
    """The Court's list of decisions: volume -> (page, short title, date)."""
    import pypdfium2

    listed: dict = defaultdict(list)
    pdf = pypdfium2.PdfDocument(str(path))
    vol = 0
    for i in range(len(pdf)):
        for line in pdf[i].get_textpage().get_text_bounded().splitlines():
            line = line.strip()
            head = re.match(r"(\d+)\s+U\.\s?S\.\s+Reports", line)
            if head:
                vol = int(head.group(1))
                continue
            entry, date = _DATE_LINE_RE.match(line), _DATE_RE.search(line)
            if vol and entry and date:
                month = _MONTHS.index(date.group(1)) + 1
                listed[vol].append((
                    int(entry.group(1)),
                    _short_title(entry.group(2)),
                    f"{date.group(3)}-{month:02}-{int(date.group(2)):02}"))
    return listed


def settle_early_cases(records: "list[dict]", listed: dict) -> None:
    """Date and name the cases of volumes 2–107 as the Court's list does."""
    for r in records:
        near = [e for e in listed.get(r["vol"], ())
                if abs(e[0] - r["page"]) <= 2]
        if not near:
            continue
        want = _name_words(r["caption"])
        page, title, date = max(near, key=lambda e: (
            len(want & _name_words(e[1])), -abs(e[0] - r["page"])))
        alike = bool(want & _name_words(title))
        # A group's name need share no word with its first case's caption:
        # the Slaughter-House Cases are Butchers' Benevolent Ass'n v. ….
        if alike or (page == r["page"] and "Case" in title):
            r["date"] = date
            cite = f"{r['vol']} U.S. {r['page']}"
            full = bluebook_name("", r["caption"], cite)
            r["name"] = _words_restored(_units_restored(
                bluebook_name(title, title, cite), full), full)


def _docket(text: str) -> str:
    """ "Nos. 13–1041; 13–1052." → "13-1041, 13-1052"."""
    numbers = re.findall(r"\d+[-‐-―]\d+|\bA-?\d+|\b\d+,? Orig|\b\d+\b", text)
    return ", ".join(re.sub(r"[‐-―]", "-", n) for n in numbers[:4])


def _record(vol, page, date, name, kind, cites, docket, words, rank,
            caption) -> dict:
    return {"vol": int(vol), "page": int(page), "date": date, "name": name,
            "kind": kind, "cites": cites, "docket": docket, "words": words,
            "rank": rank, "caption": re.sub(r"\s+", " ", caption).strip()}


def _cited_page(case: dict, vol: int) -> int:
    """The page a case is cited at: its citation's, for the "first page" of
    an early volume can be the page of a reprint (Capron v. Van Noorden, 6
    U.S. 127, is listed as beginning at 71)."""
    for cite in case["cites"]:
        m = re.match(rf"{vol} U\.S\. (\d+)$", cite)
        if m:
            return int(m.group(1))
    return int(case["first"]) if case["first"].isdigit() else 0


def _kind(case: dict, vol: int) -> str:
    """What a static.case.law record is, or "" for a line of an order list."""
    if any(c.startswith("SCDB") for c in case["cites"]):
        return OPINION
    if vol <= 4:
        return ""       # Dallas's Pennsylvania and circuit court cases
    dockets = max(1, case["docket"].count(";") + 1)
    if vol <= 90 or (vol < 569 and _parallels(case["cites"], vol)
                     and case["words"] >= WRITING_WORDS):
        return OPINION
    if case["words"] / dockets < WRITING_WORDS:
        return ""
    return (CHAMBERS if _cited_page(case, vol) >= IN_CHAMBERS_PAGE
            else SEPARATE)


def volume_records(path: Path) -> "list[dict]":
    """The writings in one volume of static.case.law's U.S. Reports."""
    vol = int(path.stem.split("-")[1])
    records = []
    for case in json.loads(path.read_text(encoding="utf-8")):
        page = _cited_page(case, vol)
        if not page or not case["name"]:
            continue
        kind = _kind(case, vol)
        if not kind:
            continue
        cites = _parallels(case["cites"], vol)
        records.append(_record(
            vol, page, case["date"],
            bluebook_name(case["abbr"], case["name"], f"{vol} U.S. {page}"),
            kind, cites, _docket(case["docket"]), case["words"],
            case["rank"], case["name"]))
    return records


def _tag(name: str, block: str) -> str:
    m = re.search(rf"<{name}>(.*?)</{name}>", block, re.DOTALL)
    return html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""


#: Words that alone do not show two names to be one case's.
_COMMON_WORDS = frozenset("""
    american association bank board city commission commissioner company
    corp corporation county department dept district education federal general
    health human insurance international national new north security services
    south state union university west""".split())


def _name_words(name: str) -> "set[str]":
    name = unicodedata.normalize("NFKD", name).encode(
        "ascii", "ignore").decode("ascii")
    return {w for w in re.findall(r"[a-z]{3,}", name.lower())
            if w not in {"the", "united", "states", "inc", "petitioner",
                         "petitioners"}}


def _best_match(name: str, candidates: "list[dict]") -> "dict | None":
    """The candidate (of the same day) that is the case *name*: it has a word
    of it that is not in any number of names."""
    want = _name_words(name)
    scored = []
    for i, case in enumerate(candidates):
        shared = want & _name_words(case["name"])
        scored.append((len(shared) if shared - _COMMON_WORDS else 0,
                       case["words"], i))
    best = max(scored, default=(0, 0, -1))
    return candidates[best[2]] if best[0] else None


#: The cases GovInfo leaves undated that the Supreme Court Reporter's list has
#: under two dates, or not at all: their dates and citations there.
UNDATED = {
    (572, 1301): ("2014-04-18", ["134 S. Ct. 1621", "188 L. Ed. 2d 754"]),
    (574, 105): ("2014-12-15", []),
    (583, 29): ("2017-12-20", ["138 S. Ct. 443", "199 L. Ed. 2d 351"]),
    (583, 366): ("2018-02-27", ["138 S. Ct. 883", "200 L. Ed. 2d 183"]),
    (583, 387): ("2018-03-05", ["138 S. Ct. 960", "200 L. Ed. 2d 218"]),
}


def _same_parties(caption: str, case: dict) -> bool:
    """Whether *caption* is the case's: the same letters, or on each side of
    the "v." a word that both have."""
    if _letters(caption) in (_letters(case["abbr"]), _letters(case["name"])):
        return True
    ours, theirs = (re.split(r" vs?\.? ", text, maxsplit=1)
                    for text in (caption, case["name"]))
    if len(ours) != 2 or len(theirs) != 2:
        return False
    sides = [(_name_words(a), _name_words(b)) for a, b in zip(ours, theirs)]
    return (all(a & b or a == b for a, b in sides)
            and any(a & b - _COMMON_WORDS for a, b in sides))


def _settle_undated(records: "list[dict]", by_date: dict) -> None:
    """Date the cases GovInfo does not: all of volume 583, and a few besides
    (Kimble v. Marvel).  The reports' cases are in the order they were
    decided, so each is of a day no earlier than the one before it and no
    later than the one after: the Supreme Court Reporter's case of that name
    and time is the one.  Failing that, the year is known where those two are
    of the same."""
    for r in records:
        if not r["date"] and (r["vol"], r["page"]) in UNDATED:
            r["date"], r["cites"] = UNDATED[r["vol"], r["page"]]
    ours = [r for r in records if r["vol"] in GOVINFO_VOLUMES
            or r["vol"] == GOVINFO_VOLUMES[-1] + 1]
    ours = sorted((r for r in ours if r["kind"] == OPINION
                   and r["page"] < IN_CHAMBERS_PAGE),
                  key=lambda r: (r["vol"], r["page"]))

    def around(i: int) -> "tuple[str, str]":
        days = [r["date"] for r in ours]
        return (next((d for d in days[:i][::-1] if len(d) == 10), ""),
                next((d for d in days[i + 1:] if len(d) == 10), "9999"))

    undated = [i for i, r in enumerate(ours) if not r["date"]]
    for i in undated:
        r, (before, after) = ours[i], around(i)
        found = [case for date, cases in by_date.items()
                 if before <= date <= after for case in cases
                 if _same_parties(r["caption"], case)]
        if found:
            twin = max(found, key=lambda case: case["words"])
            r.update(
                date=twin["date"], cites=_parallels(twin["cites"], r["vol"]),
                docket=_docket(twin["docket"]), words=twin["words"],
                rank=twin["rank"],
                name=bluebook_name(twin["abbr"], r["caption"],
                                   f"{r['vol']} U.S. {r['page']}"))
    for i in undated:
        before, after = around(i)
        if not ours[i]["date"] and before[:4] == after[:4]:
            ours[i]["date"] = before[:4]


def govinfo_records(by_date: dict) -> "list[dict]":
    """Volumes 569–583 as GovInfo lists them, with the Supreme Court
    Reporter's record of the case for its docket and parallel citations."""
    records = []
    for vol in GOVINFO_VOLUMES:
        text = (RAW / f"gov-{vol}.xml").read_text(encoding="utf-8")
        for block in re.split(r'(?=<relatedItem type="constituent")', text)[1:]:
            page = _tag("accessId", block).rsplit("-", 1)[-1]
            if _tag("granuleClass", block) != "CASE" or not page.isdigit():
                continue
            title = re.sub(r",\s*\d+ U\.\s?S\..*$", "", _tag("title", block))
            title = re.sub(r"^Per curiam:\s*", "", title, flags=re.IGNORECASE)
            date = _tag("decisionDate", block)
            twin = _best_match(title, by_date.get(date, [])) or {}
            records.append(_record(
                vol, page, date,
                bluebook_name(twin.get("abbr") or "", title,
                              f"{vol} U.S. {page}"),
                CHAMBERS if int(page) >= IN_CHAMBERS_PAGE else OPINION,
                _parallels(twin.get("cites", []), vol),
                _docket(twin.get("docket", "")),
                twin.get("words", 0), twin.get("rank", 0), title))
    return records


def court_records(by_date: dict) -> "list[dict]":
    """October Term 2017 on, as the Court's own tables list them.  A case
    whose page is not settled has none, and is left to scotus_recent."""
    records = []
    for path in sorted((*RAW.glob("court-*.json"), *RAW.glob("orders-*.json"))):
        kind = OPINION if path.stem.startswith("court") else SEPARATE
        for row in json.loads(path.read_text(encoding="utf-8")):
            cite = scotus_index.listed_cite(row["citation"])
            if not cite:
                continue
            vol, page = cite
            if vol in GOVINFO_VOLUMES:
                continue
            twin = _best_match(row["name"], by_date.get(row["date"], [])) or {}
            records.append(_record(
                vol, page, row["date"],
                bluebook_name("", row["name"], f"{vol} U.S. {page}",
                              spelled=True),
                kind, _parallels(twin.get("cites", []), vol), row["docket"],
                twin.get("words", 0), twin.get("rank", 0), row["name"]))
    return records


def _rank_centiles(records: "list[dict]") -> None:
    """Replace each record's rank — static.case.law's percentile among all
    American cases, bunched at the top for the Court's — with its place
    among these, 0 to 999.  One too new to have been ranked gets a middling
    place."""
    ranked = sorted((r for r in records if r["rank"]),
                    key=lambda r: r["rank"])
    for i, r in enumerate(ranked):
        r["place"] = 1 + 998 * i // max(1, len(ranked) - 1)
    for r in records:
        r["rank"] = r.pop("place", 500 if r["vol"] >= 569 else 0)


def correct(records: "list[dict]") -> None:
    """Give the records their CORRECTIONS.  Of several cases that begin on a
    page, a correction is of the one that shares a word with it."""
    pages: dict = defaultdict(list)
    for r in records:
        pages[r["vol"], r["page"]].append(r)
    for page, right in CORRECTIONS.items():
        here = pages.get(page, [])
        for r in here:
            if len(here) == 1 or _name_words(right) & (
                    _name_words(r["name"]) | _name_words(r["caption"])):
                r["name"] = right


def build() -> int:
    paths = [p for p in RAW.glob("cap-*.json")
             if int(p.stem.split("-")[1]) not in GOVINFO_VOLUMES]
    with ProcessPoolExecutor(6) as pool:
        records = [r for part in pool.map(volume_records, paths, chunksize=8)
                   for r in part]
    by_date: dict = defaultdict(list)
    for path in RAW.glob("sct-*.json"):
        for case in json.loads(path.read_text(encoding="utf-8")):
            if case["words"] >= WRITING_WORDS:
                by_date[case["date"]].append(case)
    settle_early_cases(records, decided_dates(RAW / "datesofdecisions.pdf"))
    records += govinfo_records(by_date) + court_records(by_date)
    _settle_undated(records, by_date)
    volumes = {r["vol"] for r in records}
    absent = set(range(2, max(volumes))) - volumes
    if absent:
        sys.exit(f"no cases in volumes {sorted(absent)}")
    correct(records)
    _rank_centiles(records)
    records.sort(key=lambda r: (r["vol"], r["page"], -r["words"]))

    # A second case between the parties of the one before it.
    for before, r in zip(records, records[1:]):
        if r["name"] == "Same v. Same":
            r["name"] = before["name"]

    lines, seen = [], set()
    for r in records:
        key = (r["vol"], r["page"], r["name"])
        if key in seen:
            continue
        seen.add(key)
        caption = r["caption"] if r["caption"] != r["name"] else ""
        lines.append("\t".join((
            str(r["vol"]), str(r["page"]), r["date"], r["kind"],
            str(r["rank"]), r["name"], ";".join(r["cites"]), r["docket"],
            caption)))
    _write(lines)
    return 0


def mend(lines: "list[str]") -> "list[str]":
    """The index's *lines* with MENDED's put in, each for the line of that name
    at the page in its own first column, if one is given."""
    rows = [line.split("\t") for line in lines]
    for mended in MENDED.read_text(encoding="utf-8").splitlines():
        page, *right = mended.split("\t")
        rows = [r for r in rows if not (
            r[0] == right[0] and r[5] == right[5]
            and r[1] in (page, right[1]))]
        rows.append(right)
    rows.sort(key=lambda r: (int(r[0]), int(r[1])))
    return ["\t".join(r) for r in rows]


def _write(lines: "list[str]") -> None:
    lines = mend(lines)
    pages = {tuple(row.split("\t")[:2]): row.split("\t")[2] for row in
             SCT_PAGES.read_text(encoding="utf-8").splitlines()}
    put_in = 0
    for i, line in enumerate(lines):
        cols = line.split("\t")
        page = pages.get((f"{cols[0]} U.S. {cols[1]}", cols[5]))
        if page and "S. Ct." not in cols[6]:
            cols[6] = ";".join(filter(None, (page, cols[6])))
            lines[i] = "\t".join(cols)
            put_in += 1
    blob = ("\n".join(lines) + "\n").encode("utf-8")
    # mtime 0: the same index is the same file, whenever it is built.
    OUT.write_bytes(gzip.compress(blob, 9, mtime=0))
    print(f"{len(lines)} cases, {put_in} S. Ct. pages put in, "
          f"{OUT.stat().st_size / 1e6:.2f} MB")


def pages() -> int:
    with gzip.open(OUT, "rt", encoding="utf-8") as lines:
        lines = lines.read().splitlines()
    _write(lines)
    return 0


if __name__ == "__main__":
    steps = {"crawl": crawl, "build": build, "pages": pages}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    sys.exit(steps[sys.argv[1]]())
