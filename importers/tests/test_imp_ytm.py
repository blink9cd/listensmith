"""Unit and property tests for `imp_ytm`: Google Takeout YouTube Music parser."""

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
import atomic_write  # noqa: E402
import imp_pipeline  # noqa: E402
import imp_ytm  # noqa: E402


def _make_entry(
    *,
    header: object = "YouTube Music",
    title: object = "Watched Midnight Static",
    artist: object = "The Velvet Signal - Topic",
    time: object = "2025-03-15T12:30:45.123Z",
    title_url: object = "https://music.youtube.com/watch?v=example0001",
    include_subtitles: bool = True,
) -> dict[str, object]:
    """Build one synthetic Takeout watch-history dict for test fixtures."""
    entry: dict[str, object] = {
        "header": header,
        "title": title,
        "time": time,
    }
    if include_subtitles:
        entry["subtitles"] = [{"name": artist}]
    if title_url is not None:
        entry["titleUrl"] = title_url
    return entry


class ParseYtmJsonBytesTest(unittest.TestCase):
    """Core parsing, filtering, normalization, and error handling for YTM JSON."""

    def test_public_constants(self) -> None:
        self.assertEqual(imp_ytm.SOURCE_NAME, "ytm")
        self.assertEqual(imp_ytm.CLIENT_NAME, "listensmith_import_ytm")

    def test_valid_entries_normalize_title_artist_url_and_pass_contract(self) -> None:
        entries = [
            _make_entry(
                title="Watched Midnight Static",
                artist="The Velvet Signal - Topic",
                time="2025-03-15T12:30:45Z",
                title_url="https://music.youtube.com/watch?v=example0001",
            ),
            _make_entry(
                title="Copper Rain",
                artist="Glass Harbor",
                time="2025-03-15T12:35:00+00:00",
                title_url="http://music.youtube.com/watch?v=example0002",
            ),
            _make_entry(
                title="Watched Paper Bridges",
                artist="Northbound Echo - Topic",
                time="2025-03-15T12:40:00Z",
                title_url=None,
            ),
        ]
        raw = json.dumps(entries).encode("utf-8")
        outcome = imp_ytm.parse_ytm_json_bytes(raw, client_version="1.2.3")

        self.assertEqual(outcome.source, "ytm")
        self.assertEqual(outcome.errors, ())
        self.assertEqual(outcome.skipped, {})
        self.assertEqual(len(outcome.listens), 3)

        first = outcome.listens[0]
        self.assertEqual(first["listened_at"], 1742041845)
        first_meta = first["track_metadata"]
        assert isinstance(first_meta, dict)
        self.assertEqual(first_meta["track_name"], "Midnight Static")
        self.assertEqual(first_meta["artist_name"], "The Velvet Signal")
        first_info = first_meta["additional_info"]
        assert isinstance(first_info, dict)
        self.assertEqual(first_info["music_service"], "music.youtube.com")
        self.assertEqual(first_info["media_player"], "YouTube Music")
        self.assertEqual(first_info["submission_client"], "listensmith_import_ytm")
        self.assertEqual(first_info["submission_client_version"], "1.2.3")
        self.assertEqual(
            first_info["origin_url"],
            "https://music.youtube.com/watch?v=example0001",
        )
        self.assertNotIn("duration_played_ms", first_info)

        second_meta = outcome.listens[1]["track_metadata"]
        assert isinstance(second_meta, dict)
        self.assertEqual(second_meta["track_name"], "Copper Rain")
        self.assertEqual(second_meta["artist_name"], "Glass Harbor")
        second_info = second_meta["additional_info"]
        assert isinstance(second_info, dict)
        self.assertEqual(
            second_info["origin_url"],
            "http://music.youtube.com/watch?v=example0002",
        )

        third_meta = outcome.listens[2]["track_metadata"]
        assert isinstance(third_meta, dict)
        third_info = third_meta["additional_info"]
        assert isinstance(third_info, dict)
        self.assertNotIn("origin_url", third_info)

        summary = imp_pipeline.dry_run_summary(outcome)
        self.assertEqual(summary.accepted, 3)
        self.assertEqual(summary.refused, 0)
        self.assertEqual(summary.errors, ())

    def test_ignores_invalid_or_non_http_title_url(self) -> None:
        entries = [
            _make_entry(title_url="ftp://music.youtube.com/watch?v=example0003"),
            _make_entry(title_url="javascript:alert(1)"),
            _make_entry(title_url="   "),
            _make_entry(title_url=12345),
        ]
        outcome = imp_ytm.parse_ytm_json_bytes(json.dumps(entries).encode("utf-8"))
        self.assertEqual(len(outcome.listens), 4)
        for listen in outcome.listens:
            meta = listen["track_metadata"]
            assert isinstance(meta, dict)
            info = meta["additional_info"]
            assert isinstance(info, dict)
            self.assertNotIn("origin_url", info)

    def test_skips_non_ytm_entries(self) -> None:
        entries: list[dict[str, object]] = [
            _make_entry(header="YouTube"),
            _make_entry(header=123),
            {"title": "Watched No Header", "time": "2025-03-15T12:30:45Z"},
        ]
        outcome = imp_ytm.parse_ytm_json_bytes(json.dumps(entries).encode("utf-8"))
        self.assertEqual(outcome.listens, ())
        self.assertEqual(outcome.skipped, {"non_ytm": 3})
        self.assertEqual(outcome.errors, ())

    def test_skips_invalid_or_missing_timestamps(self) -> None:
        entries: list[dict[str, object]] = [
            _make_entry(time="not-a-timestamp"),
            _make_entry(time="2025-03-15T12:30:45"),
            _make_entry(time="2001-01-01T00:00:00Z"),
            _make_entry(time=1742041845),
            {
                "header": "YouTube Music",
                "title": "Watched X",
                "subtitles": [{"name": "A"}],
            },
        ]
        outcome = imp_ytm.parse_ytm_json_bytes(json.dumps(entries).encode("utf-8"))
        self.assertEqual(outcome.listens, ())
        self.assertEqual(outcome.skipped, {"invalid_timestamp": 5})

    def test_skips_missing_or_removed_title_and_missing_artist(self) -> None:
        entries: list[dict[str, object]] = [
            _make_entry(title="Watched   "),
            _make_entry(title=""),
            _make_entry(title="Watched a video that has been removed"),
            _make_entry(title="a video that has been removed"),
            _make_entry(title=None),
            _make_entry(include_subtitles=False),
            {**_make_entry(), "subtitles": []},
            {**_make_entry(), "subtitles": "not-a-list"},
            {**_make_entry(), "subtitles": ["not-a-dict"]},
            {**_make_entry(), "subtitles": [{}]},
            {**_make_entry(), "subtitles": [{"name": 42}]},
            {**_make_entry(), "subtitles": [{"name": "   "}]},
            {**_make_entry(), "subtitles": [{"name": " - Topic"}]},
        ]
        outcome = imp_ytm.parse_ytm_json_bytes(json.dumps(entries).encode("utf-8"))
        self.assertEqual(outcome.listens, ())
        self.assertEqual(outcome.skipped, {"missing_metadata": len(entries)})

    def test_malformed_bytes_and_non_list_or_non_dict_json_return_errors(self) -> None:
        bad_inputs = [
            b"\xff\xfe\xfd",
            b"{broken json",
            b'{"header": "YouTube Music"}',
            b"[123]",
        ]
        for raw in bad_inputs:
            outcome = imp_ytm.parse_ytm_json_bytes(raw)
            self.assertEqual(outcome.source, "ytm")
            self.assertEqual(outcome.listens, ())
            self.assertTrue(outcome.errors, f"expected error for {raw!r}")

    @given(st.binary())
    def test_fuzz_parse_ytm_json_bytes(self, raw: bytes) -> None:
        outcome = imp_ytm.parse_ytm_json_bytes(raw)
        self.assertEqual(outcome.source, imp_ytm.SOURCE_NAME)
        self.assertIsInstance(outcome.listens, tuple)
        self.assertIsInstance(outcome.errors, tuple)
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


