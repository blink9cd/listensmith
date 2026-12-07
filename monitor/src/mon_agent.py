"""`install`: the files the Monitor's settings name, then the kit's install.

`install` first names the files `settings.json` holds and refuses when one is missing:
the interpreter it runs under (an absolute path, kept as launched and never resolved),
the dispatcher `listensmith.py` in the folder above this tool's, and the scrobbler's
script, the one `--scrobbler` names and never one searched for above this tool, since a
search above the clone could take a same-named script planted outside it; with none
named, it says so in one line and goes on. It then hands the kit's
`mk_agent.install_app` the package, the settings' bytes, the agent's environment
(`store_agent_env`'s answer), the stopped note, and `mon_bundle.OPTIONS`; the kit
refuses a linked worktree, a missing identity, and a link in the settings file's place,
then builds, stages, swaps, writes, loads, and confirms the app runs, as
``menubar_kit.md`` says. Uninstall is the kit's `mk_agent.uninstall_app`.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the store's
`src/`, the kit's `src/`, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import mk_agent
import mon_bundle
import mon_layout
import store_agent_env
import store_config
from app_host import Host
from mk_layout import Layout
from mon_bundle import Refused

#: The dispatcher's file name, in the folder above this tool's.
_DISPATCHER: Final = "listensmith.py"
#: What a failure after the old agent was stopped adds to its ERROR line.
STOPPED_NOTE: Final = (
    "the Monitor is stopped until the next login or a re-run of install"
)


@dataclass(frozen=True)
class _Named:
    """The files the settings name, each checked to exist; no scrobbler is None."""

    python: Path
    listensmith: Path
    scrobbler: Path | None


def _scrobbler_file(named: Path | None) -> Path | None:
    """`named`, made absolute, once it is a file; None when nothing is named."""
    if named is None:
        return None
    if not named.is_file():
        raise Refused(f"--scrobbler {named} is not a file")
    return named.absolute()


def _named_files(host: Host, python: str, scrobbler: Path | None) -> _Named:
    """The interpreter and the scripts the settings name; Refused when one is missing."""
    interpreter = Path(python)
    if not interpreter.is_absolute() or not interpreter.is_file():
        raise Refused(
            f"the interpreter this command runs under ({python or 'unnamed'}) is not an "
            "absolute path to a file; run install with a named interpreter"
        )
    dispatcher = host.script.parent.parent / _DISPATCHER
    if not dispatcher.is_file():
        raise Refused(f"no {_DISPATCHER} beside this tool's folder, at {dispatcher}")
    return _Named(interpreter, dispatcher, _scrobbler_file(scrobbler))


def _settings_bytes(host: Host, named: _Named) -> bytes:  # pragma: only-on posix
    """settings.json's bytes: indented JSON ending in a newline, in UTF-8.

    The relay's port is the one its own config names (`store_config.relay_port`, the
    reader the store shares), else the contract's default.
    """
    document = mon_layout.settings_document(
        python=named.python,
        listensmith=named.listensmith,
        scrobbler=named.scrobbler,
        relay_port=store_config.relay_port(host.home),
    )
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def _install_through_kit(
    host: Host, layout: Layout, named: _Named
) -> int:  # pragma: only-on posix
    """Hand the checked install arguments to menubar_kit's POSIX install."""
    if named.scrobbler is None:
        print(
            "no scrobbler: --scrobbler named none, so the Monitor shows no Scrobbler "
            "row; pass --scrobbler with the scrobbler's scrobbler.py if you run it",
            file=host.out,
        )
    request = mk_agent.AppInstall(
        settings=_settings_bytes(host, named),
        environment=store_agent_env.agent_environment(host.home, host.fstab),
        stopped_note=STOPPED_NOTE,
        bundle=mon_bundle.OPTIONS,
    )
    return mk_agent.install_app(host, layout, mon_bundle.app_package(host), request)


def install(
    host: Host, layout: Layout, *, python: str, scrobbler: Path | None = None
) -> int:
    """Install the app, its settings, and its agent under `python`; 0 once the app runs.

    `scrobbler` is the scrobbler's script `--scrobbler` names; None installs without one.
    """
    named = _named_files(host, python, scrobbler)
    return _install_through_kit(host, layout, named)  # pragma: only-on posix
