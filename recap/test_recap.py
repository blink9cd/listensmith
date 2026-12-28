"""Entry-point tests and grouped-suite runner for the listensmith recap role."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

import recap

_SUITE_DIR = Path(__file__).resolve().parent / "tests"

#: Per-file test floor for `tests/`, guarding against silent discovery drops.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_rc_art.py": 4,
    "test_rc_devices.py": 4,
    "test_rc_html_sources.py": 1,
    "test_rc_read.py": 5,
    "test_rc_stats.py": 8,
    "test_rc_render.py": 8,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `tests/`, loaded as top-level modules."""
    return unittest.TestLoader().discover(
        str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR)
    )


def _tests_by_module(suite: unittest.TestSuite) -> dict[str, int]:
    """Flatten a nested test suite into a per-module test count."""
    counts: dict[str, int] = {}
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            for module, count in _tests_by_module(item).items():
                counts[module] = counts.get(module, 0) + count
        else:
            filename = f"{type(item).__module__}.py"
            counts[filename] = counts.get(filename, 0) + 1
    return counts


class EntryPointTest(unittest.TestCase):
    """The entry point puts src/ on the path and names itself as told."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(recap.SRC_DIR), sys.path)

    def test_main_names_itself_by_prog(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            recap.main(["--help"], prog="invented")
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("usage: invented", out.getvalue())

    def test_strict_iso_date_and_corrupt_store_exit_2(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            for bad_date in ("20260101", "2026-W01-1", "2026-1-5"):
                self.assertEqual(recap.main(["--from", bad_date]), 2)
        with tempfile.TemporaryDirectory() as tmp:
            corrupt = Path(tmp) / "corrupt.sqlite3"
            corrupt.write_bytes(b"not a sqlite database")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = recap.main(["--store", str(corrupt)])
            self.assertEqual(code, 2)
            self.assertIn("ERROR:", err.getvalue())


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Every test file under `tests/` is discovered and meets its per-file floor."""

    def test_grouped_suite_meets_its_per_file_floor(self) -> None:
        found = _tests_by_module(_grouped_suite())
        self.assertEqual(found.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            self.assertGreaterEqual(found[filename], floor, filename)


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """Include every grouped suite under `tests/` alongside this module's tests."""
    del loader
    tests.addTests(_grouped_suite())
    return tests


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
