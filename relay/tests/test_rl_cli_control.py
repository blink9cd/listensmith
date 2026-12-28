"""Tests for rl_cli_control and the 6 relay CLI control/inspection commands."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import socket
import sys
import unittest
from http import HTTPStatus
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402
import _rl_host_fixtures  # noqa: E402
import _rl_server_fixtures as fx  # noqa: E402
import atomic_write  # noqa: E402
import rl_cli_control  # noqa: E402
import rl_config  # noqa: E402
import rl_control  # noqa: E402
import store_config  # noqa: E402
import store_token  # noqa: E402


def _write_relay_toml(home: Path, port: int) -> None:
    """Write a minimal valid relay.toml under `home` targeting `port`."""
    cfg_dir = store_config.config_dir(home)
    cfg_dir.mkdir(parents=True, exist_ok=True)
    music = home / "Music"
    music.mkdir(exist_ok=True)
    atomic_write.replace_text(
        cfg_dir / rl_config.CONFIG_NAME,
        f'port = {port}\nroots = ["{music.as_posix()}"]\nlocal_name = "invented.local"\n',
    )


def _install_token(home: Path, uid: int) -> str:
    """Create a valid 64-hex owner-only token file under `home` and return it."""
    token, _ = store_token.ensure_token(store_token.token_path(home), uid=uid)
    return token


def _unused_port() -> int:
    """Return an ephemeral loopback port that is currently closed."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class ControlParserTest(unittest.TestCase):
    def help_of(self, *argv: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            relay.main([*argv, "--help"], prog="listensmith relay")
        self.assertEqual(stop.exception.code, 0)
        return " ".join(out.getvalue().split())

    def test_all_six_control_commands_are_registered_and_documented(self) -> None:
        top = self.help_of()
        for cmd in (
            "now",
            "player",
            "lyrics-offset",
            "lookup-prefs",
            "lyrics-never-search",
            "open",
        ):
            with self.subTest(command=cmd):
                self.assertIn(cmd, top)
                text = self.help_of(cmd)
                self.assertIn("Prerequisites:", text)
                self.assertIn("Exit codes:", text)


class ControlCliLiveTest(fx.ServerCase):
    """End-to-end tests of the 6 CLI commands against a live loopback RelayServer."""

    def setUp(self) -> None:
        super().setUp()
        self.commands: list[rl_control.ControlCommand] = []
        self.next_control = rl_control.ControlResult(True, HTTPStatus.OK, "ok")
        self.server.control_runner = self._run_control
        _write_relay_toml(self.home, self.server.port)
        self.kit = _rl_host_fixtures.make_kit(self)
        token = _install_token(self.home, self.kit.host.uid)
        self.token = token
        self.server.token = token.encode("ascii")
        self.out = io.StringIO()
        self.err = io.StringIO()
        self.host = dataclasses.replace(
            self.kit.host, home=self.home, out=self.out, err=self.err
        )

    def _run_control(self, cmd: rl_control.ControlCommand) -> rl_control.ControlResult:
        self.commands.append(cmd)
        return self.next_control

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        self.out.seek(0)
        self.out.truncate(0)
        self.err.seek(0)
        self.err.truncate(0)
        code = relay.main(list(argv), prog="listensmith relay", host=self.host)
        return code, self.out.getvalue(), self.err.getvalue()

    def test_now_prints_idle_playing_json_and_errors(self) -> None:
        code, out, err = self.run_cli("now")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("state: idle", out)

        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)

        code, out, err = self.run_cli("now")
        self.assertEqual((code, err), (0, ""))
        for needle in (
            "state: playing",
            f"title: {fx.TITLE}",
            f"artist: {fx.ARTIST}",
            f"album: {fx.ALBUM}",
            "elapsed:",
            "lyrics_offset_ms: 0",
            "key: k_",
        ):
            self.assertIn(needle, out)

        code, out, err = self.run_cli("now", "--json")
        self.assertEqual((code, err), (0, ""))
        parsed = json.loads(out)
        self.assertEqual(parsed["state"], "playing")
        self.assertEqual(parsed["track"]["title"], fx.TITLE)

        # Unreachable relay -> exit 2
        _write_relay_toml(self.home, _unused_port())
        code, _out, err = self.run_cli("now")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

        # Non-200 HTTP response -> exit 2
        _write_relay_toml(self.home, self.server.port)
        with mock.patch.object(
            rl_cli_control.rl_client,
            "get_now",
            return_value=rl_cli_control.rl_client.ApiResponse(500, {"error": "boom"}),
        ):
            code, _out, err = self.run_cli("now")
        self.assertEqual(code, 2)
        self.assertIn("boom", err)

    def test_now_formats_elapsed_without_duration_and_hours(self) -> None:
        self.assertEqual(rl_cli_control.format_seconds(65.0), "1:05")
        self.assertEqual(rl_cli_control.format_seconds(3661.0), "1:01:01")
        out = io.StringIO()
        err = io.StringIO()
        fake = rl_cli_control.rl_client.ApiResponse(
            200,
            {
                "state": "paused",
                "position_seconds": 12.0,
                "track": {"title": "Only Title"},
                "lyrics_offset_ms": 250,
            },
        )
        with mock.patch.object(rl_cli_control.rl_client, "get_now", return_value=fake):
            code = rl_cli_control.run_now(
                argparse.Namespace(json=False), self.home, out, err
            )
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("elapsed: 0:12\n", text)
        self.assertIn("lyrics_offset_ms: 250\n", text)

    def test_player_validates_position_and_handles_ok_refused_and_errors(self) -> None:
        code, out, err = self.run_cli("player", "--action", "playpause")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("playpause", out)

        code, out, err = self.run_cli(
            "player", "--action", "seek", "--position", "30.5"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("seek", out)

        # Missing --position for seek
        code, _out, err = self.run_cli("player", "--action", "seek")
        self.assertEqual(code, 2)
        self.assertIn("--position", err)

        # Invalid --position values
        for bad in ("-1", "86401", "nan", "inf"):
            code, _out, err = self.run_cli(
                "player", "--action", "seek", "--position", bad
            )
            self.assertEqual(code, 2, bad)
            self.assertIn("ERROR:", err)

        # Unexpected --position for non-seek
        code, _out, err = self.run_cli("player", "--action", "next", "--position", "10")
        self.assertEqual(code, 2)
        self.assertIn("--position", err)

        # Refused by relay (Music not running -> 409) -> exit 1
        self.next_control = rl_control.ControlResult(
            False, HTTPStatus.CONFLICT, "Music is not running"
        )
        code, _out, err = self.run_cli("player", "--action", "previous")
        self.assertEqual(code, 1)
        self.assertIn("Music is not running", err)

        # Missing token -> exit 2
        store_token.token_path(self.home).unlink()
        code, _out, err = self.run_cli("player", "--action", "playpause")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

    def test_lyrics_offset_resolves_current_key_explicit_key_and_errors(self) -> None:
        # Idle -> exit 1
        code, _out, err = self.run_cli("lyrics-offset", "--step", "earlier")
        self.assertEqual(code, 1)
        self.assertIn("no track", err)

        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)

        code, out, err = self.run_cli("lyrics-offset", "--step", "earlier")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("lyrics_offset_ms: 250", out)

        code, out, err = self.run_cli("lyrics-offset", "--step", "reset")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("lyrics_offset_ms: 0", out)

        # Unknown explicit key -> 404 -> exit 1
        code, _out, err = self.run_cli(
            "lyrics-offset", "--step", "later", "--key", "k_missing"
        )
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)

        # Missing token -> exit 2
        store_token.token_path(self.home).unlink()
        code, _out, err = self.run_cli(
            "lyrics-offset", "--step", "later", "--key", "k_any"
        )
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

        # Non-200 while resolving key -> exit 2
        with mock.patch.object(
            rl_cli_control.rl_client,
            "get_now",
            return_value=rl_cli_control.rl_client.ApiResponse(
                503, {"error": "unavailable"}
            ),
        ):
            code, _out, err = self.run_cli("lyrics-offset", "--step", "earlier")
        self.assertEqual(code, 2)
        self.assertIn("unavailable", err)

        # Unreachable while resolving key -> exit 2
        _write_relay_toml(self.home, _unused_port())
        code, _out, err = self.run_cli("lyrics-offset", "--step", "earlier")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

    def test_lookup_prefs_gets_sets_formats_json_and_errors(self) -> None:
        code, out, err = self.run_cli("lookup-prefs")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("auto_fetch_lyrics: off", out)
        self.assertIn("online_lookup_notes: off", out)
        self.assertIn("lyricsmith_available:", out)

        code, out, err = self.run_cli(
            "lookup-prefs",
            "--auto-fetch-lyrics",
            "on",
            "--online-lookup-notes",
            "on",
            "--json",
        )
        self.assertEqual((code, err), (0, ""))
        parsed = json.loads(out)
        self.assertTrue(parsed["auto_fetch_lyrics"])
        self.assertTrue(parsed["online_lookup_notes"])

        # Relay returns non-200 -> exit 1
        with mock.patch.object(
            rl_cli_control.rl_client,
            "get_lookup_prefs",
            return_value=rl_cli_control.rl_client.ApiResponse(
                403, {"error": "forbidden"}
            ),
        ):
            code, _out, err = self.run_cli("lookup-prefs")
        self.assertEqual(code, 1)
        self.assertIn("forbidden", err)

        # Unreachable -> exit 2
        _write_relay_toml(self.home, _unused_port())
        code, _out, err = self.run_cli("lookup-prefs")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

    def test_lyrics_never_search_resolves_key_explicit_key_and_errors(self) -> None:
        # Idle -> exit 1
        code, _out, err = self.run_cli("lyrics-never-search")
        self.assertEqual(code, 1)
        self.assertIn("no track", err)

        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)

        code, out, err = self.run_cli("lyrics-never-search")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("ok: never search k_", out)

        # Unknown explicit key -> 404 -> exit 1
        code, _out, err = self.run_cli("lyrics-never-search", "--key", "k_missing")
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)

        # Missing token -> exit 2
        store_token.token_path(self.home).unlink()
        code, _out, err = self.run_cli("lyrics-never-search", "--key", "k_any")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)

    def test_open_print_only_opener_and_config_error(self) -> None:
        url = f"http://127.0.0.1:{self.server.port}/"
        code, out, err = self.run_cli("open", "--print-only")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.strip(), url)

        opened: list[str] = []

        def _record_open(target: str) -> bool:
            opened.append(target)
            return True

        out_io = io.StringIO()
        err_io = io.StringIO()
        code = rl_cli_control.run_open(
            argparse.Namespace(print_only=False),
            self.home,
            out_io,
            err_io,
            opener=_record_open,
        )
        self.assertEqual((code, err_io.getvalue()), (0, ""))
        self.assertEqual(opened, [url])
        self.assertEqual(out_io.getvalue().strip(), url)

        # Opener returns False -> exit 1
        err_io = io.StringIO()
        code = rl_cli_control.run_open(
            argparse.Namespace(print_only=False),
            self.home,
            io.StringIO(),
            err_io,
            opener=lambda _target: False,
        )
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err_io.getvalue())

        # Bad config -> exit 2
        _write_relay_toml(self.home, 70000)
        code, _out, err = self.run_cli("open", "--print-only")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
