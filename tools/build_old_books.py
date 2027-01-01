"""Build ``old_books.tsv.gz``: which leaf of an Internet Archive scan each
page of the old law books and trials is.

The printed page is at the head of each leaf, and the Archive's reading of a
scan gives it often enough to tell the rest from: a book runs on a page to a
leaf (the State Trials two columns, Coke upon Littleton half a folio), so the
page a leaf says it is need only agree with its neighbours.  Where a plate or
a leaf bound out of place breaks the count, the next run starts again.  The
later editions of Kent star the pages of the standard one in their text, and
there each star is found for itself; and so is each section of a book cited by
its sections.  Where the English statutes are is `build_old_acts.py`'s to say.

    python tools/build_old_books.py WORKDIR

WORKDIR keeps what was read.  The scans, one or more to a volume, were chosen
by looking up what the courts quote from them (see SCANS).  Needs
``requests``.
"""

import bisect
import collections
import gzip
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import Pool
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import old_books                                                    # noqa: E402
sys.path.insert(0, str(HERE / "tools"))
import build_old_acts                                               # noqa: E402

OUT = HERE / old_books.INDEX_FILENAME
FILE_URL = "https://archive.org/cors/{}/{}"
LIST_URL = "https://archive.org/metadata/{}/files"

_EARLY = "bim_early-english-books-1641-1700_the-first-part-of-the-in_coke-sir-edward_1684"
_HAWKINS = "bim_eighteenth-century_a-treatise-of-the-pleas-_hawkins-william_{}"
_HALE = "bim_eighteenth-century_historia-placitorum-coro_hale-matthew-sir_1736_{}"
_GILBERT = "bim_eighteenth-century_the-law-of-evidence-by-_gilbert-{}"
_HISTORY = "bim_eighteenth-century_the-history-of-the-commo_{}"
_REALM_4 = "statutes-of-the-realm-volume-4-part-1-1547-1-edward-6-to-1584-5-27-elizabeth"

