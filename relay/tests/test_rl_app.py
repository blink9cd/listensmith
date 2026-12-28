"""Tests for rl_app: Listensmith Relay.app, built from an invented interpreter on a fake host.

Every tool is `_rl_app_fixtures.FakeTools`, so nothing here runs otool, install_name_tool,
codesign, git or the copied interpreter, and nothing reads the real signing setting. The
real tools are `test_rl_app_live`'s.
"""

from __future__ import annotations

import dataclasses
import os
import plistlib
import shutil
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_app_fixtures
import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures
import app_bundle
import app_icon
import app_install
import ln_paths
import rl_app
import rl_host
from _rl_app_fixtures import FAKE_NAME, FAKE_TEAM, framework_line

#: The modules the confirm run imports, as one statement.
CONFIRM_CODE = "import mutagen, referencing, ssl, sqlite3"


class AppTestCase(unittest.TestCase):
    """A fake host whose interpreter is an invented framework build."""

    def setUp(self) -> None:
        self.kit = _rl_host_fixtures.make_kit(self)
        self.host = self.kit.host
        self.home = self.kit.home
        self.tools = self.kit.tools
        self.interpreter = self.kit.interpreter
        self.out_dir = self.home.parent / "out"
        self.out_dir.mkdir()

    def with_interpreter(self, **changes: object) -> None:
        """Replace fields of the host's interpreter."""
        interpreter = dataclasses.replace(self.interpreter, **changes)  # type: ignore[arg-type]  # each test names real fields
        self.host = dataclasses.replace(self.host, interpreter=interpreter)

    def output(self) -> str:
        """Everything written to both streams."""
        return self.kit.out.getvalue() + self.kit.err.getvalue()


class InterpreterFactsTest(unittest.TestCase):
    def test_a_framework_build_with_one_site_folder(self) -> None:
        facts = rl_host.interpreter_facts(
            base_prefix="/invented/base",
            framework="Python",
            purelib="/invented/venv/site-packages",
            platlib="/invented/venv/site-packages",
            version=(3, 14),
        )
        self.assertEqual(
            facts,
            rl_host.Interpreter(
                base_prefix=Path("/invented/base"),
                version="3.14",
                framework=True,
                site_packages=(Path("/invented/venv/site-packages"),),
            ),
        )

    def test_a_different_platlib_is_kept_after_purelib(self) -> None:
        facts = rl_host.interpreter_facts(
            base_prefix="/invented/base",
            framework="Python",
            purelib="/invented/pure",
            platlib="/invented/plat",
            version=(3, 15),
        )
        self.assertEqual(
            facts.site_packages, (Path("/invented/pure"), Path("/invented/plat"))
        )
        self.assertEqual(facts.version, "3.15")

    def test_an_empty_framework_name_is_not_a_framework_build(self) -> None:
        facts = rl_host.interpreter_facts(
            base_prefix="/invented/base",
            framework="",
            purelib="/p",
            platlib="/p",
            version=(3, 14),
        )
        self.assertFalse(facts.framework)

    def test_the_current_interpreter_is_read_from_this_process(self) -> None:
        facts = rl_host.current_interpreter()
        self.assertEqual(facts.base_prefix, Path(sys.base_prefix))
        self.assertEqual(facts.version, f"{sys.version_info[0]}.{sys.version_info[1]}")
        self.assertTrue(facts.site_packages)


