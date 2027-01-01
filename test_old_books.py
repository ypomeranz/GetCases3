"""Blackstone, Hale, the State Trials and the other old books: read as
opinions cite them, found in the shipped index of the Internet Archive's
scans, and opened there at the cited page.

The citations are from Crawford v. Washington, 541 U.S. 36 (2004), and other
opinions.  The leaves are those the pages were seen on: Raleigh asks that "my
accuser come face to face" at columns 15 and 16 of the second volume of the
State Trials, and Blackstone says that the open examination of witnesses "is
much more conducive to the clearing up of truth" at page 373 of his third.
"""

import json
import unittest
import webbrowser
from types import SimpleNamespace
from unittest.mock import Mock, patch

import brief_compiler
import browser_bridge
import browser_clicks
import browser_links
import citation_opener
import citations
import old_acts
import old_books as ob
import open_links
from citation_reader import CitationReader
from saved_documents import SavedDocuments

CRAWFORD = (
    "See 3 W. Blackstone, Commentaries on the Laws of England 373–374 (1768). "
    "“Let Cobham be here, let him speak it.” Raleigh’s Case, 2 How. St. Tr. 1, "
    "15-16, 24 (1603). One of Raleigh’s trial judges later lamented it. 1 D. "
    "Jardine, Criminal Trials 520 (1832). See Lord Morley’s Case, 6 How. St. "
    "Tr. 769, 770-771 (H. L. 1666). See 2 M. Hale, Pleas of the Crown 284 "
    "(1736). By 1791, see 1 Hale, supra, at 585; 2 W. Hawkins, Pleas of the "
    "Crown, ch. 46, § 3, pp. 603-604 (T. Leach 6th ed. 1787).")


def read(text):
    return [(text[s:e], ob.spec_label(spec)) for s, e, spec in ob.iter_cites(text)]


def leaf(text):
    """Where the one citation in *text* opens: its scan and leaf."""
    (_s, _e, spec), = ob.iter_cites(text)
    scan, _, n = ob.page_url(spec).partition("/details/")[2].partition("/page/n")
    return scan, int(n)


