"""Tests for ln_recent_tracks: chronological recent listens with corrections and dedup."""

from __future__ import annotations

import json
import sqlite3
import unittest

import _ln_fixtures
import contract
import ln_recent_tracks
import store_correct
import store_db
import store_ingest
from ln_recent_tracks import RecentTrack

NOW = 1_800_000_000
BASE_TIME = 1_793_000_000
REGISTRY = contract.load_registry()
PLAY_1 = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PLAY_2 = "1b2c3d4e-5f60-4b7c-9d8e-0f1a2b3c4d5e"
PLAY_3 = "2c3d4e5f-6071-4c8d-ae9f-1a2b3c4d5e6f"
PLAY_4 = "3d4e5f60-7182-4d9e-bfa0-2b3c4d5e6f70"
CORR_1 = "aaaa1111-2222-4333-8444-555566667777"
CORR_2 = "bbbb1111-2222-4333-8444-555566667777"


def make_listen(
    play_id: str,
    *,
    artist: str = "Marigold Static",
    title: str = "Quiet Engines",
    album: str | None = "Night Transit",
    listened_at: int = BASE_TIME,
    piece: int = 1,
    source: str | None = None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    file_path: str | None = None,
) -> dict[str, object]:
    """One invented listen shaped for `store_ingest.ingest`."""
    info: dict[str, object] = {
        "submission_client": "scrobbler",
        "submission_client_version": "0.1.0",
        "duration_played": 201,
        "ls_play_id": play_id,
        "ls_piece": piece,
    }
    if file_path is not None and source is None:
        source = "local_file"
    if source is not None:
        info["ls_source"] = source
    if catalog_id is not None:
        info["ls_catalog_id"] = catalog_id
    if catalog_provider is not None:
        info["ls_catalog_provider"] = catalog_provider
    if file_path is not None:
        info["ls_file_path"] = file_path
    metadata: dict[str, object] = {
        "artist_name": artist,
        "track_name": title,
        "additional_info": info,
    }
    if album is not None:
        metadata["release_name"] = album
    return {"listened_at": listened_at, "track_metadata": metadata}


class RecentTracksTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = _ln_fixtures.temp_home(self)
        self.path = folder / "store" / "listens.db"
        self.conn = store_db.open_store(self.path)
        self.addCleanup(self.conn.close)

    def ingest(self, *listens: dict[str, object]) -> None:
        body = json.dumps({"listen_type": "import", "payload": list(listens)}).encode()
        result = store_ingest.ingest(self.conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)

    def test_returns_newest_first_up_to_limit(self) -> None:
        self.ingest(
            make_listen(PLAY_1, title="First", listened_at=BASE_TIME + 100),
            make_listen(PLAY_2, title="Second", listened_at=BASE_TIME + 200),
            make_listen(PLAY_3, title="Third", listened_at=BASE_TIME + 300),
        )
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=2)
        self.assertEqual([t.title for t in tracks], ["Third", "Second"])
        self.assertEqual(
            [t.listened_at for t in tracks], [BASE_TIME + 300, BASE_TIME + 200]
        )
        self.assertEqual(ln_recent_tracks.recent_tracks(self.path, limit=0), [])

    def test_collapses_multi_piece_play_keeping_newest_time(self) -> None:
        path = "/Volumes/Library/Music/Band/Album/01.mp3"
        self.ingest(
            make_listen(
                PLAY_1,
                title="Long Song",
                listened_at=BASE_TIME + 100,
                piece=1,
                file_path=path,
            ),
            make_listen(
                PLAY_1,
                title="Long Song",
                listened_at=BASE_TIME + 250,
                piece=2,
                file_path=path,
            ),
            make_listen(
                PLAY_2, title="Other Song", listened_at=BASE_TIME + 180, piece=1
            ),
        )
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=12)
        self.assertEqual(
            tracks,
            [
                RecentTrack(
                    title="Long Song",
                    artist="Marigold Static",
                    album="Night Transit",
                    listened_at=BASE_TIME + 250,
                    file_path=path,
                ),
                RecentTrack(
                    title="Other Song",
                    artist="Marigold Static",
                    album="Night Transit",
                    listened_at=BASE_TIME + 180,
                ),
            ],
        )

    def test_drops_ignored_and_overlays_amended_plays(self) -> None:
        self.ingest(
            make_listen(
                PLAY_1,
                artist="Wrong Band",
                title="Old Title",
                album="Old Album",
                listened_at=BASE_TIME + 100,
                source="catalog",
                catalog_id="1700000001",
            ),
            make_listen(PLAY_2, title="Skipped", listened_at=BASE_TIME + 200),
        )
        store_correct.make_correction(
            self.conn,
            client="scrobbler",
            play_id=PLAY_1,
            kind=store_correct.AMEND,
            amend={
                "artist_name": "Right Band",
                "track_name": "New Title",
                "release_name": "New Album",
                "additional_info": {"ls_catalog_provider": "apple_music"},
            },
            now=NOW,
            new_id=CORR_1,
            registry=REGISTRY,
        )
        store_correct.make_correction(
            self.conn,
            client="scrobbler",
            play_id=PLAY_2,
            kind=store_correct.IGNORE,
            amend=None,
            now=NOW,
            new_id=CORR_2,
            registry=REGISTRY,
        )
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=12)
        self.assertEqual(
            tracks,
            [
                RecentTrack(
                    title="New Title",
                    artist="Right Band",
                    album="New Album",
                    listened_at=BASE_TIME + 100,
                    catalog_id="1700000001",
                    catalog_provider="apple_music",
                )
            ],
        )

    def test_extracts_catalog_and_file_metadata_and_tolerates_damaged_body(
        self,
    ) -> None:
        self.ingest(
            make_listen(
                PLAY_1,
                title="Streamed",
                album=None,
                listened_at=BASE_TIME + 300,
                source="catalog",
                catalog_id="sp123",
                catalog_provider="spotify",
            ),
            make_listen(
                PLAY_2,
                title="Local",
                listened_at=BASE_TIME + 200,
                source="local_file",
                file_path="/Volumes/Library/Music/02.mp3",
            ),
        )
        cur = self.conn.execute(
            "INSERT INTO submissions(body, received_at) VALUES (?, ?)",
            (b"not-json", NOW),
        )
        self.conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, "
            "play_id, piece, listened_at, artist_name, track_name, release_name, "
            "media_type, source, length_ms, heard_ms) VALUES (?, 0, 'scrobbler', ?, "
            "1, ?, 'Ghost Choir', 'Damaged', NULL, 'music', 'radio', NULL, 1)",
            (cur.lastrowid, PLAY_3, BASE_TIME + 100),
        )
        self.conn.commit()
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=12)
        self.assertEqual(
            tracks,
            [
                RecentTrack(
                    title="Streamed",
                    artist="Marigold Static",
                    album=None,
                    listened_at=BASE_TIME + 300,
                    catalog_id="sp123",
                    catalog_provider="spotify",
                ),
                RecentTrack(
                    title="Local",
                    artist="Marigold Static",
                    album="Night Transit",
                    listened_at=BASE_TIME + 200,
                    file_path="/Volumes/Library/Music/02.mp3",
                ),
                RecentTrack(
                    title="Damaged",
                    artist="Ghost Choir",
                    album=None,
                    listened_at=BASE_TIME + 100,
                ),
            ],
        )

    def test_returns_empty_on_missing_empty_or_wrong_schema(self) -> None:
        self.assertEqual(
            ln_recent_tracks.recent_tracks(self.path.parent / "absent.db"), []
        )
        self.assertEqual(ln_recent_tracks.recent_tracks(self.path), [])
        self.ingest(make_listen(PLAY_1, listened_at=BASE_TIME + 100))
        self.conn.execute(f"PRAGMA user_version = {store_db.SCHEMA_VERSION + 1}")
        self.conn.commit()
        self.assertEqual(ln_recent_tracks.recent_tracks(self.path), [])

    def test_corrupt_db_raises_and_closes_connection(self) -> None:
        corrupt = self.path.parent / "corrupt.db"
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises(sqlite3.DatabaseError):
            ln_recent_tracks.recent_tracks(corrupt)

    def test_skips_empty_names_and_non_dict_metadata(self) -> None:
        cur = self.conn.execute(
            "INSERT INTO submissions(body, received_at) VALUES (?, ?)",
            (json.dumps({"payload": [{"track_metadata": "bad"}]}).encode(), NOW),
        )
        self.conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, "
            "play_id, piece, listened_at, artist_name, track_name, release_name, "
            "media_type, source, length_ms, heard_ms) VALUES (?, 0, 'scrobbler', ?, "
            "1, 200, 'Band', 'Title', NULL, 'music', 'radio', NULL, 1)",
            (cur.lastrowid, PLAY_1),
        )
        self.conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, "
            "play_id, piece, listened_at, artist_name, track_name, release_name, "
            "media_type, source, length_ms, heard_ms) VALUES (?, 0, 'scrobbler', ?, "
            "1, 300, '', 'No Artist', NULL, 'music', 'radio', NULL, 1)",
            (cur.lastrowid, PLAY_2),
        )
        self.conn.commit()
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=12)
        self.assertEqual(
            tracks,
            [RecentTrack(title="Title", artist="Band", album=None, listened_at=200)],
        )

    def test_preserves_podcast_media_type(self) -> None:
        podcast = make_listen(
            PLAY_1,
            title="Episode 7",
            artist="Podcast Host",
            album="Weekly Tech",
            listened_at=BASE_TIME + 100,
        )
        meta = podcast["track_metadata"]
        assert isinstance(meta, dict)
        info = meta["additional_info"]
        assert isinstance(info, dict)
        info["ls_media_type"] = "podcast"
        self.ingest(podcast)
        tracks = ln_recent_tracks.recent_tracks(self.path, limit=12)
        self.assertEqual(
            tracks,
            [
                RecentTrack(
                    title="Episode 7",
                    artist="Podcast Host",
                    album="Weekly Tech",
                    listened_at=BASE_TIME + 100,
                    media_type="podcast",
                )
            ],
        )


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
