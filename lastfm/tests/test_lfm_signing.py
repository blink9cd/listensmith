"""Unit tests for Last.fm signing and payload builders in `lfm_bridge`."""

from __future__ import annotations

import contextlib
import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lfm_libs  # noqa: E402, F401 - bootstraps store, insights, contract, utilities
import ins_read  # noqa: E402
import lfm_bridge  # noqa: E402
import lfm_cache  # noqa: E402

_DUMMY_LFM = lfm_bridge.LastfmCredentials(
    api_key="<dummy-lfm-key>",
    api_secret="<dummy-lfm-secret>",
    session_key="<dummy-lfm-session>",
)


def _make_play(
    play_id: str, listened_at: int, track: str, album: str | None = None
) -> ins_read.PlayRecord:
    return ins_read.PlayRecord(
        submission_client="scrobbler",
        play_id=play_id,
        listened_at=listened_at,
        artist="Glass Harbor",
        track=track,
        album=album,
        heard_ms=180000,
        length_ms=200000,
        counted=True,
    )


class SigningAndPayloadsTest(unittest.TestCase):
    """Pure Last.fm signature and payload builders match wire contracts."""

    def test_sign_lastfm_params_matches_known_md5_vector(self) -> None:
        params = {
            "method": "track.scrobble",
            "api_key": "key-alpha",
            "sk": "sess-beta",
            "artist[0]": "Glass Harbor",
            "track[0]": "Harbor Lights",
            "timestamp[0]": "1742000000",
            "format": "json",
            "callback": "ignored_cb",
        }
        expected_raw = (
            "api_keykey-alpha"
            "artist[0]Glass Harbor"
            "methodtrack.scrobble"
            "sksess-beta"
            "timestamp[0]1742000000"
            "track[0]Harbor Lights"
            "secret-gamma"
        ).encode("utf-8")
        expected_hex = hashlib.md5(expected_raw, usedforsecurity=False).hexdigest()

        sig = lfm_bridge.sign_lastfm_params(params, "secret-gamma")
        self.assertEqual(sig, expected_hex)
        stripped = {k: v for k, v in params.items() if k not in {"format", "callback"}}
        self.assertEqual(lfm_bridge.sign_lastfm_params(stripped, "secret-gamma"), sig)

    def test_build_lastfm_scrobble_params_includes_optional_album_and_sig(self) -> None:
        plays = [
            _make_play("p1", 1742000000, "Harbor Lights", "Tidepool"),
            _make_play("p2", 1742000100, "Drift", None),
        ]
        params = lfm_bridge.build_lastfm_scrobble_params(plays, _DUMMY_LFM)
        expected = {
            "method": "track.scrobble",
            "api_key": _DUMMY_LFM.api_key,
            "sk": _DUMMY_LFM.session_key,
            "format": "json",
            "artist[0]": "Glass Harbor",
            "track[0]": "Harbor Lights",
            "timestamp[0]": "1742000000",
            "album[0]": "Tidepool",
            "artist[1]": "Glass Harbor",
            "track[1]": "Drift",
            "timestamp[1]": "1742000100",
        }
        without_sig = {k: v for k, v in params.items() if k != "api_sig"}
        self.assertEqual(without_sig, expected)
        self.assertEqual(
            params["api_sig"],
            lfm_bridge.sign_lastfm_params(without_sig, _DUMMY_LFM.api_secret),
        )

    def test_build_listenbrainz_payload_formats_import_listens(self) -> None:
        plays = [
            _make_play("p1", 1742000000, "Harbor Lights", "Tidepool"),
            _make_play("p2", 1742000100, "Drift", None),
        ]
        payload = lfm_bridge.build_listenbrainz_payload(plays)
        self.assertEqual(payload["listen_type"], "import")
        items = payload["payload"]
        assert isinstance(items, list)
        self.assertEqual(len(items), 2)
        self.assertEqual(
            items[0],
            {
                "listened_at": 1742000000,
                "track_metadata": {
                    "artist_name": "Glass Harbor",
                    "track_name": "Harbor Lights",
                    "release_name": "Tidepool",
                },
            },
        )
        self.assertEqual(
            items[1],
            {
                "listened_at": 1742000100,
                "track_metadata": {
                    "artist_name": "Glass Harbor",
                    "track_name": "Drift",
                },
            },
        )


class CacheStorageTest(unittest.TestCase):
    """`open_cache`, `upsert_artist`, and `load_all_cached` persist metadata cleanly."""

    def test_round_trip_and_missing_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "nested" / "lfm_cache.sqlite3"
            self.assertEqual(lfm_cache.load_all_cached(cache_path), {})
            self.assertFalse(cache_path.exists())

            first = lfm_cache.ArtistMeta(
                "Glass Harbor", 1000, 5000, ("post-rock",), ("Tidepool",), 100
            )
            updated = lfm_cache.ArtistMeta(
                "Glass Harbor",
                1200,
                6000,
                ("post-rock", "ambient"),
                ("Tidepool", "Solar Drift"),
                200,
            )
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(mode).lower(), "delete")
                lfm_cache.upsert_artist(conn, first)
                lfm_cache.upsert_artist(conn, updated)
            self.assertEqual(
                lfm_cache.load_all_cached(cache_path), {"glass harbor": updated}
            )
            empty_db = Path(tmp) / "empty.sqlite3"
            with contextlib.closing(sqlite3.connect(empty_db)):
                pass
            self.assertEqual(lfm_cache.load_all_cached(empty_db), {})

    def test_load_all_cached_handles_corrupt_json_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.sqlite3"
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                conn.execute(
                    "INSERT INTO artists VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("corrupt", "Corrupt", 10, 20, "{bad", '"not-a-list"', 50),
                )
                conn.commit()
            loaded = lfm_cache.load_all_cached(cache_path)
            self.assertEqual(loaded["corrupt"].tags, ())
            self.assertEqual(loaded["corrupt"].similar, ())


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
