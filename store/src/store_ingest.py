"""Take one submission body into the store: validate it, then classify and store its listens.

`ingest` validates first and acts only on a body that passes. A body is refused whole,
with findings and nothing stored, when it is not UTF-8 JSON, fails the contract, is a
`playing_now` record (that goes to the relay), holds a listen without `ls_play_id` (a
source with no play IDs has no repeat rule yet), or holds an integer SQLite cannot store
(signed 64 bits, after scaling to milliseconds). An accepted body is classified entry by entry against
the store and the entries before it: new, repeat or conflict. A body of repeats only stores
nothing (a client resending its queue is not a new submission).

Entry point assumptions: imported only. `ingest` takes the bytes; `ingest_decoded` takes
them with the value `store_layout.decode` already made of them. The caller owns the
connection and passes the registry, loaded once per process. A finding names a path and a fixed message, never a
listen's content.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final, cast

import store_libs  # noqa: F401 - puts the contract on sys.path
import contract  # on sys.path once store_libs is imported
import store_db
import store_layout
from referencing import Registry
from referencing.jsonschema import Schema

FOREIGN_MESSAGE: Final = "the store keeps only listens that carry ls_play_id"
PLAYING_NOW_MESSAGE: Final = "playing_now goes to the relay, not the store"
NOT_JSON_MESSAGE: Final = "not UTF-8 JSON"
RANGE_MESSAGE: Final = (
    "not an integer the store can hold (signed 64 bits, after scaling to milliseconds)"
)

#: A listen's `additional_info`, relative to the listen itself.
_INFO_PATH: Final = "track_metadata/additional_info"
#: The path of a payload entry's play ID, the one a foreign listen lacks.
_PLAY_ID_PATH: Final = "payload/{index}/" + _INFO_PATH + "/ls_play_id"
#: Each `additional_info` integer the store binds, and the factor it is stored at.
_INFO_INTEGERS: Final = (
    ("ls_piece", 1),
    ("duration_ms", 1),
    ("duration", store_db.MS_PER_SECOND),
    ("duration_played_ms", 1),
    ("duration_played", store_db.MS_PER_SECOND),
)

Listen = dict[str, object]
Key = tuple[str, str, int]


class Kind(Enum):
    """How one payload entry relates to what the store already holds."""

    NEW = "new"
    REPEAT = "repeat"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class IngestResult:
    """What one body did to the store: its counts, or the findings that refused it."""

    accepted: int
    repeats: int
    conflicts: int
    findings: tuple[contract.Finding, ...]

    @property
    def refused(self) -> bool:
        """True when the body was refused, so nothing was stored."""
        return bool(self.findings)


def refusal(findings: Sequence[contract.Finding]) -> IngestResult:
    """The result of a refused body: no counts, only its findings."""
    return IngestResult(0, 0, 0, tuple(findings))


def range_findings(payload: Sequence[Listen]) -> list[contract.Finding]:
    """One finding per integer the store binds that is not an int within 64 bits."""
    found = []
    for index, entry in enumerate(payload):
        info = store_db.info_of(entry)
        fields = [("listened_at", entry["listened_at"], 1)] + [
            (f"{_INFO_PATH}/{name}", info[name], scale)
            for name, scale in _INFO_INTEGERS
            if name in info
        ]
        found += [
            contract.Finding(f"payload/{index}/{path}", RANGE_MESSAGE)
            for path, value, scale in fields
            if not store_db.fits(value, scale)
        ]
    return found


def foreign_findings(payload: Sequence[Listen]) -> list[contract.Finding]:
    """One finding per payload entry lacking `ls_play_id`."""
    return [
        contract.Finding(_PLAY_ID_PATH.format(index=index), FOREIGN_MESSAGE)
        for index, entry in enumerate(payload)
        if "ls_play_id" not in store_db.info_of(entry)
    ]


def refusal_findings(
    record: object, registry: Registry[Schema]
) -> list[contract.Finding]:
    """Every reason a parsed record is refused, checked in the order `ingest` documents."""
    findings = contract.validate_record(record, registry)
    if findings:
        return findings
    valid = store_db.as_object(record)
    if valid["listen_type"] == "playing_now":
        return [contract.Finding("listen_type", PLAYING_NOW_MESSAGE)]
    payload = cast(list[Listen], valid["payload"])
    return foreign_findings(payload) + range_findings(payload)


def classify(conn: sqlite3.Connection, payload: Sequence[Listen]) -> list[Kind]:
    """Each entry's kind against the store and the entries before it; the first wins.

    Content equal to the held listen or to an already-listed conflict is a repeat, so
    a resent conflict stores nothing.
    """
    known: dict[Key, set[str]] = {}
    kinds = []
    for entry in payload:
        key, text = store_db.listen_key(entry), store_db.canonical(entry)
        if key not in known:
            known[key] = store_db.known_texts(conn, key)
        texts = known[key]
        if not texts:
            kinds.append(Kind.NEW)
        else:
            kinds.append(Kind.REPEAT if text in texts else Kind.CONFLICT)
        texts.add(text)
    return kinds


def store(conn: sqlite3.Connection, body: bytes, now: int) -> None:
    """Keep the body exactly as received, then index its listens."""
    cursor = conn.execute(
        "INSERT INTO submissions (body, received_at) VALUES (?, ?)", (body, now)
    )
    store_db.index_submission(conn, cast(int, cursor.lastrowid), body)


def ingest(
    conn: sqlite3.Connection, body: bytes, *, now: int, registry: Registry[Schema]
) -> IngestResult:
    """Validate a submission body, then store it unless every listen is a repeat."""
    return ingest_decoded(
        conn, body, store_layout.decode(body), now=now, registry=registry
    )


def ingest_decoded(
    conn: sqlite3.Connection,
    body: bytes,
    record: object,
    *,
    now: int,
    registry: Registry[Schema],
) -> IngestResult:
    """`ingest` for a caller that has already decoded `body` into `record`.

    Only the check uses `record`: `store` indexes from `body` itself, the stored bytes
    `rebuild` reads too, so an ingest and a rebuild index the same listens.
    """
    if record is store_layout.NOT_JSON:
        return refusal([contract.Finding("", NOT_JSON_MESSAGE)])
    findings = refusal_findings(record, registry)
    if findings:
        return refusal(findings)
    payload = cast(list[Listen], store_db.as_object(record)["payload"])
    with store_db.immediate(conn):
        kinds = classify(conn, payload)
        if Kind.NEW in kinds or Kind.CONFLICT in kinds:
            store(conn, body, now)
    return IngestResult(
        kinds.count(Kind.NEW), kinds.count(Kind.REPEAT), kinds.count(Kind.CONFLICT), ()
    )
