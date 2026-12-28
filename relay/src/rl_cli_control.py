"""CLI handlers for `listensmith relay` live control and inspection subcommands.

Implements `now`, `player`, `lyrics-offset`, `lookup-prefs`, `lyrics-never-search`,
and `open` on top of `rl_client`. Each handler returns a clean exit code:
0 on success, 1 when refused by the relay or nothing is playing, and 2 on usage,
config, token, or unreachable-relay errors.

Entry point assumptions: imported by `relay.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import math
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Final, TextIO

import rl_libs  # noqa: F401 - puts store_report and store_token on sys.path
import rl_client
import rl_config
import rl_control
import store_report
import store_token

#: Standard exit codes for control and inspection subcommands.
EXIT_OK: Final = 0
EXIT_REFUSED: Final = 1
EXIT_ERROR: Final = 2

#: Errors indicating the command could not run (bad config, missing token, unreachable).
_CANNOT_RUN: Final = (
    rl_config.RelayConfigError,
    store_token.TokenError,
    rl_client.ClientError,
)


def _complain(err: TextIO, home: Path, message: str) -> None:
    """Print one `ERROR:` line on `err`, with `home` redacted to `$HOME`."""
    print(f"ERROR: {store_report.redact_home(message, home)}", file=err)


def format_seconds(seconds: float) -> str:
    """Format non-negative `seconds` as `M:SS` or `H:MM:SS`."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _format_now_lines(data: dict[str, object]) -> list[str]:
    """Human-readable summary lines for a `GET /now` payload."""
    state = str(data.get("state", "unknown"))
    lines = [f"state: {state}"]
    track = data.get("track")
    duration: float | None = None
    if isinstance(track, dict):
        for field in ("title", "artist", "album"):
            value = track.get(field)
            if isinstance(value, str) and value:
                lines.append(f"{field}: {value}")
        raw_dur = track.get("duration_seconds")
        if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool):
            duration = float(raw_dur)
    raw_pos = data.get("position_seconds")
    if isinstance(raw_pos, (int, float)) and not isinstance(raw_pos, bool):
        elapsed = format_seconds(float(raw_pos))
        if duration is not None:
            lines.append(f"elapsed: {elapsed} / {format_seconds(duration)}")
        else:
            lines.append(f"elapsed: {elapsed}")
    if state != "idle":
        raw_offset = data.get("lyrics_offset_ms", 0)
        offset = (
            raw_offset
            if isinstance(raw_offset, int) and not isinstance(raw_offset, bool)
            else 0
        )
        lines.append(f"lyrics_offset_ms: {offset}")
    key = data.get("key")
    if isinstance(key, str) and key:
        lines.append(f"key: {key}")
    return lines


def _resolve_key(
    explicit_key: str | None, home: Path, err: TextIO
) -> tuple[str | None, int]:
    """Return `(key, EXIT_OK)` or `(None, exit_code)` after reporting why none was found."""
    if explicit_key is not None:
        return explicit_key, EXIT_OK
    try:
        response = rl_client.get_now(home)
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return None, EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return None, EXIT_ERROR
    key = response.data.get("key")
    if not isinstance(key, str) or not key:
        _complain(err, home, "no track is currently playing")
        return None, EXIT_REFUSED
    return key, EXIT_OK


def run_now(args: argparse.Namespace, home: Path, out: TextIO, err: TextIO) -> int:
    """Query `GET /now` and print JSON or a human-readable now-playing summary."""
    try:
        response = rl_client.get_now(home)
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return EXIT_ERROR
    if args.json:
        print(json.dumps(response.data, indent=2), file=out)
        return EXIT_OK
    for line in _format_now_lines(response.data):
        print(line, file=out)
    return EXIT_OK


