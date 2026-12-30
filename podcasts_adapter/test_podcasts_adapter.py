"""Entry point and suite aggregator for the Podcasts adapter's Python CLI tests.

Runs this module's entry-point checks plus every ``test_*.py`` under ``tests/`` via
``load_tests``, so ``python_gate`` measures coverage across ``podcasts_adapter.py``.
All tests run against injected fakes and temporary directories; nothing touches the
real host, launchd, swift, codesign, Inkscape, or ~/Applications.

Entry point assumptions: run bare, or under ``python_gate`` from this folder.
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
sys.path.insert(0, str(_SUITE_DIR))

import podcasts_adapter  # noqa: E402 - subject under test

#: Minimum test count per grouped suite file so a broken discovery cannot pass silently.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_pc_cli.py": 21,
    "test_pc_dispatcher.py": 1,
    "test_pc_contract_golden.py": 6,
}


def _grouped_suite() -> unittest.TestSuite:
    """Discover every ``test_*.py`` under ``tests/`` as top-level modules."""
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


class ParserHelpTest(unittest.TestCase):
    """The CLI parser exposes named options, live defaults, and prerequisites."""

    def test_parser_uses_caller_prog(self) -> None:
        self.assertEqual(
            podcasts_adapter.build_parser("custom-prog").prog, "custom-prog"
        )

    def test_top_help_names_prerequisites_and_exit_codes(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as stop:
            podcasts_adapter.build_parser("podcasts_adapter.py").parse_args(["--help"])
        self.assertEqual(stop.exception.code, 0)
        text = " ".join(buf.getvalue().split())
        self.assertIn("Prerequisites:", text)
        self.assertIn("Exit codes:", text)
        for sub in ("build", "install", "uninstall", "status"):
            self.assertIn(sub, text)

    def test_install_help_shows_live_port_defaults(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as stop:
            podcasts_adapter.build_parser("podcasts_adapter.py").parse_args(
                ["install", "--help"]
            )
        self.assertEqual(stop.exception.code, 0)
        text = " ".join(buf.getvalue().split())
        self.assertIn(f"(default: {podcasts_adapter.DEFAULT_STORE_PORT})", text)
        self.assertIn(f"(default: {podcasts_adapter.DEFAULT_RELAY_PORT})", text)

    def test_build_help_hides_default_none_on_required_out(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit) as stop:
            podcasts_adapter.build_parser("podcasts_adapter.py").parse_args(
                ["build", "--help"]
            )
        self.assertEqual(stop.exception.code, 0)
        self.assertNotIn("(default: None)", buf.getvalue())


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when ``tests/`` discovery loses a file or drops below its floor."""

    def test_grouped_suite_meets_floor(self) -> None:
        found = _tests_by_module(_grouped_suite())
        self.assertEqual(found.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found[filename], floor)


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest hook: run this module's tests plus every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
