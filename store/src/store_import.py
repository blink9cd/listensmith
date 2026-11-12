"""Import into the store: contract records, folders of them, baselines and export generations.

`import_path` decides what it was given by shape, never by file name:

- a folder whose `manifest.json` carries `store_layout.EXPORT_FORMAT` is an export
  generation, restored by `restore_generation`;
- any other folder is a set of files: each regular `*.json` file directly inside it, in
  name order, is one item, and every other entry (a subfolder, a link, a FIFO, any other
  file) is reported as a skipped item that counts as ok;
- a file holding a JSON object with `listen_type` is a submission, taken by
  `store_ingest.ingest` exactly as the endpoint takes it; one with `baseline_type` is a
  play-count baseline, loaded by `load_baseline` apart from listens.

Every item is attempted and reported in an `ItemResult`, so one bad file never stops the
rest. Only regular files are read, each at most `MAX_READ_BYTES`, so a FIFO cannot block
an import and a device cannot fill memory. A generation is checked whole before anything
is stored: every file must be a regular file inside it, not reached through a link, and
match its manifest's SHA-256, no unlisted file may sit beside them, the sidecar must be
well formed (`store_layout`), and its baseline entries must name the baseline files one
for one. A restore then replays the listens files in submission id order, so the first
submission to claim a key wins exactly as it did, and inserts the corrections and
baselines not already held, so restoring the same generation twice changes nothing.
Restored corrections leave one active correction per play.

Entry point assumptions: imported only. The caller owns the connection, passes the
registry loaded once per process and supplies the clock. Nothing here logs or writes to
a stream: a contract finding's message may reach an `ItemResult.detail`, which goes back
to the person running import, but an error message never holds a listen's values.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts the contract on sys.path
import contract  # on sys.path once store_libs is imported
import store_db
import store_ingest
import store_layout
from referencing import Registry
from referencing.jsonschema import Schema
from store_layout import GenerationRefused, Sidecar, SidecarBaseline

LISTENS: Final = "listens"
BASELINE: Final = "baseline"
GENERATION: Final = "generation"
UNKNOWN: Final = "unknown"

#: The key that marks a JSON object as a submission record.
LISTEN_KEY: Final = "listen_type"
LOADED: Final = "loaded"
ALREADY_HELD: Final = "already held"
REFUSED: Final = "refused: "
UNREADABLE: Final = "unreadable: "
BASELINE_REFUSED: Final = "baseline refused"
UNKNOWN_SHAPE: Final = (
    "neither a listen record (listen_type) nor a baseline (baseline_type)"
)
SKIPPED_FILE: Final = "skipped: not a .json file"
SKIPPED_FOLDER: Final = "skipped: a folder inside the import folder"
SKIPPED_SPECIAL: Final = "skipped: a link, FIFO or device, not a regular file"
NOT_REGULAR: Final = "not a regular file"
TOO_LARGE: Final = "larger than the import reads"
CAPTURED_MISMATCH: Final = (
    REFUSED + "the baseline's captured_at differs from its body's"
)
#: The most bytes one read takes, short of filling memory. An export writes every body as
#: its own file, byte for byte, so this cap on the read that took a body in bounds its
#: file in a generation too (`store_layout`).
MAX_READ_BYTES: Final = 64 * 1024 * 1024
#: How a file is opened: read-only; non-blocking, so a FIFO opens at once and its type
#: check refuses it; never as the controlling terminal; and in binary mode where the
#: platform has a text mode. A flag the platform lacks is 0, which leaves it out.
_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_BINARY", 0)
)
#: How a finding at the document's root is named in a detail.
WHOLE_DOCUMENT: Final = "(document)"
#: The suffix `import_path` takes from a plain folder.
JSON_SUFFIX: Final = ".json"

_INSERT_BASELINE: Final = (
    "INSERT OR IGNORE INTO baselines (body, sha256, captured_at, loaded_at)"
    " VALUES (?, ?, ?, ?)"
)
_INSERT_CORRECTION: Final = (
    f"INSERT OR IGNORE INTO corrections ({', '.join(store_layout.CORRECTION_KEYS)})"
    " VALUES (?, ?, ?, ?, ?, ?, ?)"
)
#: Every active correction, each play's newest first, a tie broken by the greater ID.
_ACTIVE_NEWEST_FIRST: Final = (
    "SELECT id, submission_client, play_id, made_at FROM corrections"
    " WHERE undone_at IS NULL"
    " ORDER BY submission_client, play_id, made_at DESC, id DESC"
)


@dataclass(frozen=True)
class ItemResult:
    """What importing one item did: its kind, whether it went in, and the detail."""

    path: Path
    kind: str  # "listens", "baseline", "generation" or "unknown"
    ok: bool
    detail: str  # "1 accepted, 0 repeats, 0 conflicts", or the refusal


class NotReadable(OSError):
    """A path that is not a regular file, or is larger than `MAX_READ_BYTES`."""


class BaselineRefused(Exception):
    """A baseline that fails the contract. The text is fixed; the findings ride beside it."""

    def __init__(self, findings: Sequence[contract.Finding]) -> None:
        """Keep `findings` for the caller to show, never in the error's own text."""
        super().__init__(BASELINE_REFUSED)
        self.findings = tuple(findings)


