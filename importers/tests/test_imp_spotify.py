"""Unit and property tests for `imp_spotify`: Spotify Extended Streaming History parser."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

settings.register_profile(
    "importers_ci",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("importers_ci")

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import imp_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import imp_pipeline  # noqa: E402
import imp_spotify  # noqa: E402


def _music_entry(
    *,
    ts: object = "2025-03-15T12:30:45Z",
    ms_played: object = 185000,
    track: object = "Signal in the Fog",
    artist: object = "The Paper Lanterns",
    album: object = "First Light",
    uri: object = "spotify:track:7xSampleTrackId000001",
) -> dict[str, object]:
    """Build one synthetic Spotify Extended Streaming History music entry."""
    return {
        "ts": ts,
        "ms_played": ms_played,
        "master_metadata_track_name": track,
        "master_metadata_album_artist_name": artist,
        "master_metadata_album_album_name": album,
        "spotify_track_uri": uri,
        "episode_name": None,
        "episode_show_name": None,
    }


def _podcast_entry(
    *,
    ts: object = "2025-03-16T08:15:00Z",
    ms_played: object = 600000,
    episode: object = "Episode 42: Tape Loops",
    show: object = "Analog Mechanics",
) -> dict[str, object]:
    """Build one synthetic Spotify Extended Streaming History podcast entry."""
    return {
        "ts": ts,
        "ms_played": ms_played,
        "master_metadata_track_name": None,
        "master_metadata_album_artist_name": None,
        "master_metadata_album_album_name": None,
        "spotify_track_uri": None,
        "episode_name": episode,
        "episode_show_name": show,
    }


def _to_bytes(payload: object) -> bytes:
    """Serialize a JSON-compatible object to UTF-8 bytes."""
    return json.dumps(payload).encode("utf-8")


class ParseSpotifyJsonBytesTest(unittest.TestCase):
    """Parsing Spotify Extended History JSON bytes into contract-shaped listens."""

    def test_public_constants(self) -> None:
        self.assertEqual(imp_spotify.SOURCE_NAME, "spotify")
        self.assertEqual(imp_spotify.CLIENT_NAME, "listensmith_import_spotify")
        self.assertEqual(imp_spotify.DEFAULT_MIN_SECONDS, 30)

    def test_parses_music_entry_with_uri_and_omits_duration_played(self) -> None:
        raw = _to_bytes([_music_entry()])
        outcome = imp_spotify.parse_spotify_json_bytes(raw, client_version="0.2.0")

        self.assertEqual(outcome.source, "spotify")
        self.assertEqual(outcome.errors, ())
        self.assertEqual(dict(outcome.skipped), {})
        self.assertEqual(len(outcome.listens), 1)

        listen = outcome.listens[0]
        self.assertEqual(listen["listened_at"], 1742041845)
        meta = listen["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "The Paper Lanterns")
        self.assertEqual(meta["track_name"], "Signal in the Fog")
        self.assertEqual(meta["release_name"], "First Light")

        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual(info["submission_client"], "listensmith_import_spotify")
        self.assertEqual(info["submission_client_version"], "0.2.0")
        self.assertEqual(info["music_service"], "spotify.com")
        self.assertEqual(info["media_player"], "Spotify")
        expected_url = "https://open.spotify.com/track/7xSampleTrackId000001"
        self.assertEqual(info["spotify_id"], expected_url)
        self.assertEqual(info["origin_url"], expected_url)
        self.assertNotIn("duration_played_ms", info)
        self.assertNotIn("duration_ms", info)
        self.assertNotIn("ls_play_id", info)

    def test_music_entry_without_album_or_track_uri(self) -> None:
        entries = [
            _music_entry(album=None, uri=None),
            _music_entry(album="   ", uri="spotify:local:artist:album:track:180"),
            _music_entry(album=123, uri="spotify:track:   "),
        ]
        outcome = imp_spotify.parse_spotify_json_bytes(_to_bytes(entries))

        self.assertEqual(len(outcome.listens), 3)
        for listen in outcome.listens:
            meta = listen["track_metadata"]
            assert isinstance(meta, dict)
            self.assertNotIn("release_name", meta)
            info = meta["additional_info"]
            assert isinstance(info, dict)
            self.assertNotIn("spotify_id", info)
            self.assertNotIn("origin_url", info)

    def test_skips_short_and_invalid_ms_played(self) -> None:
        entries = [
            _music_entry(ms_played=29999),
            _music_entry(ms_played=30000),
            _music_entry(ms_played=True),
            _music_entry(ms_played=False),
            _music_entry(ms_played=-5),
            _music_entry(ms_played="60000"),
            _music_entry(ms_played=None),
        ]
        outcome = imp_spotify.parse_spotify_json_bytes(_to_bytes(entries))

        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(dict(outcome.skipped), {"too_short": 6})

    def test_min_seconds_zero_accepts_zero_ms_and_negative_raises(self) -> None:
        raw = _to_bytes([_music_entry(ms_played=0)])
        outcome = imp_spotify.parse_spotify_json_bytes(raw, min_seconds=0)
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(dict(outcome.skipped), {})
        with self.assertRaises(ValueError):
            imp_spotify.parse_spotify_json_bytes(raw, min_seconds=-1)

    def test_skips_podcasts_by_default_and_includes_when_enabled(self) -> None:
        raw = _to_bytes([_podcast_entry()])

        skipped = imp_spotify.parse_spotify_json_bytes(raw)
        self.assertEqual(len(skipped.listens), 0)
        self.assertEqual(dict(skipped.skipped), {"podcast": 1})

        included = imp_spotify.parse_spotify_json_bytes(raw, include_podcasts=True)
        self.assertEqual(len(included.listens), 1)
        self.assertEqual(dict(included.skipped), {})
        listen = included.listens[0]
        meta = listen["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "Analog Mechanics")
        self.assertEqual(meta["track_name"], "Episode 42: Tape Loops")
        self.assertNotIn("release_name", meta)
        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual(info["ls_media_type"], "podcast")
        self.assertEqual(info["music_service"], "spotify.com")
        self.assertEqual(info["media_player"], "Spotify")
        self.assertNotIn("duration_played_ms", info)

    def test_skips_missing_metadata_and_audiobooks(self) -> None:
        entries = [
            {
                "ts": "2025-03-15T12:30:45Z",
                "ms_played": 120000,
                "audiobook_title": "Glass Harbor",
                "master_metadata_track_name": None,
                "master_metadata_album_artist_name": None,
                "episode_name": None,
                "episode_show_name": None,
            },
            _music_entry(track="   "),
            _music_entry(artist=""),
            _podcast_entry(episode=None),
        ]
        outcome = imp_spotify.parse_spotify_json_bytes(
            _to_bytes(entries), include_podcasts=True
        )
        self.assertEqual(len(outcome.listens), 0)
        self.assertEqual(dict(outcome.skipped), {"missing_metadata": 4})

    def test_skips_invalid_timestamps(self) -> None:
        entries = [
            _music_entry(ts=None),
            _music_entry(ts=1742041845),
            _music_entry(ts="2025-03-15T12:30:45"),
            _music_entry(ts="not-a-timestamp"),
        ]
        outcome = imp_spotify.parse_spotify_json_bytes(_to_bytes(entries))
        self.assertEqual(len(outcome.listens), 0)
        self.assertEqual(dict(outcome.skipped), {"invalid_timestamp": 4})

    def test_malformed_bytes_and_json_return_error_outcome(self) -> None:
        cases = [
            b"\xff\xfeinvalid",
            b"{not json",
            b'{"ts": "2025-03-15T12:30:45Z"}',
            b"[1, 2, 3]",
            b"[" * 2000 + b"]" * 2000,
        ]
        for raw in cases:
            outcome = imp_spotify.parse_spotify_json_bytes(raw)
            self.assertEqual(outcome.source, "spotify")
            self.assertEqual(outcome.listens, ())
            self.assertGreater(len(outcome.errors), 0)

    def test_parsed_listens_validate_against_contract(self) -> None:
        raw = _to_bytes([_music_entry(), _podcast_entry()])
        outcome = imp_spotify.parse_spotify_json_bytes(raw, include_podcasts=True)
        summary = imp_pipeline.dry_run_summary(outcome)
        self.assertEqual(summary.parsed, 2)
        self.assertEqual(summary.accepted, 2)
        self.assertEqual(summary.refused, 0)
        self.assertEqual(summary.errors, ())

    @given(st.binary())
    def test_fuzz_parse_spotify_json_bytes(self, raw: bytes) -> None:
        outcome = imp_spotify.parse_spotify_json_bytes(raw)
        self.assertEqual(outcome.source, imp_spotify.SOURCE_NAME)
        for listen in outcome.listens:
            ts = listen["listened_at"]
            assert isinstance(ts, int)
            self.assertGreaterEqual(ts, imp_pipeline.MIN_LISTENED_AT)
            self.assertLessEqual(ts, imp_pipeline.MAX_LISTENED_AT)
            meta = listen["track_metadata"]
            assert isinstance(meta, dict)
            info = meta["additional_info"]
            assert isinstance(info, dict)
            self.assertNotIn("duration_played_ms", info)


class LoadSpotifyExportTest(unittest.TestCase):
    """Loading Spotify exports from single JSON files, ZIP archives, and directories."""

    def test_loads_single_json_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "Streaming_History_Audio_2025_0.json"
            target.write_bytes(_to_bytes([_music_entry()]))
            outcome = imp_spotify.load_spotify_export(target)
            self.assertEqual(len(outcome.listens), 1)
            self.assertEqual(outcome.errors, ())

    def test_loads_zip_archive_and_merges_matching_members(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "spotify_export.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(
                    "Spotify Extended Streaming History/Streaming_History_Audio_2024_0.json",
                    _to_bytes(
                        [_music_entry(track="Track One"), _music_entry(ms_played=1000)]
                    ),
                )
                zf.writestr(
                    "Spotify Extended Streaming History/streaming_history_audio_2025_1.JSON",
                    _to_bytes([_podcast_entry()]),
                )
                zf.writestr(
                    "Spotify Extended Streaming History/Streaming_History_Audio_2025_2.json",
                    b"{corrupt",
                )
                zf.writestr(
                    "Spotify Extended Streaming History/Streaming_History_Video_2024_0.json",
                    _to_bytes([_music_entry(track="Ignored Video")]),
                )
                zf.writestr("ReadMeFirst.pdf", b"%PDF-1.4")

            outcome = imp_spotify.load_spotify_export(archive, include_podcasts=True)
            self.assertEqual(len(outcome.listens), 2)
            self.assertEqual(dict(outcome.skipped), {"too_short": 1})
            self.assertEqual(len(outcome.errors), 1)
            self.assertIn("Streaming_History_Audio_2025_2.json", outcome.errors[0])

    def test_loads_directory_recursive_depth_four_and_skips_appledouble(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Streaming_History_Audio_2025_1.json").write_bytes(
                _to_bytes([_music_entry(track="Second")])
            )
            (root / "Streaming_History_Audio_2024_0.json").write_bytes(
                _to_bytes([_music_entry(track="First"), _podcast_entry()])
            )
            (root / "._Streaming_History_Audio_2024_0.json").write_bytes(b"\xff\xfe")
            (root / "Streaming_History_Video_2024_0.json").write_bytes(
                _to_bytes([_music_entry(track="Video")])
            )
            # Subdirectory with a matching name must be ignored.
            (root / "Streaming_History_Audio_dir.json").mkdir()
            # Nested up to depth 4 is included; depth 5 is ignored.
            level4 = root / "a" / "b" / "c" / "d"
            level4.mkdir(parents=True)
            (level4 / "Streaming_History_Audio_2025_2.json").write_bytes(
                _to_bytes([_music_entry(track="Nested")])
            )
            level5 = level4 / "e"
            level5.mkdir()
            (level5 / "Streaming_History_Audio_2025_3.json").write_bytes(
                _to_bytes([_music_entry(track="TooDeep")])
            )

            outcome = imp_spotify.load_spotify_export(root)
            self.assertEqual(len(outcome.listens), 3)
            tracks: list[object] = []
            for listen in outcome.listens:
                meta = listen["track_metadata"]
                assert isinstance(meta, dict)
                tracks.append(meta["track_name"])
            self.assertEqual(tracks, ["First", "Second", "Nested"])
            self.assertEqual(dict(outcome.skipped), {"podcast": 1})
            with self.assertRaises(ValueError):
                imp_spotify.load_spotify_export(root, min_seconds=-1)

    def test_raises_input_error_for_missing_path_or_empty_containers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(imp_pipeline.InputError):
                imp_spotify.load_spotify_export(root / "does_not_exist.json")

            empty_dir = root / "empty"
            empty_dir.mkdir()
            (empty_dir / "other.json").write_bytes(b"[]")
            with self.assertRaises(imp_pipeline.InputError):
                imp_spotify.load_spotify_export(empty_dir)

            empty_zip = root / "empty.zip"
            with zipfile.ZipFile(empty_zip, "w") as zf:
                zf.writestr("ReadMe.txt", b"hello")
            with self.assertRaises(imp_pipeline.InputError):
                imp_spotify.load_spotify_export(empty_zip)

    def test_skips_lone_surrogate_entries_cleanly(self) -> None:
        raw = (
            b'[{"ts":"2025-03-10T12:00:00Z","ms_played":180000,'
            b'"master_metadata_track_name":"Good Track",'
            b'"master_metadata_album_artist_name":"Good Artist"},'
            b'{"ts":"2025-03-10T12:05:00Z","ms_played":180000,'
            b'"master_metadata_track_name":"Bad\\uD800Track",'
            b'"master_metadata_album_artist_name":"Good Artist"},'
            b'{"ts":"2025-03-10T12:10:00Z","ms_played":180000,'
            b'"episode_name":"Bad\\uD800Episode",'
            b'"episode_show_name":"Good Show"}]'
        )
        outcome = imp_spotify.parse_spotify_json_bytes(raw, include_podcasts=True)
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(outcome.skipped, {"invalid_metadata": 2})
        self.assertEqual(outcome.errors, ())

    def test_rejects_oversized_json_integer_cleanly(self) -> None:
        raw = b'[{"ms_played":' + b"9" * 5000 + b"}]"
        outcome = imp_spotify.parse_spotify_json_bytes(raw)
        self.assertEqual(outcome.listens, ())
        self.assertEqual(len(outcome.errors), 1)
        self.assertIn("invalid JSON", outcome.errors[0])

    def test_rejects_non_standard_json_constants(self) -> None:
        for raw in (b'[{"ms_played": NaN}]', b'[{"ms_played": Infinity}]'):
            outcome = imp_spotify.parse_spotify_json_bytes(raw)
            self.assertEqual(outcome.listens, ())
            self.assertEqual(len(outcome.errors), 1)
            self.assertIn("invalid JSON", outcome.errors[0])


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
