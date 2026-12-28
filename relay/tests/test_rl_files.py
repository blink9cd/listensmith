"""Tests for rl_files: the one safe open and capped reads every relay file read goes through, and `sniff`."""

from __future__ import annotations

import errno
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_files
from hypothesis import given
from hypothesis import strategies as st

JPEG = _rl_fixtures.tiny_jpeg()
PNG = _rl_fixtures.tiny_png()
WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00"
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

    def test_webp_is_recognized_and_malformed_riff_is_none(self) -> None:
        self.assertEqual(rl_files.sniff(WEBP), "image/webp")
        self.assertIsNone(rl_files.sniff(b"RIFF\x1a\x00\x00\x00WAVEfmt "))
        self.assertIsNone(rl_files.sniff(b"RIFF\x00\x00\x00\x00WEB"))

    @given(st.binary(max_size=64))
    def test_fuzz_sniff(self, data: bytes) -> None:
        self.assertIn(
            rl_files.sniff(data), (None, "image/jpeg", "image/png", "image/webp")
        )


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

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_symlink_is_refused_unless_followed(self) -> None:
        link = self.folder / "link.txt"
        link.symlink_to(self.path)
        self.assertIsNone(self.read(link))
        self.assertEqual(self.read(link, follow_symlinks=True), DATA)

    def test_a_fifo_is_none_without_blocking(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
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


class OpenRegularTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)
        self.path = self.folder / "notes.txt"
        self.path.write_bytes(DATA)

    def test_a_regular_file_opens_to_a_descriptor_at_its_start(self) -> None:
        descriptor = rl_files.open_regular(self.path)
        try:
            self.assertEqual(os.read(descriptor, 64), DATA)
        finally:
            os.close(descriptor)

    def test_a_missing_file_raises_its_os_error(self) -> None:
        with self.assertRaises(FileNotFoundError):
            rl_files.open_regular(self.folder / "absent.txt")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_symlink_is_refused_unless_followed(self) -> None:
        link = self.folder / "link.txt"
        link.symlink_to(self.path)
        with self.assertRaises(OSError) as caught:
            rl_files.open_regular(link)
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        descriptor = rl_files.open_regular(link, follow_symlinks=True)
        os.close(descriptor)

    def test_a_fifo_or_directory_is_not_regular_and_is_closed(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes and refuses os.open on folders")
        fifo = self.folder / "fifo.txt"
        os.mkfifo(fifo)
        for path in (fifo, self.folder):
            with self.subTest(path=path.name):
                with mock.patch.object(rl_files.os, "close", wraps=os.close) as close:
                    with self.assertRaises(rl_files.NotRegularFileError):
                        rl_files.open_regular(path)
                close.assert_called_once()

    def test_a_folder_refused_with_permission_error_is_not_regular(self) -> None:
        # Windows refuses os.open on a folder with PermissionError rather than opening it.
        with (
            mock.patch.object(
                rl_files.os, "open", side_effect=PermissionError("denied")
            ),
            self.assertRaises(rl_files.NotRegularFileError),
        ):
            rl_files.open_regular(self.folder)

    def test_a_regular_file_refused_with_permission_error_raises(self) -> None:
        with (
            mock.patch.object(
                rl_files.os, "open", side_effect=PermissionError("denied")
            ),
            self.assertRaises(PermissionError),
        ):
            rl_files.open_regular(self.path)

    def test_not_regular_is_no_os_error(self) -> None:
        # A caller tells "not a regular file" from an I/O failure by the exception's type.
        self.assertFalse(issubclass(rl_files.NotRegularFileError, OSError))

    def test_a_non_regular_fstat_is_refused_and_closed(self) -> None:
        fake_stat = mock.Mock(st_mode=stat.S_IFIFO | 0o600)
        with (
            mock.patch.object(rl_files.os, "fstat", return_value=fake_stat),
            mock.patch.object(rl_files.os, "close", wraps=os.close) as close,
        ):
            with self.assertRaises(rl_files.NotRegularFileError):
                rl_files.open_regular(self.path)
        close.assert_called_once()

    def test_a_stat_failure_closes_the_descriptor_and_propagates(self) -> None:
        for error in (OSError(errno.EIO, "io"), MemoryError()):
            with self.subTest(error=type(error).__name__):
                with (
                    mock.patch.object(rl_files.os, "fstat", side_effect=error),
                    mock.patch.object(rl_files.os, "close", wraps=os.close) as close,
                ):
                    with self.assertRaises(type(error)):
                        rl_files.open_regular(self.path)
                close.assert_called_once()


class ReadTextCappedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)
        self.path = self.folder / "notes.txt"

    def read(self, data: bytes, cap: int = 1024) -> str | None:
        self.path.write_bytes(data)
        return rl_files.read_text_capped(self.path, cap)

    def test_utf8_text_reads_and_a_bom_is_dropped(self) -> None:
        self.assertEqual(self.read(DATA), DATA.decode())
        self.assertEqual(self.read(b"\xef\xbb\xbf" + DATA), DATA.decode())

    def test_a_body_that_is_not_utf8_is_none(self) -> None:
        self.assertIsNone(self.read(b"caf\xe9\n"))

    def test_the_cap_holds(self) -> None:
        self.assertEqual(self.read(DATA, len(DATA)), DATA.decode())
        self.assertIsNone(self.read(DATA, len(DATA) - 1))

    def test_a_refused_file_is_none(self) -> None:
        link = self.folder / "link.txt"
        self.path.write_bytes(DATA)
        link.symlink_to(self.path)
        for path in (self.folder / "absent.txt", link, self.folder):
            with self.subTest(path=path.name):
                self.assertIsNone(rl_files.read_text_capped(path, 1024))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
