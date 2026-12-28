"""Fakes for the relay app's build: an invented framework interpreter and its tools.

`make_interpreter` lays out an invented framework build under a temporary folder: the
launcher inside its `Resources/Python.app`, read-only as Homebrew's is, and the
framework's `Python` beside it. `FakeTools` answers otool, install_name_tool, codesign,
git and the confirm run, logging each, so no test runs a real tool or reads a real
interpreter. `write_signing_config` writes an invented identity where the relay reads it.
Every path, identity and module name is invented.

Entry point assumptions: imported only, after `_rl_fixtures`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import _rl_fixtures  # noqa: F401 - first: the tripwire, and src/ on sys.path
import rl_host

#: The invented interpreter's minor version.
VERSION: Final = "3.14"
#: An invented version-stamped folder the launcher's otool listing names.
CELLAR: Final = "/invented/Cellar/python/3.14.99"
#: What the invented launcher holds.
LAUNCHER_BYTES: Final = b"invented launcher\n"
#: An obvious fake signing identity: an invented name and team ID.
FAKE_NAME: Final = "Invented Example Person"
FAKE_TEAM: Final = "FAKETEAM00"
FAKE_IDENTITY: Final = f"Apple Development: {FAKE_NAME} ({FAKE_TEAM})"
#: The launcher's read-only mode, as Homebrew installs it.
READ_ONLY: Final = 0o555
#: git's exit and message for a folder outside every repository.
NOT_A_REPO_RC: Final = 128
NOT_A_REPO_ERR: Final = (
    "fatal: not a git repository (or any of the parent directories): .git\n"
)


def framework_line(version: str = VERSION) -> str:
    """The otool line naming the version-stamped framework the launcher loads."""
    return (
        f"\t{CELLAR}/Frameworks/Python.framework/Versions/{version}/Python "
        f"(compatibility version {version}.0, current version {version}.0)\n"
    )


def otool_listing(executable: str, lines: Sequence[str] | None = None) -> str:
    """`otool -L`'s output for `executable`: a header, then its libraries."""
    body = (
        [
            "\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/"
            "CoreFoundation (compatibility version 150.0.0, current version 1.0.0)\n",
            framework_line(),
            "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0)\n",
        ]
        if lines is None
        else list(lines)
    )
    return f"{executable}:\n" + "".join(body)


def make_interpreter(root: Path) -> rl_host.Interpreter:
    """An invented framework build under `root`, with a launcher and a framework."""
    base = root / "Frameworks" / "Python.framework" / "Versions" / VERSION
    launcher = base / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(LAUNCHER_BYTES)
    launcher.chmod(READ_ONLY)
    (base / "Python").write_bytes(b"invented framework\n")
    venv = root / "venv" / "lib" / f"python{VERSION}"
    return rl_host.Interpreter(
        base_prefix=base,
        version=VERSION,
        framework=True,
        site_packages=(venv / "site-packages", venv / "platform-packages"),
    )


def write_signing_config(home: Path, identity: str = FAKE_IDENTITY) -> Path:
    """Write `identity` to the signing setting under `home`; return its path."""
    config = home / ".config" / "swift_gate" / "signing.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'identity = "{identity}"\n', encoding="utf-8", newline="\n")
    return config


def done(
    argv: Sequence[str], code: int, out: str = "", err: str = ""
) -> subprocess.CompletedProcess[str]:
    """A finished process answering `argv` with `code`, `out` and `err`."""
    return subprocess.CompletedProcess(list(argv), code, out, err)


@dataclass
class FakeTools:
    """otool, install_name_tool, codesign, git and the confirm run, scripted and logged.

    git answers every folder as outside a repository, as a temporary home is. The confirm
    run is any argv whose first word is a path, not a tool's name.
    """

    otool_rc: int = 0
    #: The otool listing's library lines; None is the invented launcher's own.
    otool_lines: Sequence[str] | None = None
    relink_rc: int = 0
    sign_rc: int = 0
    sign_output: str = ""
    verify_rc: int = 0
    confirm_rc: int = 0
    confirm_err: str = ""
    lsregister_rc: int = 0
    #: Tools that cannot be run at all, and tools that time out.
    missing: set[str] = field(default_factory=set)
    slow: set[str] = field(default_factory=set)
    log: list[str] = field(default_factory=list)
    calls: list[list[str]] = field(default_factory=list)
    envs: list[Mapping[str, str] | None] = field(default_factory=list)
    cwds: list[Path] = field(default_factory=list)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Answer one call, logging it."""
        args = list(argv)
        self.calls.append(args)
        self.envs.append(env)
        self.cwds.append(cwd)
        tool = "confirm" if args[0].startswith("/") else args[0]
        if tool in self.missing:
            raise FileNotFoundError(args[0])
        if tool in self.slow:
            raise subprocess.TimeoutExpired(args, timeout)
        return self._answer(tool, args)

    def _answer(self, tool: str, args: list[str]) -> subprocess.CompletedProcess[str]:
        """The scripted answer of `tool`."""
        if tool == "git":
            return done(args, NOT_A_REPO_RC, err=NOT_A_REPO_ERR)
        self.log.append(self._step(tool, args))
        if tool == "otool":
            listing = otool_listing(args[-1], self.otool_lines)
            return done(args, self.otool_rc, listing if self.otool_rc == 0 else "")
        if tool == "install_name_tool":
            return done(args, self.relink_rc, err="invented relink failure\n")
        if tool == "codesign":
            return self._codesign(args)
        if tool == "lsregister":
            return done(args, self.lsregister_rc)
        return done(args, self.confirm_rc, err=self.confirm_err)

    @staticmethod
    def _step(tool: str, args: list[str]) -> str:
        """The log's name for one call: codesign's is its sign or verify."""
        if tool != "codesign":
            return tool
        return "sign" if "--sign" in args else "verify"

    def _codesign(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        """Sign or verify, answering the scripted exit and output."""
        if "--sign" in args:
            return done(args, self.sign_rc, err=self.sign_output)
        return done(args, self.verify_rc)
