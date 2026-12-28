"""The listen store's SQLite database: its schema, its version step and its derived index.

Two groups of tables. The truth tables hold what was received or decided, never
changed except that a correction is stamped undone: each submission's body byte for
byte, the user's corrections and the loaded baselines. The derived tables are an index filled from the truth alone, so
`rebuild_derived` can drop and refill them at any time and land on the same rows.

A repeat is keyed on `submission_client`, `ls_play_id` and `ls_piece`; a foreign listen
without `ls_play_id` resolves its client from `submission_client`, `media_player`, or
`"unknown"`, derives a deterministic `derived:<sha256[:32]>` play ID, and uses piece 1.
The first submission to claim a key wins its `listens` row; a later one claiming the same
key with different content is listed in `conflicts`, and one with the same content is a
repeat the index ignores.

`open_readonly` is the one read-only opener for every reader outside the server: a `mode=ro`
URI, so a bug cannot write, create or migrate the file, waiting up to the caller's timeout
for a writer's lock.

Entry point assumptions: imported only. The caller names the database file; nothing here
reads a default location. Error messages name settings and versions, never a listen's
content.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

import store_config

SCHEMA_VERSION: Final = 3
BUSY_TIMEOUT_MS: Final = 10_000
#: A listen without `ls_piece` is the play's first piece, the contract's default.
DEFAULT_PIECE: Final = 1
#: `ls_media_type` when a listen carries none.
DEFAULT_MEDIA_TYPE: Final = "music"
#: Fallback client name for a foreign listen carrying neither client nor media player.
DEFAULT_FOREIGN_CLIENT: Final = "unknown"
#: Prefix and hex length of the deterministic play ID derived for a foreign listen.
DERIVED_PLAY_ID_PREFIX: Final = "derived:"
DERIVED_HASH_LEN: Final = 32
MS_PER_SECOND: Final = 1000
#: SQLite's INTEGER is signed 64 bits; Python raises OverflowError binding past it.
INT64_MIN: Final = -(2**63)
INT64_MAX: Final = 2**63 - 1

_TRUTH = """
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY,
    body BLOB NOT NULL,              -- the request body, byte for byte as received
    received_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,             -- a lowercase uuid4
    submission_client TEXT NOT NULL,
    play_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('ignore', 'amend')),
    amend TEXT,                      -- JSON object; NULL for ignore
    made_at INTEGER NOT NULL,
    undone_at INTEGER
);
CREATE TABLE IF NOT EXISTS baselines (
    id INTEGER PRIMARY KEY,
    body BLOB NOT NULL,              -- the baseline file, byte for byte as loaded
    sha256 TEXT NOT NULL UNIQUE,
    captured_at INTEGER NOT NULL,
    loaded_at INTEGER NOT NULL
);
"""

_DERIVED = """
CREATE TABLE listens (
    id INTEGER PRIMARY KEY,
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    payload_index INTEGER NOT NULL,
    submission_client TEXT NOT NULL,
    play_id TEXT NOT NULL,
    piece INTEGER NOT NULL,
    listened_at INTEGER NOT NULL,
    artist_name TEXT NOT NULL,
    track_name TEXT NOT NULL,
    release_name TEXT,
    media_type TEXT NOT NULL,        -- ls_media_type, or 'music' when absent
    source TEXT,                     -- ls_source, or NULL when absent
    length_ms INTEGER,               -- duration_ms, or duration * 1000
    heard_ms INTEGER,                -- duration_played_ms, or duration_played * 1000, or NULL
    device TEXT,                     -- ls_device, or NULL when absent
    device_type TEXT,                -- ls_device_type, or NULL when absent
    UNIQUE (submission_client, play_id, piece)
);
CREATE INDEX listens_by_time ON listens (listened_at);
CREATE TABLE conflicts (
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    payload_index INTEGER NOT NULL,
    submission_client TEXT NOT NULL,
    play_id TEXT NOT NULL,
    piece INTEGER NOT NULL
);
"""

#: Dropped in this order before `_DERIVED` recreates them; the index goes with its table.
_DERIVED_TABLES: Final = ("conflicts", "listens")

#: What `connect` sets and then reads back: the pragma and the value it must report.
_PRAGMAS: Final = (
    ("journal_mode", "WAL", "wal"),
    ("foreign_keys", "ON", 1),
    ("busy_timeout", str(BUSY_TIMEOUT_MS), BUSY_TIMEOUT_MS),
)

_INSERT_LISTEN = """
INSERT INTO listens (submission_id, payload_index, submission_client, play_id, piece,
    listened_at, artist_name, track_name, release_name, media_type, source, length_ms,
    heard_ms, device, device_type)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (submission_client, play_id, piece) DO NOTHING
