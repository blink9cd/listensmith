"""Spotify Extended Streaming History parser for Listensmith imports.

Parses Spotify Extended Streaming History JSON payloads (`Streaming_History_Audio_*.json`)
from a single JSON file, a ZIP archive, or a directory into contract-shaped foreign listen
dicts via `imp_pipeline`.

Spotify Extended History omits track total duration, so this parser intentionally omits
`duration_played_ms` (avoiding `store_count`'s 4-minute fallback) while still filtering
plays shorter than `min_seconds`.

Entry point assumptions: imported by `importers.py` or tests with `src/` on `sys.path`.
"""

from __future__ import annotations

import fnmatch
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import imp_pipeline
import store_layout

#: Source identifier recorded in `ParseOutcome.source`.
SOURCE_NAME: Final = "spotify"
#: `submission_client` identifier recorded in `additional_info`.
CLIENT_NAME: Final = "listensmith_import_spotify"
#: Minimum milliseconds-played threshold, in seconds, before a play is kept.
DEFAULT_MIN_SECONDS: Final = 30

_MUSIC_SERVICE: Final = "spotify.com"
_MEDIA_PLAYER: Final = "Spotify"
_TRACK_URI_PREFIX: Final = "spotify:track:"
_TRACK_URL_PREFIX: Final = "https://open.spotify.com/track/"
_AUDIO_HISTORY_GLOB: Final = "*streaming_history_audio_*.json"
_MAX_DIR_DEPTH: Final = 4


def _non_empty_str(value: object) -> str | None:
    """Return a stripped string when `value` is a non-blank `str`, else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _parse_ms_played(value: object) -> int | None:
    """Return `value` when it is a non-negative `int` (excluding `bool`), else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _track_url_from_uri(raw_uri: object) -> str | None:
    """Convert a `spotify:track:<id>` URI into its open.spotify.com URL, or None."""
    if not isinstance(raw_uri, str) or not raw_uri.startswith(_TRACK_URI_PREFIX):
        return None
    track_id = raw_uri[len(_TRACK_URI_PREFIX) :].strip()
    if not track_id:
        return None
    return f"{_TRACK_URL_PREFIX}{track_id}"


def _convert_entry(
    entry: Mapping[str, object],
    *,
    min_ms: int,
    include_podcasts: bool,
    client_version: str,
) -> imp_pipeline.Listen | str:
    """Convert one Spotify history dict into a listen dict, or a skip-reason string."""
    raw_ts = entry.get("ts")
    listened_at = (
        imp_pipeline.parse_iso_timestamp(raw_ts) if isinstance(raw_ts, str) else None
    )
    if listened_at is None:
        return "invalid_timestamp"

    ms_played = _parse_ms_played(entry.get("ms_played"))
    if ms_played is None or ms_played < min_ms:
        return "too_short"

    track_name = _non_empty_str(entry.get("master_metadata_track_name"))
    artist_name = _non_empty_str(entry.get("master_metadata_album_artist_name"))
    if track_name is not None and artist_name is not None:
        extra: dict[str, object] = {
            "music_service": _MUSIC_SERVICE,
            "media_player": _MEDIA_PLAYER,
        }
        track_url = _track_url_from_uri(entry.get("spotify_track_uri"))
        if track_url is not None:
            extra["spotify_id"] = track_url
            extra["origin_url"] = track_url
        try:
            return imp_pipeline.build_listen(
                listened_at=listened_at,
                artist_name=artist_name,
                track_name=track_name,
                release_name=_non_empty_str(
                    entry.get("master_metadata_album_album_name")
                ),
                submission_client=CLIENT_NAME,
                submission_client_version=client_version,
                extra_info=extra,
            )
        except imp_pipeline.InputError:
            return "invalid_metadata"

    episode_name = _non_empty_str(entry.get("episode_name"))
    show_name = _non_empty_str(entry.get("episode_show_name"))
    if episode_name is not None and show_name is not None:
        if not include_podcasts:
            return "podcast"
        try:
            return imp_pipeline.build_listen(
                listened_at=listened_at,
                artist_name=show_name,
                track_name=episode_name,
                submission_client=CLIENT_NAME,
                submission_client_version=client_version,
                extra_info={
                    "music_service": _MUSIC_SERVICE,
                    "media_player": _MEDIA_PLAYER,
                    "ls_media_type": "podcast",
                },
            )
        except imp_pipeline.InputError:
            return "invalid_metadata"

    return "missing_metadata"


