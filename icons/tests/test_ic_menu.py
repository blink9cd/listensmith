"""The menu icons: the hammer crossed with lyricsmith's microphone or tagsmith's tag, in one ink."""

from __future__ import annotations

import math
import unittest
import xml.etree.ElementTree as ET
from collections.abc import Sequence

import _ic_fixtures  # noqa: F401 - src/ on sys.path

import ic_art
import ic_menu

_SVG = "{http://www.w3.org/2000/svg}"
#: The menu's Retina sizes in pixels, where a line should be about two pixels wide.
_RETINA_SIDES = (32, 36)


def _parse(text: str) -> ET.Element:
    """The SVG's root element; a parse error fails the test.

    The stdlib parser is safe here: the text is ic_menu's own output, never untrusted input.
    """
    return ET.fromstring(text)


def _drawn(root: ET.Element) -> list[ET.Element]:
    """Every element that paints: the document less its `defs` (the gap mask)."""
    hidden = {id(e) for defs in root.iter(f"{_SVG}defs") for e in defs.iter()}
    return [e for e in root.iter() if id(e) not in hidden]


def _by_class(root: ET.Element, name: str) -> ET.Element:
    """The one element of class *name*; none, or more than one, fails the test."""
    (found,) = [e for e in root.iter() if e.get("class") == name]
    return found


def _view_box(root: ET.Element) -> tuple[float, float, float, float]:
    """The root's viewBox as numbers: left, top, width, height."""
    left, top, width, height = (float(v) for v in root.get("viewBox", "").split())
    return left, top, width, height


def _turned(x: float, y: float, degrees: float) -> tuple[float, float]:
    """(*x*, *y*) turned *degrees* about the origin, as SVG's ``rotate`` turns it.

    Written here rather than borrowed from ic_menu, so the frame tests check the drawing
    against an independent reckoning of where it lands.
    """
    turn = math.radians(degrees)
    return x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(
        turn
    )


#: menu_extent_points lists the hammer's four box corners first, then the microphone's.
_HAMMER_CORNERS = 4
#: Float round-off allowed when a point is turned and turned back: far below any drawn unit.
_SLACK = 1e-9
_Edges = dict[str, tuple[float, float]]


def _mic_edges() -> _Edges:
    """The upright microphone's outer stroke edges, from the drawing constants alone.

    Each point is on a stroke's outer edge (half a line out from the path, or a round cap),
    so a frame that clips the microphone leaves one of them out once it is tilted.
    """
    m = ic_menu
    half = m.MENU_LINE / 2
    arm = m.GRILLE_WIDTH / 2 + m.MENU_LINE + m.YOKE_CLEAR
    return {
        "stem foot": (0, m.STEM_BOTTOM + half),
        "grille top": (0, m.GRILLE_TOP - half),
        "grille side": (m.GRILLE_WIDTH / 2 + half, m.GRILLE_TOP + m.GRILLE_WIDTH / 2),
        "yoke left arm top": (-arm, m.YOKE_TOP - half),
        "yoke left arm outside": (-arm - half, m.YOKE_TOP),
        "yoke right arm outside": (arm + half, m.YOKE_TOP),
        "yoke foot": (0, m.YOKE_FOOT + half),
    }


def _hammer_edges() -> _Edges:
    """The upright hammer's outer stroke edges, from the drawing constants alone."""
    m = ic_menu
    half = m.MENU_LINE / 2
    peen_top = m.HEAD_TOP + m.HEAD_PEEN_INSET
    return {
        "handle butt": (0, m.HANDLE_BOTTOM + half),
        "peen top corner": (m.HEAD_RIGHT + half, peen_top),
        "peen top edge": (m.HEAD_RIGHT, peen_top - half),
        "head top": (m.HEAD_TAPER_X, m.HEAD_TOP - half),
        "face bottom": (m.HEAD_LEFT - half, m.HEAD_BOTTOM - m.HEAD_FACE_ROUND),
        "face top": (m.HEAD_LEFT - half, m.HEAD_TOP + m.HEAD_FACE_ROUND),
    }


