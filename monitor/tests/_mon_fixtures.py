"""The Monitor's kit for the build, agent, and status suites, on signed_app's fake seams.

`make_kit` builds signed_app's fake host (`_app_fixtures.make_host_kit`: a temporary
home, a `FakeClock`, a scripted `FakeLaunchd`, and `FakeTools`, so no test reaches the
real HOME, `~/Library`, launchd, a real repository, swift, or codesign) for the Monitor's
entry script inside an invented checkout, and adds what only the Monitor has: its
layout, its paths, the two scripts, the interpreter its settings name, and helpers
that write its signing setting, its settings, and an installed app.

The fakes and constants the suites use are re-exported from `_app_fixtures`, so a suite
reads them all from this module.

Entry point assumptions: imported only, by the suites in this folder; importing it puts
the Monitor's modules and its shared libraries on `sys.path` through `monitor.py`, and
signed_app's fixtures through the folder `mon_libs` finds signed_app in.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))

import monitor  # noqa: E402, F401 - puts src/ and the shared libraries on sys.path
import mon_libs  # noqa: E402 - on sys.path once monitor is imported

# signed_app's fixtures, in the tests/ folder of the signed_app mon_libs found.
sys.path.insert(0, str(mon_libs.signed_app_folder(Path(mon_libs.__file__)) / "tests"))

from _app_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    ABSENT_RC,
    BUILT_BYTES,
    DEAD_PID,
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_TEAM,
    PID,
    UID,
    FakeClock,
    FakeLaunchd,
    FakeTools,
    HostKit,
    done,
    make_host_kit,
)
import mon_host  # noqa: E402 - on sys.path once monitor is imported
import mon_layout  # noqa: E402 - on sys.path once monitor is imported
import atomic_write  # noqa: E402 - on sys.path once monitor is imported

__all__ = [
    "ABSENT_RC",
    "BUILT_BYTES",
    "DEAD_PID",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_TEAM",
    "PID",
    "UID",
    "FakeClock",
    "FakeLaunchd",
    "FakeTools",
    "Kit",
    "done",
    "make_kit",
    "mon_host",
]

#: The entry script's place in the invented checkout, as it sits in this tree.
SCRIPT = "listensmith/monitor/monitor.py"
#: The dispatcher's place in the invented checkout.
LISTENSMITH = "listensmith/listensmith.py"
#: A scrobbler planted above the tool, where install must never look for one unnamed.
SCROBBLER = "apple_music_toolbox/scrobbler/scrobbler.py"
#: An invented interpreter's place under the kit's root; nothing ever runs it.
PYTHON = "venv/bin/python3"
#: A loaded agent's `launchctl print` text, modeled on its real top-level fields (one tab
#: deep; a nested block's are two): the app running, first start.
PRINT_RUNNING = (
    "gui/4242/local.listensmith.monitor = {\n\tstate = running\n\tpid = 4243\n"
    "\tlast exit code = (never exited)\n}\n"
)
#: The app quit from its menu: not running, last exit 0.
PRINT_QUIT = "\tstate = not running\n\tlast exit code = 0\n"
#: The app exited with a failure, waiting out launchd's throttle before a restart.
PRINT_FAILED = "\tstate = not running\n\tlast exit code = 1\n"
#: The app crashed: ended by a signal, which launchd reports in place of an exit code.
PRINT_CRASHED = "\tstate = not running\n\tlast terminating signal = Trace/BPT trap: 5\n"
#: Loaded, not yet started: no exit to report.
PRINT_NOT_STARTED = "\tstate = not running\n\tlast exit code = (never exited)\n"


@dataclass
class Kit(HostKit):
    """A fake host and the fakes behind it, with the Monitor's layout and paths."""

    layout: mon_layout.Layout
    paths: mon_layout.MonPaths
    python: Path
    listensmith: Path
    scrobbler: Path
    #: What `launchctl print` writes for the agent while it is loaded.
    print_text: str = PRINT_RUNNING

    def write_identity(self, identity: str = FAKE_IDENTITY) -> None:
        """Write the signing setting under the fake home."""
        self.paths.signing_config.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            self.paths.signing_config, f'identity = "{identity}"\n'
        )

    def settings_document(self, **changed: object) -> dict[str, object]:
        """The settings install writes for this kit, with `changed` keys replaced."""
        return {
            "format": 1,
            "python": str(self.python),
            "listensmith": str(self.listensmith),
            "scrobbler": str(self.scrobbler),
            "relay_url": "http://127.0.0.1:47832/",
            **changed,
        }

    def write_settings(self, **changed: object) -> None:
        """Write the settings file as install would, with `changed` keys replaced."""
        self.write_settings_bytes(
            json.dumps(self.settings_document(**changed)).encode()
        )

    def write_settings_bytes(self, data: bytes) -> None:
        """Write `data` as the settings file."""
        self.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings_file.write_bytes(data)

    def install_app(self) -> None:
        """Put an installed app, its settings, and the agent's plist in place, loaded."""
        executable = (
            self.paths.app_bundle / "Contents" / "MacOS" / "listensmith-monitor"
        )
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_bytes(BUILT_BYTES)
        self.write_settings()
        self.paths.launch_agent_plist.parent.mkdir(parents=True, exist_ok=True)
        self.paths.launch_agent_plist.write_bytes(b"invented plist")
        self.launchd.loaded.add(self.layout.launchd_label)


def _touch(path: Path) -> Path:
    """Make an empty file at `path`, and its folders; return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_text(path, "")
    return path


def make_kit(test: unittest.TestCase) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes.

    The invented checkout holds the dispatcher, and a scrobbler planted above the tool
    that install must never take unnamed; an invented interpreter file sits beside it.
    The checkout is a repository's main checkout by default: one fake repository whose
    git folder and common folder agree.
    """
    layout = mon_layout.load_layout()
    base = make_host_kit(test, script=SCRIPT, product=layout.executable)
    shared = {
        field.name: getattr(base, field.name) for field in dataclasses.fields(base)
    }
    kit = Kit(
        **shared,
        layout=layout,
        paths=layout.paths(base.home),
        python=_touch(base.checkout.parent / PYTHON),
        listensmith=_touch(base.checkout / LISTENSMITH),
        scrobbler=_touch(base.checkout / SCROBBLER),
    )
    _answer_print_with_text(kit)
    return kit


def _answer_print_with_text(kit: Kit) -> None:
    """Make the kit's launchctl print `kit.print_text` for a loaded agent.

    signed_app's fake launchd answers a loaded print with no text; the Monitor reads the
    print's fields, so its kit puts the text it is set to in that answer.
    """
    answer = kit.launchd.run

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        done_ = answer(argv, timeout)
        if list(argv)[1] == "print" and done_.returncode == 0:
            return done(argv, 0, out=kit.print_text)
        return done_

    launchctl = dataclasses.replace(kit.host.launchctl, run=run)
    kit.host = dataclasses.replace(kit.host, launchctl=launchctl)
