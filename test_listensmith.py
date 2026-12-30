"""The listensmith dispatcher: forward to the role, return its exit code.

The in-process cases replace the role loader with a fake, so no role runs. The help case
runs each role's entry file with `--help` only, alone and through the dispatcher, each in
a child interpreter with a temporary HOME.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import runpy
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import listensmith

_HERE = Path(__file__).resolve().parent
# The tree-killing runner, found the way the dispatcher finds its own libraries.
sys.path.append(
    str(
        listensmith.store_libs.root_library(
            "bounded_run", Path(listensmith.store_libs.__file__).resolve()
        )
    )
)
import bounded_run  # noqa: E402 - import follows the sys.path line above

# The contract, which holds the command name every role prints.
sys.path.append(str(_HERE / "contract"))
import contract  # noqa: E402 - import follows the sys.path line above

#: How long one `--help` child may take before the test fails.
_HELP_TIMEOUT_S = 60


def fake_main(
    seen: list[tuple[list[str], str | None]], code: int
) -> listensmith.ToolMain:
    """A role main that records its arguments and program name and returns `code`."""

    def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
        seen.append((list(argv or ()), prog))
        return code

    return main


class DispatchTest(unittest.TestCase):
    """The role picks the tool; everything after it reaches that tool untouched."""

    def test_arguments_and_the_exit_code_pass_through(self) -> None:
        seen: list[tuple[list[str], str | None]] = []
        with mock.patch.object(
            listensmith, "_load_main", return_value=fake_main(seen, 3)
        ):
            code = listensmith.main(["store", "import", "--path", "x", "--help"])
        self.assertEqual(code, 3)
        self.assertEqual(
            seen, [(["import", "--path", "x", "--help"], "python listensmith.py store")]
        )

    def test_no_argv_reads_the_command_line(self) -> None:
        seen: list[tuple[list[str], str | None]] = []
        with (
            mock.patch.object(sys, "argv", ["listensmith.py", "store", "status"]),
            mock.patch.object(
                listensmith, "_load_main", return_value=fake_main(seen, 0)
            ),
            mock.patch.object(listensmith.stdio_utf8, "force_utf8_streams"),
        ):
            self.assertEqual(listensmith.main(), 0)
        self.assertEqual(seen, [(["status"], "python listensmith.py store")])

    def test_an_unknown_role_exits_2_listing_the_roles(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            listensmith.main(["invented-role"])
        self.assertEqual(stop.exception.code, 2)
        for name in listensmith.COMMANDS:
            self.assertIn(name, err.getvalue())

    def test_version_prints_the_contracts_project_version(self) -> None:
        out = io.StringIO()
        with (
            mock.patch.object(contract, "project_version", return_value="9.9.9-reader"),
            contextlib.redirect_stdout(out),
            self.assertRaises(SystemExit) as stop,
        ):
            listensmith.main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(out.getvalue(), "python listensmith.py 9.9.9-reader\n")


class BootstrapTest(unittest.TestCase):
    """The dispatcher's libraries come from the store's one library lookup."""

    def test_each_library_comes_from_the_stores_lookup(self) -> None:
        with (
            mock.patch.object(sys, "path", list(sys.path)),
            mock.patch.object(
                listensmith.store_libs,
                "root_library",
                side_effect=lambda name, _: Path("seen") / name,
            ),
        ):
            runpy.run_path(str(_HERE / "listensmith.py"))
            on_path = list(sys.path)
        for name in listensmith._LIBRARIES:
            with self.subTest(library=name):
                self.assertIn(str(Path("seen") / name), on_path)


class LoadTest(unittest.TestCase):
    """The loader imports the role's entry module and hands back its main."""

    def test_the_store_role_loads_store_main(self) -> None:
        loaded = listensmith._load_main("store")
        self.assertIs(sys.modules["store"].main, loaded)
        listensmith._load_main("store")
        self.assertEqual(sys.path.count(str(_HERE / "store")), 1)

    def test_the_monitor_role_loads_monitor_main(self) -> None:
        self.assertEqual(listensmith.COMMANDS["monitor"], "monitor")
        loaded = listensmith._load_main("monitor")
        self.assertIs(sys.modules["monitor"].main, loaded)
        self.assertIn("menu-bar", listensmith._SUMMARIES["monitor"])

    def test_the_windows_role_loads_windows_main(self) -> None:
        self.assertEqual(listensmith.COMMANDS["windows"], "windows_adapter")
        loaded = listensmith._load_main("windows")
        self.assertIs(sys.modules["windows_adapter"].main, loaded)
        self.assertIn("Windows", listensmith._SUMMARIES["windows"])

    def test_the_podcasts_role_loads_podcasts_main(self) -> None:
        self.assertEqual(listensmith.COMMANDS["podcasts"], "podcasts_adapter")
        loaded = listensmith._load_main("podcasts")
        self.assertIs(sys.modules["podcasts_adapter"].main, loaded)
        self.assertIn("Podcasts", listensmith._SUMMARIES["podcasts"])

    def test_the_apple_music_role_loads_apple_music_main(self) -> None:
        self.assertEqual(listensmith.COMMANDS["apple-music"], "apple_music_adapter")
        loaded = listensmith._load_main("apple-music")
        self.assertIs(sys.modules["apple_music_adapter"].main, loaded)
        self.assertIn("Apple Music", listensmith._SUMMARIES["apple-music"])


