"""Tests for tk_shortcut: Start-menu .lnk path, PowerShell argv/env, write and remove."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402, F401 - follows sys.path bootstrap
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported


class ShortcutPathTest(unittest.TestCase):
    """shortcut_path places <display_name>.lnk under Start Menu Programs."""

    def test_shortcut_path_under_app_data(self) -> None:
        app_data = Path("C:/Example/AppData/Roaming")
        self.assertEqual(
            tk_shortcut.shortcut_path(app_data, "Example Tool"),
            app_data
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Example Tool.lnk",
        )

    def test_shortcut_path_rejects_invalid_display_name(self) -> None:
        app_data = Path("C:/Example/AppData/Roaming")
        for bad in ("../evil", "CON", "a:b", "Tool\u202eName"):
            with self.subTest(display_name=bad):
                with self.assertRaises(ValueError):
                    tk_shortcut.shortcut_path(app_data, bad)


class OpenArgumentsTest(unittest.TestCase):
    """open_arguments names the settings file on a Windows command line."""

    def test_quotes_a_path_only_when_it_needs_it(self) -> None:
        for path, expected in (
            (r"C:\Example\Tool\settings.json", r"--open C:\Example\Tool\settings.json"),
            (
                r"C:\Example User\Tool\settings.json",
                r'--open "C:\Example User\Tool\settings.json"',
            ),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    tk_shortcut.open_arguments(PureWindowsPath(path)), expected
                )


class BuildShortcutArgvTest(unittest.TestCase):
    """build_shortcut_argv uses PowerShell 5.1 -EncodedCommand and env-only parameters."""

    def test_uses_powershell_encoded_command_and_env_vars(self) -> None:
        lnk = Path("C:/Example/AppData/Programs/Tool; calc.lnk")
        target = Path("C:/Example/App/TrayKit.Shell.exe")
        workdir = Path("C:/Example/Data")
        app_id = "local.example.tray$(whoami)"
        desc = 'Example "quoted" `backtick` $env:PATH tray'
        arguments = '--open "C:/Example/Data; $(calc)/settings.json"'

        argv, env = tk_shortcut.build_shortcut_argv(
            lnk_path=lnk,
            target=target,
            working_dir=workdir,
            app_id=app_id,
            description=desc,
            arguments=arguments,
            environ={
                "SYSTEMROOT": r"D:\Windows",
                "systemroot": r"E:\Duplicate",
                "TEMP": r"C:\Temp",
                "SECRET_TOKEN": "do-not-leak",
            },
        )

        self.assertEqual(
            argv[:4],
            [
                r"D:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
            ],
        )
        decoded = base64.b64decode(argv[4]).decode("utf-16-le")
        self.assertEqual(decoded, tk_shortcut.SHORTCUT_SCRIPT)
        # Hostile values must never appear in argv or the decoded script.
        for hostile in (str(lnk), str(target), str(workdir), app_id, desc, arguments):
            self.assertNotIn(hostile, " ".join(argv))
            self.assertNotIn(hostile, decoded)
        self.assertEqual(env["TRAY_KIT_SHORTCUT_PATH"], str(lnk))
        self.assertEqual(env["TRAY_KIT_SHORTCUT_TARGET"], str(target))
        self.assertEqual(env["TRAY_KIT_SHORTCUT_WORKDIR"], str(workdir))
        self.assertEqual(env["TRAY_KIT_SHORTCUT_APP_ID"], app_id)
        self.assertEqual(env["TRAY_KIT_SHORTCUT_DESCRIPTION"], desc)
        self.assertEqual(env["TRAY_KIT_SHORTCUT_ARGUMENTS"], arguments)
        self.assertEqual(env["SYSTEMROOT"], r"D:\Windows")
        self.assertNotIn("systemroot", env)
        self.assertEqual(env["TEMP"], r"C:\Temp")
        self.assertNotIn("SECRET_TOKEN", env)

    def test_system_root_falls_back_when_missing_or_non_local(self) -> None:
        for bad_env in (
            {},
            {"SYSTEMROOT": ""},
            {"SystemRoot": r"\\server\share\Windows"},
            {"systemroot": r"relative\Windows"},
            {"SYSTEMROOT": r"C:\Windows\..\Evil"},
            {"SYSTEMROOT": "C:\\Win\x00dows"},
            {"SYSTEMROOT": "/posix/not/windows"},
        ):
            with self.subTest(environ=bad_env):
                argv, env = tk_shortcut.build_shortcut_argv(
                    lnk_path=Path("a.lnk"),
                    target=Path("a.exe"),
                    working_dir=Path("d"),
                    app_id="local.example.tray",
                    description="Example tray",
                    arguments="",
                    environ=bad_env,
                )
                self.assertEqual(
                    argv[0],
                    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                )
                self.assertEqual(env["SYSTEMROOT"], r"C:\Windows")

    def test_shortcut_script_sets_aumid_and_clears_propvariant(self) -> None:
        script = tk_shortcut.SHORTCUT_SCRIPT
        self.assertIn("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3", script)
        self.assertIn("PropVariantClear", script)
        self.assertIn("IShellLinkW", script)
        self.assertIn("IPropertyStore", script)
        self.assertIn("IPersistFile", script)
        self.assertIn("ReparsePoint", script)
        self.assertIn("link.SetArguments(arguments);", script)
        for var in (
            "TRAY_KIT_SHORTCUT_PATH",
            "TRAY_KIT_SHORTCUT_TARGET",
            "TRAY_KIT_SHORTCUT_WORKDIR",
            "TRAY_KIT_SHORTCUT_APP_ID",
            "TRAY_KIT_SHORTCUT_DESCRIPTION",
            "TRAY_KIT_SHORTCUT_ARGUMENTS",
            "TRAY_KIT_LNK_ICON",
        ):
            self.assertIn(var, script)
        self.assertIn("link.SetIconLocation(iconPath, 0);", script)

    def test_icon_path_populates_icon_env_or_empty_when_omitted(self) -> None:
        icon = Path("C:/Example/App; $(calc)/app.ico")
        argv_with, env_with = tk_shortcut.build_shortcut_argv(
            lnk_path=Path("a.lnk"),
            target=Path("a.exe"),
            working_dir=Path("d"),
            app_id="local.example.tray",
            description="Example tray",
            arguments="",
            icon_path=icon,
            environ={},
        )
        self.assertEqual(env_with[tk_shortcut.ICON_ENV], str(icon))
        self.assertEqual(tk_shortcut.ICON_ENV, "TRAY_KIT_LNK_ICON")
        self.assertNotIn(str(icon), " ".join(argv_with))

        _, env_without = tk_shortcut.build_shortcut_argv(
            lnk_path=Path("a.lnk"),
            target=Path("a.exe"),
            working_dir=Path("d"),
            app_id="local.example.tray",
            description="Example tray",
            arguments="",
            environ={},
        )
        self.assertEqual(env_without[tk_shortcut.ICON_ENV], "")


class RealWriteShortcutTest(unittest.TestCase):
    """real_write_shortcut runs PowerShell and fails loudly on every error."""

    def test_succeeds_on_zero_exit(self) -> None:
        seen: list[tuple[list[str], float, dict[str, str]]] = []

        def _run(
            argv: Sequence[str], timeout: float, env: Mapping[str, str]
        ) -> subprocess.CompletedProcess[str]:
            seen.append((list(argv), timeout, dict(env)))
            return subprocess.CompletedProcess(list(argv), 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            lnk = Path(tmp) / "Programs" / "Example.lnk"
            icon = Path(tmp) / "app.ico"
            tk_shortcut.real_write_shortcut(
                lnk_path=lnk,
                target=Path(tmp) / "Tray.exe",
                working_dir=Path(tmp),
                app_id="local.example.tray",
                description="Example tray",
                arguments="",
                icon_path=icon,
                environ={"SYSTEMROOT": r"C:\Windows"},
                run=_run,
            )

        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], tk_shortcut.SHORTCUT_TIMEOUT_S)
        self.assertEqual(seen[0][2]["TRAY_KIT_SHORTCUT_APP_ID"], "local.example.tray")
        self.assertEqual(seen[0][2]["TRAY_KIT_LNK_ICON"], str(icon))

    def test_fails_loudly_on_nonzero_timeout_and_oserror(self) -> None:
        cases: list[tuple[str, tk_shortcut.RunShortcutCmd, str]] = [
            (
                "nonzero_stderr",
                lambda argv, _t, _e: subprocess.CompletedProcess(
                    list(argv), 1, stdout="", stderr="COM error 0x80070005"
                ),
                "COM error",
            ),
            (
                "nonzero_empty",
                lambda argv, _t, _e: subprocess.CompletedProcess(
                    list(argv), 3, stdout="", stderr=""
                ),
                "exit 3",
            ),
            (
                "timeout",
                lambda argv, t, _e: (_ for _ in ()).throw(
                    subprocess.TimeoutExpired(list(argv), t)
                ),
                "timed out",
            ),
            (
                "missing_powershell",
                lambda _argv, _t, _e: (_ for _ in ()).throw(
                    FileNotFoundError("powershell.exe not found")
                ),
                "could not run",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            lnk = Path(tmp) / "Example.lnk"
            for name, runner, pattern in cases:
                with self.subTest(case=name):
                    with self.assertRaisesRegex(tk_shortcut.ShortcutError, pattern):
                        tk_shortcut.real_write_shortcut(
                            lnk_path=lnk,
                            target=Path(tmp) / "Tray.exe",
                            working_dir=Path(tmp),
                            app_id="local.example.tray",
                            description="Example tray",
                            arguments="",
                            environ={},
                            run=runner,
                        )

    def test_refuses_symlink_shortcut_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "other.lnk"
            other.write_bytes(b"x")
            lnk = root / "Example.lnk"
            os.symlink(other, lnk)
            called = False

            def _run(
                argv: Sequence[str], _t: float, _e: Mapping[str, str]
            ) -> subprocess.CompletedProcess[str]:
                nonlocal called
                called = True
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            with self.assertRaisesRegex(tk_shortcut.ShortcutError, "symbolic link"):
                tk_shortcut.real_write_shortcut(
                    lnk_path=lnk,
                    target=root / "Tray.exe",
                    working_dir=root,
                    app_id="local.example.tray",
                    description="Example tray",
                    arguments="",
                    environ={},
                    run=_run,
                )
            self.assertFalse(called)


class RealRemoveShortcutTest(unittest.TestCase):
    """real_remove_shortcut deletes a regular file, ignores missing, refuses symlink."""

    def test_removes_existing_and_succeeds_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lnk = Path(tmp) / "Example.lnk"
            lnk.write_bytes(b"lnk")
            tk_shortcut.real_remove_shortcut(lnk)
            self.assertFalse(lnk.exists())
            # Second call when already absent succeeds silently.
            tk_shortcut.real_remove_shortcut(lnk)

    def test_refuses_symlink_shortcut(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "other.lnk"
            other.write_bytes(b"keep")
            lnk = root / "Example.lnk"
            os.symlink(other, lnk)

            with self.assertRaisesRegex(tk_shortcut.ShortcutError, "symbolic link"):
                tk_shortcut.real_remove_shortcut(lnk)
            self.assertTrue(other.exists())

    def test_refuses_directory_at_shortcut_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Example.lnk"
            folder.mkdir()
            with self.assertRaisesRegex(tk_shortcut.ShortcutError, "regular file"):
                tk_shortcut.real_remove_shortcut(folder)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
