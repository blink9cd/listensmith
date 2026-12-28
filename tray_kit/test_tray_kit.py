"""Aggregator for tray_kit's grouped Python suites under tests/, plus entry and sample tests.

The real suites live in the sibling ``tests/`` folder, each named for the module under
``src/`` it tests. ``load_tests`` folds them into this module so ``python_gate`` measures
100% branch coverage across ``tray_kit.py`` and ``src/``.

Entry point assumptions: run bare, or under ``python_gate`` from this folder.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import tray_kit  # noqa: E402 - the subject

#: Minimum test methods each grouped file under tests/ must yield.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_tk_actions.py": 14,
    "test_tk_install.py": 18,
    "test_tk_install_icons.py": 3,
    "test_tk_install_safety.py": 9,
    "test_tk_layout.py": 18,
    "test_tk_page_app.py": 14,
    "test_tk_publish.py": 1,
    "test_tk_shortcut.py": 9,
    "test_tk_status.py": 12,
    "test_tk_swap.py": 5,
    "test_tk_switch.py": 9,
    "test_tk_update_order.py": 10,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every ``test_*.py`` under ``tests/``, loaded as top-level modules."""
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
    """The entry module puts src/ and the shared libraries on sys.path."""

    def test_src_and_libraries_are_reachable(self) -> None:
        self.assertIn(str(tray_kit.SRC_DIR), sys.path)
        self.assertEqual(tray_kit.SRC_DIR, _HERE / "src")
        for name in (
            "agent_scheduler",
            "atomic_write",
            "bounded_run",
            "os_schedule_gen",
            "schtasks_agent",
            "status_report",
        ):
            with self.subTest(name=name):
                self.assertIn(name, tray_kit.LIBRARIES)

    def test_nearest_library_returns_none_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(
                tray_kit._nearest_library("nonexistent_lib", Path(tmp) / "a" / "b")
            )

    def test_shortcut_path_reexport(self) -> None:
        app_data = Path("C:/Example/AppData/Roaming")
        self.assertEqual(
            tray_kit.shortcut_path(app_data, "Example Tool"),
            app_data
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Example Tool.lnk",
        )

    def test_page_app_reexports(self) -> None:
        self.assertTrue(callable(tray_kit.install_page_app))
        self.assertTrue(callable(tray_kit.uninstall_page_app))
        self.assertTrue(callable(tray_kit.check_page_app))
        self.assertEqual(
            tray_kit.page_app_arguments(
                Path(r"C:\Data\page-app.json"), Path(r"C:\Web")
            ),
            r"--page-app C:\Data\page-app.json C:\Web",
        )


class SampleTest(unittest.TestCase):
    """The shipped samples load cleanly against the Python half."""

    def test_sample_tray_layout_loads(self) -> None:
        layout = tray_kit.load_layout(_HERE / "samples" / "tray_layout.json")
        self.assertEqual(layout.job_name, "local.example.tray")
        self.assertEqual(layout.display_name, "Example Tool")

    def test_sample_tray_layout_holds_exact_base_keys(self) -> None:
        doc = json.loads(
            (_HERE / "samples" / "tray_layout.json").read_text(encoding="utf-8")
        )
        self.assertEqual(frozenset(doc), tray_kit.BASE_KEYS)

    def test_sample_settings_validates_against_sample_layout(self) -> None:
        layout = tray_kit.load_layout(_HERE / "samples" / "tray_layout.json")
        settings = json.loads(
            (_HERE / "samples" / "settings.json").read_text(encoding="utf-8")
        )
        tray_kit.validate_settings(settings, expected_job=layout.job_name)


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when tests/ discovery loses a file or falls below its floor."""

    def test_grouped_suite_meets_per_file_floor(self) -> None:
        found_by_file = _tests_by_module(_grouped_suite())
        self.assertEqual(found_by_file.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found_by_file[filename], floor)


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest hook: run this module's own tests plus every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
