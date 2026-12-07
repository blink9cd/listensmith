"""Tests for rl_lrc's `[offset:]` tag reader (item 46): which lines are a tag, and its value."""

from __future__ import annotations

import unittest

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import rl_lrc
from hypothesis import given
from hypothesis import strategies as st
from rl_types import OFFSET_LIMIT_MS, Line, TimedLyrics, UntimedLyrics, clamp_offset_ms


#: The one timed line every case below follows its tag with.
SUNG = "[00:01.00]sung"


def tagged(tag: str) -> TimedLyrics | UntimedLyrics:
    """What `parse_lrc` reads from `tag` on its own line, then one sung line."""
    return rl_lrc.parse_lrc(f"{tag}\n{SUNG}\n")


def sung(tag_ms: int = 0) -> TimedLyrics:
    """The lyrics `tagged` answers when the tag read as `tag_ms`."""
    return TimedLyrics((Line(1000, "sung", ()),), tag_ms=tag_ms)


class OffsetTagTest(unittest.TestCase):
    def test_the_offset_tag_is_kept_as_the_lyrics_tag_ms(self) -> None:
        cases = (
            ("[offset:+500]", 500),
            ("[offset:-1250]", -1250),
            ("[offset: 42 ]", 42),
            ("  [offset:7]  ", 7),
            ("[offset:999999]", 60_000),
            ("[offset:-999999]", -60_000),
        )
        for tag, expected in cases:
            with self.subTest(tag=tag):
                self.assertEqual(tagged(tag), sung(expected))

    def test_the_tag_name_matches_in_any_letter_case(self) -> None:
        for tag in ("[Offset:250]", "[OFFSET:250]", "[oFfSeT: 250 ]"):
            with self.subTest(tag=tag):
                self.assertEqual(tagged(tag), sung(250))

    def test_only_ascii_letters_and_digits_spell_the_tag(self) -> None:
        # U+017F (long s) folds to `s` under a Unicode case-insensitive match, and
        # U+0665 is a digit to a Unicode `\d`, so each must stay text.
        for tag in ("[off\u017fet:250]", "[OFF\u017fET:250]", "[OFFSET:\u0665]"):
            with self.subTest(tag=tag):
                self.assertEqual(tagged(tag), sung())

    def test_the_first_well_formed_offset_tag_wins(self) -> None:
        text = "[offset:abc]\n[offset:1234567]\n[offset:300]\n[offset:900]\n[00:01]a\n"
        lyrics = rl_lrc.parse_lrc(text)
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(lyrics.tag_ms, 300)

    def test_a_malformed_offset_tag_is_zero_and_never_a_line(self) -> None:
        for tag in (
            "[offset:]",
            "[offset:+]",
            "[offset:1.5]",
            "[offset:5] x",
            "[offset:\u0665]",
        ):
            with self.subTest(tag=tag):
                self.assertEqual(tagged(tag), sung())


#: A tag name in any ASCII letter case.
_NAMES = st.tuples(*(st.sampled_from([c, c.upper()]) for c in "offset")).map("".join)


class OffsetTagPropertyTest(unittest.TestCase):
    @given(st.lists(st.text(max_size=40), max_size=8))
    def test_fuzz_offset_tag_ms(self, raws: list[str]) -> None:
        ms = rl_lrc.offset_tag_ms(raws)
        self.assertLessEqual(abs(ms), OFFSET_LIMIT_MS)
        if not any(rl_lrc._OFFSET_TAG.fullmatch(raw) for raw in raws):
            self.assertEqual(ms, 0)

    @given(_NAMES, st.integers(-999_999, 999_999), st.sampled_from(["", "+"]))
    def test_a_written_tag_reads_back_clamped(
        self, name: str, value: int, plus: str
    ) -> None:
        sign = plus if value >= 0 else ""
        tag = f"[{name}:{sign}{value}]"
        self.assertEqual(rl_lrc.offset_tag_ms([tag]), clamp_offset_ms(value))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
