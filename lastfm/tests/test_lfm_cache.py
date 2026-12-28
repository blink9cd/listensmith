"""Unit and property tests for `lfm_cache`: Last.fm cache and offline analytics."""

from __future__ import annotations

import contextlib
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
    "lfm_ci",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("lfm_ci")

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lfm_libs  # noqa: E402, F401 - bootstraps store, insights, and shared utilities
import contract  # noqa: E402
import lfm_cache  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402

_DUMMY_KEY = "unit-test-placeholder"


def _seed_store(db_path: Path, plays: list[tuple[str, str, int, bool]]) -> None:
    """Populate a store with `(artist, track, listened_at, counted)` rows."""
    payload = [
        {
            "listened_at": ts,
            "track_metadata": {
                "artist_name": artist,
                "track_name": track,
                "additional_info": {
                    "submission_client": "scrobbler",
                    "submission_client_version": "0.1.0",
                    "ls_play_id": f"{idx:08d}-2222-4333-8444-555555555555",
                    "duration_ms": 200_000,
                    "duration_played_ms": 180_000 if counted else 10_000,
                },
            },
        }
        for idx, (artist, track, ts, counted) in enumerate(plays, start=1)
    ]
    record: dict[str, object] = {"listen_type": "import", "payload": payload}
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        if payload:
            res = store_ingest.ingest_decoded(
                conn, body, record, now=1_750_000_000, registry=contract.load_registry()
            )
            assert res.accepted == len(payload)


def _artist_payload(
    name: str,
    *,
    listeners: object = "1000",
    playcount: object = "5000",
    tags: object = None,
    similar: object = None,
) -> bytes:
    """Build a JSON-encoded Last.fm `artist.getInfo` response body."""
    artist: dict[str, object] = {
        "name": name,
        "stats": {"listeners": listeners, "playcount": playcount},
    }
    if tags is not None:
        artist["tags"] = {"tag": tags}
    if similar is not None:
        artist["similar"] = {"artist": similar}
    return json.dumps({"artist": artist}).encode("utf-8")


def _meta(
    name: str,
    listeners: int,
    playcount: int,
    tags: tuple[str, ...] = (),
    similar: tuple[str, ...] = (),
    fetched_at: int = 100,
) -> lfm_cache.ArtistMeta:
    return lfm_cache.ArtistMeta(name, listeners, playcount, tags, similar, fetched_at)