def _tilted_edges() -> _Edges:
    """Both tools' edges turned as drawn: the hammer leaning left, the microphone right."""
    tilt = ic_art.TILT_DEG
    hammer = {k: _turned(x, y, -tilt) for k, (x, y) in _hammer_edges().items()}
    mic = {k: _turned(x, y, tilt) for k, (x, y) in _mic_edges().items()}
    return {**hammer, **mic}


def _upright_bounds(
    corners: Sequence[tuple[float, float]], tilt: float
) -> tuple[float, float, float, float]:
    """The box whose *corners* were tilted *tilt* degrees, turned back upright."""
    upright = [_turned(x, y, -tilt) for x, y in corners]
    xs = [x for x, _ in upright]
    ys = [y for _, y in upright]
    return min(xs), min(ys), max(xs), max(ys)


def _pixels(units: float, root: ET.Element, side: int) -> float:
    """*units* of the glyph's grid, in pixels, when the frame is drawn *side* pixels wide."""
    return units * side / _view_box(root)[2]


class MenuInkTest(unittest.TestCase):
    """One ink on a clear ground, as a template image is drawn."""

    def setUp(self) -> None:
        self.text = ic_menu.menu_icon_svg("lyricsmith")
        self.root = _parse(self.text)

    def test_every_drawn_line_is_the_one_ink(self) -> None:
        painted = {
            element.get(attribute)
            for element in _drawn(self.root)
            for attribute in ("fill", "stroke")
            if element.get(attribute) not in (None, "none")
        }
        self.assertEqual({ic_menu.MENU_INK}, painted)
        self.assertNotIn("opacity", self.text)

    def test_nothing_is_filled_so_the_ground_stays_clear(self) -> None:
        fills = {e.get("fill") for e in _drawn(self.root) if e.get("fill") is not None}
        self.assertEqual({"none"}, fills)
        self.assertEqual([], [e for e in _drawn(self.root) if e.tag == f"{_SVG}rect"])
        self.assertNotIn('class="badge"', self.text)

    def test_every_part_shares_one_line_width(self) -> None:
        widths = {
            e.get("stroke-width") for e in _drawn(self.root) if e.get("stroke-width")
        }
        self.assertEqual({str(ic_menu.MENU_LINE)}, widths)

    def test_a_line_is_about_two_pixels_at_the_retina_sizes(self) -> None:
        for side in _RETINA_SIDES:
            with self.subTest(side=side):
                width = _pixels(ic_menu.MENU_LINE, self.root, side)
                self.assertTrue(1.5 <= width <= 2.5, width)


class MenuPartsTest(unittest.TestCase):
    """Both tools are drawn, crossed at the app icon's tilt, the hammer in front."""

    def setUp(self) -> None:
        self.text = ic_menu.menu_icon_svg("lyricsmith")
        self.root = _parse(self.text)

    def test_the_hammer_has_its_head_and_handle(self) -> None:
        hammer = _by_class(self.root, "hammer")
        self.assertEqual(
            ["head", "handle"], [e.get("class") for e in hammer.iter(f"{_SVG}path")]
        )
        self.assertTrue(_by_class(self.root, "head").get("d", "").endswith("Z"))

    def test_the_microphone_has_its_grille_yoke_and_stem(self) -> None:
        mic = _by_class(self.root, "mic")
        self.assertEqual(
            ["grille", "yoke", "stem"],
            [e.get("class") for e in mic.iter(f"{_SVG}path")],
        )
        self.assertTrue(_by_class(self.root, "grille").get("d", "").endswith("Z"))

    def test_the_tools_cross_at_the_app_icons_tilt_with_the_hammer_in_front(
        self,
    ) -> None:
        mic_turn = f'<g transform="rotate({ic_art.TILT_DEG})"><g class="mic"'
        hammer_turn = f'<g transform="rotate({-ic_art.TILT_DEG})"><g class="hammer"'
        self.assertIn(mic_turn, self.text)
        self.assertIn(hammer_turn, self.text)
        self.assertLess(self.text.index(mic_turn), self.text.index(hammer_turn))

    def test_the_hollows_stay_open_at_the_retina_sizes(self) -> None:
        # the clear inside the grille and the head, between their outlines' inner edges
        grille = ic_menu.GRILLE_WIDTH - ic_menu.MENU_LINE
        head = ic_menu.HEAD_BOTTOM - ic_menu.HEAD_TOP - ic_menu.MENU_LINE
        for side in _RETINA_SIDES:
            for name, units in (("grille", grille), ("head", head)):
                with self.subTest(side=side, hollow=name):
                    self.assertGreaterEqual(_pixels(units, self.root, side), 2)


