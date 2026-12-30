"""Status command tests for ``windows_adapter`` and ``wa_ops``.

All tests use injected fakes for PID liveness and operate inside temporary
directories so nothing touches the real host.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_ADAPTER_DIR = _TESTS_DIR.parent
if str(_ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ADAPTER_DIR))

import windows_adapter  # noqa: E402 - bootstraps src/ on sys.path
import wa_ops  # noqa: E402 - subject under test


def _make_host(
    home: Path, adapter_dir: Path
) -> tuple[wa_ops.AdapterHost, io.StringIO, io.StringIO]:
    """Create an isolated ``AdapterHost`` capturing stdout and stderr."""
    out = io.StringIO()
    err = io.StringIO()
    host = wa_ops.AdapterHost(home=home, adapter_dir=adapter_dir, out=out, err=err)
    return host, out, err


def _write_json(path: Path, payload: object) -> None:
    """Write ``payload`` as UTF-8 JSON with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{json.dumps(payload, indent=2)}\n", encoding="utf-8", newline="\n"
    )


def _healthy_status(pid: int = 4242) -> dict[str, object]:
    """Return a realistic healthy status payload."""
    return {
        "running": True,
        "pid": pid,
        "version": "0.1.0",
        "started_at": 1700000000.0,
        "updated_at": 1700000110.0,
        "queue_depth": 0,
        "refused_count": 0,
        "active_players": [
            {"app_id": "Spotify.exe", "name": "Spotify", "state": "playing"}
        ],
        "unknown_players": [],
        "last_store_ok_at": 1700000100.0,
        "last_relay_ok_at": 1700000105.0,
        "last_error": None,
    }


def _fake_ops(
    *, alive: bool | None = None, alive_pid: int | None = None
) -> wa_ops.AdapterOps:
    """Create host-isolated ``AdapterOps`` with a fake task-state reader."""
    if alive_pid is not None:
        return wa_ops.AdapterOps(
            is_pid_alive=lambda pid: pid == alive_pid,
            read_task_state=lambda _h: "running",
        )
    if alive is not None:
        return wa_ops.AdapterOps(
            is_pid_alive=lambda _pid: alive,
            read_task_state=lambda _h: "running" if alive else "ready",
        )
    return wa_ops.AdapterOps(read_task_state=lambda _h: "absent")


