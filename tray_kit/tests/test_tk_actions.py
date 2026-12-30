"""Tests for tk_actions URL guard, open_url/left_click_action, and optional action fields."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import tk_actions  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_layout  # noqa: E402 - on sys.path once _tk_fixtures is imported


def _base_command() -> dict[str, object]:
    return {
        "name": "Run Check",
        "kind": "command",
        "command": r"C:\Example\check.exe",
    }


def _base_open() -> dict[str, object]:
    return {
        "name": "Open Logs",
        "kind": "open",
        "path": r"C:\Example\logs",
    }


def _base_page_app() -> dict[str, object]:
    return {
        "name": "Open App",
        "kind": "page_app",
        "settings_path": r"C:\Example\page-app.json",
        "web_root": r"C:\Example\web",
    }


class ExternalUrlGuardTest(unittest.TestCase):
    """Validation of allowlisted external URLs."""

    def test_valid_loopback_http_and_https_accepted(self) -> None:
        valid_urls = (
            "http://127.0.0.1:47832/",
            "http://127.0.0.1",
            "http://localhost:47832/live",
            "http://LOCALHOST:47832/live",
            "https://example.com/path?q=1",
            "HTTPS://example.com/",
        )
        for url in valid_urls:
            with self.subTest(url=url):
                self.assertTrue(tk_actions.is_allowed_external_url(url))

    def test_disallowed_and_deceptive_urls_rejected(self) -> None:
        bad_urls = (
            "",
            "   ",
            " http://127.0.0.1",
            "http://127.0.0.1 ",
            "http://127.0.0.1.evil.example/",
            "http://user@127.0.0.1:47832/",
            "http://@127.0.0.1:47832/",
            "https://user:pass@example.com/",
            "http://example.com/",
            "http://[::1]:47832/",
            "http://127.0.0.1:99999/",
            "http://127.0.0.1:abc/",
            "file:///C:/Windows/win.ini",
            "javascript:alert(1)",
            "data:text/html,hi",
            "ftp://example.com/file",
            "https://",
            "https:example.com",
            "not a url",
            "http://127.0.0.1/\r\n",
            "http://127.0.0.1/\u202e",
        )
        for url in bad_urls:
            with self.subTest(url=url):
                self.assertFalse(tk_actions.is_allowed_external_url(url))

    def test_url_length_boundary_enforced(self) -> None:
        prefix = "https://example.com/"
        exact_max = prefix + ("a" * (2048 - len(prefix)))
        too_long = exact_max + "b"
        self.assertEqual(len(exact_max), 2048)
        self.assertTrue(tk_actions.is_allowed_external_url(exact_max))
        self.assertFalse(tk_actions.is_allowed_external_url(too_long))


class OpenUrlAndLeftClickSettingsTest(unittest.TestCase):
    """Settings validation for open_url actions and left_click_action."""

    def test_valid_open_url_and_left_click_action_accepted(self) -> None:
        settings = fx.sample_settings()
        settings["left_click_action"] = "Open Live Page"
        settings["actions"] = [
            {
                "name": "Open Live Page",
                "kind": "open_url",
                "url": "http://127.0.0.1:47832",
            },
            {
                "name": "Open Docs",
                "kind": "open_url",
                "url": "https://example.com/docs",
            },
        ]
        tk_layout.validate_settings(settings)

    def test_invalid_open_url_actions_rejected(self) -> None:
        bad_entries: list[tuple[str, dict[str, object]]] = [
            ("missing-url", {"name": "Open", "kind": "open_url"}),
            ("non-str-url", {"name": "Open", "kind": "open_url", "url": 123}),
            (
                "non-loopback-http",
                {"name": "Open", "kind": "open_url", "url": "http://example.com/"},
            ),
            (
                "evil-prefix-host",
                {
                    "name": "Open",
                    "kind": "open_url",
                    "url": "http://127.0.0.1.evil.example/",
                },
            ),
            (
                "userinfo",
                {
                    "name": "Open",
                    "kind": "open_url",
                    "url": "http://user@127.0.0.1:47832/",
                },
            ),
            (
                "file-scheme",
                {
                    "name": "Open",
                    "kind": "open_url",
                    "url": "file:///C:/Windows/win.ini",
                },
            ),
            (
                "javascript-scheme",
                {"name": "Open", "kind": "open_url", "url": "javascript:alert(1)"},
            ),
        ]
        for label, entry in bad_entries:
            settings = fx.sample_settings()
            settings["actions"] = [entry]
            with self.subTest(case=label):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)

    def test_invalid_left_click_action_rejected(self) -> None:
        base_actions: list[dict[str, object]] = [
            {
                "name": "Open Live Page",
                "kind": "open_url",
                "url": "http://127.0.0.1:47832",
            }
        ]
        bad_values: tuple[tuple[str, object, bool], ...] = (
            ("missing-match", "Missing Action", True),
            ("no-actions-key", "Open Live Page", False),
            ("non-str", 123, True),
            ("none", None, True),
            ("empty", "", True),
            ("blank", "   ", True),
            ("ctrl", "Bad\x07Name", True),
        )
        for label, value, include_actions in bad_values:
            settings = fx.sample_settings()
            settings["left_click_action"] = value
            if include_actions:
                settings["actions"] = base_actions
            with self.subTest(case=label):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)


class ActionOptionalFieldsTest(unittest.TestCase):
    """Validation of optional group, fragment, check_file, and check_key fields."""

    def test_duplicate_action_name_rejected(self) -> None:
        settings = fx.sample_settings()
        settings["actions"] = [_base_open(), {**_base_open(), "path": r"C:\other.txt"}]
        with self.assertRaisesRegex(tk_layout.LayoutError, "duplicate"):
            tk_layout.validate_settings(settings)

    def test_valid_group_values_accepted_on_all_action_kinds(self) -> None:
        for group in ("primary", "settings"):
            settings = fx.sample_settings()
            settings["actions"] = [
                {**_base_command(), "group": group},
                {**_base_open(), "group": group},
                {**_base_page_app(), "group": group},
            ]
            with self.subTest(group=group):
                tk_layout.validate_settings(settings)

    def test_invalid_group_rejected(self) -> None:
        bad_groups: tuple[object, ...] = (
            "",
            "Primary",
            "SETTINGS",
            "secondary",
            123,
            None,
            ["primary"],
        )
        for bad_group in bad_groups:
            settings = fx.sample_settings()
            settings["actions"] = [{**_base_open(), "group": bad_group}]
            with self.subTest(group=bad_group):
                with self.assertRaisesRegex(tk_layout.LayoutError, "group"):
                    tk_layout.validate_settings(settings)

    def test_valid_page_app_fragments_accepted(self) -> None:
        valid_fragments = (
            "#a",
            "#settings",
            "#doctor_check-1",
            "#" + ("a" * 63),
        )
        for fragment in valid_fragments:
            settings = fx.sample_settings()
            settings["actions"] = [{**_base_page_app(), "fragment": fragment}]
            with self.subTest(fragment=fragment):
                tk_layout.validate_settings(settings)

    def test_invalid_page_app_fragments_rejected(self) -> None:
        bad_fragments: tuple[object, ...] = (
            "",
            "#",
            "settings",
            "#bad space",
            "#bad/slash",
            "#bad?query",
            "#bad\n",
            "#caf\u00e9",
            "#" + ("a" * 64),
            123,
            None,
        )
        for bad_fragment in bad_fragments:
            settings = fx.sample_settings()
            settings["actions"] = [{**_base_page_app(), "fragment": bad_fragment}]
            with self.subTest(fragment=bad_fragment):
                with self.assertRaisesRegex(tk_layout.LayoutError, "fragment"):
                    tk_layout.validate_settings(settings)

    def test_valid_command_check_pair_accepted(self) -> None:
        settings = fx.sample_settings()
        settings["actions"] = [
            {
                **_base_command(),
                "check_file": r"C:\Example\state.json",
                "check_key": "enabled",
            }
        ]
        tk_layout.validate_settings(settings)

    def test_half_set_command_check_pair_rejected(self) -> None:
        cases: tuple[tuple[str, dict[str, object]], ...] = (
            ("file-only", {**_base_command(), "check_file": r"C:\Example\state.json"}),
            ("key-only", {**_base_command(), "check_key": "enabled"}),
        )
        for label, action in cases:
            settings = fx.sample_settings()
            settings["actions"] = [action]
            with self.subTest(case=label):
                with self.assertRaisesRegex(
                    tk_layout.LayoutError,
                    "check_file and check_key must both be set or both be omitted",
                ):
                    tk_layout.validate_settings(settings)

    def test_invalid_command_check_file_rejected(self) -> None:
        bad_files: tuple[object, ...] = (
            123,
            None,
            "",
            r"relative\state.json",
            r"\\server\share\state.json",
            r"C:\Example\..\state.json",
            "C:\\Example\\bad\x00.json",
        )
        for bad_file in bad_files:
            settings = fx.sample_settings()
            settings["actions"] = [
                {
                    **_base_command(),
                    "check_file": bad_file,
                    "check_key": "enabled",
                }
            ]
            with self.subTest(check_file=bad_file):
                with self.assertRaisesRegex(tk_layout.LayoutError, "check_file"):
                    tk_layout.validate_settings(settings)

    def test_invalid_command_check_key_rejected(self) -> None:
        bad_keys: tuple[object, ...] = (
            123,
            None,
            "",
            "   ",
            "bad\x00key",
            "bad\u202ekey",
        )
        for bad_key in bad_keys:
            settings = fx.sample_settings()
            settings["actions"] = [
                {
                    **_base_command(),
                    "check_file": r"C:\Example\state.json",
                    "check_key": bad_key,
                }
            ]
            with self.subTest(check_key=bad_key):
                with self.assertRaisesRegex(tk_layout.LayoutError, "check_key"):
                    tk_layout.validate_settings(settings)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
