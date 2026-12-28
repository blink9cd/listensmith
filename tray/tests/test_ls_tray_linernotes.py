"""Tests for `ls_tray_linernotes` actions, `linernotes` service control, and tray check.

Covers `ln-review`, `ln-override` (including private summary temp-file cleanup and path
validation), `ln-bulk`, `ln-watch-once`, `ln-fetch`, `ln-list`, `ln-show`, `linernotes`
service-action dispatch, and optional/disabled/degraded `linernotes` status in `run_check`.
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
import ls_tray_check  # noqa: E402 - module under test
import ls_tray_linernotes  # noqa: E402 - module under test
import ls_tray_services  # noqa: E402 - module under test


def _write_req(tmp: Path, payload: object) -> Path:
    """Write a JSON bridge request file inside *tmp* and return its path."""
    req_path = tmp / "req.json"
    atomic_write.replace_text(req_path, json.dumps(payload))
    return req_path


def _ln_runner(
    seen: list[list[str]],
    *,
    overrides: dict[str, tuple[int, str, str]] | None = None,
    on_override_cmd: list[tuple[Path, str]] | None = None,
) -> ls_tray_actions.RunFn:
    """Fake runner handling linernotes subcommands and status checks."""

    def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        del timeout
        seen.append(list(cmd))
        role = cmd[2] if len(cmd) > 2 else ""
        sub = cmd[3] if len(cmd) > 3 else ""
        if role == "linernotes" and sub == "override" and on_override_cmd is not None:
            for arg in cmd:
                if arg.startswith("--summary-file="):
                    p = Path(arg.split("=", 1)[1])
                    on_override_cmd.append((p, p.read_text(encoding="utf-8")))
        if role == "linernotes" and overrides and sub in overrides:
            code, out, err = overrides[sub]
            return subprocess.CompletedProcess(cmd, code, stdout=out, stderr=err)
        if role == "windows" and sub == "status":
            body: dict[str, object] = {
                "status_file_present": True,
                "running": True,
                "task_state": "running",
                "unknown_players": [],
            }
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(body), stderr=""
            )
        if sub == "status":
            body = {"format": 1, "tool": role, "rows": [["task", "running"]]}
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps(body), stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="done\n", stderr="")

    return _run


class TestLsTrayLinernotes(unittest.TestCase):
    """Behavior tests for `ls_tray_linernotes` actions and `linernotes` service polling."""

    def setUp(self) -> None:
        """Create isolated temp home, tray data dir, and fixed UTC clock."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data_dir = self.tmp / "tray-data"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.now = datetime.datetime(2026, 12, 26, 19, 0, 0, tzinfo=datetime.UTC)

    def _call(
        self,
        action: str,
        payload: object,
        run: ls_tray_actions.RunFn,
    ) -> tuple[int, str, str]:
        """Invoke `run_action` with *payload* and return `(code, stdout, stderr)`."""
        out, err = io.StringIO(), io.StringIO()
        code = ls_tray_actions.run_action(
            _write_req(self.tmp, payload),
            explicit_action=action,
            home=self.home,
            data_dir=self.data_dir,
            out=out,
            err=err,
            run=run,
            now_fn=lambda: self.now,
        )
        return code, out.getvalue(), err.getvalue()

    def test_ln_review_list_and_show_actions(self) -> None:
        """ln-review, ln-list, and ln-show parse JSON responses and forward filters."""
        seen: list[list[str]] = []
        review_payload = {
            "format": 1,
            "artists": [{"key": "a1", "name": "Band"}],
            "covers": [],
            "albums": [],
            "songs": [],
        }
        list_payload = {
            "format": 1,
            "artists": [{"artist": "Band", "state": "sure"}],
            "albums": [{"artist": "Band", "album": "LP", "state": "review"}],
            "songs": [{"artist": "Band", "title": "Track", "state": "sure"}],
        }
        show_payload = {
            "format": 1,
            "kind": "artist",
            "artist": "Band",
            "state": "sure",
        }
        runner = _ln_runner(
            seen,
            overrides={
                "review": (0, json.dumps(review_payload), ""),
                "list": (0, json.dumps(list_payload), ""),
                "show": (0, json.dumps(show_payload), ""),
            },
        )

        code, out_s, _ = self._call("ln-review", {}, runner)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out_s)["review"], review_payload)

        code, out_s, _ = self._call(
            "ln-list",
            {"kind": "all", "state": "sure", "query": "band", "limit": 20},
            runner,
        )
        self.assertEqual(code, 0)
        items = json.loads(out_s)["items"]
        self.assertEqual([item["kind"] for item in items], ["artist", "album", "song"])
        for flag in ("--kind=all", "--state=sure", "--query=band", "--limit=20"):
            self.assertIn(flag, seen[-1])

        code, out_s, _ = self._call(
            "ln-show", {"artist": "Band", "album": "LP", "title": "Track"}, runner
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out_s)["entry"], show_payload)
        for flag in ("--artist=Band", "--album=LP", "--title=Track"):
            self.assertIn(flag, seen[-1])

        code, out_s, _ = self._call("ln-show", {"artist": "Band"}, runner)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out_s)["entry"], show_payload)

    def test_ln_override_temp_summary_cleanup_and_path_validation(self) -> None:
        """ln-override writes summary temp file in data_dir, deletes it in finally, and validates paths."""
        seen: list[list[str]] = []
        captured: list[tuple[Path, str]] = []
        photo_file = self.tmp / "artist.jpg"
        cover_file = self.tmp / "cover.png"
        photo_file.write_bytes(b"jpg")
        cover_file.write_bytes(b"png")

        code, _, _ = self._call(
            "ln-override",
            {
                "artist": "Band",
                "album": "LP",
                "title": "Track",
                "mbid": "11111111-1111-1111-1111-111111111111",
                "no_match": True,
                "summary": "Line one\nLine two",
                "photo": str(photo_file),
                "photo_credit": "CC-BY",
                "cover_key": "band::lp",
                "image": str(cover_file),
            },
            _ln_runner(seen, on_override_cmd=captured),
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(captured), 1)
        temp_path, temp_text = captured[0]
        self.assertEqual(temp_path.parent, self.data_dir)
        self.assertEqual(temp_text, "Line one\nLine two")
        self.assertFalse(temp_path.exists())
        self.assertTrue((self.data_dir / "tray.json").is_file())

        self.assertEqual(
            self._call("ln-override", {"artist": "Band"}, _ln_runner(seen))[0], 0
        )

        captured.clear()
        code_fail, _, _ = self._call(
            "ln-override",
            {"artist": "Band", "summary": "Will fail"},
            _ln_runner(
                seen,
                overrides={"override": (1, "", "refused")},
                on_override_cmd=captured,
            ),
        )
        self.assertEqual(code_fail, 2)
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0][0].exists())

        for bad_req in (
            {"artist": "Band", "photo": "relative.jpg"},
            {"cover_key": "k", "image": str(self.tmp / "missing.png")},
            {"artist": "Band", "no_match": "yes"},
            {"artist": 123},
        ):
            self.assertEqual(self._call("ln-override", bad_req, _ln_runner(seen))[0], 2)

        orig_lstat = Path.lstat

        def _fake_lstat(path: Path) -> object:
            if path == photo_file:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFREG,
                    st_file_attributes=atomic_write.REPARSE_POINT,
                )
            return orig_lstat(path)

        with mock.patch.object(Path, "lstat", autospec=True, side_effect=_fake_lstat):
            self.assertEqual(
                self._call(
                    "ln-override",
                    {"artist": "Band", "photo": str(photo_file)},
                    _ln_runner(seen),
                )[0],
                2,
            )

    def test_ln_bulk_watch_once_and_fetch_actions(self) -> None:
        """ln-bulk, ln-watch-once, and ln-fetch validate inputs, run CLI, and refresh tray.json."""
        seen: list[list[str]] = []
        albums_dir = self.tmp / "albums"
        albums_dir.mkdir()

        self.assertEqual(
            self._call(
                "ln-bulk",
                {"albums_dir": str(albums_dir), "retry_failed": True},
                _ln_runner(seen),
            )[0],
            0,
        )
        self.assertIn(f"--albums={albums_dir}", seen[0])
        self.assertIn("--retry-failed", seen[0])
        self.assertEqual(self._call("ln-bulk", {}, _ln_runner(seen))[0], 0)

        seen.clear()
        self.assertEqual(self._call("ln-watch-once", {}, _ln_runner(seen))[0], 0)
        self.assertIn("--once", seen[0])

        seen.clear()
        self.assertEqual(
            self._call(
                "ln-fetch",
                {
                    "artist": "Band",
                    "albums": ["LP 1", "LP 2"],
                    "mbid": "22222222-2222-2222-2222-222222222222",
                },
                _ln_runner(seen),
            )[0],
            0,
        )
        for flag in (
            "--artist=Band",
            "--album=LP 1",
            "--album=LP 2",
            "--mbid=22222222-2222-2222-2222-222222222222",
        ):
            self.assertIn(flag, seen[0])
        self.assertEqual(
            self._call("ln-fetch", {"artist": "Band"}, _ln_runner(seen))[0], 0
        )

        for action, bad_req in (
            ("ln-bulk", {"albums_dir": "relative/dir"}),
            ("ln-bulk", {"albums_dir": str(self.tmp / "missing-dir")}),
            ("ln-fetch", {"artist": ""}),
            ("ln-fetch", {"artist": "Band", "albums": "not-a-list"}),
            ("ln-fetch", {"artist": "Band", "albums": [""]}),
            ("ln-list", {"kind": "bogus"}),
            ("ln-list", {"state": "bogus"}),
            ("ln-list", {"limit": -1}),
            ("ln-list", {"limit": True}),
            ("ln-show", {"artist": ""}),
        ):
            self.assertEqual(self._call(action, bad_req, _ln_runner(seen))[0], 2)

        for bad_list_out in (
            "not-json",
            "[]",
            '{"artists": "nope"}',
            '{"artists": ["bad"]}',
        ):
            self.assertEqual(
                self._call(
                    "ln-list",
                    {},
                    _ln_runner(seen, overrides={"list": (0, bad_list_out, "")}),
                )[0],
                2,
            )

        def _timeout(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, timeout)

        def _oserr(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del cmd, timeout
            raise OSError("missing")

        for bad_run in (
            _timeout,
            _oserr,
            lambda c, t: subprocess.CompletedProcess(c, 2, stdout="", stderr=""),
        ):
            self.assertEqual(self._call("ln-review", {}, bad_run)[0], 2)

        with self.assertRaises(ls_tray_linernotes.LinernotesActionError):
            ls_tray_linernotes.dispatch(
                "not-ln-action",
                {},
                data_dir=self.data_dir,
                interpreter=sys.executable,
                run=_ln_runner(seen),
                now_fn=None,
            )

    def test_linernotes_service_control_and_check_severities(self) -> None:
        """service-action supports linernotes, and run_check treats absent linernotes as optional."""
        sched = _tk_fixtures.FakeScheduler()
        msg_start = ls_tray_services.run_service_operation(
            "linernotes",
            "start",
            home=self.home,
            scheduler=sched,
            end_task_fn=lambda _n: None,
        )
        self.assertEqual(msg_start, "Started linernotes.")
        self.assertIn(("start", "local.listensmith.linernotes.watch"), sched.events)

        seen: list[list[str]] = []
        msg_inst = ls_tray_services.run_service_operation(
            "linernotes",
            "install",
            home=self.home,
            run=_ln_runner(seen),
        )
        self.assertEqual(msg_inst, "Installed linernotes.")
        self.assertEqual(seen[-1][2:4], ["linernotes", "install"])

        ok_store = ls_tray_check.ServicePoll(
            "store", 0, {"rows": [["task", "running"]]}, None
        )
        ok_relay = ls_tray_check.ServicePoll(
            "relay", 0, {"rows": [["task", "running"]]}, None
        )
        ok_win = ls_tray_check.ServicePoll(
            "windows_adapter",
            0,
            {"status_file_present": True, "running": True, "unknown_players": []},
            None,
        )

        # Absent / not installed produces no warning; disabled -> info; exit 1 -> attention; exit 2 / None -> failed.
        cases: list[tuple[ls_tray_check.ServicePoll, list[dict[str, str]]]] = [
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 2, {"rows": [["watch agent", "not installed"]]}, None
                ),
                [],
            ),
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 2, {"rows": [["task", "absent"]]}, None
                ),
                [],
            ),
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 0, {"rows": [["task", "running"]]}, None
                ),
                [],
            ),
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 1, {"rows": [["task", "disabled"]]}, None
                ),
                [{"severity": "info", "text": "Liner notes is paused (disabled)"}],
            ),
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 1, {"rows": [["task", "running"]]}, None
                ),
                [{"severity": "attention", "text": "Liner notes needs attention"}],
            ),
            (
                ls_tray_check.ServicePoll(
                    "linernotes", 2, {"rows": [["config", "unreadable"]]}, None
                ),
                [{"severity": "failed", "text": "Liner notes status check failed"}],
            ),
            (
                ls_tray_check.ServicePoll("linernotes", 2, None, "timeout"),
                [{"severity": "failed", "text": "Liner notes status check failed"}],
            ),
        ]
        for ln_poll, expected_items in cases:
            doc = ls_tray_check.run_check(
                self.data_dir,
                polls={
                    "store": ok_store,
                    "relay": ok_relay,
                    "windows_adapter": ok_win,
                    "linernotes": ln_poll,
                },
                send_notify=False,
                now_fn=lambda: self.now,
            )
            self.assertEqual(doc["items"], expected_items)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
