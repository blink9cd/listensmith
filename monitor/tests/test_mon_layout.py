"""mon_layout: the Monitor's layout file read and refused, and its settings written and read.

Every path is derived under an invented home, never the real one, and every refusal is
read from an invented layout file in a temporary folder.
"""

from __future__ import annotations

import json
import sys
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures  # noqa: E402, F401 - puts the Monitor's modules on sys.path
import _mon_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_layout  # noqa: E402 - on sys.path once _mon_fixtures is imported

#: Every key the layout file holds, restated so a dropped key fails a test.
_KEYS = frozenset(
    {
        "version",
        "bundle_id",
        "launchd_label",
        "display_name",
        "app_name",
        "executable",
        "data_dir",
        "settings_file",
        "signing_config",
        "launch_agents_dir",
    }
)
#: An invented home; nothing is ever made under it.
_HOME = Path("/invented/home")


def _real_document() -> dict[str, str]:
    """The committed layout file's own JSON object."""
    document: dict[str, str] = json.loads(
        mon_layout.LAYOUT_FILE.read_text(encoding="utf-8")
    )
    return document


class LayoutFileTest(unittest.TestCase):
    """The committed file holds the app's values, which the loader reads."""

    def test_the_layout_keys_are_c_apps(self) -> None:
        self.assertEqual(mon_layout.layout_keys(), _KEYS)
        self.assertEqual(frozenset(_real_document()), _KEYS)

    def test_the_version_is_the_projects(self) -> None:
        # The Monitor ships with listensmith, so its version is the project's, read from
        # the nearest pyproject.toml above the layout file.
        found = (folder / "pyproject.toml" for folder in mon_layout.LAYOUT_FILE.parents)
        pyproject = next(path for path in found if path.is_file())
        project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
        self.assertEqual(_real_document()["version"], project["version"])

    def test_the_committed_layout_loads(self) -> None:
        layout = mon_layout.load_layout()
        self.assertEqual(layout.bundle_id, "local.listensmith.monitor")
        self.assertEqual(layout.launchd_label, "local.listensmith.monitor")
        self.assertEqual(layout.display_name, "Listensmith Monitor")
        self.assertEqual(layout.executable, "listensmith-monitor")

    def test_every_path_is_under_the_home(self) -> None:
        paths = mon_layout.load_layout().paths(_HOME)
        data = _HOME / "Library/Application Support/listensmith/monitor"
        self.assertEqual(paths.data_dir, data)
        self.assertEqual(paths.settings_file, data / "settings.json")
        self.assertEqual(paths.app_bundle, data / "Listensmith Monitor.app")
        self.assertEqual(paths.logs_dir, data / "logs")
        self.assertEqual(paths.out_log, data / "logs" / "out.log")
        self.assertEqual(paths.err_log, data / "logs" / "err.log")
        self.assertEqual(
            paths.signing_config, _HOME / ".config/swift_gate/signing.toml"
        )
        self.assertEqual(paths.launch_agents_dir, _HOME / "Library/LaunchAgents")
        self.assertEqual(
            paths.launch_agent_plist,
            _HOME / "Library/LaunchAgents/local.listensmith.monitor.plist",
        )


class LayoutRefusalTest(unittest.TestCase):
    """A layout file the loader cannot trust is a LayoutError, never a partial layout."""

    def load(self, content: str) -> mon_layout.Layout:
        """Load `content` written to a temporary layout file."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "layout.json"
            atomic_write.replace_text(path, content)
            return mon_layout.load_layout(path)

    def refused(self, document: object) -> str:
        """The LayoutError's text for `document`."""
        with self.assertRaises(mon_layout.LayoutError) as caught:
            self.load(json.dumps(document))
        return str(caught.exception)

    def test_an_unreadable_file(self) -> None:
        with self.assertRaises(mon_layout.LayoutError) as caught:
            mon_layout.load_layout(Path("/invented/missing/layout.json"))
        self.assertIn("cannot read", str(caught.exception))

    def test_not_json(self) -> None:
        with self.assertRaises(mon_layout.LayoutError) as caught:
            self.load("{")
        self.assertIn("not JSON", str(caught.exception))

    def test_not_an_object(self) -> None:
        self.assertIn("one JSON object", self.refused([]))

    def test_a_missing_key(self) -> None:
        document = _real_document()
        del document["version"]
        self.assertIn("missing key(s): version", self.refused(document))

    def test_an_unknown_key(self) -> None:
        document = {**_real_document(), "invented": "x"}
        self.assertIn("unknown key(s): invented", self.refused(document))

    def test_a_value_that_is_not_a_string(self) -> None:
        self.assertIn(
            "must be a string", self.refused({**_real_document(), "version": 1})
        )

    def test_an_empty_value(self) -> None:
        self.assertIn("is empty", self.refused({**_real_document(), "version": ""}))

    def test_an_absolute_or_tilde_path(self) -> None:
        for value in ("/etc/invented", "~/invented"):
            with self.subTest(value=value):
                text = self.refused({**_real_document(), "data_dir": value})
                self.assertIn("relative to the home folder", text)

    def test_a_dot_dot_path(self) -> None:
        text = self.refused({**_real_document(), "settings_file": "a/../../b"})
        self.assertIn("must not hold a .. part", text)

    def test_a_name_that_is_not_one_part(self) -> None:
        for value in ("a/b", ".", ".."):
            with self.subTest(value=value):
                text = self.refused({**_real_document(), "app_name": value})
                self.assertIn("one path part", text)


