"""Correction records: the user's "ignore listen X" and "read listen X as Y".

A correction never touches what was received. It is a row in the `corrections` truth
table naming one play (its `submission_client` and play ID) and either ignoring it or
amending how its `track_metadata` reads. At most one correction per play is active: a new
one stamps the active one's `undone_at` and takes its place, and undoing a correction
leaves the play as it was received. Counting reads the active corrections when asked
(`store_count`), so nothing derived is ever rewritten.

An amend may set `artist_name`, `track_name`, `release_name` and keys of
`additional_info`, never a key that identifies the listen (`IDENTITY_KEYS`) and never a
duration (`DURATION_KEYS`: heard time and length are measured per piece). A `null` removes
an optional key. Every piece held when the correction is made, read through the amend,
must still pass the contract, or the correction is refused and nothing is stored. A piece
arriving later is never checked, which is safe because counting reads heard time and
length from the index, and an amend only changes how the track reads.

Entry point assumptions: imported only. The caller owns the connection, passes the
registry loaded once per process, and supplies the clock and each new correction's ID.
A `CorrectionError` names a path and a rule, never a listen's values; the
contract's findings ride on the error for a caller to show, never to log.
"""

from __future__ import annotations

import copy
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, cast

import store_libs  # noqa: F401 - puts the contract on sys.path
import contract  # on sys.path once store_libs is imported
import store_db
from referencing import Registry
from referencing.jsonschema import Schema

IDENTITY_KEYS: Final = frozenset(
    {"submission_client", "submission_client_version", "ls_play_id", "ls_piece"}
)
AMENDABLE_FIELDS: Final = frozenset(
    {"artist_name", "track_name", "release_name", "additional_info"}
)
#: Heard time and length are measurements of each piece, so no amend sets them:
#: one amended value would be copied into every piece, and a seconds key would be hidden
#: by a milliseconds key the piece already carries.
DURATION_KEYS: Final = frozenset(
    {"duration", "duration_ms", "duration_played", "duration_played_ms"}
)
#: The two kinds the `corrections` table's CHECK allows.
IGNORE: Final = "ignore"
AMEND: Final = "amend"
#: The amendable field whose own keys are merged rather than replaced.
INFO_KEY: Final = "additional_info"
#: A correction ID: a lowercase uuid4, as the `corrections` table documents.
ID_PATTERN: Final = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)

_COLUMNS: Final = "id, submission_client, play_id, kind, amend, made_at, undone_at"
_ROW = tuple[str, str, str, str, str | None, int, int | None]

Listen = dict[str, object]


class CorrectionError(Exception):
    """A correction refused. The message names a path and a rule, never a listen's values."""

    def __init__(self, message: str, findings: Sequence[contract.Finding] = ()) -> None:
        """Keep `message` as the error's text and `findings` beside it, never in it."""
        super().__init__(message)
        #: The contract's findings behind a refusal, for the caller only, never a log.
        self.findings = tuple(findings)


@dataclass(frozen=True)
class Correction:
    """One correction record, as the `corrections` table holds it."""

    id: str
    submission_client: str
    play_id: str
    kind: str  # "ignore" or "amend"
    amend: Mapping[str, object] | None
    made_at: int
    undone_at: int | None


