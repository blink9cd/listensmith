"""Unit tests for the Spotify adapter Python CLI (build, install, uninstall, status).

All external seams are replaced by ``_sp_fixtures.FakeEnv`` inside a temporary
directory. Nothing touches the real host, launchd, swift, codesign, or ~/Applications.

Entry point assumptions: loaded via ``test_spotify_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import json
import os
import plistlib
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

_ADAPTER_DIR = Path(__file__).resolve().parents[1]
_LISTENSMITH_DIR = _ADAPTER_DIR.parent
_TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_ADAPTER_DIR))
sys.path.insert(0, str(_TESTS_DIR))

import spotify_adapter  # noqa: E402 - subject under test
import _sp_fixtures as fx  # noqa: E402 - shared fakes, after subject bootstrap
import app_bundle  # noqa: E402 - available after importing spotify_adapter
import atomic_write  # noqa: E402 - available after importing spotify_adapter
import bounded_run  # noqa: E402 - available after importing spotify_adapter
import sp_ops  # noqa: E402 - available after importing spotify_adapter


class CliTestCase(unittest.TestCase):
    """Base test case providing a fresh temporary ``FakeEnv``."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        home = root / "home"
        home.mkdir()
        script = _ADAPTER_DIR / "spotify_adapter.py"
        self.env = fx.FakeEnv(root=root, home=home, script=script)
        self.host = self.env.make_host()
        self.ops = self.env.make_ops()

    def run_cli(self, *argv: str) -> int:
        """Invoke ``spotify_adapter.main`` with injected fakes."""
        return spotify_adapter.main(
            list(argv), prog="spotify_adapter.py", host=self.host, ops=self.ops
        )


class BuildCommandTest(CliTestCase):
    """Tests for ``spotify_adapter.py build``."""

    def test_build_unsigned_assembles_bundle_with_expected_info_plist(self) -> None:
        out_dir = self.env.root / "out"
        code = self.run_cli("build", "--out", str(out_dir))
        self.assertEqual(code, 0)
        bundle = out_dir / "Listensmith Spotify.app"
        self.assertTrue((bundle / "Contents" / "MacOS" / "SpotifyApp").is_file())
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(plist["CFBundleIdentifier"], "local.listensmith.spotify")
        self.assertEqual(plist["CFBundleExecutable"], "SpotifyApp")
        self.assertEqual(plist["CFBundleIconFile"], "AppIcon")
        self.assertTrue(plist["LSUIElement"])
        self.assertIn("NSAppleEventsUsageDescription", plist)
        self.assertEqual(
            plist["NSAppTransportSecurity"], {"NSAllowsLocalNetworking": True}
        )
        icns = bundle / "Contents" / "Resources" / "AppIcon.icns"
        self.assertTrue(icns.is_file())
        self.assertTrue(icns.read_bytes().startswith(b"icns"))
        call_names = [name for name, _ in self.env.calls]
        self.assertIn("swift_build", call_names)
        self.assertIn("build_icns", call_names)
        self.assertIn("assemble", call_names)
        self.assertNotIn("sign_bundle", call_names)

    def test_build_with_sign_reads_identity_and_signs_bundle(self) -> None:
        out_dir = self.env.root / "out"
        code = self.run_cli("build", "--out", str(out_dir), "--sign")
        self.assertEqual(code, 0)
        call_names = [name for name, _ in self.env.calls]
        self.assertIn("read_identity", call_names)
        self.assertIn("sign_bundle", call_names)
        sign_arg = next(arg for name, arg in self.env.calls if name == "sign_bundle")
        self.assertIsInstance(sign_arg, tuple)
        assert isinstance(sign_arg, tuple)
        self.assertTrue(sign_arg[2])
        self.assertEqual(sign_arg[3], sp_ops.ENTITLEMENTS)
        entitlements = plistlib.loads(sp_ops.ENTITLEMENTS.read_bytes())
        self.assertTrue(entitlements["com.apple.security.automation.apple-events"])
        self.assertIn("signed", self.env.out.getvalue())

    def test_build_failure_returns_exit_1_and_error_line(self) -> None:
        self.env.fail_build = True
        code = self.run_cli("build", "--out", str(self.env.root / "out"))
        self.assertEqual(code, 1)
        self.assertTrue(self.env.err.getvalue().startswith("ERROR: swift build failed"))

    def test_build_icon_failure_returns_exit_1_and_error_line(self) -> None:
        self.env.fail_icon = True
        code = self.run_cli("build", "--out", str(self.env.root / "out"))
        self.assertEqual(code, 1)
        self.assertTrue(self.env.err.getvalue().startswith("ERROR: inkscape failed"))


