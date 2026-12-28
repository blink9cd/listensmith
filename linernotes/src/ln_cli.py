"""What each of linernotes' commands does, given a `Host` and its parsed options.

`linernotes.py` builds the parser and calls one of these; `override` lives in
`ln_cli_override`, and `show` and `list` live in `ln_cli_browse`. Each returns its exit
code. A refusal the modules raise (a
`ConfigError`, `OverrideError`, `CacheError`, `InstallError` or `LaunchdError`) is left
to `linernotes.main`, which prints it as one `ERROR:` line and returns the command's
refusal exit. A refusal of an option's value names the option, never the value.

Entry point assumptions: imported by `linernotes.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sqlite3
from collections.abc import Callable
from typing import Final

import ln_agents
import ln_album_cache
import ln_cache
import ln_host
import ln_libs  # noqa: F401 - puts stdio_utf8 and the store on sys.path
import ln_musicbrainz
import ln_overrides
import ln_paths
import ln_read
import ln_run
import ln_status
import ln_store_read
import ln_win_agent
from ln_host import Host
from ln_names import artist_key
from ln_types import ArtistSeed, Context, Overrides, Paths

import stdio_utf8
import store_report

#: Exit codes shared by every command.
EXIT_OK: Final = 0
EXIT_REFUSED: Final = 1
EXIT_CANNOT: Final = 2
#: linernotes' name in the status JSON object `status --json` prints.
JSON_TOOL: Final = "linernotes"

NO_ALBUMS: Final = (
    "no albums folder: give --albums DIR, or set one with `install --albums DIR`"
)
BAD_MBID: Final = "--mbid is not a MusicBrainz ID (a UUID)"
NO_KEY: Final = "--artist is blank"
NOTHING_TO_REVIEW: Final = "nothing to review"

Command = Callable[[Host, argparse.Namespace], int]


def say(host: Host, line: str) -> None:
    """Print one line on the host's stdout, terminal controls spelled out (`ln_run.emit`)."""
    ln_run.emit(line, host.out)


def complain(host: Host, line: str) -> None:
    """Print one `ERROR:` line on the host's stderr, terminal controls spelled out."""
    ln_run.emit(f"ERROR: {line}", host.err)


def paths_of(host: Host) -> Paths:
    """Every path linernotes uses under the host's home."""
    return ln_paths.paths_for(host.home)


def context_of(host: Host) -> Context:
    """A fresh run context on the host's fetch and clock, overrides read now."""
    return ln_read.open_context(paths_of(host), host.fetch, lambda: ln_host.epoch(host))


def checked_mbid(text: str | None) -> str | None:
    """`text` lower-cased; ValueError when it is not a MusicBrainz ID."""
    if text is None:
        return None
    mbid = text.lower()
    if not ln_musicbrainz.valid_mbid(mbid):
        raise ValueError(BAD_MBID)
    return mbid


def run_bulk(host: Host, args: argparse.Namespace) -> int:
    """Fetch every artist in the albums folder not yet held."""
    albums = args.albums or ln_paths.read_albums_dir(host.home)
    if albums is None:
        complain(host, NO_ALBUMS)
        return EXIT_CANNOT
    ctx = context_of(host)
    try:
        return ln_run.bulk(
            ctx, albums, retry_failed=args.retry_failed, out=host.out, err=host.err
        )
    finally:
        ctx.cache.close()


def run_watch(host: Host, args: argparse.Namespace) -> int:
    """One pass over the store's new listens with --once; else the loop, until killed."""
    if not args.once:
        return ln_run.watch_loop(
            lambda: context_of(host),
            out=host.out,
            cache_path=paths_of(host).cache_db,
            now=lambda: ln_host.epoch(host),
        )
    ctx = context_of(host)
    try:
        ln_run.watch_pass(ctx, out=host.out)
    finally:
        ctx.cache.close()
    return EXIT_OK


