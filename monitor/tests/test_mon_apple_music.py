"""Tests for the optional Apple Music adapter wiring in Monitor Python modules.

Covers ``mon_layout`` path helpers, ``mon_apple_music`` C-status JSON parsing and doctor
evaluation, ``mon_status.check_apple_music`` (absent, healthy, needs attention, cannot
judge, slow/timeout, OSError, invalid JSON, missing settings), ``mon_doctor`` integration,
and ``mon_ack`` opt-in gating and C-status cause extraction.

Entry point assumptions: run through ``test_monitor.py`` or bare unittest.
"""

from __future__ import annotations

import argparse
import dataclasses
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
import app_host  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_ack  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_apple_music  # noqa: E402 - the subject
import mon_doctor  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_layout  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_status  # noqa: E402 - on sys.path once _mon_fixtures is imported
from swgate_model import RunFn  # noqa: E402 - on sys.path once _mon_fixtures is imported


def _c_status(
    *,
    tool: str = "apple-music",
    exit_code: int = 0,
    summary: str = "healthy",
    reasons: list[dict[str, object]] | None = None,
) -> str:
    """Build a standard listensmith C-status JSON string."""
    return json.dumps(
        {
            "format": 1,
            "tool": tool,
            "exit_code": exit_code,
            "verdict": "healthy" if exit_code == 0 else "needs attention",
            "summary": summary,
            "rows": [],
            "reasons": reasons or [],
        }
    )


def _completed_bytes(
    argv: Sequence[str], code: int, stdout: bytes
) -> subprocess.CompletedProcess[bytes]:
    """Build a CompletedProcess[bytes] for fake status runs."""
    return subprocess.CompletedProcess(list(argv), code, stdout, b"")


def _install_apple_music_plist(kit: fx.Kit) -> Path:
    """Create the Apple Music adapter's launchd plist under the fake home."""
    plist = mon_layout.apple_music_plist_path(kit.home, kit.layout)
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(b"invented plist")
    return plist


