"""Tests for tk_page_app: standalone desktop PageApp install, uninstall, and status."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_page_app  # noqa: E402 - the subject
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported

_SAMPLE_CFG: dict[str, object] = {
    "title": "Example Page App",
    "start_page": "index.html",
    "width": 960,
    "height": 720,
}


def _make_web_root(root: Path) -> Path:
    """Create and return an empty web root directory under *root*."""
    web_root = root / "web"
    web_root.mkdir(parents=True, exist_ok=True)
    return web_root


def _make_icon_files(root: Path) -> tuple[Path, Path]:
    """Create small and large SVG fixture files under *root*."""
    icons = root / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    small, large = icons / "small.svg", icons / "large.svg"
    small.write_text("<svg/>", encoding="utf-8", newline="\n")
    large.write_text("<svg/>", encoding="utf-8", newline="\n")
    return small, large


def _make_publish_and_ico_runner(
    events: list[tuple[str, object]],
    exe_name: str,
    *,
    ico_rc: int = 0,
    ico_stderr: str = "",
) -> fx.Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    """Return a fake runner supporting both ``dotnet publish`` and ``--make-ico``."""

    def _run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        cmd = tuple(argv)
        if "-o" in cmd:
            out_dir = Path(cmd[cmd.index("-o") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / exe_name).write_bytes(b"new-binary")
            events.append(("publish", (cmd, timeout)))
            return subprocess.CompletedProcess(list(cmd), 0, "", "")
        events.append(("make_ico", (cmd, timeout)))
        if ico_rc == 0:
            Path(cmd[-1]).write_bytes(b"fake-ico")
        return subprocess.CompletedProcess(list(cmd), ico_rc, "", ico_stderr)

    return _run


class PageAppArgumentsTest(unittest.TestCase):
    """page_app_arguments builds the Windows Start-menu .lnk argument string."""

    def test_without_icon(self) -> None:
        args = tk_page_app.page_app_arguments(
            Path(r"C:\Data\App\page-app.json"), Path(r"C:\Web\Root")
        )
        self.assertEqual(args, r"--page-app C:\Data\App\page-app.json C:\Web\Root")

    def test_with_spaces_and_icon(self) -> None:
        args = tk_page_app.page_app_arguments(
            Path(r"C:\App Data\page-app.json"),
            Path(r"C:\My Web\Root"),
            icon_small=Path(r"C:\My Icons\small.svg"),
        )
        self.assertEqual(
            args,
            r'--page-app "C:\App Data\page-app.json" "C:\My Web\Root"'
            r' --icon "C:\My Icons\small.svg"',
        )


class InstallPageAppTest(unittest.TestCase):
    """install_page_app publishes, swaps, writes page-app.json and Start-menu .lnk."""

    def test_install_without_icons_skips_scheduler_and_make_ico(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()
            host, sched, events, out, err = fx.make_host(root)
            paths = layout.paths(host.local_app_data)

            code = tk_page_app.install_page_app(
                host, layout, _SAMPLE_CFG, web_root=web_root
            )

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                out.getvalue().strip(), f"{layout.display_name}: installed"
            )
            self.assertEqual(sched.installed_specs, [])
            self.assertEqual([k for k, _ in events], ["publish", "write_shortcut"])
            self.assertEqual(paths.executable.read_bytes(), b"new-binary")
            page_app_file = paths.data_dir / tk_page_app.PAGE_APP_FILE
            self.assertEqual(
                json.loads(page_app_file.read_text(encoding="utf-8")), _SAMPLE_CFG
            )
            lnk_event = events[1][1]
            assert isinstance(lnk_event, tuple)
            expected_lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            self.assertEqual(
                lnk_event,
                (
                    expected_lnk,
                    paths.executable,
                    paths.data_dir,
                    layout.job_name,
                    layout.display_name,
                    tk_page_app.page_app_arguments(page_app_file, web_root),
                    None,
                ),
            )

    def test_install_with_icons_runs_make_ico_and_sets_shortcut_icon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            small, large = _make_icon_files(root)
            layout = fx.sample_layout()
            events: list[tuple[str, object]] = []
            runner = _make_publish_and_ico_runner(events, layout.exe_name)
            host, _, _, out, err = fx.make_host(root, events=events, run=runner)
            paths = layout.paths(host.local_app_data)

            code = tk_page_app.install_page_app(
                host,
                layout,
                _SAMPLE_CFG,
                web_root=web_root,
                icon_small=small,
                icon_large=large,
            )

            self.assertEqual(code, 0, err.getvalue())
            self.assertIn("installed", out.getvalue())
            self.assertEqual(
                [k for k, _ in events], ["publish", "make_ico", "write_shortcut"]
            )
            ico_path = paths.install_dir / tk_install.ICO_NAME
            self.assertEqual(ico_path.read_bytes(), b"fake-ico")
            lnk_event = events[2][1]
            assert isinstance(lnk_event, tuple)
            page_app_file = paths.data_dir / tk_page_app.PAGE_APP_FILE
            self.assertEqual(
                lnk_event[5],
                tk_page_app.page_app_arguments(
                    page_app_file, web_root, icon_small=small
                ),
            )
            self.assertEqual(lnk_event[6], ico_path)

    def test_install_preflight_refusals_write_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            small, large = _make_icon_files(root)
            layout = fx.sample_layout()
            missing = root / "no.svg"
            cases: list[
                tuple[str, dict[str, object], Path, Path | None, Path | None]
            ] = [
                ("missing_web_root", _SAMPLE_CFG, root / "nope", None, None),
                ("only_small_icon", _SAMPLE_CFG, web_root, small, None),
                ("only_large_icon", _SAMPLE_CFG, web_root, None, large),
                ("missing_small", _SAMPLE_CFG, web_root, missing, large),
                ("missing_large", _SAMPLE_CFG, web_root, small, missing),
                ("nan_settings", {"bad": float("nan")}, web_root, None, None),
            ]
            for name, settings, wr, s_ico, l_ico in cases:
                with self.subTest(case=name):
                    host, _, events, _, err = fx.make_host(root / name)
                    code = tk_page_app.install_page_app(
                        host,
                        layout,
                        settings,
                        web_root=wr,
                        icon_small=s_ico,
                        icon_large=l_ico,
                    )
                    self.assertEqual(code, 2)
                    self.assertIn("ERROR:", err.getvalue())
                    self.assertEqual(events, [])

    def test_install_refuses_bad_dotnet_missing_project_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()

            host, _, events, _, err = fx.make_host(
                root / "no_proj", create_shell_project=False
            )
            self.assertEqual(
                tk_page_app.install_page_app(
                    host, layout, _SAMPLE_CFG, web_root=web_root
                ),
                2,
            )
            self.assertIn("shell project", err.getvalue())
            self.assertEqual(events, [])

            host_bad, _, _, _, err_bad = fx.make_host(root / "bad_dotnet")
            bad_host = tk_install.TrayHost(
                **{**host_bad.__dict__, "dotnet_exe": "dotnet.exe"}
            )
            self.assertEqual(
                tk_page_app.install_page_app(
                    bad_host, layout, _SAMPLE_CFG, web_root=web_root
                ),
                2,
            )
            self.assertIn("dotnet_exe", err_bad.getvalue())

            host_lnk, _, events_lnk, _, err_lnk = fx.make_host(root / "symlink")
            with mock.patch.object(tk_page_app, "has_link_under", return_value=True):
                code = tk_page_app.install_page_app(
                    host_lnk, layout, _SAMPLE_CFG, web_root=web_root
                )
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err_lnk.getvalue())
            self.assertEqual(events_lnk, [])

    def test_install_handles_staging_mkdir_publish_and_make_ico_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            small, large = _make_icon_files(root)
            layout = fx.sample_layout()

            host, _, _, _, err = fx.make_host(root / "mkdir_fail")
            with mock.patch.object(Path, "mkdir", side_effect=OSError("disk full")):
                code = tk_page_app.install_page_app(
                    host, layout, _SAMPLE_CFG, web_root=web_root
                )
            self.assertEqual(code, 2)
            self.assertIn("staging", err.getvalue())

            events: list[tuple[str, object]] = []
            runner = fx.make_publish_runner(events, returncode=1, stderr="build boom")
            host_p, _, _, _, err_p = fx.make_host(
                root / "pub_fail", events=events, run=runner
            )
            code = tk_page_app.install_page_app(
                host_p, layout, _SAMPLE_CFG, web_root=web_root
            )
            self.assertEqual(code, 2)
            self.assertIn("build boom", err_p.getvalue())

            ico_events: list[tuple[str, object]] = []
            ico_runner = _make_publish_and_ico_runner(
                ico_events, layout.exe_name, ico_rc=1, ico_stderr="bad svg"
            )
            host_i, _, _, _, err_i = fx.make_host(
                root / "ico_fail", events=ico_events, run=ico_runner
            )
            code = tk_page_app.install_page_app(
                host_i,
                layout,
                _SAMPLE_CFG,
                web_root=web_root,
                icon_small=small,
                icon_large=large,
            )
            self.assertEqual(code, 2)
            self.assertIn("bad svg", err_i.getvalue())

    def test_install_swap_and_cutover_failures_restore_previous_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()

            host_s, _, _, _, err_s = fx.make_host(root / "swap_fail")
            with mock.patch.object(
                tk_page_app, "swap_in", side_effect=OSError("locked")
            ):
                code = tk_page_app.install_page_app(
                    host_s, layout, _SAMPLE_CFG, web_root=web_root
                )
            self.assertEqual(code, 2)
            self.assertIn("could not swap", err_s.getvalue())

            host_w, _, _, _, err_w = fx.make_host(root / "write_fail")
            paths_w = layout.paths(host_w.local_app_data)
            paths_w.install_dir.mkdir(parents=True, exist_ok=True)
            paths_w.executable.write_bytes(b"old-binary")
            with mock.patch.object(
                tk_page_app.atomic_write,
                "replace_text",
                side_effect=OSError("no space"),
            ):
                code = tk_page_app.install_page_app(
                    host_w, layout, _SAMPLE_CFG, web_root=web_root
                )
            self.assertEqual(code, 2)
            self.assertIn("page-app.json", err_w.getvalue())
            self.assertEqual(paths_w.executable.read_bytes(), b"old-binary")

            host_k, _, _, _, err_k = fx.make_host(
                root / "lnk_fail",
                shortcut_error=tk_shortcut.ShortcutError("ps failed"),
            )
            code = tk_page_app.install_page_app(
                host_k, layout, _SAMPLE_CFG, web_root=web_root
            )
            self.assertEqual(code, 2)
            self.assertIn("Start-menu shortcut", err_k.getvalue())


class UninstallPageAppTest(unittest.TestCase):
    """uninstall_page_app removes shortcut, install_dir, and page-app.json."""

    def test_uninstall_removes_installed_artifacts_and_keeps_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()
            host, _, _, out, err = fx.make_host(root)
            paths = layout.paths(host.local_app_data)

            self.assertEqual(
                tk_page_app.install_page_app(
                    host, layout, _SAMPLE_CFG, web_root=web_root
                ),
                0,
                err.getvalue(),
            )
            user_note = paths.data_dir / "user-state.json"
            user_note.write_text("{}", encoding="utf-8", newline="\n")

            out.truncate(0)
            out.seek(0)
            code = tk_page_app.uninstall_page_app(host, layout)

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                out.getvalue().strip(), f"{layout.display_name}: uninstalled"
            )
            self.assertFalse(paths.install_dir.exists())
            self.assertFalse((paths.data_dir / tk_page_app.PAGE_APP_FILE).exists())
            self.assertFalse(
                tk_shortcut.shortcut_path(host.app_data, layout.display_name).exists()
            )
            self.assertTrue(user_note.is_file())

    def test_uninstall_is_idempotent_when_nothing_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, out, err = fx.make_host(Path(tmp))

            code = tk_page_app.uninstall_page_app(host, layout)

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                out.getvalue().strip(), f"{layout.display_name}: uninstalled"
            )

    def test_uninstall_refuses_symlinks_and_handles_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(root / "lnk")
            with mock.patch.object(tk_page_app, "has_link_under", return_value=True):
                code = tk_page_app.uninstall_page_app(host, layout)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err.getvalue())

            host_e, _, _, _, err_e = fx.make_host(root / "err")
            paths_e = layout.paths(host_e.local_app_data)
            paths_e.install_dir.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(
                tk_page_app, "rmtree_no_junctions", side_effect=OSError("busy")
            ):
                code = tk_page_app.uninstall_page_app(host_e, layout)
            self.assertEqual(code, 2)
            self.assertIn("busy", err_e.getvalue())

    def test_cutover_failure_restores_previous_page_app_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(root)
            paths = layout.paths(host.local_app_data)
            paths.data_dir.mkdir(parents=True, exist_ok=True)
            page_app_file = paths.data_dir / tk_page_app.PAGE_APP_FILE
            page_app_file.write_text('{"old": true}\n', encoding="utf-8", newline="\n")
            from dataclasses import replace as dc_replace

            def _boom(**_kwargs: object) -> None:
                raise OSError("shortcut boom")

            bad_host = dc_replace(host, write_shortcut=_boom)
            code = tk_page_app.install_page_app(
                bad_host, layout, _SAMPLE_CFG, web_root=web_root
            )
            self.assertEqual(code, 2)
            self.assertIn("shortcut boom", err.getvalue())
            self.assertEqual(
                page_app_file.read_text(encoding="utf-8"), '{"old": true}\n'
            )


class CheckPageAppTest(unittest.TestCase):
    """check_page_app reports app, page-app.json, and shortcut health."""

    def test_check_healthy_when_all_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_root = _make_web_root(root)
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(root)

            self.assertEqual(
                tk_page_app.install_page_app(
                    host, layout, _SAMPLE_CFG, web_root=web_root
                ),
                0,
                err.getvalue(),
            )
            report = tk_page_app.check_page_app(host, layout)

            self.assertEqual(report.exit_code, 0)
            self.assertEqual(
                report.rows,
                (
                    ("app", "present"),
                    ("page-app.json", "present"),
                    ("shortcut", "present"),
                ),
            )
            self.assertEqual(report.reasons, ())

    def test_check_missing_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, _ = fx.make_host(Path(tmp))

            report = tk_page_app.check_page_app(host, layout)

            self.assertEqual(report.exit_code, 1)
            self.assertEqual(
                report.rows,
                (
                    ("app", "missing"),
                    ("page-app.json", "missing"),
                    ("shortcut", "missing"),
                ),
            )
            self.assertEqual(len(report.reasons), 3)

    def test_check_invalid_symlink_non_regular_and_unreadable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, _, _, _ = fx.make_host(root)
            paths = layout.paths(host.local_app_data)

            paths.executable.mkdir(parents=True, exist_ok=True)
            report_dir = tk_page_app.check_page_app(host, layout)
            self.assertEqual(report_dir.exit_code, 1)
            self.assertEqual(report_dir.rows[0], ("app", "invalid"))

            with mock.patch.object(tk_page_app, "has_link_under", return_value=True):
                report_lnk = tk_page_app.check_page_app(host, layout)
            self.assertEqual(report_lnk.exit_code, 1)
            self.assertEqual(report_lnk.rows[0], ("app", "invalid"))

            with mock.patch.object(
                tk_page_app, "has_link_under", side_effect=PermissionError("denied")
            ):
                report_err = tk_page_app.check_page_app(host, layout)
            self.assertEqual(report_err.exit_code, 2)
            self.assertEqual(report_err.rows[0], ("app", "unreadable"))


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