"""

_HELD = """
SELECT submissions.body, listens.payload_index FROM listens
JOIN submissions ON submissions.id = listens.submission_id
WHERE listens.submission_client = ? AND listens.play_id = ? AND listens.piece = ?
"""

_CONFLICTING = """
SELECT submissions.body, conflicts.payload_index FROM conflicts
JOIN submissions ON submissions.id = conflicts.submission_id
WHERE conflicts.submission_client = ? AND conflicts.play_id = ? AND conflicts.piece = ?
ORDER BY conflicts.submission_id, conflicts.payload_index
"""


class StoreError(Exception):
    """The store cannot be opened safely: a setting did not take, or the schema is newer."""


def statements(script: str) -> list[str]:
    """Split a schema script into whole statements, honoring `--` comments.

    `sqlite3.complete_statement` decides where one ends, so a semicolon inside a comment
    does not split it. Each runs on its own, because `executescript` would commit an
    open transaction first.
    """
    found, pending = [], ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            found.append(pending.strip())
            pending = ""
    return found


@contextmanager
def immediate(conn: sqlite3.Connection) -> Iterator[None]:
    """One `BEGIN IMMEDIATE` transaction: committed when the block ends, rolled back on error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        # SQLite has already rolled back after SQLITE_FULL or an I/O error, and a ROLLBACK
        # then would raise and hide the original error; a failed COMMIT stays open.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def confirm_pragmas(conn: sqlite3.Connection) -> None:
    """Read each setting back, raising StoreError for the first that did not take."""
    for name, _, expected in _PRAGMAS:
        actual = conn.execute(f"PRAGMA {name}").fetchone()[0]
        if actual != expected:
            raise StoreError(f"store setting {name} reads {actual!r}, not {expected!r}")