class InstallCommandTest(CliTestCase):
    """Tests for ``spotify_adapter.py install``."""

    def test_install_writes_config_installs_app_and_loads_launchd_agent(self) -> None:
        code = self.run_cli("install")
        self.assertEqual(code, 0)
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        self.assertTrue(paths.app_bundle.is_dir())
        self.assertTrue(
            (paths.app_bundle / "Contents" / "Resources" / "AppIcon.icns").is_file()
        )
        bundle_plist = plistlib.loads(
            (paths.app_bundle / "Contents" / "Info.plist").read_bytes()
        )
        self.assertEqual(bundle_plist["CFBundleIconFile"], "AppIcon")
        config = json.loads(paths.config_file.read_text(encoding="utf-8"))
        self.assertEqual(config, {"relay_port": 47832, "store_port": 47831})
        self.assertIn("local.listensmith.spotify", self.env.installed_plists)
        plist = plistlib.loads(self.env.installed_plists["local.listensmith.spotify"])
        self.assertEqual(plist["Label"], "local.listensmith.spotify")
        self.assertEqual(
            plist["ProgramArguments"],
            [str(paths.app_bundle / "Contents" / "MacOS" / "SpotifyApp")],
        )
        self.assertEqual(
            plist["AssociatedBundleIdentifiers"], ["local.listensmith.spotify"]
        )
        # Never launches Spotify during install (no direct subprocess runs).
        self.assertNotIn("run", [name for name, _ in self.env.calls])

    def test_install_custom_ports_persisted_in_config(self) -> None:
        code = self.run_cli("install", "--store-port", "51001", "--relay-port", "51002")
        self.assertEqual(code, 0)
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        config = json.loads(paths.config_file.read_text(encoding="utf-8"))
        self.assertEqual(config, {"relay_port": 51002, "store_port": 51001})

    def test_install_rejects_out_of_range_store_port(self) -> None:
        code = self.run_cli("install", "--store-port", "0")
        self.assertEqual(code, 2)
        self.assertIn("store_port", self.env.err.getvalue())

    def test_install_rejects_out_of_range_relay_port(self) -> None:
        code = self.run_cli("install", "--relay-port", "70000")
        self.assertEqual(code, 2)
        self.assertIn("relay_port", self.env.err.getvalue())

    def test_install_refuses_linked_worktree(self) -> None:
        self.env.refuse_worktree = True
        code = self.run_cli("install")
        self.assertEqual(code, 2)
        self.assertIn("linked git worktree", self.env.err.getvalue())

    def test_install_launchd_failure_returns_exit_1(self) -> None:
        self.env.fail_launchd = True
        code = self.run_cli("install")
        self.assertEqual(code, 1)
        self.assertIn("launchctl bootstrap failed", self.env.err.getvalue())

    def test_install_icon_failure_leaves_existing_bundle_untouched(self) -> None:
        self.assertEqual(self.run_cli("install"), 0)
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        exe = paths.app_bundle / "Contents" / "MacOS" / "SpotifyApp"
        sentinel = b"#!/bin/sh\n# existing\n"
        exe.write_bytes(sentinel)
        self.env.calls.clear()
        self.env.fail_icon = True
        code = self.run_cli("install")
        self.assertEqual(code, 1)
        self.assertIn("inkscape failed", self.env.err.getvalue())
        self.assertEqual(exe.read_bytes(), sentinel)
        self.assertNotIn("swap_in", [name for name, _ in self.env.calls])

    def test_install_refuses_symlink_config_file(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        with mock.patch.object(
            Path,
            "is_symlink",
            autospec=True,
            side_effect=lambda p: p == paths.config_file,
        ):
            code = self.run_cli("install")
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", self.env.err.getvalue())

        paths.config_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.config_file, "{bad json")
        self.env.calls.clear()
        self.assertEqual(self.run_cli("install"), 2)
        self.assertNotIn("swift_build", [name for name, _ in self.env.calls])

    def test_write_config_refuses_symlink_directly(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        targets = (
            paths.config_file,
            paths.config_file.parent,
            paths.config_file.parent.parent,
        )
        for target in targets:
            with (
                mock.patch.object(
                    Path,
                    "is_symlink",
                    autospec=True,
                    side_effect=lambda p, t=target: p == t,
                ),
                self.assertRaises(app_bundle.Refused),
            ):
                sp_ops.write_config(paths.config_file, 47831, 47832)
        with (
            mock.patch.object(sp_ops.os, "open", side_effect=OSError("ELOOP")),
            self.assertRaises(app_bundle.Refused),
        ):
            sp_ops.write_config(paths.config_file, 47831, 47832)
        self.assertFalse(sp_ops._has_linked_path(Path("/nonexistent_sp_check")))
        # Symlinked $HOME is allowed when under=link_home; ".." segments are refused.
        link_home = self.env.root / "link_home"
        link_home.symlink_to(self.env.home, target_is_directory=True)
        link_paths = sp_ops.AdapterPaths.for_home(link_home)
        sp_ops.write_config(link_paths.config_file, 47831, 47832, under=link_home)
        self.assertTrue(link_paths.config_file.is_file())
        self.assertTrue(
            sp_ops._has_linked_path(link_paths.config_file, under=self.env.root / "x")
        )
        self.assertTrue(
            sp_ops._has_linked_path(link_home / "a" / ".." / "b.json", under=link_home)
        )
        self.assertTrue(
            sp_ops._has_linked_path(link_paths.config_file, under=link_home / "..")
        )

    def test_write_config_preserves_existing_keys(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.config_file.parent.mkdir(parents=True, exist_ok=True)
        existing = {
            "device": "Sample Mac",
            "device_type": "desktop",
            "relay_port": 47832,
            "store_port": 47831,
        }
        atomic_write.replace_text(paths.config_file, json.dumps(existing))
        sp_ops.write_config(paths.config_file, 51001, 51002)
        self.assertEqual(paths.config_file.parent.stat().st_mode & 0o777, 0o700)
        updated = json.loads(paths.config_file.read_text(encoding="utf-8"))
        self.assertEqual(
            updated, {**existing, "relay_port": 51002, "store_port": 51001}
        )

    def test_write_config_refuses_malformed_or_non_object_existing_json(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.config_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.config_file, "{bad json")
        with self.assertRaisesRegex(app_bundle.Refused, "could not be read as JSON"):
            sp_ops.write_config(paths.config_file, 47831, 47832)
        self.assertEqual(paths.config_file.read_text(encoding="utf-8"), "{bad json")

        with (
            mock.patch.object(sp_ops.json, "loads", side_effect=RecursionError("deep")),
            self.assertRaisesRegex(app_bundle.Refused, "could not be read as JSON"),
        ):
            sp_ops.write_config(paths.config_file, 47831, 47832)

        atomic_write.replace_text(paths.config_file, "[]")
        with self.assertRaisesRegex(app_bundle.Refused, "must contain a JSON object"):
            sp_ops.write_config(paths.config_file, 47831, 47832)
        self.assertEqual(paths.config_file.read_text(encoding="utf-8"), "[]")


class UninstallCommandTest(CliTestCase):
    """Tests for ``spotify_adapter.py uninstall``."""

    def test_uninstall_removes_agent_and_app_preserving_state_config_and_token(
        self,
    ) -> None:
        self.assertEqual(self.run_cli("install"), 0)
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        queue_item = paths.queue_dir / "1700000000-uuid-1.json"
        refused_item = paths.refused_dir / "bad.json"
        status_item = paths.state_dir / "status.json"
        token_file = paths.config_file.parent / "token"
        atomic_write.replace_text(queue_item, "{}")
        atomic_write.replace_text(refused_item, "{}")
        atomic_write.replace_text(status_item, "{}")
        atomic_write.replace_text(token_file, "deadbeef")

        self.env.out.seek(0)
        self.env.out.truncate()
        code = self.run_cli("uninstall")
        self.assertEqual(code, 0)
        self.assertFalse(paths.app_bundle.exists())
        self.assertFalse(paths.plist_path.exists())
        # Preserved user data, config, and shared token.
        self.assertTrue(queue_item.is_file())
        self.assertTrue(refused_item.is_file())
        self.assertTrue(status_item.is_file())
        self.assertTrue(paths.config_file.is_file())
        self.assertTrue(token_file.is_file())

    def test_uninstall_succeeds_when_app_already_absent(self) -> None:
        code = self.run_cli("uninstall")
        self.assertEqual(code, 0)
        call_names = [name for name, _ in self.env.calls]
        self.assertIn("uninstall_agent", call_names)
        self.assertNotIn("unregister_app", call_names)

    def test_uninstall_unlinks_symlink_app_bundle(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.app_dir.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.app_bundle, "placeholder")
        with mock.patch.object(
            Path,
            "is_symlink",
            autospec=True,
            side_effect=lambda p: p == paths.app_bundle,
        ):
            code = self.run_cli("uninstall")
        self.assertEqual(code, 0)
        self.assertFalse(paths.app_bundle.exists())
        call_names = [name for name, _ in self.env.calls]
        self.assertNotIn("unregister_app", call_names)

    def test_uninstall_launchd_failure_returns_exit_1(self) -> None:
        self.env.fail_launchd = True
        code = self.run_cli("uninstall")
        self.assertEqual(code, 1)
        self.assertIn("launchctl bootout failed", self.env.err.getvalue())


class StatusCommandTest(CliTestCase):
    """Tests for ``spotify_adapter.py status``."""

    def _write_status(self, payload: dict[str, object]) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.status_file, json.dumps(payload))

    def test_status_healthy_human_readable(self) -> None:
        self._write_status(
            {
                "running": True,
                "automation_state": "granted",
                "spotify_running": True,
                "queue_depth": 0,
                "refused_count": 0,
                "dropped_notices": 0,
                "last_store_ok_at": 1700000100.0,
                "last_relay_ok_at": 1700000105.0,
                "last_error": None,
                "updated_at": 1700000110.0,
            }
        )
        code = self.run_cli("status")
        self.assertEqual(code, 0)
        shown = self.env.out.getvalue()
        keys = ("automation_state", "granted", "spotify_running", "queue_depth")
        for key in (*keys, "refused_count", "dropped_notices", "last_store_ok_at"):
            self.assertIn(key, shown)
        for key in ("last_relay_ok_at", "last_error"):
            self.assertIn(key, shown)

    def test_status_json_output_matches_status_store_keys(self) -> None:
        self._write_status(
            {
                "running": True,
                "automation_state": "granted",
                "spotify_running": False,
                "queue_depth": 2,
                "refused_count": 0,
                "dropped_notices": 1,
                "last_store_ok_at": 1700000100.0,
                "last_relay_ok_at": None,
                "last_error": None,
                "updated_at": 1700000110.0,
            }
        )
        code = self.run_cli("status", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(self.env.out.getvalue())
        self.assertTrue(doc["status_file_present"])
        self.assertEqual(doc["automation_state"], "granted")
        self.assertFalse(doc["spotify_running"])
        self.assertEqual(doc["queue_depth"], 2)
        self.assertEqual(doc["refused_count"], 0)
        self.assertEqual(doc["dropped_notices"], 1)
        self.assertEqual(doc["last_store_ok_at"], 1700000100.0)
        self.assertIsNone(doc["last_relay_ok_at"])
        self.assertIsNone(doc["last_error"])

    def test_status_degraded_on_denied_automation_exits_1(self) -> None:
        self._write_status({"running": True, "automation_state": "denied"})
        self.assertEqual(self.run_cli("status"), 1)

    def test_status_degraded_on_last_error_or_refused_exits_1(self) -> None:
        self._write_status(
            {
                "running": True,
                "automation_state": "granted",
                "refused_count": 1,
                "last_error": "store unreachable",
            }
        )
        code = self.run_cli("status", "--json")
        self.assertEqual(code, 1)
        doc = json.loads(self.env.out.getvalue())
        self.assertEqual(doc["last_error"], "store unreachable")

    def test_status_missing_file_human_and_json_exits_2(self) -> None:
        self.assertEqual(self.run_cli("status"), 2)
        self.assertIn("not found", self.env.out.getvalue())

        self.env.out.seek(0)
        self.env.out.truncate()
        self.assertEqual(self.run_cli("status", "--json"), 2)
        doc = json.loads(self.env.out.getvalue())
        self.assertFalse(doc["status_file_present"])

    def test_status_corrupt_json_human_and_json_exits_1(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.status_file, "{not json")

        self.assertEqual(self.run_cli("status"), 1)
        self.assertIn("ERROR:", self.env.err.getvalue())

        self.env.out.seek(0)
        self.env.out.truncate()
        self.env.err.seek(0)
        self.env.err.truncate()
        self.assertEqual(self.run_cli("status", "--json"), 1)
        doc = json.loads(self.env.out.getvalue())
        self.assertTrue(doc["status_file_present"])
        self.assertIn("error", doc)

    def test_status_non_object_json_exits_1(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(paths.status_file, "[]")
        self.assertEqual(self.run_cli("status", "--json"), 1)
        with mock.patch.object(
            sp_ops.json, "loads", side_effect=RecursionError("deep")
        ):
            self.assertEqual(self.run_cli("status"), 1)

    def test_status_unreadable_directory_returns_exit_1(self) -> None:
        paths = sp_ops.AdapterPaths.for_home(self.env.home)
        paths.status_file.mkdir(parents=True, exist_ok=True)
        self.assertEqual(self.run_cli("status"), 1)
        self.assertIn("ERROR: status file is unreadable:", self.env.err.getvalue())


class IconAssetsTest(unittest.TestCase):
    """The committed SVG drawings exist and parse as valid SVG XML."""

    def test_committed_svg_icons_exist_and_parse(self) -> None:
        icon_dir = _ADAPTER_DIR / "icon"
        for filename in ("app-icon.svg", "app-icon-small.svg"):
            svg_path = icon_dir / filename
            with self.subTest(svg=filename):
                self.assertTrue(svg_path.is_file(), f"missing {svg_path}")
                root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
                self.assertTrue(root.tag.endswith("svg"))


class DispatcherIntegrationTest(unittest.TestCase):
    """``listensmith.py spotify --help`` routes cleanly through the dispatcher."""

    def test_dispatcher_routes_spotify_help(self) -> None:
        cmd = [
            sys.executable,
            "-I",
            str(_LISTENSMITH_DIR / "listensmith.py"),
            "spotify",
            "--help",
        ]
        with tempfile.TemporaryDirectory() as home:
            done = bounded_run.run_bounded(
                cmd,
                timeout=60,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: python listensmith.py spotify", done.stdout)
        for sub in ("build", "install", "uninstall", "status"):
            self.assertIn(sub, done.stdout)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
