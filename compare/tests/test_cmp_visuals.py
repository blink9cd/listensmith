"""Tests for offline SVG, Markdown, and HTML renderers in cmp_visuals."""

from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cmp_types  # noqa: E402 - compare/src added above
import cmp_visuals  # noqa: E402 - compare/src added above


def _sample_card() -> cmp_types.TasteCard:
    return cmp_types.TasteCard(
        label="Listener A",
        total_plays=1234,
        artists=(
            cmp_types.CardArtist(artist="Boards of Canada", plays=210),
            cmp_types.CardArtist(artist="Autechre", plays=145),
            cmp_types.CardArtist(artist="Aphex Twin", plays=98),
        ),
        albums=(
            cmp_types.CardAlbum(
                artist="Boards of Canada",
                album="Music Has the Right to Children",
                plays=120,
            ),
            cmp_types.CardAlbum(
                artist="Autechre",
                album="LP5",
                plays=1,
            ),
            cmp_types.CardAlbum(
                artist="Very Long Artist Name That Should Truncate Cleanly",
                album="An Extraordinarily Long Album Title Beyond Tile Width",
                plays=42,
            ),
        ),
        tracks=(
            cmp_types.CardTrack(
                artist="Boards of Canada",
                track="Roygbiv",
                plays=55,
            ),
            cmp_types.CardTrack(
                artist="Autechre",
                track="Rae",
                plays=34,
            ),
            cmp_types.CardTrack(
                artist="Very Long Artist Name That Should Truncate Cleanly",
                track="An Extraordinarily Long Track Title That Needs Ellipsis",
                plays=1,
            ),
        ),
    )


def _sample_report() -> cmp_types.CompareReport:
    return cmp_types.CompareReport(
        left_label="Listener A",
        right_label="Listener B",
        compatibility_pct=78.5,
        tier="Kindred Spirits",
        shared_count=2,
        shared_artists=(
            cmp_types.SharedArtist(
                artist="Boards of Canada", left_plays=210, right_plays=180
            ),
            cmp_types.SharedArtist(artist="Autechre", left_plays=145, right_plays=64),
        ),
        recommended_for_left=(
            cmp_types.CardArtist(artist="Squarepusher", plays=95),
            cmp_types.CardArtist(artist="Plaid", plays=40),
        ),
        recommended_for_right=(cmp_types.CardArtist(artist="Aphex Twin", plays=98),),
    )


class AlbumCollageSvgTest(unittest.TestCase):
    def test_renders_3x3_collage_as_valid_offline_svg(self) -> None:
        card = _sample_card()
        svg = cmp_visuals.render_album_collage_svg(card, grid=3)

        root = ET.fromstring(svg)
        self.assertEqual(root.attrib["width"], "900")
        self.assertEqual(root.attrib["height"], "960")
        self.assertEqual(root.attrib["viewBox"], "0 0 900 960")
        self.assertIn("Listener A", svg)
        self.assertIn("Boards of Canada", svg)
        self.assertIn("120 plays", svg)
        self.assertIn("1 play", svg)
        self.assertIn("linearGradient", svg)
        self.assertIn('<clipPath id="tile-clip-0">', svg)
        self.assertIn('clip-path="url(#tile-clip-0)"', svg)
        self.assertIn("#0b0d14", svg)
        self.assertIn("#fbbf24", svg)
        self.assertNotIn("http://", svg.replace("http://www.w3.org/2000/svg", ""))
        self.assertNotIn("https://", svg)

        # Deterministic across repeated calls.
        self.assertEqual(svg, cmp_visuals.render_album_collage_svg(card, grid=3))

    def test_renders_5x5_collage_with_custom_title(self) -> None:
        card = _sample_card()
        svg = cmp_visuals.render_album_collage_svg(
            card, grid=5, title="Top 25 Heavy Rotation"
        )
        root = ET.fromstring(svg)
        self.assertEqual(root.attrib["width"], "900")
        self.assertIn("Top 25 Heavy Rotation", svg)

    def test_xml_escapes_special_characters_and_strips_control_chars(self) -> None:
        card = cmp_types.TasteCard(
            label='A & B <"Test">\x00\x0b',
            total_plays=10,
            artists=(),
            albums=(
                cmp_types.CardAlbum(
                    artist="Simon & Garfunkel <Duo>\x1f",
                    album='Bookends "Deluxe" & More\x08',
                    plays=10,
                ),
            ),
            tracks=(),
        )
        svg = cmp_visuals.render_album_collage_svg(
            card, grid=3, title='Collage <3x3> & "Friends"'
        )
        ET.fromstring(svg)
        self.assertIn("&amp;", svg)
        self.assertIn("&lt;", svg)
        self.assertNotIn("<Duo>", svg)
        self.assertNotIn("\x00", svg)
        self.assertNotIn("\x1f", svg)

    def test_rejects_unsupported_grid_sizes(self) -> None:
        card = _sample_card()
        for bad_grid in (0, 2, 4, 6, -3):
            with self.assertRaises(ValueError):
                cmp_visuals.render_album_collage_svg(card, grid=bad_grid)


