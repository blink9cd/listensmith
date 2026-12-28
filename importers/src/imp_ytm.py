"""Google Takeout YouTube Music `watch-history.json` parser.

Parses Takeout watch-history exports (single JSON file, Takeout ZIP archive, or
extracted directory) into contract-shaped foreign listen dicts for `imp_pipeline`.

Entry point assumptions: imported with `importers/src` on `sys.path`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import imp_pipeline
import store_layout

#: Canonical importer source key.
SOURCE_NAME: Final = "ytm"
#: Contract `submission_client` identifier for YouTube Music imports.
CLIENT_NAME: Final = "listensmith_import_ytm"

_YTM_HEADER: Final = "YouTube Music"
_WATCHED_PREFIX: Final = "Watched "
_REMOVED_TITLE: Final = "a video that has been removed"
_TOPIC_SUFFIX: Final = " - Topic"
_MUSIC_SERVICE: Final = "music.youtube.com"
_MEDIA_PLAYER: Final = "YouTube Music"
_WATCH_HISTORY_SUFFIX: Final = "watch-history.json"
_MAX_DIR_DEPTH: Final = 4


def _is_watch_history_name(name: str) -> bool:
    """True when `name`'s basename ends with `watch-history.json` (case-insensitive)."""
    base = PurePosixPath(name.replace("\\", "/")).name.lower()
    if base.startswith("._"):
        return False
    return base.endswith(_WATCH_HISTORY_SUFFIX)


def _extract_title(entry: dict[str, object]) -> str | None:
    """Extract a normalized track title, or None when missing or removed."""
    raw_title = entry.get("title")
    if not isinstance(raw_title, str):
        return None
    title = raw_title.lstrip()
    if title.startswith(_WATCHED_PREFIX):
        title = title[len(_WATCHED_PREFIX) :]
    title = title.strip()
    if not title or title.lower() == _REMOVED_TITLE:
        return None
    return title


def _extract_artist(entry: dict[str, object]) -> str | None:
    """Extract a normalized artist name from `subtitles[0]['name']`, or None."""
    subtitles = entry.get("subtitles")
    if not isinstance(subtitles, list) or not subtitles:
        return None
    first = subtitles[0]
    if not isinstance(first, dict):
        return None
    raw_name = first.get("name")
    if not isinstance(raw_name, str):
        return None
    name = raw_name.rstrip()
    if name.endswith(_TOPIC_SUFFIX):
        name = name[: -len(_TOPIC_SUFFIX)]
    name = name.strip()
    return name or None


def _extract_origin_url(entry: dict[str, object]) -> str | None:
    """Return `titleUrl` when it is a non-empty `http://` or `https://` URL."""
    raw_url = entry.get("titleUrl")
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    if not url.startswith(("https://", "http://")):
        return None
    return url


def _parse_entry(
    entry: dict[str, object], *, client_version: str
) -> tuple[imp_pipeline.Listen | None, str | None]:
    """Parse one watch-history dict into `(listen, None)` or `(None, skip_reason)`."""
    if entry.get("header") != _YTM_HEADER:
        return None, "non_ytm"

    raw_time = entry.get("time")
    listened_at = (
        imp_pipeline.parse_iso_timestamp(raw_time)
        if isinstance(raw_time, str)
        else None
    )
    if listened_at is None:
        return None, "invalid_timestamp"

    title = _extract_title(entry)
    artist = _extract_artist(entry)
    if title is None or artist is None:
        return None, "missing_metadata"

    extra_info: dict[str, object] = {
        "music_service": _MUSIC_SERVICE,
        "media_player": _MEDIA_PLAYER,
    }
    origin_url = _extract_origin_url(entry)
    if origin_url is not None:
        extra_info["origin_url"] = origin_url

    try:
        listen = imp_pipeline.build_listen(
            listened_at=listened_at,
            artist_name=artist,
            track_name=title,
            submission_client=CLIENT_NAME,
            submission_client_version=client_version,
            extra_info=extra_info,
        )
    except imp_pipeline.InputError:
        return None, "invalid_metadata"
    return listen, None


# fuzz-target
def parse_ytm_json_bytes(
    raw: bytes, *, client_version: str = "0.1.0"
) -> imp_pipeline.ParseOutcome:
    """Parse raw UTF-8 Google Takeout `watch-history.json` bytes into a `ParseOutcome`."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"invalid UTF-8: {error}",),
        )

    try:
        payload = json.loads(text, parse_constant=store_layout.reject_constant)
    except (json.JSONDecodeError, RecursionError, ValueError) as error:
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=(f"invalid JSON: {error}",),
        )

    if not isinstance(payload, list) or not all(
        isinstance(item, dict) for item in payload
    ):
        return imp_pipeline.ParseOutcome(
            source=SOURCE_NAME,
            listens=(),
            skipped={},
            errors=("expected JSON array of watch-history objects",),
        )

    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    for entry in payload:
        listen, skip_reason = _parse_entry(entry, client_version=client_version)
        if skip_reason is not None:
            skipped[skip_reason] = skipped.get(skip_reason, 0) + 1
        elif (
            listen is not None
        ):  # pragma: no branch - _parse_entry returns one of the two
            listens.append(listen)

    return imp_pipeline.ParseOutcome(
        source=SOURCE_NAME,
        listens=tuple(listens),
        skipped=skipped,
        errors=(),
    )


def _parse_labeled(
    label: str, raw: bytes, *, client_version: str
) -> imp_pipeline.ParseOutcome:
    """Parse one file's bytes and prefix any reported errors with `label`."""
    outcome = parse_ytm_json_bytes(raw, client_version=client_version)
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
    """Combine multiple per-file `ParseOutcome` results into one aggregate outcome."""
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


def _find_dir_watch_history_files(root: Path) -> list[Path]:
    """Find `*watch-history.json` files in `root` up to `_MAX_DIR_DEPTH` levels deep."""
    matches: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.relative_to(root).parts)
        dirnames.sort()
        if depth >= _MAX_DIR_DEPTH:
            dirnames.clear()
        for filename in sorted(filenames):
            if _is_watch_history_name(filename):
                matches.append(current / filename)
    return matches


def load_ytm_export(
    path: Path, *, client_version: str = "0.1.0"
) -> imp_pipeline.ParseOutcome:
    """Load and parse a YouTube Music Takeout JSON file, ZIP archive, or directory."""
    if not path.exists():
        raise imp_pipeline.InputError(f"{path}: path not found")

    if path.is_dir():
        files = _find_dir_watch_history_files(path)
        if not files:
            raise imp_pipeline.InputError(f"{path}: no watch-history.json found")
        outcomes = [
            _parse_labeled(
                str(file_path.relative_to(path)),
                imp_pipeline.read_regular_bytes(file_path),
                client_version=client_version,
            )
            for file_path in files
        ]
        return _merge_outcomes(outcomes)

    suffix = path.suffix.lower()
    if suffix == ".zip":
        outcomes = [
            _parse_labeled(member_name, raw, client_version=client_version)
            for member_name, raw in imp_pipeline.iter_zip_members(
                path, predicate=_is_watch_history_name
            )
        ]
        if not outcomes:
            raise imp_pipeline.InputError(
                f"{path}: no watch-history.json found in archive"
            )
        return _merge_outcomes(outcomes)

    if suffix == ".json":
        raw = imp_pipeline.read_regular_bytes(path)
        return _parse_labeled(path.name, raw, client_version=client_version)

    raise imp_pipeline.InputError(
        f"{path}: expected a .json file, .zip archive, or directory"
    )