class DetectionTests(unittest.TestCase):
    def test_crawford(self):
        self.assertEqual(read(CRAWFORD), [
            ("3 W. Blackstone, Commentaries on the Laws of England 373–374",
             "3 W. Blackstone, Commentaries 373"),
            ("2 How. St. Tr. 1, 15-16", "2 How. St. Tr. 1, 15"),
            ("24", "2 How. St. Tr. 1, 24"),
            ("1 D. Jardine, Criminal Trials 520", "1 D. Jardine, Criminal Trials 520"),
            ("6 How. St. Tr. 769, 770-771", "6 How. St. Tr. 769, 770"),
            ("2 M. Hale, Pleas of the Crown 284",
             "2 M. Hale, Pleas of the Crown 284"),
            ("1 Hale, supra, at 585", "1 M. Hale, Pleas of the Crown 585"),
            ("2 W. Hawkins, Pleas of the Crown, ch. 46, § 3, pp. 603-604",
             "2 W. Hawkins, Pleas of the Crown 603"),
        ])

    def test_each_book_as_the_courts_have_cited_it(self):
        for cite, label in {
            "4 Bl. Comm. 150": "4 W. Blackstone, Commentaries *150",
            "4 W. Blackstone, Commentaries *150-51":
                "4 W. Blackstone, Commentaries *150",
            "2 Kent, Comm. 597": "2 J. Kent, Commentaries on American Law *597",
            "Co. Litt. 155b": "E. Coke, Commentary upon Littleton 155b",
            "1 Inst. 36 b": "E. Coke, Commentary upon Littleton 36b",
            "3 Inst. 214": "3 E. Coke, Institutes of the Laws of England 214",
            "1 Hale P. C. 585": "1 M. Hale, Pleas of the Crown 585",
            "2 Hawk. P. C. 434 (1787)": "2 W. Hawkins, Pleas of the Crown 434",
            "1 East, P. C. 469": "1 E. East, Pleas of the Crown 469",
            "1 J. Stephen, A History of the Criminal Law of England 193":
                "1 J. Stephen, History of the Criminal Law of England 193",
            "3 Elliot's Debates 533":
                "3 J. Elliot, Debates on the Federal Constitution 533",
            "2 Farrand 348": "2 Records of the Federal Convention of 1787, at 348",
            "19 Howell's State Trials 1029": "19 How. St. Tr. 1029",
        }.items():
            self.assertEqual([label], [said for _t, said in read(f"See {cite}.")],
                             cite)

    def test_a_white_space_in_a_citation_is_part_of_it(self):
        text = "see 2  How. St.\n Tr. 1,  15 (1603)"
        self.assertEqual(read(text), [("2  How. St.\n Tr. 1,  15",
                                       "2 How. St. Tr. 1, 15")])

    def test_a_word_parted_at_the_end_of_a_line(self):
        text = "see 1 J. Kent, Com- mentaries on Amer\u00ad ican Law 439 (1826)"
        self.assertEqual(read(text), [(text[4:-7],
                                       "1 J. Kent, Commentaries on American Law 439")])

    def test_a_short_form_is_of_the_trial_cited_before(self):
        text = "2 How. St. Tr. 1, 15 (1603). And see 2 How. St. Tr., at 24."
        self.assertEqual(read(text)[1],
                         ("2 How. St. Tr., at 24", "2 How. St. Tr. 1, 24"))

    def test_what_is_not_one_of_them_is_left_alone(self):
        for text in ("1 Hale, supra, at 585",           # not cited before
                     "4 Blackstone, supra note 25. 1 U.S. 5",
                     "1 M. Hale, History of the Pleas of the Crown (1736); 2",
                     "1 Hawk. P. C. c. 39, § 8",        # no page
                     "2 East 485", "1 H. Bl. 123", "3 Blackf. 275",
                     "Inv. Co. Inst. v. Camp, 401 U.S. 617",
                     "4 Farrand 123", "40 How. St. Tr. 5",
                     "4 St. Tr. 5",                     # an older edition's
                     "9 Bl. Com. 5", "Co. Litt. 900"):
            self.assertEqual(read(text), [], text)

    def test_the_edition_is_the_one_cited(self):
        """Hawkins is paged anew by his editors, and the first edition of
        Blackstone is not paged as those that star it."""
        self.assertIn("1787_2", leaf("2 W. Hawkins, Pleas of the Crown 434 (6th ed. 1787)")[0])
        self.assertEqual(leaf("2 W. Hawkins, Pleas of the Crown 434 (8th ed. 1824)")[0],
                         "10563571bsb")
        self.assertEqual(read("2 W. Hawkins, Pleas of the Crown 434"), [])
        self.assertEqual(leaf("1 W. Blackstone, Commentaries 130 (1765)")[0],
                         "10518705bsb")
        self.assertEqual(leaf("1 W. Blackstone, Commentaries *130")[0],
                         "10725310bsb")
        # The first edition of Kent's second volume, which Google Books has.
        text = "2 J. Kent, Commentaries on American Law 275–276 (1827)"
        (_s, _e, spec), = ob.iter_cites(text)
        self.assertEqual(ob.page_url(spec), "https://books.google.com/books"
                                            "?id=_PFBAAAAYAAJ&pg=PA275")
        self.assertEqual(ob.held_by(spec), "Google Books")

    def test_tucker_s_own_appendix_to_blackstone_is_at_hathitrust(self):
        for text, page in (
                ("1 St. George Tucker, Blackstone's Commentaries, App. 357 (1803)", 357),
                ("1 W. Blackstone, Commentaries, Appendix 213 (S. Tucker ed. 1803)", 213),
                ("1 Blackstone’s Commentaries, Editor’s App. 300 (S. Tucker ed. 1803)", 300),
                ("1 Blackstone Commentaries (Tucker ed. 1803), App. 299", 299),
                ("1 Tucker, Blackstone's Commentaries (1803), 297-299 (editor's appendix)",
                 297),
                ("1 Tucker's Blackstone, Appendix, 341", 341),
                ("Tucker's Blackstone, vol. 1, Appendix, 422", 422),
                ("1 Tucker's Bl. Comm. Part 1. App. D. p. 154", 154),
                ("21 Tucker's Bl. Com. part 1. Appx. 180", 180),
                ("St. George Tucker, Appendix, 1 Blackstone (Tucker ed. 1803) 315", 315),
                ("42 Tuck. Black. part 1st. Appen. D. p. 251", 251)):
            with self.subTest(text):
                (_s, _e, spec), = ob.iter_cites(text)
                self.assertEqual(ob.page_url(spec),
                                 "https://babel.hathitrust.org/cgi/pt"
                                 f"?id=mdp.35112203968351&seq={page + 166}")
                self.assertEqual(ob.held_by(spec), "HathiTrust")
        self.assertEqual(ob.spec_label(spec),
                         "1 St. G. Tucker, Blackstone's Commentaries app. 251 (1803)")

    def test_but_not_the_pages_of_blackstone_in_it(self):
        for text in ("1 Tucker's Blackstone, 145",
                     "2 Tucker's Blackstone, App. 53",
                     "1 Tuck. Bl. part 2, App. 96",
                     "1 W. Blackstone, Commentaries, App. 20 (Cooley ed. 1871)",
                     "1 Blackstone's Commentaries, App. 20"):
            with self.subTest(text):
                self.assertNotIn("tuckbl", str(ob.iter_cites(text)))

    def test_a_citation_with_no_year_is_to_the_edition_cited_before(self):
        text = ("1 W. Blackstone, Commentaries 130 (1765). And 1 Blackstone 134; "
                "but 1 Blackstone *134.")
        self.assertEqual([json.loads(s).get("ed", "*") for _a, _b, s in
                          ob.iter_cites(text)], ["1765-1769", "1765-1769", "*"])


    def test_a_section_is_of_every_edition(self):
        self.assertEqual(read(
            "3 J. Wigmore, Evidence § 1397, p. 104 (2d ed. 1923); 5 Wigmore, supra, "
            "§ 1364, at 23; Wigm. Ev. (3d ed.), §§ 793, 795; 1 Greenl. Ev. sec. 82; "
            "1 Greenleaf on Evidence, 12th ed., § 275, p. 312."), [
            ("3 J. Wigmore, Evidence § 1397", "J. Wigmore, Evidence § 1397 (1st ed. 1904)"),
            ("5 Wigmore, supra, § 1364", "J. Wigmore, Evidence § 1364 (1st ed. 1904)"),
            ("Wigm. Ev. (3d ed.), §§ 793", "J. Wigmore, Evidence § 793 (1st ed. 1904)"),
            ("795", "J. Wigmore, Evidence § 795 (1st ed. 1904)"),
            ("1 Greenl. Ev. sec. 82", "1 S. Greenleaf, Evidence § 82"),
            ("1 Greenleaf on Evidence, 12th ed., § 275", "1 S. Greenleaf, Evidence § 275")])
        self.assertEqual(read("The New Wigmore § 4.10.1; The New Wigmore § 411"), [])

    def test_story_s_books_are_told_apart(self):
        for text, label in (
                ("Story on Bailments, § 545", "Bailments § 545"),
                ("2 Story's Eq. Jur. § 1422", "Equity Jurisprudence § 1422"),
                ("Story, Eq. Pl. § 72", "Equity Pleadings § 72"),
                ("J. Story, Commentaries on the Conflict of Laws § 586",
                 "Conflict of Laws § 586"),
                ("Story, Agency, § 470", "Agency § 470"),
                ("Story on Promissory Notes, § 186", "Promissory Notes § 186"),
                ("Story on Bills of Exchange, § 176", "Bills of Exchange § 176"),
                ("Story on Partnership, § 90", "Partnership § 90")):
            self.assertEqual(read(text), [(text, "J. Story, " + label)])
        # The fourteenth edition on equity has sections of its own.
        name = "J. Story, Equity Jurisprudence § "
        self.assertEqual([label for _s, label in read(
            "2 Story's Equity Jurisprudence §§ 580-602, at 1-17 (14th ed. 1918); "
            "Story, supra, § 591; Story, Eq. Jur. § 591 (13th ed. 1886)")],
            [name + "580 (1918)", name + "591 (1918)", name + "591"])
        self.assertNotEqual(leaf("Story, Equity Jurisprudence § 591 (14th ed. 1918)"),
                            leaf("Story, Equity Jurisprudence § 591"))
        # A case in his reports.
        self.assertEqual(read("In re Babcock, 3 Story 393, 399 (1844); 2 Story, 188; "
                              "1 Story's Laws 59"), [])

    def test_story_on_the_constitution_is_by_the_edition(self):
        name = "J. Story, Commentaries on the Constitution "
        of = "J. Story, Commentaries on the Constitution of the United States "
        for text, label in (
                (f"3 {of}§ 1783 (1833)", name + "§ 1783 (1833)"),
                (f"2 {of}§ 1788 (5th ed. 1891)", name + "§ 1788 (1851-1891)"),
                (f"3 {of}662 (1833)", "3 " + name + "662 (1833)"),
                (f"1 {of}462 (5th ed. 1891)", "1 " + name + "462 (1891)"),
                # By the volume: three in the first edition, and then two.
                ("3 Story § 1890", name + "§ 1890 (1833)"),
                ("2 Story on the Constitution, § 1791", name + "§ 1791 (1851-1891)"),
                ("2 Story Const. § 600", name + "§ 600 (1833)"),
                # Or the same in them all.
                ("Story on the Constitution, § 208", name + "§ 208 (1833)")):
            self.assertEqual([found[1] for found in read(text)], [label], text)
        for text in ("Story on the Constitution, § 1555", f"{of}§ 497 (abr. ed. 1833)",
                     f"{of}§ 497, p. 354 (1833) (abridged version)",
                     f"{of}§ 991, p. 701 (R. Rotunda & J. Nowak eds. 1987)"):
            self.assertEqual(read(text), [], text)

    def test_story_alone_is_the_one_last_cited(self):
        self.assertEqual([label for _s, label in read(
            "J. Story, Commentaries on the Constitution § 1555 (1833). Story § 1563. "
            "Story on Bailments § 20. Story, supra, at § 25.")], [
            "J. Story, Commentaries on the Constitution § 1555 (1833)",
            "J. Story, Commentaries on the Constitution § 1563 (1833)",
            "J. Story, Bailments § 20", "J. Story, Bailments § 25"])
        self.assertEqual(read("Story § 1563."), [])

    def test_the_federalist_is_by_number(self):
        for text, numbers in (
                ("The Federalist No. 78, p. 465 (C. Rossiter ed. 1961)", [78]),
                ("THE FEDERALIST NO. 44", [44]), ("Federalist No. LXXVIII", [78]),
                ("The Federalist Papers, No. 70", [70]),
                ("No. 57 of The Federalist", [57]),
                ("The Federalist Nos. 10, 51 (J. Madison)", [10, 51]),
                ("Anti-Federalist No. 84", []), ("The Federalist No. 86", []),
                ("The Federalist 72 (J. Cooke ed. 1961)", [])):
            self.assertEqual([label for _s, label in read(text)],
                             [f"The Federalist No. {n}" for n in numbers], text)
        for number, opens in ((1, 50), (18, 149), (44, 324), (57, 402), (85, 591)):
            self.assertEqual(leaf(f"The Federalist No. {number}"),
                             ("federalistcommen00lodguoft", opens))

    def test_the_founding_s_books(self):
        for text, label in (
                ("5 F. Thorpe, Federal and State Constitutions, Colonial Charters, and "
                 "Other Organic Laws 3084 (1909)",
                 "5 F. Thorpe, Federal and State Constitutions 3084"),
                ("6 Thorpe 3257", "6 F. Thorpe, Federal and State Constitutions 3257"),
                ("3 Federal and State Constitutions 1893 (F. Thorpe ed. 1909)",
                 "3 F. Thorpe, Federal and State Constitutions 1893"),
                ("2 Poore 1409", "2 B. Poore, Federal and State Constitutions 1409"),
                ("18 Journals of the Continental Congress 1774-1789, p. 1157 (1910)",
                 "18 Journals of the Continental Congress 1157"),
                ("12 W. Hening, Statutes at Large 84 (1823)",
                 "12 Hening's Statutes at Large (Va.) 84"),
                ("9 The Statutes at Large; Being a Collection of all the Laws of Virginia "
                 "281-82 (William Waller Hening ed., 1821)",
                 "9 Hening's Statutes at Large (Va.) 281"),
                ("W. Rawle, A View of the Constitution of the United States of America "
                 "125-126 (2d ed. 1829)", "W. Rawle, View of the Constitution 125 (1829)"),
                ("1 H. Tucker, Commentaries on the Laws of Virginia 57-58 (1836)",
                 "1 H. Tucker, Commentaries on the Laws of Virginia 57"),
                ("2 Tucker, Constitution of the United States, 675",
                 "2 J. Tucker, Constitution of the United States 675"),
                ("3 B. Wilson, Works of the Honourable James Wilson 79 (1804)",
                 "3 Works of James Wilson 79 (1804)"),
                ("VI Writings of James Madison 383 (G. Hunt ed. 1906)",
                 "6 Writings of James Madison 383"),
                ("10 Works of John Adams 248 (C. Adams ed. 1856)",
                 "10 Works of John Adams 248"),
                ("Vattel, b. 1, ch. 20, s. 244",
                 "E. de Vattel, The Law of Nations, bk. 1, § 244"),
                ("3 E. de Vattel, Law of Nations § 149",
                 "E. de Vattel, The Law of Nations, bk. 3, § 149")):
            self.assertEqual([found[1] for found in read(text)], [label], text)
        for text in ("4 Letters and Other Writings of James Madison 184 (1867)",
                     "1 Works of James Wilson 421 (R. McCloskey ed. 1967)",
                     "2 Collected Works of James Wilson 1138 (2007)",
                     "3 Hening's Statutes 358", "5 Serg. & Rawle 62",
                     "1 Statutes at Large of Virginia 127 (S. Shepherd ed. 1835)",
                     "3 E. de Vattel, The Law of Nations § 265 (C. Fenwick transl. 1916)"):
            self.assertEqual(read(text), [], text)

    def test_vattel_s_headings_in_the_margin_were_read(self):
        # "The natives, or natural-born citizens".
        for section, at in ((210, 183), (212, 184), (213, 184), (215, 184)):
            self.assertEqual(leaf(f"Vattel, Law of Nations, bk. 1, ch. 19, § {section}"),
                             ("lawofnationsorpr0003edev", at))

    def test_the_common_law_s_histories(self):
        for text, label in (
                ("2 F. Pollock & F. Maitland, The History of English Law 513-515 (2d ed. 1909)",
                 "2 F. Pollock & F. Maitland, History of English Law 513"),
                ("2 Pollock & Maitland 554 (1895)",
                 "2 F. Pollock & F. Maitland, History of English Law 554 (1895)"),
                ("9 W. Holdsworth, A History of English Law 111-12 (1926)",
                 "9 W. Holdsworth, History of English Law 111"),
                ("M. Foster, Crown Law 255 (1762)", "M. Foster, Crown Law 255"),
                ("O. Holmes, The Common Law 58 (1881)", "O. W. Holmes, The Common Law 58"),
                ("J. Thayer, A Preliminary Treatise on Evidence at the Common Law 60 (1898)",
                 "J. Thayer, Preliminary Treatise on Evidence 60"),
                ("W. Winthrop, Military Law and Precedents 961 (reprint 2d ed. 1920)",
                 "W. Winthrop, Military Law and Precedents 961 (2d ed. 1920)"),
                ("3 J. Pomeroy, Equity Jurisprudence § 1349, pp. 380-381 (1883)",
                 "J. Pomeroy, Equity Jurisprudence § 1349")):
            self.assertEqual([found[1] for found in read(text)], [label], text)
        # Editions with other pages.
        for text in ("1 W. Holdsworth, History of English Law 108 (7th ed. 1956)",
                     "1 Holdsworth, History of English Law 404",
                     "9 W. Holdsworth, History of English Law 114 (2d ed. 1938)",
                     "O. Holmes, The Common Law 10-13 (M. Howe ed. 1963)",
                     "Winthrop, Military Law and Precedents (2d ed. 1896), 144; Reprint (1920)"):
            self.assertEqual(read(text), [], text)

    def test_every_book_has_its_words(self):
        self.assertEqual(set(ob._WORDS), set(ob.WORKS) - {"act"})

    def test_cooley_is_by_the_edition(self):
        name = "T. Cooley, Constitutional Limitations "
        self.assertEqual([label for _s, label in read(
            f"{name}*318. {name}596 (6th ed. 1890). Cooley, supra, at 600. "
            "Cooley's Const. Lim. (7th Ed.), p. 444.")],
            [name + "*318", name + "596 (1890)", name + "600 (1890)",
             name + "444 (1903)"])
        # No scan of the eighth.
        self.assertEqual(read("1 T. Cooley, Constitutional Limitations 647 (8th ed. "
                              "1927). Cooley, Const. Lim. (8th ed.) 647."), [])

    def test_a_history_by_the_edition(self):
        name = "M. Hale, History of the Common Law of England "
        self.assertEqual(read(f"{name}343 (6th ed. 1820)")[0][1], name + "343 (1820)")
        self.assertEqual(read(f"{name}163 (C. Gray ed. 1971)"), [])


