"""`store_launcher`: the loader's refusals, all three selection branches, and both installs.

The loader looks for `launcher_client` at one root only, so the cases plant a temporary
launcher-layout checkout (`_store_launcher_tree`) and point the seam into it; `locate` is
answered by a fake run seam, so nothing reaches the real launcher CLI or launchd.
"""

from __future__ import annotations

import dataclasses
import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import _store_launcher_tree as tree  # noqa: E402
import os_schedule_gen  # noqa: E402 - on sys.path once the fixtures are imported
import store_agents  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_launcher  # noqa: E402 - on sys.path once the fixtures are imported
import store_token  # noqa: E402 - on sys.path once the fixtures are imported


def launcher_head(python: str, script: Path) -> list[str]:
    """The launcher form of `python` running `script`, before the script's arguments."""
    return [tree.FIXTURE_LAUNCHER, "--python", python, "--script", str(script), "--"]


class LauncherCase(unittest.TestCase):
    """A kit whose run seam answers `locate`."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.locate = tree.LocateRun(self.kit.git.run)
        self.host = dataclasses.replace(self.kit.host, run=self.locate.run)

    def program(self) -> store_launcher.AgentProgram:
        """The program the kit's host gets, refused as the store's InstallError."""
        return store_agents.agent_program(self.host)


class LoaderRefusalTests(LauncherCase):
    """Each way the loader finds no client gives the direct form and asks nothing."""

    def assert_direct(self) -> None:
        """The kit's direct form, with no `locate` asked and no client imported."""
        direct = [kits.PYTHON, str(self.host.script)]
        self.assertEqual(self.program().arguments(), direct)
        self.assertEqual(self.locate.calls, [])
        self.assertNotIn(tree.CLIENT_MODULE, sys.modules)

    def test_a_location_off_the_layout_is_direct(self) -> None:
        tree.plant_tree(self, layout=("elsewhere", "store", "src", "store_launcher.py"))
        self.assert_direct()

    def test_a_location_shorter_than_the_layout_is_direct(self) -> None:
        tree.plant_tree(self)
        self.enterContext(
            mock.patch.object(store_launcher, "_LOCATION", Path("/store_launcher.py"))
        )
        self.assert_direct()

    def test_a_root_without_git_is_direct(self) -> None:
        tree.plant_tree(self, with_git=False)
        self.assert_direct()

    def test_a_root_without_the_client_file_is_direct(self) -> None:
        tree.plant_tree(self, client=None)
        self.assert_direct()

    def test_off_macos_is_direct_before_any_import(self) -> None:
        tree.plant_tree(self)
        self.enterContext(mock.patch.object(store_launcher, "_PLATFORM", "linux"))
        self.assert_direct()


class SelectionTests(LauncherCase):
    """Selection with a client found: the launcher form, a refusal, or the direct form."""

    def test_a_healthy_launcher_gives_the_launcher_form(self) -> None:
        tree.plant_tree(self)
        program = self.program()
        head = launcher_head(kits.PYTHON, self.host.script)
        self.assertEqual(program.arguments("serve"), [*head, "serve"])
        self.assertEqual(len(self.locate.calls), 1)
        located = self.locate.calls[0]
        self.assertEqual(located[2:5], ["--profile", store_launcher.PROFILE, "locate"])
        self.assertEqual(
            located[-4:], ["--python", kits.PYTHON, "--script", str(self.host.script)]
        )

    def test_a_venv_registers_its_own_bin_python(self) -> None:
        tree.plant_tree(self)
        self.enterContext(mock.patch.object(store_launcher, "_PREFIX", "/fixture/venv"))
        self.enterContext(
            mock.patch.object(store_launcher, "_BASE_PREFIX", "/fixture/base")
        )
        head = launcher_head(
            str(Path("/fixture/venv") / "bin" / "python"), self.host.script
        )
        self.assertEqual(self.program().arguments(), head)

    def test_the_client_loads_once_on_sys_path_across_calls(self) -> None:
        root = tree.plant_tree(self)
        self.program()
        self.program()
        src = str(root.joinpath(*tree.CLIENT_DIR))
        self.assertEqual(sys.path.count(src), 1)

    def test_a_client_without_its_cli_gives_the_direct_form(self) -> None:
        tree.plant_tree(self, with_cli=False)
        self.assertEqual(
            self.program().arguments(), [kits.PYTHON, str(self.host.script)]
        )
        self.assertEqual(self.locate.calls, [])

    def test_an_unhealthy_launcher_is_refused_as_the_callers_error(self) -> None:
        tree.plant_tree(self)
        self.locate.answer = tree.UNHEALTHY
        with self.assertRaises(store_agents.InstallError) as caught:
            self.program()
        why = "ERROR: the installed bundle's signature does not verify"
        self.assertEqual(str(caught.exception), f"stub refusal ({why})")
        self.assertIsNotNone(caught.exception.__cause__)


