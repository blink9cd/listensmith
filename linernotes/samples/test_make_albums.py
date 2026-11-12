"""The sample albums builder: the files it writes and the tags linernotes reads back."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SAMPLES = Path(__file__).resolve().parent
sys.path[:0] = [str(_SAMPLES), str(_SAMPLES.parent / "tests")]

import _ln_fixtures  # noqa: E402 - first: the network tripwire, and src/ on sys.path
import ln_tags  # noqa: E402 - on sys.path once _ln_fixtures is imported
import make_albums  # noqa: E402 - the sample builder, beside this file
from ln_types import ArtistSeed  # noqa: E402 - on sys.path once _ln_fixtures is imported


class MakeAlbumsTest(unittest.TestCase):
    def test_writes_empty_tagged_files_the_walk_reads_as_three_seeds(self) -> None:
        out = _ln_fixtures.temp_home(self) / "Albums"
        self.assertEqual(make_albums.main(["--out", str(out)]), 0)
        files = sorted(out.rglob("*.mp3"))
        self.assertEqual(len(files), len(make_albums.TRACKS))
        seeds = ln_tags.seeds_from_folder(out, on_skip=self.fail)
        self.assertEqual(
            sorted(seeds, key=lambda seed: seed.name),
            [
                ArtistSeed("Marigold Static", frozenset({"Night Transit"})),
                ArtistSeed(
                    "The Glass Orchards",
                    frozenset({"Harbor Lights"}),
                    "00000000-0000-4000-8000-000000000001",
                ),
                ArtistSeed("Velvet Orchard", frozenset({"Low Tide"})),
            ],
        )

    def test_running_twice_rewrites_the_same_files(self) -> None:
        out = _ln_fixtures.temp_home(self) / "Albums"
        first = make_albums.make_albums(out)
        self.assertEqual(make_albums.make_albums(out), first)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