class MenuGapTest(unittest.TestCase):
    """The handle parts the stem by a clear gap, cut from the microphone alone."""

    def setUp(self) -> None:
        self.text = ic_menu.menu_icon_svg("lyricsmith")
        self.root = _parse(self.text)

    def test_the_microphone_alone_is_masked(self) -> None:
        masked = [e for e in self.root.iter() if e.get("mask")]
        self.assertEqual(1, len(masked))
        self.assertEqual("url(#handle-gap)", masked[0].get("mask"))
        classes = {e.get("class") for e in masked[0].iter()} - {None}
        self.assertEqual({"mic", "grille", "yoke", "stem"}, classes)

    def test_the_cut_is_the_handle_widened_by_the_gap_each_side(self) -> None:
        (mask,) = self.root.iter(f"{_SVG}mask")
        (cut,) = mask.iter(f"{_SVG}path")
        self.assertEqual(
            str(ic_menu.MENU_LINE + 2 * ic_menu.MENU_GAP), cut.get("stroke-width")
        )
        self.assertEqual(
            f"M0 {ic_menu.HANDLE_TOP} V{ic_menu.HANDLE_BOTTOM}", cut.get("d")
        )

    def test_the_mask_keeps_the_whole_frame(self) -> None:
        (mask,) = self.root.iter(f"{_SVG}mask")
        (keep,) = mask.iter(f"{_SVG}rect")
        frame = self.root.get("viewBox", "").split()
        self.assertEqual(frame, [keep.get(k) for k in ("x", "y", "width", "height")])
        self.assertEqual("#fff", keep.get("fill"))


class MenuFrameTest(unittest.TestCase):
    """The viewBox: square, centered on the crossed glyph, holding all of it."""

    def setUp(self) -> None:
        self.root = _parse(ic_menu.menu_icon_svg("lyricsmith"))
        self.points = ic_menu.menu_extent_points("lyricsmith")

    def test_the_box_is_square_and_centered_on_the_glyph(self) -> None:
        x, y, width, height = _view_box(self.root)
        self.assertEqual(width, height)
        xs = [px for px, _ in self.points]
        ys = [py for _, py in self.points]
        self.assertAlmostEqual((min(xs) + max(xs)) / 2, x + width / 2, places=1)
        self.assertAlmostEqual((min(ys) + max(ys)) / 2, y + height / 2, places=1)

    def test_the_box_holds_every_corner_of_both_tools(self) -> None:
        x, y, width, _ = _view_box(self.root)
        for px, py in self.points:
            self.assertLessEqual(x, px)
            self.assertLessEqual(px, x + width)
            self.assertLessEqual(y, py)
            self.assertLessEqual(py, y + width)

    def test_the_long_side_has_the_pad_clear_each_end(self) -> None:
        xs = [px for px, _ in self.points]
        ys = [py for _, py in self.points]
        span = max(max(xs) - min(xs), max(ys) - min(ys))
        self.assertAlmostEqual(
            span + 2 * ic_menu.MENU_PAD, _view_box(self.root)[2], places=1
        )

    def _assert_inside(
        self, edges: _Edges, box: tuple[float, float, float, float], what: str
    ) -> None:
        """Every edge in *edges* lies within *box* (left, top, right, bottom).

        The box is widened by `_SLACK` alone, so a corner turned and turned back still
        counts as on the box's edge.
        """
        left, top, right, bottom = (
            box[0] - _SLACK,
            box[1] - _SLACK,
            box[2] + _SLACK,
            box[3] + _SLACK,
        )
        for name, (px, py) in edges.items():
            with self.subTest(edge=name, box=what):
                self.assertTrue(left <= px <= right, f"{name} x {px} outside {what}")
                self.assertTrue(top <= py <= bottom, f"{name} y {py} outside {what}")

    def test_each_tools_extents_bound_its_drawn_edges_line_included(self) -> None:
        # Checked upright, against each tool's own box: a tilted box's bounding box is
        # loose enough to hide a box drawn too narrow.
        tilt = ic_art.TILT_DEG
        hammer, mic = self.points[:_HAMMER_CORNERS], self.points[_HAMMER_CORNERS:]
        self.assertEqual(_HAMMER_CORNERS, len(mic))
        hammer_box = _upright_bounds(hammer, -tilt)
        self._assert_inside(_hammer_edges(), hammer_box, "the hammer's extents")
        self._assert_inside(
            _mic_edges(), _upright_bounds(mic, tilt), "the mic's extents"
        )

    def test_the_box_holds_every_drawn_edge_of_both_tools(self) -> None:
        x, y, side, _ = _view_box(self.root)
        self._assert_inside(_tilted_edges(), (x, y, x + side, y + side), "the viewBox")

    def test_rounded_bars_close_with_two_arcs_and_a_too_large_radius_is_clamped(
        self,
    ) -> None:
        bar = ic_menu.rounded_rect_path(-10, 0, 20, 8, 99)
        self.assertEqual(4, bar.count("A4 4"))
        self.assertTrue(bar.endswith("Z"))


