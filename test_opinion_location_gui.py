"""Headless checks for the reader-side location-map plumbing."""

import ast
import re
import textwrap
import types
import typing
import unittest

import app_source
import opinion_location
import pin_cites
from latex_output import tk_ix


def _load_methods(class_name, names):
    tree = app_source.TREE
    cls = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    found = {
        node.name: app_source.segment(node)
        for node in cls.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    }
    missing = set(names) - set(found)
    if missing:
        raise AssertionError(f"missing methods: {sorted(missing)}")
    namespace = {
        "Optional": typing.Optional,
        "tk": types.SimpleNamespace(TclError=Exception),
        "opinion_location": opinion_location,
        "pin_cites": pin_cites,
        "tk_ix": tk_ix,
        "US_CITE_RE": re.compile(r"\b\d+\s+U\.\s*S\.\s+\d+\b", re.I),
    }
    for name in names:
        exec(textwrap.dedent(found[name]), namespace)
    return namespace


def _index_key(value):
    line, char = str(value).split(".", 1)
    return int(line), int(char)


class _FakeText:
    def __init__(self, marks, top="1.0"):
        self.marks = dict(marks)
        self.top = top

    def index(self, value):
        if value == "@0,0":
            return self.top
        return self.marks.get(str(value), str(value))

    def compare(self, left, operator, right):
        a = _index_key(self.index(left))
        b = _index_key(self.index(right))
        return {
            "<": a < b,
            "<=": a <= b,
            ">": a > b,
            ">=": a >= b,
        }[operator]


class PdfViewportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = _load_methods(
            "PdfPane", ("_page_point_y", "viewport_anchor")
        )
        cls.Pane = type("Pane", (), {
            "_LINE_LEAD_IN": 28,
            "_page_point_y": ns["_page_point_y"],
            "viewport_anchor": ns["viewport_anchor"],
        })

    def test_forward_and_inverse_page_coordinates_round_trip(self):
        pane = self.Pane()
        pane._margin = 18
        pane._slots = [
            (12, 720, (0.0, 0.05, 1.0, 0.95), 1.2),
            (744, 720, (0.0, 0.05, 1.0, 0.95), 1.2),
        ]
        pane._meta = [
            (612.0, 792.0, pane._slots[0][2]),
            (612.0, 792.0, pane._slots[1][2]),
        ]
        point_y = pane._page_point_y(1, 360.0)
        pane._canvas = types.SimpleNamespace(
            canvasy=lambda _y: point_y - pane._LINE_LEAD_IN
        )

        page, y_pt = pane.viewport_anchor()

        self.assertEqual(page, 1)
        self.assertAlmostEqual(y_pt, 360.0, places=6)


class MappedPinTests(unittest.TestCase):
    def test_selection_crossing_inferred_pages_gets_us_page_range(self):
        text = _FakeText({"p83": "2.0", "p84": "5.0", "p85": "10.0"})
        pages = pin_cites.ScanPages(
            text, "590 U.S. 83", {83: "p83", 84: "p84", 85: "p85"}, {})

        self.assertEqual(pages.pin("3.0", "11.0"), "83-85")

    def test_coincident_boundaries_use_the_later_page_after_the_mark(self):
        text = _FakeText({"p10": "5.0", "p11": "5.0"})

        self.assertEqual(
            pin_cites.page_at(text, {10: "p10", 11: "p11"}, "6.0"), 11)


class PdfFirstSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = _load_methods(
            "PdfWindow",
            ("_discovered_text_target", "_open_discovered_text"),
        )
        cls.created = []

        def make_text_window(*args, **kwargs):
            cls.created.append((args, kwargs))

        cls.open_text_reader = staticmethod(make_text_window)
        cls.Reader = type("Reader", (), {
            "_discovered_text_target": ns["_discovered_text_target"],
            "_open_discovered_text": ns["_open_discovered_text"],
        })

    def setUp(self):
        self.created.clear()

    def test_ready_pdf_first_map_hands_viewport_address_to_text_window(self):
        address = opinion_location.TextAddress(0, False, 123, 45)
        reader = self.Reader()
        reader._text_source = types.SimpleNamespace(
            item={"caseName": "Example"},
            text="Example opinion text",
            parts=[],
            blocks=[],
            source_label="static.case.law",
            source_url="https://static.case.law/example.json",
            kind="case_law",
        )
        reader._app = types.SimpleNamespace(
            root=object(), open_text_reader=self.open_text_reader)
        reader._bytes = b"%PDF"
        reader._url = (
            "https://static.case.law/f2d/754/case-pdfs/0000898-01.pdf"
        )
        reader._pane = types.SimpleNamespace(
            viewport_anchor=lambda: (2, 410.0)
        )
        reader._location_map = types.SimpleNamespace(
            navigation_ready=True,
            text_location=lambda page, y: types.SimpleNamespace(
                address=address if (page, y) == (2, 410.0) else None
            ),
        )
        reader._win = types.SimpleNamespace(destroy=lambda: None)
        reader._status_var = types.SimpleNamespace(set=lambda _value: None)
        analysis = {"maps": {"courtlistener": reader._location_map}}
        reader._initial_pdf_analysis = lambda: analysis

        reader._open_discovered_text()

        self.assertEqual(len(self.created), 1)
        self.assertIs(
            self.created[0][1]["initial_text_target"], address
        )
        self.assertIs(
            self.created[0][1]["initial_pdf_analysis"], analysis
        )


if __name__ == "__main__":
    unittest.main()
