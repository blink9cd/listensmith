"""`store_agents`: both plists exactly, install and uninstall order, the worktree refusal."""

from __future__ import annotations

import dataclasses
import plistlib
import stat
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import os_schedule_gen  # noqa: E402 - on sys.path once the fixtures are imported
import store_agents  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported


def decoded(data: bytes) -> dict[str, object]:
    """A plist's bytes as the dictionary launchd reads."""
    value = plistlib.loads(data)
    assert isinstance(value, dict)
    return value


class PlistTests(unittest.TestCase):
    """Each plist holds exactly the keys and values the agents need."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)
        self.script = self.kit.host.store_script
        self.logs = store_config.state_dir(self.config) / "logs"

    def test_the_server_plist(self) -> None:
        expected = {
            "Label": "local.listensmith.store",
            "ProgramArguments": [kits.PYTHON, str(self.script), "serve"],
            "WorkingDirectory": str(self.script.parent),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ProcessType": "Background",
            "StandardOutPath": str(self.logs / "server.out.log"),
            "StandardErrorPath": str(self.logs / "server.err.log"),
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin"},
        }
        plist = store_agents.server_plist(self.kit.host, self.config)
        self.assertEqual(decoded(plist), expected)

    def test_the_export_plist(self) -> None:
        config = dataclasses.replace(self.config, export_time="06:05")
        expected = {
            "Label": "local.listensmith.export.daily",
            "ProgramArguments": [
                kits.PYTHON,
                str(self.script),
                "export",
                "--if-due",
            ],
            "StartCalendarInterval": {"Hour": 6, "Minute": 5},
            "RunAtLoad": True,
            "WorkingDirectory": str(self.script.parent),
            "StandardOutPath": str(self.logs / "export.out.log"),
            "StandardErrorPath": str(self.logs / "export.err.log"),
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin"},
        }
        self.assertEqual(
            decoded(store_agents.export_plist(self.kit.host, config)), expected
        )

    def test_an_export_time_no_schedule_reads_is_refused(self) -> None:
        config = dataclasses.replace(self.config, export_time="noon")
        with self.assertRaisesRegex(store_config.ConfigError, "export_time"):
            store_agents.export_plist(self.kit.host, config)


class InstallTests(unittest.TestCase):
    """Install loads the server, then the export; uninstall the reverse."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)

    def plist(self, label: str) -> Path:
        """Where `label`'s plist lands in the kit's home."""
        return os_schedule_gen.launchd_plist_path(self.kit.home, label)

    def test_install_loads_the_server_then_the_export(self) -> None:
        store_agents.install(self.kit.host, self.config)
        server, export = store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL
        uid = kits.UID
        self.assertEqual(
            self.kit.launchd.verbs(),
            [
                ("bootout", f"gui/{uid}/{server}"),
                ("bootstrap", server),
                ("bootout", f"gui/{uid}/{export}"),
                ("bootstrap", export),
            ],
        )
        self.assertEqual(self.kit.launchd.loaded, {server, export})
        self.assertEqual(
            self.plist(server).read_bytes(),
            store_agents.server_plist(self.kit.host, self.config),
        )
        self.assertTrue(self.plist(export).is_file())

    def test_install_makes_the_private_log_folder(self) -> None:
        store_agents.install(self.kit.host, self.config)
        logs = store_config.state_dir(self.config) / "logs"
        self.assertTrue(logs.is_dir())
        self.assertEqual(stat.S_IMODE(logs.stat().st_mode), 0o700)
        state = store_config.state_dir(self.config)
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)

    def test_a_server_that_never_loads_stops_before_the_export(self) -> None:
        self.kit.launchd.unknown.add(store_agents.SERVER_LABEL)
        with self.assertRaises(launchd_agent.LaunchdError):
            store_agents.install(self.kit.host, self.config)
        self.assertFalse(self.plist(store_agents.EXPORT_LABEL).exists())

    def test_a_linked_worktree_is_refused_before_anything_is_written(self) -> None:
        self.kit.git.git_dir = "/repo/.git/worktrees/lane"
        self.kit.git.common_dir = "/repo/.git"
        with self.assertRaisesRegex(
            store_agents.InstallError,
            "run install from a clone, not a linked git worktree",
        ):
            store_agents.install(self.kit.host, self.config)
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertFalse(self.plist(store_agents.SERVER_LABEL).exists())
        call = self.kit.git.calls[0]
        self.assertEqual(
            call[:3], ["git", "-C", str(self.kit.host.store_script.parent)]
        )

    def test_relative_git_answers_resolve_against_the_script_folder(self) -> None:
        self.kit.git.git_dir = "../.git"
        self.kit.git.common_dir = str(self.kit.host.store_script.parent.parent / ".git")
        store_agents.refuse_linked_worktree(self.kit.host)

    def test_a_folder_outside_any_repository_may_install(self) -> None:
        self.kit.git.dir_rc = kits.NOT_A_REPO_RC
        store_agents.refuse_linked_worktree(self.kit.host)

    def test_a_mount_point_variant_may_install(self) -> None:
        self.kit.git.dir_rc = kits.NOT_A_REPO_RC
        self.kit.git.dir_err = kits.MOUNT_POINT_ERR
        store_agents.refuse_linked_worktree(self.kit.host)

    def test_a_pruned_linked_worktree_refuses(self) -> None:
        self.kit.git.dir_rc = kits.NOT_A_REPO_RC
        self.kit.git.dir_err = kits.PRUNED_WORKTREE_ERR
        with self.assertRaisesRegex(store_agents.InstallError, "git could not say"):
            store_agents.refuse_linked_worktree(self.kit.host)

    def test_a_git_failure_other_than_not_a_repository_refuses(self) -> None:
        self.kit.git.dir_rc = kits.NOT_A_REPO_RC
        self.kit.git.dir_err = kits.OTHER_FAILURE_ERR
        with self.assertRaisesRegex(store_agents.InstallError, "git could not say"):
            store_agents.refuse_linked_worktree(self.kit.host)

    def test_a_short_git_answer_refuses(self) -> None:
        for out in ("", ".git\n"):
            self.kit.git.dir_out = out
            with (
                self.subTest(out=out),
                self.assertRaisesRegex(store_agents.InstallError, "git could not say"),
            ):
                store_agents.refuse_linked_worktree(self.kit.host)

    def test_git_that_cannot_answer_refuses_the_install(self) -> None:
        self.kit.git.error = subprocess.TimeoutExpired(["git"], 5.0)
        with self.assertRaisesRegex(store_agents.InstallError, "could not ask git"):
            store_agents.install(self.kit.host, self.config)

    def test_uninstall_removes_the_export_then_the_server(self) -> None:
        store_agents.install(self.kit.host, self.config)
        self.kit.launchd.calls.clear()
        store_agents.uninstall(self.kit.host)
        server, export = store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL
        targets = [label for verb, label in self.kit.launchd.verbs()]
        self.assertEqual(
            targets, [f"gui/{kits.UID}/{export}", f"gui/{kits.UID}/{server}"]
        )
        self.assertEqual(self.kit.launchd.loaded, set())
        self.assertFalse(self.plist(server).exists())
        self.assertFalse(self.plist(export).exists())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
