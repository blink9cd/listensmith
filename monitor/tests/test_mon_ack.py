"""Tests for `mon_ack`: shared acknowledgment file, signature extraction, ack and unack.

Exercises `steady_cause` parity with Swift `Cause.steady`, `extract_causes` for
causes/cause/text/summary/late/healthy reports, atomic 0600 persistence, symlink and
corrupt-file refusals, `run_ack` (`--list`, `--tool`, `--all`, `--json`), and `run_unack`.

Entry point assumptions: run through `test_monitor.py` or bare unittest.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(_TESTS))

import _mon_fixtures as fx  # noqa: E402 - puts monitor and src/ on sys.path
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_ack  # noqa: E402 - the subject


def _ack_args(
    *,
    list_acks: bool = False,
    tool: str | None = None,
    all_tools: bool = False,
    as_json: bool = False,
) -> argparse.Namespace:
    """Build a Namespace matching `monitor ack`."""
    return argparse.Namespace(list=list_acks, tool=tool, all=all_tools, json=as_json)


def _unack_args(
    *, tool: str | None = None, all_tools: bool = False
) -> argparse.Namespace:
    """Build a Namespace matching `monitor unack`."""
    return argparse.Namespace(tool=tool, all=all_tools)


def _status_json(
    tool: str,
    *,
    exit_code: int = 0,
    summary: str = "healthy",
    reasons: list[dict[str, object]] | None = None,
) -> bytes:
    """Build a C-status JSON payload."""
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
    ).encode("utf-8")


def _completed(
    argv: Sequence[str], code: int, stdout: bytes = b"", stderr: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    """Build a CompletedProcess[bytes] for fake status runs."""
    return subprocess.CompletedProcess(list(argv), code, stdout, stderr)


def _problem_status(tool: str, text: str, cause: str) -> bytes:
    """Build a single-cause needs-attention C-status payload."""
    reason: dict[str, object] = {
        "kind": "needs attention",
        "text": text,
        "cause": cause,
    }
    return _status_json(tool, exit_code=1, summary=text, reasons=[reason])


class SteadyCauseAndSignatureTest(unittest.TestCase):
    """`steady_cause` and `extract_causes` match MonitorCore's Swift logic."""

    def test_steady_cause_strips_ages_and_read_at_timestamps(self) -> None:
        self.assertEqual(
            mon_ack.steady_cause("As of 3:30 PM: export is 36 hours ago"),
            "export is",
        )
        self.assertEqual(
            mon_ack.steady_cause("daemon silent for 3 days (3 h 5 min)"),
            "daemon silent",
        )
        self.assertEqual(
            mon_ack.steady_cause("failed in 12 seconds, as of 2:15 PM"),
            "failed in",
        )
        self.assertEqual(
            mon_ack.steady_cause("bucket 3d exit code 42"),
            "bucket 3d exit code 42",
        )

    def test_extract_causes_returns_none_for_healthy_and_timeout(self) -> None:
        healthy = json.loads(_status_json("relay", exit_code=0))
        self.assertIsNone(mon_ack.extract_causes(healthy, "relay", 0))
        late = json.loads(_status_json("relay", exit_code=75, summary="timed out"))
        self.assertIsNone(mon_ack.extract_causes(late, "relay", 75))

    def test_extract_causes_prefers_causes_then_cause_then_steady_text(self) -> None:
        report = json.loads(
            _status_json(
                "linernotes",
                exit_code=1,
                summary="2 failed lookups",
                reasons=[
                    {"kind": "needs attention", "text": "slow", "timed_out": True},
                    {
                        "kind": "needs attention",
                        "text": "2 failed lookups",
                        "causes": ["artist:b; retry", "artist:a"],
                    },
                    {
                        "kind": "needs attention",
                        "text": "watch failed 5 minutes ago",
                        "cause": "watch-failed",
                    },
                    {
                        "kind": "needs attention",
                        "text": "cache stale for 2 hours",
                    },
                ],
            )
        )
        causes = mon_ack.extract_causes(report, "linernotes", 1)
        self.assertEqual(
            causes, ["artist:a", "artist:b; retry", "cache stale", "watch-failed"]
        )

    def test_extract_causes_falls_back_to_summary_when_no_reasons(self) -> None:
        report = json.loads(
            _status_json("store", exit_code=2, summary="not installed", reasons=[])
        )
        self.assertEqual(mon_ack.extract_causes(report, "store", 2), ["not installed"])
        no_reasons_key: dict[str, object] = {
            "format": 1,
            "tool": "store",
            "exit_code": 2,
            "summary": "not installed",
        }
        self.assertEqual(
            mon_ack.extract_causes(no_reasons_key, "store", 2), ["not installed"]
        )
        stripped_empty = json.loads(
            _status_json(
                "store",
                exit_code=1,
                summary="export overdue",
                reasons=[
                    {"kind": "needs attention", "text": "3 hours ago"},
                    {"kind": "needs attention"},
                ],
            )
        )
        self.assertEqual(
            mon_ack.extract_causes(stripped_empty, "store", 1), ["export overdue"]
        )
        empty_all: dict[str, object] = {
            "format": 1,
            "tool": "store",
            "exit_code": 1,
            "summary": "",
            "reasons": [],
        }
        with self.assertRaises(mon_ack.AckError):
            mon_ack.extract_causes(empty_all, "store", 1)

    def test_extract_causes_rejects_bad_format_tool_or_exit(self) -> None:
        bad_format = {"format": 2, "tool": "relay", "exit_code": 1}
        with self.assertRaises(mon_ack.AckError):
            mon_ack.extract_causes(bad_format, "relay", 1)
        wrong_tool = {"format": 1, "tool": "store", "exit_code": 1}
        with self.assertRaises(mon_ack.AckError):
            mon_ack.extract_causes(wrong_tool, "relay", 1)
        wrong_exit = {"format": 1, "tool": "relay", "exit_code": 2}
        with self.assertRaises(mon_ack.AckError):
            mon_ack.extract_causes(wrong_exit, "relay", 1)
        bad_code = {"format": 1, "tool": "relay", "exit_code": 9}
        with self.assertRaises(mon_ack.AckError):
            mon_ack.extract_causes(bad_code, "relay", 9)