class StatusCommandTest(unittest.TestCase):
    """``status`` checks ``status.json``, PID liveness, and health exit codes."""

    def test_status_missing_file_exits_2_human_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, out, _err = _make_host(root / "home", root / "adapter")
            code = windows_adapter.main(["status"], host=host, ops=_fake_ops())
            self.assertEqual(code, wa_ops.EXIT_REFUSED)
            self.assertIn("status file not found", out.getvalue())

            host_j, out_j, _err_j = _make_host(root / "home", root / "adapter")
            code_j = windows_adapter.main(
                ["status", "--json"], host=host_j, ops=_fake_ops()
            )
            self.assertEqual(code_j, wa_ops.EXIT_REFUSED)
            data = json.loads(out_j.getvalue())
            self.assertFalse(data["status_file_present"])
            self.assertEqual(data["task_state"], "absent")

    def test_status_healthy_with_live_pid_and_unknown_players_exits_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            payload = _healthy_status(pid=4242)
            payload["unknown_players"] = [
                {
                    "app_id": "RetroPlayer.exe",
                    "first_seen_at": 1700000050,
                    "last_seen_at": 1700000090,
                    "sample_title": "Paper Comet",
                    "sample_artist": "Velvet Marsh",
                }
            ]
            _write_json(status_path, payload)

            host, out, _err = _make_host(home, root / "adapter")
            ops = _fake_ops(alive_pid=4242)
            code = windows_adapter.main(["status"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_OK)
            text = out.getvalue()
            self.assertIn("HEALTHY", text)
            self.assertIn("allow --player RetroPlayer.exe", text)
            self.assertIn("ignore --player RetroPlayer.exe", text)

            host_j, out_j, _err_j = _make_host(home, root / "adapter")
            code_j = windows_adapter.main(["status", "--json"], host=host_j, ops=ops)
            self.assertEqual(code_j, wa_ops.EXIT_OK)
            parsed = json.loads(out_j.getvalue())
            self.assertTrue(parsed["status_file_present"])
            self.assertTrue(parsed["running"])
            self.assertEqual(parsed["pid"], 4242)
            self.assertEqual(len(parsed["unknown_players"]), 1)

    def test_status_stale_pid_marks_running_false_and_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            _write_json(status_path, _healthy_status(pid=9999))

            host, out, _err = _make_host(home, root / "adapter")
            ops = _fake_ops(alive=False)
            code = windows_adapter.main(["status", "--json"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            parsed = json.loads(out.getvalue())
            self.assertFalse(parsed["running"])

    def test_status_missing_pid_marks_running_false_and_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            payload = _healthy_status()
            payload.pop("pid")
            _write_json(status_path, payload)

            host, out, _err = _make_host(home, root / "adapter")
            ops = _fake_ops(alive=True)
            code = windows_adapter.main(["status"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("DEGRADED", out.getvalue())

    def test_status_degraded_on_refused_count_or_last_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            for field, value in (
                ("refused_count", 2),
                ("refused_count", False),
                ("last_error", "store offline"),
            ):
                with self.subTest(field=field):
                    payload = _healthy_status(pid=100)
                    payload[field] = value
                    _write_json(status_path, payload)
                    host, _out, _err = _make_host(home, root / "adapter")
                    ops = _fake_ops(alive=True)
                    code = windows_adapter.main(["status"], host=host, ops=ops)
                    self.assertEqual(code, wa_ops.EXIT_FAILED)

    def test_status_reads_data_dir_from_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            custom_data = root / "custom_data"
            cfg_path = root / "win.json"
            _write_json(cfg_path, {"data_dir": str(custom_data)})
            _write_json(custom_data / "state" / "status.json", _healthy_status(pid=77))

            host, out, _err = _make_host(home, root / "adapter")
            ops = _fake_ops(alive_pid=77)
            code = windows_adapter.main(
                ["status", "--config", str(cfg_path), "--json"], host=host, ops=ops
            )
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertTrue(json.loads(out.getvalue())["running"])

            # Tilde paths in data_dir expand against host.home.
            _write_json(cfg_path, {"data_dir": "~/tilde_data"})
            _write_json(
                home / "tilde_data" / "state" / "status.json", _healthy_status(pid=78)
            )
            host_t, out_t, _err_t = _make_host(home, root / "adapter")
            self.assertEqual(
                windows_adapter.main(
                    ["status", "--config", str(cfg_path), "--json"],
                    host=host_t,
                    ops=_fake_ops(alive_pid=78),
                ),
                wa_ops.EXIT_OK,
            )
            self.assertTrue(json.loads(out_t.getvalue())["running"])
            _write_json(cfg_path, {"data_dir": "~"})
            self.assertEqual(wa_ops.resolve_data_dir(cfg_path, home), home)

    def test_status_corrupt_or_non_object_json_exits_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text("{not-json", encoding="utf-8", newline="\n")

            host, _out, err = _make_host(home, root / "adapter")
            code = windows_adapter.main(["status"], host=host, ops=_fake_ops())
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("unreadable", err.getvalue())

            with mock.patch.object(
                wa_ops.json, "loads", side_effect=RecursionError("deep")
            ):
                host_r, _out_r, err_r = _make_host(home, root / "adapter")
                self.assertEqual(
                    windows_adapter.main(["status"], host=host_r, ops=_fake_ops()),
                    wa_ops.EXIT_FAILED,
                )
                self.assertIn("unreadable", err_r.getvalue())

                deep_cfg = root / "deep.json"
                deep_cfg.write_text("{}", encoding="utf-8", newline="\n")
                host_d, _out_d, err_d = _make_host(home, root / "adapter")
                self.assertEqual(
                    windows_adapter.main(
                        ["status", "--config", str(deep_cfg)],
                        host=host_d,
                        ops=_fake_ops(),
                    ),
                    wa_ops.EXIT_FAILED,
                )
                self.assertIn("ERROR:", err_d.getvalue())

            status_path.write_text("[1, 2, 3]\n", encoding="utf-8", newline="\n")
            host_j, out_j, _err_j = _make_host(home, root / "adapter")
            code_j = windows_adapter.main(
                ["status", "--json"], host=host_j, ops=_fake_ops()
            )
            self.assertEqual(code_j, wa_ops.EXIT_FAILED)
            self.assertIn("object", json.loads(out_j.getvalue())["error"])

    def test_status_unreadable_status_oserror_and_bad_config_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            bad_cfg = root / "bad.json"
            bad_cfg.write_text("{broken", encoding="utf-8", newline="\n")
            host, _out, err = _make_host(home, root / "adapter")
            code = windows_adapter.main(
                ["status", "--config", str(bad_cfg)], host=host, ops=_fake_ops()
            )
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("ERROR:", err.getvalue())

            host_bj, out_bj, err_bj = _make_host(home, root / "adapter")
            code_bj = windows_adapter.main(
                ["status", "--config", str(bad_cfg), "--json"],
                host=host_bj,
                ops=_fake_ops(),
            )
            self.assertEqual(code_bj, wa_ops.EXIT_FAILED)
            self.assertEqual(err_bj.getvalue(), "")
            parsed_bj = json.loads(out_bj.getvalue())
            self.assertFalse(parsed_bj["status_file_present"])
            self.assertIn("configuration is unreadable", parsed_bj["error"])
            self.assertEqual(parsed_bj["task_state"], "absent")

            status_dir = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            status_dir.mkdir(parents=True, exist_ok=True)
            host2, _out2, err2 = _make_host(home, root / "adapter")
            code2 = windows_adapter.main(["status"], host=host2, ops=_fake_ops())
            self.assertEqual(code2, wa_ops.EXIT_FAILED)
            self.assertIn("unreadable", err2.getvalue())

    def test_status_handles_string_dict_and_malformed_unknown_players(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            payload = _healthy_status(pid=12)
            payload["active_players"] = "not-a-list"
            payload["unknown_players"] = [
                "MysteryApp.exe",
                {"app_id": "Another.exe"},
                {"app_id": "Bad\x1b[31mPlayer.exe"},
                {"app_id": "My Player.exe"},
                {"app_id": "   "},
                42,
            ]
            _write_json(status_path, payload)

            host, out, _err = _make_host(home, root / "adapter")
            ops = _fake_ops(alive=True)
            code = windows_adapter.main(["status"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_OK)
            text = out.getvalue()
            self.assertIn("allow --player MysteryApp.exe", text)
            self.assertIn("allow --player Another.exe", text)
            self.assertNotIn("\x1b", text)
            self.assertIn(r"\x1b", text)
            self.assertIn("allow --player 'My Player.exe'", text)

    def test_status_rejects_out_of_range_pid_without_probing_os(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            probed: list[int] = []

            def _probe(pid: int) -> bool:
                probed.append(pid)
                return True

            ops = wa_ops.AdapterOps(
                is_pid_alive=_probe,
                read_task_state=lambda _h: "running",
            )
            for bad_pid in (0, -5, wa_ops.MAX_PID + 1):
                with self.subTest(pid=bad_pid):
                    _write_json(status_path, _healthy_status(pid=bad_pid))
                    host, out, _err = _make_host(home, root / "adapter")
                    code = windows_adapter.main(
                        ["status", "--json"], host=host, ops=ops
                    )
                    self.assertEqual(code, wa_ops.EXIT_FAILED)
                    self.assertFalse(json.loads(out.getvalue())["running"])
            self.assertEqual(probed, [])


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