class AppleMusicLayoutTest(unittest.TestCase):
    """``mon_layout`` exposes Apple Music plist/app paths and install detection."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_paths_and_installed_detection(self) -> None:
        self.assertFalse(
            mon_layout.apple_music_installed(self.kit.home, self.kit.layout)
        )
        self.assertEqual(
            mon_layout.apple_music_plist_path(self.kit.home, self.kit.layout),
            self.kit.home / "Library/LaunchAgents/local.listensmith.apple-music.plist",
        )
        self.assertEqual(
            mon_layout.apple_music_app_path(self.kit.home, self.kit.layout),
            self.kit.home / "Applications/Listensmith Apple Music.app",
        )
        _install_apple_music_plist(self.kit)
        self.assertTrue(
            mon_layout.apple_music_installed(self.kit.home, self.kit.layout)
        )


class AppleMusicParseTest(unittest.TestCase):
    """``mon_apple_music.parse_status_json`` validates standard C-status JSON."""

    def test_parses_healthy_and_problem_reports(self) -> None:
        raw = _c_status(exit_code=0, summary="healthy")
        report, error = mon_apple_music.parse_status_json(raw.encode("utf-8"), 0)
        self.assertIsNone(error)
        assert report is not None
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.summary, "healthy")

        degraded = _c_status(
            exit_code=1,
            summary="automation denied",
            reasons=[
                {"kind": "needs attention", "text": "slow", "timed_out": True},
                {"kind": "needs attention", "text": "automation permission denied"},
                {"kind": "needs attention", "text": "   "},
            ],
        )
        report, error = mon_apple_music.parse_status_json(degraded, 1)
        self.assertIsNone(error)
        assert report is not None
        self.assertEqual(report.detail, "automation permission denied")

    def test_falls_back_to_summary_or_unhealthy_when_no_reason_text(self) -> None:
        no_reasons = json.dumps(
            {
                "format": 1,
                "tool": "apple-music",
                "exit_code": 2,
                "summary": "not installed",
            }
        )
        report, error = mon_apple_music.parse_status_json(no_reasons, 2)
        self.assertIsNone(error)
        assert report is not None
        self.assertEqual(report.detail, "not installed")

        empty_summary = json.dumps(
            {
                "format": 1,
                "tool": "apple-music",
                "exit_code": 1,
                "summary": "",
                "reasons": [],
            }
        )
        report, error = mon_apple_music.parse_status_json(empty_summary, 1)
        self.assertIsNone(error)
        assert report is not None
        self.assertEqual(report.summary, "healthy")
        self.assertEqual(report.detail, "unhealthy")

    def test_rejects_malformed_or_mismatched_payloads(self) -> None:
        cases: list[tuple[bytes | str, int, str]] = [
            (b"\xff\xfe", 1, "not valid JSON"),
            ("{bad", 1, "not valid JSON"),
            ("[]", 1, "not a JSON object"),
            (
                json.dumps({"format": 2, "tool": "apple-music", "exit_code": 0}),
                0,
                "format",
            ),
            (json.dumps({"format": 1, "tool": "relay", "exit_code": 0}), 0, "relay"),
            (
                json.dumps({"format": 1, "tool": "apple-music", "exit_code": 2}),
                1,
                "disagrees",
            ),
            (
                json.dumps({"format": 1, "tool": "apple-music", "exit_code": 9}),
                9,
                "unexpected status exit code",
            ),
        ]
        for raw, code, expected in cases:
            with self.subTest(expected=expected):
                report, error = mon_apple_music.parse_status_json(raw, code)
                self.assertIsNone(report)
                assert error is not None
                self.assertIn(expected, error)


class AppleMusicStatusTest(unittest.TestCase):
    """``mon_status.gather_status`` checks Apple Music only when its plist exists."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()

    def _run_with_adapter(self, handler: RunFn) -> app_host.Host:
        """Return a Host whose ``run`` intercepts ``apple-music status --json``."""
        base_run = self.kit.host.run

        def wrapped(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if len(argv) >= 3 and argv[2] == "apple-music":
                return handler(argv, cwd=cwd, timeout=timeout)
            return base_run(argv, cwd=cwd, timeout=timeout)

        return dataclasses.replace(self.kit.host, run=wrapped)

    def test_absent_plist_is_quiet(self) -> None:
        report = mon_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 0)
        self.assertNotIn("apple-music", dict(report.rows))

    def test_missing_settings_skips_apple_music_check(self) -> None:
        _install_apple_music_plist(self.kit)
        self.kit.paths.settings_file.unlink()
        report = mon_status.gather_status(self.kit.host, self.kit.layout)
        self.assertNotIn("apple-music", dict(report.rows))

    def test_healthy_needs_attention_cannot_judge_and_slow(self) -> None:
        _install_apple_music_plist(self.kit)

        host_ok = self._run_with_adapter(
            lambda argv, *, cwd, timeout: fx.done(argv, 0, out=_c_status(exit_code=0))
        )
        ok_report = mon_status.gather_status(host_ok, self.kit.layout)
        self.assertEqual(ok_report.exit_code, 0)
        self.assertEqual(dict(ok_report.rows)["apple-music"], "ok")

        host_attn = self._run_with_adapter(
            lambda argv, *, cwd, timeout: fx.done(
                argv,
                1,
                out=_c_status(
                    exit_code=1,
                    summary="automation denied",
                    reasons=[{"kind": "needs attention", "text": "automation denied"}],
                ),
            )
        )
        attn_report = mon_status.gather_status(host_attn, self.kit.layout)
        self.assertEqual(attn_report.exit_code, 1)
        self.assertEqual(dict(attn_report.rows)["apple-music"], "needs attention")

        host_cj = self._run_with_adapter(
            lambda argv, *, cwd, timeout: fx.done(
                argv, 2, out=_c_status(exit_code=2, summary="not installed")
            )
        )
        cj_report = mon_status.gather_status(host_cj, self.kit.layout)
        self.assertEqual(cj_report.exit_code, 2)
        self.assertEqual(dict(cj_report.rows)["apple-music"], "cannot judge")

        host_slow = self._run_with_adapter(
            lambda argv, *, cwd, timeout: fx.done(
                argv, 75, out=_c_status(exit_code=75, summary="timed out")
            )
        )
        slow_report = mon_status.gather_status(host_slow, self.kit.layout)
        self.assertEqual(slow_report.exit_code, 75)
        self.assertEqual(dict(slow_report.rows)["apple-music"], "timed out")

    def test_timeout_oserror_and_unreadable_output(self) -> None:
        _install_apple_music_plist(self.kit)

        def raise_timeout(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(list(argv), 1.0)

        t_report = mon_status.gather_status(
            self._run_with_adapter(raise_timeout), self.kit.layout
        )
        self.assertEqual(t_report.exit_code, 75)
        self.assertEqual(dict(t_report.rows)["apple-music"], "timed out")

        def raise_oserror(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del argv, cwd, timeout
            raise OSError("missing binary")

        os_report = mon_status.gather_status(
            self._run_with_adapter(raise_oserror), self.kit.layout
        )
        self.assertEqual(os_report.exit_code, 2)
        self.assertEqual(dict(os_report.rows)["apple-music"], "unchecked")

        bad_report = mon_status.gather_status(
            self._run_with_adapter(
                lambda argv, *, cwd, timeout: fx.done(argv, 1, out="{bad")
            ),
            self.kit.layout,
        )
        self.assertEqual(bad_report.exit_code, 2)
        self.assertEqual(dict(bad_report.rows)["apple-music"], "unreadable")


class AppleMusicDoctorAndAckTest(unittest.TestCase):
    """``mon_doctor`` and ``mon_ack`` include Apple Music only when installed."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()

    def test_doctor_checks_all_apple_music_outcomes(self) -> None:
        _install_apple_music_plist(self.kit)

        ok = mon_doctor.doctor_checks(
            self.kit.home,
            layout=self.kit.layout,
            run_status=lambda argv, _t: _completed_bytes(
                argv, 0, _c_status(exit_code=0).encode("utf-8")
            ),
        )
        self.assertEqual({c.name: c.status for c in ok}["apple-music"], "pass")

        warn = mon_doctor.doctor_checks(
            self.kit.home,
            layout=self.kit.layout,
            run_status=lambda argv, _t: _completed_bytes(
                argv,
                1,
                _c_status(exit_code=1, summary="automation denied").encode("utf-8"),
            ),
        )
        self.assertEqual({c.name: c.status for c in warn}["apple-music"], "warning")

        slow = mon_doctor.doctor_checks(
            self.kit.home,
            layout=self.kit.layout,
            run_status=lambda argv, _t: _completed_bytes(
                argv, 75, _c_status(exit_code=75, summary="slow").encode("utf-8")
            ),
        )
        self.assertEqual({c.name: c.status for c in slow}["apple-music"], "warning")

        bad_json = mon_doctor.doctor_checks(
            self.kit.home,
            layout=self.kit.layout,
            run_status=lambda argv, _t: _completed_bytes(argv, 1, b"{bad"),
        )
        self.assertEqual({c.name: c.status for c in bad_json}["apple-music"], "fail")

        def raise_timeout(
            argv: Sequence[str], _t: float
        ) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.TimeoutExpired(list(argv), 1.0)

        timed = mon_doctor.doctor_checks(
            self.kit.home, layout=self.kit.layout, run_status=raise_timeout
        )
        self.assertEqual({c.name: c.status for c in timed}["apple-music"], "warning")

        def raise_oserror(
            _argv: Sequence[str], _t: float
        ) -> subprocess.CompletedProcess[bytes]:
            raise OSError("boom")

        failed = mon_doctor.doctor_checks(
            self.kit.home, layout=self.kit.layout, run_status=raise_oserror
        )
        self.assertEqual({c.name: c.status for c in failed}["apple-music"], "fail")

    def test_doctor_warns_when_python_or_listensmith_missing(self) -> None:
        _install_apple_music_plist(self.kit)
        self.kit.write_settings(python=str(self.kit.home / "missing-python"))
        checks = mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        by_name = {c.name: c for c in checks}
        self.assertEqual(by_name["apple-music"].status, "warning")
        self.assertIn("missing", by_name["apple-music"].message)

    def test_ack_gates_apple_music_on_plist_and_records_c_status_causes(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(list=False, tool="apple-music", all=False, json=False)
        code = mon_ack.run_ack(args, self.kit.home, out, err, layout=self.kit.layout)
        self.assertEqual(code, 2)
        self.assertIn("apple-music adapter is not installed", err.getvalue())

        _install_apple_music_plist(self.kit)
        payload = _c_status(
            exit_code=1,
            summary="automation denied",
            reasons=[
                {
                    "kind": "needs attention",
                    "text": "automation denied",
                    "cause": "automation-denied",
                }
            ],
        ).encode("utf-8")
        out, err = io.StringIO(), io.StringIO()
        code = mon_ack.run_ack(
            args,
            self.kit.home,
            out,
            err,
            run_status=lambda argv, _t: _completed_bytes(argv, 1, payload),
            layout=self.kit.layout,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            mon_ack.load_acks(mon_ack.acks_path(self.kit.home)),
            {"apple-music": ["automation-denied"]},
        )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
