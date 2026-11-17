"""`store_ingest`: validate, then classify and store, refusing foreign listens."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Final
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B, PLAY_C  # noqa: E402
import contract  # noqa: E402 - on sys.path once fixtures is imported
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported
from hypothesis import given, settings  # noqa: E402 - after the bootstrap
from hypothesis import strategies as st  # noqa: E402 - after the bootstrap

#: Any JSON value: what a client could put in a body, valid or not.
JSON_VALUES = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False)
    | st.text(alphabet=st.characters(codec=None)),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=20,
)

#: Listen records built from a few keys and titles, so repeats and conflicts occur.
#: Integers past SQLite's signed 64 bits, beside ordinary ones, and integral floats.
WIDE = st.integers(min_value=1033430400, max_value=2**70) | st.just(2**63)
LISTENS = st.builds(
    fixtures.listen,
    play_id=st.sampled_from([PLAY_A, PLAY_B]),
    piece=st.integers(min_value=1, max_value=2)
    | st.integers(min_value=1, max_value=2**70),
    listened_at=WIDE | WIDE.map(float),
    heard=st.integers(min_value=0, max_value=2**70),
    track=st.sampled_from(["Harbor Lights at Noon", "Lantern Rain"]),
)
RECORDS = st.lists(LISTENS, min_size=1, max_size=4).map(
    lambda listens: {"listen_type": "import", "payload": listens}
)


#: The JSON-pointer path of the first listen's additional_info.
INFO_PATH = "payload/0/track_metadata/additional_info"


#: additional_info relative to a listen, the form the guard's finding paths take.
GUARD_INFO = "track_metadata/additional_info"

#: The largest listened_at, seconds heard, and piece the contract allows, and
#: seconds heard in milliseconds.
CONTRACT_LAST_SECOND = 253402300799
CONTRACT_HEARD_S = 2073600
CONTRACT_HEARD_MS = 2073600000
CONTRACT_PIECE = 999

#: The fixture listen's own listened_at, which ms_listen keeps.
NOW_LISTENED = 1793000000


def ms_listen(heard_ms: int, *, play_id: str = PLAY_A) -> dict[str, object]:
    """A valid listen that gives its seconds heard as duration_played_ms."""
    entry = fixtures.listen(play_id=play_id, listened_at=NOW_LISTENED, length_ms=None)
    info = fixtures.info_of(entry)
    del info["duration_played"]
    info["duration_played_ms"] = heard_ms
    return entry


def count(conn: sqlite3.Connection, table: str) -> int:
    """The number of rows in `table`."""
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def ingest(conn: sqlite3.Connection, body: bytes) -> store_ingest.IngestResult:
    """Ingest `body` at the fixed clock with the shared registry."""
    return store_ingest.ingest(conn, body, now=NOW, registry=fixtures.REGISTRY)


def samples_of_type(*listen_types: str) -> list[Path]:
    """Every valid contract sample of one of `listen_types`, chosen by content."""
    chosen = []
    for path in sorted((contract.SAMPLES_DIR / "valid").glob("*.json")):
        sample = contract.read_json(path)
        if isinstance(sample, dict) and sample.get("listen_type") in listen_types:
            chosen.append(path)
    return chosen


class StoreTests(unittest.TestCase):
    """What a valid body stores, and what a repeat does not."""

    def test_a_new_listen_is_stored_once(self) -> None:
        conn = fixtures.temp_store(self)
        body = fixtures.record(fixtures.listen(play_id=PLAY_A))
        first = store_ingest.ingest(conn, body, now=NOW, registry=fixtures.REGISTRY)
        again = store_ingest.ingest(conn, body, now=NOW + 5, registry=fixtures.REGISTRY)
        self.assertEqual((first.accepted, first.repeats), (1, 0))
        self.assertEqual((again.accepted, again.repeats), (0, 1))
        self.assertEqual(
            conn.execute("SELECT count(*) FROM submissions").fetchone()[0], 1
        )

    def test_the_body_is_kept_byte_for_byte(self) -> None:
        conn = fixtures.temp_store(self)
        entry = json.dumps(fixtures.listen(play_id=PLAY_A)).encode()
        body = b'{"listen_type":"single",  "payload":[' + entry + b"]}"
        store_ingest.ingest(conn, body, now=NOW, registry=fixtures.REGISTRY)
        self.assertEqual(
            conn.execute("SELECT body FROM submissions").fetchone()[0], body
        )

    def test_the_receive_time_is_recorded(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, fixtures.record(fixtures.listen(play_id=PLAY_A)))
        received = conn.execute("SELECT received_at FROM submissions").fetchone()[0]
        self.assertEqual(received, NOW)

    def test_a_conflict_is_counted_stored_and_listed(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, fixtures.record(fixtures.listen(play_id=PLAY_A)))
        changed = fixtures.listen(play_id=PLAY_A, track="Harbor Lights at Dusk")
        result = ingest(conn, fixtures.record(changed))
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (0, 0, 1))
        self.assertEqual(count(conn, "submissions"), 2)
        listed = conn.execute("SELECT * FROM conflicts").fetchall()
        self.assertEqual(listed, [(2, 0, "scrobbler", PLAY_A, 1)])

    def test_one_new_and_one_repeat_store_the_body_once(self) -> None:
        conn = fixtures.temp_store(self)
        held = fixtures.listen(play_id=PLAY_A)
        ingest(conn, fixtures.record(held))
        result = ingest(conn, fixtures.record(held, fixtures.listen(play_id=PLAY_B)))
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (1, 1, 0))
        self.assertEqual(count(conn, "submissions"), 2)
        indexed = conn.execute("SELECT submission_id, play_id FROM listens ORDER BY id")
        self.assertEqual(indexed.fetchall(), [(1, PLAY_A), (2, PLAY_B)])
        self.assertEqual(count(conn, "conflicts"), 0)

    def test_entries_in_one_body_are_classified_against_each_other(self) -> None:
        conn = fixtures.temp_store(self)
        first = fixtures.listen(play_id=PLAY_C)
        changed = fixtures.listen(play_id=PLAY_C, heard=150)
        result = ingest(conn, fixtures.record(first, first, changed))
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (1, 1, 1))
        self.assertEqual(count(conn, "listens"), 1)
        self.assertEqual(count(conn, "conflicts"), 1)

    def test_a_held_conflict_wins_over_a_later_entry_in_the_body(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, fixtures.record(fixtures.listen(play_id=PLAY_A)))
        changed = fixtures.listen(play_id=PLAY_A, heard=150)
        result = ingest(conn, fixtures.record(changed, changed))
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (0, 1, 1))
        self.assertEqual(count(conn, "conflicts"), 1)

    def test_a_resent_conflict_is_a_repeat(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, fixtures.record(fixtures.listen(play_id=PLAY_A)))
        changed = fixtures.record(fixtures.listen(play_id=PLAY_A, heard=150))
        ingest(conn, changed)
        result = ingest(conn, changed)
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (0, 1, 0))
        self.assertEqual(count(conn, "submissions"), 2)
        self.assertEqual(count(conn, "conflicts"), 1)


class RefusalTests(unittest.TestCase):
    """A refused body returns its findings and stores nothing."""

    def assert_refused(self, body: bytes, path: str, message: str) -> None:
        """Ingest `body` and expect one refusal finding with `path` and `message`."""
        conn = fixtures.temp_store(self)
        result = ingest(conn, body)
        self.assertTrue(result.refused)
        self.assertIn(contract.Finding(path, message), result.findings)
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (0, 0, 0))
        self.assertEqual(count(conn, "submissions"), 0)

    def test_a_listen_without_a_play_id_is_refused(self) -> None:
        conn = fixtures.temp_store(self)
        entry = fixtures.listen(play_id=PLAY_A)
        del entry["track_metadata"]["additional_info"]["ls_play_id"]  # type: ignore[index]
        del entry["track_metadata"]["additional_info"]["ls_piece"]  # type: ignore[index]
        result = store_ingest.ingest(
            conn, fixtures.record(entry), now=NOW, registry=fixtures.REGISTRY
        )
        self.assertTrue(result.refused)
        self.assertEqual(result.findings[0].message, store_ingest.FOREIGN_MESSAGE)
        self.assertEqual(
            conn.execute("SELECT count(*) FROM submissions").fetchone()[0], 0
        )

    def test_one_foreign_listen_refuses_the_whole_body(self) -> None:
        foreign = fixtures.listen(play_id=PLAY_B)
        del fixtures.info_of(foreign)["ls_play_id"]
        del fixtures.info_of(foreign)["ls_piece"]
        body = fixtures.record(fixtures.listen(play_id=PLAY_A), foreign)
        path = "payload/1/track_metadata/additional_info/ls_play_id"
        self.assert_refused(body, path, store_ingest.FOREIGN_MESSAGE)

    def test_playing_now_is_refused(self) -> None:
        body = samples_of_type("playing_now")[0].read_bytes()
        self.assert_refused(body, "listen_type", store_ingest.PLAYING_NOW_MESSAGE)

    def test_non_json_is_refused(self) -> None:
        self.assert_refused(b"{not json", "", "not UTF-8 JSON")

    def test_non_utf8_is_refused(self) -> None:
        self.assert_refused(b'"\xff"', "", "not UTF-8 JSON")

    def test_pathological_nesting_is_refused(self) -> None:
        self.assert_refused(b"[" * 200000, "", "not UTF-8 JSON")

    def test_a_null_body_gets_the_contract_finding(self) -> None:
        conn = fixtures.temp_store(self)
        result = ingest(conn, b"null")
        self.assertEqual([f.path for f in result.findings], ["listen_type"])

    def test_a_non_standard_constant_is_refused(self) -> None:
        body = fixtures.record(fixtures.listen(play_id=PLAY_A, tag_weight=float("nan")))
        self.assertIn(b"NaN", body)
        self.assert_refused(body, "", "not UTF-8 JSON")

    def assert_past_the_contract(self, entry: dict[str, object], path: str) -> None:
        """Expect `entry` refused at `path` by the contract's own ceiling."""
        body = fixtures.record(entry)
        conn = fixtures.temp_store(self)
        result = ingest(conn, body)
        expected = contract.validate_record(json.loads(body), fixtures.REGISTRY)
        self.assertTrue(result.refused)
        self.assertEqual(list(result.findings), expected)
        self.assertIn(path, [f.path for f in result.findings])
        self.assertEqual(count(conn, "submissions"), 0)

    def test_a_listened_at_past_64_bits_is_refused(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, listened_at=2**63)
        self.assert_past_the_contract(entry, "payload/0/listened_at")

    def test_a_float_listened_at_is_refused(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, listened_at=1e300)  # type: ignore[arg-type]
        self.assert_past_the_contract(entry, "payload/0/listened_at")

    def test_a_piece_past_64_bits_is_refused(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, piece=2**63)
        self.assert_past_the_contract(entry, f"{INFO_PATH}/ls_piece")

    def test_seconds_heard_past_64_bits_once_scaled_are_refused(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, heard=10**16)
        self.assert_past_the_contract(entry, f"{INFO_PATH}/duration_played")

    def test_a_millisecond_field_past_64_bits_is_refused(self) -> None:
        self.assert_past_the_contract(
            ms_listen(2**63), f"{INFO_PATH}/duration_played_ms"
        )

    def assert_float_reaches_the_guard(
        self, entry: dict[str, object], path: str
    ) -> None:
        """Expect an in-range integral float, which the contract accepts, refused by the guard."""
        body = fixtures.record(entry)
        self.assertEqual(
            contract.validate_record(json.loads(body), fixtures.REGISTRY), []
        )
        conn = fixtures.temp_store(self)
        result = ingest(conn, body)
        self.assertEqual(
            result.findings, (contract.Finding(path, store_ingest.RANGE_MESSAGE),)
        )
        self.assertEqual(count(conn, "submissions"), 0)

    def test_an_integral_float_listened_at_reaches_the_guard(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, listened_at=1793000000.0)  # type: ignore[arg-type]
        self.assert_float_reaches_the_guard(entry, "payload/0/listened_at")

    def test_an_integral_float_seconds_heard_reaches_the_guard(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, heard=100.0)  # type: ignore[arg-type]
        self.assert_float_reaches_the_guard(entry, f"{INFO_PATH}/duration_played")

    def test_an_integral_float_piece_reaches_the_guard(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, piece=2.0)  # type: ignore[arg-type]
        self.assert_float_reaches_the_guard(entry, f"{INFO_PATH}/ls_piece")

    def test_the_largest_values_the_contract_allows_are_kept(self) -> None:
        conn = fixtures.temp_store(self)
        seconds = fixtures.listen(
            play_id=PLAY_A,
            listened_at=CONTRACT_LAST_SECOND,
            heard=CONTRACT_HEARD_S,
            piece=CONTRACT_PIECE,
        )
        millis = ms_listen(CONTRACT_HEARD_MS, play_id=PLAY_B)
        result = ingest(conn, fixtures.record(seconds, millis))
        self.assertEqual(result.findings, ())
        stored = conn.execute(
            "SELECT listened_at, piece, heard_ms FROM listens ORDER BY payload_index"
        ).fetchall()
        expected_ms = CONTRACT_HEARD_S * store_db.MS_PER_SECOND
        self.assertEqual(
            [tuple(row) for row in stored],
            [
                (CONTRACT_LAST_SECOND, CONTRACT_PIECE, expected_ms),
                (NOW_LISTENED, 1, CONTRACT_HEARD_MS),
            ],
        )

    def test_an_invalid_record_returns_the_contract_findings(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A)
        del fixtures.info_of(entry)["submission_client_version"]
        conn = fixtures.temp_store(self)
        result = ingest(conn, fixtures.record(entry))
        expected = contract.validate_record(
            json.loads(fixtures.record(entry)), fixtures.REGISTRY
        )
        self.assertTrue(result.refused)
        self.assertEqual(list(result.findings), expected)
        self.assertEqual(count(conn, "submissions"), 0)


