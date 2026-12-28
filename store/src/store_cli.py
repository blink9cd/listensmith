"""What each of the store's commands does, given a `Host` and its parsed options.

`store.py` builds the parser and calls one of these. Each returns its exit code; a
refusal the store's modules raise (a `ConfigError`, `StoreError`, `TokenError`,
`ExportError`, `CorrectionError`, `InstallError` or `LaunchdError`) is left to `store.main`,
which prints it as one `ERROR:` line, as it does an `OSError` or `sqlite3.Error` through
`cannot_run`. A refusal's text states the rule and never a
listen's content.

Where a finding may go: a command's output goes to the person who ran it, who is the
caller allowed to see a contract finding, so `correct` prints its findings on stderr
after the `ERROR:` line, as `import` prints each item's detail. What launchd runs,
`serve` and `export --if-due`, writes into log files instead, so neither ever prints a
finding: the server answers a finding only to the client that sent the listen, and
`store.main` shows findings for `correct` alone.

Entry point assumptions: imported by `store.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts the contract on sys.path
import contract
import store_agents
import store_config
import store_correct
import store_db
import store_destination
import store_export
import store_handoff
import store_import
import store_report
import store_server
import store_status
import store_token
import store_win_agent
from store_config import ConfigError, StoreConfig
from store_host import Host

#: Exit codes shared by every command.
EXIT_OK: Final = 0
EXIT_REFUSED: Final = 1
EXIT_CANNOT: Final = 2
#: The store's name in the status JSON object `status --json` prints.
JSON_TOOL: Final = "store"

Command = Callable[[Host, argparse.Namespace], int]


def say(host: Host, line: str) -> None:
    """Print one line on the host's stdout."""
    print(line, file=host.out)


def complain(host: Host, line: str) -> None:
    """Print one `ERROR:` line on the host's stderr."""
    print(f"ERROR: {line}", file=host.err)


def cannot_run(host: Host, command: str, error: OSError | sqlite3.Error) -> int:
    """Print an error the system raised as one `ERROR:` line; the could-not-run exit.

    An `OSError` is named by its `strerror`, which leaves out the file name its text
    carries; one without a `strerror`, and an `sqlite3.Error`, by its own text.
    """
    complain(host, f"store {command} could not run ({system_reason(error)})")
    return EXIT_CANNOT


def system_reason(error: OSError | sqlite3.Error) -> str:
    """An error the system raised as its type and reason, never the file name it holds."""
    reason = getattr(error, "strerror", None) or str(error) or "no detail"
    return f"{type(error).__name__}: {reason}"


def load(host: Host, *, with_relay: bool = False) -> StoreConfig:
    """The host's checked config; `with_relay` checks its port against the relay's."""
    return store_config.load_config(host.home, host.run, with_relay=with_relay)


def epoch(host: Host) -> int:
    """The host's clock, in whole epoch seconds."""
    return int(host.now().timestamp())


def run_serve(host: Host, args: argparse.Namespace) -> int:
    """Make the token when absent, bind 127.0.0.1, and serve until a signal."""
    # Only the port bound is checked against the relay's: the config's, or --port's.
    binds_config = args.port is None
    config = load(host, with_relay=binds_config)
    port = (
        config.port
        if binds_config
        else store_config.check_port(
            args.port, source="--port", relay_port=store_config.relay_port(host.home)
        )
    )
    token, _ = store_token.ensure_token(store_token.token_path(host.home), uid=host.uid)
    try:
        server = store_server.make_server(
            port=port,
            token=token,
            database=store_config.database_path(config),
            log=host.err,
        )
    except (OSError, sqlite3.Error) as error:
        complain(host, f"the store cannot start ({system_reason(error)})")
        return EXIT_CANNOT
    return store_server.serve_until_stopped(server, out=host.out)


def run_import(host: Host, args: argparse.Namespace) -> int:
    """Import a file, a folder or an export generation; one line per item."""
    path: Path = args.path
    if not path.exists():
        complain(host, f"{path}: no such file or folder")
        return EXIT_CANNOT
    config = load(host)
    with closing(store_db.open_store(store_config.database_path(config))) as conn:
        results = store_import.import_path(
            conn, path, now=epoch(host), registry=contract.load_registry()
        )
    for line in store_import.summary_lines(results):
        say(host, line)
    return EXIT_OK if all(result.ok for result in results) else EXIT_REFUSED


