"""Tests for rc_read: read-only store loading, schema guard, and corrections."""

from __future__ import annotations

import itertools
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402, F401 - puts recap/src and shared modules on sys.path
import contract  # noqa: E402
import rc_read  # noqa: E402
import store_correct  # noqa: E402
import store_db  # noqa: E402
import store_import  # noqa: E402
import store_ingest  # noqa: E402

REGISTRY = contract.load_registry()
NOW = 1_800_000_000
CLIENT = "scrobbler"
_SERIAL = itertools.count(1)


def make_listen(
    artist: str,
    track: str,
    at: int,
    *,
    album: str | None = "Saltwater Almanac",
    duration: int = 210,
    path: str | None = None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    mbid: str | None = None,
) -> dict[str, object]:
    """One invented listen record conforming to the contract."""
    info: dict[str, object] = {
        "submission_client": CLIENT,
        "submission_client_version": "0.1.0",
        "duration_played": duration,
        "ls_play_id": f"{next(_SERIAL):08x}-0000-4000-8000-000000000000",
        "ls_piece": 1,
    }
    if path is not None:
        info["ls_source"] = "local_file"
        info["ls_file_path"] = path
    if catalog_id is not None:
        info["ls_source"] = "catalog"
        info["ls_catalog_id"] = catalog_id
    if catalog_provider is not None:
        info["ls_catalog_provider"] = catalog_provider
    if mbid is not None:
        info["recording_mbid"] = mbid
    metadata: dict[str, object] = {
        "artist_name": artist,
        "track_name": track,
        "additional_info": info,
    }
    if album is not None:
        metadata["release_name"] = album
    return {"listened_at": at, "track_metadata": metadata}


class ReadListensTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "listens.sqlite3"
        self.conn = store_db.open_store(self.db_path)
        self.addCleanup(self.conn.close)

    def ingest(self, *entries: dict[str, object]) -> None:
        body = json.dumps({"listen_type": "import", "payload": list(entries)}).encode()
        result = store_ingest.ingest(self.conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)

    def test_reads_listens_in_ascending_time_order_with_metadata(self) -> None:
        self.ingest(
            make_listen(
                "Ghost Choir", "Late", 1_767_225_700, duration=180, path="/m/a/02.mp3"
            ),
            make_listen(
                "Marigold Static",
                "Early",
                1_767_225_600,
                duration=240,
                catalog_id="1700001",
            ),
        )
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual([r.track for r in rows], ["Early", "Late"])
        self.assertEqual(rows[0].duration_seconds, 240)
        self.assertEqual(rows[0].catalog_id, "1700001")
        self.assertEqual(rows[1].file_path, "/m/a/02.mp3")

    def test_applies_ignore_and_amend_corrections(self) -> None:
        first = make_listen("Typo Band", "Track One", 1_767_225_600)
        second = make_listen("Drop Band", "Track Two", 1_767_225_700)
        self.ingest(first, second)
        store_correct.make_correction(
            self.conn,
            client=CLIENT,
            play_id=str(store_db.info_of(first)["ls_play_id"]),
            kind=store_correct.AMEND,
            amend={"artist_name": "Fixed Band"},
            now=NOW,
            new_id=f"{next(_SERIAL):08x}-0000-4000-8000-000000000000",
            registry=REGISTRY,
        )
        store_correct.make_correction(
            self.conn,
            client=CLIENT,
            play_id=str(store_db.info_of(second)["ls_play_id"]),
            kind=store_correct.IGNORE,
            amend=None,
            now=NOW,
            new_id=f"{next(_SERIAL):08x}-0000-4000-8000-000000000000",
            registry=REGISTRY,
        )
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].artist, "Fixed Band")

    def test_missing_database_raises_store_error(self) -> None:
        with self.assertRaises(store_db.StoreError):
            rc_read.read_listens(self.db_path.parent / "missing.sqlite3")

    def test_wrong_schema_version_raises_store_error(self) -> None:
        bad = self.db_path.parent / "bad.sqlite3"
        conn = sqlite3.connect(bad)
        conn.execute("PRAGMA user_version = 999")
        conn.close()
        with self.assertRaises(store_db.StoreError):
            rc_read.read_listens(bad)

    def test_damaged_submission_body_and_correction_do_not_abort_read(self) -> None:
        entry = make_listen("Ghost Choir", "Still Standing", 1_767_225_600)
        self.ingest(entry)
        self.conn.execute("UPDATE submissions SET body = '{broken'")
        self.conn.execute(
            "INSERT INTO corrections (id, submission_client, play_id, kind, amend, made_at) "
            "VALUES ('c1', ?, ?, 'amend', '{broken', ?)",
            (CLIENT, str(store_db.info_of(entry)["ls_play_id"]), NOW),
        )
        self.conn.commit()
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].duration_seconds, 0)
        self.assertIsNone(rows[0].file_path)

    def test_nondict_metadata_and_blank_amended_artist_are_handled(self) -> None:
        first = make_listen("Ghost Choir", "Good", 1_767_225_600)
        second = make_listen("Drop Artist", "Blanked", 1_767_225_700)
        self.ingest(first, second)
        self.conn.execute(
            "UPDATE submissions SET body = ?",
            (
                json.dumps(
                    {
                        "payload": [
                            {"track_metadata": "not-a-dict"},
                            {"track_metadata": {}},
                        ]
                    }
                ).encode(),
            ),
        )
        self.conn.execute(
            "UPDATE listens SET artist_name = '' WHERE track_name = 'Blanked'"
        )
        self.conn.commit()
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual([r.track for r in rows], ["Good"])
        self.assertEqual(rows[0].duration_seconds, 0)

    def test_duration_falls_back_to_duration_played_ms_and_validates(self) -> None:
        entries = [
            make_listen("Artist A", "Ms Round Up", 1_767_225_600),
            make_listen("Artist A", "Ms Round Down", 1_767_225_700),
            make_listen("Artist A", "Ms Negative", 1_767_225_800),
            make_listen("Artist A", "Ms Invalid", 1_767_225_900),
            make_listen("Artist A", "Sec Precedence", 1_767_226_000, duration=0),
            make_listen("Artist A", "Sec Bool", 1_767_226_100),
        ]
        self.ingest(*entries)
        # Mutate submission JSON directly to exercise absent/invalid duration fields.
        payload = [
            {
                "track_metadata": {
                    "additional_info": {"duration_played_ms": 185_600},
                }
            },
            {
                "track_metadata": {
                    "additional_info": {"duration_played_ms": 185_400},
                }
            },
            {
                "track_metadata": {
                    "additional_info": {"duration_played_ms": -5_000},
                }
            },
            {
                "track_metadata": {
                    "additional_info": {"duration_played_ms": "not-a-number"},
                }
            },
            {
                "track_metadata": {
                    "additional_info": {
                        "duration_played": 0,
                        "duration_played_ms": 99_000,
                    },
                }
            },
            {
                "track_metadata": {
                    "additional_info": {"duration_played": True},
                }
            },
        ]
        self.conn.execute(
            "UPDATE submissions SET body = ?",
            (json.dumps({"payload": payload}).encode(),),
        )
        self.conn.commit()
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(
            [r.duration_seconds for r in rows],
            [186, 185, 0, 0, 0, 0],
        )

    def test_foreign_listen_duration_fallbacks_and_native_precedence(self) -> None:
        native = make_listen("Native Band", "Native Song", 1_767_225_900, duration=45)
        native_meta = native["track_metadata"]
        assert isinstance(native_meta, dict)
        native_info = native_meta["additional_info"]
        assert isinstance(native_info, dict)
        native_info["duration"] = 200

        self.ingest(
            {
                "listened_at": 1_767_225_600,
                "track_metadata": {
                    "artist_name": "Foreign Band",
                    "track_name": "Duration Ms Only",
                    "additional_info": {
                        "submission_client": "web_scrobbler",
                        "duration_ms": 215_000,
                    },
                },
            },
            {
                "listened_at": 1_767_225_700,
                "track_metadata": {
                    "artist_name": "Foreign Band",
                    "track_name": "Duration Sec Only",
                    "additional_info": {
                        "submission_client": "web_scrobbler",
                        "duration": 180,
                    },
                },
            },
            {
                "listened_at": 1_767_225_800,
                "track_metadata": {
                    "artist_name": "Foreign Band",
                    "track_name": "No Additional Info",
                },
            },
            native,
        )
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(
            [(r.track, r.duration_seconds) for r in rows],
            [
                ("Duration Ms Only", 215),
                ("Duration Sec Only", 180),
                ("No Additional Info", 0),
                ("Native Song", 45),
            ],
        )

    def test_reads_catalog_provider_and_defaults_none_when_absent(self) -> None:
        self.ingest(
            make_listen(
                "Legacy Band",
                "Old Stream",
                1_767_225_600,
                catalog_id="1700001",
            ),
            make_listen(
                "Apple Band",
                "Apple Stream",
                1_767_225_700,
                catalog_id="1700002",
                catalog_provider="apple_music",
            ),
            make_listen(
                "Spotify Band",
                "Spotify Stream",
                1_767_225_800,
                catalog_id="4uLU6hMCjMI75M1A2tKUQC",
                catalog_provider="spotify",
            ),
        )
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(
            [r.catalog_provider for r in rows],
            [None, "apple_music", "spotify"],
        )

    def test_read_listens_includes_source_and_reconciled_iphone_plays(self) -> None:
        t0 = 1_793_001_000
        t1 = 1_793_002_000
        self.ingest(make_listen("Ghost Choir", "Desk Song", t0 + 200, duration=200))
        for captured_at, play_count, last_played in (
            (t0, 5, None),
            (t1, 7, t0 + 500),
        ):
            track: dict[str, object] = {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights",
                "release_name": "Harbor Sessions",
                "duration_ms": 210_000,
                "play_count": play_count,
                "ls_persistent_id": "AAAA1111BBBB2222",
                "ls_file_path": "/music/Lanterns/01.mp3",
            }
            if last_played is not None:
                track["last_played_at"] = last_played
            doc = {
                "baseline_type": "play_counts",
                "captured_at": captured_at,
                "submission_client": "music-baseline",
                "submission_client_version": "0.1.0",
                "tracks": [track],
            }
            status = store_import.load_baseline(
                self.conn, json.dumps(doc).encode("utf-8"), now=NOW, registry=REGISTRY
            )
            self.assertEqual(status, store_import.LOADED)

        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [(r.source, r.timed, r.listened_at, r.effective_ts, r.track) for r in rows],
            [
                ("scrobbler", True, t0 + 200, t0 + 200, "Desk Song"),
                ("iphone_sync", True, t0 + 500, t0 + 500, "Harbor Lights"),
                ("iphone_sync", False, None, t1, "Harbor Lights"),
            ],
        )
        self.assertEqual(rows[1].window_start, t0)
        self.assertEqual(rows[1].window_end, t1)
        self.assertEqual(rows[2].window_start, t0)
        self.assertEqual(rows[2].window_end, t1)

    def test_effective_ts_returns_zero_when_untimed_and_window_end_missing(
        self,
    ) -> None:
        listen = rc_read.Listen(
            listened_at=None,
            artist="The Paper Lanterns",
            track="Harbor Lights",
            album=None,
            duration_seconds=200,
            file_path=None,
            catalog_id=None,
            recording_mbid=None,
            source="iphone_sync",
            timed=False,
            window_end=None,
        )
        self.assertEqual(listen.effective_ts, 0)

    def test_nondict_additional_info_with_amend_returns_empty_info(self) -> None:
        entry = make_listen("Ghost Choir", "Bad Info", 1_767_225_600)
        self.ingest(entry)
        store_correct.make_correction(
            self.conn,
            client=CLIENT,
            play_id=str(store_db.info_of(entry)["ls_play_id"]),
            kind=store_correct.AMEND,
            amend={"additional_info": {"ls_genre": "Ambient"}},
            now=NOW,
            new_id=f"{next(_SERIAL):08x}-0000-4000-8000-000000000000",
            registry=REGISTRY,
        )
        self.conn.execute(
            "UPDATE submissions SET body = ?",
            (
                json.dumps(
                    {
                        "payload": [
                            {
                                "track_metadata": {
                                    "artist_name": "Ghost Choir",
                                    "track_name": "Bad Info",
                                    "additional_info": [1, 2],
                                }
                            }
                        ]
                    }
                ).encode(),
            ),
        )
        self.conn.commit()
        rows = rc_read.read_listens(self.db_path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].duration_seconds, 0)
