"""Tests for rl_config: relay.toml read, refused and written, with git and HOME faked."""

from __future__ import annotations

import os
import stat
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures
import atomic_write
import contract
import rl_config
import rl_credits
import store_config


def config_of(home: Path, **changes: object) -> rl_config.RelayConfig:
    """A valid config under `home`, with `changes`."""
    fields: dict[str, object] = {
        "port": contract.load_defaults().relay_port,
        "roots": (home / "Music" / "Albums",),
        "local_name": "invented-mac.local",
        "idle_after_s": rl_config.DEFAULT_IDLE_AFTER_S,
    }
    fields.update(changes)
    return rl_config.RelayConfig(**fields)  # type: ignore[arg-type]  # each test's own values


class ConfigTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit = _rl_host_fixtures.make_kit(self)
        self.home = self.kit.home
        self.git_run = self.kit.git.run

    def write_config_text(self, text: str) -> None:
        """Write `text` as the config file, bypassing write_config's checks."""
        path = rl_config.config_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(path, text)

    def assert_refused(self, text: str, fragment: str) -> None:
        """Loading `text` raises RelayConfigError mentioning `fragment`."""
        self.write_config_text(text)
        with self.assertRaises(rl_config.RelayConfigError) as caught:
            rl_config.load_config(self.home, self.git_run)
        self.assertIn(fragment, str(caught.exception))

    def load_ok(self, text: str) -> rl_config.RelayConfig:
        """Write `text` and return its loaded config."""
        self.write_config_text(text)
        config = rl_config.load_config(self.home, self.git_run)
        assert config is not None
        return config

    def roots_line(self) -> str:
        """A valid `roots` line naming one absolute folder."""
        root = store_config.toml_string(str(self.home / "Music"))
        return f"roots = [{root}]\n"


class PathAndAbsenceTest(ConfigTestCase):
    def test_the_config_path(self) -> None:
        self.assertEqual(
            rl_config.config_path(self.home),
            self.home / ".config" / "listensmith" / "relay.toml",
        )

    def test_no_file_is_none(self) -> None:
        self.assertIsNone(rl_config.load_config(self.home, self.git_run))


class RoundTripTest(ConfigTestCase):
    def test_a_written_config_reads_back(self) -> None:
        config = config_of(
            self.home,
            port=48000,
            roots=(self.home / "Music", self.home / 'Audio "books"'),
            idle_after_s=600,
        )
        rl_config.write_config(self.home, config, self.git_run)
        self.assertEqual(rl_config.load_config(self.home, self.git_run), config)

    def test_written_owner_only_in_an_owner_only_folder(self) -> None:
        rl_config.write_config(self.home, config_of(self.home), self.git_run)
        path = rl_config.config_path(self.home)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_the_defaults_fill_what_is_unset(self) -> None:
        config = self.load_ok(self.roots_line() + 'local_name = "invented-mac.local"\n')
        self.assertEqual(config.port, contract.load_defaults().relay_port)
        self.assertEqual(config.idle_after_s, rl_config.DEFAULT_IDLE_AFTER_S)

    def test_write_refuses_what_load_would(self) -> None:
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.write_config(
                self.home,
                config_of(self.home, local_name="Invented.local"),
                self.git_run,
            )
        self.assertFalse(rl_config.config_path(self.home).exists())


class WriteRefusalTest(ConfigTestCase):
    def assert_write_refused(
        self, config: rl_config.RelayConfig, fragment: str
    ) -> None:
        """Writing `config` raises RelayConfigError mentioning `fragment`, writing nothing."""
        with self.assertRaises(rl_config.RelayConfigError) as caught:
            rl_config.write_config(self.home, config, self.git_run)
        self.assertIn(fragment, str(caught.exception))
        self.assertFalse(rl_config.config_path(self.home).exists())

    def test_no_roots_round_trips_for_streaming_only_mode(self) -> None:
        config = config_of(self.home, roots=())
        rl_config.write_config(self.home, config, self.git_run)
        self.assertEqual(rl_config.load_config(self.home, self.git_run), config)

    def test_a_root_that_is_not_utf8(self) -> None:
        root = Path("/invented/\udcff")
        self.assert_write_refused(config_of(self.home, roots=(root,)), "UTF-8")


