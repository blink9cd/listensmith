"""`store_agents`: both plists exactly, and the install and uninstall order."""

from __future__ import annotations

import dataclasses
import json
import os
import plistlib
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import os_schedule_gen  # noqa: E402 - on sys.path once the fixtures are imported
import store_agents  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_host  # noqa: E402 - on sys.path once the fixtures are imported
import store_launcher  # noqa: E402 - on sys.path once the fixtures are imported

#: The Monitor app's layout, which `APP_BUNDLE_ID` restates.
APP_LAYOUT = Path(__file__).resolve().parents[2] / "monitor" / "layout.json"


def direct(host: store_host.Host) -> store_launcher.AgentProgram:
    """`host`'s direct form: its interpreter running its script."""
    return store_launcher.direct_program(host.python, host.script)


def decoded(data: bytes) -> dict[str, object]:
    """A plist's bytes as the dictionary launchd reads."""
    value = plistlib.loads(data)
    assert isinstance(value, dict)
    return value


class PlistTests(unittest.TestCase):
    """Each plist holds exactly the keys and values the agents need."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)
        self.script = self.kit.host.script
        self.logs = store_config.state_dir(self.config) / "logs"

    def test_the_server_plist(self) -> None:
        expected = {
            "Label": "local.listensmith.store",
            "ProgramArguments": [kits.PYTHON, str(self.script), "serve"],
            "WorkingDirectory": self.script.parent.as_posix(),
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ProcessType": "Standard",
            "StandardOutPath": str(self.logs / "server.out.log"),
            "StandardErrorPath": str(self.logs / "server.err.log"),
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin"},
            "AssociatedBundleIdentifiers": ["local.listensmith.monitor"],
        }
        plist = store_agents.server_plist(
            self.kit.host, self.config, direct(self.kit.host)
        )
        self.assertEqual(decoded(plist), expected)

    def test_the_export_plist(self) -> None:
        config = dataclasses.replace(self.config, export_time="06:05")
        expected = {
            "Label": "local.listensmith.export.daily",
            "ProgramArguments": [
                kits.PYTHON,
                str(self.script),
                "export",
                "--if-due",
            ],
            "StartCalendarInterval": {"Hour": 6, "Minute": 5},
            "RunAtLoad": True,
            "WorkingDirectory": self.script.parent.as_posix(),
            "StandardOutPath": str(self.logs / "export.out.log"),
            "StandardErrorPath": str(self.logs / "export.err.log"),
            "EnvironmentVariables": {"PATH": "/usr/bin:/bin"},
            "AssociatedBundleIdentifiers": ["local.listensmith.monitor"],
        }
        self.assertEqual(
            decoded(
                store_agents.export_plist(self.kit.host, config, direct(self.kit.host))
            ),
            expected,
        )

    def test_the_app_bundle_id_is_the_apps_layouts(self) -> None:
        layout = json.loads(APP_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(store_agents.APP_BUNDLE_ID, layout["bundle_id"])

    def test_both_agents_name_their_app(self) -> None:
        program = direct(self.kit.host)
        plists = (
            store_agents.server_plist(self.kit.host, self.config, program),
            store_agents.export_plist(self.kit.host, self.config, program),
        )
        for plist in plists:
            self.assertEqual(
                decoded(plist)["AssociatedBundleIdentifiers"],
                [store_agents.APP_BUNDLE_ID],
            )


class ScratchRoutingTests(unittest.TestCase):
    """Neither plist carries TMPDIR, whatever the injected fstab names."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)
        # Beside the fake home, never the real /etc/fstab.
        self.fstab = self.kit.home.parent / "fstab"

    def host_with_fstab(self, mount_point: Path) -> store_host.Host:
        """The kit's host, reading an fstab that mounts a volume at `mount_point`."""
        line = f"UUID=0000-1111 {mount_point} apfs rw,nobrowse\n"
        self.fstab.write_text(line, encoding="utf-8", newline="\n")
        return dataclasses.replace(self.kit.host, fstab=self.fstab)

    def environments(self, mount_point: Path) -> list[object]:
        """The server's then the export's EnvironmentVariables, for `mount_point`."""
        host = self.host_with_fstab(mount_point)
        plists = (
            store_agents.server_plist(host, self.config, direct(host)),
            store_agents.export_plist(host, self.config, direct(host)),
        )
        return [decoded(each)["EnvironmentVariables"] for each in plists]

    def test_neither_plist_names_tmpdir_when_the_fstab_does_not(self) -> None:
        other = self.kit.home / "workspace_files" / "worktrees"
        expected = {"PATH": "/usr/bin:/bin"}
        self.assertEqual(self.environments(other), [expected, expected])


class InstallTests(unittest.TestCase):
    """Install loads the server, then the export; uninstall the reverse."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = kits.default_config(self.kit)

    def plist(self, label: str) -> Path:
        """Where `label`'s plist lands in the kit's home."""
        return os_schedule_gen.launchd_plist_path(self.kit.home, label)

    def test_install_loads_the_server_then_the_export(self) -> None:
        store_agents.install(self.kit.host, self.config, direct(self.kit.host))
        server, export = store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL
        uid = kits.UID
        self.assertEqual(
            self.kit.launchd.verbs(),
            [
                ("bootout", f"gui/{uid}/{server}"),
                ("enable", f"gui/{uid}/{server}"),
                ("bootstrap", server),
                ("bootout", f"gui/{uid}/{export}"),
                ("enable", f"gui/{uid}/{export}"),
                ("bootstrap", export),
            ],
        )
        self.assertEqual(self.kit.launchd.loaded, {server, export})
        self.assertEqual(
            self.plist(server).read_bytes(),
            store_agents.server_plist(
                self.kit.host, self.config, direct(self.kit.host)
            ),
        )
        self.assertTrue(self.plist(export).is_file())

    def test_install_makes_the_private_log_folder(self) -> None:
        store_agents.install(self.kit.host, self.config, direct(self.kit.host))
        logs = store_config.state_dir(self.config) / "logs"
        self.assertTrue(logs.is_dir())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(logs.stat().st_mode), 0o700)
            state = store_config.state_dir(self.config)
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)

    def test_a_server_that_never_loads_stops_before_the_export(self) -> None:
        self.kit.launchd.unknown.add(store_agents.SERVER_LABEL)
        with self.assertRaises(launchd_agent.LaunchdError):
            store_agents.install(self.kit.host, self.config, direct(self.kit.host))
        self.assertFalse(self.plist(store_agents.EXPORT_LABEL).exists())

    def test_uninstall_removes_the_export_then_the_server(self) -> None:
        store_agents.install(self.kit.host, self.config, direct(self.kit.host))
        self.kit.launchd.calls.clear()
        store_agents.uninstall(self.kit.host)
        server, export = store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL
        targets = [label for verb, label in self.kit.launchd.verbs()]
        self.assertEqual(
            targets, [f"gui/{kits.UID}/{export}", f"gui/{kits.UID}/{server}"]
        )
        self.assertEqual(self.kit.launchd.loaded, set())
        self.assertFalse(self.plist(server).exists())
        self.assertFalse(self.plist(export).exists())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
