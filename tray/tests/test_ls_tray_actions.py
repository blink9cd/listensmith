"""Tests for `ls_tray_actions`: state, player/device mutations, service, export/import, recap.

Covers `get-state`, `allow-player`, `ignore-player`, `remove-player`, `save-device`,
`service-action`, `store-export`, `store-import`, and `run-recap` plus request and CLI
error handling using in-memory fakes and temporary directories.
"""

from __future__ import annotations

import datetime
import io
import json
import stat
import subprocess
import sys
import tempfile
import types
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
import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_actions  # noqa: E402 - module under test
import wa_ops  # noqa: E402 - on sys.path via tray


def _status_runner(
    commands_seen: list[list[str]],
    *,
    unknown_players: list[dict[str, object]] | None = None,
    extra_handler: dict[tuple[str, str], tuple[int, str, str]] | None = None,
) -> ls_tray_actions.RunFn:
    """Fake subprocess runner recording every command and answering status/role calls."""

    def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        del timeout
        commands_seen.append(list(cmd))
        role = cmd[2] if len(cmd) > 2 else ""
        sub = cmd[3] if len(cmd) > 3 else ""
        if extra_handler and (role, sub) in extra_handler:
            code, out, err = extra_handler[(role, sub)]
            return subprocess.CompletedProcess(cmd, code, stdout=out, stderr=err)
        if role == "windows" and sub == "status":
            payload: dict[str, object] = {
                "status_file_present": True,
                "running": True,
                "task_state": "running",
                "refused_count": 0,
                "last_error": None,
                "unknown_players": unknown_players or [],
            }
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            )
        if sub == "status":
            payload = {
                "format": 1,
                "tool": role,
                "exit_code": 0,
                "verdict": "healthy",
                "rows": [["task", "running"]],
                "reasons": [],
            }
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(payload), stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    return _run