class ExistingFileTest(ConfigTestCase):
    def test_a_written_config_loads_again_asking_git_about_its_folder(self) -> None:
        config = config_of(self.home)
        rl_config.write_config(self.home, config, self.git_run)
        self.kit.git.calls.clear()
        self.assertEqual(rl_config.load_config(self.home, self.git_run), config)
        (call,) = self.kit.git.calls
        self.assertEqual(call[2], str(rl_config.config_path(self.home).parent))

    def test_a_config_whose_folder_is_in_a_work_tree_is_refused(self) -> None:
        rl_config.write_config(self.home, config_of(self.home), self.git_run)
        self.kit.git.rc, self.kit.git.out = 0, "true\n"
        with self.assertRaisesRegex(rl_config.RelayConfigError, "work tree"):
            rl_config.load_config(self.home, self.git_run)


class RefusalTest(ConfigTestCase):
    def test_a_config_inside_a_work_tree(self) -> None:
        self.kit.git.rc, self.kit.git.out = 0, "true\n"
        self.assert_refused(self.roots_line() + 'local_name = "a.local"\n', "work tree")

    def test_write_refuses_a_config_inside_a_work_tree(self) -> None:
        self.kit.git.rc, self.kit.git.out = 0, "true\n"
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.write_config(self.home, config_of(self.home), self.git_run)

    def test_a_relative_root(self) -> None:
        self.assert_refused('roots = ["Music"]\nlocal_name = "a.local"\n', "absolute")

    def test_no_roots_is_allowed(self) -> None:
        self.assertEqual(self.load_ok('roots = []\nlocal_name = "a.local"\n').roots, ())

    def test_roots_missing_defaults_to_empty(self) -> None:
        self.assertEqual(self.load_ok('local_name = "a.local"\n').roots, ())

    def test_roots_not_a_list_of_strings(self) -> None:
        self.assert_refused('roots = [1]\nlocal_name = "a.local"\n', "roots")
        self.assert_refused('roots = "/x"\nlocal_name = "a.local"\n', "roots")

    def test_ports_out_of_range(self) -> None:
        for port in (1023, 49152, 65535, 65536, 0):
            with self.subTest(port=port):
                self.assert_refused(
                    self.roots_line() + f'local_name = "a.local"\nport = {port}\n',
                    f"relay.toml: port {port} must be from 1024 to 49151",
                )

    def test_the_edges_of_the_port_range_pass(self) -> None:
        for port in (1024, 49151):
            with self.subTest(port=port):
                text = self.roots_line() + f'local_name = "a.local"\nport = {port}\n'
                self.assertEqual(self.load_ok(text).port, port)

    def test_the_stores_default_port(self) -> None:
        port = contract.load_defaults().store_port
        self.assert_refused(
            self.roots_line() + f'local_name = "a.local"\nport = {port}\n',
            f"relay.toml: port {port} is the store's port",
        )

    def test_a_store_port_outside_the_range(self) -> None:
        store_path = store_config.config_path(self.home)
        store_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(store_path, "port = 80\n")
        self.assert_refused(
            self.roots_line() + 'local_name = "a.local"\n',
            "relay.toml: the store's port 80 must be from 1024 to 49151",
        )

    def test_the_stores_configured_port(self) -> None:
        store_path = store_config.config_path(self.home)
        store_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(store_path, "port = 48100\n")
        self.assert_refused(
            self.roots_line() + 'local_name = "a.local"\nport = 48100\n',
            "relay.toml: port 48100 is the store's port",
        )

    def test_a_broken_store_config(self) -> None:
        store_path = store_config.config_path(self.home)
        store_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(store_path, "port = [\n")
        self.assert_refused(self.roots_line() + 'local_name = "a.local"\n', "store")

    def test_an_unreadable_store_config_names_no_path(self) -> None:
        store_config.config_path(self.home).mkdir(parents=True)
        self.write_config_text(self.roots_line() + 'local_name = "a.local"\n')
        with self.assertRaises(rl_config.RelayConfigError) as caught:
            rl_config.load_config(self.home, self.git_run)
        message = str(caught.exception)
        self.assertIn("the store's port cannot be read (ConfigError)", message)
        self.assertNotIn(str(self.home), message)
        self.assertNotIn("/", message)

    def test_local_names_refused(self) -> None:
        for name in ("Invented.local", "invented", "a.b.local", "-a.local", ".local"):
            with self.subTest(name=name):
                self.assert_refused(
                    self.roots_line()
                    + f"local_name = {store_config.toml_string(name)}\n",
                    "local_name",
                )

    def test_local_name_missing_defaults_to_none(self) -> None:
        self.assertIsNone(self.load_ok(self.roots_line()).local_name)

    def test_idle_windows_refused(self) -> None:
        for seconds in (59, 86401):
            with self.subTest(seconds=seconds):
                self.assert_refused(
                    self.roots_line()
                    + f'local_name = "a.local"\nidle_after_seconds = {seconds}\n',
                    "idle_after_seconds",
                )

    def test_the_edges_of_the_idle_window_pass(self) -> None:
        for seconds in (60, 86400):
            with self.subTest(seconds=seconds):
                line = f'local_name = "a.local"\nidle_after_seconds = {seconds}\n'
                self.assertEqual(
                    self.load_ok(self.roots_line() + line).idle_after_s, seconds
                )

    def test_wrong_types(self) -> None:
        cases = (
            ('port = "47832"\n', "port"),
            ("port = true\n", "port"),
            ("local_name = 3\n", "local_name"),
            (
                'local_name = "a.local"\nidle_after_seconds = 1.5\n',
                "idle_after_seconds",
            ),
        )
        for line, fragment in cases:
            with self.subTest(line=line):
                self.assert_refused(self.roots_line() + line, fragment)

    def test_an_unknown_key(self) -> None:
        self.assert_refused(
            self.roots_line() + 'local_name = "a.local"\nbogus = 1\n', "bogus"
        )

    def test_not_toml(self) -> None:
        self.assert_refused("roots = [\n", "TOML")

    def test_an_unreadable_file(self) -> None:
        path = rl_config.config_path(self.home)
        path.mkdir(parents=True)
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.load_config(self.home, self.git_run)
        path.rmdir()
        path.write_bytes(b" " * (rl_config.MAX_CONFIG_BYTES + 1))
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.load_config(self.home, self.git_run)