#: Bodies that are not standard UTF-8 JSON, one per way of failing to decode.
NOT_JSON_BODIES: Final = {
    "invalid UTF-8": b"\xff\xfe{}",
    "bad JSON": b'{"listen_type": ',
    "NaN": b'{"listen_type": NaN}',
    "Infinity": b'{"listen_type": Infinity}',
    "-Infinity": b'{"listen_type": -Infinity}',
    # Balanced, so only the depth fails: past the json scanner's recursion limit.
    "deep nesting": b"[" * 1_000_000 + b"]" * 1_000_000,
}


class SharedDecodeTests(unittest.TestCase):
    """Ingest refuses exactly what the export layout's `decode` refuses, by calling it."""

    def test_each_body_layout_refuses_ingest_refuses_as_not_json(self) -> None:
        for name, body in NOT_JSON_BODIES.items():
            with self.subTest(name):
                self.assertIs(store_layout.decode(body), store_layout.NOT_JSON)
                result = ingest(fixtures.temp_store(self), body)
                expected = (contract.Finding("", store_ingest.NOT_JSON_MESSAGE),)
                self.assertEqual(result.findings, expected)

    def test_ingest_decodes_through_the_layout(self) -> None:
        # A body any decoder would read, refused because the shared decoder says so.
        body = fixtures.record(fixtures.listen(play_id=PLAY_A))
        refuse = mock.patch.object(
            store_layout, "decode", return_value=store_layout.NOT_JSON
        )
        with refuse:
            result = ingest(fixtures.temp_store(self), body)
        expected = (contract.Finding("", store_ingest.NOT_JSON_MESSAGE),)
        self.assertEqual(result.findings, expected)


