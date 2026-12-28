"""Tests for staged --make-ico generation and Start-menu icon_path during install."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported
from agent_scheduler import JobReading, JobState  # noqa: E402 - follows bootstrap


class InstallIconsTest(unittest.TestCase):
    """install_tray builds staged app.ico when icon paths are set and skips otherwise."""

    def test_install_with_icon_paths_runs_make_ico_and_sets_shortcut_icon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            settings = fx.sample_settings()
            small_svg = r"C:\Example\icons\tray.svg"
            large_svg = r"C:\Example\icons\app.svg"
            settings["icon_small"] = small_svg
            settings["icon_large"] = large_svg
            events: list[tuple[str, object]] = []
            sched = fx.FakeScheduler(
                events=events,
                readings=[
                    JobReading(JobState.ABSENT, None, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ],
            )
            run_calls: list[tuple[tuple[str, ...], float]] = []

            def _runner(
                argv: Sequence[str], timeout: float
            ) -> subprocess.CompletedProcess[str]:
                cmd = tuple(argv)
                run_calls.append((cmd, timeout))
                if "-o" in cmd:
                    out_dir = Path(cmd[cmd.index("-o") + 1])
                    out_dir.mkdir(parents=True, exist_ok=True)
                    (out_dir / layout.exe_name).write_bytes(b"new-binary")
                    events.append(("publish", (cmd, timeout)))
                elif "--make-ico" in cmd:
                    Path(cmd[-1]).write_bytes(b"fake-ico")
                    events.append(("make_ico", (cmd, timeout)))
                return subprocess.CompletedProcess(list(cmd), 0, stdout="", stderr="")

            host, _, _, _, err = fx.make_host(
                root, scheduler=sched, events=events, run=_runner
            )
            paths = layout.paths(host.local_app_data)

            code = tk_install.install_tray(host, layout, settings)

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(len(run_calls), 2)
            ico_cmd, ico_timeout = run_calls[1]
            self.assertEqual(ico_timeout, tk_install.ICON_TIMEOUT_S)
            self.assertEqual(ico_cmd[1], "--make-ico")
            self.assertEqual(ico_cmd[2], small_svg)
            self.assertEqual(ico_cmd[3], large_svg)
            self.assertTrue(ico_cmd[4].endswith(tk_install.ICO_NAME))
            self.assertEqual(
                (paths.install_dir / tk_install.ICO_NAME).read_bytes(), b"fake-ico"
            )
            shortcut_events = [e for e in events if e[0] == "write_shortcut"]
            self.assertEqual(len(shortcut_events), 1)
            self.assertEqual(
                shortcut_events[0][1][-1],  # type: ignore[index]
                paths.install_dir / tk_install.ICO_NAME,
            )

    def test_make_ico_failure_timeout_and_oserror_preserve_old_install(self) -> None:
        cases: list[tuple[str, int, str, Exception | None, str]] = [
            ("nonzero", 1, "bad svg", None, "bad svg"),
            ("timeout", 0, "", subprocess.TimeoutExpired(["shell"], 30.0), "timed out"),
            ("oserror", 0, "", OSError("cannot launch"), "could not run"),
        ]
        for name, rc, stderr, exc, expected in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                layout = fx.sample_layout()
                settings = fx.sample_settings()
                settings["icon_small"] = r"C:\Example\icons\tray.svg"
                settings["icon_large"] = r"C:\Example\icons\app.svg"
                events: list[tuple[str, object]] = []
                sched = fx.FakeScheduler(events=events)

                def _runner(
                    argv: Sequence[str],
                    timeout: float,
                    *,
                    _rc: int = rc,
                    _stderr: str = stderr,
                    _exc: Exception | None = exc,
                ) -> subprocess.CompletedProcess[str]:
                    cmd = tuple(argv)
                    if "-o" in cmd:
                        out_dir = Path(cmd[cmd.index("-o") + 1])
                        out_dir.mkdir(parents=True, exist_ok=True)
                        (out_dir / layout.exe_name).write_bytes(b"new-binary")
                        events.append(("publish", (cmd, timeout)))
                        return subprocess.CompletedProcess(list(cmd), 0, "", "")
                    events.append(("make_ico", (cmd, timeout)))
                    if _exc is not None:
                        raise _exc
                    return subprocess.CompletedProcess(list(cmd), _rc, "", _stderr)

                host, _, _, _, err = fx.make_host(
                    root, scheduler=sched, events=events, run=_runner
                )
                paths = layout.paths(host.local_app_data)
                paths.install_dir.mkdir(parents=True, exist_ok=True)
                paths.executable.write_bytes(b"old-binary")
                paths.data_dir.mkdir(parents=True, exist_ok=True)
                paths.settings_file.write_bytes(b"old-settings")

                code = tk_install.install_tray(host, layout, settings)

                self.assertEqual(code, 2)
                self.assertIn("ERROR:", err.getvalue())
                self.assertIn(expected, err.getvalue())
                self.assertEqual(paths.executable.read_bytes(), b"old-binary")
                self.assertEqual(paths.settings_file.read_text("utf-8"), "old-settings")
                self.assertEqual([k for k, _ in events], ["publish", "make_ico"])
                staging_left = [
                    p
                    for p in paths.install_dir.parent.iterdir()
                    if ".staging-" in p.name
                ]
                self.assertEqual(staging_left, [])

    def test_install_without_icon_paths_skips_make_ico_and_passes_none_icon(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                readings=[
                    JobReading(JobState.ABSENT, None, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ]
            )
            host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                [kind for kind, _ in events],
                ["publish", "read", "write_shortcut", "install", "start", "read"],
            )
            shortcut_events = [e for e in events if e[0] == "write_shortcut"]
            self.assertIsNone(shortcut_events[0][1][-1])  # type: ignore[index]


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
