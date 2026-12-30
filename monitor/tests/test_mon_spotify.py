"""Tests for optional Spotify adapter integration in Monitor Python modules.

Exercises `mon_spotify` status parsing/cause extraction, `mon_layout.spotify_installed`,
`mon_ack` ack/unack for `spotify` (both installed and uninstalled), `mon_status` optional
Spotify health rows, and `mon_doctor` optional Spotify checks.

Entry point assumptions: run through `test_monitor.py` or bare unittest.
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS))

import _mon_fixtures as fx  # noqa: E402 - puts monitor and src/ on sys.path
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_ack  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_doctor  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_layout  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_spotify  # noqa: E402 - the subject
import mon_status  # noqa: E402 - on sys.path once _mon_fixtures is imported


def _healthy_payload(**overrides: object) -> dict[str, object]:
    """Return a healthy Spotify adapter status.json object with optional overrides."""
    payload: dict[str, object] = {
        "running": True,
        "automation_state": "granted",
        "spotify_running": True,
        "queue_depth": 0,
        "refused_count": 0,
        "dropped_notices": 0,
        "last_store_ok_at": 1700000000.0,
        "last_relay_ok_at": 1700000000.0,
        "last_error": None,
        "updated_at": 1700000000.0,
    }
    payload.update(overrides)
    return payload


def _ack_args(
    *,
    list_acks: bool = False,
    tool: str | None = None,
    all_tools: bool = False,
    as_json: bool = False,
) -> argparse.Namespace:
    """Build a Namespace matching `monitor ack`."""
    return argparse.Namespace(
        list=list_acks,
        tool=tool,
        all=all_tools,
        json=as_json,
    )


def _unack_args(
    *, tool: str | None = None, all_tools: bool = False
) -> argparse.Namespace:
    """Build a Namespace matching `monitor unack`."""
    return argparse.Namespace(tool=tool, all=all_tools)


def _write_spotify_files(
    kit: fx.Kit,
    *,
    write_plist: bool = True,
    status_payload: dict[str, object] | str | None = None,
) -> None:
    """Create fake Spotify adapter plist and/or status.json under `kit.home`."""
    if write_plist:
        plist = mon_layout.spotify_plist_path(kit.home, kit.layout)
        plist.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(plist, "<plist/>")
    if status_payload is not None:
        status_file = mon_layout.spotify_status_path(kit.home, kit.layout)
        status_file.parent.mkdir(parents=True, exist_ok=True)
        text = (
            status_payload
            if isinstance(status_payload, str)
            else json.dumps(status_payload)
        )
        atomic_write.replace_text(status_file, text)


class SpotifyLayoutTest(unittest.TestCase):
    """`mon_layout.spotify_installed` detects plist, status file, or symlinks."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_uninstalled_by_default(self) -> None:
        self.assertFalse(mon_layout.spotify_installed(self.kit.home, self.kit.layout))

    def test_installed_when_plist_exists(self) -> None:
        _write_spotify_files(self.kit, write_plist=True, status_payload=None)
        self.assertTrue(mon_layout.spotify_installed(self.kit.home, self.kit.layout))

    def test_uninstalled_when_only_preserved_status_file_exists(self) -> None:
        _write_spotify_files(
            self.kit, write_plist=False, status_payload=_healthy_payload()
        )
        self.assertFalse(mon_layout.spotify_installed(self.kit.home, self.kit.layout))


