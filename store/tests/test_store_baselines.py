"""`store_baselines`: on-demand reconciliation of Finder-synced iPhone plays."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B  # noqa: E402
import store_baselines  # noqa: E402 - on sys.path once fixtures is imported
import store_correct  # noqa: E402 - on sys.path once fixtures is imported
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported

#: Base Unix timestamp well above the contract's earliest `listened_at` (1033430400).
BASE = 1793000000
T0 = BASE + 1000
T1 = BASE + 2000

#: Fixed, invented persistent IDs, file paths, MBID, and correction IDs.
PID_A = "AAAA1111BBBB2222"
PID_B = "CCCC3333DDDD4444"
PATH_A = "/music/Lanterns/01 Harbor Lights.mp3"
PATH_B = "/music/Lanterns/02 Paper Boats.mp3"
MBID_A = "aaaaaaaa-1111-4222-8333-444444444444"
FIX_1 = "3d4e5f60-7182-4d9e-bf0a-2b3c4d5e6f70"
FIX_2 = "4e5f6071-8293-4eaf-801b-3c4d5e6f7081"


def track_entry(
    *,
    artist: str = "The Paper Lanterns",
    track: str = "Harbor Lights at Noon",
    album: str | None = "Harbor Sessions",
    play_count: int = 0,
    last_played_at: int | None = None,
    duration_ms: int | None = 200_000,
    persistent_id: str | None = PID_A,
    file_path: str | None = PATH_A,
    recording_mbid: str | None = MBID_A,
) -> dict[str, object]:
    """Build one contract-valid baseline track object."""
    entry: dict[str, object] = {
        "artist_name": artist,
        "track_name": track,
        "play_count": play_count,
    }
    for key, value in (
        ("release_name", album),
        ("last_played_at", last_played_at),
        ("duration_ms", duration_ms),
        ("ls_persistent_id", persistent_id),
        ("ls_file_path", file_path),
        ("recording_mbid", recording_mbid),
    ):
        if value is not None:
            entry[key] = value
    return entry


def load_baseline(
    conn: sqlite3.Connection,
    *,
    captured_at: int,
    tracks: list[dict[str, object]],
    version: str = "0.1.0",
) -> None:
    """Validate and insert one baseline into `conn`."""
    body = json.dumps(
        {
            "baseline_type": "play_counts",
            "captured_at": captured_at,
            "submission_client": "music-baseline",
            "submission_client_version": version,
            "tracks": tracks,
        }
    ).encode("utf-8")
    status = store_import.load_baseline(conn, body, now=NOW, registry=fixtures.REGISTRY)
    assert status == store_import.LOADED, status


def ingest_listens(conn: sqlite3.Connection, *listens: dict[str, object]) -> None:
    """Ingest `listens` into `conn`, asserting none are refused."""
    result = store_ingest.ingest(
        conn, fixtures.record(*listens), now=NOW, registry=fixtures.REGISTRY
    )
    assert not result.refused, result.findings


class ReconcileBaselinesTests(unittest.TestCase):
    """On-demand baseline reconciliation for Finder-synced iPhone plays."""

    def setUp(self) -> None:
        self.conn = fixtures.temp_store(self)

    def test_fewer_than_two_baselines_returns_empty(self) -> None:
        self.assertEqual(store_baselines.reconcile(self.conn), ())
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        self.assertEqual(store_baselines.reconcile(self.conn), ())

    def test_single_iphone_play_emits_timed_play(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=6, last_played_at=BASE + 1500)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        expected = store_baselines.ReconciledPlay(
            source="iphone_sync",
            artist="The Paper Lanterns",
            track="Harbor Lights at Noon",
            album="Harbor Sessions",
            duration_seconds=200,
            file_path=PATH_A,
            persistent_id=PID_A,
            recording_mbid=MBID_A,
            timed=True,
            listened_at=BASE + 1500,
            window_start=T0,
            window_end=T1,
        )
        self.assertEqual(store_baselines.reconcile(self.conn), (expected,))

    def test_multi_iphone_plays_emits_one_timed_and_rest_untimed(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=8, last_played_at=BASE + 1800)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(
            [(p.timed, p.listened_at, p.window_start, p.window_end) for p in result],
            [(True, BASE + 1800, T0, T1), (False, None, T0, T1), (False, None, T0, T1)],
        )

    def test_d1_subtracts_completed_mac_scrobbler_plays(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=8, last_played_at=BASE + 1950)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                listened_at=BASE + 1100,
                heard=200,
                length_ms=200_000,
                ls_persistent_id=PID_A,
            ),
            fixtures.listen(
                play_id=PLAY_B,
                listened_at=BASE + 1400,
                heard=200,
                length_ms=200_000,
                ls_persistent_id=PID_A,
            ),
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].timed, result[0].listened_at), (True, BASE + 1950))

    def test_d1_ignores_non_coupled_clients(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=6, last_played_at=BASE + 1500)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                client="spotify",
                listened_at=BASE + 1200,
                heard=200,
                length_ms=200_000,
                ls_persistent_id=PID_A,
            ),
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].source, store_baselines.IPHONE_SYNC_SOURCE)

    def test_d1_does_not_subtract_partial_mac_play_not_counted_by_music(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=6, last_played_at=BASE + 1800)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        # 60% heard (120 s of 200 s): A2-counted, below 90% completion, no F4 jump.
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                listened_at=BASE + 1100,
                heard=120,
                length_ms=200_000,
                ls_persistent_id=PID_A,
            ),
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].timed, result[0].listened_at), (True, BASE + 1800))

    def test_d1_uses_f4_music_played_count_increment(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=7, last_played_at=BASE + 1950)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        # First play is < 90% heard, but second carries ls_music_played_count = first + 1.
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                listened_at=BASE + 1100,
                heard=120,
                length_ms=200_000,
                ls_persistent_id=PID_A,
                ls_music_played_count=5,
            ),
            fixtures.listen(
                play_id=PLAY_B,
                listened_at=BASE + 1400,
                heard=200,
                length_ms=200_000,
                ls_persistent_id=PID_A,
                ls_music_played_count=6,
            ),
        )
        self.assertEqual(store_baselines.reconcile(self.conn), ())

    def test_mac_play_clobbering_last_played_at_makes_iphone_play_untimed(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        load_baseline(
            self.conn,
            captured_at=T1,
            tracks=[track_entry(play_count=7, last_played_at=BASE + 1905)],
        )
        # Completed Mac play ends at 1700 + 200 = 1900 (within +-15 s of 1905).
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                listened_at=BASE + 1700,
                heard=200,
                length_ms=200_000,
                ls_persistent_id=PID_A,
            ),
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual(
            (
                result[0].timed,
                result[0].listened_at,
                result[0].window_start,
                result[0].window_end,
            ),
            (False, None, T0, T1),
        )

    def test_newly_added_track_counts_only_if_last_played_in_window(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        added_in_window = track_entry(
            artist="The Glass Choir",
            track="Signal Tower",
            album="Night Relay",
            play_count=2,
            last_played_at=BASE + 1500,
            persistent_id=PID_B,
            file_path=PATH_B,
            recording_mbid=None,
        )
        added_old = track_entry(
            artist="The Clockmakers",
            track="Old Chime",
            album="Archive",
            play_count=10,
            last_played_at=BASE + 500,
            persistent_id="EEEE5555FFFF6666",
            file_path="/music/Clockmakers/Old Chime.mp3",
            recording_mbid=None,
        )
        load_baseline(
            self.conn,
            captured_at=T1,
            tracks=[track_entry(play_count=5), added_in_window, added_old],
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(
            [(p.track, p.timed, p.listened_at) for p in result],
            [("Signal Tower", True, BASE + 1500), ("Signal Tower", False, None)],
        )

    def test_non_advancing_baseline_and_decreased_count_clamped(self) -> None:
        load_baseline(
            self.conn,
            captured_at=T0,
            tracks=[track_entry(play_count=10)],
            version="0.1.0",
        )
        load_baseline(
            self.conn,
            captured_at=T0,
            tracks=[track_entry(play_count=12, last_played_at=T0)],
            version="0.1.1",
        )
        load_baseline(
            self.conn,
            captured_at=T1,
            tracks=[track_entry(play_count=9, last_played_at=BASE + 1500)],
            version="0.1.2",
        )
        self.assertEqual(store_baselines.reconcile(self.conn), ())

    def test_d2_fallback_matching_by_path_and_names(self) -> None:
        b0_path = track_entry(
            play_count=3,
            persistent_id=None,
            file_path="/music/Lanterns//01 Harbor Lights.mp3",
            recording_mbid=None,
        )
        b0_name = track_entry(
            artist="The Glass Choir",
            track="Signal Tower",
            album="Night Relay",
            play_count=4,
            persistent_id=None,
            file_path="/music/OldFolder/Signal.mp3",
            recording_mbid=None,
        )
        b1_path = track_entry(
            play_count=5,
            last_played_at=BASE + 1800,
            persistent_id=None,
            file_path="/music/Lanterns/01 Harbor Lights.mp3",
            recording_mbid=None,
        )
        b1_name = track_entry(
            artist="the glass choir",
            track="SIGNAL TOWER",
            album="night relay",
            play_count=5,
            last_played_at=BASE + 1600,
            persistent_id=None,
            file_path="/music/NewFolder/Signal.mp3",
            recording_mbid=None,
        )
        load_baseline(self.conn, captured_at=T0, tracks=[b0_path, b0_name])
        load_baseline(self.conn, captured_at=T1, tracks=[b1_path, b1_name])
        ingest_listens(
            self.conn,
            fixtures.listen(
                play_id=PLAY_A,
                listened_at=BASE + 1100,
                heard=200,
                length_ms=200_000,
                artist="Different Artist Tag",
                track="Different Track Tag",
                ls_file_path="/music/Lanterns/./01 Harbor Lights.mp3",
            ),
        )
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(
            [(p.track, p.timed, p.listened_at) for p in result],
            [
                ("Harbor Lights at Noon", True, BASE + 1800),
                ("SIGNAL TOWER", True, BASE + 1600),
            ],
        )

    def test_ignored_and_amended_mac_plays_and_readonly_connection(self) -> None:
        db_path = fixtures.store_path(self)
        rw_conn = store_db.open_store(db_path)
        self.addCleanup(rw_conn.close)

        t0_item = track_entry(
            album=None, play_count=2, persistent_id=None, file_path=None
        )
        t1_item = track_entry(
            album=None,
            play_count=4,
            last_played_at=BASE + 1800,
            persistent_id=None,
            file_path=None,
        )
        load_baseline(rw_conn, captured_at=T0, tracks=[t0_item])
        load_baseline(rw_conn, captured_at=T1, tracks=[t1_item])
        ingest_listens(
            rw_conn,
            fixtures.listen(
                play_id=PLAY_A, listened_at=BASE + 1100, heard=200, length_ms=200_000
            ),
            fixtures.listen(
                play_id=PLAY_B,
                piece=1,
                listened_at=BASE + 1300,
                heard=100,
                length_ms=200_000,
                track="Typo",
            ),
            fixtures.listen(
                play_id=PLAY_B,
                piece=2,
                listened_at=BASE + 1450,
                heard=100,
                length_ms=200_000,
                track="Typo",
            ),
        )
        store_correct.make_correction(
            rw_conn,
            client="scrobbler",
            play_id=PLAY_A,
            kind="ignore",
            amend=None,
            now=NOW,
            new_id=FIX_1,
            registry=fixtures.REGISTRY,
        )
        store_correct.make_correction(
            rw_conn,
            client="scrobbler",
            play_id=PLAY_B,
            kind="amend",
            amend={"track_name": "Harbor Lights at Noon"},
            now=NOW,
            new_id=FIX_2,
            registry=fixtures.REGISTRY,
        )

        ro_conn = store_db.open_readonly(db_path, timeout=1.0)
        assert ro_conn is not None
        self.addCleanup(ro_conn.close)
        result = store_baselines.reconcile(ro_conn)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].listened_at, BASE + 1800)

    def test_a2_fallback_when_mac_play_length_ms_is_none(self) -> None:
        t_after = track_entry(play_count=3, last_played_at=BASE + 1900)
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=1)])
        load_baseline(self.conn, captured_at=T1, tracks=[t_after])
        p1 = fixtures.listen(
            play_id=PLAY_A,
            listened_at=BASE + 1100,
            heard=240,
            length_ms=None,
            ls_persistent_id=PID_A,
        )
        p2 = fixtures.listen(
            play_id=PLAY_B,
            listened_at=BASE + 1500,
            heard=120,
            length_ms=None,
            ls_persistent_id=PID_A,
        )
        ingest_listens(self.conn, p1, p2)
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].timed, result[0].listened_at), (True, BASE + 1900))

    def test_zero_length_ms_mac_skip_and_duration_rounding(self) -> None:
        t_before = track_entry(play_count=1, duration_ms=200_600)
        t_after = track_entry(
            play_count=2, last_played_at=BASE + 1900, duration_ms=200_600
        )
        load_baseline(self.conn, captured_at=T0, tracks=[t_before])
        load_baseline(self.conn, captured_at=T1, tracks=[t_after])
        skip = fixtures.listen(
            play_id=PLAY_A,
            listened_at=BASE + 1100,
            heard=5,
            length_ms=0,
            ls_persistent_id=PID_A,
        )
        ingest_listens(self.conn, skip)
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual(
            (result[0].timed, result[0].listened_at, result[0].duration_seconds),
            (True, BASE + 1900, 201),
        )

    def test_coupled_client_foreign_listen_with_null_heard_ms_reconciles(self) -> None:
        load_baseline(self.conn, captured_at=T0, tracks=[track_entry(play_count=5)])
        t1 = [track_entry(play_count=7, last_played_at=BASE + 1900)]
        load_baseline(self.conn, captured_at=T1, tracks=t1)
        foreign: dict[str, object] = {
            "listened_at": BASE + 1100,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
                "release_name": "Harbor Sessions",
                "additional_info": {"submission_client": "scrobbler"},
            },
        }
        ingest_listens(self.conn, foreign)
        result = store_baselines.reconcile(self.conn)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].timed, result[0].listened_at), (True, BASE + 1900))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
