"""Behavioral CLI tests for ``build``, ``serve``, ``allow``, ``ignore``, and stubs.

All tests use injected fakes for subprocess execution and operate strictly inside
temporary directories so nothing touches the real host.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import io
import json
import stat
import sys
import tempfile
import types
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_ADAPTER_DIR = _TESTS_DIR.parent
if str(_ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ADAPTER_DIR))

import windows_adapter  # noqa: E402 - bootstraps src/ on sys.path
import wa_ops  # noqa: E402 - subject under test


def _make_host(
    home: Path, adapter_dir: Path
) -> tuple[wa_ops.AdapterHost, io.StringIO, io.StringIO]:
    """Create an isolated ``AdapterHost`` capturing stdout and stderr."""
    out = io.StringIO()
    err = io.StringIO()
    host = wa_ops.AdapterHost(home=home, adapter_dir=adapter_dir, out=out, err=err)
    return host, out, err


def _record_runner(
    seen: list[list[str]], code: int = 0
) -> Callable[[Sequence[str]], int]:
    """Return a fake runner that appends argv to ``seen`` and returns ``code``."""

    def _run(argv: Sequence[str]) -> int:
        seen.append(list(argv))
        return code

    return _run


def _write_json(path: Path, payload: object) -> None:
    """Write ``payload`` as UTF-8 JSON with LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{json.dumps(payload, indent=2)}\n", encoding="utf-8", newline="\n"
    )


