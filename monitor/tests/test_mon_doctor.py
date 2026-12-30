"""Tests for `mon_doctor`: preflight checks (`doctor`) and atomic updates (`configure`).

Exercises every check state (pass, warning, fail) for settings.json, python, listensmith,
scrobbler, and relay_url, plus `configure`'s merge, validation, atomic 0600 write, and
symlink / corrupt-JSON refusals.

Entry point assumptions: run through `test_monitor.py` or bare unittest.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

_TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS))

import _mon_fixtures as fx  # noqa: E402 - puts monitor and src/ on sys.path
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_doctor  # noqa: E402 - the subject


def _doctor_args(*, as_json: bool = False) -> argparse.Namespace:
    """Build a Namespace matching `monitor doctor`."""
    return argparse.Namespace(json=as_json)


def _configure_args(
    *,
    python: str | None = None,
    listensmith: str | None = None,
    scrobbler: str | None = None,
    clear_scrobbler: bool = False,
    relay_url: str | None = None,
) -> argparse.Namespace:
    """Build a Namespace matching `monitor configure`."""
    return argparse.Namespace(
        python=python,
        listensmith=listensmith,
        scrobbler=scrobbler,
        clear_scrobbler=clear_scrobbler,
        relay_url=relay_url,
    )


class DoctorChecksTest(unittest.TestCase):
    """`run_doctor` reports pass, warning, and fail across all five checks."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out = io.StringIO()
        self.err = io.StringIO()

    def test_healthy_settings_passes_text_and_json(self) -> None:
        self.kit.write_settings()
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 0)
        payload = json.loads(self.out.getvalue())
        self.assertTrue(payload["ok"])
        by_name = {item["name"]: item for item in payload["checks"]}
        self.assertEqual(
            set(by_name),
            {"settings", "python", "listensmith", "scrobbler", "relay_url"},
        )
        for item in payload["checks"]:
            self.assertEqual(item["status"], "pass")

    def test_text_output_formats_status_lines(self) -> None:
        self.kit.write_settings()
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=False), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 0)
        text = self.out.getvalue()
        self.assertIn("[PASS] settings:", text)
        self.assertIn("[PASS] python:", text)
        self.assertIn("[PASS] relay_url:", text)

    def test_missing_settings_fails(self) -> None:
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        payload = json.loads(self.out.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["checks"][0]["name"], "settings")
        self.assertEqual(payload["checks"][0]["status"], "fail")

    def test_symlink_settings_is_refused(self) -> None:
        target = self.kit.home / "elsewhere.json"
        atomic_write.replace_text(target, "{}")
        self.kit.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.kit.paths.settings_file.symlink_to(target)
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        payload = json.loads(self.out.getvalue())
        self.assertEqual(payload["checks"][0]["status"], "fail")
        self.assertIn("symbolic link", payload["checks"][0]["message"])

    def test_unreadable_settings_directory_fails(self) -> None:
        self.kit.paths.settings_file.mkdir(parents=True, exist_ok=True)
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        payload = json.loads(self.out.getvalue())
        self.assertEqual(payload["checks"][0]["status"], "fail")
        self.assertIn("cannot be read", payload["checks"][0]["message"])

    def test_invalid_json_and_wrong_format_fail(self) -> None:
        self.kit.write_settings_bytes(b"{not json")
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        self.assertIn("not a valid JSON object", self.out.getvalue())

        self.out = io.StringIO()
        self.kit.write_settings_bytes(b"[]")
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        self.assertIn("not a valid JSON object", self.out.getvalue())

        self.out = io.StringIO()
        self.kit.write_settings(format=True)
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        self.assertIn("format is not 1", self.out.getvalue())

    def test_relative_and_missing_paths_fail(self) -> None:
        self.kit.write_settings(
            python="relative/python",
            listensmith=str(self.kit.home / "missing.py"),
            scrobbler=123,
            relay_url="ftp://127.0.0.1:47832/",
        )
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        by_name = {c["name"]: c for c in json.loads(self.out.getvalue())["checks"]}
        self.assertEqual(by_name["python"]["status"], "fail")
        self.assertIn("absolute path", by_name["python"]["message"])
        self.assertEqual(by_name["listensmith"]["status"], "fail")
        self.assertIn("not found", by_name["listensmith"]["message"])
        self.assertEqual(by_name["scrobbler"]["status"], "fail")
        self.assertEqual(by_name["relay_url"]["status"], "fail")

    def test_relay_url_port_zero_is_rejected(self) -> None:
        self.assertIsNone(mon_doctor.parse_relay_url("http://127.0.0.1:0/"))
        check = mon_doctor.check_relay_url("http://127.0.0.1:0/")
        self.assertEqual(check.status, "fail")

    def test_optional_scrobbler_absent_passes(self) -> None:
        doc = self.kit.settings_document()
        del doc["scrobbler"]
        self.kit.write_settings_bytes(json.dumps(doc).encode())
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 0)
        by_name = {c["name"]: c for c in json.loads(self.out.getvalue())["checks"]}
        self.assertEqual(by_name["scrobbler"]["status"], "pass")
        self.assertIn("Optional", by_name["scrobbler"]["message"])

    def test_explicit_empty_scrobbler_fails(self) -> None:
        self.kit.write_settings(scrobbler="")
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        by_name = {c["name"]: c for c in json.loads(self.out.getvalue())["checks"]}
        self.assertEqual(by_name["scrobbler"]["status"], "fail")
        self.assertIn("absolute path", by_name["scrobbler"]["message"])

    def test_relay_url_without_port_warns_and_exits_zero(self) -> None:
        self.kit.write_settings(relay_url="http://127.0.0.1/")
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 0)
        payload = json.loads(self.out.getvalue())
        self.assertTrue(payload["ok"])
        by_name = {c["name"]: c for c in payload["checks"]}
        self.assertEqual(by_name["relay_url"]["status"], "warning")
        self.assertIn("explicit port", by_name["relay_url"]["message"])

    def test_relay_url_with_invalid_port_fails(self) -> None:
        self.kit.write_settings(relay_url="http://127.0.0.1:notaport/")
        code = mon_doctor.run_doctor(
            _doctor_args(as_json=True), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 1)
        by_name = {c["name"]: c for c in json.loads(self.out.getvalue())["checks"]}
        self.assertEqual(by_name["relay_url"]["status"], "fail")

    def test_parse_relay_url_normalizes_path_and_rejects_query_fragment_userinfo(
        self,
    ) -> None:
        self.assertEqual(
            mon_doctor.parse_relay_url("HTTP://127.0.0.1:47832"),
            ("http://127.0.0.1:47832/", True),
        )
        self.assertEqual(
            mon_doctor.parse_relay_url("https://192.0.2.10/live"),
            ("https://192.0.2.10/live/", False),
        )
        self.assertEqual(
            mon_doctor.parse_relay_url("https://192.0.2.10/live/"),
            ("https://192.0.2.10/live/", False),
        )
        for bad in (
            "http://127.0.0.1:47832/?x=1",
            "http://127.0.0.1:47832?",
            "http://127.0.0.1:47832/#frag",
            "http://127.0.0.1:47832#",
            "http://user@127.0.0.1:47832/",
            "http://user:pass@127.0.0.1:47832/",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(mon_doctor.parse_relay_url(bad))


class ConfigureTest(unittest.TestCase):
    """`run_configure` merges flags, validates, and writes atomically with mode 0600."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out = io.StringIO()
        self.err = io.StringIO()

    def test_requires_at_least_one_flag(self) -> None:
        code = mon_doctor.run_configure(
            _configure_args(), self.kit.home, self.out, self.err
        )
        self.assertEqual(code, 2)
        self.assertIn("at least one", self.err.getvalue())

    def test_creates_settings_from_scratch_with_mode_0600(self) -> None:
        code = mon_doctor.run_configure(
            _configure_args(
                python=str(self.kit.python),
                listensmith=str(self.kit.listensmith),
                scrobbler=str(self.kit.scrobbler),
                relay_url="http://127.0.0.1:47832",
            ),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 0)
        settings_path = self.kit.paths.settings_file
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["format"], 1)
        self.assertEqual(saved["python"], str(self.kit.python))
        self.assertEqual(saved["listensmith"], str(self.kit.listensmith))
        self.assertEqual(saved["scrobbler"], str(self.kit.scrobbler))
        self.assertEqual(saved["relay_url"], "http://127.0.0.1:47832/")
        if sys.platform != "win32":
            mode = stat.S_IMODE(os.lstat(settings_path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_merges_with_existing_and_clears_scrobbler(self) -> None:
        self.kit.write_settings()
        code = mon_doctor.run_configure(
            _configure_args(clear_scrobbler=True),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 0)
        saved = json.loads(self.kit.paths.settings_file.read_text(encoding="utf-8"))
        self.assertNotIn("scrobbler", saved)
        self.assertEqual(saved["python"], str(self.kit.python))
        self.assertEqual(saved["relay_url"], "http://127.0.0.1:47832/")

    def test_warns_when_relay_url_omits_port(self) -> None:
        self.kit.write_settings()
        code = mon_doctor.run_configure(
            _configure_args(relay_url="http://127.0.0.1"),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 0)
        self.assertIn("WARNING:", self.err.getvalue())
        saved = json.loads(self.kit.paths.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["relay_url"], "http://127.0.0.1/")

    def test_refuses_symlink_settings_file(self) -> None:
        target = self.kit.home / "target.json"
        atomic_write.replace_text(target, "{}")
        self.kit.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.kit.paths.settings_file.symlink_to(target)
        code = mon_doctor.run_configure(
            _configure_args(relay_url="http://127.0.0.1:47832/"),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", self.err.getvalue())

    def test_refuses_corrupt_or_unreadable_existing_settings(self) -> None:
        self.kit.write_settings_bytes(b"{broken")
        code = mon_doctor.run_configure(
            _configure_args(relay_url="http://127.0.0.1:47832/"),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 2)
        self.assertIn("not a valid JSON object", self.err.getvalue())

        self.err = io.StringIO()
        self.kit.paths.settings_file.unlink()
        self.kit.paths.settings_file.mkdir()
        code = mon_doctor.run_configure(
            _configure_args(relay_url="http://127.0.0.1:47832/"),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot be read", self.err.getvalue())

    def test_refuses_validation_failure_without_writing(self) -> None:
        code = mon_doctor.run_configure(
            _configure_args(python="relative/python"),
            self.kit.home,
            self.out,
            self.err,
        )
        self.assertEqual(code, 2)
        self.assertFalse(self.kit.paths.settings_file.exists())
        self.assertIn("ERROR: python:", self.err.getvalue())

    def test_check_settings_target_fails_on_symlink(self) -> None:
        target = self.kit.home / "target.json"
        atomic_write.replace_text(target, "{}")
        self.kit.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.kit.paths.settings_file.symlink_to(target)
        check = mon_doctor.check_settings_target(self.kit.paths.settings_file)
        self.assertEqual(check.status, "fail")
        self.assertIn("symbolic link", check.message)

    def test_veto_on_concurrent_symlink_swap_returns_2(self) -> None:
        self.kit.write_settings()
        with mock.patch.object(atomic_write, "replace_bytes", return_value=False):
            code = mon_doctor.run_configure(
                _configure_args(relay_url="http://127.0.0.1:47832/"),
                self.kit.home,
                self.out,
                self.err,
            )
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", self.err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
