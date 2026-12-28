"""`store_count`: the counting rule, and plays counted on demand."""

from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B, PLAY_C  # noqa: E402
import store_correct  # noqa: E402 - on sys.path once fixtures is imported
import store_count  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported

#: A fixed, invented correction ID: a lowercase uuid4.
FIX_1 = "3d4e5f60-7182-4d9e-bf0a-2b3c4d5e6f70"
#: An invented start time, and an hour in seconds for a second piece.
START = 1793000000
HOUR = 3600


def held(conn: sqlite3.Connection, *listens: dict[str, object]) -> bytes:
    """Ingest `listens` as one import body and return the body sent."""
    body = fixtures.record(*listens)
    result = store_ingest.ingest(conn, body, now=NOW, registry=fixtures.REGISTRY)
    assert not result.refused, result.findings
    return body


def correct(
    conn: sqlite3.Connection, kind: str, amend: dict[str, object] | None
) -> None:
    """Make one correction for PLAY_A from the fixture client."""
    store_correct.make_correction(
        conn,
        client="scrobbler",
        play_id=PLAY_A,
        kind=kind,
        amend=amend,
        now=NOW,
        new_id=FIX_1,
        registry=fixtures.REGISTRY,
    )


class IsCountedTests(unittest.TestCase):
    """The counting rule: half the track or four minutes; under 30 seconds, 90% heard."""

    CASES = (
        (17_999, 20_000, False),
        (18_000, 20_000, True),
        (239_999, 600_000, False),
        (240_000, 600_000, True),
        (99_999, 200_000, False),
        (100_000, 200_000, True),
        (239_999, None, False),
        (240_000, None, True),
        # Exactly 30 seconds long is not under 30 seconds, so the half rule judges it.
        (14_999, 30_000, False),
        (15_000, 30_000, True),
        # Foreign listens without duration_played have heard_ms=None and count.
        (None, None, True),
        (None, 200_000, True),
        (None, 20_000, True),
    )

    def test_each_branch_at_its_edge(self) -> None:
        for heard, length, expected in self.CASES:
            with self.subTest(heard=heard, length=length):
                self.assertIs(store_count.is_counted(heard, length), expected)


