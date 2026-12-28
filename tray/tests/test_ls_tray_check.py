"""Tests for `ls_tray_check`: service polling, `tray.json` generation, and toast deduplication.

Verifies healthy, paused/disabled, degraded/stopped, absent, refused, error, timeout,
and unknown-player rows, plus one-time toast notification, pruning on resolution, and
fail-open recovery from corrupt `notified-players.json` (Review Focus #3).
"""

from __future__ import annotations

import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

_TRAY_DIR = Path(__file__).resolve().parents[1]
if str(_TRAY_DIR) not in sys.path:
    sys.path.insert(0, str(_TRAY_DIR))

import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import atomic_write  # noqa: E402 - on sys.path via tray
import desktop_notify  # noqa: E402 - on sys.path via tray
import ls_tray_check  # noqa: E402 - module under test


def _fake_runner(
    responses: dict[str, tuple[int, dict[str, object] | str]],
) -> ls_tray_check.RunFn:
    """Build a fake subprocess runner keyed by listensmith role name."""

    def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        del timeout
        role = cmd[2] if len(cmd) > 2 else ""
        code, body = responses.get(
            role, (2, {"rows": [["watch agent", "not installed"]]})
        )
        stdout = body if isinstance(body, str) else json.dumps(body)
        return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")

    return _run


def _healthy_responses(
    *, unknown_players: Sequence[object] | None = None
) -> dict[str, tuple[int, dict[str, object] | str]]:
    """Return all-healthy status JSON responses with optional unknown players."""
    return {
        "store": (
            0,
            {
                "format": 1,
                "tool": "store",
                "exit_code": 0,
                "verdict": "healthy",
                "rows": [["task", "running"]],
                "reasons": [],
            },
        ),
        "relay": (
            0,
            {
                "format": 1,
                "tool": "relay",
                "exit_code": 0,
                "verdict": "healthy",
                "rows": [["task", "running"]],
                "reasons": [],
            },
        ),
        "windows": (
            0,
            {
                "status_file_present": True,
                "running": True,
                "task_state": "running",
                "refused_count": 0,
                "last_error": None,
                "unknown_players": list(unknown_players) if unknown_players else [],
            },
        ),
        "linernotes": (
            0,
            {
                "format": 1,
                "tool": "linernotes",
                "exit_code": 0,
                "verdict": "healthy",
                "rows": [["task", "running"]],
                "reasons": [],
            },
        ),
    }