def _words(text: str) -> str:
    """`text` with every run of whitespace collapsed to one space."""
    return " ".join(text.split())


def _help(args: list[str], home: str) -> str:
    """A child's `--help` output, run with a temporary HOME; fails on a nonzero exit."""
    done = bounded_run.run_bounded(
        [sys.executable, "-I", *args],
        timeout=_HELP_TIMEOUT_S,
        env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    if done.returncode != 0:
        raise AssertionError(f"{args} exited {done.returncode}: {done.stderr}")
    return done.stdout


class HelpTest(unittest.TestCase):
    """Each role's help through the dispatcher is its own, the program name aside."""

    def test_each_roles_help_matches_its_scripts_own(self) -> None:
        for role, folder in listensmith.COMMANDS.items():
            with self.subTest(role=role), tempfile.TemporaryDirectory() as home:
                via = _help([str(_HERE / "listensmith.py"), role, "--help"], home)
                alone = _help([str(_HERE / folder / f"{folder}.py"), "--help"], home)
                usage = f"usage: python listensmith.py {role}"
                self.assertIn(usage, via)
                self.assertEqual(
                    _words(via.replace(usage, "usage: <prog>", 1)),
                    _words(alone.replace(f"usage: {folder}.py", "usage: <prog>", 1)),
                )

    def test_the_top_help_names_every_role_and_its_prerequisites(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            top = _help([str(_HERE / "listensmith.py"), "--help"], home)
        self.assertIn("Prerequisites:", top)
        for role in listensmith.COMMANDS:
            self.assertIn(role, top)

    def test_the_top_help_names_the_command_a_reader_can_run(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            top = _help([str(_HERE / "listensmith.py"), "--help"], home)
        self.assertTrue(top.startswith("usage: python listensmith.py "), top)
        self.assertIn("Run `python listensmith.py ROLE --help`", _words(top))

    def test_the_store_summary_names_every_store_command(self) -> None:
        # Read from the store's own help, so a command added there fails here until the
        # dispatcher's one-line summary names it too.
        with tempfile.TemporaryDirectory() as home:
            alone = _help([str(_HERE / "store" / "store.py"), "--help"], home)
        commands = re.findall(r"^ {4}(\w+) ", alone, flags=re.MULTILINE)
        self.assertIn("uninstall", commands)
        summary = listensmith._SUMMARIES["store"]
        for command in commands:
            with self.subTest(command=command):
                self.assertRegex(summary, rf"\b{command}\b")


class CommandNameTest(unittest.TestCase):
    """The roles print the dispatcher's command from the contract's one constant."""

    def test_the_contract_names_this_dispatcher(self) -> None:
        self.assertEqual(listensmith._PROG, contract.DISPATCHER_COMMAND)


if __name__ == "__main__":  # pragma: no cover - the suite's own entry point
    unittest.main()
