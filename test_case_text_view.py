"""Three changes to the case-text view.

1. The **side panel** opens beside the opinion instead of out of it: the window
   grows by the panel's width so the text keeps its measure and is not
   re-wrapped, and shrinks back when the panel closes.  A maximized window has
   nowhere to grow, so there the panel takes its width from the text as before.

2. The **part-picker row** at the top is gone.  The strip down the right names
   every separate writing and jumps to it, and the tinted background says which
   one you are reading; a selector and a "Viewing" label only said it again.

3. The **part map** no longer loses a short final dissent or concurrence.  A
   label hangs below its marker, so a part beginning at the very end of the
   opinion had its name drawn past the bottom edge of the map.

Lifted out of ``courtlistener_gui`` with ``ast`` (importing it needs tkinter,
absent on a headless run) and driven against stubs.
"""

import ast
import re
import tkinter
import typing
import unittest
from types import SimpleNamespace
from unittest import mock

import app_source
import panel_room
import reader_margins
import text_justify
from bylines import part_tip_text as PART_TIP_TEXT


SRC = app_source.SRC
TREE = app_source.TREE


class _Tk:
    TclError = Exception
    Misc = Menu = object


def _load(cls: str, names, extra=None) -> dict:
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    found = {n.name: app_source.segment(n) for n in body
             if isinstance(n, ast.FunctionDef) and n.name in names}
    missing = [n for n in names if n not in found]
    if missing:
        raise AssertionError(f"not found on {cls}: {missing}")
    ns = {"tk": _Tk, "re": re, "Optional": typing.Optional}
    ns.update(extra or {})
    for name in names:
        exec(found[name], ns)
    return ns


def _module_dict(name: str):
    """The value of a module-level dict constant, read from the source."""
    for node in TREE.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return eval(app_source.segment(node.value), {})  # noqa: S307
    raise AssertionError(f"module-level constant not found: {name}")