class BindTest(ConfigTestCase):
    """`bind`: the one address the agent's `serve` listens on, every interface when unset."""

    def test_the_bind_takes_an_ip_literal_or_every_interface(self) -> None:
        for text in ("", "127.0.0.1", "::1", "192.0.2.4"):
            with self.subTest(text=text):
                self.assertEqual(rl_config.bind_address(text), text)
        with self.assertRaises(ValueError):
            rl_config.bind_address("invented-mac.local")

    def test_unset_is_every_interface(self) -> None:
        config = self.load_ok(self.roots_line() + 'local_name = "a.local"\n')
        self.assertEqual(config.bind, rl_config.EVERY_INTERFACE)

    def test_the_installed_bind_is_127_0_0_1_or_every_interface_only(self) -> None:
        for text in ("", "127.0.0.1"):
            with self.subTest(text=text):
                self.assertEqual(rl_config.loopback_bind(text), text)
        # The clients post to 127.0.0.1: another loopback form strands them, and
        # 127.0.0.2 does not even bind on macOS.
        refused = ("127.0.0.2", "::1", "::1%lo0", "::ffff:127.0.0.1", "192.0.2.4", "::",
                   "0.0.0.0", "invented-mac.local")  # fmt: skip
        for text in refused:
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, r"127\.0\.0\.1.*writes"),
            ):
                rl_config.loopback_bind(text)

    def test_a_network_bind_is_refused_as_a_config_problem(self) -> None:
        for bind in ("192.0.2.4", "::1"):
            with self.subTest(bind=bind):
                line = f'local_name = "a.local"\nbind = "{bind}"\n'
                self.assert_refused(self.roots_line() + line, "127.0.0.1")
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.write_config(
                self.home, config_of(self.home, bind="192.0.2.4"), self.git_run
            )

    def test_a_bind_reads_back(self) -> None:
        config = config_of(self.home, bind="127.0.0.1")
        rl_config.write_config(self.home, config, self.git_run)
        self.assertEqual(rl_config.load_config(self.home, self.git_run), config)

    def test_every_interface_writes_no_bind_line(self) -> None:
        self.assertNotIn("bind", rl_config.config_text(config_of(self.home)))
        text = rl_config.config_text(config_of(self.home, bind="127.0.0.1"))
        self.assertIn('bind = "127.0.0.1"\n', text)

    def test_a_bind_that_is_not_an_ip_address_is_refused(self) -> None:
        line = 'local_name = "a.local"\n'
        self.assert_refused(self.roots_line() + line + 'bind = "a.local"\n', "bind")
        self.assert_refused(self.roots_line() + line + "bind = 1\n", "bind")
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.write_config(
                self.home, config_of(self.home, bind="not-an-ip"), self.git_run
            )


