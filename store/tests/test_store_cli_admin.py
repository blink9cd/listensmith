"""The store's admin commands through `store.main`: install, uninstall, and status.

Also every subcommand's `--help` (its defaults and its epilog), an unknown option, and
the command line read from `sys.argv`. Every command runs on a fake host.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import store  # noqa: E402 - on sys.path once the fixtures are imported
import store_agents  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported
import store_token  # noqa: E402 - on sys.path once the fixtures are imported

#: Every subcommand the store's command line offers.
COMMANDS = ("serve", "import", "export", "correct", "status", "install", "uninstall")
#: One row of store.md's command table: the command and its Exit cell.
_COMMAND_ROW = re.compile(r"^\| `(?P<command>[a-z]+)` \|.*\| (?P<exits>[^|]*) \|$")
#: An exit code as a help text states it.
_STATED_CODE = re.compile(r"\b([0-2]|75)\b")
#: The Monitor's source holding its limit on a status command, from the project root.
_STATUS_COMMANDS = Path("monitor/app/Sources/MonitorCore/StatusCommands.swift")
#: That limit's declaration, in seconds.
_MONITOR_LIMIT = re.compile(r"static let timeoutSeconds: Double = (?P<seconds>[0-9.]+)")


def documented_exit_codes() -> dict[str, set[str]]:
    """Each command's exit codes as store.md's command table gives them."""
    text = (Path(store.__file__).resolve().parent / "store.md").read_text("utf-8")
    rows = (_COMMAND_ROW.match(line) for line in text.splitlines())
    return {
        row["command"]: set(re.findall(r"`([0-2]|75)`", row["exits"]))
        for row in rows
        if row is not None and row["command"] in COMMANDS
    }


def parser_commands() -> set[str]:
    """Every subcommand `store.build_parser` registers, so `COMMANDS` cannot fall behind."""
    actions = store.build_parser()._actions
    subparsers = [a for a in actions if isinstance(a, argparse._SubParsersAction)]
    return set(subparsers[0].choices)


def stated_exit_codes(help_text: str) -> set[str]:
    """The exit codes a help text's `Exit codes:` sentence states."""
    return set(_STATED_CODE.findall(help_text.split("Exit codes:", 1)[1]))