#: work, edition -> the scan of each volume, by number: two where the second
#: has pages whose place in the first cannot be told.
SCANS = {
    # Howell's State Trials, by column
    ("st", "*"): {
        1: "acompletecollec24howegoog", 2: ("acompletecollec23howegoog", "cobbettscomplet00howegoog"),
        3: "acompletecollec05jardgoog", 4: "acompletecollec08jardgoog",
        5: "acompletecollec31howegoog", 6: "acompletecollec10jardgoog",
        7: "acompletecollec01cobbgoog", 8: "cobbettscomplet07jardgoog",
        9: "acompletecollec03howegoog", 10: "cobbettscomplet10jardgoog",
        11: "completecollecti0011tbho", 12: "dli.bengal.10689.20224",
        13: "acompletecollec26howegoog", 14: "acompletecollec02howegoog",
        15: "bub_gb_GUEyAAAAIAAJ", 16: "completecollecti0016tbho",
        17: "acompletecollec28howegoog", 18: "acompletecollec06cobbgoog",
        19: ("cobbettscomplet04jardgoog", "acompletecollec05howegoog"), 20: "completecollecti0020tbho",
        21: "cobbettscomplet13jardgoog", 22: "acompletecollec10cobbgoog",
        23: "acompletecollec16howegoog", 24: "cobbettscomplet15jardgoog",
        25: "bub_gb_EwcKAAAAIAAJ", 26: "cobbettscomplet16jardgoog",
        27: "completecollecti0027thom", 28: "completecollecti0028thom",
        29: "completecollecti0029tbho", 30: "completecollecti0030tbho",
        31: "completecollecti0031thom", 32: "completecollecti0032tbho",
        33: "acompletecollec09cobbgoog"},
    # Blackstone: the first edition, and the tenth, whose pages are starred
    ("bl", "1765-1769"): {1: "10518705bsb", 2: "10518706bsb",
                          3: "10518707bsb", 4: "10518708bsb"},
    ("bl", "*"): {1: "10725310bsb", 2: "10725311bsb",
                  3: "10725312bsb", 4: "10725313bsb"},
    # Kent: the first edition (its second volume is in GOOGLE), and
    # the thirteenth and fourteenth, with the stars of the standard pages
    ("kent", "1826-1830"): {1: "commentariesona13kentgoog",
                            3: "commentariesona04kentgoog",
                            4: "commentariesona07kentgoog"},
    ("kent", "*"): {1: "cu31924018808786", 2: "cu31924018808661",
                    3: "cu31924018808802", 4: "cu31924018808687"},
    # Coke: upon Littleton, 9th ed., by folio; and the other Institutes
    ("litt", "*"): {1: _EARLY},
    ("inst", "*"): {2: "cokeinstitutes02", 3: "cokeinstitutes03", 4: "fourthpartofinst04coke"},
    ("hale", "*"): {1: (_HALE.format(1), "historiaplacitor01hale"),
                    2: (_HALE.format(2), "historiaplacitor00hale")},
    # Hawkins, paged anew by several of its editions
    ("hawk", "1716-1738"): {1: _HAWKINS.format("1724_1"),
                            2: _HAWKINS.format("1724_2")},
    ("hawk", "1739-1761"): {1: _HAWKINS.format("1739_1"),
                            2: _HAWKINS.format("1739_2")},
    ("hawk", "1762-1776"): {1: _HAWKINS.format("1771_1"),
                            2: _HAWKINS.format("1771_2")},
    ("hawk", "1777-1794"): {1: _HAWKINS.format("1787_1"),
                            2: _HAWKINS.format("1787_2")},
    ("hawk", "1824"): {1: "atreatisepleasc00curwgoog", 2: "10563571bsb"},
    ("east", "*"): {1: "atreatisepleasc01eastgoog", 2: "treatiseofpleaso02eastuoft"},
    ("stephen", "*"): {1: "cu31924069583767", 2: "cu31924069587222",
                       3: "cu31924069587230"},
    ("elliot", "*"): {1: "cu31924024573804", 2: "cu31924024573812",
                      3: "cu31924024573820", 4: "cu31924024573838",
                      5: "cu31924024573846"},
    ("farrand", "*"): {1: "recordsoffederal0001unit", 2: "recordsoffederal02unit",
                       3: "recordsofthefede009300mbp"},
    # By section: Greenleaf's 13th edition, and Wigmore's first, whose
    # sections run on through its four volumes and kept their numbers
    ("greenl", "*"): {1: "greenevidence01gree", 2: "lawofevidence02gree",
                      3: "cu31924020130138"},
    ("wig", "*"): {0: ("cihm_73411", "cu31924020192369", "cihm_73413",
                       "cu31924020192385", "cihm_73412", "cihm_73414")},
    # Cooley, whose later editions star the pages of the first (the eighth,
    # of 1927, isn't there)
    ("cooley", "*"): {0: "atreatiseoncons03coolgoog"},
    ("cooley", "1871"): {0: "cu31924065701231"},
    ("cooley", "1874"): {0: "cu31924019912777"},
    ("cooley", "1878"): {0: "cu31924019912736"},
    ("cooley", "1883"): {0: "atreatiseoncons06coolgoog"},
    ("cooley", "1890"): {0: "cu31924019912751"},
    ("cooley", "1903"): {0: "treatiseonconsti00coolrich"},
    ("jard", "*"): {1: "criminal_trials_vol_1", 2: "criminaltrialsb00jardgoog"},
    ("gilb", "*"): {0: _GILBERT.format("sir-geoffrey_1769")},
    ("gilb", "1791"): {1: _GILBERT.format("geoffrey-sir_1791_1")},
    ("hhist", "*"): {0: _HISTORY.format("hale-sir-matthew_1713")},
    ("hhist", "1820"): {0: "historycommonla00hallgoog"},
    # Story on the Constitution, by page and by section: the second edition
    # and those after it have one numbering
    ("story", "1833"): {1: "commentariesonco01stor", 2: "commentariesonco02stor",
                        3: "commentariesonco03stor"},
    ("story", "1851"): {1: "commentariesonc01storgoog", 2: "commentariesonc21storgoog"},
    ("story", "1873"): {1: "commentariesonco01storuoft", 2: "cu31924019906316"},
    ("story", "1891"): {1: "commentariesonco00storuoft", 2: "commentariesonco02storuoft"},
    ("storyc", "1833"): {0: (
        "commentariesonco01stor", "commentariesonco02stor", "commentariesonco03stor",
        "commentariesonc16storgoog", "commentariesonc20storgoog",
        "commentariesonc07storgoog")},
    ("storyc", "1851-1891"): {0: (
        "commentariesonco01storuoft", "cu31924019906316", "commentariesonco00storuoft",
        "commentariesonco02storuoft")},
    # His other books, by section, in late editions; the last on equity has
    # other numbers
    ("storyeq", "*"): {0: ("commentariesoneq01storuoft", "commentariesoneq02storuoft",
                           "cu31924018822928", "cu31924018822936")},
    ("storyeq", "1918"): {0: ("commentariesone07storgoog", "commentariesone08storgoog",
                              "commentariesone05storgoog")},
    ("storypl", "*"): {0: ("commentariesoneq00storuoft", "commentariesone00storgoog")},
    ("storycl", "*"): {0: ("commentariesonc01bigegoog", "commentariesonc00bigegoog")},
    ("storyb", "*"): {0: ("cu31924018857544", "commentariesonl02storgoog")},
    ("storya", "*"): {0: ("commentariesonl00greegoog", "commentariesonl00benngoog")},
    ("storyx", "*"): {0: ("commentariesonl01storgoog", "commentlawexc00storuoft")},
    ("storyn", "*"): {0: "cu31924018849962"},
    ("storyp", "*"): {0: ("cu31924019206386", "commentariesonla00stor")},
    ("pom", "*"): {0: ("treatiseequityju00pome", "cu31924018830491")},
    ("fed", "*"): {0: "federalistcommen00lodguoft"},
    ("jcc", "*"): {
        **{volume: f"journalsofcontin{volume:02}unit" for volume in range(1, 34)
           if volume != 14}, 34: "journalsofcontin34-1"},
    ("hening", "*"): {
        **{volume: f"statutesatlargeb{volume:02}virg" for volume in range(1, 14)
           if volume not in (3, 4, 11)}, 11: "statutesatlarge00henigoog"},
    ("thorpe", "*"): {volume: f"federalstatecons{volume:02}thor" for volume in range(1, 8)},
    ("poore", "*"): {1: "federalstatecons01pooruoft", 2: "federalstatecons02pooruoft"},
    ("rawle", "1825"): {0: "aviewconstituti01rawlgoog"},
    ("rawle", "1829"): {0: ("viewofconstituti00rawl", "aviewconstituti02rawlgoog")},
    ("tuckva", "*"): {1: "commentariesonla01tuck", 2: "commentariesonla02tuck"},
    ("tuckcon", "*"): {1: "constitutionofun00tuckuoft", 2: "constitutionofun02tuckuoft"},
    ("wilson", "1804"): {1: "workshonourable00wilsgoog", 2: "workshonourable02wilsgoog",
                         3: "workshonourable01wilsgoog"},
    ("wilson", "1896"): {2: ("cu31924024339644", "worksjameswilso00andrgoog")},
    ("madison", "*"): {
        **{volume: f"writings{volume:02}madiuoft" for volume in range(1, 10) if volume != 4},
        4: "writingsofjamesm0004unse"},
    ("adams", "*"): {
        **{volume: f"worksofjohnadams{volume:02}adam" for volume in (1, 2, 4, 5, 6, 9, 10)},
        **{volume: f"worksofjohnadams{volume:04}char" for volume in (3, 7, 8)}},
    ("vattel", "*"): {book: ("lawofnationsorpr0003edev", "lawofnationsorpr00vattiala")
                      for book in range(1, 5)},
    ("pm", "*"): {1: "cu31924017857974", 2: ("historyofenglish00polluoft", "cu31924061583369")},
    ("pm", "1895"): {1: "cu31924017089115", 2: "cu31924061583377"},
    ("hold", "*"): {
        1: "ahistoryenglish01holdgoog", 2: "historyofengli3rd02holduoft",
        3: "historyofengl3rd03holduoft",
        **{volume: f"historyofenglish{volume:02}holduoft" for volume in (6, 7, 8, 9)}},
    ("foster", "*"): {0: ("10394310bsb", "areportsomeproc01dodsgoog")},
    ("holmes", "*"): {0: "commonlaw00holmuoft"},
    ("thayer", "*"): {0: "cu31924017931712"},
    ("win", "*"): {0: "cu31924020024570"},
    ("realm", "*"): {
        1: "statutes-of-the-realm-v-1-1101-1377", 2: "statutes-of-the-realm-v-2-1377-1509",
        3: "the-statutes-of-the-realm-3",
        4: (_REALM_4, "statutesrealm01etcgoog"),
        5: "statutes_of_the_realm_5", 6: "pp63095159", 7: "pp63095168",
        8: "pp63095177", 9: "pp63095186"},
}

