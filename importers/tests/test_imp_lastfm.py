"""Unit and property tests for `imp_lastfm`: Last.fm archive and live history importer."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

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

import imp_lastfm  # noqa: E402
import imp_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import atomic_write  # noqa: E402
import imp_pipeline  # noqa: E402

_REC_UUID = "A1B2C3D4-E5F6-4789-ABCD-0123456789EF"
_REL_UUID = "11111111-2222-4333-8444-555555555555"
_ART_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_DUMMY_CRED = "unit-test-placeholder"


def _make_track(
    *,
    artist: object = None,
    name: object = "Midnight Static",
    album: object = None,
    uts: object = "1742041845",
    mbid: object = "",
    url: object = "https://www.last.fm/music/The+Velvet+Signal/_/Midnight+Static",
    now_playing: bool = False,
) -> dict[str, object]:
    """Build a synthetic Last.fm track entry."""
    entry: dict[str, object] = {
        "artist": {"#text": "The Velvet Signal", "mbid": ""}
        if artist is None
        else artist,
        "name": name,
        "album": {"#text": "Night Tapes", "mbid": ""} if album is None else album,
        "mbid": mbid,
        "url": url,
    }
    if now_playing:
        entry["@attr"] = {"nowplaying": "true"}
    elif uts is not None:
        entry["date"] = {"uts": uts, "#text": "15 Mar 2025, 12:30"}
    return entry


def _encode_page(
    tracks: object,
    *,
    page: int | str = 1,
    total_pages: int | str = 1,
    include_attr: bool = True,
) -> bytes:
    """Encode a synthetic `user.getRecentTracks` JSON payload."""
    recent: dict[str, object] = {"track": tracks}
    if include_attr:
        recent["@attr"] = {"page": str(page), "totalPages": str(total_pages)}
    return json.dumps({"recenttracks": recent}).encode("utf-8")


class ParseLastfmPageTest(unittest.TestCase):
    """Offline and page-level Last.fm JSON parsing handles quirks and malformed inputs."""

    def test_parses_standard_page_with_mbids_and_validates_against_contract(
        self,
    ) -> None:
        track = _make_track(
            artist={"#text": "The Velvet Signal", "mbid": _ART_UUID},
            album={"#text": "Night Tapes", "mbid": _REL_UUID},
            mbid=_REC_UUID,
            uts="1742041845",
        )
        raw = _encode_page([track], page=2, total_pages=5)
        outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(
            raw, client_version="1.2.3"
        )
        self.assertEqual((page, total_pages), (2, 5))
        self.assertEqual(outcome.source, imp_lastfm.SOURCE_NAME)
        self.assertEqual(outcome.errors, ())
        self.assertEqual(len(outcome.listens), 1)

        listen = outcome.listens[0]
        self.assertEqual(listen["listened_at"], 1742041845)
        meta = listen["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "The Velvet Signal")
        self.assertEqual(meta["track_name"], "Midnight Static")
        self.assertEqual(meta["release_name"], "Night Tapes")
        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual(info["submission_client"], imp_lastfm.CLIENT_NAME)
        self.assertEqual(info["submission_client_version"], "1.2.3")
        self.assertEqual(info["music_service"], "last.fm")
        self.assertEqual(info["recording_mbid"], _REC_UUID.lower())
        self.assertEqual(info["release_mbid"], _REL_UUID.lower())
        self.assertEqual(info["artist_mbids"], [_ART_UUID.lower()])
        self.assertEqual(
            info["origin_url"],
            "https://www.last.fm/music/The+Velvet+Signal/_/Midnight+Static",
        )

        summary = imp_pipeline.dry_run_summary(outcome)
        self.assertEqual((summary.accepted, summary.refused), (1, 0))

    def test_handles_single_dict_track_quirk_and_plain_string_fields(self) -> None:
        single = _make_track(
            artist="Plain Artist",
            album="Plain Album",
            uts=1742041850,
            mbid="not-a-uuid",
            url="ftp://ignored.example/track",
        )
        raw = _encode_page(single, include_attr=False)
        outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual((page, total_pages), (1, 1))
        self.assertEqual(len(outcome.listens), 1)
        meta = outcome.listens[0]["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "Plain Artist")
        self.assertEqual(meta["release_name"], "Plain Album")
        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertNotIn("recording_mbid", info)
        self.assertNotIn("release_mbid", info)
        self.assertNotIn("artist_mbids", info)
        self.assertNotIn("origin_url", info)

    def test_parses_raw_list_of_tracks_for_offline_exports(self) -> None:
        tracks = [
            _make_track(uts="1742041845", url="http://example.org/track"),
            _make_track(uts="1742041899", album={"#text": "   "}, url=None),
        ]
        raw = json.dumps(tracks).encode("utf-8")
        outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual((page, total_pages), (1, 1))
        self.assertEqual(len(outcome.listens), 2)
        first_meta = outcome.listens[0]["track_metadata"]
        assert isinstance(first_meta, dict)
        first_info = first_meta["additional_info"]
        assert isinstance(first_info, dict)
        self.assertEqual(first_info["origin_url"], "http://example.org/track")
        second_meta = outcome.listens[1]["track_metadata"]
        assert isinstance(second_meta, dict)
        self.assertNotIn("release_name", second_meta)

    def test_skips_now_playing_missing_metadata_and_invalid_timestamps(self) -> None:
        tracks: list[object] = [
            "not-a-dict",
            _make_track(now_playing=True),
            _make_track(artist={"#text": "   "}),
            _make_track(name=""),
            _make_track(artist=123),
            _make_track(uts=None),
            _make_track(uts="not-an-int"),
            _make_track(uts=True),
            _make_track(uts=[]),
            _make_track(uts="999"),
            {"artist": {"#text": "A"}, "name": "B", "date": "bad-date"},
            _make_track(uts="1742041845"),
        ]
        raw = _encode_page(tracks)
        outcome, _, _ = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(outcome.skipped.get("now_playing"), 1)
        self.assertEqual(outcome.skipped.get("missing_metadata"), 4)
        self.assertEqual(outcome.skipped.get("invalid_timestamp"), 6)

    def test_handles_malformed_bytes_json_and_unexpected_shapes(self) -> None:
        cases = [
            b"\xff\xfe\xfd",
            b"{broken json",
            b"123",
            b'{"error": 6, "message": "User not found"}',
            b'{"other": {}}',
            b'{"recenttracks": "not-a-dict"}',
            b'{"recenttracks": {"track": 42}}',
        ]
        for raw in cases:
            outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(raw)
            self.assertEqual((page, total_pages), (1, 1))
            self.assertEqual(outcome.listens, ())
            self.assertTrue(outcome.errors, f"expected error for {raw!r}")

        with mock.patch.object(json, "loads", side_effect=RecursionError("deep")):
            rec_outcome, rec_page, rec_total = imp_lastfm.parse_lastfm_page_bytes(b"[]")
        self.assertEqual((rec_page, rec_total), (1, 1))
        self.assertTrue(rec_outcome.errors)

        bom_raw = b"\xef\xbb\xbf" + _encode_page([_make_track(uts="1742041845")])
        bom_outcome, _, _ = imp_lastfm.parse_lastfm_page_bytes(bom_raw)
        self.assertEqual(len(bom_outcome.listens), 1)
        self.assertEqual(bom_outcome.errors, ())

    def test_handles_absent_tracks_and_bad_attr_values(self) -> None:
        raw = json.dumps(
            {
                "recenttracks": {
                    "@attr": {"page": "bad", "totalPages": True},
                }
            }
        ).encode("utf-8")
        outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual((page, total_pages), (1, 1))
        self.assertEqual(outcome.listens, ())
        self.assertEqual(outcome.errors, ())

        raw_zero = json.dumps(
            {
                "recenttracks": {
                    "@attr": {"page": 0, "totalPages": None},
                    "track": [],
                }
            }
        ).encode("utf-8")
        _, page2, total2 = imp_lastfm.parse_lastfm_page_bytes(raw_zero)
        self.assertEqual((page2, total2), (1, 1))

    def test_load_lastfm_file_reads_disk_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scrobbles.json"
            path.write_bytes(_encode_page([_make_track(uts="1742041845")]))
            outcome = imp_lastfm.load_lastfm_file(path, client_version="0.2.0")
            self.assertEqual(len(outcome.listens), 1)
            self.assertEqual(outcome.errors, ())

    @given(st.binary())
    def test_fuzz_parse_lastfm_page_bytes(self, raw: bytes) -> None:
        outcome, page, total_pages = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual(outcome.source, imp_lastfm.SOURCE_NAME)
        self.assertGreaterEqual(page, 1)
        self.assertGreaterEqual(total_pages, 1)
        for listen in outcome.listens:
            ts = listen["listened_at"]
            assert isinstance(ts, int)
            self.assertGreaterEqual(ts, imp_pipeline.MIN_LISTENED_AT)
            self.assertLessEqual(ts, imp_pipeline.MAX_LISTENED_AT)


class FetchLastfmHistoryTest(unittest.TestCase):
    """Live Last.fm pagination, retry/backoff, error redaction, and checkpointing."""

    def test_paginates_across_pages_with_optional_date_filters(self) -> None:
        seen_urls: list[str] = []
        sleeps: list[float] = []
        pages = {
            1: _encode_page(
                [_make_track(now_playing=True), _make_track(uts="1742041900")],
                page=1,
                total_pages=2,
            ),
            2: _encode_page([_make_track(uts="1742041800")], page=2, total_pages=2),
        }

        def fake_fetch(url: str, timeout: float) -> bytes:
            seen_urls.append(url)
            self.assertEqual(timeout, 9.0)
            page_num = 1 if "page=1" in url else 2
            return pages[page_num]

        outcome = imp_lastfm.fetch_lastfm_history(
            username="demo_listener",
            api_key=_DUMMY_CRED,
            date_from=1742000000,
            date_to=1742100000,
            timeout_s=9.0,
            sleep_s=0.1,
            fetcher=fake_fetch,
            sleeper=sleeps.append,
        )
        self.assertEqual(len(outcome.listens), 2)
        self.assertEqual(outcome.skipped.get("now_playing"), 1)
        self.assertEqual(len(seen_urls), 2)
        self.assertIn("from=1742000000", seen_urls[0])
        self.assertIn("to=1742100000", seen_urls[0])
        self.assertEqual(sleeps, [0.1])

    def test_retries_transient_errors_with_escalating_backoff(self) -> None:
        attempts = 0
        sleeps: list[float] = []

        def flaky_fetch(_url: str, _timeout: float) -> bytes:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise urllib.error.URLError("temporary failure")
            if attempts == 2:
                raise http.client.IncompleteRead(b"part")
            return _encode_page([_make_track(uts="1742041845")], page=1, total_pages=1)

        outcome = imp_lastfm.fetch_lastfm_history(
            username="demo_listener",
            api_key=_DUMMY_CRED,
            sleep_s=0.5,
            fetcher=flaky_fetch,
            sleeper=sleeps.append,
        )
        self.assertEqual(attempts, 3)
        self.assertEqual(sleeps, [0.5, 1.0])
        self.assertEqual(len(outcome.listens), 1)

    def test_exhausted_retries_raises_input_error_without_leaking_api_key(self) -> None:
        sleeps: list[float] = []
        sentinel = "super-sensitive-placeholder-token"

        def failing_fetch(url: str, _timeout: float) -> bytes:
            raise urllib.error.URLError(f"boom on {url}")

        with self.assertRaises(imp_pipeline.InputError) as ctx:
            imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key=sentinel,
                sleep_s=0.25,
                fetcher=failing_fetch,
                sleeper=sleeps.append,
            )
        self.assertNotIn(sentinel, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertEqual(sleeps, [0.25, 0.5])

    def test_oversize_response_raises_input_error(self) -> None:
        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key=_DUMMY_CRED,
                fetcher=lambda _u, _t: b"x" * (imp_lastfm.MAX_RESPONSE_BYTES + 1),
                sleeper=lambda _: None,
            )

    def test_api_error_json_raises_input_error_without_leaking_api_key(self) -> None:
        sentinel = "super-sensitive-placeholder-token"

        def error_fetch(_url: str, _timeout: float) -> bytes:
            return json.dumps(
                {"error": 10, "message": f"Invalid key {sentinel}"}
            ).encode("utf-8")

        with self.assertRaises(imp_pipeline.InputError) as ctx:
            imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key=sentinel,
                fetcher=error_fetch,
                sleeper=lambda _: None,
            )
        self.assertNotIn(sentinel, str(ctx.exception))
        self.assertIn("10", str(ctx.exception))

    def test_resumes_from_state_file_pins_date_to_and_runs_on_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "nested" / "lastfm_state.json"
            seen_pages: list[int] = []
            callback_counts: list[int] = []

            def fail_on_page_2(url: str, _timeout: float) -> bytes:
                if "page=1" in url:
                    seen_pages.append(1)
                    return _encode_page(
                        [_make_track(uts="1742041900")], page=1, total_pages=2
                    )
                seen_pages.append(2)
                raise TimeoutError("timed out")

            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo_listener",
                    api_key=_DUMMY_CRED,
                    state_file=state,
                    sleep_s=0.0,
                    fetcher=fail_on_page_2,
                    sleeper=lambda _: None,
                    on_page=lambda out: callback_counts.append(len(out.listens)),
                )
            self.assertEqual(callback_counts, [1])
            self.assertTrue(state.is_file())
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(saved["username"], "demo_listener")
            self.assertEqual(saved["next_page"], 2)
            pinned_to = saved["date_to"]
            self.assertIsInstance(pinned_to, int)

            resumed_urls: list[str] = []

            def succeed_page_2(url: str, _timeout: float) -> bytes:
                self.assertIn("page=2", url)
                self.assertIn(f"to={pinned_to}", url)
                resumed_urls.append(url)
                return _encode_page(
                    [_make_track(uts="1742041800")], page=2, total_pages=2
                )

            outcome = imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key=_DUMMY_CRED,
                state_file=state,
                sleep_s=0.0,
                fetcher=succeed_page_2,
                sleeper=lambda _: None,
                on_page=lambda out: callback_counts.append(len(out.listens)),
            )
            self.assertEqual(len(resumed_urls), 1)
            self.assertEqual(callback_counts, [1, 1])
            self.assertEqual(len(outcome.listens), 1)
            self.assertFalse(state.exists())

    def test_state_file_different_user_and_corrupt_state_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            atomic_write.replace_text(
                state,
                json.dumps({"username": "other_user", "next_page": 9}),
            )
            seen: list[str] = []

            def fetch_page(url: str, _timeout: float) -> bytes:
                seen.append(url)
                return _encode_page(
                    [_make_track(uts="1742041800")], page=1, total_pages=1
                )

            imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key=_DUMMY_CRED,
                state_file=state,
                fetcher=fetch_page,
                sleeper=lambda _: None,
            )
            self.assertIn("page=1", seen[0])

            atomic_write.replace_text(state, "{corrupt")
            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo_listener",
                    api_key=_DUMMY_CRED,
                    state_file=state,
                    fetcher=fetch_page,
                    sleeper=lambda _: None,
                )

    def test_rejects_blank_username_or_api_key(self) -> None:
        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="  ",
                api_key=_DUMMY_CRED,
                fetcher=lambda _u, _t: b"{}",
                sleeper=lambda _: None,
            )
        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo_listener",
                api_key="",
                fetcher=lambda _u, _t: b"{}",
                sleeper=lambda _: None,
            )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
