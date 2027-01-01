"""English Reports citations: how they are read, and the page they open at.

American opinions cite the old English reports by their reporters' names —
"Rex v. Burton, 1 Strange, 481" (Nash v. United States), "2 Mylne & Craig,
489", "3 Term, 80" — where CommonLII's index of the reprint knows them only by
abbreviation ("Str", "My & Cr", "TR").  Each name is checked against the
English Reports' own table of contents (Wikisource, Portal:The English
Reports).  They also cite pages: a pin after the citation ("156 Eng. Rep. 145,
151"), a short form ("103 Eng. Rep., at 658"), a page of the original report
("9 Exch. 341, 354") — and the scan should open at that page.

And the scans are behind CloudFlare: once the reader has passed its check in
Firefox, the viewer should carry on by itself.
"""

import os
import unittest
from unittest import mock

import citations
import eng_rep
import eng_rep_pdf

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")
try:  # the app itself needs tkinter, which a headless run may not have
    import tkinter as tk
    from tkinter import ttk
    import courtlistener_gui as gui
    import eng_rep_window
except Exception:  # pragma: no cover - depends on the machine
    gui = None


def _display_available() -> bool:
    if gui is None:
        return False
    try:
        root = tk.Tk()
    except tk.TclError:
        return False
    root.destroy()
    return True


def specs(text):
    return [spec for _s, _e, spec in eng_rep.iter_cites(text)]


def names(spec):
    return [c.name for c in eng_rep.resolve(spec)]


