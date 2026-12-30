"""The icon art: palette, construction and detail levels."""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

import _ic_fixtures  # noqa: F401 - src/ on sys.path

import ic_art

_SVG = "{http://www.w3.org/2000/svg}"
#: The grounds of the apps that leave the family's red: top, bottom and channel, stated
#: here rather than read from ic_art, so a changed color fails.
_SETTLED_GROUNDS: dict[ic_art.App, tuple[str, str, str]] = {
    "lyricsmith": ("#163a6b", "#081a36", "#0f2a50"),
    "tagsmith": ("#12545c", "#062a30", "#0a3036"),
    "albumsmith": ("#4a1d6b", "#1d082e", "#301148"),
}
#: The owner's pick for tagsmith's tag (draft A), its ink stood in by the channel.
_TAG_OUTLINE = (
    '<path d="M0 -392 L81 -300 V302 Q81 330 53 330 H-53 Q-81 330 -81 302 V-300 Z" '
    'fill="url(#copper)"/>'
)
_TAG_STRING = (
    '<path d="M0 -318 Q-60 -400 -22 -460" fill="none" stroke="#eceef0" '
    'stroke-width="12" stroke-linecap="round"/>'
)
_TAG_NOTE = (
    '<g fill="#0a3036" opacity=".85"><circle cx="-16" cy="-150" r="27"/>'
    '<rect x="5" y="-238" width="12" height="90" rx="5"/>'
    '<path d="M17 -238 Q54 -225 56 -190 Q38 -209 17 -206 Z"/></g>'
)
_TAG_FULL_LINES = (
    '<g stroke="#0a3036" stroke-width="18" stroke-linecap="round" opacity=".75">'
    '<path d="M-46 140 H46"/><path d="M-46 196 H46"/><path d="M-46 252 H22"/></g>'
)


def _parse(text: str) -> ET.Element:
    """The SVG's root element; a parse error fails the test.

    The stdlib parser is safe here: the text is ic_art's own output, never untrusted input.
    """
    return ET.fromstring(text)