#: Scans few of whose heads were read, and the least and the most leaves each
#: has before its page 1: plates are bound in as it goes.
FAINT = {"statutes-of-the-realm-v-1-1101-1377": (170, 192), _REALM_4: (84, 95),
         "the-statutes-of-the-realm-3": (54, 66),
         "statutesatlarge00henigoog": (-3, 12)}

#: work, edition -> the volumes the Archive has no scan of and Google Books
#: has: each one's number there, and its last page.  Nothing is read of them,
#: for a link there is to the page printed.
GOOGLE = {("kent", "1826-1830"): {2: ("_PFBAAAAYAAJ", 515)}}

#: And of a book only HathiTrust has: the number there, the first page and the
#: last, and the leaf of the first.  It lets no program read it, so these were
#: looked up by hand.  The appendix goes on past the last page known cited.
HATHI = {("tuckbl", "*"): {1: ("mdp.35112203968351", 1, 439, 167)}}

#: Those read by the stars in their text, for want of pages of their own.
STARRED = {("kent", "*"), ("cooley", "1871"), ("cooley", "1874")}

#: Those whose sections begin with a bare number.
UNMARKED = {"storyeq", "storycl", "storyx", "storyn"}

#: The leaves each of Vattel's four books is on, whose sections begin again.
PARTS = {"lawofnationsorpr0003edev": (103, 208, 330, 438, 480),
         "lawofnationsorpr00vattiala": (68, 215, 395, 549, 620)}

