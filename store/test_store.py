"""Aggregator for the store's grouped suites in `tests/`, plus the bootstrap's own test.

The real suites live in the sibling `tests/` folder, each named for the module under
`src/` it is about (`test_store_agents.py`, `test_store_config.py`,
`test_store_correct.py`, `test_store_count.py`, `test_store_db.py`,
`test_store_deadline.py`, `test_store_destination.py`, `test_store_export.py`,
`test_store_generation.py`,
`test_store_import.py`, `test_store_ingest.py`, `test_store_libs.py`,
`test_store_report.py`, `test_store_serving.py`, `test_store_status.py`,
`test_store_token.py`, `test_store_server.py`, `test_store_server_hardening.py` for
hostile request shapes, and
`test_store_server_live.py`, the endpoint's boundary test, which launches
`store.py serve`); a module may share another's suite, as `store_layout` shares
`test_store_generation.py` with the reader it serves, `store_host` shares
`test_store_config.py`, and a suite may be split in two, as `test_store_import_links.py`
is, and as the command line's is: `test_store_cli.py` for the data commands and
`test_store_cli_admin.py` for install, uninstall, status and the parser, and as the
export's is, with `test_store_export_state.py` for the record a run must be able to
write, and as the agents' is, with `test_store_agent_env.py` for the environment the
agents carry beyond PATH, and as status's is, with
`test_store_session.py` for the session check's limit on a launchctl call,
`test_store_status_cause.py` for what the Monitor is told beyond a reason's text,
`test_store_slow.py` for a status that only ran out of time, and
`test_store_starve.py` for a slow call that must not hide a dead server. These suites are named for a
behavior rather than a module:
`test_store_baseline_files.py`, a baseline at the read cap, exported and restored,
`test_store_config_shared.py`, the config folder, reader and modes every writer shares,
`test_store_listens_decode.py`, an imported listens file decoded once, and
`test_store_soak.py`, the server held at its cap for minutes on demand, with the tests of
the soak support (`tests/_store_soak.py`) the relay's soak shares. Each imports
`tests/_store_fixtures.py` first. Every stem carries the `store_` prefix because one
mypy batch over every folder's tests reports two same-named modules as a
`Duplicate module named` error. `load_tests` runs them all under this module, so one
coverage run, scoped to `store.py` plus `src/`, measures them all.
The guard below fails when a suite file yields fewer tests than its floor, so a suite
that stops loading cannot pass unseen.

Entry point assumptions: run bare, or by a test runner started from this folder.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
sys.path.insert(0, str(_HERE))

import store  # noqa: E402 - the subject; its import is the bootstrap under test

#: The number of test methods each grouped file under tests/ must yield. FLOORS,
#: restated rather than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_store_agents.py": 7,
    "test_store_agent_env.py": 4,
    "test_store_baseline_files.py": 7,
    "test_store_baselines.py": 15,
    "test_store_cli.py": 33,
    "test_store_cli_admin.py": 28,
    "test_store_config.py": 42,
    "test_store_config_shared.py": 12,
    "test_store_correct.py": 23,
    "test_store_correct_json.py": 3,
    "test_store_deadline.py": 10,
    "test_store_destination.py": 10,
    "test_store_count.py": 12,
    "test_store_db.py": 21,
    "test_store_device_merge.py": 15,
    "test_store_export.py": 33,
    "test_store_export_state.py": 3,
    "test_store_foreign.py": 5,
    "test_store_generation.py": 12,
    "test_store_import.py": 20,
    "test_store_import_links.py": 7,
    "test_store_ingest.py": 36,
    "test_store_launcher.py": 19,
    "test_store_libs.py": 7,
    "test_store_listens_decode.py": 2,
    "test_store_server.py": 35,
    "test_store_server_baseline.py": 6,
    "test_store_server_hardening.py": 33,
    "test_store_server_live.py": 1,
    "test_store_serving.py": 9,
    "test_store_report.py": 19,
    "test_store_session.py": 5,
    "test_store_status.py": 33,
    "test_store_status_cause.py": 6,
    "test_store_probe.py": 8,
    "test_store_token.py": 21,
    "test_store_slow.py": 16,
    "test_store_starve.py": 7,
    "test_store_soak.py": 20,
    "test_store_win_agent.py": 8,
    "test_store_windows_host.py": 6,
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


class StoreBootstrapTest(unittest.TestCase):
    """Importing store.py puts the private src/ folder on sys.path."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(store.SRC_DIR), sys.path)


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
