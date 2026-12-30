"""Aggregator for the Monitor's grouped suites in `tests/`, plus the entry point's own tests.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about, with the `mon_` prefix so no stem collides with another folder's in the
project gate's one mypy batch. `load_tests` runs them all under this module, so
`python_gate` measures them with coverage scoped to `monitor.py` plus `src/`. The guard
below fails when a suite file yields fewer tests than its floor, so a suite that stops
loading cannot pass unseen.

The entry point's tests run `main` against `_mon_fixtures`' fake host: nothing here
reaches the real launchd, the real ~/Library, swift, codesign, or a signing identity.

Entry point assumptions: run bare, or under `python_gate`, which runs it from this folder.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import monitor  # noqa: E402 - the subject
import _mon_fixtures as fx  # noqa: E402 - the fake host, after the subject
import atomic_write  # noqa: E402 - on sys.path once monitor is imported

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_mon_ack.py": 24,
    "test_mon_agent.py": 15,
    "test_mon_agent_env.py": 2,
    "test_mon_apple_music.py": 11,
    "test_mon_bundle.py": 12,
    "test_mon_doctor.py": 20,
    "test_mon_icon_install.py": 2,
    "test_mon_layout.py": 20,
    "test_mon_libs.py": 8,
    "test_mon_podcasts.py": 18,
    "test_mon_scrobbler.py": 5,
    "test_mon_slow.py": 8,
    "test_mon_spotify.py": 16,
    "test_mon_status.py": 28,
    "test_mon_swiftlint_copy.py": 4,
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


class MainCase(unittest.TestCase):
    """A fresh kit per test, and `main` run against its host."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def run_main(self, *argv: str) -> int:
        """Run `main` with `argv` against the kit's host."""
        return monitor.main(list(argv), prog="invented", host=self.kit.host)