class RetiredLayoutsTest(ConfigTestCase):
    """The retired `layouts` key: refused by its own message, not as an unknown key."""

    RETIRED = (
        "relay.toml: layouts: retired; set the live page up on each device "
        "(open it, tap, Layout)"
    )

    def base_text(self) -> str:
        return self.roots_line() + 'local_name = "invented-mac.local"\n'

    def test_a_layouts_table_is_refused_as_retired(self) -> None:
        self.write_config_text(
            self.base_text() + '[layouts.Porch]\nshape = "one"\ntiles = ["artist"]\n'
        )
        with self.assertRaises(rl_config.RelayConfigError) as caught:
            rl_config.load_config(self.home, self.git_run)
        self.assertEqual(str(caught.exception), self.RETIRED)

    def test_any_layouts_value_is_refused_as_retired(self) -> None:
        for value in ('layouts = ["Kitchen"]\n', "layouts = {}\n"):
            with self.subTest(value=value):
                with self.assertRaises(rl_config.RelayConfigError) as caught:
                    rl_config.parse_document(tomllib.loads(self.base_text() + value))
                self.assertEqual(str(caught.exception), self.RETIRED)

    def test_the_retired_key_is_not_a_key_the_writer_emits(self) -> None:
        self.assertNotIn("layouts", rl_config.CONFIG_KEYS)
        text = rl_config.config_text(config_of(self.home))
        self.assertNotIn("layouts", text)


class StoreSharedNamesTest(ConfigTestCase):
    """The config folder, the store's reader and the file mode are the store's one copy."""

    def test_the_config_is_named_in_the_stores_config_folder(self) -> None:
        moved = self.home / "moved"
        with mock.patch.object(store_config, "config_dir", return_value=moved):
            self.assertEqual(rl_config.config_path(self.home), moved / "relay.toml")

    def test_the_stores_port_is_read_by_the_stores_reader(self) -> None:
        stated = store_config.StoreConfig(self.home / "data", None, 48100, "05:40")
        with mock.patch.object(store_config, "read_config_file", return_value=stated):
            self.assertEqual(rl_config.store_port(self.home), 48100)

    def test_the_config_takes_the_stores_one_file_mode(self) -> None:
        with mock.patch.object(store_config, "FILE_MODE", 0o640):
            rl_config.write_config(self.home, config_of(self.home), self.git_run)
        path = rl_config.config_path(self.home)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)