class RangeGuardTests(unittest.TestCase):
    """The store's own 64-bit guard, fed what a contract-skipping client sends.

    The contract refuses the past-64-bit values first, so these tests call the check
    `ingest` runs directly; an integral float such as 1793000000.0 still passes the
    contract's integer type and reaches the guard through `ingest` (RefusalTests).
    """

    def assert_out_of_range(self, entry: dict[str, object], path: str) -> None:
        """Expect the guard's one finding at `path`, with a message free of the value."""
        findings = store_ingest.range_findings([entry])
        self.assertEqual(
            findings,
            [contract.Finding(f"payload/0/{path}", store_ingest.RANGE_MESSAGE)],
        )

    def test_a_listened_at_past_64_bits_is_out_of_range(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, listened_at=2**63)
        self.assert_out_of_range(entry, "listened_at")

    def test_a_float_listened_at_is_out_of_range(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, listened_at=1e300)  # type: ignore[arg-type]
        self.assert_out_of_range(entry, "listened_at")

    def test_a_piece_past_64_bits_is_out_of_range(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, piece=2**63)
        self.assert_out_of_range(entry, f"{GUARD_INFO}/ls_piece")

    def test_seconds_heard_past_64_bits_once_scaled_are_out_of_range(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A, heard=10**16)
        self.assert_out_of_range(entry, f"{GUARD_INFO}/duration_played")

    def test_a_millisecond_field_past_64_bits_is_out_of_range(self) -> None:
        self.assert_out_of_range(ms_listen(2**63), f"{GUARD_INFO}/duration_played_ms")

    def test_the_largest_scaled_value_passes(self) -> None:
        heard = store_db.INT64_MAX // store_db.MS_PER_SECOND
        entry = fixtures.listen(play_id=PLAY_A, heard=heard)
        self.assertEqual(store_ingest.range_findings([entry]), [])

    def test_the_largest_64_bit_value_passes(self) -> None:
        entry = ms_listen(store_db.INT64_MAX)
        self.assertEqual(store_ingest.range_findings([entry]), [])

    def test_the_smallest_64_bit_value_passes_and_one_below_it_does_not(self) -> None:
        # Only a client that skipped the contract sends a negative, so only the guard sees it.
        self.assertEqual(
            store_ingest.range_findings([ms_listen(store_db.INT64_MIN)]), []
        )
        self.assert_out_of_range(
            ms_listen(store_db.INT64_MIN - 1), f"{GUARD_INFO}/duration_played_ms"
        )

    def test_an_integral_float_within_64_bits_is_out_of_range(self) -> None:
        # A float is refused for its type, not its size: SQLite would store it as REAL.
        entry = fixtures.listen(play_id=PLAY_A, listened_at=1793000000.0)  # type: ignore[arg-type]
        self.assert_out_of_range(entry, "listened_at")

    def test_one_second_past_the_largest_scaled_value_is_out_of_range(self) -> None:
        heard = store_db.INT64_MAX // store_db.MS_PER_SECOND + 1
        entry = fixtures.listen(play_id=PLAY_A, heard=heard)
        self.assert_out_of_range(entry, f"{GUARD_INFO}/duration_played")


class SampleTests(unittest.TestCase):
    """The contract's own valid listen samples ingest cleanly."""

    def test_every_valid_listen_sample_ingests(self) -> None:
        samples = samples_of_type("single", "import")
        self.assertTrue(samples)
        for path in samples:
            with self.subTest(sample=path.name):
                conn = fixtures.temp_store(self)
                result = ingest(conn, path.read_bytes())
                self.assertEqual(result.findings, ())
                self.assertGreater(result.accepted, 0)


class FuzzTests(unittest.TestCase):
    """ingest never raises, and a body it stores carries no findings."""

    @settings(max_examples=150, deadline=None)
    @given(value=JSON_VALUES | RECORDS)
    def test_fuzz_ingest(self, value: object) -> None:
        with tempfile.TemporaryDirectory() as folder:
            conn = store_db.open_store(Path(folder) / "listens.db")
            try:
                result = ingest(conn, json.dumps(value).encode("utf-8"))
                stored = count(conn, "submissions")
            finally:
                conn.close()
        self.assertTrue(stored == 0 or not result.findings)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
