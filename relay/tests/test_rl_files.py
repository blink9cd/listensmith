"""Tests for rl_files: the one safe capped reader every relay file read goes through, and `sniff`."""

from __future__ import annotations

import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import rl_files
from hypothesis import given
from hypothesis import strategies as st

if sys.platform == "win32":
    # POSIX only, as the relay is; also lets a win32 type-check pass skip os.mkfifo.
    raise unittest.SkipTest("the relay runs on POSIX only")

JPEG = _rl_fixtures.tiny_jpeg()
PNG = _rl_fixtures.tiny_png()
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
DATA = b"Lanterns low over the harbor\n"


class SniffTest(unittest.TestCase):
    def test_jpeg_and_png_are_recognized(self) -> None:
        self.assertEqual(rl_files.sniff(JPEG), "image/jpeg")
        self.assertEqual(rl_files.sniff(PNG), "image/png")

    def test_anything_else_is_none(self) -> None:
        for data in (GIF, b"", b"\xff\xd8", PNG[:7], b"<svg/>"):
            with self.subTest(data=data):
                self.assertIsNone(rl_files.sniff(data))

    @given(st.binary(max_size=64))
    def test_fuzz_sniff(self, data: bytes) -> None:
        self.assertIn(rl_files.sniff(data), (None, "image/jpeg", "image/png"))


class ReadRegularCappedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)
        self.path = self.folder / "notes.txt"
        self.path.write_bytes(DATA)

    def read(self, path: Path, cap: int = 1024, **options: bool) -> bytes | None:
        return rl_files.read_regular_capped(path, cap, **options)

    def test_a_regular_file_reads_whole(self) -> None:
        self.assertEqual(self.read(self.path), DATA)

    def test_a_file_at_the_cap_reads_and_one_past_is_none(self) -> None:
        self.assertEqual(self.read(self.path, len(DATA)), DATA)
        self.assertIsNone(self.read(self.path, len(DATA) - 1))

    def test_an_over_cap_file_is_never_read_whole(self) -> None:
        sizes: list[int] = []
        real_read = os.read

        def counting(descriptor: int, size: int) -> bytes:
            sizes.append(size)
            return real_read(descriptor, size)

        with mock.patch.object(rl_files.os, "read", side_effect=counting):
            self.assertIsNone(self.read(self.path, 4))
        self.assertLessEqual(sum(sizes), 5 + 5)

    def test_a_long_file_is_read_in_chunks(self) -> None:
        real_read = os.read
        with mock.patch.object(
            rl_files.os, "read", side_effect=lambda fd, n: real_read(fd, min(n, 3))
        ):
            self.assertEqual(self.read(self.path), DATA)

    def test_a_missing_file_is_none(self) -> None:
        self.assertIsNone(self.read(self.folder / "absent.txt"))

    def test_a_symlink_is_refused_unless_followed(self) -> None:
        link = self.folder / "link.txt"
        link.symlink_to(self.path)
        self.assertIsNone(self.read(link))
        self.assertEqual(self.read(link, follow_symlinks=True), DATA)

    def test_a_fifo_is_none_without_blocking(self) -> None:
        fifo = self.folder / "fifo.txt"
        os.mkfifo(fifo)
        self.assertIsNone(self.read(fifo))

    def test_a_directory_is_none(self) -> None:
        self.assertIsNone(self.read(self.folder))

    def test_a_read_or_stat_error_is_none_and_the_file_is_closed(self) -> None:
        for name in ("read", "fstat"):
            with self.subTest(name=name):
                with (
                    mock.patch.object(
                        rl_files.os, name, side_effect=OSError(errno.EIO, "io")
                    ),
                    mock.patch.object(rl_files.os, "close", wraps=os.close) as close,
                ):
                    self.assertIsNone(self.read(self.path))
                close.assert_called_once()


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