def _sym_hammer_edges() -> _Edges:
    """The symmetric upright hammer's outer stroke edges, from the drawing constants."""
    m = ic_menu
    half = m.MENU_LINE / 2
    peen_top = m.SYM_HEAD_TOP + m.SYM_HEAD_PEEN_INSET
    return {
        "handle butt": (0, m.SYM_HANDLE_BOTTOM + half),
        "peen top corner": (m.SYM_HEAD_RIGHT + half, peen_top),
        "peen top edge": (m.SYM_HEAD_RIGHT, peen_top - half),
        "head top": (m.SYM_HEAD_TAPER_X, m.SYM_HEAD_TOP - half),
        "face bottom": (m.SYM_HEAD_LEFT - half, m.SYM_HEAD_BOTTOM - m.HEAD_FACE_ROUND),
        "face top": (m.SYM_HEAD_LEFT - half, m.SYM_HEAD_TOP + m.HEAD_FACE_ROUND),
    }


def _tag_edges() -> _Edges:
    """The upright tag's outer stroke edges, from the drawing constants alone."""
    m = ic_menu
    half = m.MENU_LINE / 2
    return {
        "point": (0, m.TAG_TOP - half),
        "foot": (0, m.TAG_FOOT + half),
        "left side": (-m.TAG_HALF - half, m.TAG_SHOULDER),
        "right side": (m.TAG_HALF + half, m.TAG_SHOULDER),
    }


def _vinyl_edges() -> _Edges:
    """The upright sideways vinyl's outer stroke edges, from the drawing constants."""
    m = ic_menu
    half = m.MENU_LINE / 2
    return {
        "top": (0, -m.VINYL_RY - half),
        "bottom": (0, m.VINYL_RY + half),
        "left": (-m.VINYL_RX - half, 0),
        "right": (m.VINYL_RX + half, 0),
    }


