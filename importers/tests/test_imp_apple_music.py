"""Unit and property tests for `imp_apple_music`: Apple Music Privacy Export CSV/ZIP parser."""

from __future__ import annotations

import csv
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

import imp_apple_music  # noqa: E402
import imp_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import imp_pipeline  # noqa: E402

_FULL_HEADER = (
    "Event Type,Event Start Timestamp,Event End Timestamp,"
    "Song Name,Artist Name,Container Name,"
    "Media Duration In Milliseconds,Play Duration Milliseconds"
)


class ParseAppleMusicCsvTest(unittest.TestCase):
    """Parsing Apple Music CSV bytes handles headers, events, timestamps, and durations."""

    def test_constants_match_contract_names(self) -> None:
        self.assertEqual(imp_apple_music.SOURCE_NAME, "apple-music")
        self.assertEqual(imp_apple_music.CLIENT_NAME, "listensmith_import_apple_music")

    def test_parses_bom_play_end_and_validates_against_contract(self) -> None:
        csv_text = "\n".join(
            [
                _FULL_HEADER,
                (
                    "PLAY_END,2025-03-15T12:27:00Z,2025-03-15T12:30:45Z,"
                    "Glass Harbor,The Paper Lanterns,Night Tapes,225000,220000"
                ),
                (
                    "play_end,2025-03-15T12:31:00Z,2025-03-15T12:35:00Z,"
                    "Static Bloom,Silver Compass,,240000,235000"
                ),
            ]
        )
        raw = b"\xef\xbb\xbf" + csv_text.encode("utf-8")
        outcome = imp_apple_music.parse_apple_music_csv_bytes(
            raw, client_version="1.2.3"
        )
        self.assertEqual(outcome.source, "apple-music")
        self.assertEqual(outcome.errors, ())
        self.assertEqual(outcome.skipped, {})
        self.assertEqual(len(outcome.listens), 2)

        first = outcome.listens[0]
        self.assertEqual(first["listened_at"], 1742041845)
        meta = first["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "The Paper Lanterns")
        self.assertEqual(meta["track_name"], "Glass Harbor")
        self.assertEqual(meta["release_name"], "Night Tapes")
        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual(info["submission_client"], "listensmith_import_apple_music")
        self.assertEqual(info["submission_client_version"], "1.2.3")
        self.assertEqual(info["music_service"], "music.apple.com")
        self.assertEqual(info["media_player"], "Apple Music")
        self.assertEqual(info["duration_ms"], 225000)
        self.assertEqual(info["duration_played_ms"], 220000)

        second_meta = outcome.listens[1]["track_metadata"]
        assert isinstance(second_meta, dict)
        self.assertNotIn("release_name", second_meta)

        summary = imp_pipeline.dry_run_summary(outcome)
        self.assertEqual(summary.accepted, 2)
        self.assertEqual(summary.refused, 0)
        self.assertEqual(summary.errors, ())

    def test_filters_non_play_events_including_blank_event_type(self) -> None:
        csv_text = "\n".join(
            [
                _FULL_HEADER,
                (
                    "PLAY_START,2025-03-15T12:27:00Z,2025-03-15T12:27:01Z,"
                    "Intro Pulse,The Paper Lanterns,Night Tapes,180000,1000"
                ),
                (
                    "LYRIC_DISPLAY,2025-03-15T12:28:00Z,2025-03-15T12:28:05Z,"
                    "Intro Pulse,The Paper Lanterns,Night Tapes,180000,5000"
                ),
                (
                    ",2025-03-15T12:29:00Z,2025-03-15T12:32:00Z,"
                    "Quiet Signal,The Paper Lanterns,Night Tapes,180000,180000"
                ),
            ]
        )
        outcome = imp_apple_music.parse_apple_music_csv_bytes(csv_text.encode("utf-8"))
        self.assertEqual(len(outcome.listens), 0)
        self.assertEqual(outcome.skipped, {"non_play_event": 3})

    def test_timestamp_fallback_and_invalid_timestamp_skip(self) -> None:
        csv_text = "\n".join(
            [
                "Event Type,Event Start Timestamp,Event End Timestamp,Song Name,Artist Name",
                "PLAY_END,2025-03-15T12:00:00Z,,Signal One,The Paper Lanterns",
                "PLAY_END,2025-03-15T12:05:00Z,not-a-timestamp,Signal Two,The Paper Lanterns",
                "PLAY_END,bad-start,bad-end,Signal Three,The Paper Lanterns",
                "PLAY_END,,,Signal Four,The Paper Lanterns",
            ]
        )
        outcome = imp_apple_music.parse_apple_music_csv_bytes(csv_text.encode("utf-8"))
        self.assertEqual(len(outcome.listens), 2)
        self.assertEqual(outcome.listens[0]["listened_at"], 1742040000)
        self.assertEqual(outcome.listens[1]["listened_at"], 1742040300)
        self.assertEqual(outcome.skipped, {"invalid_timestamp": 2})

    def test_accepts_start_timestamp_only_header_and_prefers_album_over_container(
        self,
    ) -> None:
        csv_text = "\n".join(
            [
                "Event Type,Event Start Timestamp,Song Name,Artist Name,Container Name,Album Name",
                "PLAY_END,2025-03-15T12:00:00Z,Amber Drift,Silver Compass,Playlist Name,Evening Echoes",
                "PLAY_END,2025-03-15T12:05:00Z,Copper Drift,Silver Compass,Fallback Container,",
            ]
        )
        outcome = imp_apple_music.parse_apple_music_csv_bytes(csv_text.encode("utf-8"))
        self.assertEqual(outcome.errors, ())
        self.assertEqual(len(outcome.listens), 2)
        meta0 = outcome.listens[0]["track_metadata"]
        assert isinstance(meta0, dict)
        self.assertEqual(meta0["release_name"], "Evening Echoes")
        meta1 = outcome.listens[1]["track_metadata"]
        assert isinstance(meta1, dict)
        self.assertEqual(meta1["release_name"], "Fallback Container")

    def test_skips_missing_track_or_artist(self) -> None:
        csv_text = "\n".join(
            [
                "Event Type,Event End Timestamp,Song Name,Artist Name",
                "PLAY_END,2025-03-15T12:00:00Z,,The Paper Lanterns",
                "PLAY_END,2025-03-15T12:01:00Z,Glass Harbor,",
                "PLAY_END,2025-03-15T12:02:00Z,Glass Harbor,The Paper Lanterns",
            ]
        )
        outcome = imp_apple_music.parse_apple_music_csv_bytes(csv_text.encode("utf-8"))
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(outcome.skipped, {"missing_metadata": 2})

    def test_duration_counting_rules_and_clamping(self) -> None:
        csv_text = "\n".join(
            [
                _FULL_HEADER,
                # 1. Zero play duration with media duration -> zero_duration skip
                "PLAY_END,,2025-03-15T12:00:00Z,Track A,Artist A,,200000,0",
                # 2. Zero play duration without media duration -> zero_duration skip
                "PLAY_END,,2025-03-15T12:01:00Z,Track B,Artist A,,,0",
                # 3. Missing media duration, play duration < 30s -> too_short skip
                "PLAY_END,,2025-03-15T12:02:00Z,Track C,Artist A,,,29999",
                # 4. Missing media duration, play duration >= 30s -> emit WITHOUT duration_played_ms
                "PLAY_END,,2025-03-15T12:03:00Z,Track D,Artist A,,,180000",
                # 5. Media duration present, play duration absent -> emit duration_ms only
                "PLAY_END,,2025-03-15T12:04:00Z,Track E,Artist A,,210000,",
                # 6. Both absent (or non-int / negative / out-of-range) -> emit neither
                "PLAY_END,,2025-03-15T12:05:00Z,Track F,Artist A,,not-int,-50",
                # 7. Both present -> emit both
                "PLAY_END,,2025-03-15T12:06:00Z,Track G,Artist A,,180000,95000",
                # 8. Zero media duration treated as absent -> 1s skip rejected as too_short
                "PLAY_END,,2025-03-15T12:07:00Z,Track H,Artist A,,0,1000",
            ]
        )
        outcome = imp_apple_music.parse_apple_music_csv_bytes(csv_text.encode("utf-8"))
        self.assertEqual(outcome.skipped, {"zero_duration": 2, "too_short": 2})
        self.assertEqual(len(outcome.listens), 4)

        def _info(index: int) -> dict[str, object]:
            meta = outcome.listens[index]["track_metadata"]
            assert isinstance(meta, dict)
            info = meta["additional_info"]
            assert isinstance(info, dict)
            return info

        # Track D: duration_ms absent -> duration_played_ms MUST be omitted
        self.assertNotIn("duration_ms", _info(0))
        self.assertNotIn("duration_played_ms", _info(0))

        # Track E: duration_ms present, duration_played_ms absent
        self.assertEqual(_info(1)["duration_ms"], 210000)
        self.assertNotIn("duration_played_ms", _info(1))

        # Track F: invalid / negative durations clamped to None
        self.assertNotIn("duration_ms", _info(2))
        self.assertNotIn("duration_played_ms", _info(2))

        # Track G: both present
        self.assertEqual(_info(3)["duration_ms"], 180000)
        self.assertEqual(_info(3)["duration_played_ms"], 95000)

    def test_errors_on_invalid_utf8_empty_missing_headers_and_csv_error(self) -> None:
        bad_utf8 = imp_apple_music.parse_apple_music_csv_bytes(b"\xff\xfe\xfd")
        self.assertEqual(bad_utf8.listens, ())
        self.assertEqual(len(bad_utf8.errors), 1)

        empty = imp_apple_music.parse_apple_music_csv_bytes(b"")
        self.assertEqual(empty.listens, ())
        self.assertEqual(len(empty.errors), 1)

        missing_song = imp_apple_music.parse_apple_music_csv_bytes(
            b"Event End Timestamp,Artist Name\n2025-03-15T12:00:00Z,Artist A\n"
        )
        self.assertEqual(missing_song.listens, ())
        self.assertEqual(len(missing_song.errors), 1)

        missing_ts = imp_apple_music.parse_apple_music_csv_bytes(
            b"Song Name,Artist Name\nTrack A,Artist A\n"
        )
        self.assertEqual(missing_ts.listens, ())
        self.assertEqual(len(missing_ts.errors), 1)

        oversize_field = b"x" * (csv.field_size_limit() + 1)
        bad_header_csv = imp_apple_music.parse_apple_music_csv_bytes(
            oversize_field + b",Event End Timestamp\n"
        )
        self.assertEqual(bad_header_csv.listens, ())
        self.assertEqual(len(bad_header_csv.errors), 1)
        self.assertIn("malformed CSV header", bad_header_csv.errors[0])

        bad_row_csv = imp_apple_music.parse_apple_music_csv_bytes(
            b"Song Name,Artist Name,Event End Timestamp\n"
            + oversize_field
            + b",Artist A,2025-03-15T12:00:00Z\n"
        )
        self.assertEqual(len(bad_row_csv.errors), 1)
        self.assertIn("malformed CSV row", bad_row_csv.errors[0])

    @given(st.binary())
    def test_fuzz_parse_apple_music_csv_bytes(self, raw: bytes) -> None:
        outcome = imp_apple_music.parse_apple_music_csv_bytes(raw)
        self.assertEqual(outcome.source, imp_apple_music.SOURCE_NAME)
        self.assertIsInstance(outcome.listens, tuple)
        self.assertIsInstance(outcome.errors, tuple)
        for listen in outcome.listens:
            listened_at = listen["listened_at"]
            assert isinstance(listened_at, int)
            self.assertGreaterEqual(listened_at, imp_pipeline.MIN_LISTENED_AT)
            self.assertLessEqual(listened_at, imp_pipeline.MAX_LISTENED_AT)
            meta = listen["track_metadata"]
            assert isinstance(meta, dict)
            self.assertTrue(meta["artist_name"])
            self.assertTrue(meta["track_name"])
            info = meta["additional_info"]
            assert isinstance(info, dict)
            if "duration_played_ms" in info:
                self.assertIn("duration_ms", info)


class LoadAppleMusicExportTest(unittest.TestCase):
    """Loading from single CSV, ZIP archive, and directory merges results and guards errors."""

    def _csv_bytes(self, song: str, ts: str) -> bytes:
        return (
            f"{_FULL_HEADER}\n"
            f"PLAY_END,,{ts},{song},The Paper Lanterns,Night Tapes,200000,190000\n"
        ).encode("utf-8")

    def test_load_single_csv_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "custom_name.csv"
            csv_path.write_bytes(self._csv_bytes("Solo Track", "2025-03-15T12:00:00Z"))
            outcome = imp_apple_music.load_apple_music_export(csv_path)
            self.assertEqual(len(outcome.listens), 1)
            self.assertEqual(outcome.errors, ())

    def test_load_zip_archive_merges_matching_members_and_ignores_others(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Apple_Media_Services.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(
                    "Apple Music Activity/Apple Music Play Activity.csv",
                    self._csv_bytes("Zip Track One", "2025-03-15T12:00:00Z"),
                )
                zf.writestr(
                    "Apple Music Activity/apple music play activity - 2024.CSV",
                    (
                        f"{_FULL_HEADER}\n"
                        "PLAY_START,,2025-03-15T12:01:00Z,Skip Me,Artist A,,200000,1000\n"
                        "PLAY_END,,2025-03-15T12:02:00Z,Zip Track Two,Artist A,,200000,190000\n"
                    ).encode("utf-8"),
                )
                zf.writestr(
                    "__MACOSX/._Apple Music Play Activity.csv",
                    b"\xff\xfe",
                )
                zf.writestr("Apple Music Activity/Other File.csv", b"not matching")
            outcome = imp_apple_music.load_apple_music_export(archive)
            self.assertEqual(len(outcome.listens), 2)
            self.assertEqual(outcome.skipped, {"non_play_event": 1})
            self.assertEqual(outcome.errors, ())

    def test_load_zip_archive_collects_member_parse_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "partial.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(
                    "Apple Music Play Activity - bad.csv",
                    b"Wrong Header\nvalue\n",
                )
            outcome = imp_apple_music.load_apple_music_export(archive)
            self.assertEqual(outcome.listens, ())
            self.assertEqual(len(outcome.errors), 1)
            self.assertIn("Apple Music Play Activity - bad.csv", outcome.errors[0])

    def test_load_zip_archive_raises_when_no_matching_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "empty_match.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("readme.txt", b"hello")
            with self.assertRaises(imp_pipeline.InputError):
                imp_apple_music.load_apple_music_export(archive)

    def test_load_directory_finds_nested_matching_csvs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = root / "Apple Music Activity"
            nested.mkdir()
            (nested / "Apple Music Play Activity.csv").write_bytes(
                self._csv_bytes("Dir Track One", "2025-03-15T12:00:00Z")
            )
            (nested / "Apple Music Play Activity 2.csv").write_bytes(
                self._csv_bytes("Dir Track Two", "2025-03-15T12:05:00Z")
            )
            (nested / "unrelated.csv").write_bytes(b"ignore")
            outcome = imp_apple_music.load_apple_music_export(root)
            self.assertEqual(len(outcome.listens), 2)
            self.assertEqual(outcome.errors, ())

    def test_load_directory_raises_when_no_matching_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "other.csv").write_bytes(b"hello")
            with self.assertRaises(imp_pipeline.InputError):
                imp_apple_music.load_apple_music_export(root)

    def test_load_missing_path_raises_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(imp_pipeline.InputError):
                imp_apple_music.load_apple_music_export(
                    Path(tmp) / "does_not_exist.csv"
                )

    def test_parse_duration_ms_rejects_non_ascii_digits(self) -> None:
        self.assertIsNone(imp_apple_music._parse_duration_ms("\u0663\u0660"))
        self.assertIsNone(imp_apple_music._parse_duration_ms("\u00b2"))
        self.assertIsNone(imp_apple_music._parse_duration_ms("-100"))
        self.assertIsNone(imp_apple_music._parse_duration_ms("9" * 5000))
        self.assertEqual(imp_apple_music._parse_duration_ms(" 180000 "), 180000)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
