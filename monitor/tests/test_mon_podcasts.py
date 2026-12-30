"""Tests for optional Apple Podcasts adapter integration in Monitor Python modules.

Exercises `mon_podcasts` status parsing/cause extraction, `mon_layout.podcasts_installed`,
`mon_ack` ack/unack for `podcasts` (both installed and uninstalled), `mon_status` optional
Podcasts health rows, and `mon_doctor` optional Podcasts checks.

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
import mon_podcasts  # noqa: E402 - the subject
import mon_status  # noqa: E402 - on sys.path once _mon_fixtures is imported


def _healthy_payload(**overrides: object) -> dict[str, object]:
    """Return a healthy Podcasts adapter status.json object with optional overrides."""
    payload: dict[str, object] = {
        "status_file_present": True,
        "running": True,
        "access_state": "ok",
        "db_found": True,
        "queue_depth": 0,
        "refused_count": 0,
        "skipped_rows": 0,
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


def _write_podcasts_files(
    kit: fx.Kit,
    *,
    write_plist: bool = True,
    status_payload: dict[str, object] | str | None = None,
) -> None:
    """Create fake Podcasts adapter plist and/or status.json under `kit.home`."""
    if write_plist:
        plist = mon_layout.podcasts_plist_path(kit.home, kit.layout)
        plist.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(plist, "<plist/>")
    if status_payload is not None:
        status_file = mon_layout.podcasts_status_path(kit.home, kit.layout)
        status_file.parent.mkdir(parents=True, exist_ok=True)
        text = (
            status_payload
            if isinstance(status_payload, str)
            else json.dumps(status_payload)
        )
        atomic_write.replace_text(status_file, text)


class PodcastsLayoutTest(unittest.TestCase):
    """`mon_layout.podcasts_installed` detects plist and derives app bundle path."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_uninstalled_by_default(self) -> None:
        self.assertFalse(mon_layout.podcasts_installed(self.kit.home, self.kit.layout))

    def test_installed_when_plist_exists(self) -> None:
        _write_podcasts_files(self.kit, write_plist=True, status_payload=None)
        self.assertTrue(mon_layout.podcasts_installed(self.kit.home, self.kit.layout))

    def test_uninstalled_when_only_preserved_status_file_exists(self) -> None:
        _write_podcasts_files(
            self.kit, write_plist=False, status_payload=_healthy_payload()
        )
        self.assertFalse(mon_layout.podcasts_installed(self.kit.home, self.kit.layout))

    def test_podcasts_app_bundle_path(self) -> None:
        self.assertEqual(
            mon_layout.podcasts_app_bundle_path(self.kit.home, self.kit.layout),
            self.kit.home / "Applications" / "Listensmith Podcasts.app",
        )


