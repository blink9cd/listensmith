"""Tests for tk_layout: Windows tray layout validation and settings contract checks."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import tk_layout  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported


_CORE = Path(__file__).resolve().parents[1] / "windows" / "Core"


def _csharp_constant(source: Path, name: str) -> str:
    """The value of the one ``const string`` *name* that *source* declares."""
    text = source.read_text(encoding="utf-8")
    [value] = re.findall(rf'const string {name} = "([^"]*)";', text)
    return str(value)


def _write_json(folder: Path, data: object) -> Path:
    path = folder / "tray_layout.json"
    path.write_bytes(json.dumps(data).encode("utf-8"))
    return path


def _valid_doc() -> dict[str, object]:
    return {
        "version": "1.2.3",
        "display_name": "Example Tool",
        "job_name": "local.example.tray",
        "exe_name": "TrayKit.Shell.exe",
        "data_dir": "Example/Tool",
        "install_dir": "Example/Tool/tray",
    }


class LoadLayoutTest(unittest.TestCase):
    """Valid and refused tray layout files."""

    def test_valid_layout_and_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_json(Path(tmp), _valid_doc())
            layout = tk_layout.load_layout(path)
            self.assertEqual(layout.version, "1.2.3")
            self.assertEqual(layout.display_name, "Example Tool")
            self.assertEqual(layout.job_name, "local.example.tray")
            self.assertEqual(layout.exe_name, "TrayKit.Shell.exe")
            self.assertEqual(layout.extras, {})
            base = Path(tmp) / "LocalAppData"
            paths = layout.paths(base)
            self.assertEqual(paths.data_dir, base / "Example/Tool")
            self.assertEqual(paths.install_dir, base / "Example/Tool/tray")
            self.assertEqual(paths.settings_file, base / "Example/Tool/settings.json")
            self.assertEqual(
                paths.executable, base / "Example/Tool/tray/TrayKit.Shell.exe"
            )

    def test_declared_extra_keys_are_accepted_and_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = _valid_doc()
            doc["tool_slug"] = "example"
            doc["state_dir"] = "Example/State"
            path = _write_json(Path(tmp), doc)
            layout = tk_layout.load_layout(
                path,
                name_keys=frozenset({"tool_slug"}),
                path_keys=frozenset({"state_dir"}),
            )
            self.assertEqual(layout.extras["tool_slug"], "example")
            self.assertEqual(layout.extras["state_dir"], "Example/State")
            with self.assertRaises(TypeError):
                layout.extras["tool_slug"] = "other"  # type: ignore[index]

    def test_unreadable_file_raises_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(Path(tmp) / "missing.json")

    def test_invalid_utf8_raises_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tray_layout.json"
            path.write_bytes(b"\xff\xfe")
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(path)

    def test_invalid_json_and_non_object_raise_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_bytes(b"{not json")
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(bad)
            arr = _write_json(Path(tmp), ["not", "an", "object"])
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(arr)

    def test_missing_key_raises_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = _valid_doc()
            del doc["install_dir"]
            with self.assertRaisesRegex(tk_layout.LayoutError, "install_dir"):
                tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_undeclared_key_raises_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = _valid_doc()
            doc["extra_surprise"] = "nope"
            with self.assertRaisesRegex(tk_layout.LayoutError, "extra_surprise"):
                tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_non_string_and_empty_values_raise_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad_value in (123, "", None):
                doc = _valid_doc()
                doc["version"] = bad_value
                with self.subTest(value=bad_value):
                    with self.assertRaises(tk_layout.LayoutError):
                        tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_absolute_and_dotdot_paths_raise_layout_error(self) -> None:
        bad_paths = [
            "/etc/tray",
            "~/AppData",
            "C:\\Example\\tray",
            "C:Example\\tray",
            "\\\\server\\share\\tray",
            "\\rooted\\tray",
            "Example/../other",
            "Example\\..\\other",
            "..",
            ".",
            "./.",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("data_dir", "install_dir"):
                for value in bad_paths:
                    doc = _valid_doc()
                    doc[key] = value
                    with self.subTest(key=key, value=value):
                        with self.assertRaises(tk_layout.LayoutError):
                            tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_invalid_name_and_job_name_raise_layout_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad_exe in ("sub/Tray.exe", "sub\\Tray.exe", ".", ".."):
                doc = _valid_doc()
                doc["exe_name"] = bad_exe
                with self.subTest(exe_name=bad_exe):
                    with self.assertRaises(tk_layout.LayoutError):
                        tk_layout.load_layout(_write_json(Path(tmp), doc))
            doc = _valid_doc()
            doc["job_name"] = "bad name with spaces"
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_invalid_display_name_raises_layout_error(self) -> None:
        bad_names = [
            "a/b",
            "a\\b",
            "a:b",
            "a*b",
            "a?b",
            'a"b',
            "a<b",
            "a>b",
            "a|b",
            ".",
            "..",
            "Tool.",
            "Tool ",
            "   ",
            "Tool\x00Name",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for bad_name in bad_names:
                doc = _valid_doc()
                doc["display_name"] = bad_name
                with self.subTest(display_name=bad_name):
                    with self.assertRaises(tk_layout.LayoutError):
                        tk_layout.load_layout(_write_json(Path(tmp), doc))

    def test_load_layout_accepts_bom_refuses_symlink_oversized_and_nan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bom_path = root / "bom.json"
            bom_path.write_bytes(
                b"\xef\xbb\xbf" + json.dumps(_valid_doc()).encode("utf-8")
            )
            self.assertEqual(
                tk_layout.load_layout(bom_path).display_name, "Example Tool"
            )

            link_path = root / "link.json"
            os.symlink(bom_path, link_path)
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(link_path)

            nan_path = root / "nan.json"
            nan_path.write_bytes(b'{"version": NaN}')
            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.load_layout(nan_path)

    def test_reserved_names_env_tokens_controls_and_nested_data_dir_rejected(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for key, bad_val in (
                ("display_name", "CON"),
                ("display_name", "nul.txt"),
                ("display_name", "COM1"),
                ("display_name", "%USERPROFILE%"),
                ("display_name", "Tool\x7fName"),
                ("display_name", "Tool\u202eName"),
                ("data_dir", "Example/CON/Tool"),
                ("data_dir", "Example/%TEMP%/Tool"),
                ("data_dir", "Example/Bad:Dir"),
                ("exe_name", "NUL.exe"),
                ("exe_name", "Bad?Exe.exe"),
            ):
                doc = _valid_doc()
                doc[key] = bad_val
                with self.subTest(key=key, val=bad_val):
                    with self.assertRaises(tk_layout.LayoutError):
                        tk_layout.load_layout(_write_json(Path(tmp), doc))

            for data_dir, install_dir in (
                ("Example/Tool", "Example/Tool"),
                ("Example/Tool/tray/data", "Example/Tool/tray"),
            ):
                doc = _valid_doc()
                doc["data_dir"] = data_dir
                doc["install_dir"] = install_dir
                with self.subTest(data_dir=data_dir, install_dir=install_dir):
                    with self.assertRaises(tk_layout.LayoutError):
                        tk_layout.load_layout(_write_json(Path(tmp), doc))

            with self.assertRaises(tk_layout.LayoutError):
                tk_layout.TrayLayout(
                    version="1.0",
                    display_name="CON",
                    job_name="local.example.tray",
                    exe_name="Tray.exe",
                    data_dir="Example/Data",
                    install_dir="Example/Tray",
                    extras=MappingProxyType({}),
                )


class SharedNamesTest(unittest.TestCase):
    """The C# shell and this half must agree on the names they exchange."""

    def test_the_closed_record_has_one_name(self) -> None:
        layout = tk_layout.TrayLayout(**_valid_doc(), extras={})  # type: ignore[arg-type]
        paths = layout.paths(Path("LocalAppData"))
        name = _csharp_constant(_CORE / "ClosedRecord.cs", "FileName")
        self.assertEqual(paths.closed_file, paths.data_dir / name)

    def test_the_open_flag_has_one_name(self) -> None:
        flag = _csharp_constant(_CORE / "OpenRequest.cs", "OpenFlag")
        self.assertEqual(tk_shortcut.OPEN_FLAG, flag)