class TestLsTrayActions(unittest.TestCase):
    """Behavior tests for `ls_tray_actions` dispatcher and non-relay handlers."""

    def setUp(self) -> None:
        """Create isolated home and tray data directories."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data_dir = self.tmp / "tray-data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)
        self.now = datetime.datetime(2026, 12, 26, 18, 30, 0, tzinfo=datetime.UTC)

    def _write_req(self, payload: object) -> Path:
        """Write one JSON bridge request file and return its path."""
        req_file = self.tmp / "req.json"
        atomic_write.replace_text(req_file, json.dumps(payload))
        return req_file

    def test_player_and_device_mutations_update_config_and_refresh_tray(self) -> None:
        """allow, ignore, remove, and save-device write windows.json and refresh tray.json."""
        seen: list[list[str]] = []
        notified_path = self.data_dir / "notified-players.json"
        atomic_write.replace_text(
            notified_path, json.dumps({"format": 1, "notified": ["TIDAL.exe"]})
        )
        err = io.StringIO()

        out_allow = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"app_id": "TIDAL.exe", "name": "Tidal"}),
                explicit_action="allow-player",
                home=self.home,
                data_dir=self.data_dir,
                out=out_allow,
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        state = json.loads(out_allow.getvalue())
        self.assertEqual(
            state["players"]["allowed"], [{"app_id": "TIDAL.exe", "name": "Tidal"}]
        )
        self.assertEqual(
            json.loads(notified_path.read_text(encoding="utf-8"))["notified"], []
        )

        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"app_id": "TIDAL.exe"}),
                explicit_action="ignore-player",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"app_id": "TIDAL.exe"}),
                explicit_action="remove-player",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )

        out_dev = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"device": "Desk PC", "device_type": "desktop"}),
                explicit_action="save-device",
                home=self.home,
                data_dir=self.data_dir,
                out=out_dev,
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        self.assertEqual(
            json.loads(out_dev.getvalue())["device"],
            {"device": "Desk PC", "device_type": "desktop"},
        )
        out_clr = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"device": None, "device_type": None}),
                explicit_action="save-device",
                home=self.home,
                data_dir=self.data_dir,
                out=out_clr,
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        self.assertEqual(
            json.loads(out_clr.getvalue())["device"],
            {"device": None, "device_type": None},
        )

        cfg_path = wa_ops.default_config_path(self.home)
        atomic_write.replace_text(cfg_path, "{bad")
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"app_id": "TIDAL.exe"}),
                explicit_action="allow-player",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            2,
        )

    def test_service_action_stop_and_start_via_dispatcher(self) -> None:
        """service-action stop calls set_enabled(False) + end_task; start calls set_enabled(True) + start."""
        sched = _tk_fixtures.FakeScheduler()
        ended: list[str] = []
        seen: list[list[str]] = []
        err = io.StringIO()

        out_stop = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"service": "store", "operation": "stop"}),
                explicit_action="service-action",
                home=self.home,
                data_dir=self.data_dir,
                out=out_stop,
                err=err,
                run=_status_runner(seen),
                scheduler=sched,
                end_task_fn=ended.append,
            ),
            0,
        )
        self.assertIn(("set_enabled", ("local.listensmith.store", False)), sched.events)
        self.assertEqual(ended, ["local.listensmith.store"])
        self.assertIn("message", json.loads(out_stop.getvalue()))

        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"service": "store", "operation": "start"}),
                explicit_action="service-action",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
                scheduler=sched,
                end_task_fn=ended.append,
            ),
            0,
        )
        self.assertIn(("set_enabled", ("local.listensmith.store", True)), sched.events)
        self.assertIn(("start", "local.listensmith.store"), sched.events)

    def test_store_export_import_recap_and_request_errors(self) -> None:
        """Covers store-export collision, store-import, run-recap (week/all), and bad requests."""
        seen: list[list[str]] = []
        parent_dir = self.tmp / "exports"
        parent_dir.mkdir()
        err = io.StringIO()

        (parent_dir / "listensmith-export-20261226-183000Z").mkdir()
        out_exp = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"parent_dir": str(parent_dir), "since": "2026-12-01"}),
                explicit_action="store-export",
                home=self.home,
                data_dir=self.data_dir,
                out=out_exp,
                err=err,
                run=_status_runner(
                    seen, extra_handler={("store", "export"): (0, "exported 42\n", "")}
                ),
                now_fn=lambda: self.now,
            ),
            0,
        )
        self.assertTrue(
            json.loads(out_exp.getvalue())["output_dir"].endswith(
                "listensmith-export-20261226-183000Z-2"
            )
        )

        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"parent_dir": str(parent_dir)}),
                explicit_action="store-export",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"parent_dir": str(self.tmp / "missing")}),
                explicit_action="store-export",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            2,
        )

        out_imp = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"input_dir": str(parent_dir)}),
                explicit_action="store-import",
                home=self.home,
                data_dir=self.data_dir,
                out=out_imp,
                err=err,
                run=_status_runner(
                    seen, extra_handler={("store", "import"): (0, "imported 10\n", "")}
                ),
            ),
            0,
        )
        self.assertIn("imported 10", json.loads(out_imp.getvalue())["summary"])
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"input_dir": str(self.tmp / "nope")}),
                explicit_action="store-import",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            2,
        )

        out_recap = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"window": "week"}),
                explicit_action="run-recap",
                home=self.home,
                data_dir=self.data_dir,
                out=out_recap,
                err=err,
                run=_status_runner(seen),
                now_fn=lambda: self.now,
            ),
            0,
        )
        self.assertEqual(
            json.loads(out_recap.getvalue())["path"],
            str(self.data_dir / "recap-week.html"),
        )
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"window": "all"}),
                explicit_action="run-recap",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            0,
        )
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"window": "decade"}),
                explicit_action="run-recap",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_status_runner(seen),
            ),
            2,
        )

        def _timeout(cmd: list[str], t: float) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, t)

        def _oserr(cmd: list[str], t: float) -> subprocess.CompletedProcess[str]:
            del cmd, t
            raise OSError("gone")

        for bad_run in (
            _timeout,
            _oserr,
            lambda c, t: subprocess.CompletedProcess(c, 1, stdout="", stderr="empty"),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    self._write_req({"window": "all"}),
                    explicit_action="run-recap",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=bad_run,
                ),
                2,
            )

        self.assertEqual(
            ls_tray_actions.run_action(
                self.tmp / "does-not-exist.json",
                explicit_action="get-state",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
            ),
            2,
        )
        for bad_payload, action_name in (
            (["not-a-dict"], "get-state"),
            ({}, "unknown-action"),
            ({"app_id": ""}, "allow-player"),
            ({"app_id": "X", "name": 123}, "allow-player"),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    self._write_req(bad_payload),
                    explicit_action=action_name,
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                ),
                2,
            )

        out_fail_poll = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({}),
                explicit_action="get-state",
                home=self.home,
                data_dir=self.data_dir,
                out=out_fail_poll,
                err=err,
                run=_oserr,
            ),
            0,
        )
        self.assertEqual(
            json.loads(out_fail_poll.getvalue())["services"]["store"]["exit_code"], 2
        )

    def test_store_export_and_import_refuse_relative_and_reparse_paths(self) -> None:
        """store-export and store-import refuse relative paths and Windows reparse points."""
        seen: list[list[str]] = []
        target_dir = self.tmp / "junction-target"
        target_dir.mkdir()
        err = io.StringIO()

        for action, key in (
            ("store-export", "parent_dir"),
            ("store-import", "input_dir"),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    self._write_req({key: "relative/path"}),
                    explicit_action=action,
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=_status_runner(seen),
                ),
                2,
            )

            orig_lstat = Path.lstat

            def _fake_lstat(path: Path) -> object:
                if path == target_dir:
                    return types.SimpleNamespace(
                        st_mode=stat.S_IFDIR,
                        st_file_attributes=atomic_write.REPARSE_POINT,
                    )
                return orig_lstat(path)

            with mock.patch.object(
                Path, "lstat", autospec=True, side_effect=_fake_lstat
            ):
                self.assertEqual(
                    ls_tray_actions.run_action(
                        self._write_req({key: str(target_dir)}),
                        explicit_action=action,
                        home=self.home,
                        data_dir=self.data_dir,
                        out=io.StringIO(),
                        err=err,
                        run=_status_runner(seen),
                    ),
                    2,
                )
        self.assertIn("reparse point", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