def connect(path: Path) -> sqlite3.Connection:
    """Open the database at `path` in WAL with foreign keys on; act, then confirm."""
    conn = sqlite3.connect(
        path, timeout=BUSY_TIMEOUT_MS / MS_PER_SECOND, isolation_level=None
    )
    try:
        for name, value, _ in _PRAGMAS:
            conn.execute(f"PRAGMA {name}={value}")
        confirm_pragmas(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def open_readonly(path: Path, *, timeout: float) -> sqlite3.Connection | None:
    """`path` opened so that any write through it fails, rows named; None with no file.

    Waits up to `timeout` seconds for a writer's lock, zero meaning not at all. A missing
    path, or one that is not a file, is None rather than an error, and is never created.
    """
    if not path.is_file():
        return None
    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    return conn


def lock_timed_out(error: Exception) -> bool:
    """Whether `error` is SQLite giving up on another process's lock.

    Read from SQLite's result code, whose low byte is the primary code, never from the
    message. An error the driver raised itself carries no code.
    """
    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_BUSY


def migrate(conn: sqlite3.Connection) -> None:
    """Bring the schema to SCHEMA_VERSION: any lower version rebuilds the derived tables."""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise StoreError(
            f"store schema {version} is newer than this listensmith ({SCHEMA_VERSION})"
        )
    if version == SCHEMA_VERSION:
        return
    with immediate(conn):
        for statement in statements(_TRUTH):
            conn.execute(statement)
        rebuild_derived(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def open_store(path: Path) -> sqlite3.Connection:
    """Open the store at `path`, creating its private folder and schema when absent.

    The folder holds every listen, so one made here is owner-only; one already there
    keeps its mode, since the user may have chosen it.
    """
    store_config.make_private_folder(path.parent, keep_existing=True)
    conn = connect(path)
    try:
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def refill_derived(conn: sqlite3.Connection) -> None:
    """Drop and recreate the derived tables, then index every submission in order."""
    for table in _DERIVED_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    for statement in statements(_DERIVED):
        conn.execute(statement)
    held = conn.execute("SELECT id, body FROM submissions ORDER BY id").fetchall()
    for submission_id, body in held:
        index_submission(conn, submission_id, body)


def rebuild_derived(conn: sqlite3.Connection) -> None:
    """Rebuild the derived tables from the truth, in the caller's transaction or its own."""
    if conn.in_transaction:
        refill_derived(conn)
        return
    with immediate(conn):
        refill_derived(conn)


def as_object(value: object) -> dict[str, object]:
    """A JSON object the contract has already checked; the one typed view of it."""
    return cast(dict[str, object], value)


def fits(value: object, scale: int = 1) -> bool:
    """True when `value` is a real int (not bool or float) that fits 64 bits once scaled."""
    return type(value) is int and INT64_MIN <= value * scale <= INT64_MAX


def as_int(value: object) -> int:
    """A JSON integer the contract has already checked."""
    return cast(int, value)


def info_of(listen: dict[str, object]) -> dict[str, object]:
    """A listen's `track_metadata.additional_info` object, or an empty dict if absent."""
    metadata = as_object(listen["track_metadata"])
    raw = metadata.get("additional_info")
    return {} if raw is None else as_object(raw)


def _norm_key_text(value: str | None) -> str:
    """Normalize key text: NFKC, trimmed, case-folded, with collapsed whitespace."""
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _foreign_client(info: dict[str, object]) -> str:
    """Client for a foreign listen: `submission_client`, `media_player`, or `unknown`."""
    for field in ("submission_client", "media_player"):
        value = info.get(field)
        if isinstance(value, str) and value:
            return value
    return DEFAULT_FOREIGN_CLIENT


def _derived_play_id(client: str, listen: dict[str, object]) -> str:
    """Deterministic `derived:<sha256[:32]>` play ID for a listen without `ls_play_id`."""
    metadata = as_object(listen["track_metadata"])
    listened_at = as_int(listen["listened_at"])
    artist = _norm_key_text(cast(str | None, metadata.get("artist_name")))
    track = _norm_key_text(cast(str | None, metadata.get("track_name")))
    release = _norm_key_text(cast(str | None, metadata.get("release_name")))
    material = f"{client}\x1f{listened_at}\x1f{artist}\x1f{track}\x1f{release}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:DERIVED_HASH_LEN]
    return f"{DERIVED_PLAY_ID_PREFIX}{digest}"


def scaled(info: dict[str, object], ms_key: str, seconds_key: str) -> int | None:
    """A duration in milliseconds: `ms_key`, or `seconds_key` times 1000, or None."""
    if ms_key in info:
        return as_int(info[ms_key])
    if seconds_key in info:
        return as_int(info[seconds_key]) * MS_PER_SECOND
    return None


def _optional_text(info: dict[str, object], key: str) -> str | None:
    """A non-blank trimmed string from `info[key]`, or None when absent, blank, or non-string."""
    value = info.get(key)
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def listen_row(listen: dict[str, object]) -> tuple[object, ...]:
    """The searchable columns of one listen, in `_INSERT_LISTEN`'s order after the index."""
    metadata = as_object(listen["track_metadata"])
    info = info_of(listen)
    return (
        *listen_key(listen),
        as_int(listen["listened_at"]),
        metadata["artist_name"],
        metadata["track_name"],
        metadata.get("release_name"),
        info.get("ls_media_type", DEFAULT_MEDIA_TYPE),
        info.get("ls_source"),
        scaled(info, "duration_ms", "duration"),
        scaled(info, "duration_played_ms", "duration_played"),
        _optional_text(info, "ls_device"),
        _optional_text(info, "ls_device_type"),
    )


def payload_of(body: bytes) -> list[dict[str, object]]:
    """The payload entries of a stored body, which passed the contract when received."""
    record = as_object(json.loads(body.decode("utf-8")))
    return cast(list[dict[str, object]], record["payload"])


def index_submission(conn: sqlite3.Connection, submission_id: int, body: bytes) -> None:
    """Index each payload entry in order; a claimed key with new content is a conflict.

    Content already held or already listed as a conflict for the key adds no row, so a
    resent conflict is indexed once, here and in every rebuild.
    """
    for index, entry in enumerate(payload_of(body)):
        inserted = conn.execute(
            _INSERT_LISTEN, (submission_id, index, *listen_row(entry))
        ).rowcount
        if inserted:
            continue
        key = listen_key(entry)
        if canonical(entry) not in known_texts(conn, key):
            conn.execute(
                "INSERT INTO conflicts VALUES (?, ?, ?, ?, ?)",
                (submission_id, index, *key),
            )


def listen_key(listen: dict[str, object]) -> tuple[str, str, int]:
    """The repeat key: `(client, play_id, piece)`, deriving `play_id` when absent."""
    info = info_of(listen)
    if "ls_play_id" in info:
        return (
            str(info["submission_client"]),
            str(info["ls_play_id"]),
            as_int(info.get("ls_piece", DEFAULT_PIECE)),
        )
    client = _foreign_client(info)
    return (client, _derived_play_id(client, listen), DEFAULT_PIECE)


def canonical(listen: object) -> str:
    """One listen as compact JSON with sorted keys: equal text means equal content."""
    return json.dumps(listen, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def held_listen(
    conn: sqlite3.Connection, key: tuple[str, str, int]
) -> dict[str, object] | None:
    """The stored listen that won `key`, read back from its submission, or None."""
    row = conn.execute(_HELD, key).fetchone()
    if row is None:
        return None
    body, payload_index = row
    return payload_of(body)[payload_index]


def conflicting_listens(
    conn: sqlite3.Connection, key: tuple[str, str, int]
) -> list[dict[str, object]]:
    """Every listen listed as a conflict for `key`, read back from its submission."""
    rows = conn.execute(_CONFLICTING, key).fetchall()
    return [payload_of(body)[payload_index] for body, payload_index in rows]


def known_texts(conn: sqlite3.Connection, key: tuple[str, str, int]) -> set[str]:
    """The canonical JSON of the held listen for `key` and of each listed conflict."""
    held = held_listen(conn, key)
    listens = conflicting_listens(conn, key) + ([] if held is None else [held])
    return {canonical(listen) for listen in listens}
