"""`store_config`: the defaults, every refusal, the git-tree rule and the round trip."""

from __future__ import annotations

import dataclasses
import os
import stat
import subprocess
import sys
import tomllib
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import contract  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_host  # noqa: E402 - on sys.path once the fixtures are imported
from hypothesis import given  # noqa: E402 - after the bootstrap
from hypothesis import strategies as st  # noqa: E402 - after the bootstrap

#: Paths a TOML writer could break: spaces, both quotes, a backslash, letters outside
#: ASCII, one outside the Basic Multilingual Plane, and a DEL character.
AWKWARD = str(
    Path("/").resolve()
    / "Volumes"
    / "Back Up"
    / 'it\'s "quoted" \\ café \U0001f3b5 \x7f end'
)
#: A path whose name holds a byte that is not UTF-8, as Python decodes one from argv:
#: a lone surrogate, which no UTF-8 encoder accepts.
NOT_UTF8 = "/Volumes/invented/" + b"\xff".decode("utf-8", "surrogateescape")


def mode_of(path: Path) -> int:
    """The permission bits of `path`."""
    return stat.S_IMODE(path.stat().st_mode)


class LayoutTests(unittest.TestCase):
    """Where the config, the data, the database and the state live."""

    def test_paths_derive_from_home_and_the_data_folder(self) -> None:
        home = Path("invented-home")
        self.assertEqual(
            store_config.config_path(home), home / ".config/listensmith/store.toml"
        )
        data = store_config.default_data_dir(home)
        self.assertEqual(data, home / ".local/share/listensmith")
        config = store_config.StoreConfig(data, None, 47000, "05:40")
        self.assertEqual(store_config.database_path(config), data / "listens.sqlite3")
        self.assertEqual(store_config.state_dir(config), data / "state")

    def test_the_host_clock_is_local_and_aware(self) -> None:
        self.assertIsNotNone(store_host.local_now().utcoffset())

    def test_git_runs_untranslated(self) -> None:
        # git's "not a git repository" is matched as text, so no locale may translate it.
        environ = {"LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8", "PATH": "/usr/bin"}
        env = store_config.untranslated(environ)
        self.assertEqual(
            env, {"LANG": "de_DE.UTF-8", "LC_ALL": "C", "PATH": "/usr/bin"}
        )
        self.assertEqual(environ["LC_ALL"], "de_DE.UTF-8")


