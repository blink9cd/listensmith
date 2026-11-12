"""The sample library holds what `README.md` says: three tracks, three lyrics paths, a cover.

Each track is read back through the relay's own readers, so a change to them that the
sample no longer exercises fails here.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

_SAMPLES = Path(__file__).resolve().parent
sys.path[:0] = [str(_SAMPLES), str(_SAMPLES.parent / "tests")]

import _rl_fixtures  # noqa: E402 - first: the network tripwire, and src/ on sys.path
import ln_paths  # noqa: E402 - on sys.path once _rl_fixtures is imported
import make_library  # noqa: E402 - the sample builder, beside this file
import rl_art  # noqa: E402 - on sys.path once _rl_fixtures is imported
import rl_lyrics  # noqa: E402 - same
import rl_tags  # noqa: E402 - same
from rl_types import TimedLyrics  # noqa: E402 - same


class MakeLibraryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.out = _rl_fixtures.temp_home(self) / "lib"
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(make_library.main(["--out", str(self.out)]), 0)
        self.album = self.out / make_library.ALBUM_DIR
        self.assertIn(str(self.album), printed.getvalue())

    def track(self, index: int) -> Path:
        return self.album / make_library.TRACKS[index][0]

    def lyrics(self, index: int) -> object:
        path = self.track(index)
        return rl_lyrics.lyrics_for(path, rl_tags.read_tags(path))

    def test_the_first_track_has_word_stamped_lrc_lyrics(self) -> None:
        lyrics = self.lyrics(0)
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(len(lyrics.lines), 4)
        self.assertTrue(all(line.words for line in lyrics.lines))

    def test_the_second_track_has_sylt_lyrics_only(self) -> None:
        self.assertFalse(self.track(1).with_suffix(".lrc").exists())
        lyrics = self.lyrics(1)
        assert isinstance(lyrics, TimedLyrics)
        self.assertEqual(
            [line.text for line in lyrics.lines],
            [text for _ms, text in make_library.SYLT_LINES],
        )
        self.assertTrue(all(not line.words for line in lyrics.lines))

    def test_the_third_track_has_no_lyrics_and_the_folder_cover(self) -> None:
        self.assertIsNone(self.lyrics(2))
        art = rl_art.art_for(
            self.track(2),
            rl_tags.read_tags(self.track(2)),
            ln_paths=ln_paths.paths_for(self.out.parent),
            catalog_id=None,
            artist=make_library.ARTIST,
            album=make_library.ALBUM,
        )
        assert art is not None
        self.assertEqual(art.content_type, "image/png")

    def test_the_cover_is_a_png_of_the_stated_side(self) -> None:
        data = make_library.cover_png(4)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(int.from_bytes(data[16:20], "big"), 4)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
