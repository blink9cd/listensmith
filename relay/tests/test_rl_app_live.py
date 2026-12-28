"""The live smoke test of Listensmith Relay.app's build, at the real tool boundary.

It copies this interpreter's real launcher into a temporary folder, relinks it with the
real `otool` and `install_name_tool`, signs it ad hoc (identity `-`) with the real
`codesign`, and runs the real confirm import, then runs the copy once more to see it
reports itself as `sys.executable`. No signing setting is read, nothing is installed,
and launchd, the LaunchAgents folder and the real home are never touched: the host's
launchctl and git runner fail the test if called, and its home is a temporary folder.

It skips, saying why, off macOS, under an interpreter that is not a framework build or
has no launcher, and when one of the three tools is absent.

Entry point assumptions: imported only, after `_rl_fixtures`.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import _rl_fixtures
import app_host
import launchd_agent
import rl_app
import rl_host

#: The ad hoc identity: codesign signs without a certificate, so no setting is read.
AD_HOC: Final = "-"
#: The tools the build runs.
TOOLS: Final = ("codesign", "install_name_tool", "otool")
#: The bound on the second run of the copy.
RUN_TIMEOUT_S: Final = 60.0
#: This process's interpreter, read once.
INTERPRETER: Final = rl_host.current_interpreter()


def skip_reason() -> str | None:
    """Why this machine cannot run the live build, or None when it can."""
    if sys.platform != "darwin":
        return "the relay app is built on macOS only"
    if not INTERPRETER.framework:
        return "this interpreter is not a framework build"
    if not rl_app.launcher(INTERPRETER).is_file():
        return "this interpreter's framework has no Python.app launcher"
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    if missing:
        return f"no {', '.join(missing)} on PATH"
    return None


def refuse(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A runner the live build must never call: launchctl, git and scutil stay unasked."""
    raise AssertionError(f"the live build called {argv[0]}")


def live_host(test: unittest.TestCase) -> rl_host.Host:
    """A host with the real tools and interpreter, a temporary home and no launchd."""
    home = _rl_fixtures.temp_home(test) / "home"
    home.mkdir()
    if sys.platform == "win32":
        uid = 0
    else:
        uid = os.getuid()
    return rl_host.Host(
        home=home,
        uid=uid,
        pid=os.getpid(),
        script=Path(rl_app.__file__).resolve(),
        clock=_rl_fixtures.FakeClock(),
        launchctl=launchd_agent.Launchctl(
            run=refuse, uid=uid, clock=lambda: 0.0, sleep=lambda _: None
        ),
        run=refuse,
        run_tool=rl_host.run_tool,
        interpreter=INTERPRETER,
        out=io.StringIO(),
        err=io.StringIO(),
        # The live build installs no agent, so this is never read; it names a file
        # beside the temporary home rather than the real /etc/fstab all the same.
        fstab=home.parent / "fstab",
    )


@unittest.skipIf(skip_reason() is not None, skip_reason() or "")
class LiveBuildTest(unittest.TestCase):
    def test_an_ad_hoc_copy_is_relinked_signed_and_runs_as_itself(self) -> None:
        host = live_host(self)
        out_dir = host.home.parent / "out"
        out_dir.mkdir()
        bundle = rl_app.stage_app(host, out_dir, AD_HOC)
        self.addCleanup(
            rl_host.run_tool,
            [app_host.SYSTEM_TOOLS["lsregister"], "-u", str(bundle)],
            cwd=out_dir.parent,
            timeout=RUN_TIMEOUT_S,
        )
        executable = bundle / "Contents" / "MacOS" / rl_app.APP.executable
        environment = rl_app.confirm_environment(INTERPRETER)
        ran = rl_host.run_tool(
            [str(executable), "-c", "import sys; print(sys.executable)"],
            cwd=out_dir,
            timeout=RUN_TIMEOUT_S,
            env=environment,
        )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(Path(ran.stdout.strip()), executable)
        listing = rl_host.run_tool(
            ["otool", "-L", str(executable)], cwd=out_dir, timeout=RUN_TIMEOUT_S
        )
        self.assertIn(str(INTERPRETER.base_prefix / "Python"), listing.stdout)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