class PlaysTests(unittest.TestCase):
    """Plays grouped from pieces, corrected, bounded and counted when asked."""

    def setUp(self) -> None:
        self.conn = fixtures.temp_store(self)

    def test_two_pieces_sum_their_heard_time_and_count_once(self) -> None:
        # 214 s long: 107 s is half. Neither piece alone reaches it; together they do.
        held(
            self.conn,
            fixtures.listen(play_id=PLAY_A, heard=100, listened_at=START),
            fixtures.listen(
                play_id=PLAY_A, piece=2, heard=10, listened_at=START + HOUR
            ),
        )
        (play,) = store_count.plays(self.conn)
        self.assertEqual(
            (play.listened_at, play.pieces, play.heard_ms, play.length_ms),
            (START, 2, 110_000, 214_000),
        )
        self.assertTrue(play.counted)

    def test_a_short_play_is_listed_but_not_counted(self) -> None:
        held(self.conn, fixtures.listen(play_id=PLAY_A, heard=20, length_ms=None))
        (play,) = store_count.plays(self.conn)
        self.assertEqual((play.length_ms, play.counted), (None, False))

    def test_an_ignored_play_disappears_and_returns_on_undo(self) -> None:
        held(
            self.conn, fixtures.listen(play_id=PLAY_A), fixtures.listen(play_id=PLAY_B)
        )
        correct(self.conn, "ignore", None)
        self.assertEqual([p.play_id for p in store_count.plays(self.conn)], [PLAY_B])
        store_correct.undo_correction(self.conn, FIX_1, now=NOW + 1)
        found = sorted(p.play_id for p in store_count.plays(self.conn))
        self.assertEqual(found, [PLAY_A, PLAY_B])

    def test_an_amended_title_shows_while_the_body_stays_as_received(self) -> None:
        body = held(self.conn, fixtures.listen(play_id=PLAY_A))
        correct(self.conn, "amend", {"track_name": "Lantern Rain"})
        (play,) = store_count.plays(self.conn)
        self.assertEqual(play.track["track_name"], "Lantern Rain")
        self.assertEqual(play.track["artist_name"], "The Paper Lanterns")
        kept = self.conn.execute("SELECT body FROM submissions").fetchone()[0]
        self.assertEqual(kept, body)

    def test_a_piece_arriving_after_a_correction_still_reads(self) -> None:
        # The sequence under test: piece 1 sends milliseconds heard only, a correction
        # is made, and piece 2 (seconds heard only) arrives afterward, in either order.
        first = fixtures.listen(play_id=PLAY_A, duration_played_ms=60_000)
        del fixtures.info_of(first)["duration_played"]
        second = fixtures.listen(
            play_id=PLAY_A, piece=2, heard=50, listened_at=START + HOUR
        )
        reviewed: dict[str, object] = {"additional_info": {"duration_played": None}}
        for early, late in ((first, second), (second, first)):
            with self.subTest(first_held=early is first):
                conn = fixtures.temp_store(self)
                held(conn, early)
                with self.assertRaises(store_correct.CorrectionError):
                    correct(conn, "amend", reviewed)
                correct(conn, "amend", {"track_name": "Lantern Rain"})
                held(conn, late)
                (play,) = store_count.plays(conn)
                found = (play.pieces, play.heard_ms, play.listened_at)
                self.assertEqual(found, (2, 110_000, START))
                self.assertEqual(play.track["track_name"], "Lantern Rain")

    def test_heard_time_and_length_come_from_the_index(self) -> None:
        held(self.conn, fixtures.listen(play_id=PLAY_A, heard=100))
        self.conn.execute("UPDATE listens SET heard_ms = 7, length_ms = NULL")
        (play,) = store_count.plays(self.conn)
        self.assertEqual((play.heard_ms, play.length_ms), (7, None))

    def test_since_and_until_bound_by_the_first_piece(self) -> None:
        held(
            self.conn,
            fixtures.listen(play_id=PLAY_A, listened_at=START),
            fixtures.listen(play_id=PLAY_A, piece=2, listened_at=START + 4 * HOUR),
            fixtures.listen(play_id=PLAY_B, listened_at=START + 2 * HOUR),
            fixtures.listen(play_id=PLAY_C, listened_at=START + HOUR),
        )

        def ids(since: int | None = None, until: int | None = None) -> list[str]:
            found = store_count.plays(self.conn, since=since, until=until)
            return [p.play_id for p in found]

        self.assertEqual(ids(), [PLAY_A, PLAY_C, PLAY_B])
        self.assertEqual(ids(since=START + 1), [PLAY_C, PLAY_B])
        self.assertEqual(ids(until=START + HOUR), [PLAY_A])
        self.assertEqual(
            ids(since=START + HOUR, until=START + 2 * HOUR + 1), [PLAY_C, PLAY_B]
        )

    def test_a_conflicting_submission_never_counts(self) -> None:
        held(self.conn, fixtures.listen(play_id=PLAY_A, heard=20))
        held(self.conn, fixtures.listen(play_id=PLAY_A, heard=200))
        (play,) = store_count.plays(self.conn)
        self.assertEqual((play.heard_ms, play.counted), (20_000, False))

    def test_plays_from_two_clients_stay_apart(self) -> None:
        held(
            self.conn,
            fixtures.listen(play_id=PLAY_A),
            fixtures.listen(play_id=PLAY_A, client="importer", listened_at=START + 1),
        )
        found = [p.submission_client for p in store_count.plays(self.conn)]
        self.assertEqual(found, ["scrobbler", "importer"])

    def test_foreign_listen_with_null_heard_ms_counts_alongside_native_plays(
        self,
    ) -> None:
        foreign: dict[str, object] = {
            "listened_at": START + 10,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
            },
        }
        held(
            self.conn,
            fixtures.listen(play_id=PLAY_A, heard=200, listened_at=START),
            foreign,
            fixtures.listen(
                play_id=PLAY_B, heard=10, length_ms=200_000, listened_at=START + 20
            ),
        )
        found = store_count.plays(self.conn)
        self.assertEqual(len(found), 3)
        self.assertEqual((found[0].heard_ms, found[0].counted), (200_000, True))
        self.assertEqual((found[1].heard_ms, found[1].counted), (None, True))
        self.assertEqual(found[1].submission_client, "unknown")
        self.assertEqual((found[2].heard_ms, found[2].counted), (10_000, False))

    def test_an_empty_store_has_no_plays(self) -> None:
        self.assertEqual(store_count.plays(self.conn), [])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
