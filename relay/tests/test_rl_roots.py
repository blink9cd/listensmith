"""Tests for rl_roots: a path the relay opens resolves to a regular file inside a music root."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import _rl_fixtures
import rl_roots

if sys.platform == "win32":
    # POSIX only, as the relay is; also lets a win32 type-check pass skip os.mkfifo.
    raise unittest.SkipTest("the relay runs on POSIX only")


class ResolveInsideTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.track = self.root / "The Paper Lanterns" / "Saltwater Almanac" / "03.mp3"
        self.track.parent.mkdir(parents=True)
        self.track.write_bytes(b"invented")
        self.outside = self.home / "elsewhere.mp3"
        self.outside.write_bytes(b"invented")

    def resolve(self, text: str, *roots: Path) -> Path | None:
        return rl_roots.resolve_inside(text, roots or (self.root,))

    def test_a_file_inside_the_root_resolves(self) -> None:
        self.assertEqual(self.resolve(str(self.track)), self.track)

    def test_dot_dot_out_of_the_root_refuses(self) -> None:
        text = str(self.root / "The Paper Lanterns" / ".." / ".." / "elsewhere.mp3")
        self.assertIsNone(self.resolve(text))

    def test_dot_dot_that_stays_inside_resolves(self) -> None:
        text = str(self.track.parent / ".." / "Saltwater Almanac" / "03.mp3")
        self.assertEqual(self.resolve(text), self.track)

    def test_a_symlink_out_of_the_root_refuses(self) -> None:
        link = self.root / "link.mp3"
        link.symlink_to(self.outside)
        self.assertIsNone(self.resolve(str(link)))

    def test_a_symlink_within_the_root_resolves_to_its_target(self) -> None:
        link = self.root / "link.mp3"
        link.symlink_to(self.track)
        self.assertEqual(self.resolve(str(link)), self.track)

    def test_a_directory_refuses(self) -> None:
        self.assertIsNone(self.resolve(str(self.track.parent)))

    def test_a_missing_file_refuses(self) -> None:
        self.assertIsNone(self.resolve(str(self.track.parent / "04.mp3")))

    def test_the_root_itself_refuses(self) -> None:
        self.assertIsNone(self.resolve(str(self.track), self.track))

    def test_a_file_in_a_second_root_resolves(self) -> None:
        second = self.home / "Podcasts"
        episode = second / "episode.m4a"
        second.mkdir()
        episode.write_bytes(b"invented")
        self.assertEqual(self.resolve(str(episode), self.root, second), episode)

    def test_a_sibling_sharing_the_roots_prefix_refuses(self) -> None:
        sibling = self.home / "Music2" / "03.mp3"
        sibling.parent.mkdir()
        sibling.write_bytes(b"invented")
        self.assertIsNone(self.resolve(str(sibling)))

    def test_a_root_given_through_a_symlink_still_confines(self) -> None:
        alias = self.home / "alias"
        alias.symlink_to(self.root)
        self.assertEqual(self.resolve(str(self.track), alias), self.track)
        self.assertIsNone(self.resolve(str(self.outside), alias))

    def test_a_relative_path_refuses(self) -> None:
        relative = os.path.relpath(self.track)
        self.assertIsNone(self.resolve(relative))

    def test_an_empty_or_nul_path_refuses(self) -> None:
        self.assertIsNone(self.resolve(""))
        self.assertIsNone(self.resolve(str(self.track) + "\x00"))

    def test_no_roots_refuses(self) -> None:
        self.assertIsNone(rl_roots.resolve_inside(str(self.track), ()))

    def test_a_fifo_inside_the_root_refuses(self) -> None:
        fifo = self.root / "pipe.mp3"
        os.mkfifo(fifo)
        self.assertIsNone(self.resolve(str(fifo)))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