class ReportersByNameTests(unittest.TestCase):
    """The reporters as American opinions name them."""

    def test_each_opens_the_case_cited(self):
        for text, spec, name in (
            ("Rex v. Burton, 1 Strange, 481", "n:str:1:481", "Burton"),
            ("Reg. v. Swindall, 2 C. & K. 230", "n:cark:2:230", "Swindall"),
            ("Dobree v. Schroder, 2 Mylne & Craig, 489", "n:mycr:2:489",
             "Dobree"),
            ("Gee v. Pritchard, 2 Swanston, 402", "n:swans:2:402", "Gee"),
            ("Brown v. Davies, 3 Term, 80", "n:tr:3:80", "Davies"),
            ("Bidleson v. Whytel, 3 Burrow, 1545", "n:burr:3:1545",
             "Bildleson"),
            ("Mitchel v. Reynolds, 1 P. Williams, 181", "n:pwms:1:181",
             "Reynolds"),
            ("Tolson v. Kage, (3 Brod. & Bing., 217)", "n:brb:3:217",
             "Tolson"),
            ("Percival v. Frampton, 2 Cromp. Mees. & Rosc. 180",
             "n:crmr:2:180", "Frampton"),
            ("Redie v. Railway Company, 4 Exchequer, 244", "n:exch:4:244",
             ""),
        ):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [spec])
                self.assertTrue(any(name in n for n in names(spec)))

    def test_peere_williams_without_its_p(self):
        # Pleasants v. Pleasants, 2 Call 319 (Va. 1800), cites "Forth v.
        # Chapman, 1 Wms. 663" — 1 P. Wms. 663, 24 Eng. Rep. 559 — which was
        # followed as an American case, and found nowhere.
        self.assertEqual(specs("Forth v. Chapman, 1 Wms. 663, there was"),
                         ["n:pwms:1:663"])
        self.assertEqual([(c.vol, c.page) for c in eng_rep.resolve(
            "n:pwms:1:663")], [(24, 559)])
        # Williams's Saunders keeps its own.
        self.assertEqual(specs("1 Wms. Saund. 1"), ["n:wmssaund:1:1"])

    def test_a_name_with_an_apostrophe_is_read(self):
        # "M'Cle." never matched: the pattern builder mangled the apostrophe.
        eng_rep._load_nominate()
        first = sorted(p for (k, _v, p) in eng_rep._NOM_INDEX if k == "mcle")[0]
        self.assertEqual(specs(f"Smith v. Jones, M'Cle. {first}"),
                         [f"n:mcle:0:{first}"])
        self.assertTrue(specs("Dewitt v. Post, 2 Williams's Saunders, 101"))

    def test_a_reporter_s_reports_and_its_possessive(self):
        # "2 Dow's Rep. 519" was read as an American citation and searched
        # for on Scholar: the matcher knew Dow only as "Dow." and "Dow. P.C."
        for text in ("Shand v. Henderson, 2 Dow's Rep. 519",
                     "Shand v. Henderson, 2 Dow’s Rep. 519",
                     "Shand v. Henderson, 2 Dow Rep. 519",
                     "Shand v. Henderson, 2 Dow's R. 519",
                     "Shand v. Henderson, 2 Dow's P.C. 519",
                     "Shand v. Henderson, 2 Dow's Parl. Cas. 519",
                     "Shand v. Henderson, 2 Dow. Parl. Cas. 519"):
            with self.subTest(text=text):
                self.assertEqual(specs(text), ["n:dowpc:2:519"])
                self.assertEqual(
                    [action for _s, _e, action in citations.detect_links(text)],
                    [("engrep", "n:dowpc:2:519")])
        self.assertEqual([(c.vol, c.page) for c in eng_rep.resolve(
            "n:dowpc:2:519")], [(3, 952)])
        # The span runs over the whole of it, "Rep." and all.
        text = "Shand v. Henderson, 2 Dow's Rep. 519, 525."
        (start, _end, spec), = eng_rep.iter_cites(text)
        self.assertEqual((text[start:].split(",")[0], spec),
                         ("2 Dow's Rep. 519", "n:dowpc:2:519@525"))

    def test_so_too_the_other_reporters(self):
        for text, spec in (("1 Bligh's Rep. 1", "n:blighpc:1:1"),
                           ("2 Burr. Rep. 1046", "n:burr:2:1046"),
                           ("3 Taunt. Rep. 1", "n:taunt:3:1"),
                           ("Smith v. Jones, Lofft's Rep. 1", "n:lofft:0:1"),
                           ("1 Dow N.S. 1", "n:dowcl:1:1")):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [spec])
        # A form that carries "Rep." itself is still that form.
        self.assertEqual(specs("3 Co. Rep. 7"), ["n:corep:3:7"])
        self.assertEqual(specs("1 Bl. Rep. 665"), ["n:blackw:1:665"])

    def test_but_an_american_reporter_s_reports_are_its_own(self):
        for text in ("Warren v. Lynch, 5 Johns. R. 289, the",
                     "Commonwealth v. Pleasants, 10 Leigh Rep., 697",
                     "Smith's Rep. 100"):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [])

    def test_a_case_name_does_not_swallow_the_volume(self):
        # "Hobart" is a reporter too; "Hobart, 3" is turned away, and the
        # citation after it is read whole.
        text = "Ripon v. Hobart, 3 Mylne & Keen, 169,"
        (start, end, spec), = eng_rep.iter_cites(text)
        self.assertEqual((text[start:end], spec),
                         ("3 Mylne & Keen, 169", "n:myk:3:169"))

    def test_nor_does_a_case_name_that_is_a_reporter_s_index_form(self):
        # "Lane" is Lane's Exchequer reports too.
        self.assertEqual(specs("Fisher v. Lane, 3 Wils. 297, in 1772."),
                         ["n:wilskb:3:297"])

    def test_an_american_cite_turned_away_is_not_read_again_short(self):
        # New York's "12 Johns. 220" is no English case; read again without
        # its volume it would be English Johnson's page 220.
        for text in ("Handy vs. Dobbin, 12 Johns. 220, when the proceeding",
                     "In Thellusson vs. Woodford, 4 Ves. Jun. 325, Buller"):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [])

    def test_a_sentence_s_period_is_no_abbreviation(self):
        text = "ordered reargument this Term. 369 U. S. 833. Since"
        self.assertEqual(specs(text), [])
        self.assertEqual(
            [action for _s, _e, action in citations.detect_links(text)],
            [("cite", "369 U.S. 833")])

    def test_the_law_reports_are_not_the_reprint_s_series(self):
        # The Queen's Bench the reprint holds ran 1841-1852; these are the
        # Law Reports'.
        for text in ("Cattle v. Stockton Waterworks Co., 10 Q.B. 453 (1875).",
                     "Osgood v. Nelson, L.R. 5 H.L. 636",
                     "Smith v. Jones, [1891] 1 Q.B. 1",
                     "see Reg. v. Rhodes (1899), 1 Q.B. 77; Ex parte Kops",
                     "Weller & Co. v. Foot & Mouth Disease Research Inst. "
                     "[1966], 1 Q.B. 569, 577"):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [])
        # A year that fits keeps its link.
        self.assertEqual(specs("Hadley v. Baxendale, 9 Exch. 341, 354 (1854)"),
                         ["n:exch:9:341@354"])

    def test_a_shared_abbreviation_is_told_apart_by_the_case_s_name(self):
        # The Law Reports' Queen's Bench and Exchequer, and New York's
        # Johnson, cited with nothing but the name to say so.
        for text in (
                "Cattle v. Stockton Waterworks Co., 10 Q.B. 453.",
                "Weller & Co. v. Foot & Mouth Disease Research Inst., "
                "1 Q.B. 569, 577",
                "Regina v. Hicklin, 3 Q. B. 360",
                "Ex parte Mwenya, 1 Q. B. 241, 303",
                "Queen v. London County Council, 1 Q. B. 190",
                "The Queen v. Judge of City of London Court, 1 Q.B. 273",
                "Rylands v. Fletcher, 1 Ex. 265, aff'd",
                "Copin v. Adamson, Law Rep. 9 Ex. 345",
                "People v. Barrett, 1 Johns, 66, while",
                "Fosdick v. Cornell, (1 Johns. Rep. 440.) in the year 1806",
                "to a second chance. 1 Johns. 74."):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [])
        self.assertIn(("cite", "1 Johns. 66"),
                      [a for _s, _e, a in citations.detect_links(
                          "People v. Barrett, 1 Johns. 66")])

    def test_the_reprint_s_own_cases_keep_their_links(self):
        for text, spec in (
                ("Queen v. Silversides, 3 Q.B. 406", "n:qb:3:406"),
                ("Gosset v. Howard, 10 Q.B. 411", "n:qb:10:411"),
                ("Same Case, 17 Q.B. 238", "n:qb:17:238"),
                ("Vallee v. Dumergue, 4 Exch. 290", "n:exch:4:290"),
                # Indexed as "Hobbit v The Same".
                ("Redie v. Railway Company, 4 Exchequer, 244",
                 "n:exch:4:244"),
                # Indexed as a plaint in the County Court; the year fits.
                ("In re Hill, 10 Exch. 726 (1855)", "n:exch:10:726"),
                # Written out in full, the series is no other's.
                ("Queen v. Arnaud, 9 Adolphus & Ellis, New Series, 806",
                 "n:qb:9:806"),
                ("Woolridge v. Woolridge, Johns. 63", "n:johns:0:63"),
                # Nothing says otherwise.
                ("see 3 Q.B. 406, and", "n:qb:3:406"),
                ("Johns. 63", "n:johns:0:63")):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [spec])

    def test_a_page_cited_before_as_a_later_case_stays_one(self):
        self.assertEqual(
            specs("Ex parte Mwenya, [1960] 1 Q. B. 241 (C. A.). The court "
                  "there, 1 Q. B. 241, said"), [])

    def test_the_schooner_exchange_is_not_the_exchequer(self):
        self.assertEqual(specs("(quoting Schooner Exch., 11 U.S. at 138)"),
                         [])
        self.assertEqual(specs("Gilbert's Exch. 127."), [])

    def test_the_year_of_the_citation_before_is_not_this_one_s(self):
        self.assertEqual(
            specs("Smith v. Jones, 95 U.S. 3 (1877), 9 Exch. 341"),
            ["n:exch:9:341"])
        self.assertEqual(specs("Queen v. Silversides (1842), 3 Q.B. 406"),
                         ["n:qb:3:406"])

    def test_an_edition_s_year_does_not_count_against_it(self):
        # CommonLII files Lane v. Cotton (decided 1701) under 1796, the
        # year of the Modern Reports' edition; only a later date is foreign.
        self.assertEqual(
            specs("Lane v. Cotton, 12 Mod. 472 (K. B. 1701), post, at 305"),
            ["n:mod:12:472"])
        self.assertEqual(
            specs("Harlan v. People, 1 Doug. 207, 212 (Mich. 1843)"), [])

    def test_a_name_with_no_volume_where_a_citation_stands(self):
        # Lord Raymond's volumes are paged straight through.
        self.assertEqual(specs("communis error facit jus. (Lord Raym. 576.)"),
                         ["n:ldraym:1:576"])

    def test_a_name_with_no_volume_only_where_a_citation_stands(self):
        eng_rep._load_nominate()
        first = sorted(p for (k, _v, p) in eng_rep._NOM_INDEX if k == "skin")[1]
        self.assertEqual(specs(f"Rex v. Smith, Skinner, {first}"),
                         [f"n:skin:0:{first}"])
        self.assertEqual(specs(f"B. F. Skinner {first} experiments"), [])