class ValidateSettingsTest(unittest.TestCase):
    """Contract validation of settings.json mappings."""

    def test_sample_settings_is_valid(self) -> None:
        tk_layout.validate_settings(
            fx.sample_settings(), expected_job="local.example.tray"
        )

    def test_unknown_extra_keys_are_allowed(self) -> None:
        settings = fx.sample_settings()
        settings["extra_tool_hint"] = 42
        tk_layout.validate_settings(settings)

    def test_invalid_format_rejected(self) -> None:
        for bad_format in (2, 0, "1", 1.0, True, None):
            settings = fx.sample_settings()
            settings["format"] = bad_format
            with self.subTest(format=bad_format):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)

    def test_missing_required_key_rejected(self) -> None:
        settings = fx.sample_settings()
        del settings["attention_key"]
        with self.assertRaisesRegex(tk_layout.LayoutError, "attention_key"):
            tk_layout.validate_settings(settings)

    def test_invalid_stale_after_minutes_rejected(self) -> None:
        for bad in (0, -5, True, 1.5, "90"):
            settings = fx.sample_settings()
            settings["stale_after_minutes"] = bad
            with self.subTest(stale=bad):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)

    def test_invalid_string_field_rejected(self) -> None:
        settings = fx.sample_settings()
        settings["display_name"] = 7
        with self.assertRaises(tk_layout.LayoutError):
            tk_layout.validate_settings(settings)

    def test_invalid_pages_rejected(self) -> None:
        for bad_pages in (
            "not-a-list",
            [123],
            [{"name": "OnlyName"}],
            [{"name": 1, "path": "a"}],
        ):
            settings = fx.sample_settings()
            settings["pages"] = bad_pages
            with self.subTest(pages=bad_pages):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)

    def test_login_job_mismatch_rejected(self) -> None:
        settings = fx.sample_settings()
        with self.assertRaisesRegex(tk_layout.LayoutError, "login_job"):
            tk_layout.validate_settings(settings, expected_job="local.other.tray")

    def test_unsafe_settings_paths_executables_controls_and_overflow_rejected(
        self,
    ) -> None:
        cases: list[tuple[str, object]] = [
            ("stale_after_minutes", 1 << 31),
            ("python", "python.exe"),
            ("python", r"C:\Example\python"),
            ("python", r"C:\Example\python.bat"),
            ("python", r"C:\Example\python.cmd"),
            ("python", "/usr/local/bin/python.bat"),
            ("python", "/usr/local/bin/python.cmd"),
            ("python", r"\\server\share\python.exe"),
            ("python", r"C:\Example\..\python.exe"),
            ("command", r"relative\tray.py"),
            ("command", r"\\server\share\tray.py"),
            ("tray_file", r"relative\tray.json"),
            ("tray_file", r"C:\Example\..\tray.json"),
            ("login_job", "bad job name"),
            ("display_name", ""),
            ("display_name", "Tool\x07Name"),
            ("display_name", "Tool\u202eName"),
            ("pages", [{"name": "Status", "path": r"relative\status.html"}]),
            ("pages", [{"name": "Status", "path": r"\\server\share\status.html"}]),
            ("pages", [{"name": "Bad\x00Name", "path": r"C:\Example\status.html"}]),
        ]
        for key, bad_val in cases:
            settings = fx.sample_settings()
            settings[key] = bad_val
            with self.subTest(key=key, val=bad_val):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)

    def test_posix_absolute_python_path_is_allowed(self) -> None:
        settings = fx.sample_settings()
        settings["python"] = "/usr/local/bin/python3"
        tk_layout.validate_settings(settings)

    def test_optional_icon_paths_both_valid_accepted(self) -> None:
        settings = fx.sample_settings()
        settings["icon_small"] = r"C:\Example\icons\tray.svg"
        settings["icon_large"] = r"C:\Example\icons\app.svg"
        tk_layout.validate_settings(settings)

    def test_only_one_icon_path_rejected(self) -> None:
        for present in ("icon_small", "icon_large"):
            settings = fx.sample_settings()
            settings[present] = r"C:\Example\icons\icon.svg"
            with self.subTest(present=present):
                with self.assertRaisesRegex(
                    tk_layout.LayoutError,
                    "icon_small and icon_large must both be set or both be omitted",
                ):
                    tk_layout.validate_settings(settings)

    def test_invalid_icon_paths_rejected(self) -> None:
        bad_values: tuple[object, ...] = (
            123,
            "",
            r"relative\icon.svg",
            r"\\server\share\icon.svg",
            r"C:\Example\..\icon.svg",
            "C:\\Example\\bad\x00.svg",
        )
        for bad_key in ("icon_small", "icon_large"):
            other_key = "icon_large" if bad_key == "icon_small" else "icon_small"
            for bad_val in bad_values:
                settings = fx.sample_settings()
                settings[other_key] = r"C:\Example\icons\ok.svg"
                settings[bad_key] = bad_val
                with self.subTest(key=bad_key, val=bad_val):
                    with self.assertRaisesRegex(tk_layout.LayoutError, bad_key):
                        tk_layout.validate_settings(settings)

    def test_optional_actions_valid_command_open_and_page_app_accepted(self) -> None:
        settings = fx.sample_settings()
        settings["actions"] = [
            {"name": "Sync Now", "kind": "command", "command": r"C:\Example\sync.exe"},
            {
                "name": "Run Check",
                "kind": "command",
                "command": r"C:\Example\check.exe",
                "args": ["--mode", "quick"],
                "timeout_seconds": 60,
                "busy_label": "Checking...",
            },
            {"name": "Open Logs", "kind": "open", "path": r"C:\Example\logs"},
            {
                "name": "Open App",
                "kind": "page_app",
                "settings_path": r"C:\Example\page-app.json",
                "web_root": r"C:\Example\web",
            },
        ]
        tk_layout.validate_settings(settings)
        settings["actions"] = []
        tk_layout.validate_settings(settings)

    def test_invalid_actions_rejected(self) -> None:
        base_open: dict[str, object] = {
            "name": "Logs",
            "kind": "open",
            "path": r"C:\Example\logs",
        }
        base_cmd: dict[str, object] = {
            "name": "Run",
            "kind": "command",
            "command": r"C:\Example\run.exe",
        }
        base_app: dict[str, object] = {
            "name": "App",
            "kind": "page_app",
            "settings_path": r"C:\Example\page-app.json",
            "web_root": r"C:\Example\web",
        }
        bad_paths: tuple[object, ...] = (9, "", r"rel\x", r"\\s\sh\x", r"C:\a\..\x")
        bad_actions: list[tuple[str, object]] = [
            ("non-list-str", "not-a-list"),
            ("non-list-dict", {}),
            ("non-mapping-item", [123]),
            ("missing-name", [{"kind": "open", "path": r"C:\Example\logs"}]),
            ("non-str-name", [{**base_open, "name": 5}]),
            ("blank-name", [{**base_open, "name": "  "}]),
            ("ctrl-name", [{**base_open, "name": "Bad\x07"}]),
            ("missing-kind", [{"name": "Run", "command": r"C:\Example\run.exe"}]),
            ("unknown-kind", [{"name": "Run", "kind": "shell"}]),
            ("open-missing-path", [{"name": "Logs", "kind": "open"}]),
            ("cmd-missing", [{"name": "Run", "kind": "command"}]),
            (
                "app-no-settings",
                [{"name": "A", "kind": "page_app", "web_root": r"C:\W"}],
            ),
            (
                "app-no-web",
                [{"name": "A", "kind": "page_app", "settings_path": r"C:\S"}],
            ),
            ("args-non-list", [{**base_cmd, "args": "--flag"}]),
            ("args-non-str", [{**base_cmd, "args": [123]}]),
            ("args-ctrl", [{**base_cmd, "args": ["ok", "bad\x00"]}]),
            ("timeout-bool", [{**base_cmd, "timeout_seconds": True}]),
            ("timeout-zero", [{**base_cmd, "timeout_seconds": 0}]),
            ("timeout-neg", [{**base_cmd, "timeout_seconds": -5}]),
            ("timeout-str", [{**base_cmd, "timeout_seconds": "10"}]),
            ("busy-non-str", [{**base_cmd, "busy_label": 42}]),
            ("busy-blank", [{**base_cmd, "busy_label": "   "}]),
            ("busy-ctrl", [{**base_cmd, "busy_label": "Busy\u202e"}]),
        ]
        for bad in bad_paths:
            bad_actions.extend(
                [
                    (f"open-path-{bad!r}", [{**base_open, "path": bad}]),
                    (f"cmd-path-{bad!r}", [{**base_cmd, "command": bad}]),
                    (f"app-settings-{bad!r}", [{**base_app, "settings_path": bad}]),
                    (f"app-web-root-{bad!r}", [{**base_app, "web_root": bad}]),
                ]
            )
        for label, value in bad_actions:
            settings = fx.sample_settings()
            settings["actions"] = value
            with self.subTest(case=label):
                with self.assertRaises(tk_layout.LayoutError):
                    tk_layout.validate_settings(settings)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