def run_player(
    args: argparse.Namespace,
    home: Path,
    out: TextIO,
    err: TextIO,
    *,
    uid: int | None = None,
) -> int:
    """Validate playback arguments and send `POST /1/player-control`."""
    action: str = args.action
    position: float | None = args.position
    if action == "seek":
        if position is None:
            _complain(err, home, "--position is required for --action seek")
            return EXIT_ERROR
        if (
            not math.isfinite(position)
            or position < 0.0
            or position > rl_control.MAX_SEEK_SECONDS
        ):
            _complain(
                err,
                home,
                f"--position must be a finite number from 0 to "
                f"{int(rl_control.MAX_SEEK_SECONDS)}",
            )
            return EXIT_ERROR
    elif position is not None:
        _complain(err, home, "--position is only valid with --action seek")
        return EXIT_ERROR
    try:
        response = rl_client.post_player_control(
            home, action, position_seconds=position, uid=uid
        )
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return EXIT_REFUSED
    suffix = "" if position is None else f" {position:g}s"
    print(f"ok: {action}{suffix}", file=out)
    return EXIT_OK


def run_lyrics_offset(
    args: argparse.Namespace,
    home: Path,
    out: TextIO,
    err: TextIO,
    *,
    uid: int | None = None,
) -> int:
    """Nudge or reset a track's lyrics offset via `POST /1/lyrics-offset`."""
    key, code = _resolve_key(args.key, home, err)
    if key is None:
        return code
    try:
        response = rl_client.post_lyrics_offset(home, key, args.step, uid=uid)
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return EXIT_REFUSED
    offset = response.data.get("lyrics_offset_ms", 0)
    print(f"lyrics_offset_ms: {offset}", file=out)
    return EXIT_OK


def _parse_toggle(value: str | None) -> bool | None:
    """Convert `'on'` / `'off'` / `None` to `bool | None`."""
    if value is None:
        return None
    return value == "on"


def run_lookup_prefs(
    args: argparse.Namespace,
    home: Path,
    out: TextIO,
    err: TextIO,
    *,
    uid: int | None = None,
) -> int:
    """Read or update online lookup switches via `GET` or `POST /1/lookup-prefs`."""
    auto = _parse_toggle(args.auto_fetch_lyrics)
    notes = _parse_toggle(args.online_lookup_notes)
    try:
        if auto is None and notes is None:
            response = rl_client.get_lookup_prefs(home)
        else:
            response = rl_client.post_lookup_prefs(
                home, auto_fetch_lyrics=auto, online_lookup_notes=notes, uid=uid
            )
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return EXIT_REFUSED
    if args.json:
        print(json.dumps(response.data, indent=2), file=out)
        return EXIT_OK
    auto_state = "on" if response.data.get("auto_fetch_lyrics") else "off"
    notes_state = "on" if response.data.get("online_lookup_notes") else "off"
    available = "yes" if response.data.get("lyricsmith_available") else "no"
    print(f"auto_fetch_lyrics: {auto_state}", file=out)
    print(f"online_lookup_notes: {notes_state}", file=out)
    print(f"lyricsmith_available: {available}", file=out)
    return EXIT_OK


def run_lyrics_never_search(
    args: argparse.Namespace,
    home: Path,
    out: TextIO,
    err: TextIO,
    *,
    uid: int | None = None,
) -> int:
    """Mark a track as never-search via `POST /1/lyrics-never-search`."""
    key, code = _resolve_key(args.key, home, err)
    if key is None:
        return code
    try:
        response = rl_client.post_lyrics_never_search(home, key, uid=uid)
    except _CANNOT_RUN as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    if not response.ok:
        _complain(err, home, response.error_message)
        return EXIT_REFUSED
    print(f"ok: never search {key}", file=out)
    return EXIT_OK


def run_open(
    args: argparse.Namespace,
    home: Path,
    out: TextIO,
    err: TextIO,
    *,
    opener: Callable[[str], bool] = webbrowser.open,
) -> int:
    """Print or open the relay's loopback live-page URL in the default browser."""
    try:
        port = rl_client.relay_port(home)
    except rl_config.RelayConfigError as error:
        _complain(err, home, str(error))
        return EXIT_ERROR
    url = rl_client.loopback_url(port)
    if args.print_only:
        print(url, file=out)
        return EXIT_OK
    if not opener(url):
        _complain(err, home, f"could not open browser for {url}")
        return EXIT_REFUSED
    print(url, file=out)
    return EXIT_OK
