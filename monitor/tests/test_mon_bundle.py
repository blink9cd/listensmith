"""mon_bundle: the build, the bundle it assembles, its Info.plist, and the identity's handling.

Every tool is a fake from `_mon_fixtures`, every path is under a temporary root, and the
signing identity is an invented one that must appear in no output. The generic steps'
own failures (a failed compile, codesign, an unwritable bundle, a refused setting, a
private folder) are tested in signed_app's suites, beside the code that holds them.
"""

from __future__ import annotations

import plistlib
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mon_bundle  # noqa: E402 - on sys.path once _mon_fixtures is imported

#: The Info.plist bytes the shipped layout builds, checked in so any change is seen.
_GOLDEN_PLIST = Path(__file__).resolve().parent / "golden" / "info_plist.xml"
#: The bundle folder's name.
_APP = "Listensmith Monitor.app"


class BundleCase(unittest.TestCase):
    """A fresh kit per test, and an output folder under its root."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()

    def build(self, *, sign: bool = False) -> int:
        """Run the build command against the kit."""
        return mon_bundle.run_build(
            self.kit.host, self.kit.layout, self.out_dir, sign=sign
        )

    def assert_identity_hidden(self) -> None:
        """Neither the fake identity's name nor its team ID reached any output."""
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class InfoPlistTest(BundleCase):
    """The Info.plist: a menu-bar app, loopback http allowed, nothing more."""

    def test_the_property_list_matches_the_golden_file(self) -> None:
        self.assertEqual(
            mon_bundle.info_plist(self.kit.layout), _GOLDEN_PLIST.read_bytes()
        )

    def test_the_property_list_holds_exactly_its_keys(self) -> None:
        layout = self.kit.layout
        self.assertEqual(
            plistlib.loads(mon_bundle.info_plist(layout)),
            {
                "CFBundleIdentifier": "local.listensmith.monitor",
                "CFBundleName": "Listensmith Monitor",
                "CFBundleDisplayName": "Listensmith Monitor",
                "CFBundleExecutable": "listensmith-monitor",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": layout.version,
                "CFBundleVersion": layout.version,
                "LSMinimumSystemVersion": "14.0",
                # A menu-bar app: no Dock icon and no app menu.
                "LSUIElement": True,
                # The one prompt text info_plist requires.
                "NSAppleEventsUsageDescription": mon_bundle.AUTOMATION_PROMPT,
                # The relay and every status call are plain http on 127.0.0.1.
                "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
                # The iCloud Drive prompt's reason: a status check the app runs may read a
                # music library kept there.
                "NSFileProviderDomainUsageDescription": (
                    "Listensmith Monitor checks the health of your Listensmith tools,"
                    " and some of those checks read your music library in iCloud"
                    " Drive. They only read; they never change your files."
                ),
            },
        )

    def test_local_networking_is_the_only_transport_exception(self) -> None:
        info = plistlib.loads(mon_bundle.info_plist(self.kit.layout))
        self.assertEqual(
            info["NSAppTransportSecurity"], {"NSAllowsLocalNetworking": True}
        )
        self.assertNotIn("NSAllowsArbitraryLoads", str(info))


class BuildTest(BundleCase):
    """`build` compiles outside the checkout and assembles the bundle exactly."""

    def test_the_bundle_holds_the_executable_and_the_property_list(self) -> None:
        self.assertEqual(self.build(), 0)
        bundle = self.out_dir / _APP
        executable = bundle / "Contents" / "MacOS" / "listensmith-monitor"
        self.assertEqual(executable.read_bytes(), fx.BUILT_BYTES)
        self.assertEqual(
            (bundle / "Contents" / "Info.plist").read_bytes(),
            _GOLDEN_PLIST.read_bytes(),
        )
        self.assertIn(str(bundle), self.kit.out.getvalue())
        self.assertEqual(self.kit.log, ["build"])

    def test_the_package_is_the_app_folder_beside_the_entry_script(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        package = Path(swift[swift.index("--package-path") + 1])
        self.assertEqual(package, self.kit.checkout / "listensmith/monitor/app")

    def test_the_scratch_folder_is_private_and_in_the_data_folder(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        scratch = Path(swift[swift.index("--scratch-path") + 1])
        self.assertEqual(
            scratch, mon_bundle.scratch_path(self.kit.host, self.kit.layout)
        )
        self.assertEqual(scratch.parent, self.kit.paths.data_dir / ".scratch")
        for folder in (scratch.parent.parent, scratch.parent, scratch):
            with self.subTest(folder=folder):
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_two_checkouts_scratch_apart(self) -> None:
        other = fx.make_kit(self)
        mine = mon_bundle.scratch_path(self.kit.host, self.kit.layout)
        theirs = mon_bundle.scratch_path(other.host, self.kit.layout)
        self.assertNotEqual(mine.name, theirs.name)

    def test_sign_signs_verifies_and_never_prints_the_identity(self) -> None:
        self.kit.write_identity()
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])
        self.assertIn("signed and verified", self.kit.out.getvalue())
        self.assert_identity_hidden()

    def test_sign_without_a_setting_is_refused_before_building(self) -> None:
        with self.assertRaises(mon_bundle.Refused):
            self.build(sign=True)
        self.assertEqual(self.kit.log, [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