class SpotifyStatusEvaluationTest(unittest.TestCase):
    """`mon_spotify` maps denied Automation, refused plays, dropped notices, and errors."""

    def test_healthy_payload_has_no_problems(self) -> None:
        self.assertEqual(mon_spotify.evaluate_status(_healthy_payload()), [])

    def test_treats_non_true_running_as_not_running(self) -> None:
        for bad_running in (False, None, "true", 1):
            with self.subTest(running=bad_running):
                problems = mon_spotify.evaluate_status(
                    _healthy_payload(running=bad_running)
                )
                self.assertEqual(
                    problems,
                    [("Spotify adapter is not running", "not running")],
                )

    def test_surfaces_all_problem_classes(self) -> None:
        problems = mon_spotify.evaluate_status(
            _healthy_payload(
                running=False,
                automation_state="denied",
                refused_count=3,
                dropped_notices=2,
                last_error="store refused 5m ago",
            ),
            steady_fn=mon_ack.steady_cause,
        )
        causes = [cause for _text, cause in problems]
        self.assertEqual(
            causes,
            [
                "not running",
                "automation permission denied",
                "refused plays",
                "dropped playback notices",
                "last error: store refused",
            ],
        )

    def test_extract_causes_handles_healthy_and_problems(self) -> None:
        self.assertIsNone(
            mon_spotify.extract_spotify_causes(
                _healthy_payload(), 0, mon_ack.steady_cause
            )
        )
        self.assertEqual(
            mon_spotify.extract_spotify_causes(
                _healthy_payload(dropped_notices=4), 0, mon_ack.steady_cause
            ),
            ["dropped playback notices"],
        )
        self.assertEqual(
            mon_spotify.extract_spotify_causes(
                _healthy_payload(automation_state="denied", refused_count=1),
                1,
                mon_ack.steady_cause,
            ),
            ["automation permission denied", "refused plays"],
        )
        self.assertEqual(
            mon_spotify.extract_spotify_causes(
                _healthy_payload(), 1, mon_ack.steady_cause
            ),
            ["unhealthy"],
        )

    def test_extract_causes_handles_missing_unreadable_and_invalid(self) -> None:
        self.assertEqual(
            mon_spotify.extract_spotify_causes(
                {"status_file_present": False, "error": "status file not found"},
                2,
                mon_ack.steady_cause,
            ),
            ["status file not found"],
        )
        self.assertEqual(
            mon_spotify.extract_spotify_causes(
                {"status_file_present": True, "error": "corrupt"},
                1,
                mon_ack.steady_cause,
            ),
            ["status file unreadable"],
        )
        with self.assertRaises(ValueError):
            mon_spotify.extract_spotify_causes(
                {"unexpected": True}, 1, mon_ack.steady_cause
            )
        with self.assertRaises(ValueError):
            mon_spotify.extract_spotify_causes(
                _healthy_payload(), 2, mon_ack.steady_cause
            )

    def test_read_status_file_handles_missing_symlink_oserror_and_bad_json(
        self,
    ) -> None:
        kit = fx.make_kit(self)
        status_file = mon_layout.spotify_status_path(kit.home, kit.layout)

        data, err = mon_spotify.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertEqual(err, "missing")

        status_file.parent.mkdir(parents=True, exist_ok=True)
        target = kit.home / "elsewhere.json"
        atomic_write.replace_text(target, "{}")
        status_file.symlink_to(target)
        data, err = mon_spotify.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("symbolic link", err or "")
        status_file.unlink()

        status_file.mkdir()
        data, err = mon_spotify.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIsNotNone(err)
        status_file.rmdir()

        atomic_write.replace_text(status_file, "not-json")
        data, err = mon_spotify.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("not valid JSON", err or "")

        atomic_write.replace_text(status_file, "[]")
        data, err = mon_spotify.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("JSON object", err or "")