@dataclass(frozen=True)
class Checked:
    """A checked generation: its listens files in order, every file's bytes, its sidecar."""

    listens: tuple[str, ...]
    bodies: Mapping[str, bytes]
    sidecar: Sidecar


def describe_findings(findings: Sequence[contract.Finding]) -> str:
    """A refusal detail naming each finding's path and message."""
    parts = (f"{f.path or WHOLE_DOCUMENT}: {f.message}" for f in findings)
    return REFUSED + "; ".join(parts)


def unreadable(path: Path, error: OSError) -> ItemResult:
    """The result for a path that could not be read; the reason is the system's."""
    reason = error.strerror or type(error).__name__
    return ItemResult(path, UNKNOWN, False, UNREADABLE + reason)


def read_regular(path: Path, *, follow: bool = True) -> bytes:
    """A regular file's bytes, at most `MAX_READ_BYTES`; `NotReadable` for anything else.

    The type is checked on the open descriptor, so what is read is what was checked.
    With `follow` False the open itself refuses a link at `path` (ELOOP, an `OSError`),
    which closes the window between a caller's `lstat` and this open, where a file could
    be swapped for a link. A platform without `O_NOFOLLOW` leaves the flag out.
    """
    flags = _OPEN_FLAGS if follow else _OPEN_FLAGS | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise NotReadable(0, NOT_REGULAR)
        data = stream.read(MAX_READ_BYTES + 1)
    if len(data) > MAX_READ_BYTES:
        raise NotReadable(0, TOO_LARGE)
    return data


def load_baseline(
    conn: sqlite3.Connection, body: bytes, *, now: int, registry: Registry[Schema]
) -> str:
    """Validate a baseline and keep it byte for byte by its SHA-256; never as listens.

    Returns `LOADED`, or `ALREADY_HELD` when the same bytes are already kept. Raises
    `BaselineRefused` with the contract's findings, storing nothing.
    """
    document = store_layout.decode(body)
    if document is store_layout.NOT_JSON:
        raise BaselineRefused([contract.Finding("", store_ingest.NOT_JSON_MESSAGE)])
    findings = contract.validate_baseline(document, registry)
    if findings:
        raise BaselineRefused(findings)
    captured_at = store_db.as_int(store_db.as_object(document)["captured_at"])
    row = (body, hashlib.sha256(body).hexdigest(), captured_at, now)
    with store_db.immediate(conn):
        added = conn.execute(_INSERT_BASELINE, row).rowcount
    return LOADED if added else ALREADY_HELD


def listens_item(
    conn: sqlite3.Connection,
    path: Path,
    body: bytes,
    now: int,
    registry: Registry[Schema],
) -> ItemResult:
    """Ingest one submission body and report its counts or its refusal."""
    result = store_ingest.ingest(conn, body, now=now, registry=registry)
    if result.refused:
        return ItemResult(path, LISTENS, False, describe_findings(result.findings))
    counts = f"{result.accepted} accepted, {result.repeats} repeats"
    return ItemResult(path, LISTENS, True, f"{counts}, {result.conflicts} conflicts")


def baseline_item(
    conn: sqlite3.Connection,
    path: Path,
    body: bytes,
    now: int,
    registry: Registry[Schema],
) -> ItemResult:
    """Load one baseline and report whether it was new or already held, or its refusal."""
    try:
        detail = load_baseline(conn, body, now=now, registry=registry)
    except BaselineRefused as refusal:
        return ItemResult(path, BASELINE, False, describe_findings(refusal.findings))
    return ItemResult(path, BASELINE, True, detail)


def import_file(
    conn: sqlite3.Connection,
    path: Path,
    now: int,
    registry: Registry[Schema],
    *,
    follow: bool = True,
) -> ItemResult:
    """Import one file by its shape: a submission, a baseline, or an unknown item.

    A path given directly may be a link (`follow`); a folder's item never is.
    """
    try:
        body = read_regular(path, follow=follow)
    except OSError as error:
        return unreadable(path, error)
    document = store_layout.decode(body)
    if isinstance(document, dict) and LISTEN_KEY in document:
        return listens_item(conn, path, body, now, registry)
    if isinstance(document, dict) and contract.BASELINE_KEY in document:
        return baseline_item(conn, path, body, now, registry)
    not_json = document is store_layout.NOT_JSON
    detail = store_ingest.NOT_JSON_MESSAGE if not_json else UNKNOWN_SHAPE
    return ItemResult(path, UNKNOWN, False, detail)


