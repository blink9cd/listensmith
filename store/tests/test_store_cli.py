"""The store's data commands through `store.main`: serve, import, export and correct.

Every command runs on a fake host (`_store_cli_fixtures.run_cli`): a temporary home, a
fake launchd and a fake git. Destinations are temporary folders.
"""

from __future__ import annotations

import os
import socket
import sqlite3
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
from _store_fixtures import PLAY_A, PLAY_B  # noqa: E402
import contract  # noqa: E402 - on sys.path once the fixtures are imported
import run_lock  # noqa: E402 - on sys.path once the fixtures are imported
import store_cli  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_correct  # noqa: E402 - on sys.path once the fixtures are imported
import store_export  # noqa: E402 - on sys.path once the fixtures are imported
import store_server  # noqa: E402 - on sys.path once the fixtures are imported
import store_token  # noqa: E402 - on sys.path once the fixtures are imported

#: The contract's invented sample records.
SAMPLES = Path(contract.__file__).resolve().parent / "samples"
#: A correction ID the tests supply nowhere, so it is never held.
UNKNOWN_ID = "7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d"
#: An invented value a finding quotes, which no launchd-run command may print.
QUOTED_TITLE = "Invented Harbor Lights"
#: A folder the owner may read and enter but not write.
READ_ONLY = 0o500
#: Root writes through any mode, so a folder's mode refuses nothing there. os.geteuid
#: exists only off Windows, and the gate type-checks for win32 too, hence the getattr.
_GETEUID = getattr(os, "geteuid", None)
AS_ROOT = _GETEUID is not None and _GETEUID() == 0


def make_read_only(test: unittest.TestCase, folder: Path) -> None:
    """Make `folder` unwritable until `test` ends, when its mode is restored."""
    mode = stat.S_IMODE(folder.stat().st_mode)
    folder.chmod(READ_ONLY)
    test.addCleanup(folder.chmod, mode)


class ServeTests(unittest.TestCase):
    """serve makes the token, binds the configured port and serves until stopped."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = cli.write_config(self.kit)
        self.bound: list[int] = []

    def fake_serve(self, server: store_server.StoreServer, *, out: object) -> int:
        """Stand in for serving: note the port, close the socket, and return 0."""
        self.bound.append(server.server_address[1])
        self.assertEqual(server.server_address[0], "127.0.0.1")
        server.server_close()
        return 0

    def serve(self, *argv: str) -> cli.Ran:
        """Run serve with `serve_until_stopped` replaced by `fake_serve`."""
        with mock.patch.object(
            store_server, "serve_until_stopped", side_effect=self.fake_serve
        ):
            return cli.run_cli(self.kit, "serve", *argv)

    def test_serve_uses_the_configured_port_and_makes_the_token(self) -> None:
        self.assertEqual(self.serve().code, 0)
        self.assertEqual(self.bound, [self.config.port])
        token_file = store_token.token_path(self.kit.home)
        store_token.read_token(token_file, uid=kits.UID)
        self.assertTrue(store_config.database_path(self.config).is_file())

    def test_the_port_option_wins(self) -> None:
        port = kits.free_user_port()
        self.assertEqual(self.serve("--port", str(port)).code, 0)
        self.assertEqual(self.bound, [port])

    def test_a_port_the_contract_refuses_exits_2(self) -> None:
        ran = self.serve("--port", "80")
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: --port: store_port 80", ran.err)

    def test_serve_refuses_the_relay_s_configured_port(self) -> None:
        cli.write_relay_port(self.kit, self.config.port)
        ran = self.serve()
        self.assertEqual(ran.code, 2)
        self.assertIn("must differ", ran.err)
        other = kits.free_user_port()
        cli.write_relay_port(self.kit, other)
        ran = self.serve("--port", str(other))
        self.assertEqual(ran.code, 2)
        self.assertIn("ERROR: --port: ", ran.err)
        self.assertEqual(self.bound, [])

    def test_with_the_port_option_only_it_is_checked_against_the_relay(self) -> None:
        cli.write_relay_port(self.kit, self.config.port)
        ports = iter(kits.free_user_port, None)
        port = next(port for port in ports if port != self.config.port)
        self.assertEqual(self.serve("--port", str(port)).code, 0)
        self.assertEqual(self.bound, [port])

    def test_a_start_failure_names_its_reason_never_a_path(self) -> None:
        data = str(self.config.data_dir)
        failure = PermissionError(13, "Permission denied", data)
        with mock.patch.object(store_server, "make_server", side_effect=failure):
            ran = self.serve()
        self.assertEqual(ran.code, 2)
        self.assertEqual(
            ran.err,
            "ERROR: the store cannot start (PermissionError: Permission denied)\n",
        )

    def test_a_port_in_use_exits_2(self) -> None:
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", self.config.port))
            holder.listen()
            ran = self.serve()
        self.assertEqual(ran.code, 2)
        self.assertRegex(
            ran.err, r"ERROR: the store cannot start \((OS|Permission)Error"
        )
        self.assertEqual(self.bound, [])


class ImportTests(unittest.TestCase):
    """import prints one line per item and exits by what went in."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        cli.write_config(self.kit)

    def test_a_valid_record_imports_and_exits_0(self) -> None:
        path = SAMPLES / "valid" / "single-local-file.json"
        ran = cli.run_cli(self.kit, "import", "--path", str(path))
        self.assertEqual(ran.code, 0, ran.err)
        self.assertEqual(
            ran.out.splitlines(),
            [
                f"ok  listens  {path}: 1 accepted, 0 repeats, 0 conflicts",
                "1 items: 1 ok, 0 refused",
            ],
        )

    def test_a_refused_record_exits_1(self) -> None:
        path = SAMPLES / "invalid" / "missing-artist.json"
        ran = cli.run_cli(self.kit, "import", "--path", str(path))
        self.assertEqual(ran.code, 1)
        self.assertIn("1 items: 0 ok, 1 refused", ran.out)

    def test_a_path_that_does_not_exist_exits_2(self) -> None:
        missing = self.kit.home / "nowhere.json"
        ran = cli.run_cli(self.kit, "import", "--path", str(missing))
        self.assertEqual(ran.code, 2)
        self.assertEqual(ran.err, f"ERROR: {missing}: no such file or folder\n")

    def test_the_path_is_required(self) -> None:
        self.assertEqual(cli.run_cli(self.kit, "import").code, 2)

    @unittest.skipIf(
        AS_ROOT or sys.platform == "win32", "POSIX read-only folder enforcement"
    )
    def test_an_unwritable_data_folder_is_one_error_line(self) -> None:
        # The data folder's parent refuses the mkdir, an OSError the store raised.
        parent = store_config.default_data_dir(self.kit.home).parent
        parent.mkdir(parents=True)
        make_read_only(self, parent)
        path = SAMPLES / "valid" / "single-local-file.json"
        ran = cli.run_cli(self.kit, "import", "--path", str(path))
        self.assertEqual(ran.code, 2)
        self.assertEqual(
            ran.err,
            "ERROR: store import could not run (PermissionError: Permission denied)\n",
        )


