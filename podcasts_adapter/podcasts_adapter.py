"""Listensmith Apple Podcasts adapter CLI: build, install, uninstall, and status.

Runs as ``python listensmith.py podcasts <command>`` or standalone as
``podcasts_adapter.py <command>``. Manages the signed macOS ``Listensmith Podcasts.app``
bundle in ``~/Applications``, its launchd user agent ``local.listensmith.podcasts``, its
configuration in ``~/.config/listensmith/podcasts.json``, and its runtime health snapshot
in ``~/Library/Application Support/listensmith/podcasts/state/status.json``.

All shared libraries (``stdio_utf8``, ``help_formatter``, ``atomic_write``,
``launchd_agent``, and ``signed_app``) are located at runtime via
``store/src/store_libs.py`` so no absolute paths are hardcoded.

Entry point assumptions: run as a script, or imported for ``main`` by ``listensmith.py``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TypeAlias

_HERE: Final = Path(__file__).resolve().parent
#: Private helpers folder beside this entry script.
SRC_DIR: Final = _HERE / "src"
#: Shared libraries located through the project's single ``store_libs`` lookup.
_LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "launchd_agent",
    "signed_app",
)

sys.path.insert(0, str(SRC_DIR))
sys.path.append(str(_HERE.parent / "store" / "src"))
import store_libs  # noqa: E402 - import follows the sys.path bootstrap above

sys.path += [
    str(folder) for folder in store_libs.library_folders(_LIBRARIES, SRC_DIR / "_")
]

import help_formatter  # noqa: E402 - on sys.path after store_libs lookup
import launchd_agent  # noqa: E402 - on sys.path after store_libs lookup
import signed_app  # noqa: E402, F401 - puts signed_app/src and swgate_signing on sys.path
import stdio_utf8  # noqa: E402 - on sys.path after store_libs lookup
import app_bundle  # noqa: E402 - on sys.path once signed_app is imported
import app_host  # noqa: E402 - on sys.path once signed_app is imported
import pc_ops  # noqa: E402 - on sys.path via SRC_DIR above

# Re-exported constants and types for callers and tests.
AdapterOps = pc_ops.AdapterOps
AdapterPaths = pc_ops.AdapterPaths
BUNDLE_INFO = pc_ops.BUNDLE_INFO
DEFAULT_OPS = pc_ops.DEFAULT_OPS
DEFAULT_RELAY_PORT = pc_ops.DEFAULT_RELAY_PORT
DEFAULT_STORE_PORT = pc_ops.DEFAULT_STORE_PORT

#: Parser epilog documenting prerequisites and exit codes.
_EPILOG: Final = (
    "Prerequisites: Python 3.12+ and macOS 14 or later. build and install need the "
    "Swift toolchain and icon rendering tools (Inkscape, sips, and iconutil) unless a "
    "prebuilt AppIcon.icns sits beside the SVG; build --sign and install also need "
    "codesign and a signing identity in ~/.config/swift_gate/signing.toml outside every "
    "checkout. Run install from the main checkout, never a linked git worktree. Grant "
    "Full Disk Access to ~/Applications/Listensmith Podcasts.app so it can read Apple "
    "Podcasts' MTLibrary.sqlite. Exit codes: 0 done or status healthy; 1 build, sign, "
    "launchd, file-system, or status degraded/unreadable failure; 2 refused, invalid "
    "arguments, or status file not found."
)

#: Exceptions mapped to exit 1 (operational failure) and exit 2 (refusal).
_FAILURES: Final = (app_bundle.BuildFailed, launchd_agent.LaunchdError, OSError)
_REFUSALS: Final = (app_bundle.Refused,)

Handler: TypeAlias = Callable[
    [argparse.Namespace, app_host.Host, pc_ops.AdapterPaths, pc_ops.AdapterOps], int
]
_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def real_host() -> app_host.Host:  # pragma: no cover - real host seam
    """Return this process's host with this file as the entry script."""
    return app_host.real_host(Path(__file__).resolve(), fstab=None)


