"""The export generation's layout in one place: its names, and what a sound one holds.

An export writes these names and `store import` reads them, so neither side spells a
name or a format string of its own. A generation is one folder:

- `manifest.json`: `EXPORT_FORMAT`, the time it was made, the counts of submissions,
  corrections and baselines, and the SHA-256 of every other file by its relative name.
- `store.json`: `SIDECAR_FORMAT`, every correction, and each baseline's digest and times.
- `listens/`: each stored submission body byte for byte, named by its submission id.
- `baselines/`: each baseline body byte for byte, named by its SHA-256.

Every body travels as its own file, byte for byte, never embedded in `store.json`, so
each file of a generation is no larger than what the store took in through a bounded
read, and the import's per-file cap bounds a restore too. Version
1 embedded the baseline bodies in the sidecar, where their escaped sum could pass the cap.

`parse_manifest` and `parse_sidecar` read the two JSON files, which come from outside the
store, and return typed values or raise `GenerationRefused`. A refusal names a file, a
key or an entry's index, never a value from a listen or a correction.

Entry point assumptions: imported only; pure, with no file or database access.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final, cast

import store_correct
import store_db

#: The manifest's `format`: what marks a folder as an export generation.
EXPORT_FORMAT: Final = "listensmith-export/2"
#: The sidecar's `format`.
SIDECAR_FORMAT: Final = "listensmith-store/2"
MANIFEST_NAME: Final = "manifest.json"
SIDECAR_NAME: Final = "store.json"
LISTENS_DIR: Final = "listens"
BASELINES_DIR: Final = "baselines"
#: A listens file's name, from its submission id.
LISTEN_FILE_FORMAT: Final = "{:08d}.json"

#: The manifest's three counts, each checked against what the generation holds.
COUNT_KEYS: Final = ("submissions", "corrections", "baselines")
#: A sidecar correction's keys, in the `corrections` table's column order.
CORRECTION_KEYS: Final = (
    "id",
    "submission_client",
    "play_id",
    "kind",
    "amend",
    "made_at",
    "undone_at",
)
#: A SHA-256 as the manifest and the sidecar write it: lowercase hex.
DIGEST: Final = re.compile(r"[0-9a-f]{64}")
#: A listens file's relative name: `LISTEN_FILE_FORMAT`'s eight or more ASCII digits.
LISTEN_NAME: Final = re.compile(rf"{LISTENS_DIR}/[0-9]{{8,}}\.json")
#: A baseline file's relative name: its body's lowercase hex SHA-256.
BASELINE_NAME: Final = re.compile(rf"{BASELINES_DIR}/[0-9a-f]{{64}}\.json")
#: What `decode` returns for bytes that are not UTF-8 JSON; `null` is a value.
NOT_JSON: Final = object()


class GenerationRefused(Exception):
    """An export generation refused whole; the text names a file or a key, never a value."""


@dataclass(frozen=True)
class Manifest:
    """A manifest that passed its shape check: each file's digest, and the three counts."""

    files: Mapping[str, str]
    counts: tuple[int, int, int]


@dataclass(frozen=True)
class SidecarBaseline:
    """One baseline from the sidecar: its digest, which names its file, and two times."""

    sha256: str
    captured_at: int
    loaded_at: int


@dataclass(frozen=True)
class Sidecar:
    """A sidecar that passed its shape check: correction rows and baseline entries."""

    corrections: tuple[tuple[object, ...], ...]
    baselines: tuple[SidecarBaseline, ...]


def reject_constant(name: str) -> object:
    """Refuse NaN, Infinity and -Infinity, which json.loads accepts but JSON forbids."""
    raise ValueError(f"non-standard JSON constant {name}")