def run_fetch(host: Host, args: argparse.Namespace) -> int:
    """Fetch one artist now through the relay's entry point; 1 when it failed."""
    if not artist_key(args.artist):
        complain(host, NO_KEY)
        return EXIT_REFUSED
    try:
        mbid = checked_mbid(args.mbid)
    except ValueError as error:
        complain(host, str(error))
        return EXIT_REFUSED
    seed = ArtistSeed(args.artist, frozenset(args.album or ()), mbid)
    outcome = ln_read.fetch_now(
        host.home,
        seed,
        fetch=host.fetch,
        now=lambda: ln_host.epoch(host),
        retry_failed=True,
    )
    say(host, f"{outcome.state}  {outcome.label}  {outcome.detail}")
    return EXIT_REFUSED if outcome.state == "failed" else EXIT_OK


def option(name: str, value: str) -> str:
    """`--name=<value>`, shell-quoted, so a value starting with "-" still parses as one."""
    return f"--{name}={shlex.quote(value)}"


def _candidate_line(candidate: ln_cache.CandidateRow) -> str:
    """One candidate: its MBID, name, any disambiguation and the albums it matched."""
    note = f" ({candidate.disambiguation})" if candidate.disambiguation else ""
    albums = ", ".join(candidate.matched_albums) or "none"
    return f"  {candidate.mbid}  {candidate.name}{note}  matched: {albums}"


def answer_name(name: str) -> str:
    """The `--artist` value a copied `review` command carries for the artist `name`.

    The name itself when the terminal shows it as it is (`say` applies `spell_unsafe`
    and then `printable`, and this compares against both). A name holding a character `say`
    spells as its escape (a right-to-left mark in a Hebrew or Arabic name, a
    hostile ESC) would paste as that escape's text, which keys as other words, so the
    command carries the artist's key instead. The key keys to itself, so the ruling lands
    on the same row, and for a name with a letter or digit the folds keep it holds only
    letters, digits, marks and spaces. A name of punctuation alone, or one the spelling
    folds erase (a modifier apostrophe and punctuation), keys by its own text, so its key
    can still hold such a character; that command stays spelled, as before.
    """
    shown = stdio_utf8.printable(stdio_utf8.spell_unsafe(name))
    return name if shown == name else artist_key(name)


def _artist_lines(prog: str, row: sqlite3.Row, conn: sqlite3.Connection) -> list[str]:
    """One artist under review, its candidates and the commands that answer it."""
    name = str(row["name"])
    command = f"{prog} override {option('artist', answer_name(name))}"
    candidates = ln_cache.candidate_rows(conn, str(row["key"]))
    lines = [f"artist: {name} ({row['reason']})"]
    lines += [_candidate_line(candidate) for candidate in candidates]
    lines.append("  answer with one of:")
    lines += [f"    {command} {option('mbid', c.mbid)}" for c in candidates]
    lines.append(f"    {command} --no-match")
    return lines


def _cover_lines(prog: str, row: sqlite3.Row) -> list[str]:
    """One missed cover, its reason and the command that answers it."""
    label = f"{row['artist'] or '?'} / {row['album'] or '?'}"
    return [
        f"cover: {label} ({row['reason']})",
        f"  answer: {prog} override {option('cover-key', str(row['key']))} --image=FILE",
    ]


def _answered(overrides: Overrides, row: sqlite3.Row) -> bool:
    """Whether the listener already answered this artist with an MBID or a no-match."""
    override = overrides.artists.get(str(row["key"]))
    return override is not None and (override.mbid is not None or override.no_match)


def _album_answered(overrides: Overrides, row: sqlite3.Row) -> bool:
    """Whether the listener already answered this album with an MBID or a no-match."""
    override = overrides.albums.get(str(row["key"]))
    return override is not None and (override.mbid is not None or override.no_match)


def _song_answered(overrides: Overrides, row: sqlite3.Row) -> bool:
    """Whether the listener already answered this song with an MBID or a no-match."""
    override = overrides.songs.get(str(row["key"]))
    return override is not None and (override.mbid is not None or override.no_match)