class ActTests(unittest.TestCase):
    def test_the_forms_of_a_statute(self):
        for text, label in (
                ("13 Eliz. c. 5", "13 Eliz., c. 5"),
                ("31 Car. II, ch. 2", "31 Car. 2, c. 2"),
                ("29 Charles 2, c. 3", "29 Car. 2, c. 3"),
                ("1 Wm. & Mary, 2d Sess., ch. 2", "1 W. & M., stat. 2, c. 2"),
                ("1 W. & M., ch. 2", "1 W. & M., stat. 2, c. 2"),
                ("25 Edw. 3, st. 5, c. 2", "25 Edw. 3, stat. 5, c. 2"),
                ("14 Car. 2 c. 3", "13 & 14 Car. 2, c. 3"),
                ("7 Will. 3, c. 3", "7 & 8 Will. 3, c. 3"),
                ("8 Anne, ch. 19", "8 Ann., c. 19"),
                ("27 H. 8, c. 10", "27 Hen. 8, c. 10")):
            self.assertEqual(read(text), [(text, label)])
        self.assertEqual(read("1 & 2 Phil. & M., c. 13 (1554), and 2 & 3 id., c. 10 "
                              "(1555)."),
                         [("1 & 2 Phil. & M., c. 13", "1 & 2 Phil. & M., c. 13"),
                          ("2 & 3 id., c. 10", "2 & 3 Phil. & M., c. 10")])

    def test_one_typed(self):
        for text in ("13 Eliz. c. 5", "29 Car. 2, c. 3, § 4", "1 Greenl. Ev. § 99",
                     "5 Wigmore, Evidence § 1364", "1 Statutes of the Realm 110"):
            self.assertEqual(ob.parse_query(text)[0], "book", text)

    def test_what_is_not_one(self):
        for text in ("5 & 6 Eliz. 2, c. 11", "6 & 7 Will. 4, c. 114", "3 Edw. 7, c. 38",
                     "11 & 12 Vict., c. 42", "10 Geo. 3 c. 28, at 13 (Va.)",
                     "6 Edw. I, c. 1 (1275)", "Mass. Gen. Laws Ann., ch. 278",
                     "13 Eliz. c. 99", "5 Geo. L. J. c. 2"):
            self.assertEqual(read(text), [], text)

    def test_acts_are_where_they_were_seen(self):
        for text, scan, n in (
                ("13 Eliz. c. 5", "statutesatlargef02grea", 637),
                ("21 Jac. 1, c. 3", "statutesatlargef03grea", 138),
                ("1 W. & M., Sess. 2, c. 2", "statutesatlargef03grea", 359),
                ("8 Anne, c. 19", "statutesatlargef04grea", 468),
                ("9 Geo. 1, c. 22", "statutesatlargef05grea", 504)):
            self.assertEqual(leaf(text), (scan, n))
        self.assertEqual(leaf("1 Statutes of the Realm 110"),
                         ("statutes-of-the-realm-v-1-1101-1377", 285))

    def test_every_act_has_a_session_with_a_name(self):
        for work, number in ob._index():
            if work == "act":
                self.assertRegex(old_acts.label(number), r"^\d+( & \d+)? [A-Z]")


