"""Tests for tk_switch: switch_login on/off, absent refusal, and scheduler errors."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_switch  # noqa: E402 - on sys.path once _tk_fixtures is imported


class SwitchLoginTest(unittest.TestCase):
    """switch_login enables or disables the tray's login task."""

    def test_switch_off_disables_without_starting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, events, out, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_switch.switch_login(host, fx.sample_layout(), on=False)
            self.assertEqual(code, 0)
            self.assertEqual(
                events,
                [
                    ("read", "local.example.tray"),
                    ("set_enabled", ("local.example.tray", False)),
                ],
            )
            self.assertEqual(out.getvalue().strip(), "Example Tool: switched off")
            self.assertEqual(err.getvalue(), "")

    def test_switch_on_enables_and_starts_when_not_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                readings=[
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.DISABLED, False, ""
                    ),
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.INSTALLED, False, ""
                    ),
                ]
            )
            host, _, events, out, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_switch.switch_login(host, fx.sample_layout(), on=True)
            self.assertEqual(code, 0)
            self.assertEqual(
                events,
                [
                    ("read", "local.example.tray"),
                    ("set_enabled", ("local.example.tray", True)),
                    ("read", "local.example.tray"),
                    ("start", "local.example.tray"),
                ],
            )
            self.assertEqual(out.getvalue().strip(), "Example Tool: switched on")
            self.assertEqual(err.getvalue(), "")

    def test_switch_on_skips_start_when_already_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, events, out, _ = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_switch.switch_login(host, fx.sample_layout(), on=True)
            self.assertEqual(code, 0)
            self.assertEqual(
                [kind for kind, _ in events], ["read", "set_enabled", "read"]
            )
            self.assertEqual(out.getvalue().strip(), "Example Tool: switched on")

    def test_switch_on_skips_start_when_a_disabled_task_still_runs(self) -> None:
        # Task Scheduler does not end a running copy when its task is switched off.
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                readings=[
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.DISABLED, True, ""
                    ),
                    agent_scheduler.JobReading(
                        agent_scheduler.JobState.INSTALLED, True, ""
                    ),
                ]
            )
            host, _, events, out, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_switch.switch_login(host, fx.sample_layout(), on=True)
            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                events,
                [
                    ("read", "local.example.tray"),
                    ("set_enabled", ("local.example.tray", True)),
                    ("read", "local.example.tray"),
                ],
            )
            self.assertEqual(out.getvalue().strip(), "Example Tool: switched on")

    def test_switch_refuses_absent_and_unknown_task(self) -> None:
        for state, why in (
            (agent_scheduler.JobState.ABSENT, ""),
            (agent_scheduler.JobState.UNKNOWN, "query failed"),
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                sched = fx.FakeScheduler(
                    default_reading=agent_scheduler.JobReading(state, None, why)
                )
                host, _, events, out, err = fx.make_host(Path(tmp), scheduler=sched)
                code = tk_switch.switch_login(host, fx.sample_layout(), on=True)
                self.assertEqual(code, 2)
                self.assertEqual(events, [("read", "local.example.tray")])
                self.assertIn("could not switch on", out.getvalue())
                self.assertIn("ERROR:", err.getvalue())

    def test_switch_reports_scheduler_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                ),
                fail_set_enabled=agent_scheduler.SchedulerError("denied"),
            )
            host, _, _, out, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_switch.switch_login(host, fx.sample_layout(), on=False)
            self.assertEqual(code, 2)
            self.assertIn("could not switch off: denied", out.getvalue())
            self.assertIn("ERROR: denied", err.getvalue())


class ClosedRecordTest(unittest.TestCase):
    """Switching on clears the record that keeps a closed tray closed."""

    def _switch(self, tmp: str, *, on: bool) -> tuple[int, bool, list[bool], str]:
        """Switch with a record present; return code, record left, seen, and stderr."""
        seen: list[bool] = []

        class _Watching(fx.FakeScheduler):
            def set_enabled(self, name: str, enabled: bool) -> None:
                seen.append(closed.exists())

        sched = _Watching(
            default_reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, True, ""
            )
        )
        host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
        closed = fx.sample_layout().paths(host.local_app_data).closed_file
        closed.parent.mkdir(parents=True, exist_ok=True)
        if not closed.exists():
            closed.write_bytes(b"1")
        code = tk_switch.switch_login(host, fx.sample_layout(), on=on)
        return code, closed.exists(), seen, err.getvalue()

    def test_switch_on_deletes_the_record_before_enabling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._switch(tmp, on=True), (0, False, [False], ""))

    def test_switch_off_leaves_the_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._switch(tmp, on=False), (0, True, [True], ""))

    def test_a_record_that_cannot_be_deleted_leaves_the_task_alone(self) -> None:
        layout = fx.sample_layout()
        with tempfile.TemporaryDirectory() as tmp:
            # A folder at that path is refused by unlink on every platform.
            layout.paths(Path(tmp) / "LocalAppData").closed_file.mkdir(parents=True)
            code, left, seen, err = self._switch(tmp, on=True)
            self.assertEqual((code, left, seen), (2, True, []))
            self.assertIn("ERROR:", err)

        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside"
            outside.mkdir()
            data_dir = layout.paths(Path(tmp) / "LocalAppData").data_dir
            data_dir.parent.mkdir(parents=True)
            os.symlink(outside, data_dir)
            code, left, seen, err = self._switch(tmp, on=True)
            self.assertEqual((code, left, seen), (2, True, []))
            self.assertIn("symbolic link", err)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
