"""Export-generation fixtures for the import suite: write the export's layout.

`write_generation` writes a store's truth tables into a temporary folder in the export
layout `store_layout` names, so the import suite can restore a generation without the
export command. `write_layout` writes any set of files with a manifest of their hashes,
so a test can build a generation broken in exactly one way. `populated` builds the store
the restore tests export. Every value is invented.

Entry point assumptions: imported only, after `_store_fixtures`, which puts the store's
modules on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeVar

import _store_fixtures as fixtures
from _store_fixtures import NOW, PLAY_A, PLAY_B, PLAY_C, REGISTRY
import contract  # on sys.path once _store_fixtures is imported
import store_correct  # on sys.path once _store_fixtures is imported
import store_db  # on sys.path once _store_fixtures is imported
import store_import  # on sys.path once _store_fixtures is imported
import store_ingest  # on sys.path once _store_fixtures is imported
import store_layout  # on sys.path once _store_fixtures is imported
from hypothesis import strategies as st

#: Fixed, invented correction IDs: lowercase uuid4s, FIX_3 sorting after FIX_2.
FIX_1 = "5f607182-93a4-4bc0-9d1e-4f5a6b7c8d9e"
FIX_2 = "60718293-a4b5-4cd1-ae2f-5a6b7c8d9eaf"
FIX_3 = "7182a3b4-c5d6-4e7f-8a9b-0c1d2e3f4a5b"
#: The amend `populated` makes, twice.
AMEND: dict[str, object] = {"track_name": "Harbor Lights at Dusk"}

#: The contract's valid samples: a folder of records to import.
VALID = contract.SAMPLES_DIR / "valid"
BASELINE_SAMPLE = VALID / "baseline-two-tracks.json"

#: What a fuzzed manifest or sidecar could hold, valid or not.
JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=12), inner, max_size=4)
    ),
    max_leaves=12,
)

#: A valid sidecar correction, which a test breaks one key at a time.
CORRECTION: dict[str, object] = {
    "id": FIX_1,
    "submission_client": "scrobbler",
    "play_id": PLAY_A,
    "kind": "ignore",
    "amend": None,
    "made_at": NOW,
    "undone_at": None,
}
#: A sidecar baseline entry whose shape is valid, which a test breaks one key at a time.
BASELINE: dict[str, object] = {
    "sha256": "0" * 64,
    "captured_at": NOW,
    "loaded_at": NOW,
}


def temp_folder(test: unittest.TestCase) -> Path:
    """A fresh temporary folder, removed when `test` ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name)


def make_fifo(test: unittest.TestCase, path: Path) -> None:
    """A FIFO at `path`, or skip `test` on Windows, which has none."""
    # Skipped by platform rather than by probing for `os.mkfifo`, so the type check of
    # this body for Windows is narrowed too.
    if sys.platform == "win32":
        test.skipTest("Windows has no FIFOs")
    os.mkfifo(path)


#: How long a FIFO test lets its call run before it fails instead of hanging the suite.
FIFO_TEST_TIMEOUT_S = 10

_T = TypeVar("_T")


def run_bounded(test: unittest.TestCase, call: Callable[[], _T]) -> _T:
    """Run `call` in a daemon thread; return its result, re-raise its exception.

    Fails `test` if the call is still running after `FIFO_TEST_TIMEOUT_S`, so a change
    that opens a FIFO in blocking mode fails one test rather than hanging the suite. A
    SQLite connection belongs to its thread, so `call` opens any store it needs itself.
    """
    outcome: list[_T] = []
    errors: list[BaseException] = []

    def target() -> None:
        try:
            outcome.append(call())
        except BaseException as error:  # handed to the caller's thread, re-raised there
            errors.append(error)

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(FIFO_TEST_TIMEOUT_S)
    if worker.is_alive():
        test.fail(f"the call was still running after {FIFO_TEST_TIMEOUT_S} seconds")
    if errors:
        raise errors[0]
    return outcome[0]