class NamesByLetterTests(unittest.TestCase):
    def test_the_longest_name_at_hand_is_still_tried_first(self):
        import re
        names = ["Ves. Jun. Supp.", "Burr.", "Ves. Jun.", "Bl.", "Ves."]
        grouped = re.compile(eng_rep._by_first_letter(
            [re.escape(name) for name in names]))
        for name in names:
            self.assertEqual(grouped.match(name + " 12")[0], name)
        self.assertIsNone(grouped.match("Wils. 12"))


class BluebookFormsTests(unittest.TestCase):
    """The Bluebook's own abbreviations (table T2, United Kingdom), where
    they part from CommonLII's: an article cites "Wellesley v. Duke of
    Beaufort, 2 Russ. & M. 639", never "Russ & My"."""

    def test_each_opens_the_case_cited(self):
        for text, spec, name in (
            ("Wellesley v. Duke of Beaufort, 2 Russ. & M. 639",
             "n:russmy:2:639", "Wellesley"),
            ("Hadley v. Baxendale, 9 Ex. 341", "n:exch:9:341", "Hadley"),
            ("Tomlin v. Mayor of Fordwich, 5 Ad. & El. 147", "n:ade:5:147",
             "Tomlin"),
            ("Blunt v. Morris, 2 Wm. Bl. 785", "n:blackw:2:785", "Blunt"),
            ("Hidson v. Barclay, 3 Hurl. & C. 361", "n:hc:3:361", "Hidson"),
            ("Pitt v. Wilks, 1 Cromp. & J. 388", "n:crj:1:388", "Pitt"),
            ("Doyle v. Dallas, 1 Mood. & R. 48", "n:mrob:1:48", "Doyle"),
            ("King v. Glover, 2 Bos. & P.N.R. 205", "n:bospulnr:2:205",
             "Glover"),
            # The new series, as the Bluebook writes it and closed up.
            ("Bilbee v. Railway Co., 18 C.B. (n.s.) 584", "n:cbns:18:584",
             "Bilbee"),
            ("Lockwood v. Levick, 8 C.B.N.S. 603", "n:cbns:8:603",
             "Lockwood"),
            # "t." for temp., in lower case.
            ("Rex v. Angell, Cas. t. Hard. 124", "n:casth:0:124", "Angell"),
            ("Conyers v. Abergavenny, West t. Hard. 513",
             "n:westthard:0:513", "Conyers"),
        ):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [spec])
                self.assertTrue(any(name in n for n in names(spec)))

    def test_ex_is_never_the_law_reports_exchequer(self):
        for text in ("Rylands v. Fletcher, L.R. 1 Ex. 265",
                     "Rylands v. Fletcher (1866) LR 1 Ex 265",
                     "Smith v. Jones, 2 Ex. D. 441"):
            with self.subTest(text=text):
                self.assertEqual(specs(text), [])

    def test_a_short_form_in_a_case_cited_in_full(self):
        text = ("Wellesley v. Duke of Beaufort, 2 Russ. & M. 639 (Ch. 1831). "
                "The Chancellor agreed.  Wellesley, 2 Russ. & M. at 655.")
        self.assertEqual(specs(text),
                         ["n:russmy:2:639", "n:russmy:2:639@655"])
        # Not a case the text never cites in full.
        self.assertEqual(specs("Wellesley, 2 Russ. & M. at 655."), [])


