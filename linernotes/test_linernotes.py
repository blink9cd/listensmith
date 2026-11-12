"""Aggregator for linernotes' grouped suites in `tests/`, plus the entry point's own test.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about. Every stem carries the `ln_` prefix because mypy checks a folder's tests in one
batch, where two same-named modules are a `Duplicate module named` error. `load_tests` runs
them all under this module, so one coverage run over this file measures them, scoped to
`linernotes.py` plus `src/`. The guard below fails when a suite file yields fewer tests
than its floor, so a suite that stops loading cannot pass unseen.

Entry point assumptions: run bare, from any folder.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
sys.path.insert(0, str(_HERE))

import linernotes  # noqa: E402 - the subject

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_ln_agents.py": 15,
    "test_ln_artist.py": 26,
    "test_ln_cache.py": 27,
    "test_ln_cache_upgrade.py": 14,
    "test_ln_cli.py": 23,
    "test_ln_cli_admin.py": 7,
    "test_ln_cli_owner.py": 30,
    "test_ln_cover.py": 25,
    "test_ln_host.py": 4,
    "test_ln_http.py": 27,
    "test_ln_libs.py": 8,
    "test_ln_live.py": 3,
    "test_ln_match.py": 13,
    "test_ln_musicbrainz.py": 24,
    "test_ln_names.py": 33,
    "test_ln_overrides.py": 49,
    "test_ln_overrides_limits.py": 4,
    "test_ln_paths.py": 9,
    "test_ln_read.py": 25,
    "test_ln_run.py": 28,
    "test_ln_run_guard.py": 11,
    "test_ln_run_retry.py": 5,
    "test_ln_status.py": 33,
    "test_ln_store_read.py": 21,
    "test_ln_tags.py": 26,
    "test_ln_terminal.py": 9,
    "test_ln_wiki.py": 46,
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
    """The entry point puts src/ on the path and builds the command line."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(linernotes.SRC_DIR), sys.path)

    def test_the_parser_is_named_by_its_caller(self) -> None:
        self.assertEqual(linernotes.build_parser("invented").prog, "invented")

    def test_session_check_help_names_the_not_installed_case(self) -> None:
        parser = linernotes.build_parser("invented")
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            with self.assertRaises(SystemExit):
                parser.parse_args(["status", "--help"])
        text = " ".join(shown.getvalue().split())
        self.assertIn("nothing when healthy or not installed", text)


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