class EntryPointTest(MainCase):
    """The entry point puts src/ on the path and names its parser as asked."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(monitor.SRC_DIR), sys.path)

    def test_the_parser_is_named_by_its_caller(self) -> None:
        self.assertEqual(monitor.build_parser("invented").prog, "invented")

    def test_the_help_names_the_prerequisites(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            with self.assertRaises(SystemExit):
                monitor.build_parser("invented").parse_args(["--help"])
        text = " ".join(shown.getvalue().split())
        self.assertIn("Prerequisites:", text)
        self.assertIn("linked worktree", text)

    def test_the_help_names_the_signing_setting_the_layout_reads(self) -> None:
        layout = monitor.mon_layout.load_layout(monitor.LAYOUT_FILE)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            with self.assertRaises(SystemExit):
                monitor.build_parser("invented").parse_args(["--help"])
        text = " ".join(shown.getvalue().split())
        self.assertIn(f"~/{layout.signing_config}", text)

    def test_the_help_names_each_exit_code(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            with self.assertRaises(SystemExit):
                monitor.build_parser("invented").parse_args(["install", "--help"])
        text = " ".join(shown.getvalue().split())
        self.assertIn("Exit codes: 0 done or, for status, healthy; 1 ", text)
        self.assertIn("; 2 could not run or refused", text)

    def test_version_prints_the_layouts_version(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(self.run_main("version"), 0)
        self.assertEqual(shown.getvalue().strip(), self.kit.layout.version)


class BuildAndInstallTest(MainCase):
    """build, install, and uninstall through main, and their exits."""

    @unittest.skipIf(sys.platform == "win32", "monitor build needs POSIX make_private")
    def test_build_assembles_the_bundle(self) -> None:
        out = self.kit.home.parent / "out"
        out.mkdir()
        self.assertEqual(self.run_main("build", "--out", str(out)), 0)
        self.assertTrue((out / self.kit.layout.app_name).is_dir())

    @unittest.skipIf(sys.platform == "win32", "monitor build needs POSIX make_private")
    def test_a_failed_build_is_exit_1_and_one_error_line(self) -> None:
        self.kit.tools.build_rc = 1
        out = self.kit.home.parent / "out"
        self.assertEqual(self.run_main("build", "--out", str(out)), 1)
        self.assertTrue(self.kit.err.getvalue().startswith("ERROR: swift build failed"))

    @unittest.skipIf(
        sys.platform == "win32", "monitor install needs POSIX make_private"
    )
    def test_install_writes_settings_under_this_interpreter(self) -> None:
        self.kit.write_identity()
        with mock.patch.object(monitor, "INTERPRETER", str(self.kit.python)):
            self.assertEqual(self.run_main("install"), 0)
        settings = json.loads(self.kit.paths.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(settings["python"], str(self.kit.python))

    @unittest.skipIf(
        sys.platform == "win32", "monitor install needs POSIX make_private"
    )
    def test_install_writes_the_scrobbler_it_names(self) -> None:
        self.kit.write_identity()
        named = self.kit.home / "scrobbler.py"
        atomic_write.replace_text(named, "")
        with mock.patch.object(monitor, "INTERPRETER", str(self.kit.python)):
            self.assertEqual(self.run_main("install", "--scrobbler", str(named)), 0)
        settings = json.loads(self.kit.paths.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(settings["scrobbler"], str(named))

    def test_a_named_scrobbler_that_is_absent_is_exit_2(self) -> None:
        self.kit.write_identity()
        absent = self.kit.home / "absent.py"
        with mock.patch.object(monitor, "INTERPRETER", str(self.kit.python)):
            self.assertEqual(self.run_main("install", "--scrobbler", str(absent)), 2)
        self.assertEqual(self.kit.err.getvalue().count("\n"), 1)
        self.assertTrue(self.kit.err.getvalue().startswith("ERROR: --scrobbler"))

    def test_a_refused_install_is_exit_2_and_one_error_line(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        self.assertEqual(self.run_main("install"), 2)
        self.assertTrue(self.kit.err.getvalue().startswith("ERROR: "))
        self.assertIn("linked git worktree", self.kit.err.getvalue())

    def test_uninstall_is_exit_0(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.run_main("uninstall"), 0)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())

    def test_disable_switches_the_own_agent_off_and_keeps_it_loaded(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.run_main("disable"), 0)
        self.assertEqual(
            self.kit.out.getvalue().strip(), "listensmith monitor: switched off"
        )
        self.assertIn(self.kit.layout.launchd_label, self.kit.disabled)
        self.assertIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)

    def test_enable_switches_the_own_agent_on(self) -> None:
        self.kit.install_app()
        self.kit.disabled.add(self.kit.layout.launchd_label)
        self.assertEqual(self.run_main("enable"), 0)
        self.assertEqual(
            self.kit.out.getvalue().strip(), "listensmith monitor: switched on"
        )
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.disabled)

    def test_enable_or_disable_with_untrusted_layout_is_exit_2_on_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "layout.json"
            atomic_write.replace_text(broken, "{")
            with (
                mock.patch.object(monitor, "LAYOUT_FILE", broken),
                contextlib.redirect_stdout(io.StringIO()) as out,
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(self.run_main("disable"), 2)
        self.assertTrue(
            out.getvalue().startswith("listensmith monitor: could not switch off:")
        )
        self.assertTrue(err.getvalue().startswith("ERROR: "))

    def test_the_interpreter_is_this_processs_own(self) -> None:
        self.assertEqual(monitor.INTERPRETER, sys.executable)


class StatusTest(MainCase):
    """status in its three forms, and the pair argparse refuses."""

    def test_the_text_form_exits_by_the_report(self) -> None:
        self.assertEqual(self.run_main("status"), 2)
        self.assertIn("CANNOT JUDGE", self.kit.out.getvalue())

    def test_the_json_form_is_one_object_with_the_same_exit(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.run_main("status", "--json"), 0)
        document = json.loads(self.kit.out.getvalue())
        self.assertEqual(document["tool"], "monitor")
        self.assertEqual(document["verdict"], "healthy")

    def test_the_session_check_always_exits_0(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.run_main("status", "--session-check"), 0)
        self.assertIn("needs attention", self.kit.out.getvalue())

    def test_json_and_session_check_together_are_refused(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as stop:
                self.run_main("status", "--json", "--session-check")
        self.assertEqual(stop.exception.code, 2)

    def test_an_untrusted_layout_is_one_session_line(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "layout.json"
            atomic_write.replace_text(broken, "{")
            with mock.patch.object(monitor, "LAYOUT_FILE", broken):
                self.assertEqual(self.run_main("status", "--session-check"), 0)
        said = self.kit.out.getvalue()
        self.assertIn("session check failed", said)
        self.assertNotIn(folder, said)

    def test_an_untrusted_layout_before_any_host_is_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "layout.json"
            atomic_write.replace_text(broken, "[]")
            with (
                mock.patch.object(monitor, "LAYOUT_FILE", broken),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(monitor.main(["version"], prog="invented"), 2)
        self.assertTrue(err.getvalue().startswith("ERROR: "))


class DoctorConfigureAckMainTest(MainCase):
    """`doctor`, `configure`, `ack`, and `unack` wired through `main`."""

    def test_doctor_and_configure_round_trip_through_main(self) -> None:
        self.assertEqual(self.run_main("doctor", "--json"), 1)
        self.kit.out.seek(0)
        self.kit.out.truncate()
        self.assertEqual(
            self.run_main(
                "configure",
                "--python",
                str(self.kit.python),
                "--listensmith",
                str(self.kit.listensmith),
                "--relay-url",
                "http://127.0.0.1:47832/",
            ),
            0,
        )
        self.kit.out.seek(0)
        self.kit.out.truncate()
        self.assertEqual(self.run_main("doctor", "--json"), 0)
        self.assertTrue(json.loads(self.kit.out.getvalue())["ok"])

    def test_ack_list_and_unack_through_main(self) -> None:
        self.assertEqual(self.run_main("ack", "--list", "--json"), 0)
        self.assertEqual(json.loads(self.kit.out.getvalue()), {"format": 1, "acks": {}})
        self.kit.out.seek(0)
        self.kit.out.truncate()
        self.assertEqual(self.run_main("unack", "--all"), 0)
        self.assertIn("no acknowledged problems", self.kit.out.getvalue())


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