class ParallelCitationTests(unittest.TestCase):
    """A citation written beside the reprint's is the same case's report in
    the nominate series, and opens where the reprint's citation does — even
    in an abbreviation the nominate index lacks."""

    def test_an_abbreviation_the_index_lacks(self):
        text = ("Wellesley v. Duke of Beaufort [1831] 2 Russ. & Mylne 639, "
                "39 Eng. Rep. 538 (Ch).")
        (s1, e1, spec1), (_s2, _e2, spec2) = eng_rep.iter_cites(text)
        self.assertEqual((text[s1:e1], spec1),
                         ("2 Russ. & Mylne 639", "39:538"))
        self.assertEqual(spec2, "39:538")

    def test_short_forms_beside_each_other(self):
        text = ("Wellesley v. Duke of Beaufort, 2 Russ. & Mylne 639, 39 Eng. "
                "Rep. 538. Wellesley, 2 Russ. & Mylne at 655, 39 Eng. Rep. "
                "at 544.")
        self.assertEqual(specs(text),
                         ["39:538", "39:538", "39:538@544", "39:538@544"])

    def test_the_index_still_says_where_it_knows(self):
        # 6 Mod. is reprinted in 87 E.R.; the 90 E.R. cite beside it is
        # another report of the case, and each opens its own.
        self.assertEqual(
            specs("Holderstaffe v. Saunders (1703) 6 Mod. 16, 90 Eng. Rep. "
                  "974 (KB)"),
            ["n:mod:6:16", "90:974"])

    def test_the_bluebook_s_order(self):
        # The reprint first, the original report after it.
        self.assertEqual(
            specs("Hadley v. Baxendale (1854) 156 Eng. Rep. 145, 151; 9 "
                  "Exch. 341, 354."),
            ["156:145@151", "n:exch:9:341@354"])

    def test_after_one_only_a_reporter_of_the_nominate_reports(self):
        # The next authority of a string cite is no parallel citation.
        for text in ("Hadley v. Baxendale, 156 Eng. Rep. 145 (1854); 8 S.E.C. "
                     "893, 915.",
                     "156 Eng. Rep. 145; 12 Harv. L. Rev. 100."):
            with self.subTest(text=text):
                self.assertEqual(specs(text), ["156:145"])

    def test_never_an_american_reporter_or_a_signal(self):
        for text in ("See 10 Mass. 100, 156 Eng. Rep. 145.",
                     "Ibid.; 3 Wheat. 200, 156 Eng. Rep. 145.",
                     "Smith, 19 Pick. 234, 156 Eng. Rep. 145.",
                     "Cf. 156 Eng. Rep. 145; See 4 Bl. Comm. 80."):
            with self.subTest(text=text):
                self.assertEqual(specs(text), ["156:145"])

    def test_between_two_it_goes_with_the_second(self):
        # (Here the nominate index would place it anyway: this is the rule
        # as the browser extension, which has no index, applies it.)
        text = "156 Eng. Rep. 145; 9 Exch. 341, 39 Eng. Rep. 538."
        reprint = [(m.start(), m.end(), eng_rep.cite_spec(m))
                   for m in eng_rep.ER_CITE_RE.finditer(text)]
        self.assertEqual(
            [(text[s:e], spec)
             for s, e, spec in eng_rep.parallel_cites(text, reprint)],
            [("9 Exch. 341", "39:538")])

    def test_the_link_detector_opens_them_in_the_english_reports(self):
        # Footnote 176 of Bray, Prosecuting Contempt.
        text = "176 Wellesley, 2 Russ. & Mylne at 655, 39 Eng. Rep. at 544."
        self.assertEqual(
            [action for _s, _e, action in citations.detect_links(text)
             if action[0] != "idcite"],
            [("engrep", "39:538@544"), ("engrep", "39:538@544")])