def import_entry(
    conn: sqlite3.Connection, entry: Path, now: int, registry: Registry[Schema]
) -> ItemResult:
    """One entry of a plain folder: a regular `*.json` file is imported, all else skipped.

    A skipped entry counts as ok: a folder's stray files are not import failures.
    """
    try:
        mode = entry.lstat().st_mode
    except OSError as error:
        return unreadable(entry, error)
    if stat.S_ISDIR(mode):
        return ItemResult(entry, UNKNOWN, True, SKIPPED_FOLDER)
    if not stat.S_ISREG(mode):
        return ItemResult(entry, UNKNOWN, True, SKIPPED_SPECIAL)
    if entry.suffix != JSON_SUFFIX:
        return ItemResult(entry, UNKNOWN, True, SKIPPED_FILE)
    return import_file(conn, entry, now, registry, follow=False)


def import_folder(
    conn: sqlite3.Connection, folder: Path, now: int, registry: Registry[Schema]
) -> list[ItemResult]:
    """Every entry directly inside `folder`, in name order, one result each."""
    try:
        entries = sorted(folder.iterdir())
    except OSError as error:
        return [unreadable(folder, error)]
    return [import_entry(conn, entry, now, registry) for entry in entries]


def is_generation(folder: Path) -> bool:
    """True when `folder` holds a manifest whose `format` is an export generation's."""
    try:
        body = read_member(folder, store_layout.MANIFEST_NAME)
    except GenerationRefused:
        return False  # no readable manifest: a plain folder, whose items report it
    document = store_layout.decode(body)
    return (
        isinstance(document, dict)
        and document.get("format") == store_layout.EXPORT_FORMAT
    )


def import_path(
    conn: sqlite3.Connection, path: Path, *, now: int, registry: Registry[Schema]
) -> list[ItemResult]:
    """Import a file, a folder of files or an export generation; one result per item."""
    if not path.is_dir():
        return [import_file(conn, path, now, registry)]
    if is_generation(path):
        return restore_generation(conn, path, now=now, registry=registry)
    return import_folder(conn, path, now, registry)


def read_member(folder: Path, name: str) -> bytes:
    """One file of a generation, or `GenerationRefused` when it cannot be read.

    The file must be a regular file at exactly `folder/name`: a link at the file or at
    `listens/` resolves elsewhere and is refused, so nothing outside the generation is read.
    """
    member = folder / name
    try:
        regular = stat.S_ISREG(member.lstat().st_mode)
        inside = member.resolve() == folder.resolve() / name
        data = read_regular(member, follow=False) if regular and inside else None
    except OSError as error:
        raise GenerationRefused(f"{name} is missing or unreadable") from error
    if data is None:
        raise GenerationRefused(f"{name} is a link or not a regular file")
    return data


def verified(folder: Path, name: str, digest: str) -> bytes:
    """One listed file's bytes, or `GenerationRefused` when its SHA-256 differs."""
    data = read_member(folder, name)
    if hashlib.sha256(data).hexdigest() != digest:
        raise GenerationRefused(f"{name} does not match the manifest")
    return data


def check_listing(folder: Path, files: Mapping[str, str]) -> None:
    """Refuse an entry in the generation, other than a folder, that is not listed."""
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        try:
            is_folder = stat.S_ISDIR(path.lstat().st_mode)
        except OSError as error:  # the entry vanished between the walk and this look
            raise GenerationRefused(f"{name} is missing or unreadable") from error
        if is_folder or name == store_layout.MANIFEST_NAME:
            continue
        if name not in files:
            raise GenerationRefused(f"{name} is not in the manifest")


def check_baselines(files: Mapping[str, str], sidecar: Sidecar) -> None:
    """Refuse unless the sidecar's baseline entries name the baseline files one for one.

    A baseline file is named by its body's SHA-256, so its manifest digest must equal its
    name: with the bytes already checked against the manifest, the body is the entry's.
    """
    named = sorted(store_layout.baseline_name(e.sha256) for e in sidecar.baselines)
    listed = sorted(filter(store_layout.is_baseline_file, files))
    if named != listed:
        raise GenerationRefused(
            f"{store_layout.SIDECAR_NAME} baselines do not match"
            f" the {store_layout.BASELINES_DIR} files"
        )
    for entry in sidecar.baselines:
        name = store_layout.baseline_name(entry.sha256)
        if files[name] != entry.sha256:
            raise GenerationRefused(f"{name} does not match its name")