class RunToolTest(unittest.TestCase):
    """The app build's runner: codesign from /usr/bin, never whichever is first on PATH.

    `run_bounded` is replaced, so nothing runs; the runner's own argv is what is checked.
    """

    def run_tool(
        self, argv: list[str], env: dict[str, str] | None = None
    ) -> mock.MagicMock:
        """Call the runner with `run_bounded` faked; return the fake."""
        done = rl_host.subprocess.CompletedProcess(argv, 0, "", "")
        with mock.patch.object(rl_host, "run_bounded", return_value=done) as fake:
            rl_host.run_tool(argv, cwd=Path("/invented"), timeout=5.0, env=env)
        return fake

    def test_codesign_runs_from_usr_bin(self) -> None:
        fake = self.run_tool(["codesign", "--verify", "x.app"])
        self.assertEqual(
            fake.call_args.args[0], ["/usr/bin/codesign", "--verify", "x.app"]
        )
        self.assertNotIn("GIT_DIR", fake.call_args.kwargs["env"])

    def test_other_tools_and_full_paths_are_left_as_given(self) -> None:
        for argv in (["swift", "build"], ["/invented/bin/otool", "-L", "x"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_tool(argv).call_args.args[0], argv)

    def test_a_given_environment_is_kept_and_codesign_still_pinned(self) -> None:
        env = {"PATH": "/invented/bin"}
        fake = self.run_tool(["codesign", "-d", "x.app"], env=env)
        self.assertEqual(fake.call_args.args[0][0], "/usr/bin/codesign")
        self.assertIs(fake.call_args.kwargs["env"], env)


class NamesAndPathsTest(AppTestCase):
    def test_the_bundle_names(self) -> None:
        self.assertEqual(rl_app.APP.bundle_id, "local.listensmith.relay")
        self.assertEqual(rl_app.APP.display_name, "Listensmith Relay")
        self.assertEqual(rl_app.APP.app_name, "Listensmith Relay.app")
        self.assertTrue(rl_app.APP.executable)
        self.assertEqual(rl_app.APP.version, "1.0.0")

    def test_the_app_dir_is_top_level_applications(self) -> None:
        # Every app installs into the top level of ~/Applications so macOS creates an app record.
        self.assertEqual(rl_app.APP_DIR, Path("Applications"))

    def test_the_app_lives_in_applications_and_the_legacy_path_in_the_relay_folder(
        self,
    ) -> None:
        relay = ln_paths.store_data_dir(self.home) / "relay"
        bundle = self.home / "Applications" / "Listensmith Relay.app"
        self.assertEqual(rl_app.relay_dir(self.home), relay)
        self.assertEqual(rl_app.app_path(self.home), bundle)
        self.assertEqual(rl_app.legacy_path(self.home), relay / "Listensmith Relay.app")
        self.assertEqual(
            rl_app.app_executable(self.home),
            bundle / "Contents" / "MacOS" / rl_app.APP.executable,
        )

    def test_the_python_path_is_every_site_folder_in_order(self) -> None:
        pure, plat = self.interpreter.site_packages
        self.assertEqual(
            rl_app.python_path(self.interpreter), f"{pure}{os.pathsep}{plat}"
        )
        self.assertEqual(
            rl_app.agent_environment(self.interpreter),
            {"PYTHONPATH": f"{pure}{os.pathsep}{plat}"},
        )

    def test_the_signing_setting_is_the_one_swift_gate_sign_reads(self) -> None:
        self.assertEqual(
            rl_app.signing_config(self.home),
            self.home / ".config" / "swift_gate" / "signing.toml",
        )

    def test_the_app_host_carries_the_relay_hosts_facts(self) -> None:
        adapted = rl_app.app_host_of(self.host)
        self.assertEqual(adapted.home, self.home)
        self.assertEqual(adapted.uid, self.host.uid)
        self.assertEqual(adapted.pid, _rl_host_fixtures.PID)
        self.assertEqual(adapted.script, self.host.script)
        self.assertIs(adapted.run, self.host.run_tool)
        self.assertIs(adapted.launchctl, self.host.launchctl)
        self.assertIs(adapted.out, self.host.out)
        self.assertIs(adapted.err, self.host.err)
        self.assertEqual(adapted.now(), self.host.clock())
        adapted.sleep(2.0)
        self.assertEqual(adapted.clock(), 2.0)


class LauncherTest(AppTestCase):
    def test_the_launcher_is_inside_the_frameworks_python_app(self) -> None:
        self.assertEqual(
            rl_app.launcher(self.interpreter),
            self.interpreter.base_prefix / "Resources/Python.app/Contents/MacOS/Python",
        )

    def test_a_build_that_is_not_a_framework_is_refused(self) -> None:
        self.with_interpreter(framework=False)
        with self.assertRaisesRegex(rl_app.InstallError, "framework build"):
            rl_app.require_launcher(self.host.interpreter)

    def test_a_missing_launcher_is_refused(self) -> None:
        launcher = rl_app.launcher(self.interpreter)
        launcher.chmod(0o755)
        launcher.unlink()
        with self.assertRaisesRegex(rl_app.InstallError, "no launcher"):
            rl_app.require_launcher(self.interpreter)


class FrameworkLinkTest(unittest.TestCase):
    def listing(self, *lines: str) -> str:
        return _rl_app_fixtures.otool_listing("/invented/exe", lines)

    def test_the_version_stamped_framework_line_is_read(self) -> None:
        listing = _rl_app_fixtures.otool_listing("/invented/exe")
        self.assertEqual(
            rl_app.framework_link(listing, "3.14"),
            f"{_rl_app_fixtures.CELLAR}/Frameworks/Python.framework/Versions/3.14/Python",
        )

    def test_a_path_with_a_space_is_read_whole(self) -> None:
        line = "\t/invented/with space/Python.framework/Versions/3.14/Python (compat)\n"
        self.assertEqual(
            rl_app.framework_link(self.listing(line), "3.14"),
            "/invented/with space/Python.framework/Versions/3.14/Python",
        )

    def test_another_versions_framework_is_not_this_interpreters(self) -> None:
        with self.assertRaisesRegex(rl_app.InstallError, "no Python 3.14 framework"):
            rl_app.framework_link(self.listing(framework_line("3.13")), "3.14")

    def test_no_framework_line_is_refused(self) -> None:
        with self.assertRaisesRegex(rl_app.InstallError, "no Python 3.14 framework"):
            rl_app.framework_link(self.listing(), "3.14")

    def test_two_framework_lines_are_refused(self) -> None:
        listing = self.listing(framework_line(), framework_line())
        with self.assertRaisesRegex(rl_app.InstallError, "2 Python 3.14 frameworks"):
            rl_app.framework_link(listing, "3.14")

    def test_the_header_naming_the_executable_is_not_a_library(self) -> None:
        # otool's first line is the file it read, ending in a colon, never a library.
        listing = "/invented/Python.framework/Versions/3.14/Python:\n"
        with self.assertRaises(rl_app.InstallError):
            rl_app.framework_link(listing, "3.14")


@unittest.skipIf(sys.platform == "win32", "relay app staging needs POSIX make_private")
class StageTest(AppTestCase):
    def stage(self) -> Path:
        return rl_app.stage_app(self.host, self.out_dir, _rl_app_fixtures.FAKE_IDENTITY)

    def test_a_stage_copies_relinks_signs_and_confirms(self) -> None:
        bundle = self.stage()
        self.assertEqual(bundle, self.out_dir / "Listensmith Relay.app")
        self.assertEqual(
            self.tools.log,
            ["otool", "install_name_tool", "sign", "verify", "confirm"],
        )
        executable = bundle / "Contents" / "MacOS" / rl_app.APP.executable
        self.assertEqual(executable.read_bytes(), _rl_app_fixtures.LAUNCHER_BYTES)

    def test_the_copy_is_writable_so_it_can_be_relinked(self) -> None:
        bundle = self.stage()
        executable = bundle / "Contents" / "MacOS" / rl_app.APP.executable
        mode = stat.S_IMODE(executable.stat().st_mode)
        self.assertEqual(mode, 0o755)

    def test_the_framework_is_relinked_to_the_stable_base_prefix(self) -> None:
        bundle = self.stage()
        executable = bundle / "Contents" / "MacOS" / rl_app.APP.executable
        relink = next(c for c in self.tools.calls if c[0] == "install_name_tool")
        self.assertEqual(
            relink,
            [
                "install_name_tool",
                "-change",
                f"{_rl_app_fixtures.CELLAR}/Frameworks/Python.framework/Versions/3.14/Python",
                str(self.interpreter.base_prefix / "Python"),
                str(executable),
            ],
        )
        otool = next(c for c in self.tools.calls if c[0] == "otool")
        self.assertEqual(otool, ["otool", "-L", str(executable)])

    def test_the_info_plist_names_the_app_and_declares_apple_events_usage(self) -> None:
        bundle = self.stage()
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(plist["CFBundleIdentifier"], "local.listensmith.relay")
        self.assertEqual(plist["CFBundleName"], "Listensmith Relay")
        self.assertEqual(plist["CFBundleExecutable"], rl_app.APP.executable)
        self.assertIn("Music", plist["NSAppleEventsUsageDescription"])
        self.assertIn("iCloud Drive", plist["NSFileProviderDomainUsageDescription"])

    def test_the_bundle_carries_the_app_icon(self) -> None:
        bundle = self.stage()
        plist = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
        self.assertEqual(app_icon.ICON_FILE_KEY, plist["CFBundleIconFile"])
        icns = bundle / "Contents" / "Resources" / app_icon.ICNS_NAME
        self.assertTrue(icns.is_file())

    def test_the_icon_is_built_from_the_committed_drawings(self) -> None:
        self.stage()
        renders = [
            argv for argv in self.kit.icons.calls if Path(argv[0]).name == "inkscape"
        ]
        self.assertEqual(
            ["app-icon.svg", "app-icon-small.svg"],
            [Path(argv[1]).name for argv in renders],
        )
        for argv in renders:
            self.assertEqual(rl_app.ICON_DIR, Path(argv[1]).parent)

    def test_the_icon_is_built_beside_the_staging_folder_and_left_no_trace(
        self,
    ) -> None:
        self.stage()
        (pack,) = [
            argv for argv in self.kit.icons.calls if Path(argv[0]).name == "iconutil"
        ]
        built = Path(pack[-1])
        self.assertNotIn(self.out_dir, built.parents)
        self.assertEqual(self.out_dir.parent, built.parent.parent)
        self.assertFalse(built.parent.exists())
        self.assertEqual(
            ["Listensmith Relay.app"], [p.name for p in self.out_dir.iterdir()]
        )

    def test_the_icon_folder_is_one_a_later_installs_sweep_removes(self) -> None:
        self.stage()
        (pack,) = [
            argv for argv in self.kit.icons.calls if Path(argv[0]).name == "iconutil"
        ]
        own = rl_app.icon_scratch(self.out_dir.parent, _rl_host_fixtures.PID)
        self.assertEqual(own, Path(pack[-1]).parent)
        dead = rl_app.icon_scratch(self.out_dir.parent, 4_194_305)
        dead.mkdir()
        removed = app_install.sweep_stale_work(
            self.out_dir.parent,
            _rl_host_fixtures.PID,
            self.kit.err,
            is_alive=lambda _pid: False,
        )
        self.assertEqual([dead], removed)

    def test_a_failed_icon_tool_is_an_install_error_naming_it_and_leaves_no_app(
        self,
    ) -> None:
        for tool in ("inkscape", "sips", "iconutil"):
            with self.subTest(tool=tool):
                self.kit.icons.fail(tool)
                with self.assertRaises(rl_app.InstallError) as caught:
                    self.stage()
                self.assertIn(tool, str(caught.exception))
                self.assertEqual([], list(self.out_dir.iterdir()))

    def test_an_icon_folder_that_cannot_be_made_is_an_install_error(self) -> None:
        with mock.patch.object(rl_app, "make_private", side_effect=OSError("x")):
            with self.assertRaisesRegex(rl_app.InstallError, r"icon.*\(OSError\)"):
                self.stage()
        self.assertEqual([], list(self.out_dir.iterdir()))

    def test_an_icon_folder_refused_by_make_private_is_an_install_error(self) -> None:
        refusal = app_bundle.Refused("invented: a link where the folder goes")
        with mock.patch.object(rl_app, "make_private", side_effect=refusal):
            with self.assertRaisesRegex(rl_app.InstallError, "invented: a link"):
                self.stage()

    def test_an_icon_folder_that_cannot_be_removed_is_an_install_error(self) -> None:
        with mock.patch.object(rl_app.shutil, "rmtree", side_effect=OSError("x")):
            with self.assertRaisesRegex(rl_app.InstallError, r"icon.*\(OSError\)"):
                self.stage()

    def test_the_confirm_run_imports_with_the_agents_environment(self) -> None:
        bundle = self.stage()
        executable = bundle / "Contents" / "MacOS" / rl_app.APP.executable
        index = next(
            i for i, c in enumerate(self.tools.calls) if c[0] == str(executable)
        )
        self.assertEqual(self.tools.calls[index], [str(executable), "-c", CONFIRM_CODE])
        self.assertEqual(
            self.tools.envs[index],
            {
                "PATH": "/usr/bin:/bin",
                "PYTHONPATH": rl_app.python_path(self.interpreter),
            },
        )
        self.assertEqual(self.tools.cwds[index], self.out_dir)

    def test_the_confirm_environment_is_the_agents_plist_environment(self) -> None:
        self.assertEqual(
            rl_app.confirm_environment(self.interpreter),
            {"PATH": rl_app.AGENT_PATH, **rl_app.agent_environment(self.interpreter)},
        )

    def test_the_tools_run_with_the_tool_environment(self) -> None:
        self.stage()
        for argv, env in zip(self.tools.calls, self.tools.envs, strict=True):
            if argv[0] in {"otool", "install_name_tool", "codesign"}:
                with self.subTest(tool=argv[0]):
                    self.assertIsNone(env)

    def test_the_bundle_is_signed_with_the_identity_given(self) -> None:
        self.stage()
        sign = next(c for c in self.tools.calls if "--sign" in c)
        self.assertIn(_rl_app_fixtures.FAKE_IDENTITY, sign)
        self.assertIn("--options", sign)
        self.assertIn("runtime", sign)
        self.assertIn("--entitlements", sign)
        ent_idx = sign.index("--entitlements")
        self.assertEqual(Path(sign[ent_idx + 1]), rl_app.ENTITLEMENTS.resolve())
        entitlements = plistlib.loads(rl_app.ENTITLEMENTS.read_bytes())
        self.assertTrue(
            entitlements["com.apple.security.cs.disable-library-validation"]
        )
        self.assertTrue(entitlements["com.apple.security.automation.apple-events"])

    def test_a_missing_framework_library_is_refused(self) -> None:
        (self.interpreter.base_prefix / "Python").unlink()
        with self.assertRaisesRegex(rl_app.InstallError, "no framework library"):
            self.stage()
        self.assertNotIn("install_name_tool", self.tools.log)

    def test_otool_that_fails_is_refused(self) -> None:
        self.tools.otool_rc = 1
        with self.assertRaisesRegex(rl_app.InstallError, r"otool .*\(exit 1\)"):
            self.stage()

    def test_a_tool_that_cannot_run_is_refused_by_class(self) -> None:
        for tool in ("otool", "install_name_tool"):
            with self.subTest(tool=tool):
                self.tools.missing = {tool}
                shutil.rmtree(self.out_dir)
                self.out_dir.mkdir()
                with self.assertRaisesRegex(rl_app.InstallError, "FileNotFoundError"):
                    self.stage()

    def test_install_name_tool_that_fails_is_refused(self) -> None:
        self.tools.relink_rc = 1
        with self.assertRaisesRegex(
            rl_app.InstallError, r"install_name_tool .*\(exit 1\)"
        ):
            self.stage()
        self.assertNotIn("sign", self.tools.log)

    def test_a_failed_signature_never_shows_the_identity(self) -> None:
        self.tools.sign_rc = 1
        self.tools.sign_output = f"{_rl_app_fixtures.FAKE_IDENTITY}: invented failure"
        with self.assertRaises(rl_app.InstallError) as caught:
            self.stage()
        self.assertIn("codesign sign failed", str(caught.exception))
        self.assertNotIn(FAKE_NAME, str(caught.exception))
        self.assertNotIn(FAKE_TEAM, str(caught.exception))

    def test_a_confirm_run_that_fails_names_its_last_line(self) -> None:
        self.tools.confirm_rc = 1
        self.tools.confirm_err = (
            "Traceback (most recent call last):\n"
            "ModuleNotFoundError: No module named 'mutagen'\n"
        )
        with self.assertRaises(rl_app.InstallError) as caught:
            self.stage()
        message = str(caught.exception)
        self.assertIn("(exit 1)", message)
        self.assertIn("No module named 'mutagen'", message)

    def test_a_confirm_run_that_fails_silently_says_so(self) -> None:
        self.tools.confirm_rc = 1
        with self.assertRaisesRegex(rl_app.InstallError, "no output"):
            self.stage()

    def test_a_confirm_run_that_hangs_is_refused_by_class(self) -> None:
        self.tools.slow = {"confirm"}
        with self.assertRaisesRegex(rl_app.InstallError, "TimeoutExpired"):
            self.stage()


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