def report_export(host: Host, result: store_export.ExportResult) -> int:
    """Print what an export did; locked is the one result that is not success."""
    if result.status == store_export.LOCKED:
        say(host, "export locked: another export is running")
        return EXIT_REFUSED
    if result.status == store_export.SKIPPED:
        say(host, "export skipped: one was already written today")
        return EXIT_OK
    say(host, f"export written: {result.generation}")
    for folder in result.pruned:
        say(host, f"pruned: {folder}")
    for folder in result.prune_failed:
        say(host, f"could not prune {folder}; the next export retries it")
    if result.prune_unplanned:
        say(
            host,
            "pruning did not run: the destination could not be read after the write",
        )
    # The generation was written, so neither pruning problem changes the exit.
    return EXIT_OK


def _run_handoff_export(host: Host, args: argparse.Namespace) -> int:
    """Write one handoff generation directly into `--output` without touching daily state."""
    since = None if args.since is None else store_handoff.parse_since(args.since)
    config = load(host)
    try:
        with closing(store_db.open_store(store_config.database_path(config))) as conn:
            written = store_handoff.write_handoff(
                conn,
                output=args.output,
                now=host.now(),
                since=since,
            )
    except OSError as error:
        reason = error.strerror or type(error).__name__
        complain(host, f"the export could not run ({type(error).__name__}: {reason})")
        return EXIT_CANNOT
    say(host, f"export written: {written}")
    return EXIT_OK


def run_export(host: Host, args: argparse.Namespace) -> int:
    """Write one export generation, or refuse when no destination is set."""
    if args.output is not None:
        return _run_handoff_export(host, args)
    config = load(host)
    if config.export_destination is None:
        raise ConfigError(store_config.NO_DESTINATION)
    try:
        state = store_config.prepare_state_dir(config)
        with closing(store_db.open_store(store_config.database_path(config))) as conn:
            result = store_export.run_export(
                conn,
                destination=config.export_destination,
                state_dir=state,
                now=host.now(),
                if_due=args.if_due,
            )
    except OSError as error:
        reason = error.strerror or type(error).__name__
        complain(host, f"the export could not run ({type(error).__name__}: {reason})")
        return EXIT_CANNOT
    return report_export(host, result)


def amend_of(text: str | None) -> dict[str, object] | None:
    """The `--amend-json` object; a CorrectionError naming where it broke, never its text."""
    if text is None:
        return None
    try:
        value = json.loads(text)
    except ValueError as error:
        where = getattr(error, "pos", None)
        raise store_correct.CorrectionError(
            f"--amend-json is not JSON (at character {where})"
        ) from None
    return store_correct.as_json_object(value)


def when(seconds: int, host: Host) -> str:
    """Epoch `seconds` as the host's local time, or `out of range` past every calendar."""
    return store_report.shown_time(seconds, host.now())


def correction_line(correction: store_correct.Correction, host: Host) -> str:
    """One correction as `--list` prints it."""
    state = (
        "active"
        if correction.undone_at is None
        else f"undone {when(correction.undone_at, host)}"
    )
    amend = "" if correction.amend is None else f"  {json.dumps(correction.amend)}"
    return (
        f"{correction.id}  {correction.kind}  {correction.submission_client}  "
        f"{correction.play_id}  made {when(correction.made_at, host)}  {state}{amend}"
    )


def correction_dict(correction: store_correct.Correction) -> dict[str, object]:
    """One correction as a JSON-ready dictionary."""
    return {
        "id": correction.id,
        "submission_client": correction.submission_client,
        "play_id": correction.play_id,
        "kind": correction.kind,
        "amend": None if correction.amend is None else dict(correction.amend),
        "made_at": correction.made_at,
        "undone_at": correction.undone_at,
    }


def play_dict(play: store_correct.RecentPlay) -> dict[str, object]:
    """One recent play as a JSON-ready dictionary."""
    return {
        "submission_client": play.submission_client,
        "play_id": play.play_id,
        "listened_at": play.listened_at,
        "artist_name": play.artist_name,
        "track_name": play.track_name,
        "release_name": play.release_name,
        "piece_count": play.piece_count,
        "active_correction": (
            None
            if play.active_correction is None
            else correction_dict(play.active_correction)
        ),
    }


def play_line(play: store_correct.RecentPlay, host: Host) -> str:
    """One recent play as `--recent` prints it."""
    status = (
        f"  [{play.active_correction.kind}]"
        if play.active_correction is not None
        else ""
    )
    release = "" if play.release_name is None else f"  ({play.release_name})"
    return (
        f"{when(play.listened_at, host)}  {play.submission_client}  {play.play_id}  "
        f"{play.artist_name} - {play.track_name}{release}{status}"
    )


