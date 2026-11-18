"""Tests for rl_agents: the relay's LaunchAgent, installed and removed on a fake host."""

from __future__ import annotations

import dataclasses
import plistlib
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures
import contract
import ln_paths
import rl_agents
import rl_app
import rl_config
import store_token
from _rl_host_fixtures import done

#: What the fake scutil answers for the Mac's LocalHostName.
MAC_NAME = "Invented-Mac"


class AgentTestCase(unittest.TestCase):
    """A fake host with an invented music folder and an answering scutil."""

    def setUp(self) -> None:
        self.kit = _rl_host_fixtures.make_kit(self)
        self.home = self.kit.home
        self.music = self.home / "Music" / "Albums"
        self.music.mkdir(parents=True)
        self.scutil = done(["scutil"], 0, f"{MAC_NAME}\n")
        self.scutil_calls: list[list[str]] = []
        self.host = dataclasses.replace(self.kit.host, run=self.answer)
        # The store's install makes the token; the relay's install needs it.
        store_token.ensure_token(store_token.token_path(self.home), uid=self.host.uid)

    def answer(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """scutil answers `self.scutil`; anything else goes to the fake git."""
        if Path(argv[0]).name == "scutil":
            self.scutil_calls.append(list(argv))
            return self.scutil
        return self.kit.git.run(argv, timeout)

    def install(
        self, roots: Sequence[Path] = (), local_name: str | None = None
    ) -> None:
        rl_agents.install(self.host, roots=roots, local_name=local_name)

    def config(self) -> rl_config.RelayConfig:
        config = rl_config.load_config(self.home, self.kit.git.run)
        assert config is not None
        return config


class PlistTest(AgentTestCase):
    def test_the_plist_runs_serve_kept_alive_with_logs_in_the_data_folder(self) -> None:
        plist = plistlib.loads(rl_agents.plist_bytes(self.host))
        self.assertEqual(plist["Label"], rl_agents.LABEL)
        self.assertEqual(
            plist["ProgramArguments"],
            [str(rl_app.app_executable(self.home)), str(self.host.script), "serve"],
        )
        self.assertTrue(plist["KeepAlive"])
        self.assertEqual(plist["WorkingDirectory"], str(self.host.script.parent))
        logs = ln_paths.store_data_dir(self.home) / "relay" / "logs"
        self.assertEqual(plist["StandardOutPath"], str(logs / "relay.out.log"))
        self.assertEqual(plist["StandardErrorPath"], str(logs / "relay.err.log"))
        self.assertEqual(
            plist["EnvironmentVariables"],
            {
                "PATH": "/usr/bin:/bin",
                "PYTHONPATH": rl_app.python_path(self.kit.interpreter),
            },
        )

    def test_the_relay_runs_at_standard_priority(self) -> None:
        # The live page and the Monitor wait on it, so launchd must not throttle it.
        plist = plistlib.loads(rl_agents.plist_bytes(self.host))
        self.assertEqual(plist["ProcessType"], "Standard")

    def test_the_label_and_the_plist_path(self) -> None:
        self.assertEqual(rl_agents.LABEL, "local.listensmith.relay")
        self.assertEqual(
            rl_agents.plist_path(self.home),
            self.home / "Library" / "LaunchAgents" / "local.listensmith.relay.plist",
        )


class InstallTest(AgentTestCase):
    def test_install_with_a_music_root_writes_the_config_and_loads_the_agent(
        self,
    ) -> None:
        other = self.home / "Other Music"
        other.mkdir()
        self.install([self.music, other], local_name="invented-mac.local")
        config = self.config()
        self.assertEqual(config.roots, (self.music, other))
        self.assertEqual(config.local_name, "invented-mac.local")
        self.assertEqual(config.port, contract.load_defaults().relay_port)
        self.assertEqual(config.idle_after_s, rl_config.DEFAULT_IDLE_AFTER_S)
        self.assertIn(rl_agents.LABEL, self.kit.launchd.loaded)
        self.assertTrue(rl_agents.plist_path(self.home).is_file())
        self.assertTrue(rl_agents.logs_dir(self.home).is_dir())
        self.assertEqual(self.scutil_calls, [])
        self.assertTrue(rl_app.app_executable(self.home).is_file())

    def test_install_builds_the_app_before_writing_the_config_or_the_plist(
        self,
    ) -> None:
        self.kit.tools.confirm_rc = 1
        with self.assertRaisesRegex(rl_agents.InstallError, "could not import"):
            self.install([self.music], local_name="invented-mac.local")
        self.assertFalse(rl_config.config_path(self.home).exists())
        self.assertFalse(rl_agents.plist_path(self.home).exists())
        self.assertFalse(rl_app.app_path(self.home).exists())
        self.assertEqual(self.kit.launchd.calls, [])

    def test_a_build_that_is_not_a_framework_refuses_to_install(self) -> None:
        interpreter = dataclasses.replace(self.kit.interpreter, framework=False)
        self.host = dataclasses.replace(self.host, interpreter=interpreter)
        with self.assertRaisesRegex(rl_agents.InstallError, "framework build"):
            self.install([self.music], local_name="invented-mac.local")
        self.assertFalse(rl_agents.plist_path(self.home).exists())
        self.assertEqual(self.kit.launchd.calls, [])

    def test_install_error_is_the_apps(self) -> None:
        self.assertIs(rl_agents.InstallError, rl_app.InstallError)

    def test_without_a_music_root_the_albums_folder_is_the_root(self) -> None:
        ln_paths.write_albums_dir(self.home, self.music)
        self.install(local_name="invented-mac.local")
        self.assertEqual(self.config().roots, (self.music,))

    def test_no_music_root_and_no_albums_folder_refuses(self) -> None:
        with self.assertRaisesRegex(rl_agents.InstallError, "--music-root") as caught:
            self.install(local_name="invented-mac.local")
        self.assertIn(
            "`python listensmith.py linernotes install --albums DIR`",
            str(caught.exception),
        )
        self.assertFalse(rl_config.config_path(self.home).exists())
        self.assertEqual(self.kit.launchd.loaded, set())

    def test_a_music_root_that_is_not_a_folder_refuses(self) -> None:
        with self.assertRaisesRegex(rl_agents.InstallError, "not a folder"):
            self.install([self.home / "absent"], local_name="invented-mac.local")
        self.assertFalse(rl_config.config_path(self.home).exists())

    def test_a_relative_or_tilde_root_is_made_absolute(self) -> None:
        self.install([Path("~/Music/Albums")], local_name="invented-mac.local")
        self.assertEqual(self.config().roots, (self.music,))

    def test_the_local_name_defaults_to_scutils_lower_cased_with_local(
        self,
    ) -> None:
        self.install([self.music])
        self.assertEqual(self.config().local_name, "invented-mac.local")
        self.assertEqual(
            self.scutil_calls, [["/usr/sbin/scutil", "--get", "LocalHostName"]]
        )

    def test_a_given_local_name_is_lower_cased(self) -> None:
        self.install([self.music], local_name="Invented-Mac.local")
        self.assertEqual(self.config().local_name, "invented-mac.local")

    def test_a_scutil_that_fails_or_says_nothing_refuses(self) -> None:
        for answer in (done(["scutil"], 1, "", "no"), done(["scutil"], 0, "\n")):
            self.scutil = answer
            with (
                self.subTest(answer=answer),
                self.assertRaisesRegex(rl_agents.InstallError, "--local-name"),
            ):
                self.install([self.music])

    def test_a_scutil_that_cannot_run_refuses_by_class(self) -> None:
        def broken(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if Path(argv[0]).name == "scutil":
                raise subprocess.TimeoutExpired(list(argv), timeout)
            return self.kit.git.run(argv, timeout)

        self.host = dataclasses.replace(self.host, run=broken)
        with self.assertRaisesRegex(rl_agents.InstallError, "TimeoutExpired"):
            self.install([self.music])

    def test_a_reinstall_keeps_a_hand_set_port_and_idle_window(self) -> None:
        self.install([self.music], local_name="invented-mac.local")
        config = dataclasses.replace(self.config(), port=47901, idle_after_s=120)
        rl_config.write_config(self.home, config, self.kit.git.run)
        other = self.home / "Other Music"
        other.mkdir()
        self.install([other], local_name="invented-mac.local")
        self.assertEqual(self.config().port, 47901)
        self.assertEqual(self.config().idle_after_s, 120)
        self.assertEqual(self.config().roots, (other,))

    def test_a_bind_is_recorded_for_the_agent_s_serve(self) -> None:
        rl_agents.install(
            self.host, roots=[self.music], local_name=None, bind="127.0.0.1"
        )
        self.assertEqual(self.config().bind, "127.0.0.1")

    def test_a_bind_off_loopback_is_refused_before_anything_is_written(self) -> None:
        with self.assertRaises(rl_config.RelayConfigError):
            rl_agents.install(
                self.host, roots=[self.music], local_name=None, bind="192.0.2.4"
            )
        self.assertFalse(rl_config.config_path(self.home).exists())
        self.assertEqual(self.kit.launchd.loaded, set())

    def test_a_reinstall_without_a_bind_keeps_the_recorded_one(self) -> None:
        # status says to run install again; that must not re-expose the relay.
        rl_agents.install(
            self.host, roots=[self.music], local_name=None, bind="127.0.0.1"
        )
        self.install([self.music])
        self.assertEqual(self.config().bind, "127.0.0.1")

    def test_an_empty_bind_returns_to_every_interface(self) -> None:
        rl_agents.install(
            self.host, roots=[self.music], local_name=None, bind="127.0.0.1"
        )
        rl_agents.install(self.host, roots=[self.music], local_name=None, bind="")
        self.assertEqual(self.config().bind, rl_config.EVERY_INTERFACE)

    def test_a_bad_local_name_is_refused_by_the_config(self) -> None:
        with self.subTest(given="not a name"):
            with self.assertRaises(rl_config.RelayConfigError):
                self.install([self.music], local_name="not a name")
            self.assertEqual(self.kit.launchd.loaded, set())
        with self.subTest(scutil="Evil Host.local"):
            self.scutil = done(["scutil"], 0, "Evil Host.local\n")
            with self.assertRaises(rl_config.RelayConfigError):
                self.install([self.music])
            self.assertFalse(rl_config.config_path(self.home).exists())
            self.assertFalse(rl_agents.plist_path(self.home).exists())
            self.assertEqual(self.kit.launchd.calls, [])


class StoreTokenTest(AgentTestCase):
    """The relay installs only after the store, whose install makes the token."""

    def assert_refused_writing_nothing(self) -> None:
        with self.assertRaises(rl_agents.InstallError) as caught:
            self.install([self.music], local_name="invented-mac.local")
        self.assertEqual(
            str(caught.exception),
            "the token the store makes is unreadable (TokenError); "
            "run `python listensmith.py store install` first",
        )
        self.assertFalse(rl_config.config_path(self.home).exists())
        self.assertFalse(rl_agents.logs_dir(self.home).exists())
        self.assertFalse(rl_agents.plist_path(self.home).exists())
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertEqual(self.kit.tools.calls, [])

    def test_no_token_refuses_before_anything_is_written(self) -> None:
        store_token.token_path(self.home).unlink()
        self.assert_refused_writing_nothing()

    def test_an_unsafe_token_refuses_before_anything_is_written(self) -> None:
        store_token.token_path(self.home).chmod(0o644)
        self.assert_refused_writing_nothing()


class LinkedWorktreeTest(AgentTestCase):
    def git_says(self, rc: int, out: str, err: str = "") -> None:
        self.kit.git.rc, self.kit.git.out, self.kit.git.err = rc, out, err

    def test_a_linked_worktree_refuses_before_anything_is_written(self) -> None:
        self.git_says(0, "/repo/.git/worktrees/lane\n/repo/.git\n")
        with self.assertRaisesRegex(
            rl_agents.InstallError,
            "run install from a clone, not a linked git worktree",
        ):
            self.install([self.music], local_name="invented-mac.local")
        self.assertFalse(rl_config.config_path(self.home).exists())
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertEqual(self.kit.tools.calls, [])

    def test_the_primary_checkout_may_install(self) -> None:
        # The same answer reaches the config's own check, which reads anything but
        # "true" as outside a work tree.
        self.git_says(0, "/repo/.git\n/repo/.git\n")
        self.install([self.music], local_name="invented-mac.local")
        self.assertIn(rl_agents.LABEL, self.kit.launchd.loaded)


class UninstallTest(AgentTestCase):
    def test_uninstall_unloads_the_agent_and_keeps_the_config(self) -> None:
        self.install([self.music], local_name="invented-mac.local")
        rl_agents.uninstall(self.host)
        self.assertNotIn(rl_agents.LABEL, self.kit.launchd.loaded)
        self.assertFalse(rl_agents.plist_path(self.home).exists())
        self.assertTrue(rl_config.config_path(self.home).is_file())

    def test_uninstall_removes_the_app(self) -> None:
        self.install([self.music], local_name="invented-mac.local")
        self.assertTrue(rl_agents.uninstall(self.host))
        self.assertFalse(rl_app.app_path(self.home).exists())

    def test_uninstall_without_an_install_is_fine(self) -> None:
        self.assertFalse(rl_agents.uninstall(self.host))
        self.assertEqual(self.kit.launchd.loaded, set())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
