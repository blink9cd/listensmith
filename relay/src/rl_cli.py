"""What each of the relay's commands does, given a `Host` and its parsed options.

`relay.py` builds the parser and calls one of these; each returns its exit code. A
refusal the modules raise (a `RelayConfigError`, `InstallError`, `TokenError`,
`ConfigError` or `LaunchdError`) is left to `relay.main`, which prints it as one `ERROR:`
line, the home folder written as `$HOME`, and exits 2.

`serve` reads the config (exit 2, saying so, when there is none), the token the
scrobbler and the relay share, the live page's files (exit 2, its own `ERROR:` line,
when one cannot be read), and the contract's `stale_after_seconds`; builds the feed, the
track table, the hub and the relay, its fetch worker on the fetcher it is handed (none
with `--no-fetch`, so nothing leaves the Mac); opens the server through
`rl_serving.open_server`, dual-stack on every interface unless `--bind` names one
address; and serves until SIGTERM or SIGINT, when `Relay.close` ends the streams and the
fetch worker. The track table and the fetch worker log a problem by class only
(`rl_serving.problem_logger`), on stderr with the request lines, as the store's server
logs.

Entry point assumptions: imported by `relay.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import errno
import ipaddress
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol, TextIO

import rl_agents
import rl_config
import rl_libs  # noqa: F401 - puts the store, the contract and linernotes on sys.path
import rl_resources
import rl_server
import rl_serving
import rl_status
from ln_http import Fetcher
from rl_events import Hub
from rl_feed import Feed
from rl_host import Host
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
NOT_INSTALLED: Final = (
    f"not installed: no {rl_config.CONFIG_NAME}; "
    f"run `{contract.DISPATCHER_COMMAND} relay install` first"
)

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
        local_name: str,
        static: dict[str, tuple[bytes, str]],
        log: TextIO,
    ) -> rl_server.RelayServer:
        """Bind `bind` on `port`, serving the page's `static` files."""


class ServeLoop(Protocol):
    """`rl_server.serve_until_stopped`'s shape, which a test replaces."""

    def __call__(
        self, server: rl_server.RelayServer, relay: Relay, /, *, out: TextIO
    ) -> int:
        """Serve until stopped; the exit code."""


def say(host: Host, line: str) -> None:
    """Print one line on the host's stdout."""
    print(line, file=host.out)


def complain(host: Host, line: str) -> None:
    """Print one `ERROR:` line on the host's stderr, the home folder written as `$HOME`."""
    print(f"ERROR: {store_report.redact_home(line, host.home)}", file=host.err)


def error_kind(error: OSError) -> str:
    """`error`'s class and errno name, never its message, which may carry a path."""
    code = errno.errorcode.get(error.errno or 0, "no errno")
    return f"{type(error).__name__}, {code}"


def bind_address(text: str) -> str:
    """`text` when it is "" (every interface) or an IP literal; ValueError otherwise."""
    if text:
        ipaddress.ip_address(text)
    return text


def build_relay(
    host: Host, config: rl_config.RelayConfig, fetch: Fetcher | None
) -> Relay:
    """The relay for `config`; with a fetcher, its fetch worker is started too."""
    problems = rl_serving.problem_logger(host.err)
    feed = Feed(
        stale_after_s=contract.load_defaults().stale_after_seconds,
        idle_after_s=config.idle_after_s,
    )
    tracks = Tracks(
        roots=config.roots, ln_paths=ln_paths.paths_for(host.home), on_problem=problems
    )
    hub = Hub()
    if fetch is None:
        return Relay(feed=feed, tracks=tracks, hub=hub, worker=None, clock=host.clock)
    return start_relay(
        feed=feed,
        tracks=tracks,
        hub=hub,
        clock=host.clock,
        home=host.home,
        fetch=fetch,
        on_problem=problems,
    )


def serve(
    host: Host,
    *,
    bind: str,
    fetch: Fetcher | None,
    build: BuildServer = rl_server.make_server,
    loop: ServeLoop = rl_server.serve_until_stopped,
    has_ipv6: bool = socket.has_ipv6,
) -> int:
    """Serve the relay the config describes until a signal; 2 when it cannot start."""
    config = rl_config.load_config(host.home, host.run)
    if config is None:
        complain(host, NOT_INSTALLED)
        return EXIT_CANNOT
    token = store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    try:
        static = rl_resources.load_static(LIVE_DIR, rl_resources.STATIC_FILES)
    except OSError as error:
        complain(host, f"the live page's files cannot be read: {error_kind(error)}")
        return EXIT_CANNOT
    relay = build_relay(host, config, fetch)

    def bound(address: str) -> rl_server.RelayServer:
        return build(
            port=config.port,
            bind=address,
            token=token,
            relay=relay,
            local_name=config.local_name,
            static=static,
            log=host.err,
        )

    try:
        server = rl_serving.open_server(bound, bind, host.err, has_ipv6=has_ipv6)
    except OSError as error:
        complain(
            host,
            f"the relay cannot listen on port {config.port} ({error_kind(error)})",
        )
        relay.close()
        return EXIT_CANNOT
    return loop(server, relay, out=host.out)


def run_serve(host: Host, args: argparse.Namespace) -> int:
    """Serve in the foreground, as the agent runs it."""
    fetch = None if args.no_fetch else ln_host.real_fetch(host.home)
    bind = rl_serving.EVERY_INTERFACE if args.bind is None else args.bind
    return serve(host, bind=bind, fetch=fetch)


def run_install(host: Host, args: argparse.Namespace) -> int:
    """Write the config and load the agent; print where the page is."""
    rl_agents.install(host, roots=args.music_root or (), local_name=args.local_name)
    say(host, f"installed: {rl_agents.LABEL}")
    config = rl_config.load_config(host.home, host.run)
    assert config is not None  # install wrote it just now
    for address in rl_status.page_addresses(config):
        say(host, f"page: {address}")
    return EXIT_OK


def run_uninstall(host: Host, _args: argparse.Namespace) -> int:
    """Unload the agent; the config stays."""
    rl_agents.uninstall(host)
    say(host, f"uninstalled: {rl_agents.LABEL}; config kept")
    return EXIT_OK


def run_status(host: Host, args: argparse.Namespace) -> int:
    """Print the rows and reasons and exit by them; or the session lines, exiting 0."""
    if args.session_check:
        for line in rl_status.session_lines(host):
            say(host, line)
        return EXIT_OK
    report = rl_status.gather(host)
    for line in rl_status.format_lines(report):
        say(host, line)
    return report.exit_code