class ParseArtistInfoTest(unittest.TestCase):
    """`parse_artist_info_bytes` handles Last.fm shapes and malformed inputs safely."""

    def test_parses_standard_list_payload(self) -> None:
        raw = _artist_payload(
            "  Glass Harbor ",
            listeners="12345",
            playcount=98765,
            tags=[
                {"name": "Post-Rock"},
                {"name": "post-rock"},
                {"name": " Ambient "},
                {"name": "   "},
                "not-a-dict",
            ],
            similar=[
                {"name": "Tidepool"},
                {"name": "tidepool"},
                {"name": "Solar Drift"},
                {"name": 42},
            ],
        )
        expected = _meta(
            "Glass Harbor",
            12345,
            98765,
            ("Post-Rock", "Ambient"),
            ("Tidepool", "Solar Drift"),
            1_700_000_000,
        )
        self.assertEqual(
            lfm_cache.parse_artist_info_bytes(raw, fetched_at=1_700_000_000), expected
        )

    def test_handles_single_dict_quirk_for_tags_and_similar(self) -> None:
        raw = _artist_payload(
            "Solo Signal",
            listeners="500",
            playcount="2500",
            tags={"name": "shoegaze"},
            similar={"name": "Velvet Echo"},
        )
        meta = lfm_cache.parse_artist_info_bytes(raw, fetched_at=42)
        assert meta is not None
        self.assertEqual(meta.tags, ("shoegaze",))
        self.assertEqual(meta.similar, ("Velvet Echo",))

    def test_handles_bad_stats_and_missing_optional_sections(self) -> None:
        raw_nested = json.dumps(
            {
                "artist": {
                    "name": "Edge Case",
                    "stats": {"listeners": True, "playcount": "-5"},
                    "tags": "unexpected",
                    "similar": {"artist": 123},
                }
            }
        ).encode("utf-8")
        for raw in (
            raw_nested,
            _artist_payload("Alpha", listeners="abc", playcount=-10),
            _artist_payload("Beta", listeners=None, playcount=1.5),
            b'{"artist": {"name": "Bare"}}',
        ):
            meta = lfm_cache.parse_artist_info_bytes(raw)
            assert meta is not None
            self.assertEqual(
                (meta.listeners, meta.playcount, meta.tags, meta.similar),
                (0, 0, (), ()),
            )

    def test_returns_none_on_invalid_or_missing_artist(self) -> None:
        for raw in (
            b"\xff\xfe",
            b"{not json",
            b"[]",
            b'{"error": 6}',
            b'{"artist": "not-a-dict"}',
            b'{"artist": {"name": "   "}}',
            b'{"artist": {"name": 123}}',
        ):
            self.assertIsNone(lfm_cache.parse_artist_info_bytes(raw))

        bom_meta = lfm_cache.parse_artist_info_bytes(
            b"\xef\xbb\xbf" + _artist_payload("BOM Band", listeners="42")
        )
        assert bom_meta is not None
        self.assertEqual(bom_meta.artist_name, "BOM Band")

        with mock.patch.object(json, "loads", side_effect=RecursionError("deep")):
            self.assertIsNone(lfm_cache.parse_artist_info_bytes(b"{}"))

    @given(raw=st.binary(max_size=512))
    def test_fuzz_parse_artist_info_bytes(self, raw: bytes) -> None:
        result = lfm_cache.parse_artist_info_bytes(raw, fetched_at=100)
        if result is not None:
            self.assertTrue(result.artist_name.strip())
            self.assertGreaterEqual(result.listeners, 0)
            self.assertGreaterEqual(result.playcount, 0)
            self.assertTrue(all(isinstance(t, str) and t for t in result.tags))
            self.assertTrue(all(isinstance(s, str) and s for s in result.similar))


