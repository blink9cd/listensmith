"""Tests for the installer's update order: task off, stop, replace, and put back on failure.

A tray's task also starts it on a timer, so the old copy must be switched off before it is
stopped, and a failed update must leave the task as it was found.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import schtasks_agent  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_layout  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported
from agent_scheduler import (  # noqa: E402 - follows bootstrap
    JobReading,
    JobState,
    SchedulerError,
)

JOB = "local.example.tray"
RUNNING = JobReading(JobState.INSTALLED, True, "")
IDLE = JobReading(JobState.INSTALLED, False, "")
OFF = JobReading(JobState.DISABLED, False, "")
#: Switched off, but Task Scheduler does not end a running copy.
OFF_RUNNING = JobReading(JobState.DISABLED, True, "")
UNKNOWN = JobReading(JobState.UNKNOWN, None, "query failed")
ABSENT = JobReading(JobState.ABSENT, False, "")
SWITCH_OFF = ("set_enabled", (JOB, False))
SWITCH_ON = ("set_enabled", (JOB, True))


class _FailingSwitch(fx.FakeScheduler):
    """A scheduler whose switch fails only in the directions named in *fails*."""

    fails: frozenset[bool] = frozenset()

    def set_enabled(self, name: str, enabled: bool) -> None:
        super().set_enabled(name, enabled)
        if enabled in self.fails:
            raise SchedulerError(f"switch to {enabled} denied")


def _reads(before: JobReading) -> list[JobReading]:
    """*before*, then what a task that was on reads once it is switched off."""
    after = {RUNNING: OFF_RUNNING, IDLE: OFF}.get(before)
    return [before] if after is None else [before, after]


def _old_install(
    host: tk_install.TrayHost, layout: tk_layout.TrayLayout
) -> tk_layout.TrayPaths:
    """Put an old copy and a closed record on disk; return the tray's paths."""
    paths = layout.paths(host.local_app_data)
    paths.install_dir.mkdir(parents=True)
    paths.executable.write_bytes(b"old-binary")
    paths.closed_file.write_bytes(b"1")
    return paths


def _steps(events: list[tuple[str, object]]) -> list[str]:
    """The event kinds that change something, with each switch's direction."""
    names = {SWITCH_OFF: "switch off", SWITCH_ON: "switch on"}
    return [
        names[event] if event in (SWITCH_OFF, SWITCH_ON) else event[0]
        for event in events
        if event[0] not in ("read", "publish")
    ]


class UpdateOrderTest(unittest.TestCase):
    """A successful install switches the old task off first, and only if it was on."""

    def test_the_old_task_is_switched_off_before_it_is_stopped(self) -> None:
        replaced = ["write_shortcut", "install", "start"]
        for name, reads, expected in (
            ("running", _reads(RUNNING), ["switch off", "stop", *replaced]),
            ("idle", _reads(IDLE), ["switch off", *replaced]),
            # The timer started the tray after the first read.
            ("started", [IDLE, OFF_RUNNING], ["switch off", "stop", *replaced]),
            # The tray ended on its own after the first read.
            ("ended", [RUNNING, OFF], ["switch off", *replaced]),
            ("off", [OFF], replaced),
            ("off but running", [OFF_RUNNING], ["stop", *replaced]),
            ("absent", [ABSENT], replaced),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                sched = fx.FakeScheduler(readings=reads, default_reading=RUNNING)
                host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)
                code = tk_install.install_tray(
                    host, fx.sample_layout(), fx.sample_settings()
                )
                self.assertEqual(code, 0, err.getvalue())
                self.assertEqual(_steps(events), expected)

    def test_a_start_failure_after_registering_does_not_switch_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                readings=[IDLE], fail_start=SchedulerError("run failed")
            )
            host, _, events, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_install.install_tray(
                host, fx.sample_layout(), fx.sample_settings()
            )
            self.assertEqual(code, 1)
            self.assertNotIn(SWITCH_ON, events)