# fuzz-target
def parse_spotify_json_bytes(
    raw: bytes,
    *,
    min_seconds: int = DEFAULT_MIN_SECONDS,
    include_podcasts: bool = False,
    client_version: str = "0.1.0",
) -> imp_pipeline.ParseOutcome:
    """Parse raw UTF-8 JSON bytes from a Spotify Extended Streaming History file."""
    if min_seconds < 0:
        raise ValueError("min_seconds must be >= 0")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"invalid UTF-8 JSON ({error.reason})",),
        )

    try:
        decoded: object = json.loads(text, parse_constant=store_layout.reject_constant)
    except (json.JSONDecodeError, RecursionError, ValueError) as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"invalid JSON ({error})",),
        )

    if not isinstance(decoded, list) or any(
        not isinstance(item, dict) for item in decoded
    ):
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=("Spotify history JSON must be a list of objects",),
        )

    min_ms = min_seconds * 1000
    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    for entry in decoded:
        result = _convert_entry(
            entry,
            min_ms=min_ms,
            include_podcasts=include_podcasts,
            client_version=client_version,
        )
        if isinstance(result, str):
            skipped[result] = skipped.get(result, 0) + 1
        else:
            listens.append(result)

    return imp_pipeline.ParseOutcome(
        source=SOURCE_NAME,
        listens=tuple(listens),
        skipped=skipped,
        errors=(),
    )


def _is_audio_history_name(name: str) -> bool:
    """True when `name`'s basename matches `*Streaming_History_Audio_*.json`."""
    base = PurePosixPath(name.replace("\\", "/")).name.lower()
    if base.startswith("._"):
        return False
    return fnmatch.fnmatchcase(base, _AUDIO_HISTORY_GLOB)


def _find_dir_audio_history_files(root: Path) -> list[Path]:
    """Find matching Spotify audio history JSON files up to `_MAX_DIR_DEPTH` levels deep."""
    matches: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        dirnames.sort()
        if depth >= _MAX_DIR_DEPTH:
            dirnames.clear()
        for filename in sorted(filenames):
            if _is_audio_history_name(filename):
                matches.append(current / filename)
    return matches


def _parse_labeled(
    label: str,
    raw: bytes,
    *,
    min_seconds: int,
    include_podcasts: bool,
    client_version: str,
) -> imp_pipeline.ParseOutcome:
    """Parse one file's bytes and prefix any reported errors with `label`."""
    outcome = parse_spotify_json_bytes(
        raw,
        min_seconds=min_seconds,
        include_podcasts=include_podcasts,
        client_version=client_version,
    )
    if not outcome.errors:
        return outcome
    return imp_pipeline.ParseOutcome(
        source=outcome.source,
        listens=outcome.listens,
        skipped=outcome.skipped,
        errors=tuple(f"{label}: {err}" for err in outcome.errors),
    )


def _merge_outcomes(
    outcomes: Sequence[imp_pipeline.ParseOutcome],
) -> imp_pipeline.ParseOutcome:
    """Combine multiple per-file `ParseOutcome` values into a single outcome."""
    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    errors: list[str] = []
    for outcome in outcomes:
        listens.extend(outcome.listens)
        for reason, count in outcome.skipped.items():
            skipped[reason] = skipped.get(reason, 0) + count
        errors.extend(outcome.errors)
    return imp_pipeline.ParseOutcome(
        source=SOURCE_NAME,
        listens=tuple(listens),
        skipped=skipped,
        errors=tuple(errors),
    )


def load_spotify_export(
    path: Path,
    *,
    min_seconds: int = DEFAULT_MIN_SECONDS,
    include_podcasts: bool = False,
    client_version: str = "0.1.0",
) -> imp_pipeline.ParseOutcome:
    """Load Spotify Extended Streaming History from a JSON file, ZIP archive, or directory."""
    if min_seconds < 0:
        raise ValueError("min_seconds must be >= 0")
    if not path.exists():
        raise imp_pipeline.InputError(f"{path}: path not found")

    if path.is_dir():
        files = _find_dir_audio_history_files(path)
        if not files:
            raise imp_pipeline.InputError(
                f"{path}: no Streaming_History_Audio_*.json files found"
            )
        outcomes = [
            _parse_labeled(
                str(child.relative_to(path)),
                imp_pipeline.read_regular_bytes(child),
                min_seconds=min_seconds,
                include_podcasts=include_podcasts,
                client_version=client_version,
            )
            for child in files
        ]
        return _merge_outcomes(outcomes)

    if path.suffix.lower() == ".zip":
        outcomes = [
            _parse_labeled(
                member_name,
                raw,
                min_seconds=min_seconds,
                include_podcasts=include_podcasts,
                client_version=client_version,
            )
            for member_name, raw in imp_pipeline.iter_zip_members(
                path, predicate=_is_audio_history_name
            )
        ]
        if not outcomes:
            raise imp_pipeline.InputError(
                f"{path}: no Streaming_History_Audio_*.json files found in archive"
            )
        return _merge_outcomes(outcomes)

    raw = imp_pipeline.read_regular_bytes(path)
    return parse_spotify_json_bytes(
        raw,
        min_seconds=min_seconds,
        include_podcasts=include_podcasts,
        client_version=client_version,
    )
