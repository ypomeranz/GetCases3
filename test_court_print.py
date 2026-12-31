"""The Supreme Court's own files, as CourtListener has their text."""

import unittest
from unittest import mock

import case_text
import court_print
from cl_parse import parse_cl_html

SLIP = "\f".join([
    """                  Cite as: 609 U. S. ____ (2026)             1

                           Per Curiam

SUPREME COURT OF THE UNITED STATES
                          _________________

                           No. 26A203
                          _________________


   NATIONAL PARK SERVICE, ET AL. v. NATIONAL TRUST
                 ON APPLICATION FOR STAY
                        [August 31, 2026]

   PER CURIAM.
   In October 2025, the federal government started a project
to replace the East Wing of the White House. The next phase
involves the construc-
tion of a new East Wing, a below-ground military project.1
   The Trust filed a lawsuit in federal district court, and
it said that
""",
    """2     NATIONAL PARK SERVICE v. NATIONAL TRUST FOR
      HISTORIC PRESERVATION IN THE UNITED STATES
                      Per Curiam

the project was unlawful. We grant the requested stay.
                                I
   Beginning with the merits, the statute provides:
     “The Secretary may do whatever is needed to keep
     the grounds in good repair.”
   That is enough.
——————
  1 See App. to Application 231a–233a, and what is said in
the record there.
""",
    """                  Cite as: 609 U. S. ____ (2026)             1

                    ROBERTS, C. J., dissenting

SUPREME COURT OF THE UNITED STATES
                          _________________

                           No. 26A203
                          _________________


   NATIONAL PARK SERVICE, ET AL. v. NATIONAL TRUST
                 ON APPLICATION FOR STAY
                        [August 31, 2026]

   CHIEF JUSTICE ROBERTS, with whom JUSTICE KAGAN and
JUSTICE JACKSON join, dissenting.
   The President ordered the demolition of the East Wing of
the White House, to make way for a new one in its place.1
   Justice Thomas, dissenting in an earlier case, said more
than this.
——————
  1 With respect to the Court’s reference to security.
"""])

PRINT = "\f".join([
    """                 PRELIMINARY PRINT

              Volume 609 U. S. Part 2
""",
    """1068                     OCTOBER TERM, 2025

                              Per Curiam

  Per Curiam.
  In October 2025, the federal government started a proj-
Page       Proof
ect to replace            Pending
              the East Wing                  Publication
                             of the White House. The next
phase involves the construction of a new East Wing, which is
the largest that anyone had thought to put there, the govern-
""",
    """                 Cite as: 609 U. S. 1068 (2026)               1069

                              Per Curiam

ment said when it was asked about it in the district court.
      Page Proof Pending Publication
  We grant the stay.
"""])


def _marks(parts):
    return ([s.fnref for p in parts for b in p.blocks for s in b.spans
             if s.fnref],
            [s.fndef for p in parts for b in p.footnotes for s in b.spans
             if s.fndef])


class ReadingTests(unittest.TestCase):
    def test_a_slip_opinion_is_its_writings(self):
        parts = court_print.read(SLIP)
        self.assertEqual([(p.label, p.kind) for p in parts], [
            ("Syllabus", "header"), ("Per Curiam", "majority"),
            ("Dissent (Roberts)", "dissent")])
        self.assertIn("National Park Service".upper(),
                      " ".join(b.text() for b in parts[0].blocks))

    def test_paragraphs_go_on_over_the_page_and_the_margin(self):
        court = court_print.read(SLIP)[1]
        texts = [b.text() for b in court.blocks]
        self.assertIn("The Trust filed a lawsuit in federal district court, "
                      "and it said that the project was unlawful. We grant "
                      "the requested stay.", texts)
        self.assertIn("the construction of a new East Wing", texts[1])
        self.assertEqual([b.kind for b in court.blocks[3:7]],
                         ["center", "para", "blockquote", "para"])
        self.assertNotIn("Cite as", " ".join(texts))

    def test_notes_are_joined_to_their_marks(self):
        parts = court_print.read(SLIP)
        refs, defs = _marks(parts)
        self.assertEqual(len(refs), 2)
        self.assertEqual(refs, defs)
        self.assertEqual(len(set(refs)), 2)     # each writing's is its own
        self.assertIn("what is said in the record",
                      parts[1].footnotes[0].text())

    def test_a_paragraph_about_another_dissent_opens_none(self):
        self.assertEqual(sum(p.kind == "dissent"
                             for p in court_print.read(SLIP)), 1)

    def test_the_print_has_its_pages_and_not_its_stamp(self):
        court = court_print.read(PRINT)[-1]
        text = " ".join(b.text() for b in court.blocks)
        self.assertIn("started a project to replace the East Wing of the "
                      "White House. The next phase", text)
        self.assertNotIn("Pending", text)
        self.assertEqual([s.text for b in court.blocks for s in b.spans
                          if s.pagenum], ["*1068", "*1069"])

    def test_anything_else_is_left_alone(self):
        self.assertEqual(court_print.read("Some opinion.\f\nPage two."), [])
        self.assertEqual(court_print.read(""), [])


