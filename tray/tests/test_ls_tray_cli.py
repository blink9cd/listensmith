"""Tests for ListenSmith's Windows tray CLI (`tray.py`) and config builders.

Uses `tray_kit`'s scripted `TrayHost` and `FakeScheduler` fakes against temporary
directories so no test touches Task Scheduler, dotnet, or %LOCALAPPDATA%.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TRAY_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _TRAY_DIR.parent
_TRAY_KIT_TESTS = _REPO_ROOT / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import tray  # noqa: E402 - module under test (bootstraps src/ and shared libs)
import agent_scheduler  # noqa: E402 - on sys.path via tray
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_config  # noqa: E402 - module under test
import schtasks_agent  # noqa: E402 - on sys.path via tray
import tray_kit  # noqa: E402 - on sys.path via tray


def _reading(
    state: agent_scheduler.JobState,
    running: bool | None = None,
    detail: str = "",
) -> agent_scheduler.JobReading:
    """Short constructor for `JobReading` fixtures."""
    return agent_scheduler.JobReading(state, running, detail)


def _ok_status_runner(
    cmd: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Fake status runner returning healthy JSON for store, relay, and windows."""
    del timeout
    role = cmd[2] if len(cmd) > 2 else ""
    if role == "windows":
        payload: dict[str, object] = {
            "status_file_present": True,
            "running": True,
            "task_state": "running",
            "refused_count": 0,
            "last_error": None,
            "unknown_players": [],
        }
    else:
        payload = {
            "format": 1,
            "tool": role,
            "exit_code": 0,
            "verdict": "healthy",
            "rows": [["task", "running"]],
            "reasons": [],
        }
    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")


def _installed_host(
    tmp_path: Path,
    *,
    reading: agent_scheduler.JobReading,
    write_files: bool = True,
) -> tuple[tray_kit.TrayHost, _tk_fixtures.FakeScheduler, io.StringIO, io.StringIO]:
    """Build a fake TrayHost with an optional installed executable and valid settings."""
    sched = _tk_fixtures.FakeScheduler(default_reading=reading)
    host, sched, _log, out, err = _tk_fixtures.make_host(tmp_path, scheduler=sched)
    if write_files:
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        paths = layout.paths(host.local_app_data)
        paths.install_dir.mkdir(parents=True, exist_ok=True)
        paths.executable.write_bytes(b"fake-exe")
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        settings = ls_tray_config.build_settings(
            layout,
            paths.data_dir,
            relay_url="http://127.0.0.1:47832",
            interpreter=str(tmp_path / "pythonw.exe"),
        )
        atomic_write.replace_text(
            paths.settings_file, json.dumps(settings, indent=2) + "\n"
        )
    return host, sched, out, err