class RealClientTests(LauncherCase):
    """The seam against a copy of this tree's own client: the interface it really has."""

    def setUp(self) -> None:
        super().setUp()
        source = tree.real_client_source()
        if source is None:  # pragma: no cover - reached only in an export
            self.skipTest(tree.NO_REAL_CLIENT)
        tree.plant_tree(self, client=source)

    def test_a_client_without_its_cli_gives_the_direct_form(self) -> None:
        source = tree.real_client_source()
        tree.plant_tree(self, client=source, with_cli=False)
        direct = [kits.PYTHON, str(self.host.script)]
        self.assertEqual(self.program().arguments(), direct)
        self.assertEqual(self.locate.calls, [])

    def test_a_healthy_locate_gives_the_launcher_form(self) -> None:
        head = launcher_head(kits.PYTHON, self.host.script)
        self.assertEqual(self.program().arguments("watch"), [*head, "watch"])
        self.assertEqual(
            self.locate.calls[0][2:5],
            ["--profile", store_launcher.PROFILE, "locate"],
        )

    def test_an_unhealthy_locate_names_the_reinstall(self) -> None:
        self.locate.answer = tree.UNHEALTHY
        with self.assertRaisesRegex(
            store_agents.InstallError, "present but not healthy"
        ) as caught:
            self.program()
        self.assertTrue(
            str(caught.exception).endswith(
                "stable_launcher.py --profile listensmith install"
            )
        )

    def test_an_allowlist_refusal_names_the_rerun(self) -> None:
        self.locate.answer = tree.NOT_ALLOWED
        with self.assertRaisesRegex(store_agents.InstallError, "re-run with") as caught:
            self.program()
        self.assertIn("not in the launcher's allowlist", str(caught.exception))


def monorepo_client() -> Path | None:
    """This tree's launcher_client.py found by a plain upward walk, not by the seam; or None.

    Independent of the seam on purpose: a loader moved off its `_LAYOUT` finds no client,
    so a check asked through it would skip rather than fail.
    """
    here = Path(__file__).resolve()
    for folder in here.parents:
        candidate = folder.joinpath(*tree.CLIENT_DIR, f"{tree.CLIENT_MODULE}.py")
        if candidate.is_file():
            return candidate
    return None  # pragma: no cover - reached only in an export


class LayoutTests(unittest.TestCase):
    """Where a client is reachable, the loader sits exactly at its declared layout."""

    def test_the_loader_sits_at_its_layout(self) -> None:
        if monorepo_client() is None:  # pragma: no cover - reached only in an export
            self.skipTest(tree.NO_REAL_CLIENT)
        layout = store_launcher._LAYOUT
        parts = Path(store_launcher.__file__).resolve().parts
        self.assertEqual(parts[-len(layout) :], layout)


class DirectFormTests(unittest.TestCase):
    """With no launcher the plists are byte-identical to the ones built before item 312."""

    def test_the_export_plist_is_the_former_bytes_plus_its_app(self) -> None:
        kit = kits.make_kit(self)
        config = kits.default_config(kit)
        host = kit.host
        schedule = os_schedule_gen.parse_daily_time(config.export_time)
        assert schedule is not None
        former = os_schedule_gen.build_launchd_plist(
            schedule,
            host.python,
            str(host.script),
            store_config.state_dir(config),
            store_agents.PATH_VALUE,
            label=store_agents.EXPORT_LABEL,
            args=("export", "--if-due"),
            run_at_load=True,
            working_directory=host.script.parent.as_posix(),
            log_paths=store_agents.log_paths(config, "export"),
            apps=(store_agents.APP_BUNDLE_ID,),
        )
        program = store_agents.agent_program(host)
        self.assertEqual(store_agents.export_plist(host, config, program), former)


class InstallFormTests(LauncherCase):
    """Install through `store.main`: one `locate`, both agents in one form, or nothing."""

    def install(self) -> cli.Ran:
        """Run install on the launcher-answering host."""
        kit = dataclasses.replace(self.kit, host=self.host)
        destination = self.kit.home / "exports"
        return cli.run_cli(kit, "install", "--export-destination", str(destination))

    def program_arguments(self, label: str) -> object:
        """The installed plist's ProgramArguments for `label`."""
        path = store_agents.plist_path(self.kit.home, label)
        return plistlib.loads(path.read_bytes())["ProgramArguments"]

    def test_both_agents_run_through_the_launcher_after_one_locate(self) -> None:
        tree.plant_tree(self)
        ran = self.install()
        self.assertEqual(ran.code, 0, ran.err)
        head = launcher_head(kits.PYTHON, self.host.script)
        self.assertEqual(
            self.program_arguments(store_agents.SERVER_LABEL), [*head, "serve"]
        )
        export = self.program_arguments(store_agents.EXPORT_LABEL)
        self.assertEqual(export, [*head, "export", "--if-due"])
        self.assertEqual(len(self.locate.calls), 1)

    def test_an_unhealthy_launcher_exits_2_and_writes_and_loads_nothing(self) -> None:
        tree.plant_tree(self)
        self.locate.answer = tree.UNHEALTHY
        ran = self.install()
        self.assertEqual(ran.code, 2)
        why = "ERROR: the installed bundle's signature does not verify"
        self.assertEqual(ran.err, f"ERROR: stub refusal ({why})\n")
        self.assertFalse(store_config.config_path(self.kit.home).exists())
        self.assertFalse(store_token.token_path(self.kit.home).exists())
        self.assertFalse((self.kit.home / "exports").exists())
        self.assertEqual(self.kit.launchd.calls, [])
        for label in (store_agents.SERVER_LABEL, store_agents.EXPORT_LABEL):
            self.assertFalse(store_agents.plist_path(self.kit.home, label).exists())

    def test_no_launcher_installs_the_direct_form(self) -> None:
        ran = self.install()
        self.assertEqual(ran.code, 0, ran.err)
        script = str(self.host.script)
        server = self.program_arguments(store_agents.SERVER_LABEL)
        self.assertEqual(server, [kits.PYTHON, script, "serve"])
        self.assertEqual(self.locate.calls, [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