#: The pages of scans whose heads mislead: of a first "book" paged by itself,
#: and of two seldom read right.
GIVEN = {"commentariesonla01tuck": [(1, 165, 36)],
         "federalstatecons02pooruoft": [(1013, 2090, 0)],
         "aviewconstituti01rawlgoog": [(1, 17, 11), (20, 50, 28), (53, 234, 59),
                                       (241, 347, 245)]}

#: The last page of books whose closing pages say their number too faintly,
#: and were looked at: each is where the run before them puts it.
ENDS = {_EARLY: 2 * 393 + 1, "fourthpartofinst04coke": 364}


# -- Reading a scan ------------------------------------------------------------

def _fetch(scan: str, name: str) -> bytes:
    """A file of a scan, unpacked."""
    for attempt in range(4):
        try:
            r = requests.get(FILE_URL.format(scan, name), timeout=90)
            r.raise_for_status()
            return (gzip.decompress(r.content) if r.content[:2] == b"\x1f\x8b"
                    else r.content)
        except requests.RequestException:
            if attempt == 3:
                raise
    return b""


def read(args: "tuple[Path, str]") -> "list[str]":
    """The words of each page the viewer shows: it counts only those, and
    leaves out the color card some scans begin with."""
    work, scan = args
    kept = work / f"{scan[:150]}.json"
    if kept.is_file():
        return json.loads(kept.read_text())
    names = [f["name"] for f in
             requests.get(LIST_URL.format(scan), timeout=60).json()["result"]]

    def named(end: str) -> str:
        return next((n for n in names if n.endswith(end)), "")

    if named("_hocr_searchtext.txt.gz"):
        text = _fetch(scan, named("_hocr_searchtext.txt.gz")).decode("utf-8", "replace")
        at = json.loads(_fetch(scan, named("_hocr_pageindex.json.gz")))
        leaves = [text[a[0]:a[1]] for a in at]
    else:
        pages = _fetch(scan, named("_djvu.xml")).decode("utf-8", "replace")
        leaves = ["\n".join(" ".join(re.findall(r"<WORD[^>]*>([^<]*)<", line))
                            for line in page.split("<LINE")[1:])
                  for page in re.split(r"<OBJECT", pages)[1:]]
    data = (_fetch(scan, named("scandata.xml")).decode("utf-8", "replace")
            if named("scandata.xml") else "")
    hidden = {n for n, page in enumerate(re.findall(r"(?s)<page\b.*?</page>", data))
              if re.search(r"<addToAccessFormats>\s*false", page)}
    leaves = [t for n, t in enumerate(leaves) if n not in hidden]
    kept.write_text(json.dumps(leaves))
    return leaves


