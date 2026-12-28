"""The daily export: `KEEP_GENERATIONS` restorable ListenBrainz-format generations in a folder.

`run_export` writes one generation of the whole store into a destination the user
chose (nothing here names a default), records the success, and only then prunes the
oldest generations past `KEEP_GENERATIONS`. The order is the point: a pruned generation
cannot be undone, so nothing is removed until a newer one is complete, confirmed and
recorded.

A generation is the layout `store_layout` names: every submission body byte for
byte under `listens/`, every baseline body byte for byte under `baselines/`, the
corrections and each baseline's digest and times in the sidecar, and a manifest of every
file's SHA-256, written last. It is built in a staging folder, read back and checked
whole with `store_generation.checked_generation`, the same check a restore makes, and
only then renamed to `GENERATION_PREFIX` plus the export time in UTC, so a folder by that
name is complete and restorable by `store import`.

Entry point assumptions: imported only, with the caller owning the connection and
supplying a timezone-aware clock. Nothing here logs or writes to a stream, and an error's
text names a step, never a listen's or a correction's values. Every file written and
every folder made takes `store_config`'s `FILE_MODE` or `FOLDER_MODE`, owner-only.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, cast

import store_libs  # noqa: F401 - puts atomic_write and run_lock on sys.path
import atomic_write
import run_lock
import store_config
import store_correct
import store_generation
import store_layout
from store_layout import GenerationRefused

GENERATION_PREFIX: Final = "listensmith-export-"
NAME_FORMAT: Final = "%Y%m%dT%H%M%S"
STAGING_PREFIX: Final = ".incoming-"
KEEP_GENERATIONS: Final = 7

WRITTEN: Final = "written"
SKIPPED: Final = "skipped"
LOCKED: Final = "locked"
#: The state folder's files: the run lock, and the record of the last success.
LOCK_NAME: Final = "export.lock"
LAST_NAME: Final = "last.json"
LAST_KEY: Final = "last_success"


class ExportError(Exception):
    """An export refused or failed; the text names the step, never a stored value."""


@dataclass(frozen=True)
class ExportResult:
    """What one `run_export` did, and any folder pruning planned but could not remove."""

    status: str  # "written", "skipped" or "locked"
    generation: Path | None
    pruned: tuple[Path, ...]
    #: Folders `plan_prune` returned that would not go; the next run retries them.
    prune_failed: tuple[Path, ...] = ()
    #: True when the destination could not be read to plan pruning (it was unmounted,
    #: say) after the generation was written and recorded: nothing was pruned, and the
    #: next run plans again.
    prune_unplanned: bool = False


def require_aware(now: datetime) -> None:
    """Raise ValueError for a naive `now`: a local date needs a known zone."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")


def generation_name(now: datetime) -> str:
    """The generation's folder name: the prefix and `now` in UTC.

    UTC rather than local time, so names sort in time order across a clock change and
    the hour repeated at the end of daylight saving cannot name two generations alike.
    """
    require_aware(now)
    return GENERATION_PREFIX + now.astimezone(timezone.utc).strftime(NAME_FORMAT)


def listens_name(submission_id: int) -> str:
    """A submission's listens file, relative to the generation."""
    name = store_layout.LISTEN_FILE_FORMAT.format(submission_id)
    return f"{store_layout.LISTENS_DIR}/{name}"


def sidecar_bytes(conn: sqlite3.Connection) -> tuple[bytes, int, int]:
    """The sidecar's bytes, its correction count and its baseline count.

    A baseline appears here by its digest and times only; its body is its own file.
    """
    corrections = [
        dataclasses.asdict(correction)
        for correction in store_correct.list_corrections(conn)
    ]
    rows = conn.execute(
        "SELECT sha256, captured_at, loaded_at FROM baselines ORDER BY id"
    )
    baselines = [
        {"sha256": digest, "captured_at": captured, "loaded_at": loaded}
        for digest, captured, loaded in rows
    ]
    document = {
        "format": store_layout.SIDECAR_FORMAT,
        "corrections": corrections,
        "baselines": baselines,
    }
    data = json.dumps(document, sort_keys=True).encode("utf-8")
    return data, len(corrections), len(baselines)


def manifest_bytes(
    digests: dict[str, str], now: datetime, counts: tuple[int, int, int]
) -> bytes:
    """The manifest: the format, the export time, the three counts and every digest."""
    document: dict[str, object] = {
        "format": store_layout.EXPORT_FORMAT,
        "created_at": int(now.timestamp()),
        **dict(zip(store_layout.COUNT_KEYS, counts, strict=True)),
        "files": digests,
    }
    return json.dumps(document, sort_keys=True).encode("utf-8")


def make_private_folder_exclusive(path: Path) -> None:
    """Make `path` owner-only; FileExistsError when anything is already there.

    Unlike `store_config.make_private_folder`, an existing folder is refused, never
    reused: a staging folder must be the export's own.
    """
    path.mkdir(mode=store_config.FOLDER_MODE)
    # mkdir's mode is cut by the umask, so the mode is set again to be exact.
    if sys.platform != "win32":  # pragma: only-on posix
        path.chmod(store_config.FOLDER_MODE)


