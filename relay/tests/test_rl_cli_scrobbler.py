"""Tests for the relay CLI's `--scrobbler` install option and `/status` board wiring."""

from __future__ import annotations

import sys
import unittest
from typing import Any, cast

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import rl_cli
import rl_config
import rl_health
import rl_server
from test_rl_cli import LOCAL, SERVER, CliTestCase


@unittest.skipIf(sys.platform == "win32", "relay CLI install needs POSIX make_private")
class ScrobblerCliTest(CliTestCase):
    def test_install_scrobbler_records_it_in_the_config(self) -> None:
        script = self.home / "scrobbler.py"
        script.write_bytes(b"")
        code = self.main(
            "install",
            "--music-root",
            str(self.music),
            "--local-name",
            LOCAL,
            "--scrobbler",
            str(script),
        )
        self.assertEqual(code, 0)
        config = rl_config.load_config(self.home, self.kit.git.run)
        assert config is not None
        self.assertEqual(config.scrobbler, script.resolve())

    def test_install_refuses_a_missing_scrobbler_with_redacted_home(self) -> None:
        code = self.main(
            "install",
            "--music-root",
            str(self.music),
            "--local-name",
            LOCAL,
            "--scrobbler",
            str(self.home / "absent.py"),
        )
        self.assertEqual(code, 2)
        err = self.kit.err.getvalue()
        self.assertTrue(err.startswith("ERROR: "))
        self.assertIn("--scrobbler", err)
        self.assertIn("$HOME", err)
        self.assertNotIn(str(self.home), err)

    def test_serve_passes_the_configured_scrobbler_to_the_status_board(self) -> None:
        script = self.home / "scrobbler.py"
        script.write_bytes(b"")
        code = self.main(
            "install",
            "--music-root",
            str(self.music),
            "--local-name",
            LOCAL,
            "--scrobbler",
            str(script),
        )
        self.assertEqual(code, 0)
        seen: list[rl_health.StatusBoard] = []

        def build(**kwargs: Any) -> rl_server.RelayServer:
            seen.append(kwargs["health"])
            return cast(rl_server.RelayServer, SERVER)

        served = rl_cli.serve(
            self.host,
            bind="",
            fetch=None,
            build=build,
            loop=lambda _server, _relay, *, out: 0,
            has_ipv6=True,
        )
        self.assertEqual(served, 0)
        (board,) = seen
        self.assertEqual(
            board.commands,
            rl_health.status_commands(sys.executable, scrobbler=script.resolve()),
        )
        self.assertEqual(board.commands[0][0], "scrobbler")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