def with_fresh_store(
    test: unittest.TestCase, action: Callable[[sqlite3.Connection], _T]
) -> _T:
    """Run `action` on a fresh store opened and closed inside `run_bounded`'s thread."""
    path = temp_folder(test) / "store" / "listens.db"

    def call() -> _T:
        conn = store_db.open_store(path)
        try:
            return action(conn)
        finally:
            conn.close()

    return run_bounded(test, call)


def import_bounded(
    test: unittest.TestCase, path: Path
) -> list[store_import.ItemResult]:
    """`import_all` on `path` into a fresh store, bounded in time."""
    return with_fresh_store(test, lambda conn: import_all(conn, path))


def refused_detail(test: unittest.TestCase, generation: Path) -> str:
    """Restore `generation`, assert it was refused whole, and return the reason."""

    def refuse(target: sqlite3.Connection) -> str:
        [result] = restore(target, generation)
        test.assertEqual((result.kind, result.ok), ("generation", False))
        test.assertTrue(result.detail.startswith(store_import.REFUSED))
        test.assertTrue(is_empty(target))
        return result.detail

    return with_fresh_store(test, refuse)


def sha(data: bytes) -> str:
    """The lowercase hex SHA-256 of `data`."""
    return hashlib.sha256(data).hexdigest()


def write_manifest(folder: Path, manifest: dict[str, object]) -> None:
    """Write `manifest` as the generation's manifest file."""
    (folder / store_layout.MANIFEST_NAME).write_bytes(json.dumps(manifest).encode())


def write_layout(folder: Path, files: dict[str, bytes], **counts: int) -> None:
    """Write `files` and a manifest naming each one's hash; `counts` override the counts."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    listens = [name for name in files if name.startswith(store_layout.LISTENS_DIR)]
    manifest: dict[str, object] = {
        "format": store_layout.EXPORT_FORMAT,
        "created_at": NOW,
        "submissions": len(listens),
        "corrections": 0,
        "baselines": 0,
        "files": {name: sha(data) for name, data in files.items()},
    }
    manifest.update(counts)
    write_manifest(folder, manifest)


def sidecar_of(corrections: Sequence[object], baselines: Sequence[object]) -> bytes:
    """A sidecar file holding `corrections` and `baselines` as given."""
    sidecar = {
        "format": store_layout.SIDECAR_FORMAT,
        "corrections": corrections,
        "baselines": baselines,
    }
    return json.dumps(sidecar).encode()


def broken_correction(**changes: object) -> bytes:
    """A sidecar holding the valid correction with `changes` made to it."""
    return sidecar_of([{**CORRECTION, **changes}], [])


def baseline_entry(body: bytes, loaded_at: int, *, shift: int = 0) -> dict[str, object]:
    """The sidecar entry for a baseline `body`, its `captured_at` read from the body.

    `shift` moves that time by seconds, so a test can state one the body does not.
    """
    captured_at = int(json.loads(body)["captured_at"]) + shift
    return {"sha256": sha(body), "captured_at": captured_at, "loaded_at": loaded_at}


def baseline_files(*bodies: bytes) -> dict[str, bytes]:
    """Each baseline body as its file in the layout, named by its SHA-256."""
    return {store_layout.baseline_name(sha(body)): body for body in bodies}


def store_sidecar(conn: sqlite3.Connection) -> tuple[bytes, int, int]:
    """The store's sidecar file, its correction count and its baseline count."""
    corrections = [dataclasses.asdict(c) for c in store_correct.list_corrections(conn)]
    rows = conn.execute("SELECT sha256, captured_at, loaded_at FROM baselines")
    baselines: list[object] = [
        {"sha256": s, "captured_at": c, "loaded_at": loaded} for s, c, loaded in rows
    ]
    data = sidecar_of(list(corrections), baselines)
    return data, len(corrections), len(baselines)