def put(staging: Path, name: str, data: bytes) -> str:
    """Write one file of the generation, private, and return its SHA-256."""
    # Through the module, not a bound name, so a test can fail one file's write.
    atomic_write.replace_bytes(staging / name, data, mode=store_config.FILE_MODE)
    return hashlib.sha256(data).hexdigest()


def build(conn: sqlite3.Connection, staging: Path, now: datetime) -> dict[str, str]:
    """Write the whole generation into `staging`, the manifest last; every file's digest."""
    make_private_folder_exclusive(staging)
    make_private_folder_exclusive(staging / store_layout.LISTENS_DIR)
    make_private_folder_exclusive(staging / store_layout.BASELINES_DIR)
    digests: dict[str, str] = {}
    rows = conn.execute("SELECT id, body FROM submissions ORDER BY id")
    for submission_id, body in rows:
        name = listens_name(submission_id)
        digests[name] = put(staging, name, body)
    submissions = len(digests)
    # Named by the digest the store keeps, so a row whose body no longer hashes to it
    # fails the read-back's name check rather than exporting.
    for digest, body in conn.execute("SELECT sha256, body FROM baselines ORDER BY id"):
        name = store_layout.baseline_name(digest)
        digests[name] = put(staging, name, body)
    sidecar, corrections, baselines = sidecar_bytes(conn)
    digests[store_layout.SIDECAR_NAME] = put(
        staging, store_layout.SIDECAR_NAME, sidecar
    )
    manifest = manifest_bytes(digests, now, (submissions, corrections, baselines))
    manifest_digest = put(staging, store_layout.MANIFEST_NAME, manifest)
    return {**digests, store_layout.MANIFEST_NAME: manifest_digest}


def confirm(staging: Path, digests: dict[str, str]) -> None:
    """Read every file back against its digest, then check the whole as import would."""
    try:
        for name, digest in digests.items():
            data = store_generation.read_member(staging, name)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ExportError("a file did not read back as it was written")
        store_generation.checked_generation(staging)
    except GenerationRefused:
        # From None: a refusal can name a sidecar key, and the caller shows only the step.
        raise ExportError("the written generation would not restore") from None


def write_generation(
    conn: sqlite3.Connection, destination: Path, now: datetime
) -> Path:
    """Write, confirm and publish one generation in `destination`; return its folder.

    Built in `STAGING_PREFIX` plus the name, so a failure at any step leaves only a
    staging folder, which a later successful run prunes. The name is reserved first by an
    exclusive mkdir, so anything already holding it is refused and never replaced, and
    no other writer can take it between the check and the rename.
    """
    name = generation_name(now)
    if not destination.is_dir():
        raise ExportError("the export destination is absent or not a folder")
    final = destination / name
    reserve(final)
    staging = destination / (STAGING_PREFIX + name)
    try:
        publish(conn, staging, final, now)
    except BaseException:
        release(final)
        raise
    return final


def reserve(final: Path) -> None:
    """Take `final` with an exclusive mkdir; ExportError when it cannot be taken."""
    try:
        os.mkdir(final, store_config.FOLDER_MODE)
    except FileExistsError:
        raise ExportError("a generation of that name already exists") from None
    except OSError as error:
        raise ExportError("the generation's name could not be reserved") from error


def release(final: Path) -> None:
    """Give back an unused reservation; rmdir removes only an empty folder."""
    # Suppressed: a reservation that is no longer empty holds another writer's files,
    # which are never ours to remove, and the failure that brought us here is raised.
    with contextlib.suppress(OSError):
        os.rmdir(final)


def publish(
    conn: sqlite3.Connection, staging: Path, final: Path, now: datetime
) -> None:
    """Build and confirm in `staging`, then rename it onto the empty reservation."""
    try:
        confirm(staging, build(conn, staging, now))
        # POSIX rename replaces an empty folder and fails on a non-empty one.
        if sys.platform == "win32":  # pragma: only-on win32
            os.rmdir(final)
        else:  # pragma: only-on posix
            pass
        os.rename(staging, final)
    except OSError as error:
        raise ExportError("the generation could not be written") from error


def is_stamped(name: str, prefix: str) -> bool:
    """True when `name` is `prefix` and a timestamp `NAME_FORMAT` writes exactly."""
    if not name.startswith(prefix):
        return False
    stamp = name[len(prefix) :]
    try:
        parsed = datetime.strptime(stamp, NAME_FORMAT)
    except ValueError:
        return False
    return parsed.strftime(NAME_FORMAT) == stamp


def stamped_folders(destination: Path, prefix: str) -> list[Path]:
    """Real folders (never links) directly in `destination` named `prefix` plus a stamp."""
    with os.scandir(destination) as entries:
        return sorted(
            Path(entry.path)
            for entry in entries
            if is_stamped(entry.name, prefix) and entry.is_dir(follow_symlinks=False)
        )


