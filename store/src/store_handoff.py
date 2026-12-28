"""Handoff export: write one `listensmith-export/2` generation to a chosen folder.

Unlike the scheduled daily export in `store_export`, a handoff export targets a caller-chosen
`--output` folder directly, never reads `export_destination`, never updates `last.json`, and
never prunes older generations. When `--since` is given, it filters submissions, baselines,
and corrections to those on or after the cutoff while keeping the generation self-consistent
so `store import` can merge it cleanly into another machine's store.

Entry point assumptions: imported only, with the caller owning the database connection and
supplying a timezone-aware clock.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Final

import store_config
import store_correct
import store_db
import store_export
import store_layout
from store_export import ExportError

_UNIX_SECONDS: Final = re.compile(r"-?[0-9]+")
_BARE_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_RFC3339: Final = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})"
)
_INVALID_SINCE: Final = "invalid --since value; use YYYY-MM-DD, an RFC 3339 timestamp, or Unix integer seconds"
_FILTERED_SUBMISSIONS: Final = (
    "SELECT s.id, s.body FROM submissions s "
    "WHERE EXISTS ("
    "SELECT 1 FROM listens l WHERE l.submission_id = s.id AND l.listened_at >= ?"
    ") ORDER BY s.id"
)
_FILTERED_BASELINES_BODY: Final = (
    "SELECT sha256, body FROM baselines WHERE captured_at >= ? ORDER BY id"
)
_FILTERED_BASELINES_META: Final = (
    "SELECT sha256, captured_at, loaded_at FROM baselines "
    "WHERE captured_at >= ? ORDER BY id"
)


def parse_since(value: str) -> int:
    """Parse `--since` as Unix epoch seconds: bare YYYY-MM-DD (UTC), RFC 3339, or integer."""
    text = value.strip()
    if _UNIX_SECONDS.fullmatch(text):
        parsed = int(text)
        if not store_db.fits(parsed):
            raise ExportError(_INVALID_SINCE)
        return parsed
    if _BARE_DATE.fullmatch(text):
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise ExportError(_INVALID_SINCE) from None
        return int(
            datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()
        )
    if _RFC3339.fullmatch(text):
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            raise ExportError(_INVALID_SINCE) from None
        return int(moment.timestamp())
    raise ExportError(_INVALID_SINCE)


def _filtered_sidecar(
    conn: sqlite3.Connection, since: int | None
) -> tuple[bytes, int, int]:
    """The sidecar bytes and counts, optionally filtered to records on or after `since`."""
    if since is None:
        return store_export.sidecar_bytes(conn)
    corrections = [
        dataclasses.asdict(c)
        for c in store_correct.list_corrections(conn)
        if c.made_at >= since or (c.undone_at is not None and c.undone_at >= since)
    ]
    rows = conn.execute(_FILTERED_BASELINES_META, (since,))
    baselines = [
        {"sha256": digest, "captured_at": captured, "loaded_at": loaded}
        for digest, captured, loaded in rows
    ]
    document = {
        "format": store_layout.SIDECAR_FORMAT,
        "corrections": corrections,
        "baselines": baselines,
    }
    return (
        json.dumps(document, sort_keys=True).encode("utf-8"),
        len(corrections),
        len(baselines),
    )


def _prepare_output(output: Path) -> None:
    """Ensure `output` is a new or empty folder; ExportError if non-empty or not a folder."""
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ExportError("the handoff output path is not a folder")
    if output.exists():
        if any(output.iterdir()):
            raise ExportError("the handoff output folder is not empty")
        return
    store_config.make_private_folder(output)


def write_handoff(
    conn: sqlite3.Connection,
    *,
    output: Path,
    now: datetime,
    since: int | None,
) -> Path:
    """Write and confirm one `listensmith-export/2` generation directly into `output`."""
    store_export.require_aware(now)
    _prepare_output(output)
    store_export.make_private_folder_exclusive(output / store_layout.LISTENS_DIR)
    store_export.make_private_folder_exclusive(output / store_layout.BASELINES_DIR)
    digests: dict[str, str] = {}
    sub_rows = (
        conn.execute("SELECT id, body FROM submissions ORDER BY id")
        if since is None
        else conn.execute(_FILTERED_SUBMISSIONS, (since,))
    )
    for submission_id, body in sub_rows:
        name = store_export.listens_name(submission_id)
        digests[name] = store_export.put(output, name, body)
    submissions = len(digests)
    base_rows = (
        conn.execute("SELECT sha256, body FROM baselines ORDER BY id")
        if since is None
        else conn.execute(_FILTERED_BASELINES_BODY, (since,))
    )
    for digest, body in base_rows:
        name = store_layout.baseline_name(digest)
        digests[name] = store_export.put(output, name, body)
    sidecar, corrections, baselines = _filtered_sidecar(conn, since)
    digests[store_layout.SIDECAR_NAME] = store_export.put(
        output, store_layout.SIDECAR_NAME, sidecar
    )
    manifest = store_export.manifest_bytes(
        digests, now, (submissions, corrections, baselines)
    )
    manifest_digest = store_export.put(output, store_layout.MANIFEST_NAME, manifest)
    store_export.confirm(
        output, {**digests, store_layout.MANIFEST_NAME: manifest_digest}
    )
    return output