class IndexTests(unittest.TestCase):
    def test_pages_are_where_they_were_seen(self):
        self.assertEqual(leaf("2 How. St. Tr. 15"), ("acompletecollec23howegoog", 20))
        self.assertEqual(leaf("2 How. St. Tr. 16"), ("acompletecollec23howegoog", 20))
        self.assertEqual(leaf("3 Bl. Com. 373 (1768)"), ("10518707bsb", 386))
        self.assertEqual(leaf("1 J. Stephen, History of the Criminal Law of "
                              "England 326"), ("cu31924069583767", 349))

    def test_every_volume_is_there(self):
        held = {}
        for work, vol in ob._index():
            if work == "act":
                continue
            held.setdefault(work, set()).add(vol)
        self.assertEqual({w: sorted(v) for w, v in held.items()}, {
            "st": list(range(1, 34)), "bl": [1, 2, 3, 4], "kent": [1, 2, 3, 4],
            "litt": [1], "inst": [2, 3, 4], "hale": [1, 2], "hawk": [1, 2],
            "east": [1, 2], "stephen": [1, 2, 3], "elliot": [1, 2, 3, 4, 5],
            "farrand": [1, 2, 3], "greenl": [1, 2, 3], "wig": [0], "cooley": [0],
            "jard": [1, 2], "gilb": [0, 1], "hhist": [0],
            "realm": list(range(1, 10)), "story": [1, 2, 3],
            # The Archive hasn't the fourteenth volume of the Journals, the
            # third and fourth of Hening, or the fourth and fifth of Holdsworth.
            "jcc": [v for v in range(1, 35) if v != 14],
            "hening": [v for v in range(1, 14) if v not in (3, 4)],
            "hold": [1, 2, 3, 6, 7, 8, 9],
            "thorpe": list(range(1, 8)), "poore": [1, 2], "pm": [1, 2],
            "tuckva": [1, 2], "tuckcon": [1, 2], "tuckbl": [1],
            "wilson": [1, 2, 3],
            "madison": list(range(1, 10)), "adams": list(range(1, 11)),
            "vattel": [1, 2, 3, 4],
            **{key: [0] for key in ("pom", "fed", "rawle", "foster", "holmes",
                                    "thayer", "win")},
            **{key: [0] for key in ob.WORKS if key.startswith("story")
               and key != "story"}})

    def test_a_page_is_on_one_leaf_and_the_leaves_go_forward(self):
        for (work, vol), editions in ob._index().items():
            for edition, rows in editions.items():
                for (_a, last, _l, _s), (first, *_r) in zip(rows, rows[1:]):
                    self.assertLess(last, first, (work, vol, edition))
                scans = {}
                for first, _last, at, scan in rows:
                    self.assertGreaterEqual(at, scans.get(scan, 0),
                                            (work, vol, edition, first))
                    scans[scan] = at

    def test_without_the_index_nothing_is_linked(self):
        with patch.object(ob, "_INDEX", {}):
            self.assertEqual(ob.iter_cites(CRAWFORD), [])


