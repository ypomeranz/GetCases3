"""The citation lettered back on at the head of a saved scan: the case by the
name its window goes by, in the report the pages are of."""

import unittest
from unittest import mock

import pdf_window
import print_citation
from source_texts import CasePdfTextSource

URL = "https://static.case.law/f3d/566/case-pdfs/0111-01.pdf"
CITE = "566 F.3d 111 (4th Cir. 2009)"
RIGHT = f"In re Mut. Funds Inv. Litig., {CITE}"
#: static.case.law's record: its short name is the second proceeding's.
RECORD = {
    "name": "In re MUTUAL FUNDS INVESTMENT LITIGATION. First Derivative "
            "Traders, on behalf of itself and all others similarly situated, "
            "Plaintiff-Appellant, and Craig Wiggins, individually and on "
            "behalf of all others similarly situated, Plaintiff, v. Janus "
            "Capital Group, Incorporated, f/k/a Stilwell Securities Laws "
            "Financial, Incorporated; Janus Capital Management, "
            "Defendants-Appellees, and Mark B. Whiston; Loren M. Starr; "
            "Gregory A. Frost, Defendants",
    "name_abbreviation": "First Derivative Traders v. Janus Capital Group, "
                         "Inc.",
    "decision_date": "2009-05-07",
    "court": {"name_abbreviation": "4th Cir.", "slug": "4th-cir"},
    "citations": [{"type": "official", "cite": "566 F.3d 111"}],
}


class HeadingTests(unittest.TestCase):
    def heading(self, url=URL, record=RECORD, **known):
        with mock.patch.object(print_citation, "case_law_case_json",
                               return_value=record):
            return print_citation.case_law_print_citation(b"", url, **known)

    def test_the_case_goes_by_the_window_s_name(self):
        self.assertEqual(self.heading(item={
            "caseName": "In re Mutual Funds Inv. Litigation"}), RIGHT)
        self.assertEqual(self.heading(
            title="In re Mutual Funds Inv. Litigation — 566 F.3d 111"), RIGHT)

    def test_with_no_whole_name_the_printed_caption_is_read(self):
        for name in ("", "opinion", "Mutual Funds"):
            with self.subTest(name=name):
                self.assertEqual(
                    self.heading(item={"caseName": name}), RIGHT)

    def test_a_caption_s_capitals_are_told_by_the_short_name(self):
        record = {**RECORD, "name": "Nancy R. MURRAY v. GMAC MORTGAGE "
                  "CORPORATION, d/b/a Ditech.com, Defendant-Appellee",
                  "name_abbreviation": "Murray v. GMAC Mortgage Corp."}
        self.assertEqual(self.heading(record=record),
                         f"Murray v. GMAC Mortg. Corp., {CITE}")

    def test_the_opinion_s_prose_tells_them_first(self):
        record = {**RECORD, "name": "In re DDAVP DIRECT PURCHASER ANTITRUST "
                  "LITIGATION. Meijer, Inc., Plaintiffs-Appellants, v. "
                  "Ferring B.V., Defendants-Appellees",
                  "name_abbreviation": "Meijer, Inc. v. Ferring B.V."}
        self.assertIn("In re Ddavp ", self.heading(record=record))
        record["casebody"] = {"opinions": [{"type": "majority", "text": (
            "The plaintiffs bought DDAVP from wholesalers.\nFerring makes "
            "DDAVP, and holds the patent.  A generic DDAVP came later.")}]}
        self.assertIn("In re DDAVP Direct Purchaser Antitrust Litig., ",
                      self.heading(record=record))

    def test_a_caption_that_cannot_be_read_leaves_the_short_name(self):
        record = {**RECORD, "name": "", "name_abbreviation": "Doe v. Roe"}
        self.assertEqual(self.heading(record=record), f"Doe v. Roe, {CITE}")

    def test_the_report_cited_is_the_one_the_pages_are_of(self):
        # Whatever others the case is in, and comes first by.
        record = {**RECORD, "name": "Doe v. Roe", "court": {
            "name_abbreviation": "U.S."}, "citations": [
            {"cite": "564 U.S. 135"}, {"cite": "131 S. Ct. 2296"}],
            "decision_date": "2011-06-13"}
        item = {"caseName": "Doe v. Roe", "court_id": "scotus",
                "citation": ["564 U.S. 135", "131 S. Ct. 2296"]}
        self.assertEqual(self.heading(
            "https://static.case.law/s-ct/131/case-pdfs/2296-01.pdf",
            record, item=item), "Doe v. Roe, 131 S. Ct. 2296 (2011)")

    def test_the_reader_s_own_wording(self):
        own = "Mutual Funds Case, 566 F.3d 111 (4th Cir. 2009)"
        self.assertEqual(self.heading(edited=own), own)
        # Written for another report, it gives its name alone.
        for other in ("Mutual Funds Case, 100 U.S. 5 (2009)",
                      "Mutual Funds Case, 2009 WL 1241574 (4th Cir. 2009)",
                      "Mutual Funds Case"):
            with self.subTest(other=other):
                self.assertEqual(self.heading(edited=other), own)

    def test_a_circuit_s_number_as_the_bluebook_writes_it(self):
        for written, cited in (("3rd Cir.", "3d Cir."), ("2nd Cir.", "2d Cir."),
                               ("3d Cir.", "3d Cir."), ("5th Cir.", "5th Cir.")):
            with self.subTest(written=written):
                record = {**RECORD, "court": {"name_abbreviation": written}}
                self.assertIn(f"({cited} 2009)", self.heading(record=record))


class PdfWindowTests(unittest.TestCase):
    """The plain scan window learns the case's name from its text."""

    def test_the_heading_goes_by_the_name_the_text_gave(self):
        win = object.__new__(pdf_window.PdfWindow)
        win._bytes, win._url, win._title = b"%PDF-1.7", URL, "566 F.3d 111"
        win._pane, win._app, win._named_item = None, None, None
        win._is_case, win._float = True, mock.Mock()
        source = mock.Mock(spec=CasePdfTextSource, blocks=[], item={
            "caseName": "In re Mutual Funds Inv. Litigation",
            "citation": ["566 F.3d 111"], "dateFiled": "2009-05-07",
            "court_id": "ca4"})
        win._retitle_from_text(source)
        win._float.set_title.assert_called_once_with(RIGHT)
        with mock.patch.object(print_citation, "case_law_case_json",
                               return_value=RECORD), \
                mock.patch.object(pdf_window.pdf_printing,
                                  "write_output_pdf") as written:
            win._writer(None)("out.pdf")
        self.assertEqual(written.call_args.kwargs["header"], RIGHT)


if __name__ == "__main__":
    unittest.main()
