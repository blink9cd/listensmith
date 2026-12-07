"""Tests for rl_lrc: the relay's own `.lrc` reader, which keeps enhanced-LRC word stamps."""

from __future__ import annotations

import errno
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_lrc
import rl_resources
from hypothesis import given, settings
from hypothesis import strategies as st
from rl_types import Line, TimedLyrics, UntimedLyrics, Word


#: Milliseconds per second and per minute, for the stamp formatter below.
_MS_PER_SECOND = 1000
_MS_PER_MINUTE = 60 * _MS_PER_SECOND
#: One character outside the Basic Multilingual Plane (a musical clef), for the worst-case
#: JSON escape.
_ASTRAL = "\U0001d11e"
#: The most JSON characters one text character can take: a surrogate pair of `\uXXXX`
#: escapes.
_JSON_CHARS_PER_CHAR = 12
#: A generous bound on the JSON a line or word adds besides its text: keys, its stamp and
#: punctuation.
_JSON_CHARS_PER_OBJECT = 64


def plain(ms: int, text: str) -> Line:
    """A timed line with no word stamps."""
    return Line(ms, text, ())


def format_stamp(ms: int, width: int, separator: str, opener: str, closer: str) -> str:
    """One stamp for `ms` with a `width`-digit fraction (0 for none), exact at that width.

    `ms` must be a multiple of the fraction's unit, so the stamp reads back unchanged.
    """
    minutes, rest = divmod(ms, _MS_PER_MINUTE)
    seconds, millis = divmod(rest, _MS_PER_SECOND)
    fraction = "" if width == 0 else separator + f"{millis:03d}"[:width]
    return f"{opener}{minutes:02d}:{seconds:02d}{fraction}{closer}"


class LineStampTest(unittest.TestCase):
    def test_plain_lines_read_in_order(self) -> None:
        lyrics = rl_lrc.parse_lrc("[00:01.00]Harbor lights\n[00:02.50]  at noon  \n")
        self.assertEqual(
            lyrics, TimedLyrics((plain(1000, "Harbor lights"), plain(2500, "at noon")))
        )

    def test_every_fraction_width_and_the_colon_form(self) -> None:
        text = "[00:01]a\n[00:02.5]b\n[00:03.25]c\n[00:04.125]d\n[00:05:75]e\n"
        lyrics = rl_lrc.parse_lrc(text)
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(
            [line.ms for line in lyrics.lines], [1000, 2500, 3250, 4125, 5750]
        )

    def test_a_repeated_chorus_expands_in_time_order(self) -> None:
        text = "[00:01.00][00:03.00]Saltwater\n[00:02.00]Almanac\n"
        self.assertEqual(
            rl_lrc.parse_lrc(text),
            TimedLyrics(
                (
                    plain(1000, "Saltwater"),
                    plain(2000, "Almanac"),
                    plain(3000, "Saltwater"),
                )
            ),
        )

    def test_ties_keep_file_order(self) -> None:
        lyrics = rl_lrc.parse_lrc("[00:01.00]first\n[00:01.00]second\n")
        self.assertEqual(
            lyrics, TimedLyrics((plain(1000, "first"), plain(1000, "second")))
        )

    def test_tags_offset_and_unstamped_lines_are_never_lines(self) -> None:
        text = "[ar:The Paper Lanterns]\n[offset:+500]\nno stamp\n\n[00:01.00]sung\n"
        self.assertEqual(
            rl_lrc.parse_lrc(text), TimedLyrics((plain(1000, "sung"),), tag_ms=500)
        )

    def test_out_of_range_stamps_are_not_stamps(self) -> None:
        text = "[00:60.00]late\n[1234567890:00]long\n[00:01.1234]wide\n"
        self.assertEqual(rl_lrc.parse_lrc(text), UntimedLyrics(text))

    def test_nine_minute_digits_still_read(self) -> None:
        lyrics = rl_lrc.parse_lrc("[123456789:00]far\n")
        self.assertEqual(
            lyrics, TimedLyrics((plain(123456789 * _MS_PER_MINUTE, "far"),))
        )

    def test_no_timed_line_is_untimed_and_verbatim(self) -> None:
        text = "Harbor lights at noon\n[ar:The Paper Lanterns]\n"
        self.assertEqual(rl_lrc.parse_lrc(text), UntimedLyrics(text))

    def test_the_bounds_are_lyricsmiths(self) -> None:
        self.assertEqual(rl_lrc.MAX_STAMP_MINUTE_DIGITS, 9)
        self.assertEqual(rl_lrc.MAX_LRC_BYTES, 1024 * 1024)