class FailedUpdateTest(unittest.TestCase):
    """A failed update leaves the old copy in place and its task as it was."""

    def _install(
        self,
        tmp: str,
        before: JobReading,
        *,
        stop_error: Exception | None = None,
        shortcut_error: Exception | None = None,
        install_error: Exception | None = None,
        fails: frozenset[bool] = frozenset(),
        after: JobReading | None = None,
    ) -> tuple[int, list[tuple[str, object]], str]:
        """Install over an old copy with the named step failing; check the old copy stays.

        *after* replaces the read taken once the old task is switched off.
        """
        reads = _reads(before) if after is None else [before, after]
        sched = _FailingSwitch(readings=reads, fail_install=install_error)
        sched.fails = fails
        host, _, events, _, err = fx.make_host(
            Path(tmp),
            scheduler=sched,
            stop_error=stop_error,
            shortcut_error=shortcut_error,
        )
        paths = _old_install(host, fx.sample_layout())
        code = tk_install.install_tray(host, fx.sample_layout(), fx.sample_settings())
        self.assertEqual(paths.executable.read_bytes(), b"old-binary")
        self.assertEqual(
            sorted(entry.name for entry in paths.install_dir.parent.glob(".*")), []
        )
        return code, events, err.getvalue()

    def test_every_failed_step_puts_the_task_back_as_it_was(self) -> None:
        def _swap(tmp: str, before: JobReading) -> tuple[int, list[object], str]:
            with mock.patch.object(tk_install, "swap_in", side_effect=OSError("boom")):
                code, events, err = self._install(tmp, before)
            return code, list(events), err

        def _step(**failure: Exception) -> Callable[..., tuple[int, list[object], str]]:
            def _run(tmp: str, before: JobReading) -> tuple[int, list[object], str]:
                code, events, err = self._install(
                    tmp,
                    before,
                    stop_error=failure.get("stop"),
                    shortcut_error=failure.get("shortcut"),
                    install_error=failure.get("install"),
                )
                return code, list(events), err

            return _run

        steps = {
            "swap": _swap,
            "stop": _step(stop=schtasks_agent.SchtasksError("boom")),
            "shortcut": _step(shortcut=tk_shortcut.ShortcutError("boom")),
            "registration": _step(install=SchedulerError("boom")),
            # The backend writes the task's XML first, which can fail on its own.
            "registration file": _step(install=OSError("boom")),
        }
        for name, run in steps.items():
            # An idle task that is off has nothing to stop, so that step cannot fail.
            others = (OFF_RUNNING,) if name == "stop" else (OFF_RUNNING, OFF)
            for before in (RUNNING, *others):
                with (
                    self.subTest(name, before=before),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    code, events, err = run(tmp, before)
                    self.assertEqual(code, 2)
                    self.assertIn("boom", err)
                    self.assertEqual(("stop", JOB) in events, before is not OFF)
                    if before is RUNNING:
                        self.assertEqual(events[-1], SWITCH_ON)
                    else:
                        self.assertNotIn(SWITCH_ON, events)

    def test_an_unknown_read_after_switching_off_fails_and_switches_back_on(
        self,
    ) -> None:
        for before in (IDLE, RUNNING):
            with self.subTest(before=before), tempfile.TemporaryDirectory() as tmp:
                code, events, err = self._install(tmp, before, after=UNKNOWN)
                self.assertEqual(code, 2)
                self.assertEqual(_steps(events), ["switch off", "switch on"])
                self.assertIn("cannot read current", err)
                self.assertIn("query failed", err)

    def test_a_failed_switch_back_on_warns_and_keeps_the_first_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, events, err = self._install(
                tmp,
                RUNNING,
                install_error=SchedulerError("register failed"),
                fails=frozenset({True}),
            )
            self.assertEqual(code, 2)
            self.assertEqual(events[-1], SWITCH_ON)
            self.assertIn("ERROR: register failed", err)
            self.assertRegex(err, r"WARNING: .*switch to True denied")

    def test_a_failed_switch_off_stops_nothing_and_tries_to_undo_itself(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, events, err = self._install(
                tmp, RUNNING, fails=frozenset({False, True})
            )
            self.assertEqual(code, 2)
            self.assertEqual(_steps(events), ["switch off", "switch on"])
            self.assertRegex(err, r"ERROR: .*switch to False denied")
            self.assertRegex(err, r"WARNING: .*switch to True denied")


class ClosedRecordTest(unittest.TestCase):
    """Installing deletes the record that keeps a closed tray closed."""

    def test_the_record_sits_beside_the_settings(self) -> None:
        paths = fx.sample_layout().paths(Path("base"))
        self.assertEqual(
            paths.closed_file, paths.settings_file.parent / "closed-until-sign-in.txt"
        )

    def test_the_record_is_gone_before_the_new_task_is_registered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Registering switches the timer on, so a record left then could still win.
            seen: list[bool] = []

            class _Watching(fx.FakeScheduler):
                def install(self, spec: object) -> None:
                    seen.append(paths.closed_file.exists())

            sched = _Watching(readings=[IDLE], default_reading=RUNNING)
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = _old_install(host, fx.sample_layout())
            code = tk_install.install_tray(
                host, fx.sample_layout(), fx.sample_settings()
            )
            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(seen, [False])

    def test_a_linked_record_is_removed_and_its_target_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(readings=[ABSENT], default_reading=RUNNING)
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = fx.sample_layout().paths(host.local_app_data)
            paths.data_dir.mkdir(parents=True)
            target = Path(tmp) / "keep.txt"
            target.write_bytes(b"keep")
            os.symlink(target, paths.closed_file)
            code = tk_install.install_tray(
                host, fx.sample_layout(), fx.sample_settings()
            )
            self.assertEqual(code, 0, err.getvalue())
            self.assertFalse(paths.closed_file.is_symlink())
            self.assertEqual(target.read_bytes(), b"keep")

    def test_a_record_that_cannot_be_deleted_rolls_the_update_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(readings=[IDLE])
            host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = _old_install(host, fx.sample_layout())
            # A folder at that path is refused by unlink on every platform.
            paths.closed_file.unlink()
            paths.closed_file.mkdir()
            code = tk_install.install_tray(
                host, fx.sample_layout(), fx.sample_settings()
            )
            self.assertEqual(code, 2)
            self.assertIn(paths.closed_file.name, err.getvalue())
            self.assertEqual(paths.executable.read_bytes(), b"old-binary")
            self.assertNotIn("install", _steps(events))
            self.assertEqual(events[-1], SWITCH_ON)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
