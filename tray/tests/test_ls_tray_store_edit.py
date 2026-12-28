"""Tests for `ls_tray_store_edit` and Stage 2 `get-state` share URL extraction.

Covers `store-recent`, `store-amend`, `store-ignore`, `store-undo`, `store-validate`,
and `live_page_share_url` in `get-state` with host-isolated fakes and temp files.
"""

from __future__ import annotations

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
if str(_TRAY_DIR) not in sys.path:
    sys.path.insert(0, str(_TRAY_DIR))

import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_actions  # noqa: E402 - module under test
import ls_tray_store_edit  # noqa: E402 - module under test


def _write_req(tmp: Path, payload: object) -> Path:
    """Write a JSON bridge request file inside *tmp* and return its path."""
    req_path = tmp / "req.json"
    atomic_write.replace_text(req_path, json.dumps(payload))
    return req_path


class TestLsTrayStoreEdit(unittest.TestCase):
    """Behavior tests for `ls_tray_store_edit` actions and `live_page_share_url`."""

    def setUp(self) -> None:
        """Create isolated temp home and tray data directories."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data_dir = self.tmp / "tray-data"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def test_store_recent_clamps_limit_and_combines_plays_and_corrections(self) -> None:
        """store-recent clamps limit to 1..500 and combines recent plays and corrections."""
        seen: list[list[str]] = []

        def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del timeout
            seen.append(list(cmd))
            if "--recent" in cmd:
                body = {"format": 1, "plays": [{"play_id": "p1", "track_name": "Song"}]}
            else:
                body = {"format": 1, "corrections": [{"id": "c1", "kind": "amend"}]}
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(body), stderr=""
            )

        for req_payload, expected_limit in (
            ({}, "--limit=50"),
            ({"limit": 0}, "--limit=1"),
            ({"limit": 999}, "--limit=500"),
            ({"limit": 25}, "--limit=25"),
        ):
            seen.clear()
            out = io.StringIO()
            err = io.StringIO()
            code = ls_tray_actions.run_action(
                _write_req(self.tmp, req_payload),
                explicit_action="store-recent",
                home=self.home,
                data_dir=self.data_dir,
                out=out,
                err=err,
                run=_run,
            )
            self.assertEqual(code, 0, err.getvalue())
            reply = json.loads(out.getvalue())
            self.assertEqual(reply["schema"], 1)
            self.assertEqual(len(reply["plays"]), 1)
            self.assertEqual(len(reply["corrections"]), 1)
            self.assertIn(expected_limit, seen[0])
            self.assertIn("--list", seen[1])

    def test_store_recent_rejects_bad_limit_and_malformed_cli_json(self) -> None:
        """store-recent rejects non-int/bool limits and malformed or non-list CLI output."""
        err = io.StringIO()
        for bad_limit in ("10", True):
            code = ls_tray_actions.run_action(
                _write_req(self.tmp, {"limit": bad_limit}),
                explicit_action="store-recent",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=lambda c, t: subprocess.CompletedProcess(
                    c, 0, stdout="{}", stderr=""
                ),
            )
            self.assertEqual(code, 2)

        bad_outputs = (
            ("not-json", "{}"),
            ("[]", "{}"),
            ('{"plays": "nope"}', '{"corrections": []}'),
            ('{"plays": []}', '{"corrections": "nope"}'),
        )
        for recent_out, list_out in bad_outputs:

            def _bad_run(
                cmd: list[str],
                timeout: float,
                r_out: str = recent_out,
                l_out: str = list_out,
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=r_out if "--recent" in cmd else l_out, stderr=""
                )

            code = ls_tray_actions.run_action(
                _write_req(self.tmp, {}),
                explicit_action="store-recent",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                run=_bad_run,
            )
            self.assertEqual(code, 2)

    def test_store_amend_ignore_and_undo_dispatch_and_validation(self) -> None:
        """store-amend, store-ignore, and store-undo forward exact CLI flags and reject bad args."""
        seen: list[list[str]] = []

        def _ok_run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del timeout
            seen.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        out_amend = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                _write_req(
                    self.tmp,
                    {
                        "client": "win-adapter",
                        "play_id": "abc-123",
                        "amend": {"track_name": "Fixed"},
                    },
                ),
                explicit_action="store-amend",
                home=self.home,
                data_dir=self.data_dir,
                out=out_amend,
                err=io.StringIO(),
                run=_ok_run,
            ),
            0,
        )
        self.assertEqual(json.loads(out_amend.getvalue())["message"], "Play amended.")
        self.assertIn("--client=win-adapter", seen[-1])
        self.assertIn("--play-id=abc-123", seen[-1])
        self.assertTrue(any(arg.startswith("--amend-json=") for arg in seen[-1]))

        out_ignore = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                _write_req(self.tmp, {"client": "win-adapter", "play_id": "abc-123"}),
                explicit_action="store-ignore",
                home=self.home,
                data_dir=self.data_dir,
                out=out_ignore,
                err=io.StringIO(),
                run=_ok_run,
            ),
            0,
        )
        self.assertEqual(json.loads(out_ignore.getvalue())["message"], "Play ignored.")
        self.assertIn("--ignore", seen[-1])

        out_undo = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                _write_req(self.tmp, {"correction_id": "corr-9"}),
                explicit_action="store-undo",
                home=self.home,
                data_dir=self.data_dir,
                out=out_undo,
                err=io.StringIO(),
                run=_ok_run,
            ),
            0,
        )
        self.assertEqual(
            json.loads(out_undo.getvalue())["message"], "Correction undone."
        )
        self.assertIn("--undo=corr-9", seen[-1])

        # Invalid arguments and CLI error paths (timeout, OSError, nonzero).
        err = io.StringIO()
        for action, bad_req in (
            ("store-amend", {"client": "", "play_id": "p", "amend": {"a": 1}}),
            ("store-amend", {"client": "c", "play_id": "p", "amend": {}}),
            ("store-amend", {"client": "c", "play_id": "p", "amend": "not-dict"}),
            ("store-undo", {"correction_id": ""}),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, bad_req),
                    explicit_action=action,
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=_ok_run,
                ),
                2,
            )

        def _timeout(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, timeout)

        def _oserr(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del cmd, timeout
            raise OSError("missing binary")

        for bad_run in (
            _timeout,
            _oserr,
            lambda c, t: subprocess.CompletedProcess(c, 1, stdout="", stderr="refused"),
            lambda c, t: subprocess.CompletedProcess(c, 2, stdout="", stderr=""),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, {"correction_id": "corr-1"}),
                    explicit_action="store-undo",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=bad_run,
                ),
                2,
            )

    def test_store_validate_handles_valid_invalid_and_refused_paths(self) -> None:
        """store-validate validates files via contract.py and refuses relative/reparse/bad output."""
        record_file = self.tmp / "listen.json"
        atomic_write.replace_text(record_file, '{"listen_type": "single"}\n')
        seen: list[list[str]] = []

        def _valid_run(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del timeout
            seen.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="[]\n", stderr="")

        out_valid = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                _write_req(self.tmp, {"path": str(record_file)}),
                explicit_action="store-validate",
                home=self.home,
                data_dir=self.data_dir,
                out=out_valid,
                err=io.StringIO(),
                run=_valid_run,
            ),
            0,
        )
        valid_reply = json.loads(out_valid.getvalue())
        self.assertTrue(valid_reply["valid"])
        self.assertEqual(valid_reply["findings"], [])
        self.assertEqual(valid_reply["summary"], "Record is valid.")
        self.assertTrue(seen[-1][1].endswith("contract.py"))
        self.assertIn(f"--record={record_file}", seen[-1])

        # Exit 1 with 1 finding and 2 findings.
        for findings, expected_summary in (
            ([{"path": "$", "message": "missing"}], "Found 1 validation issue."),
            (
                [{"path": "a", "message": "x"}, {"path": "b", "message": "y"}],
                "Found 2 validation issues.",
            ),
        ):

            def _inv_run(
                cmd: list[str],
                timeout: float,
                rows: list[dict[str, str]] = findings,
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                return subprocess.CompletedProcess(
                    cmd, 1, stdout=json.dumps(rows), stderr=""
                )

            out_inv = io.StringIO()
            code = ls_tray_actions.run_action(
                _write_req(self.tmp, {"path": str(record_file)}),
                explicit_action="store-validate",
                home=self.home,
                data_dir=self.data_dir,
                out=out_inv,
                err=io.StringIO(),
                run=_inv_run,
            )
            self.assertEqual(code, 0)
            inv_reply = json.loads(out_inv.getvalue())
            self.assertFalse(inv_reply["valid"])
            self.assertEqual(inv_reply["findings"], findings)
            self.assertEqual(inv_reply["summary"], expected_summary)

        # Relative path, missing file, reparse point, exit 2, bad JSON, timeout, OSError.
        err = io.StringIO()
        for bad_path in ("relative.json", str(self.tmp / "missing.json")):
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, {"path": bad_path}),
                    explicit_action="store-validate",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=_valid_run,
                ),
                2,
            )

        orig_lstat = Path.lstat

        def _fake_lstat(path: Path) -> object:
            if path == record_file:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFREG,
                    st_file_attributes=atomic_write.REPARSE_POINT,
                )
            return orig_lstat(path)

        with mock.patch.object(Path, "lstat", autospec=True, side_effect=_fake_lstat):
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, {"path": str(record_file)}),
                    explicit_action="store-validate",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=_valid_run,
                ),
                2,
            )

        def _timeout(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, timeout)

        def _oserr(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del cmd, timeout
            raise OSError("boom")

        for bad_run in (
            _timeout,
            _oserr,
            lambda c, t: subprocess.CompletedProcess(
                c, 2, stdout="", stderr="unreadable"
            ),
            lambda c, t: subprocess.CompletedProcess(c, 2, stdout="", stderr=""),
            lambda c, t: subprocess.CompletedProcess(
                c, 0, stdout="not-json", stderr=""
            ),
            lambda c, t: subprocess.CompletedProcess(c, 0, stdout="{}", stderr=""),
            lambda c, t: subprocess.CompletedProcess(c, 1, stdout='["bad"]', stderr=""),
        ):
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, {"path": str(record_file)}),
                    explicit_action="store-validate",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=io.StringIO(),
                    err=err,
                    run=bad_run,
                ),
                2,
            )

    def test_get_state_extracts_live_page_share_url_and_linernotes_service(
        self,
    ) -> None:
        """get-state returns linernotes service status and first non-loopback page URL."""

        def _make_runner(
            relay_rows: object,
        ) -> ls_tray_actions.RunFn:
            def _run(
                cmd: list[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                del timeout
                role = cmd[2] if len(cmd) > 2 else ""
                if role == "relay":
                    body: dict[str, object] = {
                        "format": 1,
                        "tool": "relay",
                        "exit_code": 0,
                        "rows": relay_rows,
                    }
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(body), stderr=""
                    )
                if role == "windows":
                    body = {
                        "status_file_present": True,
                        "running": True,
                        "task_state": "running",
                        "unknown_players": [],
                    }
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps(body), stderr=""
                    )
                body = {"format": 1, "tool": role, "rows": [["task", "running"]]}
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps(body), stderr=""
                )

            return _run

        out_lan = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                _write_req(self.tmp, {}),
                explicit_action="get-state",
                home=self.home,
                data_dir=self.data_dir,
                out=out_lan,
                err=io.StringIO(),
                run=_make_runner(
                    [
                        ["task", "running"],
                        ["page", "http://127.0.0.1:47832/"],
                        ["page", "http://localhost:47832/"],
                        ["page", "http://[::1]:47832/"],
                        ["page", "http://example-host.local:47832/"],
                    ]
                ),
            ),
            0,
        )
        state = json.loads(out_lan.getvalue())
        self.assertEqual(
            state["live_page_share_url"], "http://example-host.local:47832/"
        )
        self.assertIn("linernotes", state["services"])

        for non_share_rows in (
            [["page", "http://127.0.0.1:47832/"], ["page", "ftp://192.0.2.10/"]],
            "not-a-list",
        ):
            out_none = io.StringIO()
            self.assertEqual(
                ls_tray_actions.run_action(
                    _write_req(self.tmp, {}),
                    explicit_action="get-state",
                    home=self.home,
                    data_dir=self.data_dir,
                    out=out_none,
                    err=io.StringIO(),
                    run=_make_runner(non_share_rows),
                ),
                0,
            )
            self.assertIsNone(json.loads(out_none.getvalue())["live_page_share_url"])

        # Confirm dispatch rejects unknown action directly too.
        with self.assertRaises(ls_tray_store_edit.StoreEditError):
            ls_tray_store_edit.dispatch(
                "not-a-store-action",
                {},
                interpreter=sys.executable,
                run=_make_runner([]),
            )


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
