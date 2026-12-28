"""Tests for rl_ttml: Apple/lyricsmith TTML word timing, duet sides, x-bg, and XML safety."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic Hypothesis profile
import _rl_fixtures
import rl_offsets
import rl_resources
import rl_ttml
from hypothesis import given
from hypothesis import strategies as st
from rl_types import BackgroundLine, Line, TimedLyrics, Word

#: Placeholder path; lyricsmith's sample TTML fixture does not ship in standalone exports.
JFK_TTML = Path("jfk.ttml")

#: Minimal valid TTML wrapper for unit tests.
NS = (
    'xmlns="http://www.w3.org/ns/ttml" '
    'xmlns:ttm="http://www.w3.org/ns/ttml#metadata" '
    'xmlns:itunes="http://music.apple.com/lyric-ttml-internal"'
)


class ParseTimeTest(unittest.TestCase):
    def test_clock_and_seconds_forms(self) -> None:
        self.assertEqual(rl_ttml.parse_time_ms("00:00:00.421"), 421)
        self.assertEqual(rl_ttml.parse_time_ms("01:02:03.4"), 3_723_400)
        self.assertEqual(rl_ttml.parse_time_ms("02:15.50"), 135_500)
        self.assertEqual(rl_ttml.parse_time_ms("00:10"), 10_000)
        self.assertEqual(rl_ttml.parse_time_ms("12.345s"), 12_345)
        self.assertEqual(rl_ttml.parse_time_ms("5s"), 5_000)

    def test_invalid_timestamps_return_none(self) -> None:
        for bad in (None, "", "abc", "00:99.00", "10ms", "-1s", "1:2:3:4"):
            self.assertIsNone(rl_ttml.parse_time_ms(bad))


class ParseTtmlTest(unittest.TestCase):
    @unittest.skip("lyricsmith sample fixture not present in standalone export")
    def test_parses_lyricsmith_jfk_sample_fixture(self) -> None:
        parsed = rl_ttml.read_ttml(JFK_TTML)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(len(parsed.lines), 3)
        first = parsed.lines[0]
        self.assertEqual(first.ms, 421)
        self.assertEqual(first.end, 2324)
        self.assertEqual(first.text, "And so my fellow Americans,")
        self.assertIsNone(first.side)
        self.assertIsNone(first.bg)
        self.assertEqual(
            first.words[:2],
            (Word(421, "And", end=621), Word(641, "so", end=942)),
        )

    def test_duet_sides_follow_amll_alternation_rule(self) -> None:
        xml = f"""<tt {NS}>
          <head><metadata>
            <ttm:agent type="person" xml:id="v1"/>
            <ttm:agent type="person" xml:id="v2"/>
            <ttm:agent type="group" xml:id="g1"/>
          </metadata></head>
          <body><div>
            <p begin="00:01.000" end="00:02.000" ttm:agent="v1">First</p>
            <p begin="00:02.000" end="00:03.000" ttm:agent="v1">Still first</p>
            <p begin="00:03.000" end="00:04.000" ttm:agent="v2">Second flips right</p>
            <p begin="00:04.000" end="00:05.000" ttm:agent="g1">Group stays left</p>
            <p begin="00:05.000" end="00:06.000" ttm:agent="v1">Back to left</p>
          </div></body>
        </tt>"""
        parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        self.assertEqual(
            [line.side for line in parsed.lines], [None, None, "right", None, None]
        )

    def test_other_agent_type_starts_right(self) -> None:
        xml = f"""<tt {NS}>
          <head><metadata><ttm:agent type="other" xml:id="v1"/></metadata></head>
          <body><p begin="00:01.000" end="00:02.000" ttm:agent="v1">Right first</p></body>
        </tt>"""
        parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        self.assertEqual(parsed.lines[0].side, "right")

    def test_backing_vocals_attach_to_main_line_with_parens_stripped(self) -> None:
        xml = (
            f"<tt {NS}><body><div>"
            '<p begin="00:01.000" end="00:04.000" ttm:agent="v1">'
            '<span begin="00:01.000" end="00:01.500">Hold</span> '
            '<span begin="00:01.500" end="00:02.000">on</span>'
            '<span ttm:role="x-bg">'
            '<span begin="00:02.100" end="00:02.800">(stay</span> '
            '<span begin="00:02.900" end="00:03.600">close)</span>'
            "</span>"
            '<span ttm:role="x-translation">ignored translation</span>'
            '<span ttm:role="x-roman">ignored roman</span>'
            "</p></div></body></tt>"
        )
        parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        line = parsed.lines[0]
        self.assertEqual(line.text, "Hold on")
        self.assertEqual(
            line.bg,
            BackgroundLine(
                ms=2100,
                text="stay close",
                words=(Word(2100, "stay", end=2800), Word(2900, "close", end=3600)),
                end=3600,
            ),
        )

    def test_split_syllables_without_space_mark_space_false(self) -> None:
        xml = (
            f"<tt {NS}><body><div>"
            '<p begin="00:01.000" end="00:02.000">'
            '<span begin="00:01.000" end="00:01.400">hap</span>'
            '<span begin="00:01.400" end="00:01.800">py</span> '
            '<span begin="00:01.800" end="00:02.000">day</span>'
            "</p></div></body></tt>"
        )
        parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        line = parsed.lines[0]
        self.assertEqual(line.text, "happy day")
        self.assertEqual(
            line.words,
            (
                Word(1000, "hap", end=1400, space=False),
                Word(1400, "py", end=1800, space=True),
                Word(1800, "day", end=2000, space=True),
            ),
        )

    def test_doctype_entity_expansion_is_refused(self) -> None:
        bomb = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE tt [<!ENTITY a "xxxxxxxxxx">]>'
            f'<tt {NS}><body><p begin="00:01.000">&a;</p></body></tt>'
        )
        self.assertIsNone(rl_ttml.parse_ttml(bomb))

    def test_malformed_or_empty_xml_returns_none(self) -> None:
        self.assertIsNone(rl_ttml.parse_ttml("<tt><unclosed>"))
        self.assertIsNone(rl_ttml.parse_ttml(f"<tt {NS}><body></body></tt>"))
        self.assertIsNone(rl_ttml.parse_ttml(f"<tt {NS}><head/></tt>"))

    def test_recursion_error_returns_none(self) -> None:
        """L16: RecursionError during TTML parsing returns None instead of crashing."""
        fake_parser = mock.MagicMock()
        fake_parser.feed.side_effect = RecursionError("deep nesting")
        with mock.patch.object(rl_ttml.ET, "XMLParser", return_value=fake_parser):
            self.assertIsNone(rl_ttml.parse_ttml("<tt/>"))

    def test_line_and_word_bounds_are_enforced(self) -> None:
        xml = (
            f"<tt {NS}><body><div>"
            '<p begin="00:01.000" end="00:02.000">one</p>'
            '<p begin="00:02.000" end="00:03.000">two</p>'
            "</div></body></tt>"
        )
        with mock.patch.object(rl_ttml, "MAX_LINES", 1):
            parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        self.assertEqual(len(parsed.lines), 1)

    def test_read_ttml_returns_none_for_missing_or_unreadable(self) -> None:
        home = _rl_fixtures.temp_home(self)
        self.assertIsNone(rl_ttml.read_ttml(home / "missing.ttml"))

    def test_edge_cases_cover_all_parser_branches(self) -> None:
        # Non-tt root returns None.
        self.assertIsNone(rl_ttml.parse_ttml("<html/>"))
        # Unknown/missing agent, inverted end<begin, plain-text x-bg without parens,
        # empty x-bg, untimed spans, empty spans, and newline indentation.
        xml = (
            f"<tt {NS}><head><metadata><ttm:agent type='person'/></metadata></head>"
            "<body><metadata/><div/>"
            "<p>no begin</p>"
            '<p begin="00:05.000" end="00:03.000">'
            '<span begin="00:05.000" end="00:04.000">hi</span>\n'
            '<span begin="00:05.500">   </span>'
            "<span>untimed</span>"
            '<span ttm:role="x-bg">   </span>'
            '<span ttm:role="x-bg">(echo)</span>'
            "</p>"
            '<p begin="00:02.000" end="00:01.000">'
            "plain "
            '<span ttm:role="x-translation">skip</span>'
            "tail"
            '<span ttm:role="x-bg"><span begin="00:02.100">(</span></span>'
            "</p>"
            '<p begin="00:06.000">'
            '<span begin="00:06.000">one</span> '
            '<span begin="00:06.500">two</span>'
            "</p>"
            "</body></tt>"
        )
        parsed = rl_ttml.parse_ttml(xml)
        assert parsed is not None
        self.assertEqual([line.ms for line in parsed.lines], [2000, 5000, 6000])
        self.assertEqual(parsed.lines[0].text, "plain tail")
        self.assertEqual(parsed.lines[1].bg, BackgroundLine(5000, "echo", (), 5000))
        # Exceeding MAX_LINE_WORDS falls back to plain line text.
        with mock.patch.object(rl_ttml, "MAX_LINE_WORDS", 1):
            capped = rl_ttml.parse_ttml(xml)
        assert capped is not None
        self.assertEqual(capped.lines[2].words, ())
        # Exceeding MAX_WORDS stops before the line that would pass it.
        with mock.patch.object(rl_ttml, "MAX_WORDS", 0):
            self.assertIsNone(rl_ttml.parse_ttml(xml))

    def test_offsets_and_json_preserve_ttml_fields(self) -> None:
        line = Line(
            ms=2000,
            text="happy day",
            words=(
                Word(2000, "hap", end=2400, space=False),
                Word(2400, "py", end=2800, space=True),
            ),
            end=3000,
            side="right",
            bg=BackgroundLine(
                ms=2500,
                text="ooh",
                words=(Word(2500, "ooh", end=2900),),
                end=2900,
            ),
        )
        shifted = rl_offsets.shift_lyrics(TimedLyrics((line,)), 500)
        assert isinstance(shifted, TimedLyrics)
        out = rl_resources.line_json(shifted.lines[0])
        self.assertEqual(
            out,
            {
                "ms": 1500,
                "text": "happy day",
                "end": 2500,
                "side": "right",
                "words": [
                    {"ms": 1500, "text": "hap", "end": 1900, "space": False},
                    {"ms": 1900, "text": "py", "end": 2300},
                ],
                "bg": {
                    "ms": 2000,
                    "text": "ooh",
                    "end": 2400,
                    "words": [{"ms": 2000, "text": "ooh", "end": 2400}],
                },
            },
        )
        # BackgroundLine without end omits end in JSON.
        no_bg_end = Line(
            ms=1000, text="a", words=(), bg=BackgroundLine(1000, "b", (), None)
        )
        bg_out = rl_resources.line_json(no_bg_end)["bg"]
        assert isinstance(bg_out, dict)
        self.assertNotIn("end", bg_out)


class FuzzTtmlTest(unittest.TestCase):
    @given(st.text(max_size=400))
    def test_fuzz_parse_ttml(self, text: str) -> None:
        result = rl_ttml.parse_ttml(text)
        if result is not None:
            self.assertIsInstance(result, TimedLyrics)
            self.assertGreater(len(result.lines), 0)
            self.assertLessEqual(len(result.lines), rl_ttml.MAX_LINES)
            for line in result.lines:
                self.assertIsInstance(line, Line)
                self.assertGreaterEqual(line.ms, 0)
