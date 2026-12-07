"""A throwaway launcher-layout checkout for the Listensmith Launcher suites, and a fake `locate`.

An export ships the store without `utilities/stable_launcher`, so a case that leaned on the
real client would fail there. `plant_tree` builds a temporary checkout holding a stub
`launcher_client` (or, with `client=real_client_source()`, a copy of this tree's own), at
the exact layout `store_launcher` requires, and points the seam's location into it; every
trace is undone when the case ends: the patched names, the `sys.path` entry the seam
inserts, and the imported client. `LocateRun` answers the launcher CLI's `locate` with a
scripted reply and hands every other call to the kit's fake git, so no case ever reaches
the real launcher CLI, launchctl or `~/Library/LaunchAgents`.

Entry point assumptions: imported only, after `_store_fixtures`. Deliberately not named
`test_*`, so discovery skips it.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

import _store_fixtures  # noqa: F401 - the suite's bootstrap
import launchd_agent  # on sys.path once _store_fixtures is imported
import store_launcher  # on sys.path once _store_fixtures is imported

#: The client's module name, as the seam imports it.
CLIENT_MODULE = "launcher_client"
#: The client's folder under a checkout root.
CLIENT_DIR = ("utilities", "stable_launcher", "src")
#: An obvious fake launcher executable, as a healthy `locate` prints it.
FIXTURE_LAUNCHER = (
    "/opt/fixture-launcher/Listensmith Launcher.app/Contents/MacOS/launcher"
)
#: A healthy `locate`'s answer.
HEALTHY = (0, f"{FIXTURE_LAUNCHER}\n", "")
#: An unhealthy `locate`'s answer, for a reason that needs a reinstall.
UNHEALTHY = (1, "", "ERROR: the installed bundle's signature does not verify\n")
#: An unhealthy `locate`'s answer, for an allowlist refusal.
NOT_ALLOWED = (1, "", "ERROR: the script is not in the launcher's allowlist\n")
#: The prefix both of the seam's prefixes are set to: no virtual environment.
FIXTURE_PREFIX = "/fixture/base"
#: Why a case that needs this tree's real client skips: an export holds none.
NO_REAL_CLIENT = "this tree holds no launcher_client (an export ships none)"

#: A stub client with the real one's shapes for the three names the seam uses, so a case
#: proves the store uses only those. Its answers follow the real client's: None when the
#: CLI beside its `src/` is missing or off macOS, a refusal on a nonzero `locate`.
STUB_SOURCE = '''"""A stub launcher_client for the store's tests."""
from pathlib import Path


class LauncherRefused(Exception):
    def __init__(self, why):
        super().__init__(why)
        self.why = why

    def __str__(self):
        return "stub refusal (" + self.why + ")"


def venv_python(executable, prefix, base_prefix):
    return executable if prefix == base_prefix else str(Path(prefix) / "bin" / "python")


def launcher_program(script, script_args, *, run, python, platform, profile):
    assert profile == "listensmith", f"unexpected profile: {profile!r}"
    cli = Path(__file__).resolve().parents[1] / "stable_launcher.py"
    if platform != "darwin" or not cli.is_file():
        return None
    argv = [
        python,
        str(cli),
        "--profile",
        profile,
        "locate",
        "--python",
        python,
        "--script",
        script,
    ]
    code, out, err = run(argv, 10.0)
    if code != 0:
        raise LauncherRefused(err.strip())
    return [out.strip(), "--python", python, "--script", script, "--", *script_args]
'''


def real_client_source() -> str | None:
    """This tree's own launcher_client source, found by the seam; None in an export.

    Asked from the module's real location, since the question is what THIS tree holds.
    """
    real = Path(store_launcher.__file__).resolve()
    with (
        mock.patch.dict(sys.modules),
        mock.patch.object(sys, "path", list(sys.path)),
        mock.patch.object(store_launcher, "_LOCATION", real),
    ):
        sys.modules.pop(CLIENT_MODULE, None)
        client = store_launcher._launcher_client()
        if client is None:
            return None
        return Path(str(client.__file__)).read_text(encoding="utf-8")


def plant_tree(
    test: unittest.TestCase,
    *,
    client: str | None = STUB_SOURCE,
    with_cli: bool = True,
    with_git: bool = True,
    layout: Sequence[str] = store_launcher._LAYOUT,
) -> Path:
    """A temporary checkout the seam looks in, for `test`'s duration; return its root.

    It holds `.git` when `with_git`, the client file holding `client` unless that is
    None, and an empty stand-in for the launcher CLI beside the client's `src/` when
    `with_cli` (nothing runs it). The seam's location is `layout` under the root, the
    platform is macOS and the process is outside a virtual environment, so a case runs the
    same on any host.
    """
    box = tempfile.TemporaryDirectory()
    test.addCleanup(box.cleanup)
    root = Path(box.name).resolve()
    if with_git:
        (root / ".git").mkdir()
    src = root.joinpath(*CLIENT_DIR)
    src.mkdir(parents=True)
    if client is not None:
        (src / f"{CLIENT_MODULE}.py").write_text(client, encoding="utf-8", newline="\n")
    if with_cli:
        (src.parent / "stable_launcher.py").write_text(
            "", encoding="utf-8", newline="\n"
        )
    test.enterContext(mock.patch.dict(sys.modules))
    test.enterContext(mock.patch.object(sys, "path", list(sys.path)))
    sys.modules.pop(CLIENT_MODULE, None)
    location = root.joinpath(*layout)
    test.enterContext(mock.patch.object(store_launcher, "_LOCATION", location))
    test.enterContext(mock.patch.object(store_launcher, "_PLATFORM", "darwin"))
    # Outside a virtual environment, so the injected interpreter is registered unchanged.
    test.enterContext(mock.patch.object(store_launcher, "_PREFIX", FIXTURE_PREFIX))
    test.enterContext(mock.patch.object(store_launcher, "_BASE_PREFIX", FIXTURE_PREFIX))
    return root


@dataclass
class LocateRun:
    """A run seam: `locate` gets `answer`, recorded in `calls`; anything else goes to `inner`."""

    inner: launchd_agent.RunCmd
    answer: tuple[int, str, str] = HEALTHY
    calls: list[list[str]] = field(default_factory=list)

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one call."""
        args = list(argv)
        if "locate" not in args:
            return self.inner(args, timeout)
        self.calls.append(args)
        code, out, err = self.answer
        return subprocess.CompletedProcess(args, code, out, err)