class SettingsDocumentTest(unittest.TestCase):
    """install's settings hold exactly the keys the app decodes, relay on loopback."""

    def test_the_document_names_each_path_and_the_loopback_relay(self) -> None:
        document = mon_layout.settings_document(
            python=Path("/invented/python3"),
            listensmith=Path("/invented/listensmith.py"),
            scrobbler=Path("/invented/scrobbler.py"),
            relay_port=47832,
        )
        self.assertEqual(
            document,
            {
                "format": 1,
                "python": "/invented/python3",
                "listensmith": "/invented/listensmith.py",
                "scrobbler": "/invented/scrobbler.py",
                "relay_url": "http://127.0.0.1:47832/",
            },
        )

    def test_no_scrobbler_leaves_its_key_out(self) -> None:
        document = mon_layout.settings_document(
            python=Path("/invented/python3"),
            listensmith=Path("/invented/listensmith.py"),
            scrobbler=None,
            relay_port=47832,
        )
        self.assertNotIn("scrobbler", document)
        self.assertEqual(document["format"], 1)

    def test_the_relay_url_is_loopback_on_the_port_given(self) -> None:
        self.assertEqual(mon_layout.relay_url(47900), "http://127.0.0.1:47900/")


class ParseSettingsTest(unittest.TestCase):
    """The status's reading of settings.json: the app's own checks, in Python."""

    def good(self, **changed: object) -> bytes:
        """A valid settings file's bytes, with `changed` keys replaced."""
        document = {
            "format": 1,
            "python": "/invented/python3",
            "listensmith": "/invented/listensmith.py",
            "scrobbler": "/invented/scrobbler.py",
            "relay_url": "http://127.0.0.1:47832/",
            **changed,
        }
        return json.dumps(document).encode()

    def refused(self, data: bytes) -> str:
        """The SettingsError's text for `data`."""
        with self.assertRaises(mon_layout.SettingsError) as caught:
            mon_layout.parse_settings(data)
        return str(caught.exception)

    def test_a_good_file_is_read(self) -> None:
        read = mon_layout.parse_settings(self.good())
        self.assertEqual(read.python, Path("/invented/python3"))
        self.assertEqual(read.listensmith, Path("/invented/listensmith.py"))
        self.assertEqual(read.scrobbler, Path("/invented/scrobbler.py"))
        self.assertEqual(read.relay_url, "http://127.0.0.1:47832/")

    def test_not_json_or_not_utf8(self) -> None:
        for data in (b"{", b"\xff\xfe"):
            with self.subTest(data=data):
                self.assertIn("not JSON", self.refused(data))

    def test_not_an_object(self) -> None:
        self.assertIn("not a JSON object", self.refused(b"[]"))

    def test_another_format(self) -> None:
        for value in (2, "1", True):
            with self.subTest(value=value):
                self.assertIn("format", self.refused(self.good(format=value)))

    def test_a_missing_or_non_string_field(self) -> None:
        document = json.loads(self.good())
        del document["python"]
        self.assertIn("python", self.refused(json.dumps(document).encode()))
        self.assertIn("python", self.refused(self.good(python=3)))
        self.assertIn("listensmith", self.refused(self.good(listensmith="")))
        for value in (3, ""):
            with self.subTest(scrobbler=value):
                text = self.refused(self.good(scrobbler=value))
                self.assertEqual(text, "scrobbler is not a path")

    def test_an_absent_scrobbler_is_none(self) -> None:
        # The key is optional; null reads as absent, as the app's decoder reads it.
        document = json.loads(self.good())
        del document["scrobbler"]
        absent = mon_layout.parse_settings(json.dumps(document).encode())
        self.assertIsNone(absent.scrobbler)
        self.assertIsNone(
            mon_layout.parse_settings(self.good(scrobbler=None)).scrobbler
        )
        self.assertEqual(absent.python, Path("/invented/python3"))

    def test_a_relay_url_that_is_not_http(self) -> None:
        # The last is an address urlsplit itself refuses: an unclosed IPv6 host.
        for value in ("ftp://127.0.0.1/", "http://", "not a url", "http://[::1/"):
            with self.subTest(value=value):
                self.assertIn("relay_url", self.refused(self.good(relay_url=value)))

    def test_a_relative_path_is_refused(self) -> None:
        # status checks each file exists; a relative one would resolve against its own
        # working folder, so it is refused rather than judged.
        for key in ("python", "listensmith", "scrobbler"):
            with self.subTest(key=key):
                text = self.refused(self.good(**{key: "relative/file"}))
                self.assertEqual(text, f"{key} is not an absolute path")

    def test_https_is_accepted_as_the_app_accepts_it(self) -> None:
        read = mon_layout.parse_settings(self.good(relay_url="https://192.0.2.1/"))
        self.assertEqual(read.relay_url, "https://192.0.2.1/")

    @settings(max_examples=200, deadline=None)
    @given(st.binary(max_size=256))
    def test_fuzz_parse_settings(self, data: bytes) -> None:
        # Never anything but a Settings or a SettingsError, whatever the bytes.
        try:
            read = mon_layout.parse_settings(data)
        except mon_layout.SettingsError:
            return
        self.assertIsInstance(read, mon_layout.Settings)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
