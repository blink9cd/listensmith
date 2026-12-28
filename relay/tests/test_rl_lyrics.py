"""Tests for rl_lyrics: the lyrics order over the sidecars and the tags."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import rl_files
import rl_lyrics
import rl_tags
from rl_types import Line, TimedLyrics, UntimedLyrics


#: An invented timed `.ttml` and the lyrics it parses to.
TTML_TIMED = (
    '<tt xmlns="http://www.w3.org/ns/ttml">'
    '<body><div><p begin="00:01.000" end="00:02.500">'
    '<span begin="00:01.000" end="00:01.700">Harbor</span> '
    '<span begin="00:01.800" end="00:02.500">bells</span>'
    "</p></div></body></tt>"
)
#: An invented timed `.lrc` and the lyrics it parses to.
LRC_TIMED = "[00:12.00]Lanterns low\n[00:15.50]over the harbor\n"
TIMED = TimedLyrics(
    (Line(12000, "Lanterns low", ()), Line(15500, "over the harbor", ()))
)
#: An invented SYLT, distinct from the `.lrc` so the winner shows.
SYLT = TimedLyrics((Line(1000, "Saltwater rising", ()),))
LRC_UNTIMED = "Lanterns low\nover the harbor\n"
TXT = "Harbor lights at noon\n"
USLT = "Gulls over the almanac\n"
EMPTY = rl_tags.FileTags(sylt=None, unsynced=None, pictures=())
FULL = rl_tags.FileTags(sylt=SYLT, unsynced=USLT, pictures=())
NO_SYLT = rl_tags.FileTags(sylt=None, unsynced=USLT, pictures=())


class LyricsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self) / "Saltwater Almanac"
        self.folder.mkdir()
        self.audio = self.folder / "03 Harbor Lights at Noon.mp3"
        self.audio.write_bytes(b"invented")
        self.problems: list[str] = []

    def put(self, suffix: str, text: str | bytes) -> Path:
        path = self.audio.with_suffix(suffix)
        data = text.encode("utf-8") if isinstance(text, str) else text
        path.write_bytes(data)
        return path

    def lyrics(self, tags: rl_tags.FileTags) -> object:
        return rl_lyrics.lyrics_for(self.audio, tags, on_problem=self.problems.append)


class OrderTest(LyricsCase):
    def test_a_timed_ttml_beats_a_timed_lrc(self) -> None:
        self.put(".ttml", TTML_TIMED)
        self.put(".lrc", LRC_TIMED)
        result = self.lyrics(FULL)
        self.assertIsInstance(result, TimedLyrics)
        assert isinstance(result, TimedLyrics)
        self.assertEqual(result.lines[0].text, "Harbor bells")
        self.assertEqual(self.problems, [])

    def test_an_unreadable_ttml_falls_through_to_lrc_and_is_named(self) -> None:
        self.put(".ttml", "<tt><broken")
        self.put(".lrc", LRC_TIMED)
        self.assertEqual(self.lyrics(FULL), TIMED)
        self.assertEqual(self.problems, ["ttml_unreadable"])

    def test_a_timed_lrc_beats_sylt_even_when_sylt_exists(self) -> None:
        self.put(".lrc", LRC_TIMED)
        self.put(".txt", TXT)
        self.assertEqual(self.lyrics(FULL), TIMED)

    def test_sylt_when_there_is_no_timed_lrc(self) -> None:
        self.put(".txt", TXT)
        self.assertEqual(self.lyrics(FULL), SYLT)

    def test_sylt_beats_a_stampless_lrc(self) -> None:
        self.put(".lrc", LRC_UNTIMED)
        self.assertEqual(self.lyrics(FULL), SYLT)

    def test_a_stampless_lrc_beats_txt(self) -> None:
        self.put(".lrc", LRC_UNTIMED)
        self.put(".txt", TXT)
        self.assertEqual(self.lyrics(NO_SYLT), UntimedLyrics(LRC_UNTIMED))

    def test_txt_beats_uslt(self) -> None:
        self.put(".txt", TXT)
        self.assertEqual(self.lyrics(NO_SYLT), UntimedLyrics(TXT))

    def test_uslt_when_nothing_else(self) -> None:
        self.assertEqual(self.lyrics(NO_SYLT), UntimedLyrics(USLT))

    def test_none_when_nothing_at_all(self) -> None:
        self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, [])

    def test_a_txt_bom_is_dropped(self) -> None:
        self.put(".txt", "\ufeff" + TXT)
        self.assertEqual(self.lyrics(EMPTY), UntimedLyrics(TXT))

    def test_blank_sidecars_are_skipped(self) -> None:
        self.put(".lrc", "  \n")
        self.put(".txt", "\n\t\n")
        self.assertEqual(self.lyrics(NO_SYLT), UntimedLyrics(USLT))
        self.assertEqual(self.problems, [])

    def test_the_default_on_problem_is_silent(self) -> None:
        self.put(".lrc", b"\xff\xfe")
        self.assertIsNone(rl_lyrics.lyrics_for(self.audio, EMPTY))


class UnreadableSidecarTest(LyricsCase):
    def test_a_non_utf8_lrc_is_absent_and_named(self) -> None:
        self.put(".lrc", b"\xff\xfe\x00")
        self.assertEqual(self.lyrics(NO_SYLT), UntimedLyrics(USLT))
        self.assertEqual(self.problems, ["lrc_unreadable"])

    def test_an_over_cap_txt_is_absent_and_named(self) -> None:
        self.put(".txt", TXT)
        with mock.patch.object(rl_lyrics, "MAX_SIDECAR_BYTES", len(TXT) - 1):
            self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, ["txt_unreadable"])

    def test_a_txt_at_the_cap_is_read(self) -> None:
        self.put(".txt", TXT)
        with mock.patch.object(rl_lyrics, "MAX_SIDECAR_BYTES", len(TXT)):
            self.assertEqual(self.lyrics(EMPTY), UntimedLyrics(TXT))

    def test_a_symlinked_sidecar_is_not_followed(self) -> None:
        outside = self.folder.parent / "elsewhere.lrc"
        outside.write_text(LRC_TIMED, encoding="utf-8", newline="\n")
        self.audio.with_suffix(".lrc").symlink_to(outside)
        self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, ["lrc_unreadable"])

    def test_a_dangling_symlink_counts_as_present(self) -> None:
        self.audio.with_suffix(".txt").symlink_to(self.folder / "gone.txt")
        self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, ["txt_unreadable"])

    def test_a_fifo_sidecar_is_refused_without_blocking(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        os.mkfifo(self.audio.with_suffix(".lrc"))
        self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, ["lrc_unreadable"])

    def test_a_read_error_is_named(self) -> None:
        self.put(".txt", TXT)
        with mock.patch.object(rl_files.os, "read", side_effect=OSError(5, "io")):
            self.assertIsNone(self.lyrics(EMPTY))
        self.assertEqual(self.problems, ["txt_unreadable"])

    def test_a_problem_never_carries_a_path(self) -> None:
        self.put(".lrc", b"\xff")
        self.put(".txt", b"\xff")
        self.lyrics(EMPTY)
        for problem in self.problems:
            self.assertNotIn(str(self.folder), problem)
            self.assertNotIn("Harbor", problem)


class ReadSidecarTest(LyricsCase):
    def test_bytes_that_are_not_utf8_are_none(self) -> None:
        self.assertIsNone(rl_lyrics.read_sidecar(self.put(".txt", b"caf\xe9")))

    def test_a_missing_file_is_none(self) -> None:
        self.assertIsNone(rl_lyrics.read_sidecar(self.folder / "absent.txt"))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
