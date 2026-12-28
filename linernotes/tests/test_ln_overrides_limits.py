"""Tests for ln_overrides' limits on a hostile overrides file: size, nesting, and safe open."""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

import _ln_fixtures
import ln_overrides
import ln_paths
from ln_types import Paths

#: Nesting deep enough that tomllib's recursive parser runs out of stack.
DEPTH = 5000


def make_paths(test: unittest.TestCase) -> Paths:
    """Linernotes paths under a fresh temporary home, the data folder made."""
    paths = ln_paths.paths_for(_ln_fixtures.temp_home(test))
    paths.overrides_file.parent.mkdir(parents=True, exist_ok=True)
    return paths


def make_symlink(test: unittest.TestCase, link: Path, target: Path) -> None:
    """Create a symlink at `link` pointing to `target`, skipping if unprivileged."""
    try:
        link.symlink_to(target)
    except OSError:  # pragma: no cover - Windows without symlink privilege
        test.skipTest("symlink privilege unavailable")


class LimitsTest(unittest.TestCase):
    def test_a_file_over_the_cap_is_refused_unread(self) -> None:
        paths = make_paths(self)
        filler = "# " + "x" * 1000 + "\n"
        count = ln_overrides.OVERRIDES_MAX_BYTES // len(filler) + 1
        paths.overrides_file.write_text(filler * count, encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(ln_overrides.OverrideError, "over 1048576 bytes"):
            ln_overrides.load(paths)

    def test_a_file_at_the_cap_is_read(self) -> None:
        paths = make_paths(self)
        text = "#" * (ln_overrides.OVERRIDES_MAX_BYTES - 1) + "\n"
        paths.overrides_file.write_text(text, encoding="utf-8", newline="\n")
        self.assertEqual(ln_overrides.load(paths).artists, {})

    def test_deeply_nested_inline_arrays_are_refused(self) -> None:
        paths = make_paths(self)
        text = "x = " + "[" * DEPTH + "]" * DEPTH + "\n"
        paths.overrides_file.write_text(text, encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(ln_overrides.OverrideError, "nested too deeply"):
            ln_overrides.load(paths)

    def test_the_cap_is_one_megabyte(self) -> None:
        self.assertEqual(ln_overrides.OVERRIDES_MAX_BYTES, 1024 * 1024)

    def test_read_bounded_opens_with_nonblocking_nofollow_flags(self) -> None:
        paths = make_paths(self)
        paths.overrides_file.write_text("# ok\n", encoding="utf-8", newline="\n")
        expected_flags = (
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0)
        )
        seen_flags: list[int] = []
        real_open = os.open

        def spy_open(path: str | bytes | os.PathLike[str], flags: int) -> int:
            seen_flags.append(flags)
            return real_open(path, flags)

        with mock.patch.object(ln_overrides.os, "open", side_effect=spy_open):
            self.assertEqual(ln_overrides.load(paths).artists, {})
        self.assertEqual(seen_flags, [expected_flags])

    def test_a_symlink_at_the_overrides_path_is_refused(self) -> None:
        paths = make_paths(self)
        target = paths.root / "real.toml"
        target.write_text("# ok\n", encoding="utf-8", newline="\n")
        make_symlink(self, paths.overrides_file, target)
        with self.assertRaisesRegex(ln_overrides.OverrideError, "regular file"):
            ln_overrides.load(paths)

    def test_a_dangling_symlink_at_the_overrides_path_is_refused(self) -> None:
        paths = make_paths(self)
        make_symlink(self, paths.overrides_file, paths.root / "missing.toml")
        with self.assertRaisesRegex(ln_overrides.OverrideError, "regular file"):
            ln_overrides.load(paths)

    def test_a_non_regular_descriptor_is_refused_and_closed(self) -> None:
        paths = make_paths(self)
        paths.overrides_file.write_text("# ok\n", encoding="utf-8", newline="\n")
        opened: list[int] = []
        real_open = os.open

        def spy_open(path: str | bytes | os.PathLike[str], flags: int) -> int:
            fd = real_open(path, flags)
            opened.append(fd)
            return fd

        fake_stat = mock.Mock(st_mode=stat.S_IFIFO | 0o600)
        with (
            mock.patch.object(ln_overrides.os, "open", side_effect=spy_open),
            mock.patch.object(ln_overrides.os, "fstat", return_value=fake_stat),
            self.assertRaisesRegex(ln_overrides.OverrideError, "regular file"),
        ):
            ln_overrides.load(paths)
        self.assertEqual(len(opened), 1)
        with self.assertRaises(OSError):
            os.fstat(opened[0])

    def test_a_fifo_at_the_overrides_path_is_refused_without_blocking(self) -> None:
        if sys.platform == "win32":
            self.skipTest("needs FIFOs")  # pragma: only-on win32
        paths = make_paths(self)
        os.mkfifo(paths.overrides_file)
        with self.assertRaisesRegex(ln_overrides.OverrideError, "regular file"):
            ln_overrides.load(paths)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