def run_build(
    args: argparse.Namespace,
    host: app_host.Host,
    paths: pc_ops.AdapterPaths,
    ops: pc_ops.AdapterOps,
) -> int:
    """Build ``Listensmith Podcasts.app`` in ``--out``, signing when ``--sign`` is set."""
    bundle = pc_ops.build_bundle(host, paths, args.out, sign=args.sign, ops=ops)
    kind = "signed" if args.sign else "unsigned"
    print(f"built {kind} bundle: {bundle}", file=host.out)
    return pc_ops.EXIT_OK


def run_install(
    args: argparse.Namespace,
    host: app_host.Host,
    paths: pc_ops.AdapterPaths,
    ops: pc_ops.AdapterOps,
) -> int:
    """Build, sign, install the app and config, and load the launchd user agent."""
    return pc_ops.install_adapter(
        host,
        paths,
        store_port=args.store_port,
        relay_port=args.relay_port,
        ops=ops,
    )


def run_uninstall(
    _args: argparse.Namespace,
    host: app_host.Host,
    paths: pc_ops.AdapterPaths,
    ops: pc_ops.AdapterOps,
) -> int:
    """Unload the launchd agent and remove the app bundle; preserve data and config."""
    return pc_ops.uninstall_adapter(host, paths, ops=ops)


def run_status(
    args: argparse.Namespace,
    host: app_host.Host,
    paths: pc_ops.AdapterPaths,
    _ops: pc_ops.AdapterOps,
) -> int:
    """Read ``status.json`` and print human-readable or ``--json`` output."""
    return pc_ops.report_status(host, paths, as_json=args.json)


def _subparser(
    commands: _Commands, name: str, summary: str, handler: Handler
) -> argparse.ArgumentParser:
    """Register one subcommand with the shared epilog and help formatter."""
    parser: argparse.ArgumentParser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=_EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.set_defaults(handler=handler)
    return parser


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """Build the CLI parser, named ``prog`` (defaults to ``argv[0]``'s basename)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description=(
            "listensmith podcasts: build, install, uninstall, and check the "
            "macOS Apple Podcasts adapter."
        ),
        epilog=_EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    build = _subparser(
        commands,
        "build",
        "build Listensmith Podcasts.app in --out, optionally signing it",
        run_build,
    )
    build.add_argument(
        "--out",
        type=Path,
        required=True,
        metavar="DIR",
        help="folder to assemble Listensmith Podcasts.app in",
    )
    build.add_argument(
        "--sign",
        action="store_true",
        help="sign the bundle with the configured signing identity and verify it",
    )

    install = _subparser(
        commands,
        "install",
        "build, sign, and install the app, config, and launchd user agent",
        run_install,
    )
    install.add_argument(
        "--store-port",
        type=int,
        default=pc_ops.DEFAULT_STORE_PORT,
        metavar="PORT",
        help="loopback TCP port of the Listensmith store (1-65535)",
    )
    install.add_argument(
        "--relay-port",
        type=int,
        default=pc_ops.DEFAULT_RELAY_PORT,
        metavar="PORT",
        help="loopback TCP port of the Listensmith relay (1-65535)",
    )

    _subparser(
        commands,
        "uninstall",
        "unload the launchd agent and remove the app; keep data, config, and token",
        run_uninstall,
    )

    status = _subparser(
        commands,
        "status",
        "report the adapter's health from state/status.json",
        run_status,
    )
    status.add_argument(
        "--json",
        action="store_true",
        help="print the status as one JSON object",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: app_host.Host | None = None,
    ops: pc_ops.AdapterOps = pc_ops.DEFAULT_OPS,
) -> int:
    """Run one subcommand and return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser(prog).parse_args(argv)
    active_host = host if host is not None else real_host()
    paths = pc_ops.AdapterPaths.for_home(active_host.home)
    try:
        code: int = args.handler(args, active_host, paths, ops)
    except _REFUSALS as error:
        print(f"ERROR: {error}", file=active_host.err)
        return pc_ops.EXIT_REFUSED
    except _FAILURES as error:
        print(f"ERROR: {error}", file=active_host.err)
        return pc_ops.EXIT_FAILED
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