class EnrichStoreArtistsTest(unittest.TestCase):
    """`enrich_store_artists` ranks plays, honors TTL, retries, and redacts keys."""

    def test_validates_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path, cache_path = Path(tmp) / "l.sqlite3", Path(tmp) / "c.sqlite3"
            for kwargs in (
                {"api_key": "   "},
                {"api_key": _DUMMY_KEY, "max_artists": 0},
                {"api_key": _DUMMY_KEY, "ttl_days": 0},
                {"api_key": _DUMMY_KEY, "timeout_s": 0.0},
                {"api_key": _DUMMY_KEY, "timeout_s": float("nan")},
                {"api_key": _DUMMY_KEY, "timeout_s": float("inf")},
                {"api_key": _DUMMY_KEY, "sleep_s": -1.0},
                {"api_key": _DUMMY_KEY, "sleep_s": float("inf")},
            ):
                with self.assertRaises(ValueError):
                    lfm_cache.enrich_store_artists(db_path, cache_path, **kwargs)  # type: ignore[arg-type]

    def test_ranks_artists_skips_fresh_cache_and_refetches_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            cache_path = Path(tmp) / "cache.sqlite3"
            _seed_store(
                db_path,
                [
                    ("Top Band", "T1", 1_700_000_001, True),
                    ("Top Band", "T2", 1_700_000_002, True),
                    ("Top Band", "T3", 1_700_000_003, True),
                    ("Stale Band", "T1", 1_700_000_004, True),
                    ("Stale Band", "T2", 1_700_000_005, True),
                    ("Third Band", "T1", 1_700_000_006, True),
                    ("Skipped Only", "T1", 1_700_000_007, False),
                ],
            )
            now_ts = 1_750_000_000
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                lfm_cache.upsert_artist(
                    conn, _meta("Top Band", 5000, 20000, ("indie",), (), now_ts - 100)
                )
                lfm_cache.upsert_artist(
                    conn,
                    _meta("Stale Band", 100, 200, ("old",), (), now_ts - (31 * 86400)),
                )

            fetched_urls: list[str] = []
            sleeps: list[float] = []

            def fake_fetch(url: str, timeout: float) -> bytes:
                self.assertEqual(timeout, 5.0)
                fetched_urls.append(url)
                return _artist_payload(
                    "Stale Band",
                    listeners="2000",
                    playcount="9000",
                    tags=[{"name": "dream pop"}],
                )

            result = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                max_artists=2,
                ttl_days=30,
                now=now_ts,
                timeout_s=5.0,
                sleep_s=0.1,
                fetcher=fake_fetch,
                sleeper=sleeps.append,
            )
            self.assertEqual(
                result.to_dict(),
                {"checked": 2, "fetched": 1, "cached": 1, "failed": 0, "errors": []},
            )
            self.assertEqual(len(fetched_urls), 1)
            self.assertIn("Stale+Band", fetched_urls[0])
            self.assertEqual(sleeps, [0.1])
            loaded = lfm_cache.load_all_cached(cache_path)
            self.assertEqual(loaded["stale band"].listeners, 2000)

    def test_retries_backoff_redacts_key_and_continues_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            cache_path = Path(tmp) / "cache.sqlite3"
            _seed_store(
                db_path,
                [
                    ("Flaky Band", "T1", 1_700_000_001, True),
                    ("Flaky Band", "T2", 1_700_000_002, True),
                    ("Broken Band", "T1", 1_700_000_003, True),
                    ("Bad JSON Band", "T1", 1_700_000_004, True),
                    ("Corrupt Band", "T1", 1_700_000_005, True),
                    ("Huge Band", "T1", 1_700_000_006, True),
                ],
            )
            secret_token = "secret+key/val"
            attempts = {"flaky": 0, "broken": 0}
            sleeps: list[float] = []

            def fake_fetch(url: str, _timeout: float) -> bytes:
                if "Flaky+Band" in url:
                    attempts["flaky"] += 1
                    if attempts["flaky"] == 1:
                        raise http.client.IncompleteRead(b"part")
                    return _artist_payload(
                        "Flaky Band", listeners="500", playcount="2000"
                    )
                if "Broken+Band" in url:
                    attempts["broken"] += 1
                    raise urllib.error.URLError(
                        f"failed for api_key={secret_token} at {url}"
                    )
                if "Corrupt+Band" in url:
                    return b"{not json"
                if "Huge+Band" in url:
                    return b"x" * (lfm_cache.MAX_RESPONSE_BYTES + 1)
                return b'{"error": 6, "message": "Artist not found"}'

            result = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=secret_token,
                max_artists=10,
                sleep_s=0.2,
                fetcher=fake_fetch,
                sleeper=sleeps.append,
            )
            self.assertEqual((result.checked, result.fetched, result.failed), (5, 1, 4))
            self.assertEqual(
                attempts, {"flaky": 2, "broken": lfm_cache.DEFAULT_MAX_RETRIES}
            )
            self.assertEqual(sleeps, [0.2, 0.2, 0.2, 0.4])
            for err in result.errors:
                self.assertNotIn(secret_token, err)
                self.assertNotIn("secret%2Bkey%2Fval", err)
            joined = "\n".join(result.errors)
            self.assertIn("Last.fm API error 6: Artist not found", joined)
            self.assertIn("invalid or empty Last.fm response", joined)
            self.assertIn("exceeds", joined)
            self.assertIn("[REDACTED]", joined)

    def test_zero_sleep_skips_sleeper_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path, cache_path = Path(tmp) / "l.sqlite3", Path(tmp) / "c.sqlite3"
            _seed_store(db_path, [("Quiet Band", "T1", 1_700_000_001, True)])
            sleeps: list[float] = []
            result = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                sleep_s=0.0,
                fetcher=lambda _u, _t: _artist_payload("Quiet Band", listeners="300"),
                sleeper=sleeps.append,
            )
            self.assertEqual((result.fetched, sleeps), (1, []))


