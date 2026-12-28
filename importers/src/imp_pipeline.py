"""Shared history-import pipeline: parsing helpers, safe file/ZIP reading, batching, and delivery.

Every source importer emits a `ParseOutcome` of contract-shaped foreign listen dicts
(without `ls_play_id`, so `store` derives deterministic repeat keys). This module chunks
those listens into `listen_type: "import"` submissions (at most 1000 per batch), validates
them against the contract, and either ingests them into the local SQLite store or writes
atomic JSON batch files for inspection or `store import`.

Entry point assumptions: imported by `importers.py` and source parsers with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import stat
import time
import urllib.parse
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, cast

import imp_libs  # noqa: F401 - bootstraps store, contract, and shared utilities
import atomic_write
import contract
import store_db
import store_ingest

#: Earliest `listened_at` allowed by `contract/schemas/common.schema.json`.
MIN_LISTENED_AT: Final = 1033430400
#: Latest `listened_at` allowed by `contract/schemas/common.schema.json`.
MAX_LISTENED_AT: Final = 253402300799
#: Maximum duration in milliseconds allowed by the contract (24 days).
MAX_DURATION_MS: Final = 2073600000
#: Contract batch ceiling for `listen_type: "import"` payloads.
MAX_BATCH_SIZE: Final = 1000
#: Default single-file read ceiling (64 MiB) to bound memory on untrusted exports.
DEFAULT_MAX_FILE_BYTES: Final = 64 * 1024 * 1024
#: Default total uncompressed bytes read from one ZIP archive (256 MiB).
DEFAULT_MAX_ZIP_TOTAL_BYTES: Final = 256 * 1024 * 1024
#: Default maximum number of matching members read from one ZIP archive.
DEFAULT_MAX_ZIP_MEMBERS: Final = 2000
#: Streaming read chunk size (64 KiB) when extracting ZIP members.
_ZIP_CHUNK_BYTES: Final = 65536
_OPEN_READ_FLAGS: Final = (
    os.O_RDONLY
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_NOCTTY", 0)
)
_UNIX_EPOCH: Final = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
_ONE_SECOND: Final = datetime.timedelta(seconds=1)

_WINDOWS_DRIVE_RE: Final = re.compile(r"^[A-Za-z]:")
_UUID_RE: Final = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

Listen = dict[str, object]
Submission = dict[str, object]


class InputError(Exception):
    """An input path or archive could not be read safely."""


@dataclass(frozen=True)
class ParseOutcome:
    """Result of parsing one external history source into contract-shaped listens."""

    source: str
    listens: tuple[Listen, ...]
    skipped: Mapping[str, int]
    errors: tuple[str, ...]


@dataclass(frozen=True)
class ImportSummary:
    """Delivery outcome after ingesting into a store, writing batches, or dry-running."""

    source: str
    parsed: int
    accepted: int
    repeats: int
    conflicts: int
    refused: int
    written_files: int
    skipped: Mapping[str, int]
    errors: tuple[str, ...]
    dry_run: bool


# fuzz-target
def parse_iso_timestamp(raw: str) -> int | None:
    """Parse a timezone-aware ISO-8601 timestamp into contract-bounded Unix seconds."""
    text = raw.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    seconds = (parsed - _UNIX_EPOCH) // _ONE_SECOND
    if seconds < MIN_LISTENED_AT or seconds > MAX_LISTENED_AT:
        return None
    return seconds


def normalize_uuid(raw: str) -> str | None:
    """Return a lowercase canonical UUID string, or None when invalid."""
    text = raw.strip()
    if not _UUID_RE.match(text):
        return None
    return text.lower()


def clamp_duration_ms(value: int | None) -> int | None:
    """Return `value` when within contract bounds (`0..MAX_DURATION_MS`), else None."""
    if value is None or value < 0 or value > MAX_DURATION_MS:
        return None
    return value


def build_listen(
    *,
    listened_at: int,
    artist_name: str,
    track_name: str,
    release_name: str | None = None,
    submission_client: str,
    submission_client_version: str,
    extra_info: Mapping[str, object] | None = None,
) -> Listen:
    """Build one contract-shaped foreign listen dict (no `ls_play_id`)."""
    info: dict[str, object] = {
        "submission_client": submission_client,
        "submission_client_version": submission_client_version,
    }
    if extra_info:
        for key, value in extra_info.items():
            if value is not None:
                info[key] = value
    track_meta: dict[str, object] = {
        "artist_name": artist_name.strip(),
        "track_name": track_name.strip(),
        "additional_info": info,
    }
    if release_name is not None and release_name.strip():
        track_meta["release_name"] = release_name.strip()
    listen: Listen = {"listened_at": listened_at, "track_metadata": track_meta}
    try:
        json.dumps(listen, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as error:
        raise InputError(
            "listen contains invalid Unicode surrogate characters"
        ) from error
    return listen


def read_regular_bytes(path: Path, *, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> bytes:
    """Read a regular file up to `max_bytes`, refusing non-regular files and oversizes."""
    if path.is_symlink():
        raise InputError(f"{path}: symbolic links are not allowed")
    try:
        fd = os.open(path, _OPEN_READ_FLAGS)
    except OSError as error:
        raise InputError(f"{path}: cannot open ({error.strerror or error})") from error
    try:
        st_info = os.fstat(fd)
        if not stat.S_ISREG(st_info.st_mode):
            raise InputError(f"{path}: not a regular file")
        if st_info.st_size > max_bytes:
            raise InputError(f"{path}: exceeds size limit of {max_bytes} bytes")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:  # pragma: no cover - file grew past fstat check
                raise InputError(f"{path}: exceeds size limit of {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def redact_secret(text: str, secret: str) -> str:
    """Replace raw and URL-encoded forms of `secret` in `text` with `<redacted>`."""
    if not secret:
        return text
    result = text
    for variant in (
        secret,
        urllib.parse.quote_plus(secret),
        urllib.parse.quote(secret, safe=""),
    ):
        result = result.replace(variant, "<redacted>")
    return result


def _is_safe_zip_member(name: str) -> bool:
    """True when a ZIP member path is relative, non-empty, and free of `..` or drive letters."""
    if not name or name.startswith(("/", "\\")) or _WINDOWS_DRIVE_RE.match(name):
        return False
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return bool(parts) and ".." not in parts


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    archive: Path,
    max_member_bytes: int,
    max_total_bytes: int,
    prior_total_bytes: int,
) -> tuple[bytes, int]:
    """Stream one ZIP member in 64 KiB chunks while enforcing member and total byte caps."""
    chunks: list[bytes] = []
    member_bytes = 0
    total_bytes = prior_total_bytes
    try:
        with zf.open(info) as stream:
            while True:
                chunk = stream.read(_ZIP_CHUNK_BYTES)
                if not chunk:
                    break
                member_bytes += len(chunk)
                if member_bytes > max_member_bytes:
                    raise InputError(
                        f"{archive}:{info.filename}: exceeds {max_member_bytes} bytes"
                    )
                total_bytes += len(chunk)
                if total_bytes > max_total_bytes:
                    raise InputError(
                        f"{archive}: total extracted bytes exceed {max_total_bytes}"
                    )
                chunks.append(chunk)
    except (
        zipfile.BadZipFile,
        RuntimeError,
        NotImplementedError,
        zlib.error,
        EOFError,
        OSError,
    ) as error:
        raise InputError(
            f"cannot read ZIP member {info.filename!r}: {error}"
        ) from error
    return b"".join(chunks), total_bytes


def iter_zip_members(
    archive: Path,
    *,
    predicate: Callable[[str], bool],
    max_member_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_MAX_ZIP_TOTAL_BYTES,
    max_members: int = DEFAULT_MAX_ZIP_MEMBERS,
) -> Iterator[tuple[str, bytes]]:
    """Yield `(name, raw_bytes)` for safe matching ZIP members within strict size caps."""
    if archive.is_symlink():
        raise InputError(f"{archive}: symbolic links are not allowed")
    try:
        fd = os.open(archive, _OPEN_READ_FLAGS)
    except OSError as error:
        raise InputError(
            f"{archive}: archive not found or cannot open ({error})"
        ) from error
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(f"{archive}: archive is not a regular file")
    except BaseException:
        os.close(fd)
        raise

    with os.fdopen(fd, "rb") as stream:
        try:
            zf = zipfile.ZipFile(stream, "r")
        except (zipfile.BadZipFile, OSError) as error:
            raise InputError(f"{archive}: unreadable zip archive ({error})") from error
        total_bytes = 0
        matched = 0
        with zf:
            for info in sorted(zf.infolist(), key=lambda item: item.filename):
                if (
                    info.is_dir()
                    or stat.S_ISLNK(info.external_attr >> 16)
                    or not _is_safe_zip_member(info.filename)
                ):
                    continue
                if not predicate(info.filename):
                    continue
                matched += 1
                if matched > max_members:
                    raise InputError(
                        f"{archive}: exceeds maximum of {max_members} matching members"
                    )
                data, total_bytes = _read_zip_member_bounded(
                    zf,
                    info,
                    archive=archive,
                    max_member_bytes=max_member_bytes,
                    max_total_bytes=max_total_bytes,
                    prior_total_bytes=total_bytes,
                )
                yield info.filename, data


def chunk_submissions(
    listens: Sequence[Listen], *, max_batch: int = MAX_BATCH_SIZE
) -> list[Submission]:
    """Group `listens` into `listen_type: "import"` submissions of at most `max_batch`."""
    if max_batch < 1 or max_batch > MAX_BATCH_SIZE:
        raise ValueError(f"max_batch must be between 1 and {MAX_BATCH_SIZE}")
    return [
        {"listen_type": "import", "payload": list(listens[idx : idx + max_batch])}
        for idx in range(0, len(listens), max_batch)
    ]


def _encode_submission(submission: Submission) -> bytes:
    """Serialize one submission to compact UTF-8 JSON bytes."""
    return json.dumps(submission, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def _empty_summary(outcome: ParseOutcome) -> ImportSummary:
    """Return a zero-write `ImportSummary` when `outcome.listens` is empty."""
    return ImportSummary(
        outcome.source, 0, 0, 0, 0, 0, 0, dict(outcome.skipped), outcome.errors, False
    )


def deliver_to_store(
    outcome: ParseOutcome,
    db_path: Path,
    *,
    now: int | None = None,
    max_batch: int = MAX_BATCH_SIZE,
) -> ImportSummary:
    """Ingest `outcome.listens` into `db_path` in batches and return an `ImportSummary`."""
    batches = chunk_submissions(outcome.listens, max_batch=max_batch)
    if not batches:
        return _empty_summary(outcome)
    stamp = int(time.time()) if now is None else now
    registry = contract.load_registry()
    accepted = repeats = conflicts = refused = 0
    errors = list(outcome.errors)

    with contextlib.closing(store_db.open_store(db_path)) as conn:
        for index, batch in enumerate(batches, start=1):
            body = _encode_submission(batch)
            result = store_ingest.ingest_decoded(
                conn, body, batch, now=stamp, registry=registry
            )
            if result.refused:
                payload = cast(list[Listen], batch["payload"])
                refused += len(payload)
                first = result.findings[0]
                errors.append(
                    f"batch {index} refused ({first.path or 'record'}: {first.message})"
                )
            else:
                accepted += result.accepted
                repeats += result.repeats
                conflicts += result.conflicts

    return ImportSummary(
        source=outcome.source,
        parsed=len(outcome.listens),
        accepted=accepted,
        repeats=repeats,
        conflicts=conflicts,
        refused=refused,
        written_files=0,
        skipped=dict(outcome.skipped),
        errors=tuple(errors),
        dry_run=False,
    )


def deliver_to_dir(
    outcome: ParseOutcome,
    out_dir: Path,
    *,
    max_batch: int = MAX_BATCH_SIZE,
    start_index: int = 1,
) -> ImportSummary:
    """Validate and atomically write `listen_type: "import"` batch files into `out_dir`."""
    batches = chunk_submissions(outcome.listens, max_batch=max_batch)
    if not batches:
        return _empty_summary(outcome)
    registry = contract.load_registry()
    out_dir.mkdir(parents=True, exist_ok=True)

    accepted = refused = written = 0
    errors = list(outcome.errors)

    for index, batch in enumerate(batches, start=start_index):
        findings = contract.validate_record(batch, registry)
        payload = cast(list[Listen], batch["payload"])
        if findings:
            refused += len(payload)
            first = findings[0]
            errors.append(
                f"batch {index} refused ({first.path or 'record'}: {first.message})"
            )
            continue
        target = out_dir / f"{outcome.source}-import-{start_index + written:05d}.json"
        text = json.dumps(batch, ensure_ascii=False, indent=2) + "\n"
        atomic_write.replace_text(target, text)
        written += 1
        accepted += len(payload)

    return ImportSummary(
        source=outcome.source,
        parsed=len(outcome.listens),
        accepted=accepted,
        repeats=0,
        conflicts=0,
        refused=refused,
        written_files=written,
        skipped=dict(outcome.skipped),
        errors=tuple(errors),
        dry_run=False,
    )


def dry_run_summary(outcome: ParseOutcome) -> ImportSummary:
    """Validate parsed listens without touching any store or writing output files."""
    registry = contract.load_registry()
    batches = chunk_submissions(outcome.listens)
    accepted = 0
    refused = 0
    errors = list(outcome.errors)
    for index, batch in enumerate(batches, start=1):
        findings = contract.validate_record(batch, registry)
        payload = cast(list[Listen], batch["payload"])
        if findings:
            refused += len(payload)
            first = findings[0]
            errors.append(
                f"batch {index} refused ({first.path or 'record'}: {first.message})"
            )
        else:
            accepted += len(payload)
    return ImportSummary(
        source=outcome.source,
        parsed=len(outcome.listens),
        accepted=accepted,
        repeats=0,
        conflicts=0,
        refused=refused,
        written_files=0,
        skipped=dict(outcome.skipped),
        errors=tuple(errors),
        dry_run=True,
    )


def format_summary(summary: ImportSummary) -> str:
    """Format a concise human-readable multi-line import summary."""
    mode = " (dry-run)" if summary.dry_run else ""
    lines = [
        f"import {summary.source}{mode}: {summary.parsed} parsed, "
        f"{summary.accepted} accepted, {summary.repeats} repeats, "
        f"{summary.conflicts} conflicts, {summary.refused} refused"
    ]
    if summary.written_files:
        lines.append(f"  wrote {summary.written_files} batch file(s)")
    if summary.skipped:
        parts = [f"{k}={v}" for k, v in sorted(summary.skipped.items()) if v > 0]
        if parts:
            lines.append(f"  skipped: {', '.join(parts)}")
    for err in summary.errors:
        lines.append(f"  error: {err}")
    return "\n".join(lines)
