"""mon_agent: the scrobbler install names, the one `--scrobbler` gives, or none at all.

Every tool and launchd are fakes from `_mon_fixtures`, through the agent suite's
`AgentCase`, and the home is a temporary folder.
"""

from __future__ import annotations

import contextlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mon_agent import AgentCase  # noqa: E402 - after the sys.path bootstrap
import atomic_write  # noqa: E402 - on sys.path once test_mon_agent is imported
import mon_bundle  # noqa: E402 - on sys.path once test_mon_agent is imported


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class ScrobblerTest(AgentCase):
    """The scrobbler install names: the one named, or none, never one found above."""

    def test_a_named_scrobbler_that_is_not_a_file_is_refused(self) -> None:
        for named in (self.kit.home / "absent.py", self.kit.home):
            with self.subTest(named=named):
                with self.assertRaises(mon_bundle.Refused) as caught:
                    self.install(scrobbler=named)
                text = str(caught.exception)
                self.assertIn("--scrobbler", text)
                self.assertIn(str(named), text)
                self.assertNotIn("\n", text)
        self.assertNotIn("build", self.kit.log)
        self.assertFalse(self.kit.paths.settings_file.exists())

    def test_a_named_scrobbler_is_written(self) -> None:
        named = self.kit.home / "elsewhere" / "scrobbler.py"
        named.parent.mkdir()
        atomic_write.replace_text(named, "")
        self.assertEqual(self.install(scrobbler=named), 0)
        self.assertEqual(self.settings()["scrobbler"], str(named))

    def test_a_relative_named_scrobbler_is_written_absolute(self) -> None:
        named = self.kit.home / "scrobbler.py"
        atomic_write.replace_text(named, "")
        with contextlib.chdir(self.kit.home):
            self.assertEqual(self.install(scrobbler=Path("scrobbler.py")), 0)
        self.assertEqual(self.settings()["scrobbler"], str(named))

    def test_no_scrobbler_installs_without_one_and_says_so(self) -> None:
        # Listens can come from any client: with no scrobbler there is nothing for a
        # Scrobbler row to ask, so the settings name none and install goes on.
        self.kit.scrobbler.unlink()
        self.assertEqual(self.install(), 0)
        self.assertNotIn("scrobbler", self.settings())
        said = [
            line
            for line in self.kit.out.getvalue().splitlines()
            if "--scrobbler" in line
        ]
        self.assertEqual(len(said), 1)
        self.assertIn("no Scrobbler row", said[0])
        self.assertEqual(self.kit.err.getvalue(), "")

    def test_a_scrobbler_above_the_clone_is_never_taken(self) -> None:
        # A same-named script planted above the checkout would be run every 60 s.
        self.assertTrue(self.kit.scrobbler.is_file())
        self.assertEqual(self.install(), 0)
        self.assertNotIn("scrobbler", self.settings())
        self.assertIn("no Scrobbler row", self.kit.out.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