def _load_function(name: str, extra=None):
    """Exec one module-level function into a stub namespace."""
    src = next(
        (app_source.segment(n) for n in TREE.body
         if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if src is None:
        raise AssertionError(f"module-level function not found: {name}")
    ns = {"tk": _Tk, "re": re, "typing": typing, "Optional": typing.Optional}
    ns.update(extra or {})
    exec(src, ns)
    return ns[name]


def _source_of(cls: str, name: str) -> str:
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    for node in body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return app_source.segment(node)
    raise AssertionError(f"{cls} has no {name}")


def _class_value(cls: str, name: str):
    """A class-level constant, evaluated from the source, so a test reads the
    real thing rather than a restatement of it."""
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    for node in body:
        targets = (
            node.targets if isinstance(node, ast.Assign)
            else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{cls} has no {name}")


# ---------------------------------------------------------------------------
# 2. The part-picker row is gone
# ---------------------------------------------------------------------------


class PartPickerRemovedTests(unittest.TestCase):
    """The widgets and the code that only existed to feed them."""

    def test_the_reader_no_longer_builds_a_part_selector(self):
        self.assertNotIn("_part_combo", SRC)

    def test_nor_the_viewing_label_beside_it(self):
        self.assertNotIn("_view_label", SRC)
        self.assertNotIn("_set_view_color", SRC)

    def test_the_row_that_held_them_is_gone_too(self):
        self.assertNotIn("_view_frame", SRC)

    def test_and_the_scroll_handler_that_only_relabelled_it(self):
        # _update_scroll_part existed to rename the label as the reader
        # scrolled between parts; the tinted background does that now.
        self.assertNotIn("_update_scroll_part", SRC)
        self.assertNotIn("_scroll_part", SRC)

    def test_the_source_bar_still_has_somewhere_to_anchor(self):
        # It used to pack itself above the row that has just been deleted.
        body = _source_of("_ScholarTextWindow", "_apply_source_bar_visibility")
        self.assertIn("before=self._text_frame", body)

    def test_the_parts_are_still_marked_in_the_text_and_on_the_map(self):
        # What replaces the row: the tint tags and the right-hand strip.
        self.assertIn("box-dissent", SRC)
        self.assertIn("box-concurrence", SRC)
        self.assertIn("class PartMap", SRC)


# ---------------------------------------------------------------------------
# 1. The side panel takes its own width
# ---------------------------------------------------------------------------

PANEL_W = 300


class _FakeWindow:
    """A Toplevel's geometry surface, as the resize sees it."""

    def __init__(self, width=860, height=620, x=40, y=30):
        self.width, self.height, self.x, self.y = width, height, x, y
        self.zoomed = False
        self.applied = []

    # --- what _resize_for_details reads ---
    def wm_geometry(self):
        return f"{self.width}x{self.height}+{self.x}+{self.y}"

    def winfo_width(self):
        return self.width

    def state(self):
        return "zoomed" if self.zoomed else "normal"

    def attributes(self, name):
        if name == "-zoomed":
            return 1 if self.zoomed else 0
        raise _Tk.TclError(name)

    # --- and what it writes ---
    def geometry(self, spec):
        self.applied.append(spec)
        m = re.match(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$", spec)
        if m:
            self.width, self.height = int(m.group(1)), int(m.group(2))
            self.x, self.y = int(m.group(3)), int(m.group(4))

    # --- the deferred half of the toggle ---
    def after(self, _ms, fn, *a):
        """The window manager answers at once here, so the wait resolves on
        the spot; the real one polls until the size lands."""
        fn(*a)
        return "timer"

    def update_idletasks(self):
        pass


class _Panel:
    def __init__(self):
        self.packed = None
        self.forgotten = 0

    def pack(self, **kw):
        self.packed = kw

    def pack_forget(self):
        self.forgotten += 1


class _Holder:
    """The frame the opinion sits in, whose width the toggle pins."""

    def __init__(self, width=684):
        self.width = width
        self.requested = None
        self.propagate = True
        self.expand = True

    def winfo_width(self):
        return self.width

    def configure(self, **kw):
        if "width" in kw:
            self.requested = kw["width"]

    def pack_propagate(self, flag):
        self.propagate = flag

    def pack_configure(self, **kw):
        if "expand" in kw:
            self.expand = kw["expand"]

    def pinned(self):
        return not self.expand and not self.propagate


class _Room:
    """The room for a side panel in *win*, keeping a note of what is done."""

    def __init__(self, win=None):
        self.win = win or _FakeWindow()
        self.holder = _Holder()
        self.order = []
        self.widths = []        # the window's, as the panel is packed
        self.room = panel_room.PanelRoom(
            self.win, self.holder, PANEL_W, self._show,
            on_released=lambda: self.order.append("released"))

    def _show(self, on):
        self.widths.append(self.win.width if on else None)
        self.order.append("pack" if on else "unpack")
        if self.holder.pinned():
            self.order[-1] += " while held"

    def toggle(self, on):
        with mock.patch.object(panel_room, "work_area",
                               lambda _w: (0, 0, 1600, 900)):
            self.room.set(on)


class SidePanelWidthTests(unittest.TestCase):
    def test_opening_the_panel_widens_the_window_by_its_width(self):
        room = _Room()
        room.toggle(True)
        self.assertEqual(room.win.width, 860 + PANEL_W)

    def test_closing_it_gives_the_width_back(self):
        room = _Room()
        room.toggle(True)
        room.toggle(False)
        self.assertEqual(room.win.width, 860)

    def test_the_window_does_not_drift_across_the_desktop(self):
        # Rebuilding a geometry string from winfo_x/y walks the window down and
        # right by the title bar under some window managers; the manager's own
        # string round-trips.
        room = _Room()
        room.toggle(True)
        self.assertEqual((room.win.x, room.win.y, room.win.height),
                         (40, 30, 620))

    def test_it_is_allowed_to_run_off_the_right_of_the_screen(self):
        # 1400 + 300 is past the 1600 desktop; the reader can move the window,
        # which beats re-flowing the opinion under them.
        room = _Room(_FakeWindow(width=1400, x=100))
        room.toggle(True)
        self.assertEqual(room.win.width, 1700)

    def test_a_maximized_window_has_nowhere_to_grow(self):
        win = _FakeWindow()
        win.zoomed = True
        room = _Room(win)
        room.toggle(True)
        self.assertEqual(win.applied, [])
        # The panel still opens, and there is nothing to protect the text
        # from: it is left to share the space normally.
        self.assertEqual(room.order, ["pack"])
        self.assertIsNone(room.holder.requested)

    def test_a_window_already_as_wide_as_the_desktop_counts_as_maximized(self):
        room = _Room(_FakeWindow(width=1595))
        room.toggle(True)
        self.assertEqual(room.win.applied, [])

    def test_an_opinion_inside_another_window_never_resizes_it(self):
        with mock.patch.object(panel_room, "EmbeddedCaseHost", _FakeWindow):
            room = _Room()
            room.toggle(True)
        self.assertEqual(room.win.applied, [])
        self.assertEqual(room.order, ["pack"])

    def test_the_window_never_shrinks_below_its_minimum(self):
        room = _Room(_FakeWindow(width=500))
        room.toggle(False)
        self.assertEqual(room.win.width, 430)

    def test_the_panel_is_packed_only_once_the_window_has_grown(self):
        # Packing it against the old width is what squeezed the opinion — and
        # Tk applies the pack and the resize in separate layout passes, so the
        # opinion is held at its width across both.
        room = _Room()
        room.toggle(True)
        self.assertEqual(room.win.applied, [f"{860 + PANEL_W}x620+40+30"])
        self.assertEqual(room.widths, [860 + PANEL_W])
        self.assertEqual(room.order, ["pack while held", "released"])

    def test_the_opinion_is_held_at_the_width_it_already_had(self):
        room = _Room()
        with mock.patch.object(room.holder, "configure") as configure:
            room.toggle(True)
        self.assertEqual(configure.call_args_list[0], mock.call(width=684))

    def test_the_opinion_follows_the_window_again_afterwards(self):
        room = _Room()
        room.toggle(True)
        self.assertFalse(room.holder.pinned())
        self.assertEqual(room.holder.requested, 0)

    def test_closing_unpacks_the_panel_before_the_window_shrinks(self):
        # The other way round would squeeze the opinion just the same.
        room = _Room()
        room.toggle(True)
        room.order.clear()
        shrink = room.win.geometry
        room.win.geometry = lambda spec: (room.order.append("shrink"),
                                          shrink(spec))
        room.toggle(False)
        self.assertEqual(room.order,
                         ["unpack while held", "shrink", "released"])

    def test_an_opinion_not_laid_out_yet_is_not_held(self):
        room = _Room()
        room.holder.width = 1        # not on screen yet
        room.toggle(True)
        self.assertEqual(room.order, ["pack"])


TEXT_CONFIGURE = _load(
    "_ScholarTextWindow", ["_on_text_configure"])["_on_text_configure"]


class _JustifyReader:
    """A reader's justification and margins, counting what a resize sets
    off in each."""

    def __init__(self, width=684):
        self._text = mock.Mock()
        self._text.winfo_width.return_value = width
        self.justifies = 0
        self.gutters = 0
        self._justifier = object.__new__(text_justify.Justifier)
        self._justifier._text, self._justifier._width = self._text, None
        self._justifier.schedule = self._schedule
        self._margins = SimpleNamespace(redraw_soon=self._redraw)
        self._on_text_configure = TEXT_CONFIGURE.__get__(self)

    def _schedule(self):
        self.justifies += 1

    def _redraw(self):
        self.gutters += 1


class ReJustifyTests(unittest.TestCase):
    """Tk reports a <Configure> for a re-pack even when nothing resized, and
    rebuilding the justification repaints the whole opinion."""

    def test_a_width_that_did_not_change_does_not_re_justify(self):
        reader = _JustifyReader()
        reader._on_text_configure()      # first pass records the width
        reader._on_text_configure()      # the re-pack the side panel causes
        reader._on_text_configure()
        self.assertEqual(reader.justifies, 1)

    def test_a_real_resize_still_re_justifies(self):
        reader = _JustifyReader()
        reader._on_text_configure()
        reader._text.winfo_width.return_value = 520
        reader._on_text_configure()
        self.assertEqual(reader.justifies, 2)

    def test_the_gutters_are_redrawn_either_way(self):
        # They track the height and the scroll position too, and are cheap.
        reader = _JustifyReader()
        reader._on_text_configure()
        reader._on_text_configure()
        self.assertEqual(reader.gutters, 2)

    def test_an_unmeasurable_text_still_re_justifies(self):
        reader = _JustifyReader()
        reader._text.winfo_width.side_effect = tkinter.TclError("gone")
        reader._on_text_configure()
        self.assertEqual(reader.justifies, 1)


# ---------------------------------------------------------------------------
# 3. A short final dissent stays on the part map
# ---------------------------------------------------------------------------

MAP_W = 104
PART_COLORS = {"majority": "#1a3e72", "concurrence": "#1a7a3c",
               "dissent": "#a31515", "separate": "#59636f"}


class _FakeFont:
    def __init__(self, linespace=15):
        self._linespace = linespace

    def metrics(self, _what):
        return self._linespace


class _MapCanvas:
    """Enough canvas to place items and measure what was placed."""

    def __init__(self, height=600, label_lines=1, linespace=15):
        self.height = height
        self.label_lines = label_lines
        self.linespace = linespace
        self.width_set = None
        self.items = {}      # id -> (kind, coords, text)
        self._next = 0

    def delete(self, _what):
        self.items = {}

    def config(self, **kw):
        if "width" in kw:
            self.width_set = kw["width"]

    def winfo_height(self):
        return self.height

    def _add(self, kind, coords, text=None):
        self._next += 1
        self.items[self._next] = [kind, list(coords), text]
        return self._next

    def create_line(self, *coords, **_kw):
        return self._add("line", coords)

    def create_rectangle(self, *coords, **_kw):
        return self._add("rect", coords)

    def create_text(self, x, y, **kw):
        return self._add("text", (x, y), kw.get("text", ""))

    def bbox(self, tid):
        kind, coords, text = self.items[tid]
        if kind != "text":
            return tuple(coords)
        lines = self.label_lines
        return (coords[0], coords[1], coords[0] + 80,
                coords[1] + lines * self.linespace)

    def move(self, item_id, dx, dy):
        item = self.items[item_id]
        item[1] = [c + (dx if i % 2 == 0 else dy)
                   for i, c in enumerate(item[1])]

    def find_all(self):
        return list(self.items)

    def lowest_pixel(self):
        return max(self.bbox(i)[3] for i in self.items)

    def labels(self):
        return [text for kind, _c, text in self.items.values()
                if kind == "text"]


class _FakeText:
    """The map reads the text widget only for a fallback height."""

    def winfo_height(self):
        return 600


class _Part:
    def __init__(self, kind, label):
        self.kind, self.label = kind, label


def _part_map(parts, starts, total=10000, canvas=None):
    """The map of *parts*, which begin at the offsets *starts* in a document
    *total* high."""
    strip = object.__new__(reader_margins.PartMap)
    strip.canvas = canvas or _MapCanvas()
    strip.rows = []
    strip._font = _FakeFont(strip.canvas.linespace)
    strip._text = _FakeText()
    strip._parts = lambda: [(start, part.kind, part.label)
                            for start, part in zip(starts, parts)]
    strip._offset = lambda index: total if index == "end-1c" else index
    return strip


def _reader_with_short_tail(**kw):
    """An opinion whose dissent is two lines at the very end of a long text."""
    parts = [_Part("majority", "Opinion of the Court (Blackmun)"),
             _Part("concurrence", "MR. JUSTICE STEWART, concurring"),
             _Part("dissent", "MR. JUSTICE REHNQUIST, dissenting")]
    return _part_map(parts, [0, 6000, 9960], **kw)


class PartMapTailTests(unittest.TestCase):
    def test_a_dissent_at_the_very_end_is_drawn_inside_the_map(self):
        reader = _reader_with_short_tail()
        reader.draw()
        canvas = reader.canvas
        self.assertLessEqual(canvas.lowest_pixel(), canvas.height)

    def test_its_name_is_drawn_and_not_just_its_marker(self):
        reader = _reader_with_short_tail()
        reader.draw()
        self.assertIn("Rehnquist", reader.canvas.labels())

    def test_the_label_below_the_last_marker_has_room_for_itself(self):
        reader = _reader_with_short_tail()
        reader.draw()
        canvas = reader.canvas
        last_y = reader.rows[-1][0]
        gap = canvas.linespace + 3
        self.assertLessEqual(last_y, canvas.height - gap)

    def test_a_part_map_row_matches_what_was_drawn(self):
        reader = _reader_with_short_tail()
        reader.draw()
        rows = reader.rows
        self.assertEqual(len(rows), 3)
        for y1, y2, _rs, _label, _kind in rows:
            self.assertLess(y1, y2)
            self.assertLessEqual(y2, reader.canvas.height)

    def test_a_row_carries_what_the_hover_tip_needs(self):
        # The strip shows a surname at most; the tip names the writing in full,
        # so each row has to remember which part it stands for.
        reader = _reader_with_short_tail()
        reader.draw()
        self.assertEqual([(row[3], row[4]) for row in reader.rows],
                         [("Opinion of the Court (Blackmun)", "majority"),
                          ("MR. JUSTICE STEWART, concurring", "concurrence"),
                          ("MR. JUSTICE REHNQUIST, dissenting", "dissent")])

    def test_only_the_marker_that_overflows_is_lifted(self):
        # Markers with room between them must keep their places: a wrapped
        # label at the end lifts that marker, not the whole strip.
        canvas = _MapCanvas(label_lines=2)
        parts = [_Part("majority", "Opinion of the Court"),
                 _Part("dissent", "JUSTICE ALITO, dissenting")]
        reader = _part_map(parts, [0, 9990], canvas=canvas)
        reader.draw()
        first, last = reader.rows
        self.assertEqual(first[0], 6)                     # untouched at the top
        self.assertLessEqual(last[1], canvas.height)      # lifted into view
        self.assertGreater(last[0], canvas.height / 2)    # still near the end

    def test_a_name_long_enough_to_wrap_still_fits(self):
        # Two lines of label are taller than the single line reserved for it,
        # so the strip is lifted by the overflow rather than being cut off.
        canvas = _MapCanvas(label_lines=2)
        reader = _reader_with_short_tail(canvas=canvas)
        reader.draw()
        self.assertLessEqual(canvas.lowest_pixel(), canvas.height)
        self.assertIn("Rehnquist", canvas.labels())

    def test_three_writings_ending_together_all_stay_readable(self):
        parts = [_Part("majority", "Opinion of the Court (Roberts)"),
                 _Part("concurrence", "JUSTICE KAGAN, concurring"),
                 _Part("dissent", "JUSTICE ALITO, dissenting"),
                 _Part("dissent", "JUSTICE THOMAS, dissenting")]
        reader = _part_map(parts, [0, 9800, 9900, 9980])
        reader.draw()
        canvas = reader.canvas
        self.assertLessEqual(canvas.lowest_pixel(), canvas.height)
        self.assertEqual(canvas.labels(),
                         ["Opinion (Roberts)", "Kagan", "Alito", "Thomas"])
        gap = canvas.linespace + 3
        ys = [row[0] for row in reader.rows]
        for a, b in zip(ys, ys[1:]):
            self.assertGreaterEqual(b - a, gap - 1)

    def test_a_short_map_still_draws_every_part(self):
        canvas = _MapCanvas(height=120)
        parts = [_Part("majority", "Opinion of the Court"),
                 _Part("dissent", "JUSTICE ALITO, dissenting")]
        reader = _part_map(parts, [0, 9990], canvas=canvas)
        reader.draw()
        self.assertEqual(len(reader.rows), 2)
        self.assertEqual(canvas.labels(), ["Opinion", "Alito"])

    def test_parts_spread_through_the_opinion_keep_their_places(self):
        # The fix must not disturb a map with room to spare: each marker still
        # sits where its part begins.
        parts = [_Part("majority", "Opinion of the Court"),
                 _Part("dissent", "JUSTICE ALITO, dissenting")]
        reader = _part_map(parts, [0, 5000])
        reader.draw()
        canvas = reader.canvas
        y_dissent = reader.rows[1][0]
        self.assertAlmostEqual(y_dissent, canvas.height * 0.5, delta=8)

    def test_the_map_is_hidden_when_there_is_nothing_to_map(self):
        reader = _part_map([], [])
        reader.draw()
        self.assertEqual(reader.canvas.width_set, 0)
        self.assertEqual(reader.rows, [])


class PartMapLabelTests(unittest.TestCase):
    """The names on the strip — unchanged, but now the only ones on screen."""

    def setUp(self):
        self.short = reader_margins.short_label

    def test_the_court_s_opinion_names_its_author(self):
        self.assertEqual(
            self.short("MR. JUSTICE BLACKMUN delivered the opinion of the "
                       "Court", "majority"),
            "Opinion (Blackmun)")

    def test_a_separate_writing_is_just_the_surname(self):
        self.assertEqual(
            self.short("JUSTICE SOTOMAYOR, dissenting", "dissent"),
            "Sotomayor")

    def test_a_per_curiam_says_so(self):
        self.assertEqual(self.short("PER CURIAM", "majority"),
                         "Opinion (per curiam)")

    def test_an_order_and_a_statement_respecting_it(self):
        # 164 F.4th 529 (6th Cir. 2026): the order denying rehearing en banc
        # and Judge Bush's statement respecting the denial.
        statement = ("JOHN K. BUSH, Circuit Judge, respecting the denial of "
                     "rehearing en banc.")
        self.assertEqual(self.short("Order", "majority"), "Order")
        self.assertEqual(self.short(statement, "separate"), "Bush")
        self.assertEqual(PART_TIP_TEXT("Order", "majority"),
                         "Order of the court")
        self.assertEqual(PART_TIP_TEXT(statement, "separate", 3),
                         "Statement — Bush — p. 3")

    def test_a_circuit_judge_named_in_full_is_the_surname(self):
        # PHH Corp. v. CFPB, 881 F.3d 75 (D.C. Cir. 2018): the strip had
        # named Judge Henderson "Karen".
        for label, name in (
                ("KAREN LeCRAFT HENDERSON, Circuit Judge, dissenting:",
                 "Henderson"),
                ("Kavanaugh, Circuit Judge, with whom Senior Circuit Judge "
                 "Randolph joins, dissenting:", "Kavanaugh"),
                ("ST. EVE, Circuit Judge, concurring:", "St. Eve"),
                ("JAMES C. HO, Circuit Judge, concurring:", "Ho")):
            with self.subTest(label=label):
                self.assertEqual(self.short(label, "dissent"), name)

    def test_an_unattributed_writing_falls_back_to_its_kind(self):
        self.assertEqual(self.short("", "concurrence"), "Concurrence")


if __name__ == "__main__":
    unittest.main()