class PinPageTests(unittest.TestCase):
    """The page a citation names travels with it."""

    def test_after_the_reprint_s_citation(self):
        self.assertEqual(
            specs("Hadley v. Baxendale (1854) 156 Eng. Rep. 145, 151"),
            ["156:145@151"])

    def test_after_the_original_report_s(self):
        self.assertEqual(specs("Hadley v. Baxendale, 9 Exch. 341, 354"),
                         ["n:exch:9:341@354"])

    def test_a_short_form_opens_the_case_the_page_is_in(self):
        self.assertEqual(specs("156 Eng. Rep., at 151"), ["156:145@151"])
        self.assertEqual(specs("156 Eng.Rep. at 151"), ["156:145@151"])

    def test_a_short_form_prefers_the_case_the_text_cites(self):
        # 152 is where the case after Hadley begins; Hadley runs onto it.
        after = eng_rep.lookup_nearest(156, 152)[0].page
        self.assertEqual(after, 152)
        self.assertEqual(
            specs("Hadley v. Baxendale, 156 Eng. Rep. 145. Later: 156 Eng. "
                  "Rep., at 152.")[-1],
            "156:145@152")

    def test_the_reprint_cited_as_eng_rep_r(self):
        self.assertEqual(specs("100 Eng.Rep.R. 359"), ["100:359"])

    def test_resolution_ignores_the_pin(self):
        self.assertEqual(names("156:145@151"), names("156:145"))
        self.assertEqual(eng_rep.parse_spec("156:145@151"), (156, 145))
        self.assertEqual(eng_rep.split_pin("n:exch:9:341@354"),
                         ("n:exch:9:341", "354"))

    def test_the_link_detector_carries_it(self):
        text = "Hadley v. Baxendale, 9 Exch. 341, 354, 156 Eng. Rep. 145, 151."
        self.assertEqual(
            [action for _s, _e, action in citations.detect_links(text)],
            [("engrep", "n:exch:9:341@354"), ("engrep", "156:145@151")])