def has_non_string_key(value: object) -> bool:
    """True when any object inside `value` has a key that is not a string.

    `json.dumps` would quietly turn such a key into a string, so `{1: "x"}` would be stored
    as `{"1": "x"}`, an amend the user never wrote.
    """
    if isinstance(value, dict):
        return any(
            not isinstance(key, str) or has_non_string_key(item)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(has_non_string_key(item) for item in value)
    return False


def as_json_object(amend: object) -> dict[str, object]:
    """A deep, JSON-clean copy of an amend; CorrectionError when it is not a JSON object."""
    if not isinstance(amend, dict):
        raise CorrectionError("amend: must be a JSON object")
    try:
        if has_non_string_key(amend):
            raise CorrectionError("amend: every key must be a string")
        text = json.dumps(amend, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        # TypeError is a value JSON cannot hold; ValueError is NaN, Infinity or a cycle;
        # RecursionError is a pathologically deep amend.
        raise CorrectionError("amend: must hold JSON values only") from exc
    return cast(dict[str, object], json.loads(text))


def info_refusal(info: object) -> str | None:
    """Why an amend's `additional_info` is refused, or None when it may be applied."""
    if not isinstance(info, dict):
        return f"amend/{INFO_KEY}: must be a JSON object"
    identity = sorted(set(info) & IDENTITY_KEYS)
    if identity:
        return f"amend/{INFO_KEY}/{identity[0]}: identifies the listen, so it cannot be amended"
    durations = sorted(set(info) & DURATION_KEYS)
    if durations:
        return f"amend/{INFO_KEY}/{durations[0]}: is measured per piece, so it cannot be amended"
    return None


def check_amend(amend: object) -> dict[str, object]:
    """A checked copy of `amend`: only amendable fields, never an identity or duration key."""
    checked = as_json_object(amend)
    if not checked:
        raise CorrectionError("amend: must change at least one field")
    outside = sorted(set(checked) - AMENDABLE_FIELDS)
    if outside:
        raise CorrectionError(f"amend/{outside[0]}: is not an amendable field")
    refusal = info_refusal(checked[INFO_KEY]) if INFO_KEY in checked else None
    if refusal is not None:
        raise CorrectionError(refusal)
    return checked


def put(target: dict[str, object], key: str, value: object) -> None:
    """Set `key` to `value` in `target`, or remove it when `value` is None (JSON null)."""
    if value is None:
        target.pop(key, None)
    else:
        target[key] = value


def apply_amend(
    track_metadata: Mapping[str, object], amend: Mapping[str, object]
) -> dict[str, object]:
    """`track_metadata` read through `amend`, as a new dictionary; the argument is untouched.

    Top-level fields are replaced, `additional_info` keys merged, and a null removes a key.
    """
    result = copy.deepcopy(dict(track_metadata))
    for key, value in amend.items():
        if key != INFO_KEY:
            put(result, key, copy.deepcopy(value))
            continue
        info = store_db.as_object(result.get(INFO_KEY, {}))
        for info_key, info_value in store_db.as_object(value).items():
            put(info, info_key, copy.deepcopy(info_value))
        result[INFO_KEY] = info
    return result


def amended_listen(listen: Listen, amend: Mapping[str, object]) -> Listen:
    """A new listen whose `track_metadata` is read through `amend`."""
    metadata = store_db.as_object(listen["track_metadata"])
    return {**listen, "track_metadata": apply_amend(metadata, amend)}


def checked_change(
    kind: str, amend: Mapping[str, object] | None
) -> dict[str, object] | None:
    """The checked amend for `kind`, or None for an ignore; CorrectionError on a bad pair."""
    if kind == IGNORE:
        if amend is not None:
            raise CorrectionError("amend: an ignore takes no amend")
        return None
    if kind != AMEND:
        raise CorrectionError(f"kind: must be {IGNORE} or {AMEND}")
    return check_amend(amend)


def held_pieces(
    conn: sqlite3.Connection, client: str, play_id: str
) -> list[tuple[int, Listen]]:
    """Every held piece of one play, as (piece, listen), lowest piece first."""
    rows = conn.execute(
        "SELECT piece FROM listens WHERE submission_client = ? AND play_id = ? ORDER BY piece",
        (client, play_id),
    ).fetchall()
    return [
        (piece, cast(Listen, store_db.held_listen(conn, (client, play_id, piece))))
        for (piece,) in rows
    ]


def check_pieces(
    pieces: Sequence[tuple[int, Listen]],
    amend: Mapping[str, object],
    registry: Registry[Schema],
) -> None:
    """Refuse, with the first finding's path, when an amended piece fails the contract.

    The store's own integer range needs no second check here: every integer it binds is a
    duration, an identity key or `listened_at`, and none of them may be amended.
    """
    for piece, listen in pieces:
        amended = amended_listen(listen, amend)
        findings = contract.validate_record(
            {"listen_type": "single", "payload": [amended]}, registry
        )
        if findings:
            # The path names the field; the finding's message may quote a value.
            raise CorrectionError(
                f"amend: piece {piece} would fail at {findings[0].path}", findings
            )


def correction_of(row: _ROW) -> Correction:
    """A `corrections` row, its amend parsed back to an object."""
    id_, client, play_id, kind, amend, made_at, undone_at = row
    parsed = None if amend is None else store_db.as_object(json.loads(amend))
    return Correction(id_, client, play_id, kind, parsed, made_at, undone_at)


def check_new_id(conn: sqlite3.Connection, new_id: str) -> None:
    """Refuse an ID that is not a lowercase uuid4, or one already used."""
    if not ID_PATTERN.fullmatch(new_id):
        raise CorrectionError("id: must be a lowercase uuid4")
    if conn.execute("SELECT 1 FROM corrections WHERE id = ?", (new_id,)).fetchone():
        raise CorrectionError(f"id: {new_id} is already used")


def make_correction(
    conn: sqlite3.Connection,
    *,
    client: str,
    play_id: str,
    kind: str,
    amend: Mapping[str, object] | None,
    now: int,
    new_id: str,
    registry: Registry[Schema],
) -> Correction:
    """Record a correction for one play, superseding its active one, in one transaction.

    The checks run inside the transaction, so a piece arriving meanwhile is checked too.
    """
    change = checked_change(kind, amend)
    made = Correction(new_id, client, play_id, kind, change, now, None)
    with store_db.immediate(conn):
        check_new_id(conn, new_id)
        pieces = held_pieces(conn, client, play_id)
        if not pieces:
            raise CorrectionError(f"no listen held for {client} {play_id}")
        if change is not None:
            check_pieces(pieces, change, registry)
        conn.execute(
            "UPDATE corrections SET undone_at = ? WHERE submission_client = ?"
            " AND play_id = ? AND undone_at IS NULL",
            (now, client, play_id),
        )
        conn.execute(
            f"INSERT INTO corrections ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (
                new_id,
                client,
                play_id,
                kind,
                None if change is None else json.dumps(change),
                now,
            ),
        )
    return made


def undo_correction(
    conn: sqlite3.Connection, correction_id: str, *, now: int
) -> Correction:
    """Stamp a correction undone, so its play reads as received; refuse unknown or undone."""
    with store_db.immediate(conn):
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM corrections WHERE id = ?", (correction_id,)
        ).fetchone()
        if row is None:
            raise CorrectionError(f"id: no correction {correction_id}")
        found = correction_of(row)
        if found.undone_at is not None:
            raise CorrectionError(f"id: correction {correction_id} is already undone")
        conn.execute(
            "UPDATE corrections SET undone_at = ? WHERE id = ?", (now, correction_id)
        )
    return replace(found, undone_at=now)


def active_corrections(conn: sqlite3.Connection) -> dict[tuple[str, str], Correction]:
    """The active correction of each corrected play, keyed by (client, play ID)."""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM corrections WHERE undone_at IS NULL"
    ).fetchall()
    corrections = [correction_of(row) for row in rows]
    return {(c.submission_client, c.play_id): c for c in corrections}


def list_corrections(conn: sqlite3.Connection) -> list[Correction]:
    """Every correction ever made, active and undone, oldest first."""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM corrections ORDER BY made_at, rowid"
    ).fetchall()
    return [correction_of(row) for row in rows]