class SpecTests(unittest.TestCase):
    RALEIGH = ob.make_spec("st", 2, 1, 15)

    def test_another_page(self):
        self.assertEqual(ob.spec_label(ob.with_page(self.RALEIGH, "24")),
                         "2 How. St. Tr. 1, 24")
        self.assertEqual(ob.with_page(self.RALEIGH, 900), "")   # another trial's
        self.assertEqual(ob.spec_label(ob.with_page(
            ob.make_spec("bl", 4, 150), 20)), "4 W. Blackstone, Commentaries *20")
        self.assertEqual(ob.with_page(ob.make_spec("bl", 4, 150), 2000), "")

    def test_base_and_bad_specs(self):
        self.assertEqual(ob.base_spec(self.RALEIGH), ob.make_spec("st", 2, 1))
        for bad in ("", "x", "{}", '{"b":"zz","v":1,"p":1}', "[]"):
            self.assertEqual(ob.spec_label(bad), "")
            self.assertEqual(ob.page_url(bad), "")

    def test_what_is_typed(self):
        for query in ("2 How. St. Tr. 1, 15", "Raleigh's Case, 2 How. St. Tr. 1 (1603)",
                      "4 Bl. Comm. *150", "1 Hale P.C. 585"):
            self.assertEqual(ob.parse_query(query)[0], "book", query)
        for query in ("2 How. St. Tr. 1 and the law of evidence", "Hale v. Kentucky",
                      "the rule in 4 Bl. Comm. 150", ""):
            self.assertIsNone(ob.parse_query(query), query)