class ExportTests(unittest.TestCase):
    """export writes a generation, refuses with no destination, and reports pruning."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.destination = self.kit.home / "exports"
        self.destination.mkdir()

    def configure(self) -> store_config.StoreConfig:
        """Write a config naming the temporary destination."""
        return cli.write_config(self.kit, export_destination=self.destination)

    def test_no_destination_refuses_with_the_w3_message(self) -> None:
        cli.write_config(self.kit)
        ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 2)
        self.assertEqual(ran.err, f"ERROR: {store_config.NO_DESTINATION}\n")
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_an_export_is_written_then_skipped_when_not_due(self) -> None:
        config = self.configure()
        ran = cli.run_cli(self.kit, "export", "--if-due")
        self.assertEqual(ran.code, 0, ran.err)
        generations = store_export.complete_generations(self.destination)
        self.assertEqual(len(generations), 1)
        self.assertIn(f"export written: {generations[0]}", ran.out)
        state = store_config.state_dir(config)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
        again = cli.run_cli(self.kit, "export", "--if-due")
        self.assertEqual(again.code, 0)
        self.assertIn("export skipped: one was already written today", again.out)

    def test_an_existing_state_folder_is_made_private_first(self) -> None:
        config = self.configure()
        state = store_config.state_dir(config)
        state.mkdir(parents=True)
        state.chmod(0o755)
        self.assertEqual(cli.run_cli(self.kit, "export").code, 0)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)

    def test_a_held_lock_exits_1(self) -> None:
        config = self.configure()
        state = store_config.prepare_state_dir(config)
        lock = run_lock.acquire(state / store_export.LOCK_NAME)
        assert lock is not None
        with lock:
            ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 1)
        self.assertIn("export locked: another export is running", ran.out)

    def test_pruning_failures_are_reported_without_changing_the_exit(self) -> None:
        self.configure()
        result = store_export.ExportResult(
            store_export.WRITTEN,
            self.destination / "listensmith-export-20261109T143000",
            (self.destination / "listensmith-export-20261101T143000",),
            prune_failed=(self.destination / "listensmith-export-20261102T143000",),
        )
        with mock.patch.object(store_export, "run_export", return_value=result):
            ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 0)
        self.assertIn(f"pruned: {result.pruned[0]}", ran.out)
        self.assertIn(
            f"could not prune {result.prune_failed[0]}; the next export retries it",
            ran.out,
        )

    def test_unplanned_pruning_is_reported_without_changing_the_exit(self) -> None:
        self.configure()
        result = store_export.ExportResult(
            store_export.WRITTEN, self.destination / "g", (), prune_unplanned=True
        )
        with mock.patch.object(store_export, "run_export", return_value=result):
            ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 0)
        self.assertIn("pruning did not run: the destination could not be read", ran.out)

    def test_the_relay_s_configured_port_never_stops_an_export(self) -> None:
        config = self.configure()
        cli.write_relay_port(self.kit, config.port)
        ran = cli.run_cli(self.kit, "export", "--if-due")
        self.assertEqual(ran.code, 0, ran.err)
        self.assertEqual(len(store_export.complete_generations(self.destination)), 1)

    def test_a_last_json_folder_refuses_before_writing(self) -> None:
        config = self.configure()
        state = store_config.prepare_state_dir(config)
        (state / store_export.LAST_NAME).mkdir()
        ran = cli.run_cli(self.kit, "export", "--if-due")
        self.assertEqual(ran.code, 2)
        self.assertEqual(len(ran.err.splitlines()), 1, ran.err)
        self.assertTrue(ran.err.startswith("ERROR: "), ran.err)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_a_refused_export_exits_2(self) -> None:
        self.configure()
        self.destination.rmdir()
        ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 2)
        self.assertTrue(ran.err.startswith("ERROR: "), ran.err)

    def test_an_export_that_cannot_run_exits_2(self) -> None:
        self.configure()
        failure = PermissionError(13, "Permission denied")
        with mock.patch.object(store_export, "run_export", side_effect=failure):
            ran = cli.run_cli(self.kit, "export")
        self.assertEqual(ran.code, 2)
        self.assertEqual(
            ran.err,
            "ERROR: the export could not run (PermissionError: Permission denied)\n",
        )


class CorrectTests(unittest.TestCase):
    """correct makes, undoes and lists corrections; a refusal exits 1."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = cli.write_config(self.kit)
        cli.hold_listen(self.config, play_id=PLAY_A)

    def correct(self, *argv: str) -> cli.Ran:
        """Run correct with `argv`."""
        return cli.run_cli(self.kit, "correct", *argv)

    def made_id(self, ran: cli.Ran) -> str:
        """The correction ID a successful make printed."""
        self.assertEqual(ran.code, 0, ran.err)
        return ran.out.split()[1].rstrip(":")

    def test_ignore_then_list_then_undo(self) -> None:
        made = self.made_id(
            self.correct("--client", "scrobbler", "--play-id", PLAY_A, "--ignore")
        )
        listed = self.correct("--list")
        self.assertEqual(listed.code, 0)
        self.assertIn(f"{made}  ignore  scrobbler  {PLAY_A}", listed.out)
        self.assertIn("active", listed.out)
        undone = self.correct("--undo", made)
        self.assertEqual(undone.code, 0)
        self.assertIn(f"correction {made} undone", undone.out)
        self.assertIn("undone 20", self.correct("--list").out)

    def test_an_amend_is_made(self) -> None:
        amend = '{"track_name": "Harbor Lights (Live)"}'
        made = self.made_id(
            self.correct(
                "--client", "scrobbler", "--play-id", PLAY_A, "--amend-json", amend
            )
        )
        self.assertIn(
            '"track_name": "Harbor Lights (Live)"', self.correct("--list").out
        )
        self.assertRegex(made, "^[0-9a-f-]{36}$")

    def test_an_amend_that_is_not_json_exits_1_without_echoing_it(self) -> None:
        ran = self.correct(
            "--client", "scrobbler", "--play-id", PLAY_A, "--amend-json", "{Harbor"
        )
        self.assertEqual(ran.code, 1)
        self.assertTrue(ran.err.startswith("ERROR: --amend-json is not JSON"), ran.err)
        self.assertNotIn("Harbor", ran.err)

    def test_an_amend_the_contract_refuses_prints_its_findings(self) -> None:
        ran = self.correct(
            "--client",
            "scrobbler",
            "--play-id",
            PLAY_A,
            "--amend-json",
            '{"artist_name": ""}',
        )
        self.assertEqual(ran.code, 1)
        self.assertTrue(ran.err.startswith("ERROR: "), ran.err)
        self.assertIn("  finding: ", ran.err)

    def test_a_play_not_held_exits_1(self) -> None:
        ran = self.correct("--client", "scrobbler", "--play-id", PLAY_B, "--ignore")
        self.assertEqual(ran.code, 1)
        self.assertIn("ERROR: no listen held", ran.err)

    def test_undoing_an_unknown_correction_exits_1(self) -> None:
        ran = self.correct("--undo", UNKNOWN_ID)
        self.assertEqual(ran.code, 1)
        self.assertIn(f"no correction {UNKNOWN_ID}", ran.err)

    def test_an_empty_list_says_so(self) -> None:
        self.assertEqual(self.correct("--list").out, "no corrections\n")

    def test_a_time_past_every_calendar_lists_as_out_of_range(self) -> None:
        # A restored correction's integer times fit 64 bits, past every calendar.
        made = self.made_id(
            self.correct("--client", "scrobbler", "--play-id", PLAY_A, "--ignore")
        )
        self.assertEqual(self.correct("--undo", made).code, 0)
        conn = sqlite3.connect(store_config.database_path(self.config))
        with conn:
            conn.execute(
                "UPDATE corrections SET made_at = ?, undone_at = ?", (2**62,) * 2
            )
        conn.close()
        listed = self.correct("--list")
        self.assertEqual(listed.code, 0, listed.err)
        self.assertIn("made out of range  undone out of range", listed.out)

    @unittest.skipIf(
        AS_ROOT or sys.platform == "win32", "POSIX read-only folder enforcement"
    )
    def test_list_with_an_unwritable_data_folder_is_one_error_line(self) -> None:
        # The database exists, but sqlite cannot open it for writing: an sqlite3.Error.
        make_read_only(self, self.config.data_dir)
        ran = self.correct("--list")
        self.assertEqual(ran.code, 2)
        self.assertRegex(
            ran.err, r"^ERROR: store correct could not run \(\w+Error: .+\)\n$"
        )

    def test_corrupt_amend_json_exits_2_without_traceback(self) -> None:
        made = self.made_id(
            self.correct(
                "--client",
                "scrobbler",
                "--play-id",
                PLAY_A,
                "--amend-json",
                '{"track_name": "Harbor Lights"}',
            )
        )
        for index, (bad, err_type) in enumerate(
            (("[1,2]", "ValueError"), ("{bad", "JSONDecodeError"))
        ):
            dest = self.kit.home / f"exports-{index}"
            dest.mkdir()
            cli.write_config(self.kit, export_destination=dest)
            conn = sqlite3.connect(store_config.database_path(self.config))
            with conn:
                conn.execute(
                    "UPDATE corrections SET amend = ? WHERE id = ?", (bad, made)
                )
            conn.close()
            for argv in (
                ("correct", "--list"),
                ("correct", "--recent"),
                ("correct", "--undo", made),
                ("export",),
            ):
                with self.subTest(bad=bad, argv=argv):
                    self.kit.err.truncate(0)
                    self.kit.err.seek(0)
                    ran = cli.run_cli(self.kit, *argv)
                    self.assertEqual(ran.code, 2)
                    self.assertIn(
                        f"ERROR: store {argv[0]} could not run ({err_type}:", ran.err
                    )

    def test_misused_forms_exit_2(self) -> None:
        cases = [
            ("--client", "scrobbler", "--ignore"),
            ("--play-id", PLAY_A, "--ignore"),
            ("--client", "scrobbler", "--play-id", PLAY_A, "--list"),
            ("--client", "scrobbler", "--undo", UNKNOWN_ID),
            ("--ignore", "--list"),
            (),
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                self.assertEqual(self.correct(*argv).code, 2)


class LaunchdOutputTests(unittest.TestCase):
    """What launchd runs writes to log files, so no finding ever reaches its output."""

    def test_serve_and_export_never_print_a_finding(self) -> None:
        finding = contract.Finding("payload/0/track_name", f"invented {QUOTED_TITLE}")
        refusal = store_correct.CorrectionError("invented rule", [finding])
        for name, argv in (
            ("run_serve", ("serve",)),
            ("run_export", ("export", "--if-due")),
        ):
            with (
                self.subTest(command=argv[0]),
                mock.patch.object(store_cli, name, side_effect=refusal),
            ):
                ran = cli.run_cli(kits.make_kit(self), *argv)
                self.assertIn("ERROR: invented rule", ran.err)
                self.assertNotIn(QUOTED_TITLE, ran.out + ran.err)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