class AckFileStorageTest(unittest.TestCase):
    """`load_acks` and `save_acks` enforce schema, atomic 0600 writes, and no symlinks."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.acks_file = mon_ack.acks_path(self.kit.home)

    def test_missing_file_loads_empty(self) -> None:
        self.assertEqual(mon_ack.load_acks(self.acks_file), {})

    def test_save_and_reload_round_trips_with_mode_0600(self) -> None:
        mon_ack.save_acks(
            self.acks_file, {"relay": ["agent not loaded; retry pending", "alpha"]}
        )
        self.assertEqual(
            mon_ack.load_acks(self.acks_file),
            {"relay": ["agent not loaded; retry pending", "alpha"]},
        )
        raw = json.loads(self.acks_file.read_text(encoding="utf-8"))
        self.assertEqual(
            raw,
            {
                "format": 1,
                "acks": {"relay": ["agent not loaded; retry pending", "alpha"]},
            },
        )
        if sys.platform != "win32":
            mode = stat.S_IMODE(os.lstat(self.acks_file).st_mode)
            self.assertEqual(mode, 0o600)

    def test_loads_legacy_string_and_deduplicated_array_acks_file(self) -> None:
        self.acks_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            self.acks_file,
            json.dumps(
                {
                    "format": 1,
                    "acks": {
                        "relay": "beta; alpha; alpha",
                        "store": ["z", "a", "a"],
                    },
                }
            ),
        )
        self.assertEqual(
            mon_ack.load_acks(self.acks_file),
            {"relay": ["alpha", "beta"], "store": ["a", "z"]},
        )

    def test_save_acks_rejects_unknown_tool_and_empty_causes(self) -> None:
        with self.assertRaises(mon_ack.AckError):
            mon_ack.save_acks(self.acks_file, {"unknown": ["err"]})
        with self.assertRaises(mon_ack.AckError):
            mon_ack.save_acks(self.acks_file, {"relay": []})
        with self.assertRaises(mon_ack.AckError):
            mon_ack.save_acks(self.acks_file, {"relay": [""]})

    def test_symlink_is_refused_on_load_and_save(self) -> None:
        target = self.kit.home / "target.json"
        atomic_write.replace_text(target, '{"format": 1, "acks": {}}')
        self.acks_file.parent.mkdir(parents=True, exist_ok=True)
        self.acks_file.symlink_to(target)
        with self.assertRaises(mon_ack.AckError):
            mon_ack.load_acks(self.acks_file)
        with self.assertRaises(mon_ack.AckError):
            mon_ack.save_acks(self.acks_file, {"relay": ["down"]})

    def test_corrupt_or_invalid_schema_raises_ack_error(self) -> None:
        self.acks_file.parent.mkdir(parents=True, exist_ok=True)
        for bad in [
            b"{bad",
            b"[]",
            b'{"format": 2, "acks": {}}',
            b'{"format": 1, "acks": []}',
            b'{"format": 1, "acks": {"unknown": ["x"]}}',
            b'{"format": 1, "acks": {"relay": ""}}',
            b'{"format": 1, "acks": {"relay": "; "}}',
            b'{"format": 1, "acks": {"relay": []}}',
            b'{"format": 1, "acks": {"relay": [""]}}',
            b'{"format": 1, "acks": {"relay": [123]}}',
            b'{"format": 1, "acks": {"relay": 123}}',
        ]:
            self.acks_file.write_bytes(bad)
            with self.assertRaises(mon_ack.AckError):
                mon_ack.load_acks(self.acks_file)

    def test_directory_at_acks_path_raises_ack_error(self) -> None:
        self.acks_file.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(mon_ack.AckError):
            mon_ack.load_acks(self.acks_file)

    def test_save_acks_raises_when_before_rename_vetoes(self) -> None:
        with mock.patch.object(atomic_write, "replace_bytes", return_value=False):
            with self.assertRaises(mon_ack.AckError):
                mon_ack.save_acks(self.acks_file, {"relay": ["down"]})


class RunAckAndUnackTest(unittest.TestCase):
    """`run_ack` and `run_unack` CLI handlers."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_settings()
        self.out = io.StringIO()
        self.err = io.StringIO()

    def _ack(
        self,
        args: argparse.Namespace,
        run_status: mon_ack.StatusRunner | None = None,
    ) -> int:
        """Reset streams and invoke `mon_ack.run_ack`."""
        self.out = io.StringIO()
        self.err = io.StringIO()
        if run_status is None:
            return mon_ack.run_ack(args, self.kit.home, self.out, self.err)
        return mon_ack.run_ack(
            args, self.kit.home, self.out, self.err, run_status=run_status
        )

    def _unack(self, args: argparse.Namespace) -> int:
        """Reset streams and invoke `mon_ack.run_unack`."""
        self.out = io.StringIO()
        self.err = io.StringIO()
        return mon_ack.run_unack(args, self.kit.home, self.out, self.err)

    def test_list_empty_and_populated_text_and_json(self) -> None:
        self.assertEqual(self._ack(_ack_args(list_acks=True)), 0)
        self.assertIn("no acknowledged problems", self.out.getvalue())

        mon_ack.save_acks(
            mon_ack.acks_path(self.kit.home), {"relay": ["agent not loaded"]}
        )
        self.assertEqual(self._ack(_ack_args(list_acks=True)), 0)
        self.assertIn("relay: agent not loaded", self.out.getvalue())

        self.assertEqual(self._ack(_ack_args(list_acks=True, as_json=True)), 0)
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {"format": 1, "acks": {"relay": ["agent not loaded"]}},
        )

    def test_ack_single_tool_writes_signature(self) -> None:
        payload = _problem_status("relay", "agent missing", "agent-missing")
        code = self._ack(
            _ack_args(tool="relay"), lambda argv, _t: _completed(argv, 1, payload)
        )
        self.assertEqual(code, 0)
        self.assertIn("acknowledged relay: agent-missing", self.out.getvalue())
        self.assertEqual(
            mon_ack.load_acks(mon_ack.acks_path(self.kit.home)),
            {"relay": ["agent-missing"]},
        )

    def test_ack_healthy_tool_reports_nothing_to_acknowledge(self) -> None:
        code = self._ack(
            _ack_args(tool="store"),
            lambda argv, _t: _completed(argv, 0, _status_json("store")),
        )
        self.assertEqual(code, 0)
        self.assertIn("nothing to acknowledge", self.out.getvalue())
        self.assertFalse(mon_ack.acks_path(self.kit.home).exists())

    def test_ack_all_acknowledges_failing_and_skips_healthy_and_missing_scrobbler(
        self,
    ) -> None:
        doc = self.kit.settings_document()
        del doc["scrobbler"]
        self.kit.write_settings_bytes(json.dumps(doc).encode())

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            tool = argv[2]
            if tool == "store":
                return _completed(
                    argv, 1, _problem_status("store", "export stale", "export-stale")
                )
            return _completed(argv, 0, _status_json(tool, exit_code=0))

        self.assertEqual(
            self._ack(_ack_args(all_tools=True, as_json=True), fake_run), 0
        )
        payload = json.loads(self.out.getvalue())
        self.assertEqual(payload["acknowledged"], {"store": ["export-stale"]})
        self.assertEqual(payload["skipped"], ["relay", "linernotes"])

    def test_ack_configured_scrobbler_invokes_scrobbler_script(self) -> None:
        seen_argv: list[list[str]] = []
        payload = _problem_status("scrobbler", "queue stuck", "queue-stuck")

        def fake_run(
            argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            seen_argv.append(list(argv))
            return _completed(argv, 1, payload)

        self.assertEqual(self._ack(_ack_args(tool="scrobbler"), fake_run), 0)
        self.assertEqual(
            seen_argv[0],
            [str(self.kit.python), str(self.kit.scrobbler), "status", "--json"],
        )

    def test_ack_scrobbler_when_unconfigured_returns_2(self) -> None:
        doc = self.kit.settings_document()
        del doc["scrobbler"]
        self.kit.write_settings_bytes(json.dumps(doc).encode())
        self.assertEqual(self._ack(_ack_args(tool="scrobbler")), 2)
        self.assertIn("scrobbler is not configured", self.err.getvalue())

    def test_ack_handles_status_command_failure_and_bad_json(self) -> None:
        def fail_start(
            _argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[bytes]:
            raise OSError("spawn failed")

        self.assertEqual(self._ack(_ack_args(tool="relay"), fail_start), 1)
        self.assertIn("ERROR: relay:", self.err.getvalue())

        self.assertEqual(
            self._ack(
                _ack_args(tool="relay"), lambda argv, _t: _completed(argv, 1, b"bad")
            ),
            1,
        )
        self.assertIn("ERROR: relay:", self.err.getvalue())

        self.assertEqual(
            self._ack(
                _ack_args(tool="relay"), lambda argv, _t: _completed(argv, 1, b"[]")
            ),
            1,
        )
        self.assertIn("not a JSON object", self.err.getvalue())

    def test_ack_refuses_missing_settings_or_corrupt_acks(self) -> None:
        self.kit.write_settings_bytes(b"{bad")
        self.assertEqual(self._ack(_ack_args(tool="relay")), 2)
        self.assertIn("settings.json is invalid", self.err.getvalue())

        self.kit.paths.settings_file.unlink()
        self.assertEqual(self._ack(_ack_args(tool="relay")), 2)
        self.assertIn("ERROR:", self.err.getvalue())

        acks_file = mon_ack.acks_path(self.kit.home)
        acks_file.parent.mkdir(parents=True, exist_ok=True)
        acks_file.write_bytes(b"{bad")
        self.assertEqual(self._ack(_ack_args(list_acks=True)), 2)
        self.assertIn("ERROR:", self.err.getvalue())

    def test_unack_single_tool_and_all(self) -> None:
        acks_file = mon_ack.acks_path(self.kit.home)
        mon_ack.save_acks(acks_file, {"relay": ["down"], "store": ["stale"]})

        self.assertEqual(self._unack(_unack_args(tool="relay")), 0)
        self.assertEqual(mon_ack.load_acks(acks_file), {"store": ["stale"]})

        self.assertEqual(self._unack(_unack_args(tool="relay")), 0)
        self.assertIn("not acknowledged", self.out.getvalue())

        self.assertEqual(self._unack(_unack_args(all_tools=True)), 0)
        self.assertEqual(mon_ack.load_acks(acks_file), {})

        self.assertEqual(self._unack(_unack_args(all_tools=True)), 0)
        self.assertIn("no acknowledged problems", self.out.getvalue())

    def test_unack_corrupt_acks_returns_2(self) -> None:
        acks_file = mon_ack.acks_path(self.kit.home)
        acks_file.parent.mkdir(parents=True, exist_ok=True)
        acks_file.write_bytes(b"{bad")
        self.assertEqual(self._unack(_unack_args(all_tools=True)), 2)
        self.assertIn("ERROR:", self.err.getvalue())

    def test_save_ack_error_returns_2_in_ack_and_unack(self) -> None:
        payload = _problem_status("relay", "agent missing", "agent-missing")
        with mock.patch.object(
            mon_ack, "save_acks", side_effect=mon_ack.AckError("symlink race")
        ):
            code = self._ack(
                _ack_args(tool="relay"), lambda argv, _t: _completed(argv, 1, payload)
            )
        self.assertEqual(code, 2)
        self.assertIn("ERROR: symlink race", self.err.getvalue())

        mon_ack.save_acks(mon_ack.acks_path(self.kit.home), {"relay": ["down"]})
        with mock.patch.object(
            mon_ack, "save_acks", side_effect=mon_ack.AckError("symlink race")
        ):
            self.assertEqual(self._unack(_unack_args(all_tools=True)), 2)
            self.assertIn("ERROR: symlink race", self.err.getvalue())
            self.assertEqual(self._unack(_unack_args(tool="relay")), 2)
            self.assertIn("ERROR: symlink race", self.err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
