"""Tests for rl_credits: credit lines hidden from served lyrics, the files left alone.

The defaults hide a line that opens with a credit label and a colon, in Chinese or
English, or that is nothing but a URL; a hidden timed line leaves nothing
in its place; and every lyrics source is filtered, untimed text included.
Every lyric here is invented.
"""

from __future__ import annotations

import unittest

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import ln_paths
import rl_credits
import rl_tracks
from hypothesis import given, settings
from hypothesis import strategies as st
from rl_types import Line, TimedLyrics, UntimedLyrics, Word


DEFAULTS = rl_credits.DEFAULTS


def line(ms: int, text: str) -> Line:
    """A timed line with no word stamps."""
    return Line(ms, text, ())


class DefaultPatternTest(unittest.TestCase):
    def hidden(self, text: str) -> bool:
        return rl_credits.is_credit(text, DEFAULTS)

    def test_chinese_credit_labels_with_either_colon_are_hidden(self) -> None:
        for text in (
            "作词：某人",
            "作曲 : 某人",
            "编曲:某人",
            "制作人：某人",
            "词：某人",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.hidden(text))

    def test_traditional_forms_are_hidden_too(self) -> None:
        for text in ("作詞：某人", "編曲：某人", "製作人：某人", "監製：某人"):
            with self.subTest(text=text):
                self.assertTrue(self.hidden(text))

    def test_english_credit_labels_with_a_colon_are_hidden_in_any_case(self) -> None:
        for text in (
            "Lyrics by: Someone",
            "WRITTEN BY: Someone",
            "Composer: Someone",
            "music by：Someone",
            "Arranger: Someone",
            "Producer: Someone",
            "Lyricist: Someone",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.hidden(text))

    def test_a_line_that_is_only_a_url_is_hidden(self) -> None:
        for text in (
            "https://lyrics.example.com/song/1",
            "www.example.org",
            "  http://x.example  ",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.hidden(text))

    def test_a_lyric_that_merely_mentions_writing_or_a_site_is_kept(self) -> None:
        # A label needs its colon, and a URL must be the whole line.
        for text in (
            "Written by the sea, we waited",
            "By the harbor lights at noon",
            "The music plays on",
            "Visit www.example.org for the tour",
            "曲终人散",
            "词不达意",
            "Lyrics in the wind",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.hidden(text))


class HideCreditsTest(unittest.TestCase):
    def test_timed_credit_lines_are_dropped_and_nothing_takes_their_place(self) -> None:
        lyrics = TimedLyrics(
            (
                line(0, "作词：某人"),
                line(500, "作曲：某人"),
                line(12000, "Harbor lights at noon"),
                line(15000, "Lanterns low"),
            )
        )
        self.assertEqual(
            rl_credits.hide_credits(lyrics, DEFAULTS),
            TimedLyrics(
                (line(12000, "Harbor lights at noon"), line(15000, "Lanterns low"))
            ),
        )

    def test_a_kept_line_keeps_its_words(self) -> None:
        words = (Word(1000, "Harbor"), Word(1400, "lights"))
        kept = Line(1000, "Harbor lights", words)
        lyrics = TimedLyrics((line(0, "Lyrics by: Someone"), kept))
        self.assertEqual(
            rl_credits.hide_credits(lyrics, DEFAULTS), TimedLyrics((kept,))
        )

    def test_hidden_lines_keep_the_lyrics_tag_ms(self) -> None:
        kept = line(1000, "Harbor lights")
        lyrics = TimedLyrics((line(0, "Lyrics by: Someone"), kept), tag_ms=500)
        self.assertEqual(
            rl_credits.hide_credits(lyrics, DEFAULTS), TimedLyrics((kept,), tag_ms=500)
        )

    def test_timed_lyrics_with_only_credits_become_none(self) -> None:
        lyrics = TimedLyrics((line(0, "作词：某人"), line(500, "https://example.com")))
        self.assertIsNone(rl_credits.hide_credits(lyrics, DEFAULTS))

    def test_untimed_credit_lines_are_dropped_and_the_blank_lines_they_led_go_too(
        self,
    ) -> None:
        text = "作词：某人\n作曲：某人\n\nHarbor lights at noon\n\nLanterns low\n"
        self.assertEqual(
            rl_credits.hide_credits(UntimedLyrics(text), DEFAULTS),
            UntimedLyrics("Harbor lights at noon\n\nLanterns low\n"),
        )

    def test_a_url_line_inside_untimed_text_is_dropped_in_place(self) -> None:
        text = "Harbor lights\nwww.example.com\nLanterns low"
        self.assertEqual(
            rl_credits.hide_credits(UntimedLyrics(text), DEFAULTS),
            UntimedLyrics("Harbor lights\nLanterns low"),
        )

    def test_untimed_text_with_only_credits_becomes_none(self) -> None:
        lyrics = UntimedLyrics("Written by: Someone\n\nhttps://example.com\n")
        self.assertIsNone(rl_credits.hide_credits(lyrics, DEFAULTS))

    def test_lyrics_with_no_credits_come_back_as_they_were(self) -> None:
        timed = TimedLyrics((line(0, "Harbor lights"),))
        untimed = UntimedLyrics("\nHarbor lights\n")
        self.assertIs(rl_credits.hide_credits(timed, DEFAULTS), timed)
        self.assertIs(rl_credits.hide_credits(untimed, DEFAULTS), untimed)

    def test_no_lyrics_stay_none(self) -> None:
        self.assertIsNone(rl_credits.hide_credits(None, DEFAULTS))

    def test_no_patterns_hide_nothing(self) -> None:
        lyrics = UntimedLyrics("作词：某人\nHarbor lights\n")
        self.assertIs(rl_credits.hide_credits(lyrics, ()), lyrics)


