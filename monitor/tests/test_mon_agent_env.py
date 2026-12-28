"""mon_agent: the agent's environment beyond PATH, from the host's injected fstab.

Every tool and launchd are fakes from `_mon_fixtures`, the home is a temporary folder,
and the fstab is a file beside it, so nothing here reads the real `/etc/fstab`.
"""

from __future__ import annotations

import dataclasses
import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import monitor  # noqa: E402 - on sys.path once _mon_fixtures is imported
import store_agent_env  # noqa: E402 - on sys.path once _mon_fixtures is imported


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class ScratchRoutingTest(unittest.TestCase):
    """The agent carries no TMPDIR, whatever the injected fstab names."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

    def environment(self, mount_point: Path) -> object:
        """The installed plist's EnvironmentVariables, for an fstab at `mount_point`."""
        # Beside the fake home, never the real /etc/fstab.
        fstab = self.kit.home.parent / "fstab"
        line = f"UUID=0000-1111 {mount_point} apfs rw,nobrowse\n"
        fstab.write_text(line, encoding="utf-8", newline="\n")
        host = dataclasses.replace(self.kit.host, fstab=fstab)
        mon_agent.install(host, self.kit.layout, python=str(self.kit.python))
        plist = plistlib.loads(self.kit.paths.launch_agent_plist.read_bytes())
        return plist["EnvironmentVariables"]

    def test_the_agent_names_no_tmpdir_when_the_fstab_does_not(self) -> None:
        other = self.kit.home / "workspace_files" / "worktrees"
        self.assertEqual(self.environment(other), {"PATH": mk_agent.PATH_VALUE})


@unittest.skipIf(sys.platform == "win32", "signed_app real_host needs macOS")
class RealHostTest(unittest.TestCase):
    """The real host hands the store's seam the fstab a live install routes from."""

    def test_the_real_host_hands_the_seam_the_live_fstab(self) -> None:
        # Construction only, with launchctl's handle faked: nothing is installed or read.
        with mock.patch.object(launchd_agent, "real_launchctl"):
            host = monitor.real_host()
        self.assertEqual(host.fstab, store_agent_env.LIVE_FSTAB)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