def _note_candidates(row: sqlite3.Row) -> tuple[tuple[str, str], ...]:
    """Candidate (mbid, label) pairs stored on an album or song row, or empty."""
    raw = row["candidates"] if "candidates" in row.keys() else None
    return ln_album_cache.candidates_of(raw)


def _album_lines(prog: str, row: sqlite3.Row) -> list[str]:
    """One album under review, its candidates and the commands that answer it."""
    artist, album = str(row["artist"]), str(row["album"])
    command = (
        f"{prog} override {option('artist', answer_name(artist))} "
        f"{option('album', answer_name(album))}"
    )
    candidates = _note_candidates(row)
    lines = [f"album: {artist} / {album} ({row['reason']})"]
    lines += [f"  {mbid}  {label}" for mbid, label in candidates]
    lines.append("  answer with one of:")
    lines += [f"    {command} {option('mbid', mbid)}" for mbid, _ in candidates]
    lines.append(f"    {command} --no-match")
    return lines


def _song_lines(prog: str, row: sqlite3.Row) -> list[str]:
    """One song under review, its candidates and the commands that answer it."""
    artist, title = str(row["artist"]), str(row["title"])
    album = None if row["album"] is None else str(row["album"])
    parts = [
        f"{prog} override",
        option("artist", answer_name(artist)),
        option("title", answer_name(title)),
    ]
    if album is not None:
        parts.append(option("album", answer_name(album)))
    command = " ".join(parts)
    candidates = _note_candidates(row)
    header = f"{artist} / {title}" + (f" [{album}]" if album else "")
    lines = [f"song: {header} ({row['reason']})"]
    lines += [f"  {mbid}  {label}" for mbid, label in candidates]
    lines.append("  answer with one of:")
    lines += [f"    {command} {option('mbid', mbid)}" for mbid, _ in candidates]
    lines.append(f"    {command} --no-match")
    return lines


def _review_json_payload(
    overrides: Overrides, conn: sqlite3.Connection | None
) -> dict[str, object]:
    """Build the structured JSON payload for `review --json`."""
    artists_out: list[dict[str, object]] = []
    covers_out: list[dict[str, object]] = []
    albums_out: list[dict[str, object]] = []
    songs_out: list[dict[str, object]] = []
    if conn is not None:
        artists, covers, albums, songs = ln_cache.review_rows(conn)
        for row in artists:
            if not _answered(overrides, row):
                candidates = ln_cache.candidate_rows(conn, str(row["key"]))
                artists_out.append(
                    {
                        "key": str(row["key"]),
                        "name": str(row["name"]),
                        "reason": str(row["reason"] or ""),
                        "candidates": [
                            {
                                "mbid": c.mbid,
                                "name": c.name,
                                "disambiguation": c.disambiguation or "",
                                "matched_albums": list(c.matched_albums),
                            }
                            for c in candidates
                        ],
                    }
                )
        for row in covers:
            if not ln_overrides.cover_image(
                overrides.covers, str(row["key"]), row["artist"], row["album"]
            ):
                covers_out.append(
                    {
                        "key": str(row["key"]),
                        "artist": None if row["artist"] is None else str(row["artist"]),
                        "album": None if row["album"] is None else str(row["album"]),
                        "reason": str(row["reason"] or ""),
                    }
                )
        for row in albums:
            if not _album_answered(overrides, row):
                albums_out.append(
                    {
                        "key": str(row["key"]),
                        "artist": str(row["artist"]),
                        "album": str(row["album"]),
                        "reason": str(row["reason"] or ""),
                        "candidates": [
                            {"mbid": mbid, "label": label}
                            for mbid, label in _note_candidates(row)
                        ],
                    }
                )
        for row in songs:
            if not _song_answered(overrides, row):
                songs_out.append(
                    {
                        "key": str(row["key"]),
                        "artist": str(row["artist"]),
                        "title": str(row["title"]),
                        "album": None if row["album"] is None else str(row["album"]),
                        "reason": str(row["reason"] or ""),
                        "candidates": [
                            {"mbid": mbid, "label": label}
                            for mbid, label in _note_candidates(row)
                        ],
                    }
                )
    return {
        "format": 1,
        "artists": artists_out,
        "covers": covers_out,
        "albums": albums_out,
        "songs": songs_out,
    }