class SpotifyAckIntegrationTest(unittest.TestCase):
    """`mon_ack` supports `spotify` when installed and stays quiet when absent."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()
        self.out = io.StringIO()
        self.err = io.StringIO()

    def test_spotify_in_tools(self) -> None:
        self.assertIn("spotify", mon_ack.TOOLS)

    def test_ack_tool_spotify_refused_when_not_installed(self) -> None:
        code = mon_ack.run_ack(
            _ack_args(tool="spotify"),
            self.kit.home,
            self.out,
            self.err,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 2)
        self.assertIn("not installed", self.err.getvalue())

    def test_ack_all_skips_spotify_when_not_installed(self) -> None:
        called: list[str] = []

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            tool = "scrobbler" if "scrobbler" in argv[1] else argv[2]
            called.append(tool)
            payload = json.dumps(
                {
                    "format": 1,
                    "tool": tool,
                    "exit_code": 0,
                    "verdict": "healthy",
                    "summary": "ok",
                    "rows": [],
                    "reasons": [],
                }
            ).encode("utf-8")
            return subprocess.CompletedProcess(
                list(argv), 0, stdout=payload, stderr=b""
            )

        code = mon_ack.run_ack(
            _ack_args(all_tools=True),
            self.kit.home,
            self.out,
            self.err,
            run_status=fake_run,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 0)
        self.assertNotIn("spotify", called)

    def test_ack_and_unack_spotify_when_installed(self) -> None:
        _write_spotify_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(automation_state="denied", refused_count=2),
        )

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            payload = json.dumps(
                _healthy_payload(automation_state="denied", refused_count=2)
            ).encode("utf-8")
            return subprocess.CompletedProcess(
                list(argv), 1, stdout=payload, stderr=b""
            )

        code = mon_ack.run_ack(
            _ack_args(tool="spotify", as_json=True),
            self.kit.home,
            self.out,
            self.err,
            run_status=fake_run,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 0)
        result = json.loads(self.out.getvalue())
        self.assertEqual(
            result["acknowledged"]["spotify"],
            ["automation permission denied", "refused plays"],
        )

        out2 = io.StringIO()
        code2 = mon_ack.run_unack(
            _unack_args(tool="spotify"), self.kit.home, out2, self.err
        )
        self.assertEqual(code2, 0)
        self.assertIn("cleared acknowledgment for spotify", out2.getvalue())

    def test_ack_spotify_bad_payload_reports_error(self) -> None:
        _write_spotify_files(self.kit, write_plist=True, status_payload=None)

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(
                list(argv), 1, stdout=b'{"weird": 1}', stderr=b""
            )

        code = mon_ack.run_ack(
            _ack_args(tool="spotify"),
            self.kit.home,
            self.out,
            self.err,
            run_status=fake_run,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 1)
        self.assertIn("ERROR: spotify:", self.err.getvalue())


class SpotifyStatusAndDoctorTest(unittest.TestCase):
    """`mon_status` and `mon_doctor` stay quiet when absent and surface issues when installed."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()

    def test_doctor_quiet_when_spotify_not_installed(self) -> None:
        checks = mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        self.assertNotIn("spotify", {check.name for check in checks})

    def test_doctor_reports_spotify_states_when_installed(self) -> None:
        # Missing status file -> warning
        _write_spotify_files(self.kit, write_plist=True, status_payload=None)
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["spotify"].status, "warning")
        self.assertIn("not found", by_name["spotify"].message)

        # Healthy -> pass
        _write_spotify_files(
            self.kit, write_plist=True, status_payload=_healthy_payload()
        )
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["spotify"].status, "pass")

        # Denied automation + dropped notices -> warning
        _write_spotify_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(
                automation_state="denied", dropped_notices=2
            ),
        )
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["spotify"].status, "warning")
        self.assertIn("Automation permission is denied", by_name["spotify"].message)

        # Corrupt JSON -> fail
        _write_spotify_files(self.kit, write_plist=True, status_payload="{bad")
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["spotify"].status, "fail")

    def test_mon_status_check_spotify_covers_all_states(self) -> None:
        import store_report

        # Uninstalled -> adds nothing
        found = store_report.Found()
        mon_status.check_spotify(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [])
        self.assertEqual(found.reasons, [])

        # Installed, missing status file -> cannot judge
        _write_spotify_files(self.kit, write_plist=True, status_payload=None)
        found = store_report.Found()
        mon_status.check_spotify(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("spotify", "status file missing")])
        self.assertEqual(len(found.reasons), 1)

        # Installed, healthy -> ok
        _write_spotify_files(
            self.kit, write_plist=True, status_payload=_healthy_payload()
        )
        found = store_report.Found()
        mon_status.check_spotify(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("spotify", "ok")])
        self.assertEqual(found.reasons, [])

        # Installed, degraded -> needs attention
        _write_spotify_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(refused_count=1, dropped_notices=3),
        )
        found = store_report.Found()
        mon_status.check_spotify(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("spotify", "needs attention")])
        self.assertEqual(len(found.reasons), 1)
        self.assertIn("refused play", found.reasons[0].text)

        # Installed, corrupt -> unreadable
        _write_spotify_files(self.kit, write_plist=True, status_payload="not-json")
        found = store_report.Found()
        mon_status.check_spotify(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("spotify", "unreadable")])
        self.assertEqual(len(found.reasons), 1)


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