class PodcastsStatusEvaluationTest(unittest.TestCase):
    """`mon_podcasts` maps denied FDA, missing DB, refused plays, and errors."""

    def test_healthy_payload_has_no_problems(self) -> None:
        self.assertEqual(mon_podcasts.evaluate_status(_healthy_payload()), [])

    def test_surfaces_fda_denied_without_duplicate_missing_db(self) -> None:
        problems = mon_podcasts.evaluate_status(
            _healthy_payload(
                running=False,
                access_state="denied",
                db_found=False,
                refused_count=3,
                last_error="store refused 5m ago",
            ),
            steady_fn=mon_ack.steady_cause,
        )
        causes = [cause for _text, cause in problems]
        self.assertEqual(
            causes,
            [
                "not running",
                "Podcasts Full Disk Access is denied",
                "refused plays",
                "last error: store refused",
            ],
        )

    def test_surfaces_missing_database_when_not_denied(self) -> None:
        for overrides in (
            {"access_state": "missing", "db_found": False},
            {"access_state": "ok", "db_found": False},
            {"access_state": "ok", "db_found": None},
            {"access_state": "ok", "db_found": 1},
        ):
            with self.subTest(overrides=overrides):
                problems = mon_podcasts.evaluate_status(_healthy_payload(**overrides))
                self.assertEqual(
                    problems,
                    [
                        (
                            "Apple Podcasts database not found",
                            "Apple Podcasts database not found",
                        )
                    ],
                )

    def test_treats_non_true_running_as_not_running(self) -> None:
        for bad_running in (False, None, "true", 1):
            with self.subTest(running=bad_running):
                problems = mon_podcasts.evaluate_status(
                    _healthy_payload(running=bad_running)
                )
                self.assertEqual(
                    problems,
                    [("Podcasts adapter is not running", "not running")],
                )

    def test_extract_causes_handles_healthy_and_problems(self) -> None:
        self.assertIsNone(
            mon_podcasts.extract_podcasts_causes(
                _healthy_payload(), 0, mon_ack.steady_cause
            )
        )
        self.assertEqual(
            mon_podcasts.extract_podcasts_causes(
                _healthy_payload(
                    access_state="denied", db_found=False, refused_count=1
                ),
                1,
                mon_ack.steady_cause,
            ),
            ["Podcasts Full Disk Access is denied", "refused plays"],
        )
        self.assertEqual(
            mon_podcasts.extract_podcasts_causes(
                _healthy_payload(), 1, mon_ack.steady_cause
            ),
            ["unhealthy"],
        )

    def test_extract_causes_handles_missing_unreadable_and_invalid(self) -> None:
        self.assertEqual(
            mon_podcasts.extract_podcasts_causes(
                {"status_file_present": False, "error": "status file not found"},
                2,
                mon_ack.steady_cause,
            ),
            ["status file not found"],
        )
        self.assertEqual(
            mon_podcasts.extract_podcasts_causes(
                {"status_file_present": True, "error": "corrupt"},
                1,
                mon_ack.steady_cause,
            ),
            ["status file unreadable"],
        )
        with self.assertRaises(ValueError):
            mon_podcasts.extract_podcasts_causes(
                {"unexpected": True}, 1, mon_ack.steady_cause
            )
        with self.assertRaises(ValueError):
            mon_podcasts.extract_podcasts_causes(
                _healthy_payload(), 2, mon_ack.steady_cause
            )

    def test_read_status_file_handles_missing_symlink_oserror_and_bad_json(
        self,
    ) -> None:
        kit = fx.make_kit(self)
        status_file = mon_layout.podcasts_status_path(kit.home, kit.layout)

        data, err = mon_podcasts.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertEqual(err, "missing")

        status_file.parent.mkdir(parents=True, exist_ok=True)
        target = kit.home / "elsewhere.json"
        atomic_write.replace_text(target, "{}")
        status_file.symlink_to(target)
        data, err = mon_podcasts.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("symbolic link", err or "")
        status_file.unlink()

        status_file.mkdir()
        data, err = mon_podcasts.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIsNotNone(err)
        status_file.rmdir()

        atomic_write.replace_text(status_file, "not-json")
        data, err = mon_podcasts.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("not valid JSON", err or "")

        atomic_write.replace_text(status_file, "[]")
        data, err = mon_podcasts.read_status_file(status_file)
        self.assertIsNone(data)
        self.assertIn("JSON object", err or "")