class BuildCommandTest(unittest.TestCase):
    """``build`` invokes ``dotnet build`` with ``-warnaserror`` via the injected runner."""

    def test_build_defaults_to_release_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slnx = root / "adapter" / "app" / wa_ops.SLNX_NAME
            slnx.parent.mkdir(parents=True)
            slnx.write_text("<Solution />\n", encoding="utf-8", newline="\n")
            host, out, err = _make_host(root / "home", root / "adapter")
            seen: list[list[str]] = []

            ops = wa_ops.AdapterOps(run_command=_record_runner(seen))
            code = windows_adapter.main(["build"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertEqual(err.getvalue(), "")
            self.assertIn("Release", out.getvalue())
            self.assertEqual(
                seen,
                [["dotnet", "build", str(slnx), "-c", "Release", "-warnaserror"]],
            )

    def test_build_supports_debug_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slnx = root / "adapter" / "app" / wa_ops.SLNX_NAME
            slnx.parent.mkdir(parents=True)
            slnx.write_text("<Solution />\n", encoding="utf-8", newline="\n")
            host, _out, _err = _make_host(root / "home", root / "adapter")
            seen: list[list[str]] = []
            ops = wa_ops.AdapterOps(run_command=_record_runner(seen))
            code = windows_adapter.main(
                ["build", "--configuration", "Debug"], host=host, ops=ops
            )
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertEqual(
                seen,
                [["dotnet", "build", str(slnx), "-c", "Debug", "-warnaserror"]],
            )

    def test_build_fails_when_solution_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _out, err = _make_host(root / "home", root / "adapter")
            code = windows_adapter.main(["build"], host=host)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn(wa_ops.SLNX_NAME, err.getvalue())

    def test_build_propagates_nonzero_exit_as_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slnx = root / "adapter" / "app" / wa_ops.SLNX_NAME
            slnx.parent.mkdir(parents=True)
            slnx.write_text("<Solution />\n", encoding="utf-8", newline="\n")
            host, _out, err = _make_host(root / "home", root / "adapter")
            ops = wa_ops.AdapterOps(run_command=lambda _argv: 1)
            code = windows_adapter.main(["build"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("build failed", err.getvalue().lower())

    def test_build_handles_oserror_from_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slnx = root / "adapter" / "app" / wa_ops.SLNX_NAME
            slnx.parent.mkdir(parents=True)
            slnx.write_text("<Solution />\n", encoding="utf-8", newline="\n")
            host, _out, err = _make_host(root / "home", root / "adapter")

            def fail_run(_argv: Sequence[str]) -> int:
                raise FileNotFoundError("dotnet not found")

            ops = wa_ops.AdapterOps(run_command=fail_run)
            code = windows_adapter.main(["build"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("dotnet not found", err.getvalue())


class ServeCommandTest(unittest.TestCase):
    """``serve`` locates the built host executable and runs it with ``--config``."""

    def test_serve_prefers_release_exe_over_debug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter_dir = root / "adapter"
            release_exe = (
                adapter_dir
                / "app"
                / "Host"
                / "bin"
                / "Release"
                / wa_ops.HOST_TFM
                / wa_ops.HOST_EXE_NAME
            )
            debug_exe = (
                adapter_dir
                / "app"
                / "Host"
                / "bin"
                / "Debug"
                / wa_ops.HOST_TFM
                / wa_ops.HOST_EXE_NAME
            )
            for exe in (release_exe, debug_exe):
                exe.parent.mkdir(parents=True, exist_ok=True)
                exe.write_bytes(b"stub")

            host, _out, err = _make_host(root / "home", adapter_dir)
            seen: list[list[str]] = []
            ops = wa_ops.AdapterOps(run_host=_record_runner(seen))
            code = windows_adapter.main(["serve"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertEqual(err.getvalue(), "")
            expected_cfg = root / "home" / ".config" / "listensmith" / "windows.json"
            self.assertEqual(seen, [[str(release_exe), "--config", str(expected_cfg)]])

    def test_serve_falls_back_to_debug_exe_and_passes_custom_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter_dir = root / "adapter"
            debug_exe = (
                adapter_dir
                / "app"
                / "Host"
                / "bin"
                / "Debug"
                / wa_ops.HOST_TFM
                / wa_ops.HOST_EXE_NAME
            )
            debug_exe.parent.mkdir(parents=True, exist_ok=True)
            debug_exe.write_bytes(b"stub")

            custom_cfg = root / "custom.json"
            host, _out, _err = _make_host(root / "home", adapter_dir)
            seen: list[list[str]] = []
            ops = wa_ops.AdapterOps(run_host=_record_runner(seen))
            code = windows_adapter.main(
                ["serve", "--config", str(custom_cfg)], host=host, ops=ops
            )
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertEqual(seen, [[str(debug_exe), "--config", str(custom_cfg)]])

    def test_serve_exits_2_with_build_instructions_when_exe_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _out, err = _make_host(root / "home", root / "adapter")
            code = windows_adapter.main(["serve"], host=host)
            self.assertEqual(code, wa_ops.EXIT_REFUSED)
            self.assertIn("build", err.getvalue().lower())
            self.assertIn(wa_ops.HOST_EXE_NAME, err.getvalue())

    def test_serve_handles_oserror_from_host_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter_dir = root / "adapter"
            release_exe = (
                adapter_dir
                / "app"
                / "Host"
                / "bin"
                / "Release"
                / wa_ops.HOST_TFM
                / wa_ops.HOST_EXE_NAME
            )
            release_exe.parent.mkdir(parents=True, exist_ok=True)
            release_exe.write_bytes(b"stub")

            host, _out, err = _make_host(root / "home", adapter_dir)

            def fail_host(_argv: Sequence[str]) -> int:
                raise OSError("cannot launch")

            ops = wa_ops.AdapterOps(run_host=fail_host)
            code = windows_adapter.main(["serve"], host=host, ops=ops)
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("cannot launch", err.getvalue())


class AllowIgnoreCommandTest(unittest.TestCase):
    """``allow`` and ``ignore`` mutate config atomically with symlink refusal."""

    def test_allow_initializes_config_and_dedupes_case_insensitively(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            cfg_path = home / ".config" / "listensmith" / "windows.json"

            host, out, _err = _make_host(home, root / "adapter")
            code = windows_adapter.main(["allow", "--player", "Retro.exe"], host=host)
            self.assertEqual(code, wa_ops.EXIT_OK)
            self.assertIn("Retro.exe", out.getvalue())
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["allowed_players"], ["Retro.exe"])

            host2, _out2, _err2 = _make_host(home, root / "adapter")
            code2 = windows_adapter.main(
                ["allow", "--player", "retro.exe", "--name", "Retro Player"],
                host=host2,
            )
            self.assertEqual(code2, wa_ops.EXIT_OK)
            saved2 = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(
                saved2["allowed_players"],
                [{"app_id": "retro.exe", "name": "Retro Player"}],
            )

    def test_allow_removes_from_ignored_and_ignore_removes_from_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            cfg_path = root / "win.json"
            _write_json(
                cfg_path,
                {
                    "allowed_players": [
                        {"app_id": "Keep.exe", "name": "Keep"},
                        "Flip.exe",
                        123,
                    ],
                    "ignored_players": ["Other.exe"],
                },
            )

            host, _out, _err = _make_host(home, root / "adapter")
            code = windows_adapter.main(
                ["ignore", "--player", "flip.exe", "--config", str(cfg_path)],
                host=host,
            )
            self.assertEqual(code, wa_ops.EXIT_OK)
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(
                saved["allowed_players"],
                [{"app_id": "Keep.exe", "name": "Keep"}, 123],
            )
            self.assertEqual(saved["ignored_players"], ["Other.exe", "flip.exe"])

            code_dup = windows_adapter.main(
                ["ignore", "--player", "FLIP.EXE", "--config", str(cfg_path)],
                host=host,
            )
            self.assertEqual(code_dup, wa_ops.EXIT_OK)
            saved_dup = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_dup["ignored_players"], ["Other.exe", "FLIP.EXE"])

            code_back = windows_adapter.main(
                ["allow", "--player", "Flip.exe", "--config", str(cfg_path)],
                host=host,
            )
            self.assertEqual(code_back, wa_ops.EXIT_OK)
            saved_back = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_back["ignored_players"], ["Other.exe"])
            self.assertEqual(
                saved_back["allowed_players"],
                [{"app_id": "Keep.exe", "name": "Keep"}, 123, "Flip.exe"],
            )

    def test_allow_and_ignore_refuse_symlink_and_reparse_point_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "win.json"
            cfg_path.write_text("{}\n", encoding="utf-8", newline="\n")
            host, _out, err = _make_host(root / "home", root / "adapter")
            reparse_stat = types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o600,
                st_file_attributes=0x0400,
            )
            with mock.patch.object(Path, "lstat", return_value=reparse_stat):
                code_allow = windows_adapter.main(
                    ["allow", "--player", "X.exe", "--config", str(cfg_path)],
                    host=host,
                )
                code_ignore = windows_adapter.main(
                    ["ignore", "--player", "X.exe", "--config", str(cfg_path)],
                    host=host,
                )
            self.assertEqual(code_allow, wa_ops.EXIT_REFUSED)
            self.assertEqual(code_ignore, wa_ops.EXIT_REFUSED)
            self.assertIn("symbolic link or reparse point", err.getvalue())

            # A symlinked parent directory is also refused.
            real_dir = root / "real_dir"
            real_dir.mkdir()
            link_dir = root / "link_dir"
            link_dir.symlink_to(real_dir)
            code_parent = windows_adapter.main(
                [
                    "allow",
                    "--player",
                    "X.exe",
                    "--config",
                    str(link_dir / "win.json"),
                ],
                host=host,
            )
            self.assertEqual(code_parent, wa_ops.EXIT_REFUSED)
            self.assertFalse((real_dir / "win.json").exists())

            # Symlinked intermediate ancestor under home when parent does not exist yet.
            home = root / "home_anc"
            home.mkdir()
            (home / ".config").symlink_to(real_dir)
            host_anc, _out_anc, _err_anc = _make_host(home, root / "adapter")
            code_anc = windows_adapter.main(
                ["allow", "--player", "X.exe"],
                host=host_anc,
            )
            self.assertEqual(code_anc, wa_ops.EXIT_REFUSED)
            self.assertFalse((real_dir / "listensmith").exists())

    def test_allow_and_ignore_reject_blank_player_and_bad_configs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "win.json"
            host, _out, err = _make_host(root / "home", root / "adapter")

            self.assertEqual(
                windows_adapter.main(
                    ["allow", "--player", "   ", "--config", str(cfg_path)], host=host
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertEqual(
                windows_adapter.main(
                    ["ignore", "--player", "", "--config", str(cfg_path)], host=host
                ),
                wa_ops.EXIT_REFUSED,
            )

            cfg_path.write_text("not-json", encoding="utf-8", newline="\n")
            self.assertEqual(
                windows_adapter.main(
                    ["allow", "--player", "A.exe", "--config", str(cfg_path)],
                    host=host,
                ),
                wa_ops.EXIT_FAILED,
            )

            cfg_path.write_text("[1, 2]\n", encoding="utf-8", newline="\n")
            self.assertEqual(
                windows_adapter.main(
                    ["allow", "--player", "A.exe", "--config", str(cfg_path)],
                    host=host,
                ),
                wa_ops.EXIT_FAILED,
            )

            dir_cfg = root / "cfg_dir"
            dir_cfg.mkdir()
            self.assertEqual(
                windows_adapter.main(
                    ["allow", "--player", "A.exe", "--config", str(dir_cfg)],
                    host=host,
                ),
                wa_ops.EXIT_FAILED,
            )
            self.assertIn("ERROR:", err.getvalue())

    def test_tilde_config_path_expands_under_host_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            host, _out, _err = _make_host(home, root / "adapter")
            code = windows_adapter.main(
                ["ignore", "--player", "Noise.exe", "--config", "~/alt/win.json"],
                host=host,
            )
            self.assertEqual(code, wa_ops.EXIT_OK)
            saved = json.loads((home / "alt" / "win.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["ignored_players"], ["Noise.exe"])

    def test_tilde_other_user_is_not_expanded_against_host_profile(self) -> None:
        home = Path("/tmp/isolated-home")
        self.assertEqual(
            wa_ops.resolve_config_path("~otheruser/windows.json", home),
            Path("~otheruser/windows.json"),
        )


class InstallUninstallCliWiringTest(unittest.TestCase):
    """``install`` and ``uninstall`` delegate to ``wa_win_agent``."""

    def test_install_and_uninstall_delegate_to_wa_win_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _out, _err = _make_host(root / "home", root / "adapter")
            with mock.patch(
                "wa_win_agent.install_windows_adapter", return_value=wa_ops.EXIT_OK
            ) as mock_install:
                code = windows_adapter.main(
                    ["install", "--config", str(root / "c.json")], host=host
                )
            self.assertEqual(code, wa_ops.EXIT_OK)
            mock_install.assert_called_once()
            self.assertEqual(
                mock_install.call_args.kwargs["config_arg"], str(root / "c.json")
            )

            with mock.patch(
                "wa_win_agent.uninstall_windows_adapter", return_value=wa_ops.EXIT_OK
            ) as mock_uninstall:
                code_u = windows_adapter.main(["uninstall"], host=host)
            self.assertEqual(code_u, wa_ops.EXIT_OK)
            mock_uninstall.assert_called_once_with(host)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