def write_generation(conn: sqlite3.Connection, folder: Path) -> Path:
    """Write the store behind `conn` in the export layout, as the export does."""
    generation = folder / "listensmith-export-20261109T054000"
    files = {
        f"{store_layout.LISTENS_DIR}/{store_layout.LISTEN_FILE_FORMAT.format(i)}": body
        for i, body in conn.execute("SELECT id, body FROM submissions ORDER BY id")
    }
    bodies = [body for (body,) in conn.execute("SELECT body FROM baselines")]
    files.update(baseline_files(*bodies))
    sidecar, corrections, baselines = store_sidecar(conn)
    files[store_layout.SIDECAR_NAME] = sidecar
    write_layout(generation, files, corrections=corrections, baselines=baselines)
    return generation


def snapshot(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every row of every table, for comparing two stores."""
    tables = ("submissions", "listens", "conflicts", "corrections", "baselines")
    return {
        table: conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
        for table in tables
    }


def is_empty(conn: sqlite3.Connection) -> bool:
    """True when no truth table holds a row."""
    tables = ("submissions", "corrections", "baselines")
    return not any(
        conn.execute(f"SELECT 1 FROM {table}").fetchone() for table in tables
    )


def correct(conn: sqlite3.Connection, new_id: str, made_at: int) -> None:
    """Make the invented amend of PLAY_A as correction `new_id` at `made_at`."""
    store_correct.make_correction(
        conn,
        client="scrobbler",
        play_id=PLAY_A,
        kind="amend",
        amend=AMEND,
        now=made_at,
        new_id=new_id,
        registry=REGISTRY,
    )


def populated(test: unittest.TestCase) -> sqlite3.Connection:
    """A store holding listens, a conflict, an undone and an active correction, a baseline."""
    conn = fixtures.temp_store(test)
    bodies = [
        fixtures.record(
            fixtures.listen(play_id=PLAY_A), fixtures.listen(play_id=PLAY_B)
        ),
        fixtures.record(fixtures.listen(play_id=PLAY_A, heard=12)),
        fixtures.record(fixtures.listen(play_id=PLAY_C), listen_type="single"),
    ]
    for body in bodies:
        store_ingest.ingest(conn, body, now=NOW, registry=REGISTRY)
    correct(conn, FIX_1, NOW)
    correct(conn, FIX_2, NOW + 5)
    store_import.load_baseline(
        conn, BASELINE_SAMPLE.read_bytes(), now=NOW + 9, registry=REGISTRY
    )
    return conn


def restore(conn: sqlite3.Connection, folder: Path) -> list[store_import.ItemResult]:
    """Run `restore_generation` on `folder` at the fixed clock."""
    return store_import.restore_generation(conn, folder, now=NOW, registry=REGISTRY)


def import_all(conn: sqlite3.Connection, path: Path) -> list[store_import.ItemResult]:
    """Run `import_path` on `path` at the fixed clock."""
    return store_import.import_path(conn, path, now=NOW, registry=REGISTRY)


def one_listen_generation(test: unittest.TestCase) -> Path:
    """A generation of a store holding one listen and no corrections or baselines."""
    source = fixtures.temp_store(test)
    body = fixtures.record(fixtures.listen(play_id=PLAY_A), listen_type="single")
    store_ingest.ingest(source, body, now=NOW, registry=REGISTRY)
    return write_generation(source, temp_folder(test))


def edit_manifest(generation: Path, key: str, value: object) -> None:
    """Replace one manifest key, leaving every other file as written."""
    path = generation / store_layout.MANIFEST_NAME
    manifest = json.loads(path.read_text())
    manifest[key] = value
    write_manifest(generation, manifest)


def undone_by_id(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Each correction's ID and `undone_at`, by ID."""
    return conn.execute("SELECT id, undone_at FROM corrections ORDER BY id").fetchall()
