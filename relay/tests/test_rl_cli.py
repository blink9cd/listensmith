"""Tests for the relay's command line: `relay.main`'s parser, and each command on a fake host.

`serve` runs with its server builder and its serving loop replaced, so no test binds a
socket here or waits on a signal; the server itself is `test_rl_server`'s.
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import io
import json
import re
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO, cast
from unittest import mock

import _rl_fixtures  # the tripwire, src/ on sys.path, and a temporary folder
import _rl_host_fixtures
import atomic_write
import contract
import rl_agents
import rl_app
import rl_cli
import rl_config
import rl_fetch
import rl_health
import rl_relay
import rl_resources
import rl_server
import rl_status
import store_config
import store_report
import store_token
from _rl_host_fixtures import done

# The entry point, one folder up, so this file also imports alone.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402 - the subject, on sys.path above

LOCAL = "invented-mac.local"
#: What the fake builder hands back in place of a server; only its identity is checked.
SERVER = object()
#: The Monitor's source holding its limit on a status command, from the project root.
_STATUS_COMMANDS = Path("monitor/app/Sources/MonitorCore/StatusCommands.swift")
#: That limit's declaration, in seconds.
_MONITOR_LIMIT = re.compile(r"static let timeoutSeconds: Double = (?P<seconds>[0-9.]+)")


class CliTestCase(unittest.TestCase):
    """A fake host with an invented music folder and an answering scutil."""

    def setUp(self) -> None:
        self.kit = _rl_host_fixtures.make_kit(self)
        self.home = self.kit.home
        self.music = self.home / "Music" / "Albums"
        self.music.mkdir(parents=True)
        self.host = dataclasses.replace(self.kit.host, run=self.answer)
        self.make_token()  # the store's install made it; the relay's needs it

    def answer(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        if Path(argv[0]).name == "scutil":
            return done(argv, 0, "Invented-Mac\n")
        return self.kit.git.run(argv, timeout)

    def main(self, *argv: str) -> int:
        return relay.main(list(argv), prog="listensmith relay", host=self.host)

    def install(self) -> None:
        code = self.main(
            "install", "--music-root", str(self.music), "--local-name", LOCAL
        )
        self.assertEqual(code, 0)

    def make_token(self) -> str:
        token, _ = store_token.ensure_token(
            store_token.token_path(self.home), uid=self.host.uid
        )
        return token


class ParserTest(unittest.TestCase):
    def help_of(self, *argv: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            relay.main([*argv, "--help"], prog="listensmith relay")
        self.assertEqual(stop.exception.code, 0)
        return " ".join(out.getvalue().split())

    def test_the_four_commands_each_document_prerequisites_and_exits(self) -> None:
        top = self.help_of()
        for command in ("serve", "install", "uninstall", "status"):
            with self.subTest(command=command):
                self.assertIn(command, top)
                text = self.help_of(command)
                self.assertIn("Prerequisites:", text)
                self.assertIn("Exit codes:", text)
        install_help = self.help_of("install")
        for needle in ("--music-root", "--scrobbler", "Inkscape", "sips", "iconutil"):
            with self.subTest(needle=needle):
                self.assertIn(needle, install_help)
        self.assertIn("`python listensmith.py store install` runs first", top)
        self.assertIn("nothing when healthy or not installed", self.help_of("status"))
        self.assertIn("--no-fetch", self.help_of("serve"))

    def test_the_help_names_the_token_and_the_config_as_a_tilde(self) -> None:
        text = self.help_of("serve")
        shown = store_config.HELP_HOME
        for path in (store_token.token_path(shown), rl_config.config_path(shown)):
            with self.subTest(path=path):
                self.assertIn(str(path), text)

    def test_no_command_and_a_bad_bind_are_usage_errors(self) -> None:
        for argv in (
            [],
            ["serve", "--bind", "not-an-address"],
            ["install", "--bind", "not-an-address"],
        ):
            with (
                self.subTest(argv=argv),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stop,
            ):
                relay.main(argv, prog="listensmith relay")
            self.assertEqual(stop.exception.code, 2)


@unittest.skipIf(sys.platform == "win32", "relay CLI install needs POSIX make_private")
class InstallCommandTest(CliTestCase):
    def test_install_says_what_it_loaded_and_where_the_page_is(self) -> None:
        self.install()
        out = self.kit.out.getvalue()
        self.assertIn(f"installed: {rl_agents.LABEL}", out)
        port = contract.load_defaults().relay_port
        self.assertIn(f"http://{LOCAL}:{port}/", out)

    def test_install_refuses_a_bind_off_loopback_saying_why(self) -> None:
        argv = ("install", "--music-root", str(self.music), "--local-name", LOCAL)
        err = io.StringIO()
        with (
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as stop,
        ):
            self.main(*argv, "--bind", "192.0.2.4")
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("127.0.0.1", err.getvalue())
        self.assertIn("writes", err.getvalue())
        self.assertFalse(rl_config.config_path(self.home).exists())

    def test_install_takes_127_0_0_1_only(self) -> None:
        argv = ("install", "--music-root", str(self.music), "--local-name", LOCAL)
        for address in ("::1", "127.0.0.2"):
            with (
                self.subTest(address=address),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stop,
            ):
                self.main(*argv, "--bind", address)
            self.assertEqual(stop.exception.code, 2)
        self.assertFalse(rl_config.config_path(self.home).exists())

    def test_serve_by_hand_still_takes_any_address(self) -> None:
        with mock.patch.object(rl_cli, "serve", return_value=0) as served:
            self.assertEqual(self.main("serve", "--bind", "192.0.2.4"), 0)
        self.assertEqual(served.call_args.kwargs["bind"], "192.0.2.4")

    def test_install_bind_records_it_and_lists_only_that_page(self) -> None:
        argv = ("install", "--music-root", str(self.music), "--local-name", LOCAL)
        self.assertEqual(self.main(*argv, "--bind", "127.0.0.1"), 0)
        config = rl_config.load_config(self.home, self.kit.git.run)
        assert config is not None
        self.assertEqual(config.bind, "127.0.0.1")
        port = contract.load_defaults().relay_port
        out = self.kit.out.getvalue()
        self.assertIn(f"page: http://127.0.0.1:{port}/", out)
        self.assertNotIn(f"http://{LOCAL}:{port}/", out)
        self.assertIn("bind: 127.0.0.1\n", out)

    def test_install_says_it_binds_every_interface_and_an_empty_bind_returns_there(
        self,
    ) -> None:
        argv = ("install", "--music-root", str(self.music), "--local-name", LOCAL)
        self.assertEqual(self.main(*argv, "--bind", "127.0.0.1"), 0)
        self.assertEqual(self.main(*argv, "--bind", ""), 0)
        config = rl_config.load_config(self.home, self.kit.git.run)
        assert config is not None
        self.assertEqual(config.bind, rl_config.EVERY_INTERFACE)
        self.assertIn("bind: every interface\n", self.kit.out.getvalue())

    def test_install_names_the_app_it_built_with_the_home_redacted(self) -> None:
        self.install()
        self.assertIn(
            "app: $HOME/Applications/Listensmith Relay.app\n", self.kit.out.getvalue()
        )
        self.assertNotIn(str(self.home), self.kit.out.getvalue())

    def test_a_refusal_is_one_error_line_and_exit_2_with_the_home_redacted(
        self,
    ) -> None:
        code = self.main("install", "--music-root", str(self.home / "absent"))
        self.assertEqual(code, 2)
        err = self.kit.err.getvalue()
        self.assertTrue(err.startswith("ERROR: "))
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("$HOME", err)
        self.assertNotIn(str(self.home), err)

    def test_install_before_the_store_s_says_to_install_the_store(self) -> None:
        store_token.token_path(self.home).unlink()
        code = self.main(
            "install", "--music-root", str(self.music), "--local-name", LOCAL
        )
        self.assertEqual(code, 2)
        self.assertIn(
            "run `python listensmith.py store install` first", self.kit.err.getvalue()
        )
        self.assertEqual(self.kit.launchd.calls, [])

    def test_uninstall_keeps_the_config(self) -> None:
        self.install()
        self.assertEqual(self.main("uninstall"), 0)
        self.assertIn("config kept", self.kit.out.getvalue())
        self.assertTrue(rl_config.config_path(self.home).is_file())
        self.assertNotIn(rl_agents.LABEL, self.kit.launchd.loaded)

    def test_uninstall_says_it_removed_the_app(self) -> None:
        self.install()
        self.assertEqual(self.main("uninstall"), 0)
        shown = str(rl_app.app_path(self.home)).replace(str(self.home), "$HOME")
        self.assertIn(f"removed: {shown}\n", self.kit.out.getvalue())
        self.assertFalse(rl_app.app_path(self.home).exists())

    def test_uninstall_with_no_app_removes_nothing(self) -> None:
        self.assertEqual(self.main("uninstall"), 0)
        self.assertNotIn("removed:", self.kit.out.getvalue())


@unittest.skipIf(sys.platform == "win32", "relay CLI status needs POSIX make_private")
class StatusCommandTest(CliTestCase):
    def test_a_status_that_cannot_judge_says_so_and_exits_2(self) -> None:
        self.assertEqual(self.main("status"), 2)
        first = self.kit.out.getvalue().splitlines()[0]
        self.assertEqual(first, "listensmith relay: CANNOT JUDGE (exit 2)")

    def test_status_exits_by_its_report(self) -> None:
        self.assertEqual(self.main("status"), 2)
        self.install()
        store_token.token_path(self.home).unlink()
        self.assertEqual(self.main("status"), 1)  # the token gone since
        self.make_token()
        self.assertEqual(self.main("status"), 0)
        self.assertIn("HEALTHY (exit 0)", self.kit.out.getvalue())

    def test_the_session_check_always_exits_0_and_is_silent_when_healthy(
        self,
    ) -> None:
        self.install()
        store_token.token_path(self.home).unlink()
        self.assertEqual(self.main("status", "--session-check"), 0)
        self.assertIn("token cannot be read", self.kit.out.getvalue())
        self.make_token()
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("status", "--session-check"), 0)
        self.assertEqual(self.kit.out.getvalue(), "")

    def test_json_is_one_line_with_the_text_forms_exit(self) -> None:
        self.install()
        store_token.token_path(self.home).unlink()
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        code = self.main("status", "--json")
        lines = self.kit.out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        made = json.loads(lines[0])
        self.assertEqual((code, made["tool"], made["exit_code"]), (1, "relay", 1))
        self.assertNotIn("listensmith relay:", self.kit.out.getvalue())
        self.assertEqual(self.main("status"), code)

    def test_json_gathers_within_the_json_budget_and_text_unbounded(self) -> None:
        self.install()
        with mock.patch.object(rl_status, "gather", wraps=rl_status.gather) as gathered:
            self.main("status", "--json")
            self.main("status")
        budgets = [call.kwargs.get("budget_s") for call in gathered.call_args_list]
        self.assertEqual(budgets, [store_report.JSON_BUDGET_S, None])

    def test_the_json_budget_fits_inside_the_monitors_limit(self) -> None:
        root = Path(relay.__file__).resolve().parents[1]
        limit = _MONITOR_LIMIT.search((root / _STATUS_COMMANDS).read_text("utf-8"))
        assert limit is not None, f"no timeoutSeconds in {_STATUS_COMMANDS}"
        self.assertLess(store_report.JSON_BUDGET_S, float(limit["seconds"]))

    def test_json_with_the_session_check_is_refused(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            self.main("status", "--json", "--session-check")
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("not allowed with", err.getvalue())
        self.assertEqual(self.kit.out.getvalue(), "")


@unittest.skipIf(sys.platform == "win32", "relay CLI serve fixture installs macOS app")
class ServeTest(CliTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.built: list[dict[str, Any]] = []
        self.looped: list[tuple[object, rl_relay.Relay]] = []

    def build(
        self,
        *,
        port: int,
        bind: str,
        token: str,
        relay: rl_relay.Relay,
        local_name: str | None,
        static: dict[str, tuple[bytes, str]],
        log: TextIO,
        health: rl_health.StatusBoard,
    ) -> rl_server.RelayServer:
        self.built.append(
            {"port": port, "bind": bind, "token": token, "relay": relay}
            | {"local_name": local_name, "static": static, "log": log}
            | {"health": health}
        )
        return cast(rl_server.RelayServer, SERVER)

    def loop(
        self, server: rl_server.RelayServer, relay_: rl_relay.Relay, *, out: TextIO
    ) -> int:
        self.looped.append((server, relay_))
        self.assertIs(out, self.host.out)
        return 0

    def serve(
        self,
        fetch: Any = None,
        build: rl_cli.BuildServer | None = None,
        bind: str | None = "",
    ) -> int:
        return rl_cli.serve(
            self.host, bind=bind, fetch=fetch, build=build or self.build, loop=self.loop, has_ipv6=True
        )  # fmt: skip

    def test_serve_with_no_config_uses_loopback_defaults(self) -> None:
        token = self.make_token()
        self.assertEqual(self.serve(bind=None), 0)
        (kw,) = self.built
        default_port = contract.load_defaults().relay_port
        self.assertEqual((kw["bind"], kw["port"], kw["token"]), ("127.0.0.1", default_port, token))  # fmt: skip
        self.assertEqual((kw["local_name"], kw["relay"].tracks.roots), (None, ()))

    def test_serve_with_no_token_is_refused(self) -> None:
        self.install()
        store_token.token_path(self.home).unlink()
        self.assertEqual(self.main("serve", "--no-fetch"), 2)
        self.assertIn("ERROR: token file $HOME", self.kit.err.getvalue())

    def test_serve_builds_the_server_from_the_config_dual_stack(self) -> None:
        self.install()
        path = rl_config.config_path(self.home)
        # Own credit-line patterns, which the config reader must accept beside the rest.
        hide = 'hide_lyric_lines = ["^x"]\n'
        atomic_write.replace_text(path, path.read_text(encoding="utf-8") + hide)
        token = self.make_token()
        self.assertEqual(self.serve(), 0)
        (kwargs,) = self.built
        self.assertEqual(kwargs["bind"], "::")
        self.assertEqual(kwargs["port"], contract.load_defaults().relay_port)
        self.assertEqual(kwargs["token"], token)
        self.assertEqual(kwargs["local_name"], LOCAL)
        index = (rl_cli.LIVE_DIR / "index.html").read_bytes()
        self.assertEqual(kwargs["static"]["index.html"][0], index)
        self.assertEqual(set(kwargs["static"]), set(rl_resources.STATIC_FILES))
        self.assertIs(kwargs["log"], self.host.err)
        board = kwargs["health"]  # each piece asked through this interpreter
        self.assertEqual(board.commands, rl_health.status_commands(sys.executable))
        self.assertEqual((board.clock, board.running), (self.host.clock, False))
        ((server, relay_),) = self.looped
        self.assertIs(server, SERVER)
        self.assertIsInstance(relay_, rl_relay.Relay)
        self.assertEqual([p.pattern for p in relay_.tracks.hide], ["^x"])

    def test_the_relay_holds_a_recent_table_over_the_home_s_store(self) -> None:
        self.install()
        self.make_token()
        self.assertEqual(self.serve(), 0)
        ((_, relay_),) = self.looped
        assert relay_.recent is not None
        self.assertEqual(relay_.recent.refresh(), {"albums": []})  # no store yet

    def test_a_fetcher_starts_the_relay_with_its_worker(self) -> None:
        self.install()
        self.make_token()

        def fetch(url: str, timeout: float) -> bytes:
            raise AssertionError("nothing is fetched")

        workers: list[rl_fetch.FetchWorker] = []

        def worker(*args: Any, **kwargs: Any) -> rl_fetch.FetchWorker:
            started_worker = real_worker(*args, **kwargs)
            workers.append(started_worker)
            self.addCleanup(started_worker.stop)  # no worker thread outlives the test
            return started_worker

        real_worker = rl_fetch.FetchWorker
        with (
            mock.patch.object(
                rl_cli, "start_relay", wraps=rl_relay.start_relay
            ) as started,
            mock.patch.object(rl_fetch, "FetchWorker", side_effect=worker),
        ):
            self.assertEqual(self.serve(fetch=fetch), 0)
        (only,) = workers
        self.assertTrue(only.running)
        self.assertEqual(started.call_args.kwargs["fetch"], fetch)
        self.assertEqual(started.call_args.kwargs["home"], self.home)

    def test_a_server_that_cannot_start_exits_2_by_class(self) -> None:
        self.install()
        self.make_token()

        def refuse(**kwargs: Any) -> rl_server.RelayServer:
            raise PermissionError(13, "invented refusal")

        with mock.patch.object(rl_relay.Relay, "close", autospec=True) as closed:
            self.assertEqual(self.serve(build=refuse), 2)
        self.assertIn("cannot listen", self.kit.err.getvalue())
        self.assertIn("PermissionError", self.kit.err.getvalue())
        self.assertEqual(self.looped, [])
        closed.assert_called_once()  # the hub and any fetch worker end with the start

    def test_a_missing_page_file_is_its_own_error_and_binds_nothing(self) -> None:
        self.install()
        self.make_token()
        empty = _rl_fixtures.temp_home(self)
        with mock.patch.object(rl_cli, "LIVE_DIR", empty):
            self.assertEqual(self.serve(), 2)
        err = self.kit.err.getvalue()
        self.assertTrue(err.startswith("ERROR: the live page's files cannot be read"))
        self.assertIn("FileNotFoundError, ENOENT", err)
        self.assertEqual(err.count("\n"), 1)
        self.assertNotIn("cannot listen", err)
        self.assertEqual((self.built, self.looped), ([], []))

    def test_the_page_is_read_once_when_ipv4_is_bound_after_ipv6(self) -> None:
        self.install()
        self.make_token()

        def no_ipv6_first(**kwargs: Any) -> rl_server.RelayServer:
            if kwargs["bind"] == "::":
                raise OSError(errno.EAFNOSUPPORT, "invented refusal")
            return self.build(**kwargs)

        with mock.patch.object(
            rl_resources, "load_static", wraps=rl_resources.load_static
        ) as loaded:
            self.assertEqual(self.serve(build=no_ipv6_first), 0)
        loaded.assert_called_once()
        (kwargs,) = self.built
        self.assertEqual(kwargs["bind"], "")

    def test_the_serve_command_hands_its_options_to_serve(self) -> None:
        with mock.patch.object(rl_cli, "serve", return_value=0) as served:
            self.assertEqual(self.main("serve", "--bind", "127.0.0.1", "--no-fetch"), 0)
            self.assertEqual(self.main("serve"), 0)
        first, second = served.call_args_list
        self.assertEqual(first.kwargs["bind"], "127.0.0.1")
        self.assertIsNone(first.kwargs["fetch"])
        self.assertIsNone(second.kwargs["bind"])  # the config's, read by serve
        self.assertTrue(callable(second.kwargs["fetch"]))

    def serve_bound(self, bind: str | None) -> str:
        """The address `serve` binds, given `bind`, over a config binding loopback."""
        self.assertEqual(self.main("install", "--music-root", str(self.music), "--local-name", LOCAL, "--bind", "127.0.0.1"), 0)  # fmt: skip
        self.make_token()
        self.assertEqual(self.serve(bind=bind), 0)
        return str(self.built[0]["bind"])

    def test_serve_with_no_bind_takes_the_config_s(self) -> None:
        self.assertEqual(self.serve_bound(None), "127.0.0.1")

    def test_a_given_bind_wins_over_the_config_s(self) -> None:
        self.assertEqual(self.serve_bound("::1"), "::1")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
