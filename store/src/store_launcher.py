"""What listensmith's venv agents run: the direct form, or through Listensmith Launcher.

Why this exists
---------------
launchd keys a venv agent's launch constraint (its LWCR) on the interpreter's cdhash, so a
Homebrew interpreter upgrade kills the agent's next launch. Started through the stably
signed launcher (``[launcher, "--python", python, "--script", script, "--", *args]``,
installed under ``--profile listensmith``), it
is keyed on the launcher's signing identity instead. The store
and linernotes both build their agents from this module, as both read ``store_agent_env``,
so the decision is made once for the project.

The form is decided per checkout: the launcher form when its client is in the tree and
the launcher is healthy; a refusal, raised as the caller's own error, when it is present
but not healthy; and the direct form, byte for byte as before, when it is absent. The
launcher's client is loaded by LOCATION, never by an import statement, since an export
ships without it: only from the folder as many levels above this file as
:data:`_LAYOUT` has parts, taken when this file sits at exactly that path under it and it
holds ``.git``, with no search upward. Everything past finding it is ``launcher_client``'s.

Entry point assumptions: imported only, with the store's ``src/`` on ``sys.path``. The
one subprocess, the launcher CLI's ``locate``, runs through the caller's run seam.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Final

import store_libs  # noqa: F401 - puts launchd_agent on sys.path
import launchd_agent

#: The client's module name, and its folder under the enclosing checkout root.
_CLIENT_MODULE: Final = "launcher_client"
_CLIENT_DIR: Final = ("utilities", "stable_launcher", "src")
#: The stable_launcher profile for listensmith's own launcher app.
PROFILE: Final = "listensmith"
#: What marks a checkout's root: a folder in a primary checkout, a file in a linked worktree.
_CHECKOUT_MARKER: Final = ".git"
#: This module's path relative to the enclosing checkout root: the only layout a root is taken from.
_LAYOUT: Final = ("projects", "listensmith", "store", "src", "store_launcher.py")
#: Where this module sits; read at call time, so a test can point it into another tree.
_LOCATION = Path(__file__).resolve()
#: The platform, and this process's two prefixes (equal outside a virtual environment);
#: read at call time, so a test can stand in others.
_PLATFORM = sys.platform
_PREFIX = sys.prefix
_BASE_PREFIX = sys.base_prefix
#: The only platform the launcher exists on.
_DARWIN: Final = "darwin"

#: The client's ``LocateRun`` shape: (argv, timeout) -> (exit code, stdout, stderr).
LocateRun = Callable[[Sequence[str], float], tuple[int, str, str]]


@dataclass(frozen=True)
class AgentProgram:
    """The head of an agent's ProgramArguments: everything before the script's arguments."""

    head: tuple[str, ...]

    def arguments(self, *script_args: str) -> list[str]:
        """The whole ProgramArguments for *script_args*."""
        return [*self.head, *script_args]


def direct_program(python: str, script: Path) -> AgentProgram:
    """The direct form: *python* running *script*."""
    return AgentProgram((python, str(script)))


def _launcher_root(location: Path) -> Path | None:
    """The enclosing checkout root holding *location* at :data:`_LAYOUT`, with ``.git``; else None."""
    depth = len(_LAYOUT)
    if len(location.parts) <= depth or location.parts[-depth:] != _LAYOUT:
        return None
    root = location.parents[depth - 1]
    return root if (root / _CHECKOUT_MARKER).exists() else None


def _launcher_client() -> ModuleType | None:
    """``launcher_client`` from this module's enclosing checkout root alone, imported; or None."""
    root = _launcher_root(_LOCATION)
    if root is None:
        return None
    src = str(root.joinpath(*_CLIENT_DIR))
    if importlib.machinery.PathFinder.find_spec(_CLIENT_MODULE, [src]) is None:
        return None
    if src not in sys.path:
        sys.path.insert(0, src)
    return importlib.import_module(_CLIENT_MODULE)


def _as_locate_run(run: launchd_agent.RunCmd) -> LocateRun:
    """*run*, the caller's bounded subprocess seam, in the client's ``LocateRun`` shape."""

    def locate_run(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
        """One bounded call through the caller's seam."""
        done = run(argv, timeout)
        return done.returncode, done.stdout, done.stderr

    return locate_run


def agent_program(
    python: str,
    script: Path,
    run: launchd_agent.RunCmd,
    refused: Callable[[str], Exception],
) -> AgentProgram:
    """The program the agents for *script* (already resolved) run, after one ``locate``.

    The direct form names *python* unchanged. The launcher form names the virtual
    environment's ``bin/python`` instead (``launcher_client.venv_python``), the spelling
    the launcher's allowlist holds. A launcher present but not healthy raises
    ``refused(<the client's refusal>)``, so the caller prints it as its own error.
    """
    direct = direct_program(python, script)
    client = _launcher_client() if _PLATFORM == _DARWIN else None
    if client is None:
        return direct
    interpreter = client.venv_python(python, _PREFIX, _BASE_PREFIX)
    try:
        head = client.launcher_program(
            str(script),
            (),
            run=_as_locate_run(run),
            python=interpreter,
            platform=_PLATFORM,
            profile=PROFILE,
        )
    except client.LauncherRefused as error:
        raise refused(str(error)) from error
    return direct if head is None else AgentProgram(tuple(str(part) for part in head))
