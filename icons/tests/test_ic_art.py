"""The icon art: palette, construction and detail levels."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

import _ic_fixtures  # noqa: F401 - src/ on sys.path

import ic_art

_SVG = "{http://www.w3.org/2000/svg}"


def _parse(text: str) -> ET.Element:
    """The SVG's root element; a parse error fails the test.

    The stdlib parser is safe here: the text is ic_art's own output, never untrusted input.
    """
    return ET.fromstring(text)


class PaletteTest(unittest.TestCase):
    def test_every_app_icon_carries_the_settled_colors(self) -> None:
        for app in ic_art.APPS:
            text = ic_art.app_icon_svg(app, small=False)
            for color in (
                "#3d1015",
                "#1a0507",
                "#2a0a0e",
                "#eceef0",
                "#8d949b",
                "#f7b98f",
                "#b8643a",
                "#a4abb1",
                # the handle's three stops and the wrap, drawn at full detail only
                "#7f868d",
                "#b3b9bf",
                "#6e757c",
                "#3f444a",
            ):
                self.assertIn(color, text, f"{app}: {color}")

    def test_no_gold_remains(self) -> None:
        for text in (ic_art.favicon_svg(), ic_art.home_icon_svg()):
            self.assertNotIn("#ffd27a", text)
            self.assertNotIn("#ffe3a3", text)


class ConstructionTest(unittest.TestCase):
    def test_the_guitar_and_hammer_cross_at_the_tilt(self) -> None:
        text = ic_art.app_icon_svg("monitor", small=False)
        self.assertIn("rotate(42)", text)
        self.assertIn("rotate(-42)", text)
        # the hammer is drawn after the guitar, so it is in front
        self.assertLess(text.index("rotate(42)"), text.index("rotate(-42)"))

    def test_frets_follow_a_real_fretboard(self) -> None:
        self.assertAlmostEqual(ic_art.fret_y(12), -228 + 350)
        self.assertLess(ic_art.fret_y(1), ic_art.fret_y(2))

    def test_the_full_art_draws_the_chosen_frets_and_dots(self) -> None:
        text = ic_art.app_icon_svg("relay", small=False)
        self.assertEqual(ic_art.DRAWN_FRETS, text.count('class="fret"'))
        self.assertEqual(len(ic_art.DOT_FRETS), text.count('class="dot"'))


class DetailTest(unittest.TestCase):
    def test_small_art_drops_what_cannot_show(self) -> None:
        text = ic_art.app_icon_svg("scrobbler", small=True)
        for detail in (
            'class="fret"',
            'class="dot"',
            'class="tuner"',
            'class="bevel"',
            'class="wrap"',
        ):
            self.assertNotIn(detail, text)

    def test_small_art_keeps_the_badge(self) -> None:
        self.assertIn('class="badge"', ic_art.app_icon_svg("scrobbler", small=True))

    def test_each_app_has_its_own_sign(self) -> None:
        signs = {app: ic_art.sign(app) for app in ic_art.APPS}
        self.assertEqual(4, len(set(signs.values())))

    def test_each_icon_draws_its_own_apps_sign(self) -> None:
        # Each sign's telltale shape, stated here rather than read from ic_art, so a swap
        # of two entries in its app-to-sign mapping fails: the scrobbler's top line, the
        # monitor's ring, the relay's outer arc, the launcher's gear hub.
        telltales = {
            "scrobbler": '<path d="M-62 -48 H62"/>',
            "monitor": '<circle r="56"',
            "relay": "A100 100",
            "launcher": '<circle r="40"',
        }
        for app in ic_art.APPS:
            for small in (False, True):
                with self.subTest(app=app, small=small):
                    text = ic_art.app_icon_svg(app, small=small)
                    self.assertIn(ic_art.sign(app), text)
                    self.assertIn(telltales[app], text)
                    for other, telltale in telltales.items():
                        if other != app:
                            self.assertNotIn(telltale, text)


class DocumentTest(unittest.TestCase):
    def test_each_document_parses_and_has_its_box(self) -> None:
        cases = {
            ic_art.app_icon_svg("monitor", small=False): "0 0 1024 1024",
            ic_art.favicon_svg(): "100 100 824 824",
            ic_art.home_icon_svg(): "100 100 824 824",
        }
        for text, box in cases.items():
            root = _parse(text)
            self.assertEqual(f"{_SVG}svg", root.tag)
            self.assertEqual(box, root.get("viewBox"))

    def test_the_home_icon_is_square(self) -> None:
        # iOS rounds it; a rounded tile would show its corners twice
        self.assertNotIn('rx="185"', ic_art.home_icon_svg())

    def test_only_app_icons_cast_a_shadow(self) -> None:
        self.assertIn(
            'filter="url(#shadow)"', ic_art.app_icon_svg("relay", small=False)
        )
        self.assertNotIn('filter="url(#shadow)"', ic_art.favicon_svg())


class RendererTest(unittest.TestCase):
    def test_the_shadow_uses_only_svg_1_1_filter_primitives(self) -> None:
        # Inkscape, which renders the PNG and every .icns image, drops an element whose
        # filter holds the SVG 2 feDropShadow: the whole tile vanished in the first render.
        text = ic_art.app_icon_svg("relay", small=False)
        self.assertNotIn("feDropShadow", text)
        self.assertIn("feGaussianBlur", text)