class InstallTests(unittest.TestCase):
    """install writes the config, makes the token and loads both agents."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.destination = self.kit.home / "exports"

    def install(self, *argv: str) -> cli.Ran:
        """Run install with `argv`."""
        return cli.run_cli(self.kit, "install", *argv)

    def test_a_first_install_needs_a_destination(self) -> None:
        ran = self.install()
        self.assertEqual(ran.code, 2)
        self.assertEqual(ran.err, f"ERROR: {store_config.NO_DESTINATION}\n")
        self.assertFalse(store_config.config_path(self.kit.home).exists())

    def test_install_writes_the_config_token_and_agents(self) -> None:
        port = kits.free_user_port()
        ran = self.install(
            "--export-destination",
            str(self.destination),
            "--port",
            str(port),
            "--export-time",
            "04:10",
        )
        self.assertEqual(ran.code, 0, ran.err)
        config = store_config.load_config(self.kit.home, self.kit.git.run)
        self.assertEqual(config.export_destination, self.destination)
        self.assertEqual((config.port, config.export_time), (port, "04:10"))
        store_token.read_token(store_token.token_path(self.kit.home), uid=kits.UID)
        labels = {store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL}
        self.assertEqual(self.kit.launchd.loaded, labels)
        self.assertIn("installed", ran.out)

    def test_install_makes_a_missing_destination_owner_only(self) -> None:
        # listensmith 26: install exited 0 on a folder that did not exist, and the export
        # agent's run at load then failed on it.
        ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 0, ran.err)
        self.assertTrue(self.destination.is_dir())
        if os.name == "posix":
            self.assertEqual(
                self.destination.stat().st_mode & 0o777, store_config.FOLDER_MODE
            )

    def test_install_refuses_a_destination_whose_parent_is_missing(self) -> None:
        # An unmounted drive or a typo once built a whole local tree, and the export
        # then went local while status read healthy: only the last folder is made.
        parent = self.kit.home / "unmounted drive"
        ran = self.assert_refused_unwritten(parent / "exports", "has no parent folder")
        self.assertIn(f"has no parent folder {parent};", ran.err)
        self.assertFalse(parent.exists())

    def test_install_keeps_an_existing_destination_as_it_is(self) -> None:
        self.destination.mkdir()
        self.destination.chmod(0o755)
        ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 0, ran.err)
        if os.name == "posix":
            self.assertEqual(self.destination.stat().st_mode & 0o777, 0o755)

    def assert_refused_unwritten(self, destination: Path, reason: str) -> cli.Ran:
        """install refuses `destination` for `reason`, before anything is written."""
        ran = self.install("--export-destination", str(destination))
        self.assertEqual(ran.code, 2)
        self.assertIn(f"export_destination {reason}", ran.err)
        self.assertIn(str(destination), ran.err)
        self.assertFalse(store_config.config_path(self.kit.home).exists())
        self.assertEqual(self.kit.launchd.loaded, set())
        return ran

    def test_install_refuses_a_destination_that_is_a_file(self) -> None:
        self.destination.touch()
        self.assert_refused_unwritten(self.destination, "is not a folder")

    def test_install_refuses_a_destination_that_is_a_dangling_link(self) -> None:
        self.destination.symlink_to(self.kit.home / "nowhere")
        self.assert_refused_unwritten(self.destination, "is not a folder")

    def test_install_refuses_a_destination_it_cannot_make(self) -> None:
        blocker = self.kit.home / "blocker"
        blocker.touch()
        self.assert_refused_unwritten(blocker / "exports", "cannot be made")

    def test_a_later_install_keeps_what_it_is_not_given(self) -> None:
        data = self.kit.home / "listen data"
        first = self.install(
            "--export-destination", str(self.destination), "--data-dir", str(data)
        )
        self.assertEqual(first.code, 0, first.err)
        self.assertEqual(self.install("--export-time", "07:00").code, 0)
        config = store_config.load_config(self.kit.home, self.kit.git.run)
        self.assertEqual(
            (config.export_destination, config.data_dir), (self.destination, data)
        )
        self.assertEqual(config.export_time, "07:00")

    def test_a_bad_option_value_writes_nothing(self) -> None:
        cases = [
            ("--export-destination", "relative/out"),
            ("--export-destination", str(self.destination), "--export-time", "9am"),
            ("--export-destination", str(self.destination), "--port", "22"),
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                ran = self.install(*argv)
                self.assertEqual(ran.code, 2)
                self.assertTrue(ran.err.startswith("ERROR: install: "), ran.err)
                self.assertFalse(store_config.config_path(self.kit.home).exists())

    def test_the_relay_s_configured_port_writes_nothing(self) -> None:
        port = kits.free_user_port()
        cli.write_relay_port(self.kit, port)
        ran = self.install(
            "--export-destination", str(self.destination), "--port", str(port)
        )
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: install: ", ran.err)
        self.assertIn("must differ", ran.err)
        self.assertFalse(store_config.config_path(self.kit.home).exists())

    @unittest.skipIf(
        sys.platform == "win32", "Windows paths are UTF-16 and cannot hold raw bytes"
    )
    def test_a_path_that_is_not_utf8_writes_nothing(self) -> None:
        not_utf8 = os.fsdecode(bytes(self.destination) + b"-\xff")
        ran = self.install("--export-destination", not_utf8)
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: install: export_destination is not UTF-8 text", ran.err)
        self.assertFalse(store_config.config_path(self.kit.home).exists())

    def test_a_linked_worktree_writes_nothing(self) -> None:
        self.kit.git.git_dir = "/repo/.git/worktrees/lane"
        self.kit.git.common_dir = "/repo/.git"
        ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 2)
        self.assertIn("linked git worktree", ran.err)
        self.assertFalse(store_config.config_path(self.kit.home).exists())
        self.assertFalse(store_token.token_path(self.kit.home).exists())

    def test_install_asks_git_about_the_worktree_once(self) -> None:
        ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 0, ran.err)
        asked = [call for call in self.kit.git.calls if "--git-common-dir" in call]
        self.assertEqual(len(asked), 1)

    def test_a_config_that_reads_back_otherwise_is_refused(self) -> None:
        wrong = kits.default_config(self.kit)
        with mock.patch.object(store_config, "load_config", side_effect=[wrong, wrong]):
            ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 2)
        self.assertIn("the config read back differs", ran.err)

    def test_launchd_that_never_loads_exits_2(self) -> None:
        self.kit.launchd.unknown.add(store_agents.SERVER_LABEL)
        ran = self.install("--export-destination", str(self.destination))
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: local.listensmith.store", ran.err)


class UninstallTests(unittest.TestCase):
    """uninstall removes both agents and keeps data, config and token."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        destination = self.kit.home / "exports"
        installed = cli.run_cli(
            self.kit, "install", "--export-destination", str(destination)
        )
        self.assertEqual(installed.code, 0, installed.err)

    def test_uninstall_keeps_config_and_token(self) -> None:
        ran = cli.run_cli(self.kit, "uninstall")
        self.assertEqual(ran.code, 0, ran.err)
        self.assertEqual(self.kit.launchd.loaded, set())
        self.assertTrue(store_config.config_path(self.kit.home).is_file())
        self.assertTrue(store_token.token_path(self.kit.home).is_file())
        self.assertIn("data, config and token kept", ran.out)

    def test_launchd_that_will_not_unload_exits_2(self) -> None:
        self.kit.launchd.unknown.add(store_agents.EXPORT_LABEL)
        ran = cli.run_cli(self.kit, "uninstall")
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: ", ran.err)


