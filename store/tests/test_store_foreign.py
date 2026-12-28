"""`store_ingest`: foreign ListenBrainz listens without `ls_play_id`."""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A  # noqa: E402
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported

#: Fixed listened_at timestamp for foreign listen tests.
NOW_LISTENED = 1793000000


def count(conn: sqlite3.Connection, table: str) -> int:
    """The number of rows in `table`."""
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def ingest(conn: sqlite3.Connection, body: bytes) -> store_ingest.IngestResult:
    """Ingest `body` at the fixed clock with the shared registry."""
    return store_ingest.ingest(conn, body, now=NOW, registry=fixtures.REGISTRY)


class ForeignListenTests(unittest.TestCase):
    """Foreign ListenBrainz listens without `ls_play_id` ingest with derived play IDs."""

    def test_minimal_foreign_listen_ingests_with_derived_key_and_null_heard(
        self,
    ) -> None:
        conn = fixtures.temp_store(self)
        entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
            },
        }
        body = fixtures.record(entry, listen_type="single")
        result = ingest(conn, body)
        self.assertFalse(result.refused, result.findings)
        self.assertEqual((result.accepted, result.repeats, result.conflicts), (1, 0, 0))
        row = conn.execute(
            "SELECT submission_client, play_id, piece, heard_ms FROM listens"
        ).fetchone()
        self.assertEqual(row[0], "unknown")
        self.assertTrue(row[1].startswith("derived:"))
        self.assertEqual(len(row[1]), len("derived:") + 32)
        self.assertEqual(row[2], 1)
        self.assertIsNone(row[3])
        stored_body = conn.execute("SELECT body FROM submissions").fetchone()[0]
        self.assertEqual(stored_body, body)

    def test_foreign_listen_uses_media_player_when_submission_client_absent(
        self,
    ) -> None:
        conn = fixtures.temp_store(self)
        entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
                "additional_info": {"media_player": "Navidrome"},
            },
        }
        result = ingest(conn, fixtures.record(entry, listen_type="single"))
        self.assertFalse(result.refused, result.findings)
        client = conn.execute("SELECT submission_client FROM listens").fetchone()[0]
        self.assertEqual(client, "Navidrome")

    def test_foreign_listen_prefers_submission_client_over_media_player(self) -> None:
        conn = fixtures.temp_store(self)
        entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
                "additional_info": {
                    "submission_client": "WebScrobbler",
                    "media_player": "Navidrome",
                },
            },
        }
        result = ingest(conn, fixtures.record(entry, listen_type="single"))
        self.assertFalse(result.refused, result.findings)
        client = conn.execute("SELECT submission_client FROM listens").fetchone()[0]
        self.assertEqual(client, "WebScrobbler")

    def test_reingesting_identical_foreign_listen_is_repeat(self) -> None:
        conn = fixtures.temp_store(self)
        entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
            },
        }
        body = fixtures.record(entry, listen_type="single")
        first = ingest(conn, body)
        again = ingest(conn, body)
        self.assertEqual((first.accepted, first.repeats, first.conflicts), (1, 0, 0))
        self.assertEqual((again.accepted, again.repeats, again.conflicts), (0, 1, 0))
        self.assertEqual(count(conn, "submissions"), 1)

    def test_foreign_listen_same_normalized_key_with_extra_mbid_is_conflict(
        self,
    ) -> None:
        conn = fixtures.temp_store(self)
        first_entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
                "release_name": "Saltwater Almanac",
                "additional_info": {"media_player": "Navidrome"},
            },
        }
        second_entry: dict[str, object] = {
            "listened_at": NOW_LISTENED,
            "track_metadata": {
                "artist_name": "  the   paper\tlanterns ",
                "track_name": "HARBOR LIGHTS  AT NOON",
                "release_name": "saltwater almanac",
                "additional_info": {
                    "media_player": "Navidrome",
                    "recording_mbid": PLAY_A,
                },
            },
        }
        first = ingest(conn, fixtures.record(first_entry, listen_type="single"))
        second = ingest(conn, fixtures.record(second_entry, listen_type="single"))
        self.assertEqual((first.accepted, first.repeats, first.conflicts), (1, 0, 0))
        self.assertEqual((second.accepted, second.repeats, second.conflicts), (0, 0, 1))
        held_key = conn.execute(
            "SELECT submission_client, play_id, piece FROM listens"
        ).fetchone()
        conflict_rows = conn.execute(
            "SELECT submission_client, play_id, piece FROM conflicts"
        ).fetchall()
        self.assertEqual(conflict_rows, [held_key])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