class _Client:
    """A print with the case's citation, and what else there is of it."""

    def __init__(self, others):
        self.others = others        # {cluster: (citations, opinions, pdf)}

    def get_cluster(self, cluster_id, fields=None):
        return {"case_name": "Park Service v. Trust",
                "citations": ([{"volume": 609, "reporter": "U.S.",
                                "page": "1068"}] if cluster_id == 1 else
                              self.others[cluster_id][0]),
                "judges": "John G. Roberts", "date_filed": "2026-08-31",
                "docket": "https://x/dockets/9/"}

    def cluster_opinions(self, cluster_id, fields):
        if cluster_id == 1:
            return [{"type": "010combined", "plain_text": PRINT}]
        return self.others[cluster_id][1]

    def _get_url(self, url, params=None):
        return {"court_id": "scotus", "docket_number": "26A203"}

    def search(self, query, **_kw):
        return {"results": [{
            "cluster_id": k, "citation": [
                f"{c['volume']} {c['reporter']} {c['page']}" for c in cites],
            "opinions": [{"download_url": pdf}]}
            for k, (cites, _ops, pdf) in self.others.items()]}


_SLIP_RECORD = ([], [{"type": "010combined", "plain_text": SLIP}],
                "https://www.supremecourt.gov/opinions/25pdf/26a203_2b8e.pdf")
_REPORTED = (
    [{"volume": 146, "reporter": "S. Ct.", "page": "2900"}],
    [{"type": "020lead", "author_str": "Per Curiam", "html_with_citations":
      "<opinion><p>In October 2025, the federal government started a "
      "project.<footnotemark>1</footnotemark></p>"
      + "<p>We grant the requested stay, for what is said here.</p>" * 20
      + '<footnote label="1"><p>See the record.</p></footnote></opinion>'}],
    None)


class RecordTests(unittest.TestCase):
    def test_the_judges_courtlistener_lists_are_not_shown(self):
        typed = {3: ([], [{"type": "020lead", "author_str": "Alito",
                           "html": "<p>We affirm.</p>"}], None)}
        with mock.patch("builtins.print"):
            for client, item in ((_Client({}), {"cluster_id": 1}),
                                 (_Client(typed), {"cluster_id": 3})):
                _parts, _blocks, plain, _cluster = (
                    case_text.assemble_case_parts(client, item))
                for text in (plain, case_text.assemble_case_text(client,
                                                                 item)):
                    self.assertIn("Park Service v. Trust", text)
                    self.assertNotIn("John G. Roberts", text)

    def _parts(self, others):
        with mock.patch("builtins.print"):
            return case_text.assemble_case_parts(
                _Client(others), {"cluster_id": 1})

    def test_the_print_alone_is_read(self):
        parts, _blocks, plain, _cluster = self._parts({})
        self.assertIn("We grant the stay.", plain)
        self.assertEqual(parts[-1].kind, "majority")
        self.assertNotIn("Judges:", plain)

    def test_the_slip_opinion_has_all_its_letters(self):
        parts, _blocks, plain, cluster = self._parts({2: _SLIP_RECORD})
        self.assertEqual(parts[-1].label, "Dissent (Roberts)")
        self.assertEqual(cluster["citations"][0]["page"], "1068")

    def test_the_reporters_text_is_best(self):
        parts, _blocks, plain, cluster = self._parts(
            {2: _SLIP_RECORD, 3: _REPORTED})
        self.assertEqual([c["reporter"] for c in cluster["citations"]],
                         ["U.S.", "S. Ct."])
        self.assertIn("We grant the requested stay, for", plain)
        self.assertEqual(*_marks(parts))

    def test_a_record_with_next_to_nothing_is_passed_over(self):
        _parts, _blocks, plain, _cluster = self._parts(
            {3: (_REPORTED[0], [{"type": "020lead", "plain_text": "Order."}],
                 None)})
        self.assertIn("We grant the stay.", plain)

    def test_the_text_alone_has_the_opinion_too(self):
        with mock.patch("builtins.print"):
            text = case_text.assemble_case_text(_Client({}),
                                                {"cluster_id": 1})
        self.assertIn("We grant the stay.", text)
        self.assertNotIn("Pending", text)


class ReporterNotesTests(unittest.TestCase):
    def test_marks_and_notes_by_their_numbers(self):
        blocks, notes = parse_cl_html(
            "<opinion><heading>I</heading><p>One.<footnotemark>*"
            "</footnotemark> Two.<footnotemark>*</footnotemark></p>"
            '<footnote label="*"><p>First.</p></footnote>'
            '<footnote label="*"><p>Second.</p></footnote></opinion>', "a_")
        self.assertEqual([b.kind for b in blocks], ["heading", "para"])
        self.assertEqual([s.fnref for s in blocks[1].spans if s.fnref],
                         [n.spans[0].fndef for n in notes])
        self.assertEqual([n.text() for n in notes], ["* First.", "* Second."])


if __name__ == "__main__":
    unittest.main()