class CompilePatternsTest(unittest.TestCase):
    def test_every_default_compiles(self) -> None:
        compiled = rl_credits.compile_patterns(rl_credits.DEFAULT_PATTERNS)
        self.assertEqual(compiled, rl_credits.DEFAULTS)

    def test_a_pattern_that_will_not_compile_is_named_by_its_place(self) -> None:
        with self.assertRaisesRegex(ValueError, r"^pattern 2 is not a valid"):
            rl_credits.compile_patterns(["^ok", "(unclosed"])

    def test_own_patterns_replace_the_defaults(self) -> None:
        own = rl_credits.compile_patterns([r"^Chorus:"])
        self.assertTrue(rl_credits.is_credit("Chorus: x", own))
        self.assertFalse(rl_credits.is_credit("作词：某人", own))


class HideCreditsPropertyTest(unittest.TestCase):
    @settings(max_examples=200, deadline=None)
    @given(
        st.lists(st.text(max_size=40), max_size=12),
        st.lists(st.integers(min_value=0, max_value=10**6), max_size=12),
    )
    def test_fuzz_hide_credits(self, texts: list[str], stamps: list[int]) -> None:
        """Never raises; keeps exactly the non-credit lines, in their order."""
        original = UntimedLyrics("\n".join(texts))
        untimed = rl_credits.hide_credits(original, DEFAULTS)
        if untimed is not None and untimed is not original:
            self.assertIsInstance(untimed, UntimedLyrics)
            self.assertTrue(untimed.text.strip())  # type: ignore[union-attr]
            for kept in untimed.text.splitlines():  # type: ignore[union-attr]
                self.assertFalse(rl_credits.is_credit(kept, DEFAULTS))
        lines = tuple(line(ms, text) for ms, text in zip(sorted(stamps), texts))
        if lines:
            timed = rl_credits.hide_credits(TimedLyrics(lines), DEFAULTS)
            expected = tuple(
                x for x in lines if not rl_credits.is_credit(x.text, DEFAULTS)
            )
            got = timed.lines if isinstance(timed, TimedLyrics) else ()
            self.assertEqual(got, expected)


class TracksHideTest(unittest.TestCase):
    """The table filters what it reads from the file, and only when told to."""

    def setUp(self) -> None:
        home = _rl_fixtures.temp_home(self)
        self.root = home / "Music"
        self.album = self.root / _rl_fixtures.ARTIST / "Saltwater Almanac"
        self.album.mkdir(parents=True)
        self.paths = ln_paths.paths_for(home)
        self.audio = _rl_fixtures.make_mp3(
            self.album / "01 Harbor Lights at Noon.mp3",
            title=_rl_fixtures.TITLE,
            artist=_rl_fixtures.ARTIST,
            album="Saltwater Almanac",
        )
        self.lrc = "[00:00.00]作词：某人\n[00:12.00]Harbor lights at noon\n"
        self.audio.with_suffix(".lrc").write_text(
            self.lrc, encoding="utf-8", newline="\n"
        )

    def resolve(self, tracks: rl_tracks.Tracks) -> rl_tracks.Resolved:
        return tracks.resolve(_rl_fixtures.now_record(file_path=str(self.audio)))

    def test_the_table_hides_credits_by_default_and_leaves_the_file(self) -> None:
        tracks = rl_tracks.Tracks(roots=[self.root], ln_paths=self.paths)
        self.assertEqual(
            self.resolve(tracks).lyrics,
            TimedLyrics((line(12000, "Harbor lights at noon"),)),
        )
        self.assertEqual(
            self.audio.with_suffix(".lrc").read_text(encoding="utf-8"), self.lrc
        )

    def test_no_patterns_serve_the_file_as_it_is(self) -> None:
        tracks = rl_tracks.Tracks(roots=[self.root], ln_paths=self.paths, hide=())
        self.assertEqual(len(self.resolve(tracks).lyrics.lines), 2)  # type: ignore[union-attr]