class LoadYtmExportTest(unittest.TestCase):
    """Loading YTM exports from single JSON files, ZIP archives, and directories."""

    def test_load_single_json_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "watch-history.json"
            json_path.write_bytes(json.dumps([_make_entry()]).encode("utf-8"))
            outcome = imp_ytm.load_ytm_export(json_path, client_version="0.2.0")
            self.assertEqual(len(outcome.listens), 1)
            self.assertEqual(outcome.errors, ())

    def test_load_zip_archive_matches_case_insensitive_watch_history_and_merges(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "takeout.zip"
            first_payload = json.dumps(
                [_make_entry(title="Watched Song One"), _make_entry(header="YouTube")]
            ).encode("utf-8")
            second_payload = json.dumps(
                [_make_entry(title="Watched Song Two"), _make_entry(header="YouTube")]
            ).encode("utf-8")
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(
                    "Takeout/YouTube and YouTube Music/history/watch-history.json",
                    first_payload,
                )
                zf.writestr(
                    "Takeout/Other/MY-WATCH-HISTORY.JSON",
                    second_payload,
                )
                zf.writestr("__MACOSX/._watch-history.json", b"\xff\xfe")
                zf.writestr("Takeout/Other/search-history.json", b"[]")
            outcome = imp_ytm.load_ytm_export(archive)
            self.assertEqual(len(outcome.listens), 2)
            self.assertEqual(outcome.skipped, {"non_ytm": 2})
            self.assertEqual(outcome.errors, ())

    def test_load_prefixes_file_and_member_name_on_parse_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_json = root / "broken-watch-history.json"
            bad_json.write_bytes(b"{corrupt")
            single_out = imp_ytm.load_ytm_export(bad_json)
            self.assertEqual(len(single_out.errors), 1)
            self.assertTrue(
                single_out.errors[0].startswith("broken-watch-history.json:")
            )

            dir_out = imp_ytm.load_ytm_export(root)
            self.assertEqual(len(dir_out.errors), 1)
            self.assertTrue(dir_out.errors[0].startswith("broken-watch-history.json:"))

            archive = root / "bad.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Takeout/watch-history.json", b"{corrupt")
            zip_out = imp_ytm.load_ytm_export(archive)
            self.assertEqual(len(zip_out.errors), 1)
            self.assertTrue(zip_out.errors[0].startswith("Takeout/watch-history.json:"))

    def test_load_zip_without_matching_member_raises_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "empty-takeout.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Takeout/search-history.json", b"[]")
            with self.assertRaises(imp_pipeline.InputError):
                imp_ytm.load_ytm_export(archive)

    def test_load_directory_direct_and_up_to_four_levels_deep(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            direct = root / "direct"
            direct.mkdir()
            (direct / "watch-history.json").write_bytes(
                json.dumps([_make_entry(title="Watched Direct Track")]).encode("utf-8")
            )
            direct_outcome = imp_ytm.load_ytm_export(direct)
            self.assertEqual(len(direct_outcome.listens), 1)

            nested = root / "nested"
            level4 = nested / "a" / "b" / "c" / "d"
            level4.mkdir(parents=True)
            (level4 / "Watch-History.json").write_bytes(
                json.dumps([_make_entry(title="Watched Level Four")]).encode("utf-8")
            )
            level5 = level4 / "e"
            level5.mkdir()
            (level5 / "watch-history.json").write_bytes(
                json.dumps([_make_entry(title="Watched Too Deep")]).encode("utf-8")
            )
            nested_outcome = imp_ytm.load_ytm_export(nested)
            self.assertEqual(len(nested_outcome.listens), 1)
            meta = nested_outcome.listens[0]["track_metadata"]
            assert isinstance(meta, dict)
            self.assertEqual(meta["track_name"], "Level Four")

    def test_load_directory_without_watch_history_raises_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "other.json").write_bytes(b"[]")
            with self.assertRaises(imp_pipeline.InputError):
                imp_ytm.load_ytm_export(root)

    def test_load_missing_path_and_unsupported_extension_raise_input_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(imp_pipeline.InputError):
                imp_ytm.load_ytm_export(root / "does-not-exist.json")
            txt = root / "notes.txt"
            atomic_write.replace_text(txt, "hello")
            with self.assertRaises(imp_pipeline.InputError):
                imp_ytm.load_ytm_export(txt)

    def test_skips_lone_surrogate_entries_cleanly(self) -> None:
        raw = (
            b'[{"header":"YouTube Music","title":"Watched Good Song",'
            b'"subtitles":[{"name":"Good Artist - Topic"}],'
            b'"time":"2025-03-10T12:00:00Z"},'
            b'{"header":"YouTube Music","title":"Watched Bad\\uD800Song",'
            b'"subtitles":[{"name":"Good Artist - Topic"}],'
            b'"time":"2025-03-10T12:05:00Z"}]'
        )
        outcome = imp_ytm.parse_ytm_json_bytes(raw)
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(outcome.skipped, {"invalid_metadata": 1})
        self.assertEqual(outcome.errors, ())

    def test_rejects_oversized_json_integer_cleanly(self) -> None:
        raw = b'[{"x":' + b"9" * 5000 + b"}]"
        outcome = imp_ytm.parse_ytm_json_bytes(raw)
        self.assertEqual(outcome.listens, ())
        self.assertEqual(len(outcome.errors), 1)
        self.assertIn("invalid JSON", outcome.errors[0])

    def test_rejects_non_standard_json_constants(self) -> None:
        for raw in (b'[{"x": NaN}]', b'[{"x": -Infinity}]'):
            outcome = imp_ytm.parse_ytm_json_bytes(raw)
            self.assertEqual(outcome.listens, ())
            self.assertEqual(len(outcome.errors), 1)
            self.assertIn("invalid JSON", outcome.errors[0])


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