class BriefAndOpinionTests(unittest.TestCase):
    def found(self, text):
        return [(text[s:e], a[0], ob.spec_label(a[1]))
                for s, e, a in citations.detect_links(text) if a[0] == "book"]

    def test_a_trial_is_linked_with_its_name(self):
        links = self.found(CRAWFORD)
        self.assertIn(("Raleigh’s Case, 2 How. St. Tr. 1, 15-16", "book",
                       "2 How. St. Tr. 1, 15"), links)
        self.assertEqual(len(links), 8)

    def test_an_id_is_another_page_of_it(self):
        text = ("Raleigh's Case, 2 How. St. Tr. 1, 15 (1603). The jury convicted. "
                "Id., at 24.")
        self.assertEqual(self.found(text)[1], ("Id., at 24", "book",
                                               "2 How. St. Tr. 1, 24"))

    def test_a_volume_before_an_id_is_another_of_the_book(self):
        text = ("Buckley v. Valeo, 424 U. S. 1 (1976); 2 Elliot's Debates 80; "
                "4 id., at 95-98. 9 id., at 3.")
        self.assertEqual(self.found(text)[1:], [
            ("4 id., at 95", "book",
             "4 J. Elliot, Debates on the Federal Constitution 95")])

    def test_an_id_after_another_work_is_not_the_book(self):
        text = ("2 Elliot's Debates 440 (2d ed. 1836). Id., at 441. The "
                "Federalist, No. 57 (Cooke ed. 1961), 389. Id., at 368.")
        self.assertEqual([said for said, *_r in self.found(text)],
                         ["2 Elliot's Debates 440", "Id., at 441",
                          "The Federalist, No. 57"])

    def test_an_id_after_a_section_is_not_known(self):
        text = ("Davis v. Alaska, 415 U.S. 308, 316 (1974). 3 Wigmore, Evidence "
                "§ 1364. Id., at 317. 13 Eliz. 1, c. 5. Id., at 318.")
        self.assertEqual([text[s:e] for s, e, _a in citations.detect_links(text)],
                         ["Davis v. Alaska, 415 U.S. 308, 316 (1974)",
                          "3 Wigmore, Evidence § 1364", "13 Eliz. 1, c. 5"])

    def test_an_id_past_a_trial_looks_further_back(self):
        text = ("Kentucky v. Stincer, 482 U.S. 730, 737 (1987); see Raleigh's Case, "
                "2 How. St. Tr. 1, 15 (1603). Id., at 740.")
        self.assertEqual(citations.detect_links(text)[-1][2], ("cite", "482 U.S. 730@740"))

    def test_a_book_quoted_by_the_case_is_not_counted_against_an_id(self):
        """Faulkner, after a case, its parallel, and the three that were
        quoted one inside the other, is still what "Id." means."""
        text = ("Faulkner v. Board of Education, 311 N.C. 42, 58, 316 S.E.2d 281, "
                "290 (1984) (quoting State v. Humphries, 210 N.C. 406, 410, 186 "
                "S.E. 473, 476 (1936) (quoting 1 Kent Comm. 461)). The statutes "
                "are read together. Id. at 58.")
        self.assertEqual(citations.detect_links(text)[-1][2], ("cite", "311 N.C. 42@58"))

    def test_the_reader_of_a_passage(self):
        links = [(CRAWFORD[s:e], a[0]) for s, e, a in
                 CitationReader({}, {}).read(CRAWFORD).links if a[0] == "book"]
        self.assertEqual(len(links), 8)
        text = "2 How. St. Tr. 1, 15 (1603). Id., at 24. Id., at 900."
        self.assertEqual([text[s:e] for s, e, _a in
                          CitationReader({}, {}).read(text).links],
                         ["2 How. St. Tr. 1, 15", "Id., at 24"])

    def test_compiled_authorities_say_where_to_read_them(self):
        found = [a for a in brief_compiler.collect_authorities(
            CRAWFORD + " 2 How. St. Tr. 1, 19.") if a.kind == "book"]
        self.assertEqual([a.label() for a in found][1], "2 How. St. Tr. 1, 15")
        self.assertEqual(len(found), 7)     # Raleigh's trial once
        note = brief_compiler._resolve_statute(Mock(), found[1]).note
        self.assertIn("https://archive.org/details/acompletecollec23howegoog/page/n20", note)


