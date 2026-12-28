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
signed_app's fixtures through the folder the kit found signed_app in.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))

import monitor  # noqa: E402, F401 - puts src/ and the shared libraries on sys.path
import signed_app  # noqa: E402 - on sys.path once monitor is imported

# signed_app's fixtures, in the tests/ folder beside the signed_app the kit found.
sys.path.insert(0, str(Path(signed_app.__file__).resolve().parent / "tests"))

from _app_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    BUILT_BYTES,
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_TEAM,
    PID,
    UID,
    FakeClock,
    FakeLaunchd,
    FakeTools,
    HostKit,
    IconTools,
    done,
    make_host_kit,
)
import mk_layout  # noqa: E402 - on sys.path once monitor is imported
import mon_layout  # noqa: E402 - on sys.path once monitor is imported
import atomic_write  # noqa: E402 - on sys.path once monitor is imported

__all__ = [
    "BUILT_BYTES",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_TEAM",
    "PID",
    "UID",
    "FakeClock",
    "FakeLaunchd",
    "FakeTools",
    "IconTools",
    "Kit",
    "done",
    "make_kit",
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
#: The app exited with a failure, waiting out launchd's throttle before a restart.
PRINT_FAILED = "\tstate = not running\n\tlast exit code = 1\n"
#: The launchctl verbs the Monitor's double answers for the agent's switch.
SWITCH_VERBS = ("print-disabled", "enable", "disable")


@dataclass
class Kit(HostKit):
    """A fake host and the fakes behind it, with the Monitor's layout and paths."""

    layout: mk_layout.Layout
    paths: mk_layout.Paths
    python: Path
    listensmith: Path
    scrobbler: Path
    #: What `launchctl print` writes for the agent while it is loaded.
    print_text: str = PRINT_RUNNING
    #: The labels launchd's override record holds disabled.
    disabled: set[str] = field(default_factory=set)
    #: The switch verbs (`SWITCH_VERBS`) that fail when run.
    failing: set[str] = field(default_factory=set)
    #: Each switch call's argv, in order.
    switch_calls: list[list[str]] = field(default_factory=list)
    #: Each `launchctl kickstart` argv, in order.
    kickstarts: list[list[str]] = field(default_factory=list)
    #: The icon tools' fake, which sits in front of the kit's other tools.
    icon_tools: IconTools = field(init=False)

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
    # inkscape, sips and iconutil are answered here, so no test renders anything real.
    kit.icon_tools = IconTools(kit.host.run)
    kit.host = dataclasses.replace(
        kit.host, run=kit.icon_tools.run, uid=base.home.lstat().st_uid
    )
    return kit


def _answer_switch(kit: Kit, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Answer one switch verb as launchd would, from and into `kit.disabled`."""
    kit.switch_calls.append(args)
    verb = args[1]
    if verb in kit.failing:
        return done(args, 1, err="invented failure\n")
    if verb == "print-disabled":
        lines = "".join(f'\t"{label}" => disabled\n' for label in sorted(kit.disabled))
        return done(args, 0, out=f"disabled services = {{\n{lines}}}\n")
    label = args[2].rsplit("/", 1)[1]
    if verb == "disable":
        kit.disabled.add(label)
    else:
        kit.disabled.discard(label)
    return done(args, 0)


def _answer_print_with_text(kit: Kit) -> None:
    """Make the kit's launchctl print `kit.print_text`, and answer the switch verbs.

    signed_app's fake launchd answers a loaded print with no text; the Monitor reads the
    print's fields, so its kit puts the text it is set to in that answer, and answers
    `print-disabled`, `enable`, `disable`, and `kickstart` for the switch checks.
    """
    answer = kit.launchd.run

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        args = list(argv)
        if args[1] in SWITCH_VERBS:
            return _answer_switch(kit, args)
        if args[1] == "kickstart":
            kit.kickstarts.append(args)
            kit.print_text = PRINT_RUNNING
            return done(args, 0)
        done_ = answer(argv, timeout)
        if args[1] == "print" and done_.returncode == 0:
            return done(argv, 0, out=kit.print_text)
        return done_

    launchctl = dataclasses.replace(kit.host.launchctl, run=run)
    kit.host = dataclasses.replace(kit.host, launchctl=launchctl)