def run_correct(host: Host, args: argparse.Namespace) -> int:
    """Make, undo, or list corrections, or list recent plays."""
    config = load(host)
    with closing(store_db.open_store(store_config.database_path(config))) as conn:
        if args.list:
            listed = store_correct.list_corrections(conn)
            if args.json:
                say(
                    host,
                    json.dumps(
                        {
                            "format": 1,
                            "corrections": [correction_dict(c) for c in listed],
                        }
                    ),
                )
                return EXIT_OK
            for correction in listed:
                say(host, correction_line(correction, host))
            if not listed:
                say(host, "no corrections")
            return EXIT_OK
        if args.recent:
            limit = (
                store_correct.DEFAULT_RECENT_LIMIT
                if args.limit is None
                else int(args.limit)
            )
            plays = store_correct.recent_plays(conn, limit=limit)
            if args.json:
                say(
                    host,
                    json.dumps(
                        {"format": 1, "plays": [play_dict(play) for play in plays]}
                    ),
                )
                return EXIT_OK
            for play in plays:
                say(host, play_line(play, host))
            if not plays:
                say(host, "no plays")
            return EXIT_OK
        if args.undo is not None:
            undone = store_correct.undo_correction(conn, args.undo, now=epoch(host))
            say(host, f"correction {undone.id} undone")
            return EXIT_OK
        kind = store_correct.IGNORE if args.ignore else store_correct.AMEND
        made = store_correct.make_correction(
            conn,
            client=args.client,
            play_id=args.play_id,
            kind=kind,
            amend=amend_of(args.amend_json),
            now=epoch(host),
            new_id=str(uuid.uuid4()),
            registry=contract.load_registry(),
        )
    say(
        host,
        f"correction {made.id}: {made.kind} {made.submission_client} {made.play_id}",
    )
    return EXIT_OK


def run_status(host: Host, args: argparse.Namespace) -> int:
    """Print the rows and reasons, as text or one JSON object, and exit by them.

    With `--session-check`, print the session lines instead and exit 0.
    """
    if args.session_check:
        for line in store_status.session_lines(host):
            say(host, line)
        return EXIT_OK
    # The Monitor runs `--json` under a time limit; a person reading the text waits.
    budget_s = store_report.JSON_BUDGET_S if args.json else None
    report = store_status.gather_status(host, budget_s=budget_s)
    if args.json:
        say(host, json.dumps(store_report.report_json(report, tool=JSON_TOOL)))
        return report.exit_code
    for line in store_status.format_lines(report):
        say(host, line)
    return report.exit_code


def merged(current: StoreConfig, args: argparse.Namespace) -> StoreConfig:
    """`current` with each install option given replacing its value."""
    return StoreConfig(
        data_dir=current.data_dir if args.data_dir is None else args.data_dir,
        export_destination=(
            current.export_destination
            if args.export_destination is None
            else args.export_destination
        ),
        port=current.port if args.port is None else args.port,
        export_time=current.export_time
        if args.export_time is None
        else args.export_time,
    )


def _unsupported_windows_install_flags(args: argparse.Namespace) -> list[str]:
    """Return any macOS-only `install` flags passed on Windows."""
    return [
        flag
        for flag, value in (
            ("--export-destination", args.export_destination),
            ("--data-dir", args.data_dir),
            ("--export-time", args.export_time),
        )
        if value is not None
    ]


def run_install(host: Host, args: argparse.Namespace) -> int:
    """Write the config, make the token when absent, and load the platform's agents."""
    if host.platform == "win32":
        unsupported = _unsupported_windows_install_flags(args)
        if unsupported:
            complain(
                host,
                f"store install on Windows does not support {', '.join(unsupported)}; "
                "configure store.toml directly",
            )
            return EXIT_CANNOT
        return store_win_agent.install_windows_store(host, port=args.port)
    config = merged(load(host), args)
    if config.export_destination is None:
        raise ConfigError(store_config.NO_DESTINATION)
    relay = store_config.relay_port(host.home)
    store_config.check_config(config, host.run, source="install", relay_port=relay)
    store_config.refuse_linked_worktree(
        host.script, host.run, store_agents.InstallError
    )
    # Before anything is written: a launcher present but not healthy refuses here.
    program = store_agents.agent_program(host)
    store_destination.prepare_export_destination(config.export_destination, "install")
    store_config.write_config(host.home, config)
    if load(host) != config:
        raise ConfigError("the config read back differs from the one written")
    store_token.ensure_token(store_token.token_path(host.home), uid=host.uid)
    store_agents.install(host, config, program)
    say(host, f"installed: {store_agents.SERVER_LABEL} and {store_agents.EXPORT_LABEL}")
    return EXIT_OK


def run_uninstall(host: Host, _args: argparse.Namespace) -> int:
    """Unload the platform's agents; the data, the config, and the token stay."""
    if host.platform == "win32":
        return store_win_agent.uninstall_windows_store(host)
    store_agents.uninstall(host)
    say(host, "uninstalled both agents; data, config and token kept")
    return EXIT_OK