class WordStampTest(unittest.TestCase):
    def test_word_stamps_are_kept(self) -> None:
        lyrics = rl_lrc.parse_lrc("[00:12.00]<00:12.00>Lanterns <00:12.60>low\n")
        self.assertEqual(
            lyrics,
            TimedLyrics(
                (
                    Line(
                        12000,
                        "Lanterns low",
                        (Word(12000, "Lanterns"), Word(12600, "low")),
                    ),
                )
            ),
        )

    def test_text_before_the_first_word_stamp_is_a_word_at_the_line_time(self) -> None:
        lyrics = rl_lrc.parse_lrc("[00:12.00]Paper <00:12.40>lanterns\n")
        words = (Word(12000, "Paper"), Word(12400, "lanterns"))
        self.assertEqual(lyrics, TimedLyrics((Line(12000, "Paper lanterns", words),)))

    def test_a_malformed_word_stamp_is_text(self) -> None:
        lyrics = rl_lrc.parse_lrc("[00:12.00]<00:12.00>Harbor <00:61.00>lights\n")
        words = (Word(12000, "Harbor <00:61.00>lights"),)
        self.assertEqual(
            lyrics, TimedLyrics((Line(12000, "Harbor <00:61.00>lights", words),))
        )

    def test_empty_words_are_dropped_and_whitespace_collapses(self) -> None:
        lyrics = rl_lrc.parse_lrc(
            "[00:01.00]<00:01.00>  Salt   water <00:01.50> <00:02.00>\n"
        )
        words = (Word(1000, "Salt water"),)
        self.assertEqual(lyrics, TimedLyrics((Line(1000, "Salt water", words),)))

    def test_a_repeated_chorus_shifts_its_word_stamps(self) -> None:
        lyrics = rl_lrc.parse_lrc(
            "[00:12.00][01:30.00]<00:12.00>Lanterns <00:12.60>low\n"
        )
        first = (Word(12000, "Lanterns"), Word(12600, "low"))
        second = (Word(90000, "Lanterns"), Word(90600, "low"))
        self.assertEqual(
            lyrics,
            TimedLyrics(
                (
                    Line(12000, "Lanterns low", first),
                    Line(90000, "Lanterns low", second),
                )
            ),
        )

    def test_the_first_written_stamp_owns_the_word_stamps(self) -> None:
        lyrics = rl_lrc.parse_lrc(
            "[01:30.00][00:12.00]<01:30.00>Lanterns <01:30.60>low\n"
        )
        first = (Word(12000, "Lanterns"), Word(12600, "low"))
        second = (Word(90000, "Lanterns"), Word(90600, "low"))
        self.assertEqual(
            lyrics,
            TimedLyrics(
                (
                    Line(12000, "Lanterns low", first),
                    Line(90000, "Lanterns low", second),
                )
            ),
        )

    def test_a_leading_bom_is_dropped(self) -> None:
        self.assertEqual(
            rl_lrc.parse_lrc("\ufeff[00:01.00]Harbor lights\n"),
            TimedLyrics((plain(1000, "Harbor lights"),)),
        )
        self.assertEqual(rl_lrc.parse_lrc("\ufeffno stamp"), UntimedLyrics("no stamp"))

    def test_word_stamps_with_no_text_leave_an_empty_line(self) -> None:
        # Regression: the stamps once leaked into the text when every word was empty.
        lyrics = rl_lrc.parse_lrc("[00:01.00]<00:01.00> <00:01.50>\n")
        self.assertEqual(lyrics, TimedLyrics((Line(1000, "", ()),)))

    def test_a_word_never_starts_before_the_one_ahead_of_it(self) -> None:
        lyrics = rl_lrc.parse_lrc(
            "[00:05.00]<00:04.00>early <00:06.00>on <00:05.50>back\n"
        )
        words = (Word(5000, "early"), Word(6000, "on"), Word(6000, "back"))
        self.assertEqual(lyrics, TimedLyrics((Line(5000, "early on back", words),)))

    def test_lyricsmiths_documented_example_as_words(self) -> None:
        # lyricsmith reads each of these but the last as the same line text at the same
        # time; the relay agrees on both, and also keeps the word stamps as words. The
        # `[00:01]<00:01>[00:02]x` row differs on purpose: a line stamp after a word
        # stamp is word text, where lyricsmith reads a second timed line. Word stamps
        # before the first line stamp are skipped, as lyricsmith skips them.
        cases = {
            "[00:01.00]<00:01.00>One <00:01.50>two": Line(
                1000, "One two", (Word(1000, "One"), Word(1500, "two"))
            ),
            "[00:01.00]One two": plain(1000, "One two"),
            "[00:01.00]<00:01.00>One<00:01.50>two": Line(
                1000, "One two", (Word(1000, "One"), Word(1500, "two"))
            ),
            "[00:01]<00:01>[00:02]x": Line(1000, "[00:02]x", (Word(1000, "[00:02]x"),)),
            "<00:01>[00:01]x": plain(1000, "x"),
        }
        for text, line in cases.items():
            with self.subTest(text=text):
                self.assertEqual(rl_lrc.parse_lrc(text), TimedLyrics((line,)))