class HideLyricLinesTest(ConfigTestCase):
    """`hide_lyric_lines`: the credit-line patterns, the defaults when unset (item 48)."""

    def load_with(self, line: str) -> rl_config.RelayConfig:
        self.write_config_text(self.roots_line() + 'local_name = "a.local"\n' + line)
        config = rl_config.load_config(self.home, self.git_run)
        assert config is not None
        return config

    def test_unset_is_the_defaults_and_writes_no_line(self) -> None:
        self.assertEqual(
            self.load_with("").hide_lyric_lines, rl_credits.DEFAULT_PATTERNS
        )
        self.assertNotIn(
            "hide_lyric_lines", rl_config.config_text(config_of(self.home))
        )

    def test_a_list_replaces_the_defaults_and_an_empty_one_hides_nothing(self) -> None:
        own = self.load_with("hide_lyric_lines = ['^Chorus:']\n")
        self.assertEqual(own.hide_lyric_lines, ("^Chorus:",))
        self.assertEqual(self.load_with("hide_lyric_lines = []\n").hide_lyric_lines, ())

    def test_own_patterns_read_back_after_a_write(self) -> None:
        for patterns in ((), ("^Chorus:", '"quoted" \\d+')):
            with self.subTest(patterns=patterns):
                config = config_of(self.home, hide_lyric_lines=patterns)
                rl_config.write_config(self.home, config, self.git_run)
                self.assertEqual(rl_config.load_config(self.home, self.git_run), config)

    def test_not_a_list_of_strings_is_refused(self) -> None:
        line = 'local_name = "a.local"\n'
        for value in ('"^x"', "[1]", "['^x', 2]"):
            with self.subTest(value=value):
                self.assert_refused(
                    self.roots_line() + line + f"hide_lyric_lines = {value}\n",
                    "hide_lyric_lines",
                )

    def test_a_pattern_that_will_not_compile_is_refused_by_its_place(self) -> None:
        line = 'local_name = "a.local"\nhide_lyric_lines = ["^ok", "(x"]\n'
        self.assert_refused(self.roots_line() + line, "hide_lyric_lines: pattern 2")
        with self.assertRaises(rl_config.RelayConfigError):
            rl_config.write_config(
                self.home, config_of(self.home, hide_lyric_lines=("(x",)), self.git_run
            )


class ScrobblerTest(ConfigTestCase):
    """`scrobbler`: the scrobbler's entry script for `/status`, None when unset."""

    def load_with(self, line: str) -> rl_config.RelayConfig:
        self.write_config_text(self.roots_line() + 'local_name = "a.local"\n' + line)
        config = rl_config.load_config(self.home, self.git_run)
        assert config is not None
        return config

    def test_unset_is_none_and_writes_no_line(self) -> None:
        self.assertIsNone(self.load_with("").scrobbler)
        self.assertNotIn("scrobbler", rl_config.config_text(config_of(self.home)))

    def test_an_absolute_path_reads_back_after_a_write(self) -> None:
        script = self.home / "toolbox" / "scrobbler.py"
        config = config_of(self.home, scrobbler=script)
        rl_config.write_config(self.home, config, self.git_run)
        self.assertEqual(rl_config.load_config(self.home, self.git_run), config)
        self.assertIn(
            f"scrobbler = {store_config.toml_string(str(script))}\n",
            rl_config.config_text(config),
        )

    def test_not_a_string_is_refused(self) -> None:
        line = 'local_name = "a.local"\n'
        for value in ("1", "true", '["/x"]'):
            with self.subTest(value=value):
                self.assert_refused(
                    self.roots_line() + line + f"scrobbler = {value}\n", "scrobbler"
                )

    def test_a_relative_or_empty_path_is_refused(self) -> None:
        line = 'local_name = "a.local"\n'
        for value in ('"scrobbler.py"', '""'):
            with self.subTest(value=value):
                self.assert_refused(
                    self.roots_line() + line + f"scrobbler = {value}\n", "absolute"
                )

    def test_bad_scrobbler_paths_are_refused_on_write(self) -> None:
        for bad, fragment in (
            (Path("relative/scrobbler.py"), "absolute"),
            (Path("/invented/\udcff"), "UTF-8"),
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(rl_config.RelayConfigError, fragment),
            ):
                rl_config.write_config(
                    self.home, config_of(self.home, scrobbler=bad), self.git_run
                )
            self.assertFalse(rl_config.config_path(self.home).exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