def decode(body: bytes) -> object:
    """The bytes parsed as standard UTF-8 JSON, or `NOT_JSON` when they are not that.

    The one decoder for bytes from outside the store: a submission body, which
    `store_ingest` takes in, and every file `store import` reads.
    """
    try:
        return cast(
            object, json.loads(body.decode("utf-8"), parse_constant=reject_constant)
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        # ValueError covers JSONDecodeError; RecursionError is a pathologically deep body.
        return NOT_JSON


def fits(value: object) -> bool:
    """True when `value` is a JSON integer the store can hold."""
    return store_db.fits(value)


def is_text(value: object) -> bool:
    """True when `value` is a string SQLite can bind (no lone surrogate)."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def is_digest(value: object) -> bool:
    """True when `value` is a lowercase hex SHA-256."""
    return isinstance(value, str) and bool(DIGEST.fullmatch(value))


def is_listens_file(name: str) -> bool:
    """True when `name` is a listens file named by its submission id."""
    return bool(LISTEN_NAME.fullmatch(name))


def is_baseline_file(name: str) -> bool:
    """True when `name` is a baseline file named by a SHA-256."""
    return bool(BASELINE_NAME.fullmatch(name))


def is_member(name: str) -> bool:
    """True when `name` is the sidecar, a listens file or a baseline file."""
    return name == SIDECAR_NAME or is_listens_file(name) or is_baseline_file(name)


def baseline_name(sha256: str) -> str:
    """A baseline file's relative name, from its body's SHA-256."""
    return f"{BASELINES_DIR}/{sha256}.json"


def submission_order(name: str) -> int:
    """A listens file's submission id, so `00000002.json` sorts before `100000000.json`."""
    return int(PurePosixPath(name).stem)


def manifest_files(document: dict[str, object]) -> dict[str, str]:
    """The manifest's `files`, each name inside the layout with a lowercase digest."""
    files = document.get("files")
    if not isinstance(files, dict):
        raise GenerationRefused(f"{MANIFEST_NAME} files is not an object")
    for name, digest in files.items():
        if not is_member(name):
            raise GenerationRefused(
                f"{MANIFEST_NAME} names a file outside the layout: {name!r}"
            )
        if not is_digest(digest):
            raise GenerationRefused(f"{MANIFEST_NAME} has no valid sha256 for {name!r}")
    if SIDECAR_NAME not in files:
        raise GenerationRefused(f"{MANIFEST_NAME} does not list {SIDECAR_NAME}")
    return cast(dict[str, str], files)


def manifest_counts(document: dict[str, object]) -> tuple[int, int, int]:
    """The manifest's three counts, each a non-negative integer."""
    counts = [document.get(key) for key in COUNT_KEYS]
    for key, count in zip(COUNT_KEYS, counts, strict=True):
        if not (fits(count) and cast(int, count) >= 0):
            raise GenerationRefused(f"{MANIFEST_NAME} {key} is not a count")
    first, second, third = (cast(int, count) for count in counts)
    return first, second, third


def parse_manifest(body: bytes) -> Manifest:
    """A manifest's files and counts, or `GenerationRefused` naming what is wrong."""
    document = decode(body)
    if not (isinstance(document, dict) and document.get("format") == EXPORT_FORMAT):
        raise GenerationRefused(f"{MANIFEST_NAME} is not a {EXPORT_FORMAT} manifest")
    if not fits(document.get("created_at")):
        raise GenerationRefused(f"{MANIFEST_NAME} created_at is not an integer")
    counts = manifest_counts(document)
    return Manifest(manifest_files(document), counts)


def is_correction_id(value: object) -> bool:
    """True when `value` is a lowercase uuid4, as a correction's ID is."""
    return isinstance(value, str) and bool(store_correct.ID_PATTERN.fullmatch(value))


#: Each sidecar correction key and the check its value must pass.
_CORRECTION_CHECKS: Final[tuple[tuple[str, Callable[[object], bool]], ...]] = (
    ("id", is_correction_id),
    ("submission_client", is_text),
    ("play_id", is_text),
    ("kind", lambda value: value in (store_correct.IGNORE, store_correct.AMEND)),
    ("made_at", fits),
    ("undone_at", lambda value: value is None or fits(value)),
)


def checked_amend(entry: dict[str, object], where: str) -> str | None:
    """The entry's amend checked as `store correct` checks one, as JSON text.

    The check's own message names the amend's keys, so it never reaches the refusal.
    """
    amend = cast(Mapping[str, object] | None, entry.get("amend"))
    try:
        change = store_correct.checked_change(cast(str, entry["kind"]), amend)
    except store_correct.CorrectionError:
        raise GenerationRefused(f"{where}/amend is not valid") from None
    return None if change is None else json.dumps(change)


def correction_row(entry: object, where: str) -> tuple[object, ...]:
    """One sidecar correction as a `corrections` row, its amend as checked JSON text."""
    if not isinstance(entry, dict):
        raise GenerationRefused(f"{where} is not an object")
    for key, check in _CORRECTION_CHECKS:
        if not check(entry.get(key)):
            raise GenerationRefused(f"{where}/{key} is not valid")
    undone_at = entry["undone_at"]
    if undone_at is not None and undone_at < entry["made_at"]:
        raise GenerationRefused(f"{where}/undone_at is not valid")
    row = [entry[key] for key in CORRECTION_KEYS]
    row[CORRECTION_KEYS.index("amend")] = checked_amend(entry, where)
    return tuple(row)


#: Each sidecar baseline key and the check its value must pass.
_BASELINE_CHECKS: Final[tuple[tuple[str, Callable[[object], bool]], ...]] = (
    ("sha256", is_digest),
    ("captured_at", fits),
    ("loaded_at", fits),
)


def sidecar_baseline(entry: object, where: str) -> SidecarBaseline:
    """One sidecar baseline entry: a lowercase digest and two times."""
    if not isinstance(entry, dict):
        raise GenerationRefused(f"{where} is not an object")
    for key, check in _BASELINE_CHECKS:
        if not check(entry.get(key)):
            raise GenerationRefused(f"{where}/{key} is not valid")
    return SidecarBaseline(
        cast(str, entry["sha256"]),
        cast(int, entry["captured_at"]),
        cast(int, entry["loaded_at"]),
    )


def sidecar_list(document: dict[str, object], key: str) -> list[object]:
    """One of the sidecar's two lists."""
    value = document.get(key)
    if not isinstance(value, list):
        raise GenerationRefused(f"{SIDECAR_NAME} {key} is not a list")
    return cast(list[object], value)


def parse_sidecar(body: bytes) -> Sidecar:
    """A sidecar's corrections and baseline entries, or `GenerationRefused` if malformed."""
    document = decode(body)
    if not (isinstance(document, dict) and document.get("format") == SIDECAR_FORMAT):
        raise GenerationRefused(f"{SIDECAR_NAME} is not a {SIDECAR_FORMAT} file")
    corrections = sidecar_list(document, "corrections")
    baselines = sidecar_list(document, "baselines")
    return Sidecar(
        tuple(
            correction_row(entry, f"{SIDECAR_NAME} corrections/{index}")
            for index, entry in enumerate(corrections)
        ),
        tuple(
            sidecar_baseline(entry, f"{SIDECAR_NAME} baselines/{index}")
            for index, entry in enumerate(baselines)
        ),
    )