class TestLsTrayCheck(unittest.TestCase):
    """Behavior tests for `ls_tray_check.run_check` and toast deduplication."""

    def setUp(self) -> None:
        """Create an isolated temp directory and fixed UTC clock."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data_dir = self.tmp / "tray-data"
        self.now = datetime.datetime(2026, 12, 26, 18, 0, 0, tzinfo=datetime.UTC)

    def test_healthy_services_write_empty_items(self) -> None:
        """All healthy services with no unknown players produce items: []."""
        toasts: list[tuple[str, str, str | None]] = []

        def fake_notify(
            title: str, body: str, *, app_id: str | None = None
        ) -> desktop_notify.NotifyResult:
            toasts.append((title, body, app_id))
            return desktop_notify.NotifyResult.SHOWN

        doc = ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(_healthy_responses()),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )

        self.assertEqual(doc["format"], 1)
        self.assertEqual(doc["built"], "2026-12-26T18:00:00Z")
        self.assertEqual(doc["stale_after_minutes"], 15)
        self.assertEqual(doc["items"], [])
        self.assertEqual(toasts, [])
        written = json.loads((self.data_dir / "tray.json").read_text(encoding="utf-8"))
        self.assertEqual(written, doc)

    def test_disabled_stopped_absent_refused_and_error_severities(self) -> None:
        """Covers disabled, stopped, absent, refused, last_error, and failed status rows."""
        responses: dict[str, tuple[int, dict[str, object] | str]] = {
            "store": (
                0,
                {
                    "format": 1,
                    "tool": "store",
                    "exit_code": 0,
                    "verdict": "healthy",
                    "rows": [["task", "disabled"], ["server", "stopped"]],
                    "reasons": [],
                },
            ),
            "relay": (
                1,
                {
                    "format": 1,
                    "tool": "relay",
                    "exit_code": 1,
                    "verdict": "needs attention",
                    "rows": [["task", "ready"], ["server", "stopped"]],
                    "reasons": [],
                },
            ),
            "windows": (
                1,
                {
                    "status_file_present": True,
                    "running": True,
                    "task_state": "running",
                    "refused_count": 2,
                    "last_error": None,
                    "unknown_players": [],
                },
            ),
        }
        doc = ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(responses),
            send_notify=False,
            now_fn=lambda: self.now,
        )
        self.assertEqual(
            doc["items"],
            [
                {"severity": "info", "text": "Store is paused (disabled)"},
                {"severity": "attention", "text": "Relay is not answering"},
                {"severity": "failed", "text": "Windows adapter has 2 refused listens"},
            ],
        )

        # Absent store, exit-2 relay, disabled windows.
        responses2: dict[str, tuple[int, dict[str, object] | str]] = {
            "store": (1, {"rows": [["task", "absent"]]}),
            "relay": (2, {"rows": "not-a-list"}),
            "windows": (
                1,
                {"running": False, "task_state": "disabled", "refused_count": 0},
            ),
        }
        doc2 = ls_tray_check.run_check(
            self.data_dir, run=_fake_runner(responses2), send_notify=False
        )
        self.assertEqual(
            doc2["items"],
            [
                {"severity": "attention", "text": "Store is not installed"},
                {"severity": "attention", "text": "Relay status check failed"},
                {"severity": "info", "text": "Windows adapter is paused (disabled)"},
            ],
        )

        # Stopped store, absent windows, last_error windows, stopped windows.
        responses3: dict[str, tuple[int, dict[str, object] | str]] = {
            "store": (1, {"rows": [["task", "ready"]]}),
            "relay": (0, {"rows": [["task", "running"]]}),
            "windows": (2, {"running": False, "task_state": "absent"}),
        }
        doc3 = ls_tray_check.run_check(
            self.data_dir, run=_fake_runner(responses3), send_notify=False
        )
        self.assertEqual(
            doc3["items"],
            [
                {"severity": "attention", "text": "Store is stopped"},
                {"severity": "attention", "text": "Windows adapter is not installed"},
            ],
        )

        responses4: dict[str, tuple[int, dict[str, object] | str]] = {
            "store": (0, {"rows": [["task", "running"]]}),
            "relay": (0, {"rows": [["task", "running"]]}),
            "windows": (
                1,
                {
                    "running": True,
                    "task_state": "running",
                    "refused_count": False,
                    "last_error": "SMTC lost",
                },
            ),
        }
        doc4 = ls_tray_check.run_check(
            self.data_dir, run=_fake_runner(responses4), send_notify=False
        )
        self.assertEqual(
            doc4["items"],
            [{"severity": "failed", "text": "Windows adapter error: SMTC lost"}],
        )

        responses5: dict[str, tuple[int, dict[str, object] | str]] = {
            "store": (0, {"rows": [["task", "running"]]}),
            "relay": (0, {"rows": [["task", "running"]]}),
            "windows": (1, {"running": False, "task_state": "ready"}),
        }
        doc5 = ls_tray_check.run_check(
            self.data_dir, run=_fake_runner(responses5), send_notify=False
        )
        self.assertEqual(
            doc5["items"],
            [{"severity": "attention", "text": "Windows adapter is stopped"}],
        )

    def test_poll_service_error_and_malformed_json_branches(self) -> None:
        """poll_service handles timeout, OSError, empty output, bad JSON, and non-dict."""

        def _timeout(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, timeout)

        def _oserror(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cmd, timeout
            raise OSError("missing")

        p_to = ls_tray_check.poll_service("store", "store", run=_timeout)
        self.assertIsNone(p_to.payload)
        self.assertEqual(p_to.exit_code, 2)

        p_os = ls_tray_check.poll_service("relay", "relay", run=_oserror)
        self.assertIsNone(p_os.payload)

        p_empty = ls_tray_check.poll_service(
            "store",
            "store",
            run=lambda c, t: subprocess.CompletedProcess(
                c, 2, stdout="", stderr="oops"
            ),
        )
        self.assertEqual(p_empty.error, "oops")

        p_bad = ls_tray_check.poll_service(
            "store",
            "store",
            run=lambda c, t: subprocess.CompletedProcess(
                c, 2, stdout="{bad", stderr=""
            ),
        )
        self.assertEqual(p_bad.error, "invalid status JSON")

        p_list = ls_tray_check.poll_service(
            "windows_adapter",
            "windows",
            run=lambda c, t: subprocess.CompletedProcess(c, 0, stdout="[]", stderr=""),
        )
        self.assertEqual(p_list.error, "status JSON root is not an object")
        self.assertEqual(ls_tray_check.extract_unknown_players(p_list), [])

        # Failed polls render cleanly in run_check.
        doc = ls_tray_check.run_check(
            self.data_dir,
            polls={"store": p_to, "relay": p_os, "windows_adapter": p_list},
            send_notify=False,
        )
        self.assertEqual(
            doc["items"],
            [
                {"severity": "failed", "text": "Store status check failed"},
                {"severity": "attention", "text": "Relay status check failed"},
                {"severity": "failed", "text": "Windows adapter status check failed"},
            ],
        )

    def test_unknown_player_formats_dedup_and_sanitization(self) -> None:
        """Covers title+artist, title-only, string entries, malformed entries, and pruning."""
        toasts: list[tuple[str, str, str | None]] = []

        def fake_notify(
            title: str, body: str, *, app_id: str | None = None
        ) -> desktop_notify.NotifyResult:
            toasts.append((title, body, app_id))
            return desktop_notify.NotifyResult.SHOWN

        unknown: list[object] = [
            {
                "app_id": "TIDAL.exe",
                "sample_title": "Time",
                "sample_artist": "Pink Floyd",
            },
            {"app_id": "tidal.exe", "sample_title": "Duplicate", "sample_artist": "X"},
            {"app_id": "MusicBee.exe", "sample_title": "Solo", "sample_artist": ""},
            {"app_id": 123},
            "VLC.exe",
            42,
        ]
        doc1 = ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(_healthy_responses(unknown_players=unknown)),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )
        self.assertEqual(
            doc1["items"],
            [
                {
                    "severity": "finding",
                    "text": 'New player: TIDAL.exe ("Time" by Pink Floyd)',
                },
                {"severity": "finding", "text": 'New player: MusicBee.exe ("Solo")'},
                {"severity": "finding", "text": "New player: VLC.exe"},
            ],
        )
        self.assertEqual(len(toasts), 3)
        self.assertEqual(toasts[0][2], "local.listensmith.tray")

        # Second check does not re-notify.
        ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(_healthy_responses(unknown_players=unknown)),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )
        self.assertEqual(len(toasts), 3)

        # Third check with empty list prunes notified-players.json.
        ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(_healthy_responses(unknown_players=[])),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )
        notified = json.loads(
            (self.data_dir / "notified-players.json").read_text(encoding="utf-8")
        )
        self.assertEqual(notified, {"format": 1, "notified": []})

        # Non-list unknown_players and long text truncation.
        bad_poll = ls_tray_check.ServicePoll(
            "windows_adapter", 0, {"unknown_players": "not-a-list"}, None
        )
        self.assertEqual(ls_tray_check.extract_unknown_players(bad_poll), [])
        self.assertTrue(
            ls_tray_check.sanitize_text("a" * 200, limit=10).endswith("\u2026")
        )

    def test_corrupt_notified_players_fails_open_and_rewrites_cleanly(self) -> None:
        """Corrupt, wrong-format, or non-list notified-players.json fails open cleanly."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        notified_path = self.data_dir / "notified-players.json"

        atomic_write.replace_text(notified_path, '{"format": 2, "notified": ["x"]}')
        self.assertEqual(ls_tray_check.load_notified(notified_path), set())

        atomic_write.replace_text(notified_path, '{"format": 1, "notified": "bad"}')
        self.assertEqual(ls_tray_check.load_notified(notified_path), set())

        atomic_write.replace_text(notified_path, "{corrupt truncated json")
        toasts: list[tuple[str, str, str | None]] = []

        def fake_notify(
            title: str, body: str, *, app_id: str | None = None
        ) -> desktop_notify.NotifyResult:
            toasts.append((title, body, app_id))
            return desktop_notify.NotifyResult.SHOWN

        unknown: list[object] = [
            {"app_id": "foobar2000.exe", "sample_title": "", "sample_artist": ""}
        ]
        doc = ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(_healthy_responses(unknown_players=unknown)),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )
        self.assertEqual(
            doc["items"],
            [{"severity": "finding", "text": "New player: foobar2000.exe"}],
        )
        self.assertEqual(len(toasts), 1)
        rewritten = json.loads(notified_path.read_text(encoding="utf-8"))
        self.assertEqual(rewritten, {"format": 1, "notified": ["foobar2000.exe"]})

    def test_transient_windows_poll_failures_preserve_notified_players(self) -> None:
        """None payload, status_file_present=False, or non-list unknown_players keep notified."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        notified_path = self.data_dir / "notified-players.json"
        seeded = {"format": 1, "notified": ["TIDAL.exe"]}
        atomic_write.replace_text(notified_path, json.dumps(seeded))
        toasts: list[tuple[str, str, str | None]] = []

        def fake_notify(
            title: str, body: str, *, app_id: str | None = None
        ) -> desktop_notify.NotifyResult:
            toasts.append((title, body, app_id))
            return desktop_notify.NotifyResult.SHOWN

        ok_poll = ls_tray_check.ServicePoll(
            "store", 0, {"rows": [["task", "running"]]}, None
        )
        transient_win_polls = [
            ls_tray_check.ServicePoll("windows_adapter", 2, None, "timeout"),
            ls_tray_check.ServicePoll(
                "windows_adapter",
                1,
                {"status_file_present": False, "running": False, "unknown_players": []},
                None,
            ),
            ls_tray_check.ServicePoll(
                "windows_adapter",
                0,
                {"status_file_present": True, "running": True, "unknown_players": None},
                None,
            ),
        ]
        for win_poll in transient_win_polls:
            ls_tray_check.run_check(
                self.data_dir,
                polls={"store": ok_poll, "relay": ok_poll, "windows_adapter": win_poll},
                notify_fn=fake_notify,
                now_fn=lambda: self.now,
            )
            self.assertEqual(
                json.loads(notified_path.read_text(encoding="utf-8")), seeded
            )
        self.assertEqual(toasts, [])

        # Subsequent healthy poll with TIDAL.exe still does not re-notify.
        ls_tray_check.run_check(
            self.data_dir,
            run=_fake_runner(
                _healthy_responses(unknown_players=[{"app_id": "TIDAL.exe"}])
            ),
            notify_fn=fake_notify,
            now_fn=lambda: self.now,
        )
        self.assertEqual(toasts, [])


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
