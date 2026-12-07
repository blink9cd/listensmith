"""mon_agent.install when the icon cannot be built: loud, and the running app untouched.

The icon tools are `_app_fixtures.IconTools`, which fails the one named; nothing real runs.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mon_bundle  # noqa: E402 - on sys.path once _mon_fixtures is imported
from test_mon_agent import AgentCase  # noqa: E402 - the suite's install helpers

#: The bytes an earlier install left as the app's executable.
_OLD_BYTES = b"the earlier install\n"


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class IconFailureTest(AgentCase):
    """A failed icon build is one build failure, before anything is swapped in."""

    def test_a_failed_icon_build_keeps_the_old_app_and_names_the_tool(self) -> None:
        self.kit.install_app()
        self.executable().write_bytes(_OLD_BYTES)
        self.kit.icon_tools.fail("inkscape")
        with self.assertRaises(mon_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("inkscape", str(caught.exception))
        self.assertEqual(self.executable().read_bytes(), _OLD_BYTES)
        self.assertNotIn("swap", self.kit.log)
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_failed_icon_build_leaves_no_app_on_a_first_install(self) -> None:
        self.kit.icon_tools.fail("iconutil")
        with self.assertRaises(mon_bundle.BuildFailed):
            self.install()
        self.assertFalse(self.kit.paths.app_bundle.exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
