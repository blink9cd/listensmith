"""What each of the relay's commands does, given a `Host` and its parsed options.

`relay.py` builds the parser and calls one of these; each returns its exit code. A
refusal the modules raise (a `RelayConfigError`, `InstallError`, `TokenError`,
`ConfigError` or `LaunchdError`) is left to `relay.main`, which prints it as one `ERROR:`
line, the home folder written as `$HOME`, and exits 2.

`serve` reads the config (exit 2, saying so, when there is none), the token the
scrobbler and the relay share, the live page's files (exit 2, its own `ERROR:` line,
when one cannot be read), and the contract's `stale_after_seconds` and
`end_tolerance_seconds`; builds the feed, the
track table (with the saved lyrics nudges, `rl_offsets`, read once here), the hub and
the relay, its fetch worker on the fetcher it is handed (none
with `--no-fetch`, so nothing leaves the Mac); opens the server through
`rl_serving.open_server`, dual-stack on every interface unless `--bind`, else the
config's `bind`, names one address; and serves until SIGTERM or SIGINT, when `Relay.close` ends the streams and the
fetch worker. The track table and the fetch worker log a problem by class only
(`rl_serving.problem_logger`), on stderr with the request lines, as the store's server
logs.

Entry point assumptions: imported by `relay.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import errno
import json
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol, TextIO

import rl_agents
import rl_app
import rl_config
import rl_credits
import rl_health
import rl_libs  # noqa: F401 - puts the store, the contract and linernotes on sys.path
import rl_offsets
import rl_resources
import rl_server
import rl_serving
import rl_status
import rl_win_agent
from ln_http import Fetcher
from rl_events import Hub
from rl_feed import Feed
from rl_host import Host
from rl_offsets import OffsetTable
from rl_relay import Relay, start_relay
from rl_tracks import Tracks

import contract
import ln_host
import ln_paths
import store_report
import store_token

#: Exit codes shared by every command.
EXIT_OK: Final = 0
EXIT_CANNOT: Final = 2
#: The live page's folder: `live/` in the listensmith project, two levels above `src/`.
LIVE_DIR: Final = Path(__file__).resolve().parents[2] / "live"

Command = Callable[[Host, argparse.Namespace], int]


class BuildServer(Protocol):
    """`rl_server.make_server`'s shape, which a test replaces."""

    def __call__(
        self,
        *,
        port: int,
        bind: str,
        token: str,
        relay: Relay,
        local_name: str | None,
        static: dict[str, tuple[bytes, str]],
        log: TextIO,
        health: rl_health.StatusBoard,
    ) -> rl_server.RelayServer:
        """Bind `bind` on `port`, serving the page's `static` files."""


class ServeLoop(Protocol):
    """`rl_server.serve_until_stopped`'s shape, which a test replaces."""

    def __call__(
        self, server: rl_server.RelayServer, relay: Relay, /, *, out: TextIO
    ) -> int:
        """Serve until stopped; the exit code."""


def say(host: Host, line: str) -> None:  # pragma: only-on posix
    """Print one line on the host's stdout."""
    print(line, file=host.out)


def shown_path(host: Host, path: Path) -> str:  # pragma: only-on posix
    """`path` as printed: the home folder written as `$HOME`."""
    return store_report.redact_home(str(path), host.home)


def complain(host: Host, line: str) -> None:  # pragma: only-on posix
    """Print one `ERROR:` line on the host's stderr, the home folder written as `$HOME`."""
    print(f"ERROR: {store_report.redact_home(line, host.home)}", file=host.err)


def error_kind(error: OSError) -> str:  # pragma: only-on posix
    """`error`'s class and errno name, never its message, which may carry a path."""
    code = errno.errorcode.get(error.errno or 0, "no errno")
    return f"{type(error).__name__}, {code}"


def build_relay(  # pragma: only-on posix
    host: Host, config: rl_config.RelayConfig, fetch: Fetcher | None
) -> Relay:
    """The relay for `config`; with a fetcher, its fetch worker is started too."""
    problems = rl_serving.problem_logger(host.err)
    feed = Feed(
        stale_after_s=contract.load_defaults().stale_after_seconds,
        idle_after_s=config.idle_after_s,
    )
    tracks = Tracks(
        roots=config.roots,
        ln_paths=ln_paths.paths_for(host.home),
        on_problem=problems,
        hide=rl_credits.compile_patterns(config.hide_lyric_lines),
        offsets=OffsetTable(rl_offsets.table_path(host.home), on_problem=problems),
    )
    hub = Hub()
    tolerance = contract.load_end_tolerance()
    if fetch is None:
        return Relay(
            feed=feed,
            tracks=tracks,
            hub=hub,
            worker=None,
            clock=host.clock,
            end_tolerance_s=tolerance,
        )
    return start_relay(
        feed=feed,
        tracks=tracks,
        hub=hub,
        clock=host.clock,
        end_tolerance_s=tolerance,
        home=host.home,
        fetch=fetch,
        on_problem=problems,
    )


