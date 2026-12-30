"""Windows runtime parity: `store_host`, portable commands, loopback `status`, and Task Scheduler delegation."""

from __future__ import annotations

import dataclasses
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
from _store_fixtures import PLAY_A, listen, record  # noqa: E402
import launchd_agent  # noqa: E402 - on sys.path once fixtures is imported
import store_config  # noqa: E402 - on sys.path once fixtures is imported
import store_export  # noqa: E402 - on sys.path once fixtures is imported
import store_host  # noqa: E402 - on sys.path once fixtures is imported
import store_report  # noqa: E402 - on sys.path once fixtures is imported
import store_server  # noqa: E402 - on sys.path once fixtures is imported
import store_status  # noqa: E402 - on sys.path once fixtures is imported
import store_token  # noqa: E402 - on sys.path once fixtures is imported
import store_win_agent  # noqa: E402 - on sys.path once fixtures is imported


def _windows_kit(test: unittest.TestCase) -> kits.Kit:
    """A fake host marked `win32` whose launchctl fails if ever called."""
    kit = kits.make_kit(test)

    def forbid_launchctl(
        argv: object, timeout: float
    ) -> launchd_agent.Launchctl:  # pragma: no cover - must never run
        raise AssertionError(f"launchctl must not be called on Windows: {argv!r}")

    win_launchctl = launchd_agent.Launchctl(
        run=forbid_launchctl,  # type: ignore[arg-type]
        uid=0,
        clock=kit.launchd.clock,
        sleep=kit.launchd.sleep,
    )
    host = dataclasses.replace(
        kit.host,
        uid=kit.host.uid,
        launchctl=win_launchctl,
        fstab=None,
        platform="win32",
    )
    return dataclasses.replace(kit, host=host)


class WindowsHostTests(unittest.TestCase):
    """`store_host` builds a Windows Host without `os.getuid()` or `launchctl`."""

    def test_real_host_on_simulated_win32_avoids_getuid_and_launchctl(self) -> None:
        script = Path("/invented/store.py")
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(
                launchd_agent,
                "real_launchctl",
                side_effect=AssertionError("must not call real_launchctl on win32"),
            ),
        ):
            host = store_host.real_host(script)
        self.assertEqual(host.platform, "win32")
        self.assertEqual(host.uid, 0)
        self.assertIsNone(host.fstab)
        with self.assertRaises(launchd_agent.LaunchdError):
            host.launchctl.run(["launchctl", "print"], 1.0)

    def test_install_and_uninstall_delegate_to_win_agent_on_windows(self) -> None:
        kit = _windows_kit(self)
        with mock.patch.object(
            store_win_agent, "install_windows_store", return_value=0
        ) as mocked_install:
            ran = cli.run_cli(kit, "install")
            self.assertEqual(ran.code, 0)
            mocked_install.assert_called_once_with(kit.host, port=None)
        with mock.patch.object(
            store_win_agent, "uninstall_windows_store", return_value=0
        ) as mocked_uninstall:
            ran = cli.run_cli(kit, "uninstall")
            self.assertEqual(ran.code, 0)
            mocked_uninstall.assert_called_once_with(kit.host)

    def test_portable_commands_work_on_windows_host(self) -> None:
        kit = _windows_kit(self)
        config = cli.write_config(kit, destination=None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()

        # serve
        bound: list[int] = []

        def fake_serve(server: store_server.StoreServer, *, out: object) -> int:
            bound.append(server.server_address[1])
            server.server_close()
            return 0

        with mock.patch.object(
            store_server, "serve_until_stopped", side_effect=fake_serve
        ):
            ran_serve = cli.run_cli(kit, "serve")
        self.assertEqual(ran_serve.code, 0, ran_serve.err)
        self.assertEqual(bound, [config.port])

        # import
        sample = root / "listen.json"
        sample.write_bytes(record(listen(play_id=PLAY_A)))
        ran_import = cli.run_cli(kit, "import", "--path", str(sample))
        self.assertEqual(ran_import.code, 0, ran_import.err)

        # export --output
        bundle = root / "handoff"
        ran_export = cli.run_cli(kit, "export", "--output", str(bundle))
        self.assertEqual(ran_export.code, 0, ran_export.err)

        # correct --list
        ran_correct = cli.run_cli(kit, "correct", "--list")
        self.assertEqual(ran_correct.code, 0, ran_correct.err)


class WindowsStatusTests(unittest.TestCase):
    """Windows `status` probes loopback HTTP without `launchctl` or macOS plists."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.config = cli.write_config(self.kit, destination=None)
        self.database = store_config.database_path(self.config)
        self.enterContext(
            mock.patch.object(
                store_win_agent, "read_windows_task_state", return_value="running"
            )
        )

    def test_status_reports_healthy_when_loopback_server_runs(self) -> None:
        token, _ = store_token.ensure_token(
            store_token.token_path(self.kit.home), uid=self.kit.host.uid
        )
        server = kits.serve_on_user_port(self, token=token, database=self.database)
        port = server.server_address[1]
        store_config.write_config(
            self.kit.home, dataclasses.replace(self.config, port=port)
        )
        report = store_status.gather_status(self.kit.host)
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        self.assertEqual(report.reasons, ())
        rows = dict(report.rows)
        self.assertIn(f"127.0.0.1:{port}", rows["server"])
        self.assertEqual(store_status.session_lines(self.kit.host), [])

    def test_status_reports_stopped_when_server_is_silent(self) -> None:
        port = kits.free_user_port()
        store_config.write_config(
            self.kit.home, dataclasses.replace(self.config, port=port)
        )
        report = store_status.gather_status(self.kit.host)
        self.assertEqual(report.exit_code, store_report.EXIT_ATTENTION)
        rows = dict(report.rows)
        self.assertEqual(rows["server"], "stopped")
        self.assertEqual(len(store_status.session_lines(self.kit.host)), 1)

    def test_status_handles_late_busy_other_and_bad_config(self) -> None:
        for answer, expected_exit in (
            (store_status.Answer.LATE, store_report.EXIT_TIMED_OUT),
            (store_status.Answer.BUSY, store_report.EXIT_ATTENTION),
            (store_status.Answer.OTHER, store_report.EXIT_ATTENTION),
        ):
            with self.subTest(answer=answer):
                with mock.patch.object(
                    store_status, "probe_patiently", return_value=answer
                ):
                    report = store_status.gather_status(self.kit.host)
                self.assertEqual(report.exit_code, expected_exit)

        store_config.config_path(self.kit.home).write_bytes(b"port = [")
        bad_report = store_status.gather_status(self.kit.host)
        self.assertEqual(bad_report.exit_code, store_report.EXIT_CANNOT_JUDGE)

    def test_private_folders_skip_posix_chmod_on_win32(self) -> None:
        folder = self.kit.home / "win-private"
        exclusive = self.kit.home / "win-exclusive"
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(Path, "chmod") as chmod,
        ):
            store_config.make_private_folder(folder)
            store_export.make_private_folder_exclusive(exclusive)
        self.assertTrue(folder.is_dir())
        self.assertTrue(exclusive.is_dir())
        chmod.assert_not_called()


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