def checked_generation(folder: Path) -> Checked:
    """Check a whole generation before anything is stored; `GenerationRefused` if not."""
    body = read_member(folder, store_layout.MANIFEST_NAME)
    manifest = store_layout.parse_manifest(body)
    check_listing(folder, manifest.files)
    bodies = {
        name: verified(folder, name, digest)
        for name, digest in sorted(manifest.files.items())
    }
    sidecar = store_layout.parse_sidecar(bodies[store_layout.SIDECAR_NAME])
    check_baselines(manifest.files, sidecar)
    listed = filter(store_layout.is_listens_file, bodies)
    listens = tuple(sorted(listed, key=store_layout.submission_order))
    held = (len(listens), len(sidecar.corrections), len(sidecar.baselines))
    if manifest.counts != held:
        raise GenerationRefused(
            f"{store_layout.MANIFEST_NAME} counts do not match its files"
        )
    return Checked(listens, bodies, sidecar)


def supersede_extra_active(conn: sqlite3.Connection) -> int:
    """Leave one active correction per play; return how many others were stamped.

    The newest stays active, a tie going to the greater ID, and each other is stamped
    undone at the moment the newest was made, as `store correct` would have stamped it.
    """
    newest: dict[tuple[str, str], int] = {}
    stamped = 0
    for correction_id, client, play_id, made_at in conn.execute(_ACTIVE_NEWEST_FIRST):
        if (client, play_id) not in newest:
            newest[client, play_id] = made_at
            continue
        conn.execute(
            "UPDATE corrections SET undone_at = ? WHERE id = ?",
            (newest[client, play_id], correction_id),
        )
        stamped += 1
    return stamped


def restore_corrections(
    conn: sqlite3.Connection, path: Path, rows: Sequence[tuple[object, ...]]
) -> ItemResult:
    """Insert each correction not already held by its ID, then leave one active per play.

    Both steps share one transaction, so no reader sees a play with two active corrections.
    """
    with store_db.immediate(conn):
        added = sum(conn.execute(_INSERT_CORRECTION, row).rowcount for row in rows)
        stamped = supersede_extra_active(conn)
    held = f"{len(rows) - added} already held"
    detail = f"corrections: {added} added, {held}, {stamped} superseded"
    return ItemResult(path, GENERATION, True, detail)


def baseline_refusal(entry: SidecarBaseline, body: bytes) -> str | None:
    """Why a sidecar baseline entry disagrees with its body, or None when it agrees."""
    document = store_layout.decode(body)
    stated = document.get("captured_at") if isinstance(document, dict) else None
    if stated is not None and stated != entry.captured_at:
        return CAPTURED_MISMATCH
    return None  # a body with no captured_at is refused by `load_baseline`'s own check


def restore_baseline(
    conn: sqlite3.Connection,
    folder: Path,
    entry: SidecarBaseline,
    bodies: Mapping[str, bytes],
    registry: Registry[Schema],
) -> ItemResult:
    """Load one baseline file with its original loading time, once its entry agrees."""
    name = store_layout.baseline_name(entry.sha256)
    body = bodies[name]
    refusal = baseline_refusal(entry, body)
    if refusal is not None:
        return ItemResult(folder / name, BASELINE, False, refusal)
    return baseline_item(conn, folder / name, body, entry.loaded_at, registry)


def restore_generation(
    conn: sqlite3.Connection, folder: Path, *, now: int, registry: Registry[Schema]
) -> list[ItemResult]:
    """Restore an export generation: checked whole first, then each item in turn."""
    try:
        generation = checked_generation(folder)
    except GenerationRefused as refusal:
        return [ItemResult(folder, GENERATION, False, f"{REFUSED}{refusal}")]
    sidecar_path = folder / store_layout.SIDECAR_NAME
    results = [
        listens_item(conn, folder / name, generation.bodies[name], now, registry)
        for name in generation.listens
    ]
    corrections = generation.sidecar.corrections
    results.append(restore_corrections(conn, sidecar_path, corrections))
    results += [
        restore_baseline(conn, folder, entry, generation.bodies, registry)
        for entry in generation.sidecar.baselines
    ]
    return results


def summary_lines(results: Sequence[ItemResult]) -> list[str]:
    """One line per item, then `N items: A ok, B refused`."""
    lines = [
        f"{'ok' if r.ok else 'refused'}  {r.kind}  {r.path}: {r.detail}"
        for r in results
    ]
    ok = sum(1 for r in results if r.ok)
    lines.append(f"{len(results)} items: {ok} ok, {len(results) - ok} refused")
    return lines