def complete_generations(destination: Path) -> list[Path]:
    """Every complete generation in `destination`, oldest first.

    Complete means named `GENERATION_PREFIX` plus a valid stamp and holding a manifest
    whose format is `EXPORT_FORMAT`; the UTC stamp makes name order time order.
    """
    return [
        folder
        for folder in stamped_folders(destination, GENERATION_PREFIX)
        if store_generation.is_generation(folder)
    ]


def plan_prune(
    destination: Path, *, keep: int = KEEP_GENERATIONS, protected: Path
) -> list[Path]:
    """The folders to remove: complete generations past the newest `keep`, and staging.

    Only those two patterns are ever returned, never `protected` and never the staging
    folder of `protected`'s name, so nothing else in the destination is touched.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    older = complete_generations(destination)[:-keep]
    current = destination / (STAGING_PREFIX + protected.name)
    staging = stamped_folders(destination, STAGING_PREFIX + GENERATION_PREFIX)
    return [
        folder for folder in [*older, *staging] if folder not in (protected, current)
    ]


def read_last_success(state_dir: Path) -> int | None:
    """The recorded last success in epoch seconds, or None when none is readable."""
    try:
        body = (state_dir / LAST_NAME).read_bytes()
    except FileNotFoundError:
        return None
    document = store_layout.decode(body)
    value = document.get(LAST_KEY) if isinstance(document, dict) else None
    return cast(int, value) if store_layout.fits(value) else None


def export_due(state_dir: Path, now: datetime) -> bool:
    """True unless the recorded last success fell on `now`'s own local date.

    The local date is in `now`'s own zone. A record that cannot be read counts as none,
    and one dated after today counts as due, so a damaged record or a clock
    that was once ahead costs at most an extra export, never a missed one.
    """
    require_aware(now)
    try:
        last = read_last_success(state_dir)
    except OSError:
        return True  # a record that cannot be read counts as none
    if last is None:
        return True
    try:
        last_date = datetime.fromtimestamp(last, now.tzinfo).date()
    except (OverflowError, OSError, ValueError):
        return True  # a time no calendar holds counts as no record
    return last_date != now.date()


def require_recordable(state_dir: Path) -> None:
    """ExportError unless `last.json` could be replaced: checked before any write.

    A generation whose success cannot be recorded is never pruned, since pruning runs
    after the record, so `--if-due` would add one every day. A `last.json` that is not a
    regular file (a folder, say), or a state folder that cannot be written, refuses. A
    regular file that cannot be read passes: the atomic replace goes over it.
    """
    try:
        mode: int | None = (state_dir / LAST_NAME).lstat().st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        raise ExportError(f"the export's record ({LAST_NAME}) is not a regular file")
    if not os.access(state_dir, os.W_OK | os.X_OK):
        raise ExportError(
            f"the export's record ({LAST_NAME}) cannot be written: its folder refuses"
        )


def record_success(state_dir: Path, generation: Path, now: datetime) -> None:
    """Write `last.json`, privately and atomically, naming the generation just written."""
    document = {LAST_KEY: int(now.timestamp()), "generation": generation.name}
    data = json.dumps(document, sort_keys=True).encode("utf-8")
    atomic_write.replace_bytes(state_dir / LAST_NAME, data, mode=store_config.FILE_MODE)


def prune(folders: list[Path]) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Remove each folder; the removed and the ones that would not go, never raising."""
    removed: list[Path] = []
    failed: list[Path] = []
    for folder in folders:
        try:
            shutil.rmtree(folder)
        except OSError:
            failed.append(folder)  # reported in the result; the next run retries it
            continue
        removed.append(folder)
    return tuple(removed), tuple(failed)


def run_export(
    conn: sqlite3.Connection,
    *,
    destination: Path,
    state_dir: Path,
    now: datetime,
    if_due: bool,
) -> ExportResult:
    """One export under the lock: write, confirm and record, and only then prune.

    Pruning cannot be undone, so it runs last: a failure anywhere before it raises
    `ExportError` with `last.json` unwritten and every older generation still there.
    A `last.json` that could never be recorded refuses before the write, since an
    unrecorded generation would never be pruned.
    """
    require_aware(now)
    lock = run_lock.acquire(state_dir / LOCK_NAME, mode=store_config.FILE_MODE)
    if lock is None:
        return ExportResult(LOCKED, None, ())
    with lock:
        if if_due and not export_due(state_dir, now):
            return ExportResult(SKIPPED, None, ())
        require_recordable(state_dir)
        generation = write_generation(conn, destination, now)
        record_success(state_dir, generation, now)
        try:
            planned = plan_prune(destination, protected=generation)
        except OSError:
            # The export already succeeded; a destination gone unreadable afterward
            # costs only this run's pruning, reported, never a raised success.
            return ExportResult(WRITTEN, generation, (), prune_unplanned=True)
        pruned, failed = prune(planned)
    return ExportResult(WRITTEN, generation, pruned, failed)
