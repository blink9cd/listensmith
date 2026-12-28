"""Apple Music Privacy Export CSV and ZIP history parser for Listensmith.

Parses `Apple Music Play Activity*.csv` files (standalone, inside a Privacy Export ZIP
archive, or inside an extracted directory) into contract-shaped foreign listen dicts.

Entry point assumptions: imported with `importers/src/` on `sys.path`.
"""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import imp_pipeline

#: Canonical source identifier reported in `ParseOutcome` and import summaries.
SOURCE_NAME: Final = "apple-music"
#: `submission_client` identifier recorded on imported Apple Music listens.
CLIENT_NAME: Final = "listensmith_import_apple_music"

_MUSIC_SERVICE: Final = "music.apple.com"
_MEDIA_PLAYER: Final = "Apple Music"
_PLAY_END_EVENT: Final = "PLAY_END"
#: Minimum play duration (ms) required when total track duration is absent.
_MIN_FALLBACK_PLAY_MS: Final = 30_000
_PLAY_ACTIVITY_NEEDLE: Final = "apple music play activity"
_MAX_DIR_DEPTH: Final = 4

_COL_EVENT_TYPE: Final = "Event Type"
_COL_EVENT_END: Final = "Event End Timestamp"
_COL_EVENT_START: Final = "Event Start Timestamp"
_COL_SONG_NAME: Final = "Song Name"
_COL_ARTIST_NAME: Final = "Artist Name"
_COL_CONTAINER_NAME: Final = "Container Name"
_COL_ALBUM_NAME: Final = "Album Name"
_COL_MEDIA_DURATION: Final = "Media Duration In Milliseconds"
_COL_PLAY_DURATION: Final = "Play Duration Milliseconds"


def _cell(row: Mapping[str | None, object], key: str) -> str:
    """Return a stripped string cell value from a CSV row, or an empty string."""
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _parse_duration_ms(raw: str) -> int | None:
    """Parse a non-negative millisecond integer clamped to contract bounds."""
    stripped = raw.strip()
    if not (stripped.isascii() and stripped.isdigit()):
        return None
    try:
        value = int(stripped)
    except ValueError:
        return None
    return imp_pipeline.clamp_duration_ms(value)


def _has_required_headers(fieldnames: Sequence[str] | None) -> bool:
    """True when the CSV header has Song Name and at least one event timestamp column."""
    if not fieldnames:
        return False
    columns = set(fieldnames)
    return _COL_SONG_NAME in columns and (
        _COL_EVENT_END in columns or _COL_EVENT_START in columns
    )


def _parse_row(
    row: Mapping[str | None, object], *, client_version: str
) -> imp_pipeline.Listen | str:
    """Convert one CSV row into a contract-shaped listen dict or a skip-reason string."""
    event_type = _cell(row, _COL_EVENT_TYPE)
    if event_type.upper() != _PLAY_END_EVENT:
        return "non_play_event"

    listened_at = imp_pipeline.parse_iso_timestamp(_cell(row, _COL_EVENT_END))
    if listened_at is None:
        listened_at = imp_pipeline.parse_iso_timestamp(_cell(row, _COL_EVENT_START))
    if listened_at is None:
        return "invalid_timestamp"

    track_name = _cell(row, _COL_SONG_NAME)
    artist_name = _cell(row, _COL_ARTIST_NAME)
    if not track_name or not artist_name:
        return "missing_metadata"

    raw_duration_ms = _parse_duration_ms(_cell(row, _COL_MEDIA_DURATION))
    duration_ms = raw_duration_ms if raw_duration_ms else None
    duration_played_ms = _parse_duration_ms(_cell(row, _COL_PLAY_DURATION))
    if duration_played_ms == 0:
        return "zero_duration"

    extra_info: dict[str, object] = {
        "music_service": _MUSIC_SERVICE,
        "media_player": _MEDIA_PLAYER,
    }
    if duration_ms is not None:
        extra_info["duration_ms"] = duration_ms
        if duration_played_ms is not None:
            extra_info["duration_played_ms"] = duration_played_ms
    elif duration_played_ms is not None and duration_played_ms < _MIN_FALLBACK_PLAY_MS:
        # Without total track duration, enforce a 30s floor and omit duration_played_ms
        # so downstream counting does not apply a 4-minute fallback to shorter tracks.
        return "too_short"

    release_name = (
        _cell(row, _COL_ALBUM_NAME) or _cell(row, _COL_CONTAINER_NAME) or None
    )
    return imp_pipeline.build_listen(
        listened_at=listened_at,
        artist_name=artist_name,
        track_name=track_name,
        release_name=release_name,
        submission_client=CLIENT_NAME,
        submission_client_version=client_version,
        extra_info=extra_info,
    )