def _pdf(page_texts):
    """A minimal PDF whose pages carry *page_texts* in its text layer — what
    pdfium reads off a scan's OCR layer."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in page_texts:
        stream = b"BT /F1 12 Tf 72 700 Td (" + text.encode() + b") Tj ET"
        objects.append(None)
        kids.append(len(objects))
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream"
                       % (len(stream), stream))
        objects[kids[-1] - 1] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>"
            % (kids[-1] + 1))
    objects[1] = (b"<< /Type /Pages /Kids [%s] /Count %d >>"
                  % (b" ".join(b"%d 0 R" % k for k in kids), len(kids)))
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref))
    return bytes(out)


class ScanPageTests(unittest.TestCase):
    """Which page of a case's scan a pin names."""

    # A case beginning at page 145 of the reprint and at page 341 of the
    # original report, whose margins mark 342, 343, 346 and 348.
    SCAN = _pdf(["145 HADLEY v. BAXENDALE [341] [1896]",
                 "146 9 EXCH. 342. [342] [343]",
                 "147 [346]",
                 "148",
                 "149 [348]"])

    def test_a_page_of_the_reprint(self):
        self.assertEqual(eng_rep_pdf.pin_page(self.SCAN, 145, "147"), 2)
        self.assertIsNone(eng_rep_pdf.pin_page(self.SCAN, 145, "150"))

    def test_a_page_of_the_original_by_its_mark(self):
        self.assertEqual(
            eng_rep_pdf.pin_page(self.SCAN, 145, "343", nominate=True), 1)

    def test_between_the_marks_the_scan_kept(self):
        # 347 is unmarked: between 346 (page 2) and 348 (page 4).
        self.assertEqual(
            eng_rep_pdf.pin_page(self.SCAN, 145, "347", nominate=True), 3)

    def test_nowhere_near_a_mark(self):
        # "[1896]", a year in brackets, is no mark for page 1895.
        self.assertIsNone(
            eng_rep_pdf.pin_page(self.SCAN, 145, "1895", nominate=True))


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class ViewerTests(unittest.TestCase):

    def test_a_pinned_citation_opens_at_its_page(self):
        with mock.patch.object(eng_rep_window, "EngRepPdfWindow") as window:
            eng_rep_window.open_eng_rep(None, "n:exch:9:341@354")
        case = window.call_args.args[1]
        self.assertIn("Baxendale", case.name)
        self.assertEqual(window.call_args.kwargs["pin"], "354")
        self.assertTrue(window.call_args.kwargs["nominate"])

    def test_the_viewer_turns_to_it(self):
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._pin, win._float, win._pane = "151", mock.Mock(), None
        win._win = mock.Mock()
        win._win.after.side_effect = lambda _ms, fn: fn()
        win._say = mock.Mock()
        win._turn_to_pin(6)
        win._float.scroll_to_page.assert_called_once_with(6)
        win._turn_to_pin(None)
        self.assertIn("isn't marked", win._say.call_args.args[0])

    def test_a_refused_clearance_reaches_the_panel(self):
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._case = mock.Mock(year=1854, num=296, web_url="https://c/296.html")
        win._status_var, win._watch = mock.Mock(), None
        win._post = lambda fn, *args: fn(*args)
        win._need_clearance = mock.Mock()
        ua = eng_rep_pdf._user_agent_for("157")

        class Inline:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch.object(gui.threading, "Thread", Inline), \
                mock.patch.object(eng_rep_pdf, "fetch_pdf", side_effect=
                                  eng_rep_pdf.CloudflareChallenge(
                                      "https://c/296.html", ua, "Firefox")):
            win._fetch()
        win._need_clearance.assert_called_once_with(
            "https://c/296.html", ua, "Firefox")

    def test_passing_the_check_in_firefox_loads_the_scan(self):
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._win = mock.Mock()
        win._post = lambda fn, *args: fn(*args)
        win._say = mock.Mock()
        retry = mock.Mock()

        class Inline:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                self.target()

        marks = iter([("old",), ("old",), ("new",)])
        with mock.patch.object(gui.threading, "Thread", Inline), \
                mock.patch("time.sleep"), \
                mock.patch.object(eng_rep_pdf, "clearance_mark",
                                  side_effect=lambda: next(marks)):
            win._watch_for_clearance(retry)
        retry.assert_called_once_with()

    def test_but_not_once_the_panel_is_gone(self):
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._win = mock.Mock()
        win._post = lambda fn, *args: fn(*args)
        win._say = mock.Mock()
        retry = mock.Mock()

        class Inline:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                win._clearance_watch = None   # the reader clicked Retry
                self.target()

        with mock.patch.object(gui.threading, "Thread", Inline), \
                mock.patch("time.sleep"), \
                mock.patch.object(eng_rep_pdf, "clearance_mark",
                                  side_effect=[("old",), ("new",)]):
            win._watch_for_clearance(retry)
        retry.assert_not_called()