# -- Which page a leaf is ------------------------------------------------------

def _heads(text: str) -> "set[int]":
    """The numbers at the head and the foot of a page."""
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        return set()
    return {int(n) for n in re.findall(
        r"(?<![\d.,])\d{1,4}(?![\d,.]\d)",
        " ".join(lines[:2])[:170] + " # " + lines[-1][:25])}


def runs(leaves: "list[str]", step: int, folios: bool, faint: tuple = ()) -> list:
    """The likeliest reading of the heads as runs of pages, *step* to a leaf:
    [first leaf, last, page of the first, heads that say so].  *faint* is
    the least and the most leaves before page 1, for a scan whose heads were
    seldom read: each run then ends with one that was."""
    silent = .02 if faint else .12
    said = []
    for k, text in enumerate(leaves):
        seen = {2 * n for n in _heads(text)} if folios else _heads(text)
        said.append({(n - (n + 1) % 2 if step == 2 else n) - step * k for n in seen})
    counts = collections.Counter(b for s in said for b in s)
    bases: list = [b for b, n in counts.most_common(60) if n >= 3
                   and (not faint or faint[0] <= -b <= faint[1])] + [None]
    best = dict.fromkeys(bases, 0.0)
    back = []
    for s in said:
        top = max(best, key=best.get)
        came, now = {}, {}
        for b in bases:
            jumps = best[top] - 3 > best[b]
            came[b] = top if jumps else b
            now[b] = (best[top] - 3 if jumps else best[b]) + (
                0 if b is None else 1 if b in s else -silent)
        back.append(came)
        best = now
    base = max(best, key=best.get)
    path = []
    for came in reversed(back):
        path.append(base)
        base = came[base]
    out: list = []
    path.reverse()
    if faint:
        sure = [k for k, b in enumerate(path) if b in said[k]]
        path = [b if any(path[i] == b and i <= k for i in sure[max(0, at - 1):at])
                and any(path[i] == b for i in sure[bisect.bisect_left(sure, k):][:1])
                else None for k, b in enumerate(path)
                for at in (bisect.bisect_right(sure, k),)]
    for k, b in enumerate(path):
        if b is None or step * k + b < 1:
            continue
        if out and out[-1][1] == k - 1 and out[-1][4] == b:
            out[-1][1] = k
        else:
            out.append([k, k, step * k + b, 0, b])
        out[-1][3] += b in said[k]
    return [tuple(r[:4]) for r in out]


def rising(found: list, step: int) -> list:
    """The runs that together make the book's one count of its pages, an
    index or an appendix paged anew left out: [(first page, last, leaf)]."""
    found = [r for r in found if r[3] >= min(4, r[1] - r[0] + 1)]
    best = [(r[3], -1) for r in found]
    for j, (a2, _z, p2, sure) in enumerate(found):
        for i in range(j):
            a, z, p, _ = found[i]
            if (p2 > p and a2 > z and abs((p2 - p) - (a2 - a) * step)
                    <= 40 * step + .1 * (a2 - a) and best[i][0] + sure > best[j][0]):
                best[j] = best[i][0] + sure, i
    j = max(range(len(found)), key=lambda j: best[j][0], default=-1)
    out: list = []
    while j >= 0:
        a, z, p, _ = found[j]
        out.append((p, p + (z - a) * step + step - 1, a))
        j = best[j][1]
    out.reverse()
    # One count broken by leaves with no heads goes on through them.
    rows: list = []
    for first, last, leaf in out:
        if rows:
            p, z, a = rows[-1]
            if first - step * leaf == p - step * a:
                rows[-1] = p, last, a
                continue
            if z >= first:                  # a leaf given to both
                rows[-1] = p, first - 1, a
        rows.append((first, last, leaf))
    return rows