class ListeningReceiptSvgTest(unittest.TestCase):
    def test_renders_9x16_receipt_with_tracks_and_barcode(self) -> None:
        card = _sample_card()
        svg = cmp_visuals.render_listening_receipt_svg(card)

        root = ET.fromstring(svg)
        self.assertEqual(root.attrib["width"], "540")
        self.assertEqual(root.attrib["height"], "960")
        self.assertEqual(root.attrib["viewBox"], "0 0 540 960")
        self.assertIn("LISTENSMITH RECEIPT", svg)
        self.assertIn("Roygbiv", svg)
        self.assertIn("1,234", svg)
        self.assertIn("#0b0d14", svg)
        self.assertIn("#141826", svg)
        self.assertIn("#f8f5ee", svg)
        self.assertIn("#fbbf24", svg)
        self.assertIn('data-role="barcode"', svg)
        self.assertNotIn("http://", svg.replace("http://www.w3.org/2000/svg", ""))
        self.assertNotIn("https://", svg)

        # Deterministic across repeated calls.
        self.assertEqual(svg, cmp_visuals.render_listening_receipt_svg(card))

    def test_falls_back_to_artists_when_tracks_empty(self) -> None:
        card = cmp_types.TasteCard(
            label="Artist Only",
            total_plays=355,
            artists=_sample_card().artists,
            albums=(),
            tracks=(),
        )
        svg = cmp_visuals.render_listening_receipt_svg(card, top=2)
        ET.fromstring(svg)
        self.assertIn("Boards of Canada", svg)
        self.assertIn("Autechre", svg)
        self.assertNotIn("Aphex Twin", svg)

    def test_handles_empty_tracks_and_empty_artists(self) -> None:
        card = cmp_types.TasteCard(
            label="Empty Listener",
            total_plays=0,
            artists=(),
            albums=(),
            tracks=(),
        )
        svg = cmp_visuals.render_listening_receipt_svg(card, top=1)
        ET.fromstring(svg)
        self.assertIn("No plays recorded", svg)

    def test_xml_escapes_special_characters_in_receipt(self) -> None:
        card = cmp_types.TasteCard(
            label='Rock & Roll <"Live">',
            total_plays=7,
            artists=(),
            albums=(),
            tracks=(
                cmp_types.CardTrack(
                    artist="Crosby, Stills & Nash",
                    track='Suite: Judy <Blue> "Eyes"',
                    plays=7,
                ),
            ),
        )
        svg = cmp_visuals.render_listening_receipt_svg(
            card, title='Receipt <9:16> & "Stats"', top=20
        )
        ET.fromstring(svg)
        self.assertIn("&amp;", svg)
        self.assertIn("&lt;", svg)
        self.assertNotIn("<Blue>", svg)

    def test_rejects_out_of_range_top(self) -> None:
        card = _sample_card()
        for bad_top in (-1, 0, 21, 100):
            with self.assertRaises(ValueError):
                cmp_visuals.render_listening_receipt_svg(card, top=bad_top)