def _buttons(widget) -> dict:
    found = {}
    for child in widget.winfo_children():
        if isinstance(child, ttk.Button):
            found[str(child.cget("text"))] = child
        found.update(_buttons(child))
    return found


def _labels(widget) -> list:
    out = []
    for child in widget.winfo_children():
        if isinstance(child, ttk.Label):
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


@unittest.skipUnless(_display_available(), "needs a display for Tk")
class PanelTests(unittest.TestCase):
    """The CloudFlare panel itself, drawn by Tk: the reader's choice."""

    WEB = "https://www.commonlii.org/uk/cases/EngR/1854/296.html"

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._case = mock.Mock(web_url=self.WEB)
        win._body = ttk.Frame(self.root)
        win._win, win._status_var = mock.Mock(), mock.Mock()
        win._reveal = mock.Mock()
        win._watch_for_clearance = mock.Mock()
        win._fetch = mock.Mock()
        self.win = win
        # Firefox here, and no extension, unless a test says otherwise; no
        # built-in browser; every browser turned on, in the default order.
        for name, value in (("firefox_available", True),
                            ("extension_browsers", []),
                            ("builtin_available", False)):
            p = mock.patch.object(eng_rep_pdf, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(eng_rep_window, "eng_rep_routes",
                              return_value=eng_rep_pdf.ROUTES)
        p.start()
        self.addCleanup(p.stop)

    CHROME = eng_rep_pdf.ExtensionBrowser("Chrome", r"C:\chrome.exe",
                                          "Default", 2.0)

    def _with_extension(self, *browsers):
        """The GetCases extension in *browsers*, and the app listening."""
        self.win._app = mock.Mock(
            browser_clicks=mock.Mock(bridge=mock.Mock(bound=True)))
        p = mock.patch.object(eng_rep_pdf, "extension_browsers",
                              return_value=list(browsers))
        p.start()
        self.addCleanup(p.stop)

    def test_it_offers_firefox_retry_and_the_browser(self):
        self.win._need_clearance(self.WEB)
        self.win._status_var.set.assert_called_with(
            "CommonLII needs a CloudFlare check.")
        self.assertTrue(_labels(self.win._body)[0].startswith(
            "CommonLII is behind a CloudFlare check.\n\nTo view this scan in the app"))
        buttons = _buttons(self.win._body)
        self.assertEqual(sorted(buttons),
                         ["Open in Firefox", "Open in browser instead", "Retry"])
        self.win._watch_for_clearance.assert_called_once()

        with mock.patch.object(eng_rep_pdf, "open_in_firefox",
                               return_value=True) as firefox:
            buttons["Open in Firefox"].invoke()
        firefox.assert_called_once_with(self.WEB)
        self.win._status_var.set.assert_called_with(
            "Pass the check in Firefox — the scan loads here then.")

        with mock.patch.object(eng_rep_pdf, "open_in_browser") as browser:
            buttons["Open in browser instead"].invoke()
        browser.assert_called_once_with(self.WEB)
        self.win._win.destroy.assert_called_once_with()

    def test_retry_fetches_again(self):
        self.win._need_clearance(self.WEB)
        _buttons(self.win._body)["Retry"].invoke()
        self.win._fetch.assert_called_once_with()

    def test_a_clearance_refused_asks_for_the_check_again(self):
        # Whatever Firefox's version: the scans load from Firefox 156 though
        # curl_cffi imitates 147 (Sept 2026), so a gap explains no refusal.
        self.win._need_clearance(self.WEB, eng_rep_pdf._user_agent_for("157"))
        text = _labels(self.win._body)[0]
        self.assertIn("pass the check again in Firefox", text)
        self.assertNotIn("curl_cffi", text)

    def test_it_offers_the_browser_with_the_extension_first(self):
        edge = eng_rep_pdf.ExtensionBrowser("Edge", r"C:\msedge.exe",
                                            "Profile 1", 1.0)
        old_chrome = self.CHROME._replace(profile="Profile 2", used=0.5)
        self._with_extension(self.CHROME, edge, old_chrome)
        self.win._need_clearance(self.WEB)
        self.assertIn("click “Open in Chrome” (or “Open in Edge” or "
                      "“Open in Firefox”)", _labels(self.win._body)[0])
        buttons = _buttons(self.win._body)
        # One button a browser: its profile used last.
        self.assertEqual(list(buttons), ["Open in Chrome", "Open in Edge",
                                         "Open in Firefox", "Retry",
                                         "Open in browser instead"])
        with mock.patch.object(eng_rep_pdf, "open_in_extension_browser",
                               return_value=True) as launch:
            buttons["Open in Chrome"].invoke()
        # As an errand, through the app's bridge: out of sight until the
        # check wants the reader.
        launch.assert_called_once_with(
            self.WEB, self.CHROME, self.win._app.browser_clicks.bridge,
            mock.ANY)
        self.win._status_var.set.assert_called_with(
            "Passing the check in Chrome, out of sight — the scan loads here "
            "then (if the check wants you, Chrome comes to the front).")

    def test_the_status_follows_the_page_out_of_sight(self):
        self._with_extension(self.CHROME)
        self.win._need_clearance(self.WEB)
        with mock.patch.object(eng_rep_pdf, "open_in_extension_browser",
                               return_value=True) as launch:
            _buttons(self.win._body)["Open in Chrome"].invoke()
        said = launch.call_args.args[3]
        posted = []
        with mock.patch.object(self.win, "_post",
                               side_effect=lambda fn, *a: posted.append(a)):
            said("opened")
            said("shown")
            said("closed")
        self.assertEqual(posted, [
            ("Pass the check in Chrome — the scan loads here then.",),
            ("The page in Chrome was closed before the check was passed.",)])

    def test_without_firefox_the_extension_is_the_way(self):
        self._with_extension(self.CHROME)
        with mock.patch.object(eng_rep_pdf, "firefox_available",
                               return_value=False):
            self.win._need_clearance(self.WEB)
        self.assertEqual(sorted(_buttons(self.win._body)),
                         ["Open in Chrome", "Open in browser instead", "Retry"])

    def test_not_while_the_app_isnt_listening_for_the_extension(self):
        # Settings ▸ Open Citations Clicked in Chrome Here is off: a check
        # passed in Chrome would never reach the app.
        self._with_extension(self.CHROME)
        self.win._app.browser_clicks.bridge = None
        self.win._need_clearance(self.WEB)
        self.assertNotIn("Open in Chrome", _buttons(self.win._body))
        self.assertIn("turn on Settings ▸ Open Citations Clicked in Chrome "
                      "Here", _labels(self.win._body)[0])

    def test_a_refused_clearance_from_chrome_names_chrome(self):
        self._with_extension(self.CHROME)
        self.win._need_clearance(self.WEB, "Mozilla/5.0 … Chrome/155.0.0.0",
                                 "Chrome")
        text = _labels(self.win._body)[0]
        self.assertIn("the clearance Chrome handed over", text)
        self.assertIn("pass the check again in Chrome, or in Firefox.", text)


if __name__ == "__main__":
    unittest.main()