def serve(  # pragma: only-on posix
    host: Host,
    *,
    bind: str | None,
    fetch: Fetcher | None,
    build: BuildServer = rl_server.make_server,
    loop: ServeLoop = rl_server.serve_until_stopped,
    has_ipv6: bool = socket.has_ipv6,
) -> int:
    """Serve the relay the config describes until a signal; 2 when it cannot start.

    `bind` None listens where the config's `bind` says, as the agent's `serve` does.
    """
    loaded = rl_config.load_config(host.home, host.run)
    config = rl_config.default_serve_config() if loaded is None else loaded
    token = store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    try:
        static = rl_resources.load_static(LIVE_DIR, rl_resources.STATIC_FILES)
    except OSError as error:
        complain(host, f"the live page's files cannot be read: {error_kind(error)}")
        return EXIT_CANNOT
    relay = build_relay(host, config, fetch)
    # Each piece asked through this interpreter: under the agent, Listensmith Relay.app,
    # whose PYTHONPATH each command inherits.
    commands = rl_health.status_commands(sys.executable, scrobbler=config.scrobbler)
    health = rl_health.StatusBoard(commands=commands, clock=host.clock)

    def bound(address: str) -> rl_server.RelayServer:
        return build(
            port=config.port,
            bind=address,
            token=token,
            relay=relay,
            local_name=config.local_name,
            static=static,
            log=host.err,
            health=health,
        )

    try:
        address = config.bind if bind is None else bind
        server = rl_serving.open_server(bound, address, host.err, has_ipv6=has_ipv6)
    except OSError as error:
        complain(
            host,
            f"the relay cannot listen on port {config.port} ({error_kind(error)})",
        )
        relay.close()
        return EXIT_CANNOT
    return loop(server, relay, out=host.out)


def run_serve(host: Host, args: argparse.Namespace) -> int:  # pragma: only-on posix
    """Serve in the foreground, as the agent runs it."""
    fetch = None if args.no_fetch else ln_host.real_fetch(host.home)
    return serve(host, bind=args.bind, fetch=fetch)


def _unsupported_windows_install_flags(
    args: argparse.Namespace,
) -> list[str]:  # pragma: only-on posix
    """Return any macOS-only `install` flags passed on Windows."""
    return [
        flag
        for flag, present in (
            ("--music-root", bool(args.music_root)),
            ("--local-name", args.local_name is not None),
            ("--bind", args.bind is not None),
            ("--scrobbler", args.scrobbler is not None),
        )
        if present
    ]


def run_install(host: Host, args: argparse.Namespace) -> int:  # pragma: only-on posix
    """Build the app, write the config and load the agent; print the app, bind, and page."""
    if host.platform == "win32":
        unsupported = _unsupported_windows_install_flags(args)
        if unsupported:
            complain(
                host,
                f"relay install on Windows does not support {', '.join(unsupported)}; "
                "configure relay.toml directly",
            )
            return EXIT_CANNOT
        return rl_win_agent.install_windows_relay(host)
    rl_agents.install(
        host,
        roots=args.music_root or (),
        local_name=args.local_name,
        bind=args.bind,
        scrobbler=args.scrobbler,
    )
    say(host, f"installed: {rl_agents.LABEL}")
    say(host, f"app: {shown_path(host, rl_app.app_path(host.home))}")
    config = rl_config.load_config(host.home, host.run)
    assert config is not None  # install wrote it just now
    say(host, f"bind: {rl_status.bind_row(config)[1]}")
    for address in rl_status.page_addresses(config):
        say(host, f"page: {address}")
    return EXIT_OK


def run_uninstall(
    host: Host, _args: argparse.Namespace
) -> int:  # pragma: only-on posix
    """Unload the agent and remove the app; the config stays."""
    if host.platform == "win32":
        return rl_win_agent.uninstall_windows_relay(host)
    removed = rl_agents.uninstall(host)
    say(host, f"uninstalled: {rl_agents.LABEL}; config kept")
    if removed:
        say(host, f"removed: {shown_path(host, rl_app.app_path(host.home))}")
    return EXIT_OK


def run_status(host: Host, args: argparse.Namespace) -> int:  # pragma: only-on posix
    """Print the rows and reasons, as text or one JSON object, and exit by them.

    With `--session-check`, print the session lines instead and exit 0.
    """
    if args.session_check:
        for line in rl_status.session_lines(host):
            say(host, line)
        return EXIT_OK
    # The Monitor runs `--json` under a time limit; a person reading the text waits.
    budget_s = store_report.JSON_BUDGET_S if args.json else None
    report = rl_status.gather(host, budget_s=budget_s)
    if args.json:
        say(host, json.dumps(rl_status.report_json(report)))
        return report.exit_code
    for line in rl_status.format_lines(report):
        say(host, line)
    return report.exit_code