# fuzz-target
def parse_apple_music_csv_bytes(
    raw: bytes, *, client_version: str = "0.1.0"
) -> imp_pipeline.ParseOutcome:
    """Parse raw Apple Music Play Activity CSV bytes into a `ParseOutcome`."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"invalid UTF-8 encoding ({error.reason})",),
        )

    reader = csv.DictReader(io.StringIO(text, newline=""))
    try:
        fieldnames = reader.fieldnames
    except csv.Error as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"malformed CSV header ({error})",),
        )

    if not _has_required_headers(fieldnames):
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(
                "missing required columns: expected 'Song Name' and "
                "'Event End Timestamp' or 'Event Start Timestamp'",
            ),
        )

    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    errors: list[str] = []
    try:
        for row in reader:
            parsed = _parse_row(row, client_version=client_version)
            if isinstance(parsed, str):
                skipped[parsed] = skipped.get(parsed, 0) + 1
            else:
                listens.append(parsed)
    except csv.Error as error:
        errors.append(f"malformed CSV row ({error})")

    return imp_pipeline.ParseOutcome(
        source=SOURCE_NAME,
        listens=tuple(listens),
        skipped=skipped,
        errors=tuple(errors),
    )


def _is_play_activity_csv(member_name: str) -> bool:
    """True when the basename matches `*Apple Music Play Activity*.csv`."""
    basename = PurePosixPath(member_name.replace("\\", "/")).name.lower()
    if basename.startswith("._"):
        return False
    return _PLAY_ACTIVITY_NEEDLE in basename and basename.endswith(".csv")


def _merge_outcomes(
    items: Sequence[tuple[str, imp_pipeline.ParseOutcome]],
) -> imp_pipeline.ParseOutcome:
    """Combine multiple per-file `ParseOutcome` values into a single outcome."""
    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    errors: list[str] = []
    for label, outcome in items:
        listens.extend(outcome.listens)
        for reason, count in outcome.skipped.items():
            skipped[reason] = skipped.get(reason, 0) + count
        for err in outcome.errors:
            errors.append(f"{label}: {err}")
    return imp_pipeline.ParseOutcome(
        source=SOURCE_NAME,
        listens=tuple(listens),
        skipped=skipped,
        errors=tuple(errors),
    )


def _find_dir_play_activity_csvs(root: Path) -> list[Path]:
    """Find Apple Music Play Activity CSV files up to `_MAX_DIR_DEPTH` levels deep."""
    matches: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        dirnames.sort()
        if depth >= _MAX_DIR_DEPTH:
            dirnames.clear()
        for filename in sorted(filenames):
            if _is_play_activity_csv(filename):
                matches.append(current / filename)
    return matches


def load_apple_music_export(
    path: Path, *, client_version: str = "0.1.0"
) -> imp_pipeline.ParseOutcome:
    """Load an Apple Music export from a CSV file, ZIP archive, or directory."""
    if not path.exists():
        raise imp_pipeline.InputError(f"{path}: path does not exist")

    if path.is_dir():
        csv_files = _find_dir_play_activity_csvs(path)
        if not csv_files:
            raise imp_pipeline.InputError(
                f"{path}: no matching Apple Music Play Activity CSV files found"
            )
        outcomes = [
            (
                str(csv_file.relative_to(path)),
                parse_apple_music_csv_bytes(
                    imp_pipeline.read_regular_bytes(csv_file),
                    client_version=client_version,
                ),
            )
            for csv_file in csv_files
        ]
        return _merge_outcomes(outcomes)

    if path.suffix.lower() == ".zip":
        outcomes = [
            (
                member_name,
                parse_apple_music_csv_bytes(raw, client_version=client_version),
            )
            for member_name, raw in imp_pipeline.iter_zip_members(
                path, predicate=_is_play_activity_csv
            )
        ]
        if not outcomes:
            raise imp_pipeline.InputError(
                f"{path}: no matching Apple Music Play Activity CSV files found in archive"
            )
        return _merge_outcomes(outcomes)

    raw = imp_pipeline.read_regular_bytes(path)
    return parse_apple_music_csv_bytes(raw, client_version=client_version)