class StatusCommandTests(unittest.TestCase):
    """status exits with its verdict; --session-check always exits 0."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)

    def test_status_prints_and_exits_2_when_not_installed(self) -> None:
        ran = cli.run_cli(self.kit, "status")
        self.assertEqual(ran.code, 2)
        self.assertIn("listensmith store: CANNOT JUDGE (exit 2)", ran.out)
        self.assertIn("- cannot judge: not installed", ran.out)

    def test_the_session_check_is_silent_when_not_installed(self) -> None:
        ran = cli.run_cli(self.kit, "status", "--session-check")
        self.assertEqual((ran.code, ran.out), (0, ""))

    def test_the_session_check_exits_0_with_reasons(self) -> None:
        installed = cli.run_cli(
            self.kit, "install", "--export-destination", str(self.kit.home / "x")
        )
        self.assertEqual(installed.code, 0, installed.err)
        self.kit.launchd.loaded.clear()
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        ran = cli.run_cli(self.kit, "status", "--session-check")
        self.assertEqual(ran.code, 0)
        self.assertIn("listensmith store: needs attention -- the server agent", ran.out)
        self.assertEqual(cli.run_cli(self.kit, "status").code, 1)


class StatusJsonTests(unittest.TestCase):
    """status --json prints one JSON object and exits as status does."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)

    def test_json_is_one_line_with_the_text_forms_exit(self) -> None:
        ran = cli.run_cli(self.kit, "status", "--json")
        self.assertEqual(ran.code, cli.run_cli(self.kit, "status").code)
        lines = ran.out.splitlines()
        self.assertEqual(len(lines), 1)
        made = json.loads(lines[0])
        self.assertEqual((made["tool"], made["exit_code"]), ("store", ran.code))
        self.assertEqual(made["verdict"], "cannot judge")

    def test_json_gathers_within_the_json_budget_and_text_unbounded(self) -> None:
        with mock.patch.object(
            store_status, "gather_status", wraps=store_status.gather_status
        ) as gathered:
            cli.run_cli(self.kit, "status", "--json")
            cli.run_cli(self.kit, "status")
        budgets = [call.kwargs.get("budget_s") for call in gathered.call_args_list]
        self.assertEqual(budgets, [store_report.JSON_BUDGET_S, None])

    def test_the_json_budget_fits_inside_the_monitors_limit(self) -> None:
        source = Path(store.__file__).resolve().parent.parent / _STATUS_COMMANDS
        limit = _MONITOR_LIMIT.search(source.read_text("utf-8"))
        assert limit is not None, f"no timeoutSeconds in {source}"
        self.assertLess(store_report.JSON_BUDGET_S, float(limit["seconds"]))

    def test_json_with_the_session_check_is_refused(self) -> None:
        ran = cli.run_cli(self.kit, "status", "--json", "--session-check")
        self.assertEqual((ran.code, ran.out), (2, ""))
        self.assertIn("not allowed with", ran.err)