class OpeningTests(unittest.TestCase):
    SPEC = ob.make_spec("st", 2, 1, 15)
    URL = "https://archive.org/details/acompletecollec23howegoog/page/n20"

    def test_a_citation_opens_the_page_in_the_browser(self):
        said, app = [], SimpleNamespace(history=Mock())
        with patch.object(webbrowser, "open") as opened:
            self.assertTrue(citation_opener.open_authority(
                app, None, ("book", self.SPEC), said.append))
        opened.assert_called_once_with(self.URL)
        self.assertEqual(said, ["Opened 2 How. St. Tr. 1, 15 at the Internet "
                                "Archive, in your web browser."])
        key, label, payload = app.history.record.call_args.args
        self.assertEqual((key, label), ("book:" + ob.make_spec("st", 2, 1),
                                        "2 How. St. Tr. 1, 15"))
        with patch.object(open_links, "open_book") as again:
            SavedDocuments(Mock()).opener(payload, label)()
        self.assertEqual(again.call_args.args[1], self.SPEC)

    def test_elsewhere(self):
        self.assertEqual(browser_links.browser_url(("book", self.SPEC)), self.URL)
        self.assertEqual(browser_bridge.action_label(("book", self.SPEC)),
                         "2 How. St. Tr. 1, 15")
        self.assertIn("book", browser_clicks.KINDS)


if __name__ == "__main__":
    unittest.main()