class LoadTests(unittest.TestCase):
    """A missing file is the defaults; every value is checked."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.path = store_config.config_path(self.kit.home)
        self.path.parent.mkdir(parents=True)

    def load(self) -> store_config.StoreConfig:
        """The config in the kit's home, read through the fake git."""
        return store_config.load_config(self.kit.home, self.kit.git.run)

    def write(self, text: str) -> None:
        """Put `text` in the kit's config file."""
        self.path.write_text(text, encoding="utf-8", newline="\n")

    def refused(self, text: str, expected: str) -> None:
        """`text` as the config is refused with a message holding `expected`."""
        self.write(text)
        with self.assertRaises(store_config.ConfigError) as caught:
            self.load()
        self.assertIn(expected, str(caught.exception))

    def test_no_file_is_the_defaults(self) -> None:
        self.path.parent.rmdir()
        self.assertEqual(self.load(), kits.default_config(self.kit))
        self.assertEqual(store_config.DEFAULT_EXPORT_TIME, "05:40")
        self.assertEqual(self.load().port, contract.load_defaults().store_port)

    def test_an_unknown_key_is_refused(self) -> None:
        self.refused("volume = 11\n", "unknown key 'volume'")

    def test_wrong_types_are_refused(self) -> None:
        cases = {
            "data_dir = 3\n": "data_dir must be a string",
            "export_destination = [1]\n": "export_destination must be a string",
            'port = "47000"\n': "port must be an integer",
            "port = true\n": "port must be an integer",
            "export_time = 540\n": "export_time must be a string",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.refused(text, expected)

    def test_a_port_the_contract_refuses_is_refused(self) -> None:
        self.refused("port = 80\n", "store.toml: store_port 80 must be a port")
        relay = contract.load_defaults().relay_port
        self.refused(f"port = {relay}\n", "must differ")

    def test_a_bad_export_time_is_refused(self) -> None:
        self.refused('export_time = "25:00"\n', "export_time must be HH:MM")

    def test_relative_paths_are_refused(self) -> None:
        self.refused('data_dir = "data"\n', "data_dir must be an absolute path")
        self.refused(
            'export_destination = "~/x"\n',
            "export_destination must be an absolute path",
        )

    def test_text_that_is_not_toml_is_refused(self) -> None:
        self.refused("port = = 1\n", "store.toml is not valid TOML")

    def test_an_unreadable_file_is_refused(self) -> None:
        self.path.mkdir()
        with self.assertRaisesRegex(store_config.ConfigError, "cannot be read"):
            self.load()

    def test_every_value_set_is_read(self) -> None:
        destination = self.kit.home / "exports"
        self.write(
            f"data_dir = {store_config.toml_string(str(self.kit.home / 'data'))}\n"
            f"export_destination = {store_config.toml_string(str(destination))}\n"
            'port = 47100\nexport_time = "06:15"\n'
        )
        expected = store_config.StoreConfig(
            self.kit.home / "data", destination, 47100, "06:15"
        )
        self.assertEqual(self.load(), expected)


class GitTreeTests(unittest.TestCase):
    """A data folder or destination inside a git work tree is refused."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)

    def check(self, config: store_config.StoreConfig) -> store_config.StoreConfig:
        """`config` checked through the fake git."""
        return store_config.check_config(config, self.kit.git.run, source="store.toml")

    def test_a_data_folder_inside_a_work_tree_is_refused(self) -> None:
        self.kit.git.work_trees.append(self.kit.home)
        with self.assertRaisesRegex(store_config.ConfigError, "inside a git work tree"):
            self.check(self.config)

    def test_a_destination_inside_a_work_tree_is_refused(self) -> None:
        tree = self.kit.home / "repo"
        tree.mkdir()
        self.kit.git.work_trees.append(tree)
        config = dataclasses.replace(self.config, export_destination=tree / "out")
        with self.assertRaisesRegex(store_config.ConfigError, "export_destination"):
            self.check(config)

    def test_git_asks_about_the_nearest_existing_folder(self) -> None:
        self.check(self.config)
        asked = {Path(call[2]) for call in self.kit.git.calls}
        self.assertEqual(asked, {self.kit.home})
        self.assertEqual(
            self.kit.git.calls[0][3:], ["rev-parse", "--is-inside-work-tree"]
        )

    def test_outside_every_tree_passes(self) -> None:
        self.assertEqual(self.check(self.config), self.config)

    def test_git_that_cannot_answer_refuses(self) -> None:
        failures: list[BaseException] = [
            subprocess.TimeoutExpired(["git"], 5.0),
            FileNotFoundError("git"),
        ]
        for error in failures:
            self.kit.git.error = error
            with (
                self.subTest(error=type(error).__name__),
                self.assertRaisesRegex(store_config.ConfigError, "could not ask git"),
            ):
                self.check(self.config)

    def test_a_git_failure_other_than_not_a_repository_refuses(self) -> None:
        self.kit.git.tree_err = kits.OTHER_FAILURE_ERR
        with self.assertRaisesRegex(store_config.ConfigError, "git could not say"):
            self.check(self.config)

    def test_a_mount_point_variant_passes(self) -> None:
        self.kit.git.tree_err = kits.MOUNT_POINT_ERR
        self.assertEqual(self.check(self.config), self.config)

    def test_a_pruned_linked_worktree_refuses(self) -> None:
        self.kit.git.tree_err = kits.PRUNED_WORKTREE_ERR
        with self.assertRaisesRegex(store_config.ConfigError, "git could not say"):
            self.check(self.config)

    def test_check_port_names_its_source(self) -> None:
        self.assertEqual(store_config.check_port(47100, source="--port"), 47100)
        with self.assertRaisesRegex(store_config.ConfigError, "^--port: store_port 1 "):
            store_config.check_port(1, source="--port")


class RefusalError(Exception):
    """The error a caller hands the worktree refusal, standing in for a role's own."""


class LinkedWorktreeTests(unittest.TestCase):
    """The one linked-worktree refusal every role's install runs."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.script = self.kit.host.script

    def refuse(self) -> None:
        """The refusal for the kit's script, through the fake git."""
        store_config.refuse_linked_worktree(self.script, self.kit.git.run, RefusalError)

    def test_a_primary_checkout_passes(self) -> None:
        self.refuse()
        self.assertEqual(
            self.kit.git.calls,
            [
                [
                    "git",
                    "-C",
                    str(self.script.parent),
                    "rev-parse",
                    "--git-dir",
                    "--git-common-dir",
                ]
            ],
        )

    def test_git_is_bounded_by_the_one_git_timeout(self) -> None:
        bounds: list[float] = []

        def run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            bounds.append(timeout)
            return self.kit.git.run(argv, timeout)

        store_config.refuse_linked_worktree(self.script, run, RefusalError)
        self.assertEqual(bounds, [store_config.GIT_TIMEOUT_S])

    def test_a_linked_worktree_raises_the_callers_error(self) -> None:
        self.kit.git.git_dir = "/repo/.git/worktrees/lane"
        self.kit.git.common_dir = "/repo/.git"
        with self.assertRaisesRegex(
            RefusalError, "run install from a clone, not a linked git worktree"
        ):
            self.refuse()

    def test_relative_git_answers_resolve_against_the_script_folder(self) -> None:
        self.kit.git.git_dir = "../.git"
        self.kit.git.common_dir = str(self.script.parent.parent / ".git")
        self.refuse()

    def test_a_folder_outside_any_repository_passes(self) -> None:
        for err in (kits.NOT_A_REPO_ERR, kits.MOUNT_POINT_ERR):
            self.kit.git.dir_rc = kits.NOT_A_REPO_RC
            self.kit.git.dir_err = err
            with self.subTest(err=err):
                self.refuse()

    def test_any_other_git_failure_refuses(self) -> None:
        for err in (kits.PRUNED_WORKTREE_ERR, kits.OTHER_FAILURE_ERR):
            self.kit.git.dir_rc = kits.NOT_A_REPO_RC
            self.kit.git.dir_err = err
            with (
                self.subTest(err=err),
                self.assertRaisesRegex(RefusalError, "git could not say"),
            ):
                self.refuse()

    def test_a_short_git_answer_refuses(self) -> None:
        for out in ("", ".git\n"):
            self.kit.git.dir_out = out
            with (
                self.subTest(out=out),
                self.assertRaisesRegex(RefusalError, "git could not say"),
            ):
                self.refuse()

    def test_git_that_cannot_answer_refuses(self) -> None:
        failures: list[BaseException] = [
            subprocess.TimeoutExpired(["git"], 5.0),
            FileNotFoundError("git"),
        ]
        for error in failures:
            self.kit.git.error = error
            with (
                self.subTest(error=type(error).__name__),
                self.assertRaisesRegex(
                    RefusalError, rf"could not ask git .*\({type(error).__name__}\)"
                ),
            ):
                self.refuse()


class RelayPortTests(unittest.TestCase):
    """The store's port may not be the relay's: its configured one, else the default."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.relay_file = self.kit.home / ".config" / "listensmith" / "relay.toml"
        self.relay_file.parent.mkdir(parents=True)
        self.default = contract.load_defaults().relay_port
        self.other = next(port for port in kits.user_ports() if port != self.default)

    def check(self, port: int) -> int:
        """`port` checked as the store's, against the relay's port in the kit's home."""
        relay = store_config.relay_port(self.kit.home)
        return store_config.check_port(port, source="--port", relay_port=relay)

    def test_the_relay_s_configured_port_is_refused(self) -> None:
        self.relay_file.write_text(
            f"port = {self.other}\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaisesRegex(store_config.ConfigError, "must differ"):
            self.check(self.other)
        # The default is free once the relay names another port.
        self.assertEqual(self.check(self.default), self.default)

    def test_no_relay_config_compares_with_the_default(self) -> None:
        self.assertEqual(self.check(self.other), self.other)
        with self.assertRaisesRegex(store_config.ConfigError, "must differ"):
            self.check(self.default)

    def test_a_relay_config_without_a_usable_port_falls_back(self) -> None:
        texts = (
            "roots = []\n",
            'port = "x"\n',
            "port = true\n",
            "port = 1\n",
            "port = [\n",
            "\udcff",
        )
        for text in texts:
            with self.subTest(text=text):
                self.relay_file.write_bytes(text.encode("utf-8", "surrogateescape"))
                self.assertEqual(self.check(self.other), self.other)
                with self.assertRaisesRegex(store_config.ConfigError, "must differ"):
                    self.check(self.default)

    def test_an_unreadable_relay_config_falls_back(self) -> None:
        self.relay_file.mkdir()
        with self.assertRaisesRegex(store_config.ConfigError, "must differ"):
            self.check(self.default)

    def test_only_a_load_with_the_relay_checks_its_port(self) -> None:
        # One bad relay.toml edit must not stop the daily export, which loads without.
        self.relay_file.write_text(
            f"port = {self.other}\n", encoding="utf-8", newline="\n"
        )
        store_config.config_path(self.kit.home).write_text(
            f"port = {self.other}\n", encoding="utf-8", newline="\n"
        )
        home, run = self.kit.home, self.kit.git.run
        self.assertEqual(store_config.load_config(home, run).port, self.other)
        with self.assertRaisesRegex(store_config.ConfigError, "^store.toml: "):
            store_config.load_config(home, run, with_relay=True)


class WriteTests(unittest.TestCase):
    """The writer's TOML reads back exactly, privately."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)

    def test_a_round_trip_keeps_awkward_paths(self) -> None:
        config = store_config.StoreConfig(
            Path(AWKWARD) / "data", Path(AWKWARD), 47123, "23:59"
        )
        store_config.write_config(self.kit.home, config)
        self.assertEqual(
            store_config.load_config(self.kit.home, self.kit.git.run), config
        )
        path = store_config.config_path(self.kit.home)
        if os.name == "posix":
            self.assertEqual(mode_of(path), 0o600)
            self.assertEqual(mode_of(path.parent), 0o700)
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 4)

    def test_no_destination_writes_no_line_for_it(self) -> None:
        config = kits.default_config(self.kit)
        store_config.write_config(self.kit.home, config)
        text = store_config.config_path(self.kit.home).read_text(encoding="utf-8")
        self.assertNotIn("export_destination", text)
        self.assertEqual(
            store_config.load_config(self.kit.home, self.kit.git.run), config
        )

    def test_a_path_that_is_not_utf8_is_refused_when_checked(self) -> None:
        config = dataclasses.replace(
            kits.default_config(self.kit), export_destination=Path(NOT_UTF8)
        )
        with self.assertRaisesRegex(store_config.ConfigError, "not UTF-8 text"):
            store_config.check_config(config, self.kit.git.run, source="install")

    def test_a_path_that_is_not_utf8_is_refused_when_written(self) -> None:
        config = dataclasses.replace(
            kits.default_config(self.kit), data_dir=Path(NOT_UTF8)
        )
        with self.assertRaisesRegex(store_config.ConfigError, "not UTF-8 text"):
            store_config.write_config(self.kit.home, config)
        self.assertFalse(store_config.config_path(self.kit.home).exists())

    def test_an_existing_folder_is_made_private(self) -> None:
        folder = store_config.config_path(self.kit.home).parent
        folder.mkdir(parents=True, mode=0o755)
        folder.chmod(0o755)
        store_config.write_config(self.kit.home, kits.default_config(self.kit))
        if os.name == "posix":
            self.assertEqual(mode_of(folder), 0o700)

    # The property: toml_string must read back as the same string.
    @given(value=st.text())
    def test_fuzz_toml_string(self, value: str) -> None:
        line = f"key = {store_config.toml_string(value)}\n"
        self.assertEqual(tomllib.loads(line), {"key": value})


class StateFolderTests(unittest.TestCase):
    """The state folder is owner-only whether made or found."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)

    def test_a_new_state_folder_and_data_folder_are_private(self) -> None:
        state = store_config.prepare_state_dir(self.config)
        self.assertEqual(state, store_config.state_dir(self.config))
        if os.name == "posix":
            self.assertEqual(mode_of(state), 0o700)
            self.assertEqual(mode_of(self.config.data_dir), 0o700)

    def test_an_existing_state_folder_is_made_private(self) -> None:
        state = store_config.state_dir(self.config)
        state.mkdir(parents=True)
        os.chmod(state, 0o755)
        os.chmod(self.config.data_dir, 0o755)
        store_config.prepare_state_dir(self.config)
        if os.name == "posix":
            self.assertEqual(mode_of(state), 0o700)
            # A data folder the user made is left as it is: it may be a folder they chose.
            self.assertEqual(mode_of(self.config.data_dir), 0o755)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