class ComputeEnrichmentStatsTest(unittest.TestCase):
    """`compute_enrichment_stats` computes offline obscurity, genres, and cult rankings."""

    def test_validates_top(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            lfm_cache.compute_enrichment_stats(
                Path(tmp) / "l.sqlite3", Path(tmp) / "c.sqlite3", top=0
            )

    def test_offline_missing_cache_and_empty_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path, cache_path = Path(tmp) / "l.sqlite3", Path(tmp) / "m.sqlite3"
            _seed_store(db_path, [])
            empty = lfm_cache.compute_enrichment_stats(db_path, cache_path)
            self.assertEqual(
                (empty.total_artists, empty.covered_artists, empty.obscurity_label),
                (0, 0, "No Cached Data"),
            )
            _seed_store(db_path, [("Solo Artist", "T1", 1_700_000_001, True)])
            uncached = lfm_cache.compute_enrichment_stats(db_path, cache_path)
            self.assertEqual(
                (
                    uncached.total_artists,
                    uncached.covered_artists,
                    uncached.obscurity_label,
                ),
                (1, 0, "No Cached Data"),
            )

    def test_obscurity_genres_underground_and_cult_rankings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            cache_path = Path(tmp) / "cache.sqlite3"
            _seed_store(
                db_path,
                [
                    ("Tiny Cult", "T1", 1_700_000_001, True),
                    ("Tiny Cult", "T2", 1_700_000_002, True),
                    ("Micro Zero", "T1", 1_700_000_003, True),
                    ("Under Threshold", "T1", 1_700_000_004, True),
                    ("Mega Star", "T1", 1_700_000_005, True),
                    ("Mega Star", "T2", 1_700_000_006, True),
                    ("Uncached Band", "T1", 1_700_000_007, True),
                ],
            )
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                for m in (
                    _meta(
                        "Tiny Cult",
                        100,
                        5000,
                        ("Post-Rock", "post-rock", "Ambient", " "),
                    ),
                    _meta("Micro Zero", 0, 0),
                    _meta("Under Threshold", 50, 10000, ("ambient",)),
                    _meta("Mega Star", 10_000_000, 20_000_000, ("Pop",)),
                ):
                    lfm_cache.upsert_artist(conn, m)

            stats = lfm_cache.compute_enrichment_stats(db_path, cache_path, top=2)
            self.assertEqual((stats.covered_artists, stats.total_artists), (4, 5))
            self.assertAlmostEqual(stats.coverage_ratio, 0.8)
            self.assertAlmostEqual(stats.obscurity_score, 400.0 / 6.0)
            self.assertEqual(stats.obscurity_label, "Indie / Niche")
            self.assertEqual(
                stats.top_genres,
                (
                    lfm_cache.GenreStat("ambient", 3, 3.0 / 7.0),
                    lfm_cache.GenreStat("pop", 2, 2.0 / 7.0),
                ),
            )
            self.assertEqual(
                [a.artist for a in stats.most_underground],
                ["Under Threshold", "Tiny Cult"],
            )
            self.assertEqual(
                [a.artist for a in stats.cult_favorites], ["Tiny Cult", "Mega Star"]
            )
            self.assertAlmostEqual(stats.cult_favorites[0].plays_per_listener, 50.0)
            serialized = stats.to_dict()
            self.assertEqual(json.loads(json.dumps(serialized)), serialized)

    def test_all_obscurity_label_bands(self) -> None:
        bands = [
            (100, "Underground"),
            (10_000, "Indie / Niche"),
            (300_000, "Balanced"),
            (10_000_000, "Mainstream"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            db_path, cache_path = Path(tmp) / "l.sqlite3", Path(tmp) / "c.sqlite3"
            _seed_store(db_path, [("Band", "T1", 1_700_000_001, True)])
            for listeners, expected_label in bands:
                with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                    lfm_cache.upsert_artist(
                        conn, _meta("Band", listeners, listeners * 2)
                    )
                self.assertEqual(
                    lfm_cache.compute_enrichment_stats(
                        db_path, cache_path
                    ).obscurity_label,
                    expected_label,
                )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