class PaletteTest(unittest.TestCase):
    def test_every_app_icon_carries_the_settled_colors(self) -> None:
        for app in ic_art.APPS:
            text = ic_art.app_icon_svg(app, small=False)
            # each app's own ground: navy for lyricsmith, teal for tagsmith, red for
            # the listensmith family
            ground = _SETTLED_GROUNDS.get(app, ("#3d1015", "#1a0507", "#2a0a0e"))
            for color in (
                *ground,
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


def _ground_stops(text: str) -> tuple[str | None, str | None]:
    """The two stop colors of the SVG's `ground` gradient, top first."""
    gradient = _parse(text).find(f".//{_SVG}linearGradient[@id='ground']")
    assert gradient is not None, "no ground gradient"
    top, bottom = gradient.findall(f"{_SVG}stop")
    return top.get("stop-color"), bottom.get("stop-color")


class GroundTest(unittest.TestCase):
    """Each app's ground: lyricsmith's navy and tagsmith's teal, each apart from the red."""

    def test_lyricsmith_is_navy_tagsmith_teal_and_every_other_app_red(self) -> None:
        for app in ic_art.APPS:
            for small in (False, True):
                with self.subTest(app=app, small=small):
                    text = ic_art.app_icon_svg(app, small=small)
                    top, bottom, _ = _SETTLED_GROUNDS.get(
                        app, (ic_art.GROUND.top, ic_art.GROUND.bottom, "")
                    )
                    self.assertEqual(_ground_stops(text), (top, bottom))

    def test_lyricsmith_channel_strokes_follow_its_ground(self) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("lyricsmith", small=small)
                self.assertIn(ic_art.LYRICSMITH_GROUND.channel, text)
                self.assertNotIn(ic_art.GROUND.channel, text)
                self.assertNotIn(ic_art.GROUND.top, text)
                self.assertNotIn(ic_art.GROUND.bottom, text)

    def test_the_red_apps_hold_no_navy_and_no_teal(self) -> None:
        for app in ic_art.BADGED_APPS:
            text = ic_art.app_icon_svg(app, small=False)
            for colors in _SETTLED_GROUNDS.values():
                for color in colors:
                    self.assertNotIn(color, text, f"{app}: {color}")

    def test_tagsmith_strokes_follow_its_teal_ground_and_hold_no_other(self) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("tagsmith", small=small)
                self.assertIn(ic_art.TAGSMITH_GROUND.channel, text)
                for other in (ic_art.GROUND, ic_art.LYRICSMITH_GROUND):
                    for color in (other.top, other.bottom, other.channel):
                        self.assertNotIn(color, text)

    def test_the_favicon_and_home_icon_keep_red(self) -> None:
        for text in (ic_art.favicon_svg(), ic_art.home_icon_svg()):
            self.assertEqual(
                _ground_stops(text), (ic_art.GROUND.top, ic_art.GROUND.bottom)
            )

    def test_the_grounds_are_settled(self) -> None:
        self.assertEqual(
            ("#3d1015", "#1a0507", "#2a0a0e"),
            (ic_art.GROUND.top, ic_art.GROUND.bottom, ic_art.GROUND.channel),
        )
        for app, settled in _SETTLED_GROUNDS.items():
            ground = ic_art.ground_of(app)
            self.assertEqual(settled, (ground.top, ground.bottom, ground.channel))

    def test_ground_of_names_each_apps_own_ground_and_red_for_the_rest(self) -> None:
        self.assertIs(ic_art.LYRICSMITH_GROUND, ic_art.ground_of("lyricsmith"))
        self.assertIs(ic_art.TAGSMITH_GROUND, ic_art.ground_of("tagsmith"))
        self.assertIs(ic_art.ALBUMSMITH_GROUND, ic_art.ground_of("albumsmith"))
        for app in ic_art.BADGED_APPS:
            self.assertIs(ic_art.GROUND, ic_art.ground_of(app))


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
        text = ic_art.app_icon_svg("apple-music", small=True)
        for detail in (
            'class="fret"',
            'class="dot"',
            'class="tuner"',
            'class="bevel"',
            'class="wrap"',
        ):
            self.assertNotIn(detail, text)

    def test_small_art_keeps_the_badge(self) -> None:
        self.assertIn('class="badge"', ic_art.app_icon_svg("apple-music", small=True))

    def test_each_app_has_its_own_sign(self) -> None:
        # `tray` intentionally reuses `monitor`'s ring-and-dot sign.
        self.assertEqual(
            ic_art.sign("monitor", ic_art.GROUND.channel),
            ic_art.sign("tray", ic_art.GROUND.channel),
        )
        distinct = tuple(app for app in ic_art.BADGED_APPS if app != "tray")
        signs = {app: ic_art.sign(app, ic_art.GROUND.channel) for app in distinct}
        self.assertEqual(len(distinct), len(set(signs.values())))

    def test_tray_reuses_monitor_artwork(self) -> None:
        self.assertIn("tray", ic_art.BADGED_APPS)
        for small in (False, True):
            with self.subTest(small=small):
                self.assertEqual(
                    ic_art.app_icon_svg("monitor", small=small),
                    ic_art.app_icon_svg("tray", small=small),
                )

    def test_each_icon_draws_its_own_apps_sign(self) -> None:
        # Each sign's telltale shape, stated here rather than read from ic_art, so a swap
        # of two entries in its app-to-sign mapping fails: the Apple Music adapter's beam,
        # the monitor's (and tray's) ring, the relay's outer arc, the launcher's gear hub,
        # and the podcasts broadcast tower's outer arc.
        telltales = {
            "apple-music": '<path d="M-24 -52 L54 -68 L54 -36 L-24 -20 Z"/>',
            "monitor": '<circle r="56"',
            "tray": '<circle r="56"',
            "relay": "A100 100",
            "launcher": '<circle r="40"',
            "podcasts": "A72 72 0 1 1 59.0 31.3",
        }
        for app in ic_art.BADGED_APPS:
            for small in (False, True):
                with self.subTest(app=app, small=small):
                    text = ic_art.app_icon_svg(app, small=small)
                    self.assertIn(ic_art.sign(app, ic_art.GROUND.channel), text)
                    self.assertIn(telltales[app], text)
                    for other, telltale in telltales.items():
                        if other != app and telltale != telltales[app]:
                            self.assertNotIn(telltale, text)


class AppsTest(unittest.TestCase):
    """Every app the art draws: the badged family, then the unbadged apps."""

    def test_every_badged_app_and_unbadged_app_is_an_app(self) -> None:
        self.assertEqual(
            (*ic_art.BADGED_APPS, "lyricsmith", "tagsmith", "albumsmith"), ic_art.APPS
        )


class PodcastsTest(unittest.TestCase):
    """The podcasts icon: dark-red family tile, brushed-amethyst badge, copper tower."""

    def test_podcasts_is_a_badged_app_with_amethyst_badge_and_copper_tower(
        self,
    ) -> None:
        self.assertIn("podcasts", ic_art.BADGED_APPS)
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("podcasts", small=small)
                self.assertIn('id="badge-amethyst"', text)
                self.assertIn('stop-color="#c9a2de"', text)
                self.assertIn('stop-color="#7e559c"', text)
                self.assertIn('<circle r="122" fill="url(#badge-amethyst)"/>', text)
                self.assertIn(
                    f'<circle cx="0" cy="-10" r="18" fill="{ic_art.GROUND.channel}"/>',
                    text,
                )
                self.assertIn(
                    '<path d="M-11 22 L-19 72 Q0 80 19 72 L11 22 Q0 16 -11 22 Z" '
                    f'fill="{ic_art.GROUND.channel}"/>',
                    text,
                )
                self.assertIn(
                    f'<g fill="none" stroke="{ic_art.GROUND.channel}" stroke-width="14" '
                    'stroke-linecap="round">'
                    '<path d="M-34.4 14.1 A42 42 0 1 1 34.4 14.1"/>'
                    '<path d="M-59.0 31.3 A72 72 0 1 1 59.0 31.3"/></g>',
                    text,
                )

    def test_other_svgs_do_not_include_amethyst_gradient(self) -> None:
        for app in ic_art.APPS:
            if app == "podcasts":
                continue
            for small in (False, True):
                with self.subTest(app=app, small=small):
                    text = ic_art.app_icon_svg(app, small=small)
                    self.assertNotIn("badge-amethyst", text)
                    self.assertNotIn("#c9a2de", text)
                    self.assertNotIn("#7e559c", text)
        for text in (ic_art.favicon_svg(), ic_art.home_icon_svg()):
            self.assertNotIn("badge-amethyst", text)


class AppleMusicTest(unittest.TestCase):
    """The Apple Music adapter icon: dark-red family tile, brushed-rose badge, eighth notes."""

    def test_apple_music_is_a_badged_app_with_rose_badge_and_eighth_notes(
        self,
    ) -> None:
        self.assertIn("apple-music", ic_art.BADGED_APPS)
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("apple-music", small=small)
                self.assertIn('id="badge-rose"', text)
                self.assertIn('stop-color="#f596aa"', text)
                self.assertIn('stop-color="#bf3a5c"', text)
                self.assertIn('<circle r="122" fill="url(#badge-rose)"/>', text)
                self.assertIn(
                    f'<g fill="{ic_art.GROUND.channel}">'
                    '<path d="M-24 -52 L54 -68 L54 -36 L-24 -20 Z"/>',
                    text,
                )

    def test_other_svgs_do_not_include_rose_gradient(self) -> None:
        for app in ic_art.APPS:
            if app == "apple-music":
                continue
            for small in (False, True):
                with self.subTest(app=app, small=small):
                    text = ic_art.app_icon_svg(app, small=small)
                    self.assertNotIn("badge-rose", text)
                    self.assertNotIn("#f596aa", text)
                    self.assertNotIn("#bf3a5c", text)
        for text in (ic_art.favicon_svg(), ic_art.home_icon_svg()):
            self.assertNotIn("badge-rose", text)


class LyricsmithTest(unittest.TestCase):
    """The lyricsmith icon: the family's tile and hammer, a ribbon microphone for the guitar."""

    def test_the_icon_holds_the_tile_the_hammer_and_the_microphone(self) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("lyricsmith", small=small)
                self.assertIn('rx="185"', text)
                self.assertIn('filter="url(#shadow)"', text)
                self.assertIn(ic_art.HEAD_PATH, text)
                self.assertIn('class="mic"', text)
                # the grille is 116 units wide on the 1024 grid, the stem 44
                self.assertIn('x="-58" y="-392" width="116"', text)
                self.assertIn('x="-22" y="-110" width="44"', text)

    def test_the_microphone_takes_the_guitars_place_and_there_is_no_badge(self) -> None:
        text = ic_art.app_icon_svg("lyricsmith", small=False)
        self.assertNotIn(ic_art.HEADSTOCK_PATH, text)
        self.assertNotIn('class="badge"', text)
        # the microphone sits behind, at the guitar's tilt; the hammer is in front
        self.assertLess(text.index("rotate(42)"), text.index('class="mic"'))
        self.assertLess(text.index('class="mic"'), text.index("rotate(-42)"))

    def test_the_microphone_draws_the_grille_and_stem_it_is_given(self) -> None:
        drawn = ic_art.ribbon_mic(140, 52, ic_art.GROUND.channel, small=False)
        self.assertIn('x="-70" y="-392" width="140"', drawn)
        self.assertIn('x="-26" y="-110" width="52"', drawn)

    def test_the_yoke_follows_the_grille_width(self) -> None:
        # a 140-wide grille has a half-width of 70, and the yoke reaches 18 past it
        drawn = ic_art.ribbon_mic(140, 52, ic_art.GROUND.channel, small=False)
        self.assertIn('d="M-88 -236 V-150', drawn)
        self.assertIn("Q88 -112 88 -150 V-236", drawn)

    def test_the_app_icon_keeps_its_long_stem(self) -> None:
        # the menu icon draws its own stem on its own grid; the app icon's stays long
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("lyricsmith", small=small)
                self.assertIn('x="-22" y="-110" width="44" height="440"', text)

    def test_small_art_draws_fewer_ribs(self) -> None:
        full = ic_art.app_icon_svg("lyricsmith", small=False)
        small = ic_art.app_icon_svg("lyricsmith", small=True)
        self.assertEqual(len(ic_art.MIC_RIB_YS), full.count('class="rib"'))
        self.assertEqual(len(ic_art.MIC_SMALL_RIB_YS), small.count('class="rib"'))
        self.assertLess(len(ic_art.MIC_SMALL_RIB_YS), len(ic_art.MIC_RIB_YS))


class TagsmithTest(unittest.TestCase):
    """The tagsmith icon: the family's tile and hammer, a copper price tag for the guitar."""

    def test_the_icon_holds_the_tile_the_hammer_and_the_tag(self) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("tagsmith", small=small)
                self.assertIn('rx="185"', text)
                self.assertIn('filter="url(#shadow)"', text)
                self.assertIn(ic_art.HEAD_PATH, text)
                self.assertIn('<g class="tag">', text)
                self.assertIn(_TAG_OUTLINE, text)
                self.assertIn(_TAG_NOTE, text)
                self.assertIn('<circle cx="0" cy="-318"', text)

    def test_the_tag_takes_the_guitars_place_with_no_microphone_and_no_badge(
        self,
    ) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("tagsmith", small=small)
                self.assertNotIn('class="mic"', text)
                self.assertNotIn(ic_art.HEADSTOCK_PATH, text)
                self.assertNotIn('class="badge"', text)
                # the tag sits behind, at the guitar's tilt; the hammer is in front
                self.assertLess(text.index("rotate(42)"), text.index('<g class="tag">'))
                self.assertLess(
                    text.index('<g class="tag">'), text.index("rotate(-42)")
                )

    def test_the_full_tag_matches_the_owners_pick(self) -> None:
        text = ic_art.app_icon_svg("tagsmith", small=False)
        self.assertIn('<circle cx="0" cy="-318" r="22" fill="#0a3036"/>', text)
        self.assertIn(_TAG_STRING, text)
        self.assertIn(_TAG_FULL_LINES, text)
        self.assertIn(
            '<path d="M0 -198 V320" stroke="#0a3036" stroke-width="116"', text
        )

    def test_the_small_tag_drops_the_string_and_draws_two_bolder_lines(self) -> None:
        text = ic_art.app_icon_svg("tagsmith", small=True)
        self.assertNotIn('stroke="#eceef0"', text)
        self.assertNotIn(_TAG_FULL_LINES, text)
        (lines,) = [
            g
            for g in _parse(text).iter(f"{_SVG}g")
            if g.get("stroke") == ic_art.TAGSMITH_GROUND.channel
            and g.get("opacity") == ".75"
        ]
        self.assertEqual(2, len(lines.findall(f"{_SVG}path")))
        self.assertGreater(float(lines.get("stroke-width", "0")), 18)


class AlbumsmithTest(unittest.TestCase):
    """The albumsmith icon: royal plum tile, hammer, and slender sideways copper vinyl."""

    def test_the_icon_holds_the_tile_the_hammer_and_the_vinyl(self) -> None:
        for small in (False, True):
            with self.subTest(small=small):
                text = ic_art.app_icon_svg("albumsmith", small=small)
                self.assertIn('rx="185"', text)
                self.assertIn('filter="url(#shadow)"', text)
                self.assertIn(ic_art.HEAD_PATH, text)
                self.assertIn('<g class="vinyl">', text)
                self.assertIn('class="label"', text)
                self.assertIn('class="spindle"', text)
                self.assertNotIn('class="badge"', text)
                self.assertNotIn(ic_art.HEADSTOCK_PATH, text)
                self.assertLess(
                    text.index("rotate(42)"), text.index('<g class="vinyl">')
                )
                self.assertLess(
                    text.index('<g class="vinyl">'), text.index("rotate(-42)")
                )

    def test_full_vinyl_has_sheen_four_grooves_and_inner_ring(self) -> None:
        text = ic_art.app_icon_svg("albumsmith", small=False)
        self.assertEqual(4, text.count('class="groove"'))
        self.assertIn('class="sheen"', text)
        self.assertIn('class="label-ring"', text)
        self.assertIn(ic_art.ALBUMSMITH_GROUND.channel, text)

    def test_small_vinyl_drops_sheen_and_inner_ring_and_draws_two_grooves(
        self,
    ) -> None:
        text = ic_art.app_icon_svg("albumsmith", small=True)
        self.assertEqual(2, text.count('class="groove"'))
        self.assertNotIn('class="sheen"', text)
        self.assertNotIn('class="label-ring"', text)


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