def rising_numbers(seen: "list[tuple[int, int]]") -> "dict[int, int]":
    """The longest run of (leaf, number) in *seen* whose numbers only rise,
    by number."""
    ends: list = []
    before = []
    for j, (_k, n) in enumerate(seen):
        at = bisect.bisect_right([e[0] for e in ends], n)
        before.append(ends[at - 1][1] if at else -1)
        ends[at:at + 1] = [(n, j)]
    begins: dict = {}
    j = ends[-1][1] if ends else -1
    while j >= 0:
        k, n = seen[j]
        begins[n] = k
        j = before[j]
    return begins


def starred(leaves: "list[str]") -> list:
    """The leaf each starred page begins on, by the longest count of stars
    that only rises: [(page, page, leaf)]."""
    seen = [(k, int(n)) for k, text in enumerate(leaves)
            for n in re.findall(r"[*♦•]\s{0,2}(\d{1,3})(?!\d)", text)]
    begins = rising_numbers(seen)
    rows = []
    pages = sorted(begins)
    while len(pages) > 1 and pages[-1] - pages[-2] > 20:    # of the index
        pages.pop()
    for page, after in zip(pages, pages[1:] + [None]):
        leaf = begins[page]
        rows.append((page, page, leaf))
        if after and after - page <= 6:         # the stars between unread
            rows += [(p, p, leaf + (begins[after] - leaf) * (p - page) // (after - page))
                     for p in range(page + 1, after)]
    return rows


def sections(leaves: "list[str]", marked: bool = True,
             margins: bool = False) -> list:
    """The leaf each section begins on, by its number at the start of a line,
    "§ 99. Title", or "99. Title" where they are not *marked*: [(first
    section, last, leaf)].  A number that leaps ahead of those around it is
    one cited in a note.  Headings in the *margins* are read into the line
    beside them."""
    seen = [(k, int(n)) for k, text in enumerate(leaves)
            for n in re.findall(
                r"(?m)^[^\w§]{0,3}(?:(?:§|S|\$|\||f|8)\s*)" + "?" * (not marked)
                + r"(\d{1,4})\s?(?:[.,]|\(\d\))"
                r"\s*[^\W\d]", text)]
    best: list = []
    for j, (_k, n) in enumerate(seen):
        top = (1 - min(.02 * n, 3), -1)
        for i in range(max(0, j - 400), j):
            gap = n - seen[i][1]
            if gap > 0:
                top = max(top, (best[i][0] + 1 - min(.15 * (gap - 1), 4), i))
        best.append(top)
    j = max(range(len(best)), key=lambda j: best[j][0])
    begins = {}
    while j >= 0:
        k, n = seen[j]
        begins[n] = k
        j = best[j][1]
    # Those not read there, by the running head, or by where they must be:
    # twice, for one found tells where those beside it are.
    for _again in range(2):
        numbers = sorted(begins)
        for n, after in zip(numbers, numbers[1:]):
            low, high = begins[n], begins[after]
            for lost in range(n + 1, after):
                said = rf"(?<!\d){lost}(?!\d)"
                k = next((k for k in range(low, high + 1)
                          if re.search(r"(?m)^[^\w§]{0,3}\S{0,2}\s*" + said, leaves[k])
                          or margins and re.search(r"[§$]\s?" + said + r"\.\s?[-—]?\s?[A-Z]", leaves[k])
                          or re.search(said, " ".join(leaves[k].split("\n")[:3])[:170])),
                         (low + high) // 2 if high - low <= 2 and after - n <= 4
                         or margins and high - low <= 1 and after - n <= 12 else None)
                if k is not None:
                    begins[lost] = low = k
    rows: list = []
    for n in sorted(begins):
        if rows and rows[-1][1:] == (n - 1, begins[n]):
            rows[-1] = rows[-1][0], n, begins[n]
        else:
            rows.append((n, n, begins[n]))
    return rows


def essays(leaves: "list[str]") -> list:
    """The leaf each of the 85 papers of The Federalist begins on, by the
    number at its head."""
    head = re.compile(r"FEDERALIST\W+N[oO]\W+(\w+)")
    found = [(k, m[1]) for k, text in enumerate(leaves) if k > 40  # the contents
             for m in [head.search(text)] if m]
    right = sum(n == old_books._number(said) for n, (_k, said) in enumerate(found, 1))
    # The Archive's reading takes some of the numbers for others: "LVH", "XIL".
    assert len(found) == 85 and right > 60, (len(found), right)
    return [(n, n, leaf) for n, (leaf, _said) in enumerate(found, 1)]


def paged(args: tuple) -> list:
    work, (book, edition), vol, scan = args
    leaves = read((work, scan))
    if scan in GIVEN:
        rows = GIVEN[scan]
    elif book == "fed":
        rows = essays(leaves)
    elif scan in PARTS:
        first, end = PARTS[scan][vol - 1:vol + 1]
        rows = [(a, z, first + leaf) for a, z, leaf in sections(leaves[first:end], False, True)]
    elif (book, edition) in STARRED:
        rows = starred(leaves)
    elif old_books.WORKS[book].sections:
        rows = sections(leaves, book not in UNMARKED, book == "wig")
    else:
        step = old_books.leaves_a_page(book)
        rows = rising(runs(leaves, step, book == "litt", FAINT.get(scan, ())), step)
        # The opening pages, whose own heads say too little.
        p, z, a = rows[0]
        if (p - 1) // step <= a:
            rows[0] = 1, z, a - (p - 1) // step
        p, z, a = rows[-1]
        rows[-1] = p, ENDS.get(scan, z), a
    return [(book, vol, edition, *row, scan) for row in rows]


def lacking(rows: list, have: "set[int]") -> list:
    """What *rows* of a second scan add to the pages the first one gave."""
    out: list = []
    for book, vol, edition, first, last, leaf, scan in rows:
        if old_books.WORKS[book].sections:
            if not have & set(range(first, last + 1)):
                out.append([book, vol, edition, first, last, leaf, scan])
            continue
        step = old_books.leaves_a_page(book)
        for page in range(first, last + 1, step):
            at = leaf + (page - first) // step
            if page in have:
                continue
            if out and out[-1][4] == page - 1:
                out[-1][4] = min(last, page + step - 1)
            else:
                out.append([book, vol, edition, page, min(last, page + step - 1), at, scan])
    return [tuple(row) for row in out]


def main() -> None:
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    jobs = [(work, key, vol, scan) for key, vols in SCANS.items()
            for vol, scans in vols.items()
            for scan in ((scans,) if isinstance(scans, str) else scans)]
    acts = [(volume, scan, first, last) for volume, (scans, first, last)
            in build_old_acts.SCANS.items() for scan in scans]
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(read, [(work, job[3]) for job in jobs]
                      + [(work, act[1]) for act in acts]))
    rows = []
    with Pool(4) as pool:
        for job, found in zip(jobs, pool.imap(paged, jobs)):
            have = {p for r in rows if r[:3] == (job[1][0], job[2], job[1][1])
                    for p in range(r[3], r[4] + 1)}
            if have:
                found = lacking(found, have)
            rows += found
            held = sum(r[4] - r[3] + 1 for r in found)
            print(*job[1], job[2], f"{found[0][3]}-{found[-1][4]}" if found else "-",
                  f"{held} pages in {len(found)} rows", flush=True)
        places: dict = {}
        for (volume, *_act), found in zip(acts, pool.imap(build_old_acts.chapters, (
                (read((work, scan)), first, last) for _v, scan, first, last in acts))):
            places.setdefault(volume, []).append(found)
    rows += [(book, vol, edition, 1, last, 1, "google:" + number)
             for (book, edition), vols in GOOGLE.items()
             for vol, (number, last) in vols.items()]
    rows += [(book, vol, edition, first, last, leaf, "hathi:" + number)
             for (book, edition), vols in HATHI.items()
             for vol, (number, first, last, leaf) in vols.items()]
    had: set = set()
    for volume, found in places.items():
        for its in found:                   # what the volume before ended with
            for act in had & its.keys():
                del its[act]
        had = set().union(*found)
        rows += build_old_acts.rows(build_old_acts.SCANS[volume][0], found)
    lines = ["\t".join(map(str, row)) for row in rows]
    with open(OUT, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as z:
        z.write(("\n".join(lines) + "\n").encode())
    print(len(rows), "rows;", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