def count_words(lyrics: TimedLyrics | UntimedLyrics) -> int:
    """Every `Word` a parse built, across all its lines."""
    assert isinstance(lyrics, TimedLyrics)
    return sum(len(line.words) for line in lyrics.lines)


def stamped_line(line_stamps: int, word_stamps: int) -> str:
    """One text line with `line_stamps` leading stamps and `word_stamps` word stamps."""
    return "[00:01.00]" * line_stamps + "<00:01.00>w " * word_stamps


class HostileSizeTest(unittest.TestCase):
    """A hostile `.lrc` must stay bounded in the objects it builds, not just in time."""

    def test_many_line_and_word_stamps_on_one_line_stay_bounded(self) -> None:
        # Regression: each leading stamp copied every word, so N of each built N*N.
        n = 1500
        lyrics = rl_lrc.parse_lrc(stamped_line(n, n))
        assert isinstance(lyrics, TimedLyrics)
        self.assertLess(len(lyrics.lines) + count_words(lyrics), n * n // 100)
        self.assertLessEqual(len(lyrics.lines), rl_lrc.MAX_LINE_STAMPS)

    def test_line_stamps_past_the_cap_are_dropped(self) -> None:
        cap = rl_lrc.MAX_LINE_STAMPS
        lyrics = rl_lrc.parse_lrc("[00:01.00]" * (cap + 5) + "Harbor lights")
        self.assertEqual(lyrics, TimedLyrics((plain(1000, "Harbor lights"),) * cap))

    def test_line_stamps_at_the_cap_all_count(self) -> None:
        cap = rl_lrc.MAX_LINE_STAMPS
        lyrics = rl_lrc.parse_lrc("[00:01.00]" * cap + "Harbor lights")
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(len(lyrics.lines), cap)

    def test_word_stamps_past_the_cap_leave_plain_text(self) -> None:
        body = "<00:01.00>w " * (rl_lrc.MAX_LINE_WORD_STAMPS + 1)
        lyrics = rl_lrc.parse_lrc("[00:01.00]" + body)
        self.assertEqual(lyrics, TimedLyrics((plain(1000, body.strip()),)))

    def test_word_stamps_at_the_cap_are_words(self) -> None:
        cap = rl_lrc.MAX_LINE_WORD_STAMPS
        lyrics = rl_lrc.parse_lrc(stamped_line(1, cap))
        self.assertEqual(count_words(lyrics), cap)

    def test_lines_past_the_file_cap_are_not_read(self) -> None:
        cap = rl_lrc.MAX_LINES
        lyrics = rl_lrc.parse_lrc("[00:01.00]x\n" * (cap + 10))
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(len(lyrics.lines), cap)

    def test_words_past_the_file_cap_are_not_read(self) -> None:
        per_line = rl_lrc.MAX_LINE_STAMPS * rl_lrc.MAX_LINE_WORD_STAMPS
        text_lines = rl_lrc.MAX_WORDS // per_line + 2
        lyrics = rl_lrc.parse_lrc(
            "\n".join(
                stamped_line(rl_lrc.MAX_LINE_STAMPS, rl_lrc.MAX_LINE_WORD_STAMPS)
                for _ in range(text_lines)
            )
        )
        self.assertLessEqual(count_words(lyrics), rl_lrc.MAX_WORDS)
        self.assertGreater(count_words(lyrics), 0)

    def test_a_hostile_files_lyrics_json_stays_within_the_text_budget(self) -> None:
        # Regression: the caps bounded objects, but each of a line's copies serializes
        # its whole text and every word's text, so 1 MiB of `.lrc` emitted 200 million
        # characters of JSON. Astral text is the worst case: `ensure_ascii` writes each
        # such character as a 12-character surrogate-pair escape.
        word = "<00:01.00>" + _ASTRAL * 500 + " "
        raw = "[00:01.00]" * rl_lrc.MAX_LINE_STAMPS + word * 12
        text = "\n".join([raw] * 5)
        self.assertLessEqual(len(text.encode("utf-8")), rl_lrc.MAX_LRC_BYTES)
        lyrics = rl_lrc.parse_lrc(text)
        assert isinstance(lyrics, TimedLyrics)
        objects = len(lyrics.lines) + count_words(lyrics)
        bound = (
            _JSON_CHARS_PER_CHAR * rl_lrc.MAX_LYRICS_CHARS
            + _JSON_CHARS_PER_OBJECT * objects
        )
        self.assertLessEqual(len(json.dumps(rl_resources.lyrics_json(lyrics))), bound)
        self.assertGreater(objects, 0)

    def test_the_text_budget_stops_before_the_line_that_passes_it(self) -> None:
        words = rl_lrc.MAX_LYRICS_CHARS // 2 // rl_lrc.MAX_LINE_STAMPS
        raw = "[00:01.00]" * rl_lrc.MAX_LINE_STAMPS + "<00:01.00>" + "x" * words
        lyrics = rl_lrc.parse_lrc(f"{raw}\n{raw}")
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(len(lyrics.lines), rl_lrc.MAX_LINE_STAMPS)

    def test_the_caps_sit_well_above_real_lyrics(self) -> None:
        # A chorus repeated a few dozen times, a line of a few hundred words, a long
        # song of a few hundred lines: each cap holds several times that.
        self.assertGreaterEqual(rl_lrc.MAX_LINE_STAMPS, 100)
        self.assertGreaterEqual(rl_lrc.MAX_LINE_WORD_STAMPS, 1000)
        self.assertGreaterEqual(rl_lrc.MAX_LINES, 5000)
        # One text line at both caps must always fit, so the first is never cut.
        self.assertGreater(
            rl_lrc.MAX_WORDS, rl_lrc.MAX_LINE_STAMPS * rl_lrc.MAX_LINE_WORD_STAMPS
        )


class ReadLrcTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)

    def write(self, data: bytes) -> Path:
        path = self.home / "Harbor Lights at Noon.lrc"
        path.write_bytes(data)
        return path

    def test_a_file_reads_as_its_lyrics(self) -> None:
        path = self.write(b"[00:01.00]Harbor lights\n")
        self.assertEqual(
            rl_lrc.read_lrc(path), TimedLyrics((plain(1000, "Harbor lights"),))
        )

    def test_a_bom_is_dropped(self) -> None:
        path = self.write(b"\xef\xbb\xbf[00:01.00]Harbor lights\n")
        self.assertEqual(
            rl_lrc.read_lrc(path), TimedLyrics((plain(1000, "Harbor lights"),))
        )

    def test_an_absent_file_is_none(self) -> None:
        self.assertIsNone(rl_lrc.read_lrc(self.home / "missing.lrc"))

    def test_a_file_over_the_cap_is_none(self) -> None:
        path = self.write(b"a" * (rl_lrc.MAX_LRC_BYTES + 1))
        self.assertIsNone(rl_lrc.read_lrc(path))

    def test_a_file_at_the_cap_reads(self) -> None:
        path = self.write(b"a" * rl_lrc.MAX_LRC_BYTES)
        self.assertEqual(
            rl_lrc.read_lrc(path), UntimedLyrics("a" * rl_lrc.MAX_LRC_BYTES)
        )

    def test_non_utf8_is_none(self) -> None:
        self.assertIsNone(rl_lrc.read_lrc(self.write(b"[00:01.00]caf\xe9\n")))

    def test_an_unreadable_file_is_none(self) -> None:
        path = self.write(b"[00:01.00]Harbor lights\n")
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        if os.access(path, os.R_OK):  # pragma: no cover - only when run as root
            self.skipTest("this user reads a mode-0 file")
        self.assertIsNone(rl_lrc.read_lrc(path))

    def test_a_fifo_is_none_without_blocking(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        fifo = self.home / "fifo.lrc"
        os.mkfifo(fifo)
        self.assertIsNone(rl_lrc.read_lrc(fifo))

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_symlink_is_not_followed(self) -> None:
        link = self.home / "link.lrc"
        link.symlink_to(self.write(b"[00:01.00]Harbor lights\n"))
        self.assertIsNone(rl_lrc.read_lrc(link))

    def test_a_read_error_is_none(self) -> None:
        path = self.write(b"[00:01.00]Harbor lights\n")
        with mock.patch.object(os, "read", side_effect=OSError(errno.EIO, "io")):
            self.assertIsNone(rl_lrc.read_lrc(path))

    def test_a_folder_is_none(self) -> None:
        self.assertIsNone(rl_lrc.read_lrc(self.home))


#: A stamp's milliseconds and fraction width, exact at that width.
_STAMPS = st.tuples(st.integers(0, 10**6), st.sampled_from([0, 1, 2, 3])).map(
    lambda pair: (pair[0] - pair[0] % (10 ** (3 - pair[1])), pair[1])
)
_WORD_TEXT = st.text(
    st.characters(exclude_categories=("Cc", "Cs", "Zl", "Zp"), exclude_characters="<"),
    min_size=1,
)


class ParseLrcPropertyTest(unittest.TestCase):
    @settings(max_examples=200, deadline=None)
    @given(st.text())
    def test_fuzz_parse_lrc(self, text: str) -> None:
        lyrics = rl_lrc.parse_lrc(text)
        if isinstance(lyrics, UntimedLyrics):
            self.assertEqual(lyrics.text, text.removeprefix("\ufeff"))
            return
        self.assertTrue(lyrics.lines)
        times = [line.ms for line in lyrics.lines]
        self.assertEqual(times, sorted(times))
        for line in lyrics.lines:
            word_times = [word.ms for word in line.words]
            self.assertEqual(word_times, sorted(word_times))
            if line.words:
                self.assertEqual(line.text, " ".join(word.text for word in line.words))

    @settings(max_examples=100, deadline=None)
    @given(_STAMPS, st.sampled_from([".", ":"]), st.lists(_STAMPS, max_size=4))
    def test_formatted_stamps_read_back(
        self,
        line_stamp: tuple[int, int],
        separator: str,
        word_stamps: list[tuple[int, int]],
    ) -> None:
        line_ms, width = line_stamp
        ordered = sorted(word_stamps)
        words = "".join(
            format_stamp(ms, w, separator, "<", ">") + f"w{index} "
            for index, (ms, w) in enumerate(ordered)
        )
        text = format_stamp(line_ms, width, separator, "[", "]") + "lead " + words
        lyrics = rl_lrc.parse_lrc(text)
        assert isinstance(lyrics, TimedLyrics)
        (line,) = lyrics.lines
        self.assertEqual(line.ms, line_ms)
        expected = [line_ms] + [max(line_ms, ms) for ms, _ in ordered]
        self.assertEqual([word.ms for word in line.words], expected if ordered else [])

    @settings(max_examples=60, deadline=None)
    @given(_STAMPS, _WORD_TEXT)
    def test_word_text_survives(self, stamp: tuple[int, int], word: str) -> None:
        ms, width = stamp
        text = format_stamp(ms, width, ".", "[", "]") + format_stamp(
            ms, width, ".", "<", ">"
        )
        lyrics = rl_lrc.parse_lrc(text + word)
        expected = " ".join(word.split())
        if not expected:
            self.assertEqual(lyrics, TimedLyrics((Line(ms, "", ()),)))
            return
        self.assertEqual(
            lyrics, TimedLyrics((Line(ms, expected, (Word(ms, expected),)),))
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
