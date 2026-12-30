"""Aggregator for the relay's grouped suites in `tests/`, plus the entry point's own test.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about. Every stem carries the `rl_` prefix because mypy, run over every folder's
tests in one batch, reports two same-named modules as a `Duplicate module named` error.
`load_tests` runs them all under this module, so one run of this file runs every suite.
The guard below fails when a suite file yields fewer tests than its floor, so a suite
that stops loading cannot pass unseen.

Entry point assumptions: run bare, or under a test runner started from this folder.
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

import relay  # noqa: E402 - the subject

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_rl_config.py": 54,
    "test_rl_credits.py": 21,
    "test_rl_feed.py": 42,
    "test_rl_fixtures.py": 18,
    "test_rl_libs.py": 11,
    "test_rl_lrc.py": 43,
    "test_rl_record.py": 17,
    "test_rl_types.py": 15,
    "test_rl_roots.py": 15,
    "test_rl_tags.py": 35,
    "test_rl_tags_cap.py": 11,
    "test_rl_tags_inflate.py": 9,
    "test_rl_capped.py": 25,
    "test_rl_art.py": 22,
    "test_rl_lyrics.py": 20,
    "test_rl_files.py": 23,
    "test_rl_tracks.py": 44,
    "test_rl_tracks_body.py": 6,
    "test_rl_fetch.py": 15,
    "test_rl_net.py": 31,
    "test_rl_events.py": 14,
    "test_rl_relay.py": 29,
    "test_rl_resources.py": 3,
    "test_rl_server.py": 39,
    "test_rl_server_reads.py": 34,
    "test_rl_server_limits.py": 30,
    "test_rl_reads.py": 3,
    "test_rl_agents.py": 38,
    "test_rl_app.py": 38,
    "test_rl_app_install.py": 20,
    "test_rl_app_live.py": 1,
    "test_rl_status.py": 33,
    "test_rl_serving.py": 18,
    "test_rl_relay_end.py": 19,
    "test_rl_recent.py": 34,
    "test_rl_recent_bounds.py": 16,
    "test_rl_cli.py": 33,
    "test_rl_cli_scrobbler.py": 3,
    "test_rl_patience.py": 12,
    "test_rl_slow.py": 14,
    "test_rl_soak.py": 2,
    "test_rl_offsets.py": 29,
    "test_rl_offset_route.py": 23,
    "test_rl_lrc_offset.py": 7,
    "test_rl_album.py": 15,
    "test_rl_facts.py": 22,
    "test_rl_health.py": 26,
    "test_rl_song.py": 13,
    "test_rl_notes.py": 12,
    "test_rl_ttml.py": 15,
    "test_rl_control.py": 10,
    "test_rl_lookup.py": 9,
    "test_rl_lookup_fixes.py": 5,
    "test_rl_client.py": 6,
    "test_rl_cli_control.py": 8,
    "test_rl_cover_fetch.py": 5,
    "test_rl_recent_tracks.py": 5,
    "test_rl_windows.py": 11,
    "test_rl_supplement.py": 11,
    "test_rl_win_agent.py": 12,
    "test_rl_clients.py": 6,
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
    """The entry point puts src/ on the path and names itself as told."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(relay.SRC_DIR), sys.path)

    def test_main_names_itself_by_prog(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            relay.main(["--help"], prog="invented")
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("usage: invented", out.getvalue())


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