class PodcastsAckIntegrationTest(unittest.TestCase):
    """`mon_ack` supports `podcasts` when installed and stays quiet when absent."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()
        self.out = io.StringIO()
        self.err = io.StringIO()

    def test_podcasts_in_tools(self) -> None:
        self.assertIn("podcasts", mon_ack.TOOLS)

    def test_ack_tool_podcasts_refused_when_not_installed(self) -> None:
        code = mon_ack.run_ack(
            _ack_args(tool="podcasts"),
            self.kit.home,
            self.out,
            self.err,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 2)
        self.assertIn("not installed", self.err.getvalue())

    def test_ack_all_skips_podcasts_when_not_installed(self) -> None:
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
        self.assertNotIn("podcasts", called)

    def test_ack_and_unack_podcasts_when_installed(self) -> None:
        _write_podcasts_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(
                access_state="denied", db_found=False, refused_count=2
            ),
        )

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            payload = json.dumps(
                _healthy_payload(access_state="denied", db_found=False, refused_count=2)
            ).encode("utf-8")
            return subprocess.CompletedProcess(
                list(argv), 1, stdout=payload, stderr=b""
            )

        code = mon_ack.run_ack(
            _ack_args(tool="podcasts", as_json=True),
            self.kit.home,
            self.out,
            self.err,
            run_status=fake_run,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 0)
        result = json.loads(self.out.getvalue())
        self.assertEqual(
            result["acknowledged"]["podcasts"],
            ["Podcasts Full Disk Access is denied", "refused plays"],
        )

        out2 = io.StringIO()
        code2 = mon_ack.run_unack(
            _unack_args(tool="podcasts"), self.kit.home, out2, self.err
        )
        self.assertEqual(code2, 0)
        self.assertIn("cleared acknowledgment for podcasts", out2.getvalue())

    def test_ack_podcasts_bad_payload_reports_error(self) -> None:
        _write_podcasts_files(self.kit, write_plist=True, status_payload=None)

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(
                list(argv), 1, stdout=b'{"weird": 1}', stderr=b""
            )

        code = mon_ack.run_ack(
            _ack_args(tool="podcasts"),
            self.kit.home,
            self.out,
            self.err,
            run_status=fake_run,
            layout=self.kit.layout,
        )
        self.assertEqual(code, 1)
        self.assertIn("ERROR: podcasts:", self.err.getvalue())


class PodcastsStatusAndDoctorTest(unittest.TestCase):
    """`mon_status` and `mon_doctor` stay quiet when absent and surface issues when installed."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()

    def test_doctor_quiet_when_podcasts_not_installed(self) -> None:
        checks = mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        self.assertNotIn("podcasts", {check.name for check in checks})

    def test_doctor_reports_podcasts_states_when_installed(self) -> None:
        # Missing status file -> warning
        _write_podcasts_files(self.kit, write_plist=True, status_payload=None)
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["podcasts"].status, "warning")
        self.assertIn("not found", by_name["podcasts"].message)

        # Healthy -> pass
        _write_podcasts_files(
            self.kit, write_plist=True, status_payload=_healthy_payload()
        )
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["podcasts"].status, "pass")

        # Denied FDA -> warning
        _write_podcasts_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(access_state="denied", db_found=False),
        )
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["podcasts"].status, "warning")
        self.assertIn(
            "Podcasts Full Disk Access is denied", by_name["podcasts"].message
        )

        # Corrupt JSON -> fail
        _write_podcasts_files(self.kit, write_plist=True, status_payload="{bad")
        by_name = {
            c.name: c
            for c in mon_doctor.doctor_checks(self.kit.home, layout=self.kit.layout)
        }
        self.assertEqual(by_name["podcasts"].status, "fail")

    def test_mon_status_check_podcasts_covers_all_states(self) -> None:
        import store_report

        # Uninstalled -> adds nothing
        found = store_report.Found()
        mon_status.check_podcasts(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [])
        self.assertEqual(found.reasons, [])

        # Installed, missing status file -> cannot judge
        _write_podcasts_files(self.kit, write_plist=True, status_payload=None)
        found = store_report.Found()
        mon_status.check_podcasts(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("podcasts", "status file missing")])
        self.assertEqual(len(found.reasons), 1)

        # Installed, healthy -> ok
        _write_podcasts_files(
            self.kit, write_plist=True, status_payload=_healthy_payload()
        )
        found = store_report.Found()
        mon_status.check_podcasts(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("podcasts", "ok")])
        self.assertEqual(found.reasons, [])

        # Installed, degraded -> needs attention
        _write_podcasts_files(
            self.kit,
            write_plist=True,
            status_payload=_healthy_payload(
                access_state="denied", db_found=False, refused_count=1
            ),
        )
        found = store_report.Found()
        mon_status.check_podcasts(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("podcasts", "needs attention")])
        self.assertEqual(len(found.reasons), 1)
        self.assertIn("Podcasts Full Disk Access is denied", found.reasons[0].text)

        # Installed, corrupt -> unreadable
        _write_podcasts_files(self.kit, write_plist=True, status_payload="not-json")
        found = store_report.Found()
        mon_status.check_podcasts(found, self.kit.home, self.kit.layout)
        self.assertEqual(found.rows, [("podcasts", "unreadable")])
        self.assertEqual(len(found.reasons), 1)


if __name__ == "__main__":  # pragma: no cover - direct run
    unittest.main()
