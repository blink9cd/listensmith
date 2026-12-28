"""The listensmith studio role: local GUI dashboard with CLI parity.

`python listensmith.py studio serve [--port PORT] [--store PATH] [--config-dir DIR]`
`python listensmith.py studio open [--port PORT] [--print-only]`
`python listensmith.py studio init [--store PATH] [--config-dir DIR] [--format text|json]`

Serves a loopback-only (`127.0.0.1`) web UI providing GUI parity for history imports,
metadata cleanup review/apply, deep-cut discovery analytics, Last.fm enrichment & bridge,
friend taste-card comparison & SVG share cards, and guided setup.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import json
import signal
import sqlite3
import sys
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import help_formatter  # noqa: E402
import st_server  # noqa: E402
import st_setup  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402
import store_token  # noqa: E402

EXIT_OK: Final = 0
EXIT_ERROR: Final = 2
MIN_PORT: Final = 1
MAX_PORT: Final = 65535


def _default_store_path() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the store database path from the user's config or default data dir."""
    return store_config.database_path(store_config.read_config_file(Path.home()))


def _default_config_dir() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the user's configured Listensmith config directory."""
    return store_config.config_dir(Path.home())


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith studio`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Local loopback GUI dashboard for Listensmith imports, cleanup, and insights.",
        epilog=(
            "Prerequisites: Python >= 3.12 and the pinned Listensmith dependencies. "
            "Binds strictly to 127.0.0.1. Exit codes: 0 ok · 2 invalid arguments or bind error. "
            "See studio.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    srv = sub.add_parser(
        "serve",
        help="Run the loopback Studio HTTP server in the foreground until interrupted.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    srv.add_argument(
        "--port",
        type=int,
        default=st_server.DEFAULT_PORT,
        help="Loopback TCP port to bind on 127.0.0.1 (1-65535).",
    )
    srv.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses the configured store when omitted.",
    )
    srv.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Config folder for the 0600 write token; uses ~/.config/listensmith when omitted.",
    )

    opn = sub.add_parser(
        "open",
        help="Open the loopback Studio URL in the default browser, or print it.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    opn.add_argument(
        "--port",
        type=int,
        default=st_server.DEFAULT_PORT,
        help="Loopback TCP port of the running Studio server (1-65535).",
    )
    opn.add_argument(
        "--print-only",
        action="store_true",
        help="Print the Studio loopback URL without opening a browser.",
    )

    ini = sub.add_parser(
        "init",
        help="Initialize listens.sqlite3 and an owner-only write token, and detect local players.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    ini.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses the configured store when omitted.",
    )
    ini.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Config folder for the 0600 write token; uses ~/.config/listensmith when omitted.",
    )
    ini.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    return parser


def _studio_url(port: int) -> str:
    """Loopback URL for Listensmith Studio on `port`."""
    return f"http://{st_server.LOOPBACK_HOST}:{port}/"


def _serve_forever(
    db_path: Path, port: int, config_dir: Path
) -> int:  # pragma: no cover - blocking foreground server loop
    """Bind `StudioServer` on `127.0.0.1:port` and serve until interrupted."""
    server = st_server.create_server(db_path, config_dir=config_dir, port=port)
    prev_sigterm = None
    if hasattr(signal, "SIGTERM"):

        def _on_sigterm(_signum: int, _frame: object) -> None:
            threading.Thread(target=server.shutdown, daemon=True).start()

        prev_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
    print(f"Listensmith Studio listening at {_studio_url(port)}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
        server.server_close()
    return EXIT_OK


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith studio` and return its exit code (0 or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    if args.command == "init":
        try:
            db_path = args.store if args.store is not None else _default_store_path()
            cfg_dir = (
                args.config_dir
                if args.config_dir is not None
                else _default_config_dir()
            )
            res = st_setup.run_init(db_path, cfg_dir)
        except (
            store_config.ConfigError,
            store_token.TokenError,
            sqlite3.Error,
            store_db.StoreError,
            OSError,
            ValueError,
        ) as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return EXIT_ERROR
        if args.output_format == "json":
            sys.stdout.write(
                json.dumps(res.to_dict(), ensure_ascii=False, indent=2) + "\n"
            )
        else:
            sys.stdout.write(st_setup.format_setup_markdown(res))
        return EXIT_OK

    if args.port < MIN_PORT or args.port > MAX_PORT:
        print(
            f"ERROR: --port must be between {MIN_PORT} and {MAX_PORT}",
            file=sys.stderr,
        )
        return EXIT_ERROR

    if args.command == "open":
        url = _studio_url(args.port)
        if args.print_only:
            print(url)
        else:
            webbrowser.open(url)
            print(url)
        return EXIT_OK

    try:
        db_path = args.store if args.store is not None else _default_store_path()
        cfg_dir = (
            args.config_dir if args.config_dir is not None else _default_config_dir()
        )
        return _serve_forever(db_path, args.port, cfg_dir)
    except (
        store_config.ConfigError,
        store_token.TokenError,
        sqlite3.Error,
        store_db.StoreError,
        OSError,
        ValueError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