class TestTrayConfigAndCli(unittest.TestCase):
    """Behavior tests for ListenSmith's Windows tray CLI and settings builders."""

    def setUp(self) -> None:
        """Create an isolated temp directory for each test."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_build_settings_and_page_app_match_contract(self) -> None:
        """build_settings and build_page_app_settings satisfy tray_kit contracts."""
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        data_dir = self.tmp / "tray-data"
        interpreter = str(self.tmp / "venv" / "Scripts" / "pythonw.exe")
        settings = ls_tray_config.build_settings(
            layout,
            data_dir,
            relay_url="http://127.0.0.1:47832",
            interpreter=interpreter,
        )
        tray_kit.validate_settings(settings, expected_job=layout.job_name)
        self.assertEqual(settings["left_click_action"], "Open ListenSmith\u2026")
        actions = settings["actions"]
        assert isinstance(actions, list)
        self.assertEqual(len(actions), 3)
        self.assertEqual(actions[0]["kind"], "page_app")
        self.assertEqual(actions[1]["kind"], "open_url")
        self.assertEqual(actions[1]["url"], "http://127.0.0.1:47832")
        self.assertEqual(actions[2]["kind"], "command")
        self.assertEqual(actions[2]["args"], ["--mode", "check"])

        page_app = ls_tray_config.build_page_app_settings(interpreter=interpreter)
        self.assertEqual(page_app["name"], "listensmith")
        self.assertEqual(page_app["open_file_extensions"], [".html"])
        page_actions = page_app["actions"]
        assert isinstance(page_actions, dict)
        expected_actions = {
            "now-playing",
            "lyrics-offset",
            "lyrics-never-search",
            "get-state",
            "allow-player",
            "ignore-player",
            "remove-player",
            "save-device",
            "service-action",
            "store-export",
            "store-import",
            "run-recap",
            "store-recent",
            "store-amend",
            "store-ignore",
            "store-undo",
            "store-validate",
            "ln-review",
            "ln-override",
            "ln-bulk",
            "ln-watch-once",
            "ln-fetch",
            "ln-list",
            "ln-show",
        }
        self.assertEqual(set(page_actions), expected_actions)
        for name, entry in page_actions.items():
            assert isinstance(entry, dict)
            cmd = entry["command"]
            assert isinstance(cmd, list)
            self.assertIn("{python}", cmd)
            self.assertIn("{request}", cmd)
            self.assertIn(name, cmd)

    def test_read_relay_port_from_config_and_fallback(self) -> None:
        """read_relay_port reads valid relay.toml port and falls back on missing or bad."""
        home = self.tmp / "home"
        self.assertEqual(ls_tray_config.read_relay_port(home), 47832)

        cfg = home / ".config" / "listensmith" / "relay.toml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(cfg, "port = 48100\n")
        self.assertEqual(ls_tray_config.read_relay_port(home), 48100)

        atomic_write.replace_text(cfg, "port = true\n")
        self.assertEqual(ls_tray_config.read_relay_port(home), 47832)

        atomic_write.replace_text(cfg, "not = [valid toml\n")
        self.assertEqual(ls_tray_config.read_relay_port(home), 47832)

    def test_install_registers_tray_and_check_task_and_writes_tray_json(self) -> None:
        """--mode install installs tray, page-app.json, 5-min check task, and tray.json."""
        sched = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host, sched, _log, out, err = _tk_fixtures.make_host(self.tmp, scheduler=sched)
        fake_home = self.tmp / "home"

        code = tray.main(
            ["--mode", "install"],
            host=host,
            home=fake_home,
            run=_ok_status_runner,
        )

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ListenSmith: installed and running", out.getvalue())
        installed_names = [job.name for job in sched.installed_specs]
        self.assertIn("local.listensmith.tray", installed_names)
        self.assertIn("local.listensmith.tray-check", installed_names)

        check_spec = next(
            s for s in sched.installed_specs if s.name == "local.listensmith.tray-check"
        )
        self.assertEqual(
            check_spec.schedule,
            agent_scheduler.os_schedule_gen.IntervalSchedule(minutes=5),
        )
        self.assertTrue(check_spec.at_login)
        self.assertFalse(check_spec.keep_running)

        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        data_dir = layout.paths(host.local_app_data).data_dir
        self.assertTrue((data_dir / "page-app.json").is_file())
        self.assertTrue((data_dir / "tray.json").is_file())

    def test_install_error_paths_and_pythonw_fallback(self) -> None:
        """Install propagates tray_kit exit 2, pythonw fallback, and check-task failure."""
        sched_fail = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.UNKNOWN, None, "err")
        )
        host_fail, _s, _l, _o, _e = _tk_fixtures.make_host(
            self.tmp / "f1", scheduler=sched_fail
        )
        self.assertEqual(
            tray.main(
                ["--mode", "install"],
                host=host_fail,
                home=self.tmp,
                run=_ok_status_runner,
            ),
            2,
        )
        fail_data = (
            tray_kit.load_layout(tray.LAYOUT_FILE)
            .paths(host_fail.local_app_data)
            .data_dir
        )
        self.assertFalse((fail_data / ls_tray_config.PAGE_APP_NAME).exists())

        sched_ok = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host_fb, _s2, _l2, _o2, err_fb = _tk_fixtures.make_host(
            self.tmp / "f2", scheduler=sched_ok
        )
        with mock.patch.object(
            schtasks_agent, "pythonw_beside", side_effect=ValueError("no pythonw")
        ):
            self.assertEqual(
                tray.main(
                    ["--mode", "install"],
                    host=host_fb,
                    home=self.tmp,
                    run=_ok_status_runner,
                ),
                0,
            )
        self.assertEqual(err_fb.getvalue(), "")

        sched_chk = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host_chk, _s3, _l3, _o3, err_chk = _tk_fixtures.make_host(
            self.tmp / "f3", scheduler=sched_chk
        )
        with mock.patch.object(
            sched_chk,
            "set_enabled",
            side_effect=agent_scheduler.SchedulerError("denied"),
        ):
            self.assertEqual(
                tray.main(
                    ["--mode", "install"],
                    host=host_chk,
                    home=self.tmp,
                    run=_ok_status_runner,
                ),
                2,
            )
        self.assertIn("could not register", err_chk.getvalue())

    def test_uninstall_removes_check_task_and_handles_scheduler_error(self) -> None:
        """--mode uninstall removes check task and tray, or exits 2 on scheduler error."""
        sched = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        host, sched, _log, out, err = _tk_fixtures.make_host(
            self.tmp / "u1", scheduler=sched
        )
        self.assertEqual(tray.main(["--mode", "uninstall"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ListenSmith: uninstalled", out.getvalue())
        self.assertIn(("uninstall", "local.listensmith.tray-check"), sched.events)
        self.assertIn(("uninstall", "local.listensmith.tray"), sched.events)

        sched_err = _tk_fixtures.FakeScheduler()
        host_err, _s2, _l2, _o2, err2 = _tk_fixtures.make_host(
            self.tmp / "u2", scheduler=sched_err
        )
        with mock.patch.object(
            sched_err, "uninstall", side_effect=agent_scheduler.SchedulerError("locked")
        ):
            self.assertEqual(tray.main(["--mode", "uninstall"], host=host_err), 2)
        self.assertIn("could not uninstall", err2.getvalue())

    def test_status_check_task_states_in_text_and_json(self) -> None:
        """--mode status reports installed, running, disabled, absent, and unknown check task."""
        cases = [
            (_reading(agent_scheduler.JobState.INSTALLED, True), "running"),
            (_reading(agent_scheduler.JobState.INSTALLED, False), "installed (5m)"),
            (_reading(agent_scheduler.JobState.DISABLED, False), "disabled"),
            (_reading(agent_scheduler.JobState.ABSENT), "not installed"),
            (
                _reading(agent_scheduler.JobState.UNKNOWN, None, "denied"),
                "unknown (denied)",
            ),
        ]
        for idx, (reading, expected_state) in enumerate(cases):
            host, _s, out, _err = _installed_host(
                self.tmp / f"st{idx}", reading=reading
            )
            tray.main(["--mode", "status", "--json"], host=host)
            payload = json.loads(out.getvalue())
            rows = dict(payload["rows"])
            self.assertEqual(rows["check task"], expected_state)

        host_txt, _st, out_txt, err_txt = _installed_host(
            self.tmp / "txt", reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        self.assertEqual(tray.main(["--mode", "status"], host=host_txt), 0)
        self.assertEqual(err_txt.getvalue(), "")
        self.assertIn("check task", out_txt.getvalue())

    def test_enable_and_disable_lockstep_and_errors(self) -> None:
        """enable/disable toggle check task in lockstep, skip absent, and surface errors."""
        sched_on = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.DISABLED, False),
                _reading(agent_scheduler.JobState.INSTALLED, False),
                _reading(agent_scheduler.JobState.DISABLED, False),
            ]
        )
        host_on, sched_on, _l1, _o1, err_on = _tk_fixtures.make_host(
            self.tmp / "on", scheduler=sched_on
        )
        self.assertEqual(tray.main(["--mode", "enable"], host=host_on), 0)
        self.assertEqual(err_on.getvalue(), "")
        self.assertIn(
            ("set_enabled", ("local.listensmith.tray-check", True)), sched_on.events
        )

        sched_off = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        host_off, sched_off, _l2, _o2, err_off = _tk_fixtures.make_host(
            self.tmp / "off", scheduler=sched_off
        )
        self.assertEqual(tray.main(["--mode", "disable"], host=host_off), 0)
        self.assertEqual(err_off.getvalue(), "")
        self.assertIn(
            ("set_enabled", ("local.listensmith.tray-check", False)), sched_off.events
        )

        # Tray absent -> switch_login returns 2 immediately.
        host_abs, _sa, _la, _oa, _ea = _tk_fixtures.make_host(self.tmp / "abs")
        self.assertEqual(tray.main(["--mode", "enable"], host=host_abs), 2)

        # Check task absent -> succeeds without touching check task.
        sched_no_chk = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.INSTALLED, True),
                _reading(agent_scheduler.JobState.ABSENT),
            ]
        )
        host_nc, sched_nc, _lnc, _onc, _enc = _tk_fixtures.make_host(
            self.tmp / "nc", scheduler=sched_no_chk
        )
        self.assertEqual(tray.main(["--mode", "disable"], host=host_nc), 0)
        self.assertNotIn(
            ("set_enabled", ("local.listensmith.tray-check", False)), sched_nc.events
        )

        # Check task set_enabled raises -> exits 2.
        sched_err = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        orig_set_enabled = sched_err.set_enabled

        def _fail_on_check(name: str, enabled: bool) -> None:
            if name == ls_tray_config.CHECK_JOB_NAME:
                raise agent_scheduler.SchedulerError("boom")
            orig_set_enabled(name, enabled)

        host_se, _sse, _lse, _ose, err_se = _tk_fixtures.make_host(
            self.tmp / "se", scheduler=sched_err
        )
        with mock.patch.object(sched_err, "set_enabled", side_effect=_fail_on_check):
            self.assertEqual(tray.main(["--mode", "disable"], host=host_se), 2)
        self.assertIn("could not update", err_se.getvalue())

    def test_check_action_host_factory_and_bootstrap_edge_cases(self) -> None:
        """--mode check, --mode action, host_factory, pairing refusals, and bootstrap."""
        host, _s, _l, out, err = _tk_fixtures.make_host(self.tmp / "chk")
        self.assertEqual(
            tray.main(
                ["--mode", "check", "--no-notify"],
                host_factory=lambda: host,
                run=_ok_status_runner,
            ),
            0,
        )
        self.assertEqual(err.getvalue(), "")

        req_file = self.tmp / "req.json"
        atomic_write.replace_text(req_file, json.dumps({}))
        self.assertEqual(
            tray.main(
                [
                    "--mode",
                    "action",
                    "--action",
                    "get-state",
                    "--request",
                    str(req_file),
                ],
                host=host,
                home=self.tmp,
                run=_ok_status_runner,
            ),
            0,
        )
        self.assertEqual(json.loads(out.getvalue())["schema"], 1)

        # Option pairing refusals.
        bad_args = [
            (["--mode", "install", "--json"], "--json is for --mode status only"),
            (
                ["--mode", "status", "--no-notify"],
                "--no-notify is for --mode check only",
            ),
            (
                ["--mode", "status", "--request", "x"],
                "--request is for --mode action only",
            ),
            (
                ["--mode", "status", "--action", "x"],
                "--action is for --mode action only",
            ),
            (["--mode", "action"], "--mode action requires --request"),
        ]
        for argv, expected in bad_args:
            h, _s, _l, _o, e = _tk_fixtures.make_host(
                self.tmp / expected[:8].replace(" ", "_")
            )
            self.assertEqual(tray.main(argv, host=h), 2)
            self.assertIn(expected, e.getvalue())

        # Missing layout file with host=None prints to sys.stderr.
        captured_err = io.StringIO()
        with contextlib.redirect_stderr(captured_err):
            code = tray.main(
                ["--mode", "status"], host=None, layout_file=self.tmp / "nope.json"
            )
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", captured_err.getvalue())

        # --help contract.
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), self.assertRaises(SystemExit) as ctx:
            tray.main(["--help"], prog="python listensmith.py tray")
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("usage: python listensmith.py tray", captured.getvalue())
        self.assertIn("Prerequisites:", captured.getvalue())
        self.assertNotIn("(default: None)", captured.getvalue())

        # Bootstrap helpers.
        fake_file = self.tmp / "a" / "b" / "tray.py"
        with self.assertRaisesRegex(ImportError, "nonexistent_lib"):
            tray._find_library("nonexistent_lib", fake_file)
        before = list(sys.path)
        tray._put_first(_TRAY_DIR)
        self.assertEqual(sys.path, before)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
