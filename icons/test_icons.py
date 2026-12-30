"""Aggregator for the icons tool's grouped suites in `tests/`, plus the entry point's own test.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about. Every stem carries the `ic_` prefix because the project gate type-checks every
folder's tests in one mypy batch, where two same-named modules are a `Duplicate module
named` error. `load_tests` runs them all under this module, so `python_gate` measures them
with coverage scoped to `icons.py` plus `src/`. The guard below fails when a suite file
yields fewer tests than its floor, so a suite that stops loading cannot pass unseen.

Entry point assumptions: run bare, or under `python_gate`, which runs it from this folder.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
# import-alone: tests
sys.path.insert(0, str(_HERE))

import icons  # noqa: E402 - the subject

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_ic_art.py": 36,
    "test_ic_menu.py": 26,
    "test_ic_outputs.py": 39,
    "test_ic_cli.py": 13,
    "test_ic_libs.py": 4,
    "test_ic_export.py": 7,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `tests/`, loaded as top-level modules."""
    loader = unittest.TestLoader()
    return loader.discover(str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR))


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
    """The entry point puts src/ on the path."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(icons.SRC_DIR), sys.path)


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when tests/ discovery loses a file or falls below a floor."""

    def test_grouped_suite_meets_its_per_file_floor(self) -> None:
        found_by_file = _tests_by_module(_grouped_suite())
        self.assertEqual(found_by_file.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found_by_file[filename], floor)


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: run this module's own tests plus every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
