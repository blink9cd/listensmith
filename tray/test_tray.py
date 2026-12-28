"""Pytest and unittest entry point for ListenSmith's Windows tray tests.

Discovers the grouped test modules under `tests/` (`test_ls_tray_cli.py`,
`test_ls_tray_check.py`, `test_ls_tray_actions.py`) alongside layout and contract
checks so both `python -m unittest test_tray.py` and `pytest` run the full suite.
"""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_TRAY_DIR = Path(__file__).resolve().parent
_TRAY_KIT_TESTS = _TRAY_DIR.parent / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import tray  # noqa: E402 - module under test
import agent_scheduler  # noqa: E402 - on sys.path via tray
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_config  # noqa: E402 - on sys.path via tray
import tray_kit  # noqa: E402 - on sys.path via tray

_SUITE_DIR = _TRAY_DIR / "tests"

#: Minimum test count per grouped suite file so a broken discovery cannot pass silently.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_ls_tray_actions.py": 4,
    "test_ls_tray_check.py": 6,
    "test_ls_tray_cli.py": 8,
    "test_ls_tray_hardening.py": 10,
    "test_ls_tray_linernotes.py": 4,
    "test_ls_tray_relay.py": 3,
    "test_ls_tray_services.py": 2,
    "test_ls_tray_store_edit.py": 5,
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


class TestTrayLayoutAndSamples(unittest.TestCase):
    """Contract checks on `layout.json`, `tray_kit` paths, and `samples/`."""

    def test_layout_loads_with_pinned_identity(self) -> None:
        """layout.json validates through tray_kit.load_layout with ListenSmith values."""
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        self.assertEqual(layout.display_name, "ListenSmith")
        self.assertEqual(layout.job_name, "local.listensmith.tray")
        self.assertEqual(layout.exe_name, "ListenSmith.exe")
        self.assertEqual(layout.data_dir, "listensmith/tray")
        self.assertEqual(layout.install_dir, "listensmith/tray-app")
        self.assertEqual(layout.version, "0.1.0")

    def test_shell_project_path_exists(self) -> None:
        """Derived TrayKit.Shell.csproj path resolves to an existing file."""
        csproj = tray.shell_project_path()
        self.assertEqual(csproj.name, "TrayKit.Shell.csproj")
        self.assertTrue(csproj.is_file())

    def test_sample_settings_validates_through_tray_kit(self) -> None:
        """samples/settings.json passes tray_kit.validate_settings."""
        sample_path = _TRAY_DIR / "samples" / "settings.json"
        settings = json.loads(sample_path.read_text(encoding="utf-8"))
        tray_kit.validate_settings(settings, expected_job="local.listensmith.tray")
        self.assertEqual(settings["left_click_action"], "Open ListenSmith\u2026")
        self.assertEqual(settings["attention_key"], "items")

    def test_sample_page_app_matches_pinned_action_specs(self) -> None:
        """samples/page-app.json lists every pinned action in ls_tray_config.ACTION_SPECS."""
        sample_path = _TRAY_DIR / "samples" / "page-app.json"
        page_app = json.loads(sample_path.read_text(encoding="utf-8"))
        self.assertEqual(set(page_app["actions"]), set(ls_tray_config.ACTION_SPECS))

    def test_install_refuses_symlinked_page_app_json(self) -> None:
        """_run_install refuses with exit 2 if page-app.json is a symlink or reparse point."""
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            sched = _tk_fixtures.FakeScheduler(
                readings=[
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.ABSENT, None, ""
                    ),
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.INSTALLED, True, ""
                    ),
                ]
            )
            host, _s, _l, _o, err = _tk_fixtures.make_host(tmp, scheduler=sched)
            orig_lstat = Path.lstat

            def _fake_lstat(path: Path) -> object:
                if path.name == ls_tray_config.PAGE_APP_NAME:
                    return types.SimpleNamespace(
                        st_mode=stat.S_IFREG,
                        st_file_attributes=atomic_write.REPARSE_POINT,
                    )
                return orig_lstat(path)

            def _noop_run(
                cmd: list[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

            with mock.patch.object(
                Path, "lstat", autospec=True, side_effect=_fake_lstat
            ):
                code = tray.main(
                    ["--mode", "install"], host=host, home=tmp, run=_noop_run
                )
            self.assertEqual(code, 2)
            self.assertIn("reparse point", err.getvalue())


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
    """Include grouped test suites under `tests/` alongside `test_tray.py`."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
