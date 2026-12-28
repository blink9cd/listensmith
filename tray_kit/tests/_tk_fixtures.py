"""Shared fakes for tray_kit's grouped suites: scripted Scheduler, clock, and TrayHost.

Every test runs against temporary folders and scripted fakes so nothing touches Task
Scheduler, dotnet, or %LOCALAPPDATA%.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

_HERE = Path(__file__).resolve().parent
_KIT_DIR = _HERE.parent
if str(_KIT_DIR) not in sys.path:
    sys.path.insert(0, str(_KIT_DIR))

import tray_kit  # noqa: E402, F401 - puts src/ and shared libraries on sys.path
import agent_scheduler  # noqa: E402 - on sys.path once tray_kit is imported
import tk_install  # noqa: E402 - on sys.path once tray_kit is imported
import tk_layout  # noqa: E402 - on sys.path once tray_kit is imported


class FakeClock:
    """Deterministic clock and sleep pair; each sleep advances time."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@dataclass
class FakeScheduler:
    """In-memory Scheduler recording every call in a shared event log."""

    label: str = "Task Scheduler task"
    events: list[tuple[str, object]] = field(default_factory=list)
    readings: list[agent_scheduler.JobReading] = field(default_factory=list)
    default_reading: agent_scheduler.JobReading = field(
        default_factory=lambda: agent_scheduler.JobReading(
            agent_scheduler.JobState.ABSENT, None, ""
        )
    )
    installed_specs: list[agent_scheduler.JobSpec] = field(default_factory=list)
    fail_install: Exception | None = None
    fail_uninstall: Exception | None = None
    fail_set_enabled: Exception | None = None
    fail_start: Exception | None = None

    def install(self, spec: agent_scheduler.JobSpec) -> None:
        self.events.append(("install", spec))
        if self.fail_install is not None:
            raise self.fail_install
        self.installed_specs.append(spec)

    def uninstall(self, name: str) -> None:
        self.events.append(("uninstall", name))
        if self.fail_uninstall is not None:
            raise self.fail_uninstall

    def read(self, name: str) -> agent_scheduler.JobReading:
        self.events.append(("read", name))
        if self.readings:
            return self.readings.pop(0)
        return self.default_reading

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.events.append(("set_enabled", (name, enabled)))
        if self.fail_set_enabled is not None:
            raise self.fail_set_enabled

    def start(self, name: str) -> None:
        self.events.append(("start", name))
        if self.fail_start is not None:
            raise self.fail_start


def sample_layout() -> tk_layout.TrayLayout:
    """A valid Windows tray layout matching samples/tray_layout.json."""
    return tk_layout.TrayLayout(
        version="1.2.3",
        display_name="Example Tool",
        job_name="local.example.tray",
        exe_name="TrayKit.Shell.exe",
        data_dir="Example/Tool",
        install_dir="Example/Tool/tray",
        extras=MappingProxyType({}),
    )


def sample_settings() -> dict[str, object]:
    """A valid settings.json mapping loaded from samples/settings.json."""
    raw = (_KIT_DIR / "samples" / "settings.json").read_text(encoding="utf-8")
    loaded: dict[str, object] = json.loads(raw)
    return loaded


def _published_exe_name(argv: Sequence[str], override: str | None) -> str:
    """Resolve the exe name a fake ``dotnet publish`` writes from *argv* or *override*."""
    if override is not None:
        return override
    prefix = "-p:AssemblyName="
    for arg in argv:
        if arg.startswith(prefix):
            return f"{arg.removeprefix(prefix)}.exe"
    return "TrayKit.Shell.exe"


def make_publish_runner(
    events: list[tuple[str, object]],
    *,
    exe_name: str | None = None,
    payload: bytes = b"new-binary",
    returncode: int = 0,
    stderr: str = "",
    write_exe: bool = True,
    raise_error: Exception | None = None,
) -> Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]:
    """Return a fake RunCmd that simulates ``dotnet publish -o <staging>``."""

    def _run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        events.append(("publish", (tuple(argv), timeout)))
        if raise_error is not None:
            raise raise_error
        if returncode == 0 and write_exe and "-o" in argv:
            out_dir = Path(argv[list(argv).index("-o") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / _published_exe_name(argv, exe_name)).write_bytes(payload)
        return subprocess.CompletedProcess(
            list(argv), returncode, stdout="", stderr=stderr
        )

    return _run


def make_host(
    tmp: Path,
    *,
    scheduler: FakeScheduler | None = None,
    events: list[tuple[str, object]] | None = None,
    run: Callable[[Sequence[str], float], subprocess.CompletedProcess[str]]
    | None = None,
    stop_error: Exception | None = None,
    shortcut_error: Exception | None = None,
    on_write_shortcut: Callable[[Path], None] | None = None,
    create_shell_project: bool = True,
) -> tuple[
    tk_install.TrayHost,
    FakeScheduler,
    list[tuple[str, object]],
    io.StringIO,
    io.StringIO,
]:
    """Build a TrayHost wired to fakes under *tmp*, returning host and handles."""
    import tk_shortcut

    log = events if events is not None else []
    sched = scheduler if scheduler is not None else FakeScheduler(events=log)
    if scheduler is not None and events is None:
        log = scheduler.events
    clock = FakeClock()
    out = io.StringIO()
    err = io.StringIO()
    local_app_data = tmp / "LocalAppData"
    local_app_data.mkdir(parents=True, exist_ok=True)
    app_data = tmp / "AppData"
    app_data.mkdir(parents=True, exist_ok=True)
    shell_project = tmp / "Shell" / "TrayKit.Shell.csproj"
    if create_shell_project:
        shell_project.parent.mkdir(parents=True, exist_ok=True)
        shell_project.write_bytes(b"<Project />")

    def _stop(job_name: str) -> None:
        log.append(("stop", job_name))
        if stop_error is not None:
            raise stop_error

    def _write_shortcut(
        *,
        lnk_path: Path,
        target: Path,
        working_dir: Path,
        app_id: str,
        description: str,
        arguments: str,
        icon_path: Path | None = None,
    ) -> None:
        log.append(
            (
                "write_shortcut",
                (
                    lnk_path,
                    target,
                    working_dir,
                    app_id,
                    description,
                    arguments,
                    icon_path,
                ),
            )
        )
        if on_write_shortcut is not None:
            on_write_shortcut(lnk_path)
        if shortcut_error is not None:
            raise shortcut_error
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        lnk_path.write_bytes(b"fake-lnk")

    def _remove_shortcut(lnk_path: Path) -> None:
        log.append(("remove_shortcut", lnk_path))
        tk_shortcut.real_remove_shortcut(lnk_path)

    runner = run if run is not None else make_publish_runner(log)
    host = tk_install.TrayHost(
        local_app_data=local_app_data,
        app_data=app_data,
        shell_project=shell_project,
        scheduler=sched,
        run=runner,
        stop_task=_stop,
        clock=clock,
        sleep=clock.sleep,
        out=out,
        err=err,
        write_shortcut=_write_shortcut,
        remove_shortcut=_remove_shortcut,
    )
    return host, sched, log, out, err