class TagMenuTest(unittest.TestCase):
    """tagsmith's menu icon: symmetric hammer crossed with the tag's outline, hole, and ridges."""

    def setUp(self) -> None:
        self.text = ic_menu.menu_icon_svg("tagsmith")
        self.root = _parse(self.text)

    def test_every_drawn_part_is_the_one_ink(self) -> None:
        painted = {
            element.get(attribute)
            for element in _drawn(self.root)
            for attribute in ("fill", "stroke")
            if element.get(attribute) not in (None, "none")
        }
        self.assertEqual({ic_menu.MENU_INK}, painted)
        self.assertNotIn("opacity", self.text)
        self.assertNotIn('class="mic"', self.text)

    def test_tag_outline_and_ridges_use_their_settled_widths(self) -> None:
        widths = {
            e.get("stroke-width") for e in _drawn(self.root) if e.get("stroke-width")
        }
        self.assertEqual(
            {str(ic_menu.MENU_LINE), str(ic_menu.TAG_RIDGE_STROKE)}, widths
        )

    def test_the_tag_has_its_outline_hole_and_ridges(self) -> None:
        tag = _by_class(self.root, "tag")
        classes = [e.get("class") for e in tag.iter() if e.get("class")]
        self.assertEqual(["tag", "outline", "hole", "ridges"], classes)
        outline = _by_class(self.root, "outline")
        self.assertTrue(outline.get("d", "").endswith("Z"))
        self.assertEqual("none", outline.get("fill"))
        self.assertEqual(ic_menu.MENU_INK, _by_class(self.root, "hole").get("fill"))
        self.assertEqual(ic_menu.MENU_INK, _by_class(self.root, "ridges").get("stroke"))

    def test_the_tools_cross_at_the_app_icons_tilt_with_the_hammer_in_front(
        self,
    ) -> None:
        tag_turn = f'<g transform="rotate({ic_art.TILT_DEG})"><g class="tag"'
        hammer_turn = f'<g transform="rotate({-ic_art.TILT_DEG})"><g class="hammer"'
        self.assertIn(tag_turn, self.text)
        self.assertLess(self.text.index(tag_turn), self.text.index(hammer_turn))

    def test_the_tag_alone_is_parted_by_the_handle(self) -> None:
        masked = [e for e in self.root.iter() if e.get("mask")]
        self.assertEqual(1, len(masked))
        self.assertEqual("url(#handle-gap)", masked[0].get("mask"))
        classes = {e.get("class") for e in masked[0].iter()} - {None}
        self.assertEqual({"tag", "outline", "hole", "ridges"}, classes)

    def test_the_frame_holds_the_tag_and_the_hammer(self) -> None:
        x, y, side, height = _view_box(self.root)
        self.assertEqual(side, height)
        tilt = ic_art.TILT_DEG
        edges = {
            **{k: _turned(px, py, tilt) for k, (px, py) in _tag_edges().items()},
            **{
                k: _turned(px, py, -tilt) for k, (px, py) in _sym_hammer_edges().items()
            },
        }
        for name, (px, py) in edges.items():
            with self.subTest(edge=name):
                self.assertTrue(x <= px <= x + side, name)
                self.assertTrue(y <= py <= y + side, name)

    def test_a_line_is_about_two_pixels_and_the_tag_stays_open(self) -> None:
        inside = 2 * ic_menu.TAG_HALF - ic_menu.MENU_LINE
        for side in _RETINA_SIDES:
            with self.subTest(side=side):
                width = _pixels(ic_menu.MENU_LINE, self.root, side)
                self.assertTrue(1.5 <= width <= 2.5, width)
                self.assertGreaterEqual(_pixels(inside, self.root, side), 4)


class AlbumsmithMenuTest(unittest.TestCase):
    """albumsmith's menu icon: symmetric hammer crossed with slender sideways vinyl."""

    def setUp(self) -> None:
        self.text = ic_menu.menu_icon_svg("albumsmith")
        self.root = _parse(self.text)

    def test_every_drawn_part_is_the_one_ink(self) -> None:
        painted = {
            element.get(attribute)
            for element in _drawn(self.root)
            for attribute in ("fill", "stroke")
            if element.get(attribute) not in (None, "none")
        }
        self.assertEqual({ic_menu.MENU_INK}, painted)
        self.assertNotIn("opacity", self.text)

    def test_the_vinyl_has_its_outline_and_solid_center_label(self) -> None:
        vinyl = _by_class(self.root, "vinyl")
        classes = [e.get("class") for e in vinyl.iter() if e.get("class")]
        self.assertEqual(["vinyl", "outline", "label"], classes)
        self.assertEqual("none", _by_class(self.root, "outline").get("fill"))
        self.assertEqual(ic_menu.MENU_INK, _by_class(self.root, "label").get("fill"))

    def test_the_frame_holds_the_vinyl_and_the_hammer(self) -> None:
        x, y, side, height = _view_box(self.root)
        self.assertEqual(side, height)
        tilt = ic_art.TILT_DEG
        edges = {
            **{k: _turned(px, py, tilt) for k, (px, py) in _vinyl_edges().items()},
            **{
                k: _turned(px, py, -tilt) for k, (px, py) in _sym_hammer_edges().items()
            },
        }
        for name, (px, py) in edges.items():
            with self.subTest(edge=name):
                self.assertTrue(x <= px <= x + side, name)
                self.assertTrue(y <= py <= y + side, name)
