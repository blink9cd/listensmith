"""Tests for ln_overrides' limits on a hostile overrides file: its size and its nesting."""

from __future__ import annotations

import unittest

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


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
