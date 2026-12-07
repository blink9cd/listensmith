"""`store_agent_env`: what every listensmith agent's plist carries beyond PATH, nothing.

Every fstab is a file beside a temporary home, so no test reads the real `/etc/fstab` or
home.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import store_agent_env  # noqa: E402 - on sys.path once the fixtures are imported
import store_host  # noqa: E402 - on sys.path once the fixtures are imported


class AgentEnvironmentTests(unittest.TestCase):
    """Nothing, whatever the fstab names."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "home"
        self.fstab = self.home.parent / "fstab"

    def environment_for(self, mount_point: Path) -> dict[str, str]:
        """The seam's answer for an fstab mounting a volume at `mount_point`."""
        line = f"UUID=0000-1111 {mount_point} apfs rw,nobrowse\n"
        self.fstab.write_text(line, encoding="utf-8", newline="\n")
        return store_agent_env.agent_environment(self.home, self.fstab)

    def test_nothing_when_the_fstab_names_a_mount_point(self) -> None:
        other = self.home / "workspace_files" / "worktrees"
        self.assertEqual(self.environment_for(other), {})

    def test_nothing_when_the_fstab_is_absent(self) -> None:
        self.assertEqual(store_agent_env.agent_environment(self.home, self.fstab), {})

    def test_nothing_when_no_fstab_is_named(self) -> None:
        self.assertEqual(store_agent_env.agent_environment(self.home, None), {})


class RealHostTests(unittest.TestCase):
    """The store's real host hands the seam the fstab a live install routes from."""

    @unittest.skipIf(sys.platform == "win32", "store_host.real_host needs POSIX")
    def test_the_real_host_hands_the_seam_the_live_fstab(self) -> None:
        # Construction only, with launchctl's handle faked: nothing is installed or read.
        with mock.patch.object(launchd_agent, "real_launchctl"):
            host = store_host.real_host(Path(store_host.__file__))
        self.assertEqual(host.fstab, store_agent_env.LIVE_FSTAB)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