def run_review(host: Host, args: argparse.Namespace) -> int:
    """List unsure artists, albums and songs with candidates, and missed covers.

    An entry the listener has already answered (an MBID, a no-match or a cover image) is left
    out, though its row waits until the next fetch rewrites it.
    """
    paths = paths_of(host)
    overrides = ln_overrides.load(paths)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=ln_read.READ_TIMEOUT_S)
    if args.json:
        try:
            payload = _review_json_payload(overrides, conn)
        finally:
            if conn is not None:
                conn.close()
        # Python 3.12 json.dumps leaves DEL (0x7F) unescaped; escape it before `say`
        # runs `spell_unsafe`, which would turn raw DEL into invalid-JSON `\x7f`.
        say(host, json.dumps(payload).replace("\x7f", "\\u007f"))
        return EXIT_OK
    lines: list[str] = []
    if conn is not None:
        try:
            artists, covers, albums, songs = ln_cache.review_rows(conn)
            for row in artists:
                if not _answered(overrides, row):
                    lines += _artist_lines(args.prog, row, conn)
            for row in covers:
                if not ln_overrides.cover_image(
                    overrides.covers, str(row["key"]), row["artist"], row["album"]
                ):
                    lines += _cover_lines(args.prog, row)
            for row in albums:
                if not _album_answered(overrides, row):
                    lines += _album_lines(args.prog, row)
            for row in songs:
                if not _song_answered(overrides, row):
                    lines += _song_lines(args.prog, row)
        finally:
            conn.close()
    for line in lines or [NOTHING_TO_REVIEW]:
        say(host, line)
    return EXIT_OK


def run_status(host: Host, args: argparse.Namespace) -> int:
    """Print the rows and reasons, as text or one JSON object, and exit by them.

    With `--session-check`, print the session lines instead and exit 0.
    """
    if args.session_check:
        for line in ln_status.session_lines(host):
            say(host, line)
        return EXIT_OK
    # The Monitor runs `--json` under a time limit; a person reading the text waits.
    budget_s = store_report.JSON_BUDGET_S if args.json else None
    report = ln_status.gather(host, budget_s=budget_s)
    if args.json:
        say(host, json.dumps(store_report.report_json(report, tool=JSON_TOOL)))
        return report.exit_code
    for line in ln_status.format_lines(report):
        say(host, line)
    return report.exit_code


def run_install(host: Host, args: argparse.Namespace) -> int:
    """Write the config when --albums is given, and load the agents asked for."""
    if host.platform == "win32":
        return ln_win_agent.install_windows_linernotes(
            host, albums=args.albums, daily=args.daily
        )
    had_daily = ln_agents.plist_path(host.home, ln_agents.DAILY_LABEL).exists()
    ln_agents.install(host, albums=args.albums, daily=args.daily)
    if args.daily:
        say(host, f"installed: {ln_agents.WATCH_LABEL} and {ln_agents.DAILY_LABEL}")
    elif had_daily:
        say(
            host,
            f"installed: {ln_agents.WATCH_LABEL}; removed: {ln_agents.DAILY_LABEL}",
        )
    else:
        say(host, f"installed: {ln_agents.WATCH_LABEL}")
    return EXIT_OK


def run_uninstall(host: Host, _args: argparse.Namespace) -> int:
    """Unload both agents; the cache, the overrides and the config stay."""
    if host.platform == "win32":
        return ln_win_agent.uninstall_windows_linernotes(host)
    ln_agents.uninstall(host)
    say(host, "uninstalled both agents; cache, overrides and config kept")
    return EXIT_OK