class ParserTests(unittest.TestCase):
    """Every subcommand's help shows its defaults and the epilog; misuse exits 2."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)

    def test_every_subcommand_help_shows_defaults_and_prerequisites(self) -> None:
        for command in COMMANDS:
            with self.subTest(command=command):
                ran = cli.run_cli(self.kit, command, "--help")
                self.assertEqual(ran.code, 0)
                self.assertIn(f"usage: listensmith store {command}", ran.out)
                self.assertIn("Prerequisites:", ran.out)
        serve = cli.run_cli(self.kit, "serve", "--help").out
        self.assertIn("the config's port when left out", " ".join(serve.split()))
        install = cli.run_cli(self.kit, "install", "--help").out
        self.assertIn("05:40 when never set", " ".join(install.split()))
        status = " ".join(cli.run_cli(self.kit, "status", "--help").out.split())
        self.assertIn("nothing when healthy or not installed;", status)

    def test_the_help_names_each_file_from_the_config_folder_as_a_tilde(self) -> None:
        text = " ".join(cli.run_cli(self.kit, "install", "--help").out.split())
        shown = store_config.HELP_HOME
        for path in (
            store_config.config_path(shown),
            store_token.token_path(shown),
            store_config.default_data_dir(shown),
        ):
            with self.subTest(path=path):
                self.assertIn(str(path), text)
        self.assertNotIn(str(self.kit.home), text)

    def test_every_subcommand_help_states_the_exit_codes_store_md_gives(self) -> None:
        documented = documented_exit_codes()
        self.assertEqual(parser_commands(), set(COMMANDS))
        self.assertEqual(set(documented), set(COMMANDS))
        for command in COMMANDS:
            with self.subTest(command=command):
                text = " ".join(cli.run_cli(self.kit, command, "--help").out.split())
                self.assertIn("Exit codes:", text)
                self.assertEqual(stated_exit_codes(text), documented[command])
        top = " ".join(cli.run_cli(self.kit, "--help").out.split())
        self.assertEqual(stated_exit_codes(top), set().union(*documented.values()))

    def test_the_top_level_help_lists_the_commands(self) -> None:
        ran = cli.run_cli(self.kit, "--help")
        self.assertEqual(ran.code, 0)
        for command in COMMANDS:
            self.assertIn(command, ran.out)

    def test_the_top_level_help_states_the_exit_codes(self) -> None:
        text = " ".join(cli.run_cli(self.kit, "--help").out.split())
        self.assertIn("Prerequisites:", text)
        self.assertIn("Exit codes: 0 done or, for status, healthy;", text)
        self.assertIn("1 a refused import item or correction,", text)
        self.assertIn("2 could not run, refused, or, for status, cannot judge,", text)

    def test_an_unknown_option_or_no_command_exits_2(self) -> None:
        for argv in (("status", "--loudly"), (), ("serve", "--port", "x")):
            with self.subTest(argv=argv):
                self.assertEqual(cli.run_cli(self.kit, *argv).code, 2)

    def test_no_argv_and_no_host_read_the_command_line_and_the_real_host(self) -> None:
        argv = ["store.py", "status", "--session-check"]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(store, "real_host", return_value=self.kit.host) as real,
            mock.patch.object(store.stdio_utf8, "force_utf8_streams") as forced,
        ):
            self.assertEqual(store.main(), 0)
        real.assert_called_once_with()
        forced.assert_called_once_with(sys.stdout, sys.stderr)

    def test_main_runs_on_the_host_it_is_given(self) -> None:
        built = AssertionError("main built the real host")
        with (
            mock.patch.object(store, "real_host", side_effect=built),
            mock.patch.object(store.stdio_utf8, "force_utf8_streams"),
        ):
            code = store.main(["status"], prog="listensmith store", host=self.kit.host)
        self.assertEqual(code, 2)
        self.assertIn(
            "listensmith store: CANNOT JUDGE (exit 2)", self.kit.out.getvalue()
        )

    def test_a_launchd_error_is_one_error_line(self) -> None:
        error = launchd_agent.LaunchdError("invented")
        with mock.patch.object(store_agents, "uninstall", side_effect=error):
            ran = cli.run_cli(self.kit, "uninstall")
        self.assertEqual(ran.err, "ERROR: invented\n")

    def test_an_error_the_system_raises_is_one_error_line(self) -> None:
        errors: list[tuple[Exception, str]] = [
            (
                PermissionError(13, "Permission denied"),
                "PermissionError: Permission denied",
            ),
            (OSError("invented"), "OSError: invented"),
            (
                sqlite3.OperationalError("database is locked"),
                "OperationalError: database is locked",
            ),
        ]
        for error, text in errors:
            with (
                self.subTest(error=text),
                mock.patch.object(store_agents, "uninstall", side_effect=error),
            ):
                # A fresh kit each time, so each run's stderr stands alone.
                ran = cli.run_cli(kits.make_kit(self), "uninstall")
                self.assertEqual(ran.code, 2)
                self.assertEqual(
                    ran.err, f"ERROR: store uninstall could not run ({text})\n"
                )

    def test_any_other_exception_escapes_main(self) -> None:
        error = RuntimeError("invented")
        with (
            mock.patch.object(store_agents, "uninstall", side_effect=error),
            self.assertRaises(RuntimeError) as caught,
        ):
            cli.run_cli(self.kit, "uninstall")
        self.assertIs(caught.exception, error)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