class CompareMarkdownTest(unittest.TestCase):
    def test_renders_populated_compare_markdown(self) -> None:
        md = cmp_visuals.render_compare_markdown(_sample_report())
        self.assertIn("Listener A", md)
        self.assertIn("Listener B", md)
        self.assertIn("78.5%", md)
        self.assertIn("Kindred Spirits", md)
        self.assertIn("| Boards of Canada | 210 | 180 |", md)
        self.assertIn("Squarepusher", md)
        self.assertIn("Aphex Twin", md)

    def test_renders_empty_sections_and_escapes_pipes(self) -> None:
        report = cmp_types.CompareReport(
            left_label="A|1",
            right_label="B|2",
            compatibility_pct=0.0,
            tier="Parallel Universes",
            shared_count=0,
            shared_artists=(),
            recommended_for_left=(),
            recommended_for_right=(),
        )
        md = cmp_visuals.render_compare_markdown(report)
        self.assertIn("0.0%", md)
        self.assertIn("No shared artists", md)
        self.assertIn("No recommendations", md)

    def test_escapes_pipes_and_sanitizes_newlines_in_markdown(self) -> None:
        report = cmp_types.CompareReport(
            left_label="Left\nInjected",
            right_label="Right\rLine",
            compatibility_pct=50.0,
            tier="Solid\nOverlap",
            shared_count=1,
            shared_artists=(
                cmp_types.SharedArtist(artist="Pipe|Band", left_plays=5, right_plays=3),
            ),
            recommended_for_left=(cmp_types.CardArtist(artist="Rec\nArtist", plays=4),),
            recommended_for_right=(),
        )
        md = cmp_visuals.render_compare_markdown(report)
        self.assertIn("# Taste Blend: Left Injected & Right Line", md)
        self.assertIn("- **Tier:** Solid Overlap", md)
        self.assertIn(r"| Pipe\|Band | 5 | 3 |", md)
        self.assertIn("- **Rec Artist** (4 plays)", md)


class CompareHtmlTest(unittest.TestCase):
    def test_renders_self_contained_dark_mode_html(self) -> None:
        html_doc = cmp_visuals.render_compare_html(_sample_report())
        self.assertTrue(html_doc.startswith("<!DOCTYPE html>"))
        self.assertIn("<style>", html_doc)
        self.assertIn("78.5%", html_doc)
        self.assertIn("Kindred Spirits", html_doc)
        self.assertIn("Boards of Canada", html_doc)
        self.assertIn("Squarepusher", html_doc)
        self.assertIn("Aphex Twin", html_doc)
        self.assertIn("#0b0d14", html_doc)
        self.assertIn("#141826", html_doc)
        self.assertIn("#f8f5ee", html_doc)
        self.assertIn("#fbbf24", html_doc)
        self.assertIn("#fb7185", html_doc)
        self.assertNotIn("http://", html_doc)
        self.assertNotIn("https://", html_doc)

    def test_escapes_html_and_handles_empty_sections(self) -> None:
        report = cmp_types.CompareReport(
            left_label='<script>alert("L")</script>',
            right_label="Right & Co",
            compatibility_pct=12.3,
            tier='<b>"Rare"</b>',
            shared_count=0,
            shared_artists=(),
            recommended_for_left=(),
            recommended_for_right=(),
        )
        html_doc = cmp_visuals.render_compare_html(report)
        self.assertNotIn("<script>alert", html_doc)
        self.assertIn("&lt;script&gt;", html_doc)
        self.assertIn("Right &amp; Co", html_doc)
        self.assertIn("No shared artists yet.", html_doc)
        self.assertIn("No recommendations yet.", html_doc)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
