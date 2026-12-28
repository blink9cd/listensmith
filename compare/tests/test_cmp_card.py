"""Unit and property tests for `cmp_card`: taste cards, fetchers, and matching."""

from __future__ import annotations

import contextlib
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

settings.register_profile(
    "cmp_ci",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("cmp_ci")

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import cmp_libs  # noqa: E402, F401 - bootstraps store, insights, and utilities
import atomic_write  # noqa: E402
import cmp_card  # noqa: E402
import cmp_types  # noqa: E402
import contract  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402


_DUMMY_KEY = "placeholder-key"
_REDACT_SAMPLE = "placeholder+key/sample"


def _enc(obj: object) -> bytes:
    """Serialize `obj` to UTF-8 JSON bytes."""
    return json.dumps(obj).encode("utf-8")


def _const_fetcher(body: bytes) -> cmp_card.Fetcher:
    """Return a fake fetcher that always returns `body`."""

    def _fetch(_url: str, _timeout: float) -> bytes:
        return body

    return _fetch


def _make_store(db_path: Path, items: list[dict[str, object]]) -> None:
    """Populate a ListenSmith SQLite store with the given raw listen payloads."""
    record: dict[str, object] = {"listen_type": "import", "payload": items}
    body = _enc(record)
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        store_ingest.ingest_decoded(
            conn, body, record, now=1742090000, registry=contract.load_registry()
        )


def _listen(
    idx: int,
    artist: str,
    track: str,
    *,
    album: str | None = None,
    heard_ms: int = 180000,
) -> dict[str, object]:
    """Build one contract-valid listen payload."""
    meta: dict[str, object] = {
        "artist_name": artist,
        "track_name": track,
        "additional_info": {
            "submission_client": "scrobbler",
            "submission_client_version": "0.1.0",
            "ls_play_id": f"11111111-2222-4333-8444-5555555555{idx:02d}",
            "duration_ms": 200000,
            "duration_played_ms": heard_ms,
        },
    }
    if album is not None:
        meta["release_name"] = album
    return {"listened_at": 1742041800 + idx * 200, "track_metadata": meta}


def _card(
    label: str,
    artists: list[tuple[str, int]],
    *,
    albums: list[tuple[str, str, int]] | None = None,
    tracks: list[tuple[str, str, int]] | None = None,
    total_plays: int | None = None,
) -> cmp_types.TasteCard:
    """Build a compact TasteCard fixture."""
    artist_items = tuple(cmp_types.CardArtist(a, p) for a, p in artists)
    album_items = tuple(cmp_types.CardAlbum(a, al, p) for a, al, p in (albums or []))
    track_items = tuple(cmp_types.CardTrack(a, tr, p) for a, tr, p in (tracks or []))
    total = sum(p for _, p in artists) if total_plays is None else total_plays
    return cmp_types.TasteCard(
        label=label,
        total_plays=total,
        artists=artist_items,
        albums=album_items,
        tracks=track_items,
    )


class BuildCardFromStoreTest(unittest.TestCase):
    """`build_taste_card_from_store` aggregates counted plays without PII."""

    def test_aggregates_canonical_casing_excludes_skips_and_privacy_fields(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _make_store(
                db_path,
                [
                    _listen(1, "Glass Harbor", "Harbor Lights", album="Tidepool"),
                    _listen(2, "glass harbor", "harbor lights", album="tidepool"),
                    _listen(3, "Glass Harbor", "Harbor Lights", album="Tidepool"),
                    _listen(4, "Amber Drift", "Low Tide", album=None),
                    _listen(5, "Cedar Echo", "North Wind", album="Frost"),
                    _listen(
                        6, "Skipped Band", "Quick Bail", album="Skip", heard_ms=10000
                    ),
                ],
            )
            card = cmp_card.build_taste_card_from_store(
                db_path, label="  My Mix  ", top=2
            )

        self.assertEqual(card.label, "My Mix")
        self.assertEqual(card.total_plays, 5)
        self.assertEqual(
            card.artists,
            (
                cmp_types.CardArtist("Glass Harbor", 3),
                cmp_types.CardArtist("Amber Drift", 1),
            ),
        )
        self.assertEqual(
            card.albums,
            (
                cmp_types.CardAlbum("Glass Harbor", "Tidepool", 3),
                cmp_types.CardAlbum("Cedar Echo", "Frost", 1),
            ),
        )
        self.assertEqual(
            card.tracks,
            (
                cmp_types.CardTrack("Glass Harbor", "Harbor Lights", 3),
                cmp_types.CardTrack("Amber Drift", "Low Tide", 1),
            ),
        )
        serialized = json.dumps(card.to_dict())
        self.assertNotIn("1742041800", serialized)
        self.assertNotIn("scrobbler", serialized)
        self.assertNotIn("listens.sqlite3", serialized)
        self.assertNotIn("Skipped Band", serialized)

    def test_rejects_invalid_top_and_empty_label(self) -> None:
        with self.assertRaises(ValueError):
            cmp_card.build_taste_card_from_store(Path("unused.sqlite3"), top=0)
        with self.assertRaises(ValueError):
            cmp_card.build_taste_card_from_store(Path("unused.sqlite3"), label="   ")


class ParseAndLoadCardTest(unittest.TestCase):
    """`parse_taste_card_bytes` and `load_taste_card_file` validate strictly."""

    def test_round_trip_file_load_and_parse(self) -> None:
        original = _card(
            "Listener A",
            [("Glass Harbor", 12)],
            albums=[("Glass Harbor", "Tidepool", 9)],
            tracks=[("Glass Harbor", "Harbor Lights", 6)],
        )
        raw = json.dumps(original.to_dict()).encode("utf-8")
        self.assertEqual(cmp_card.parse_taste_card_bytes(raw), original)

        with tempfile.TemporaryDirectory() as tmp:
            card_path = Path(tmp) / "card.json"
            atomic_write.replace_bytes(card_path, raw)
            self.assertEqual(cmp_card.load_taste_card_file(card_path), original)

    def test_load_missing_file_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                cmp_card.load_taste_card_file(Path(tmp) / "missing.json")

    def test_parse_rejects_malformed_payloads(self) -> None:
        base = _card("A", [("Band", 1)]).to_dict()
        bad_cases: list[bytes] = [
            b"\xff\xfe",
            b"{not json",
            b"[]",
            _enc({**base, "format": "wrong.v0"}),
            _enc({**base, "label": "  "}),
            _enc({**base, "label": 42}),
            _enc({**base, "total_plays": -1}),
            _enc({**base, "total_plays": True}),
            _enc({**base, "artists": "nope"}),
            _enc({**base, "artists": ["bad"]}),
            _enc({**base, "artists": [{"artist": "", "plays": 1}]}),
            _enc({**base, "artists": [{"artist": "A", "plays": False}]}),
            _enc({**base, "albums": [{"artist": "A", "album": "", "plays": 1}]}),
            _enc({**base, "albums": ["not-dict"]}),
            _enc({**base, "albums": "not-list"}),
            _enc({**base, "tracks": [{"artist": "A", "track": "T", "plays": -2}]}),
            _enc({**base, "tracks": ["not-dict"]}),
            _enc({**base, "tracks": "not-list"}),
        ]
        for payload in bad_cases:
            with self.assertRaises(ValueError):
                cmp_card.parse_taste_card_bytes(payload)

    @given(raw=st.binary())
    def test_fuzz_parse_taste_card_bytes(self, raw: bytes) -> None:
        """Any raw bytes either parse to a TasteCard or raise ValueError cleanly."""
        try:
            card = cmp_card.parse_taste_card_bytes(raw)
        except ValueError:
            return
        self.assertIsInstance(card, cmp_types.TasteCard)


class FetchLastfmCardTest(unittest.TestCase):
    """`fetch_lastfm_taste_card` handles list/single-dict quirks and redacts secrets."""

    def test_parses_list_and_single_dict_artist_responses(self) -> None:
        seen: list[tuple[str, float]] = []

        def fake_list(url: str, timeout: float) -> bytes:
            seen.append((url, timeout))
            payload = {
                "topartists": {
                    "artist": [
                        {"name": "Cedar Echo", "playcount": "5"},
                        {"name": "Glass Harbor", "playcount": "12"},
                        {"name": "Amber Drift", "playcount": 5},
                    ]
                }
            }
            return json.dumps(payload).encode("utf-8")

        card = cmp_card.fetch_lastfm_taste_card(
            "demo_user",
            api_key=_DUMMY_KEY,
            top=2,
            timeout_s=7.5,
            fetcher=fake_list,
        )
        self.assertEqual(len(seen), 1)
        self.assertIn("user.gettopartists", seen[0][0])
        self.assertEqual(seen[0][1], 7.5)
        self.assertEqual(card.total_plays, 17)
        self.assertEqual(
            card.artists,
            (
                cmp_types.CardArtist("Glass Harbor", 12),
                cmp_types.CardArtist("Amber Drift", 5),
            ),
        )

        def fake_single(_url: str, _timeout: float) -> bytes:
            return json.dumps(
                {"topartists": {"artist": {"name": "Solo Act", "playcount": "3"}}}
            ).encode("utf-8")

        solo = cmp_card.fetch_lastfm_taste_card(
            "solo_user", api_key=_DUMMY_KEY, fetcher=fake_single
        )
        self.assertEqual(solo.artists, (cmp_types.CardArtist("Solo Act", 3),))

    def test_redacts_api_key_in_network_and_api_errors(self) -> None:
        sample = _REDACT_SAMPLE

        def fail_net(url: str, _timeout: float) -> bytes:
            raise OSError(f"failed fetching {url} with {sample}")

        with self.assertRaises(ValueError) as ctx:
            cmp_card.fetch_lastfm_taste_card("demo", api_key=sample, fetcher=fail_net)
        self.assertNotIn(sample, str(ctx.exception))
        self.assertNotIn("placeholder%2Bkey", str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        def fail_api(_url: str, _timeout: float) -> bytes:
            return _enc({"error": 10, "message": f"Invalid key {sample}"})

        with self.assertRaises(ValueError) as api_ctx:
            cmp_card.fetch_lastfm_taste_card("demo", api_key=sample, fetcher=fail_api)
        self.assertNotIn(sample, str(api_ctx.exception))

    def test_rejects_bad_args_and_malformed_json(self) -> None:
        with self.assertRaises(ValueError):
            cmp_card.fetch_lastfm_taste_card(" ", api_key=_DUMMY_KEY)
        with self.assertRaises(ValueError):
            cmp_card.fetch_lastfm_taste_card("u", api_key=" ")
        with self.assertRaises(ValueError):
            cmp_card.fetch_lastfm_taste_card("u", api_key=_DUMMY_KEY, top=0)
        for bad_to in (0, float("nan")):
            with self.assertRaises(ValueError):
                cmp_card.fetch_lastfm_taste_card(
                    "u", api_key=_DUMMY_KEY, timeout_s=bad_to
                )

        def fail_http(_u: str, _t: float) -> bytes:
            raise http.client.HTTPException("bad")

        for fn in (fail_http, _const_fetcher(b"x" * (cmp_card.MAX_RESPONSE_BYTES + 1))):
            with self.assertRaises(ValueError):
                cmp_card.fetch_lastfm_taste_card("u", api_key=_DUMMY_KEY, fetcher=fn)

        bad_bodies = [
            b"{bad",
            b"[]",
            _enc({"topartists": "bad"}),
            _enc({"topartists": {"artist": "bad"}}),
            _enc({"topartists": {"artist": ["not-dict"]}}),
            _enc({"topartists": {"artist": [{"name": "", "playcount": "1"}]}}),
            _enc({"topartists": {"artist": [{"name": "A", "playcount": "NaN"}]}}),
            _enc({"topartists": {"artist": [{"name": "A", "playcount": True}]}}),
            _enc({"topartists": {"artist": [{"name": "A", "playcount": -5}]}}),
        ]
        for body in bad_bodies:
            with self.assertRaises(ValueError):
                cmp_card.fetch_lastfm_taste_card(
                    "u", api_key=_DUMMY_KEY, fetcher=_const_fetcher(body)
                )


class FetchListenBrainzCardTest(unittest.TestCase):
    """`fetch_listenbrainz_taste_card` queries public stats and validates payloads."""

    def test_fetches_and_parses_stats_payload(self) -> None:
        seen: list[tuple[str, float]] = []

        def fake_fetch(url: str, timeout: float) -> bytes:
            seen.append((url, timeout))
            payload = {
                "payload": {
                    "artists": [
                        {"artist_name": "Cedar Echo", "listen_count": 4},
                        {"artist_name": "Glass Harbor", "listen_count": 10},
                        {"artist_name": "Amber Drift", "listen_count": 4},
                    ]
                }
            }
            return json.dumps(payload).encode("utf-8")

        card = cmp_card.fetch_listenbrainz_taste_card(
            "user name", top=2, timeout_s=9.0, fetcher=fake_fetch
        )
        self.assertEqual(
            seen[0][0],
            f"{cmp_card.LISTENBRAINZ_STATS_BASE}user%20name/artists?range=all_time&count=2",
        )
        self.assertEqual(seen[0][1], 9.0)
        self.assertEqual(card.total_plays, 14)
        self.assertEqual(
            card.artists,
            (
                cmp_types.CardArtist("Glass Harbor", 10),
                cmp_types.CardArtist("Amber Drift", 4),
            ),
        )

    def test_rejects_bad_args_network_errors_and_malformed_payloads(self) -> None:
        with self.assertRaises(ValueError):
            cmp_card.fetch_listenbrainz_taste_card("")
        with self.assertRaises(ValueError):
            cmp_card.fetch_listenbrainz_taste_card("u", top=0)
        for bad_to in (-1, float("inf")):
            with self.assertRaises(ValueError):
                cmp_card.fetch_listenbrainz_taste_card("u", timeout_s=bad_to)

        def fail_net(_u: str, _t: float) -> bytes:
            raise OSError("network down")

        def fail_http(_u: str, _t: float) -> bytes:
            raise http.client.HTTPException("bad")

        for fn in (
            fail_net,
            fail_http,
            _const_fetcher(b"x" * (cmp_card.MAX_RESPONSE_BYTES + 1)),
        ):
            with self.assertRaises(ValueError):
                cmp_card.fetch_listenbrainz_taste_card("u", fetcher=fn)

        bad_bodies = [
            b"{bad",
            b"[]",
            _enc({"payload": "bad"}),
            _enc({"payload": {"artists": "bad"}}),
            _enc({"payload": {"artists": ["bad"]}}),
            _enc({"payload": {"artists": [{"artist_name": "", "listen_count": 1}]}}),
            _enc({"payload": {"artists": [{"artist_name": "A", "listen_count": -1}]}}),
        ]
        for body in bad_bodies:
            with self.assertRaises(ValueError):
                cmp_card.fetch_listenbrainz_taste_card(
                    "u", fetcher=_const_fetcher(body)
                )


class CompareCardsTest(unittest.TestCase):
    """`compare_cards` scores overlap, tiers, shared artists, and recommendations."""

    def test_identical_cards_score_super(self) -> None:
        left = _card("L", [("Glass Harbor", 10), ("Cedar Echo", 5)])
        right = _card("R", [("glass harbor", 10), ("cedar echo", 5)])
        report = cmp_card.compare_cards(left, right)
        self.assertEqual(report.compatibility_pct, 100.0)
        self.assertEqual(report.tier, "Super")
        self.assertEqual(report.shared_count, 2)
        self.assertEqual(
            report.shared_artists,
            (
                cmp_types.SharedArtist("Glass Harbor", 10, 10),
                cmp_types.SharedArtist("Cedar Echo", 5, 5),
            ),
        )
        self.assertEqual(report.recommended_for_left, ())
        self.assertEqual(report.recommended_for_right, ())

    def test_disjoint_and_empty_cards_score_very_low(self) -> None:
        left = _card("L", [("Artist A", 10)])
        right = _card("R", [("Artist B", 10)])
        disjoint = cmp_card.compare_cards(left, right)
        self.assertEqual(disjoint.compatibility_pct, 0.0)
        self.assertEqual(disjoint.tier, "Very Low")
        self.assertEqual(disjoint.shared_count, 0)
        self.assertEqual(
            disjoint.recommended_for_left, (cmp_types.CardArtist("Artist B", 10),)
        )
        self.assertEqual(
            disjoint.recommended_for_right, (cmp_types.CardArtist("Artist A", 10),)
        )

        empty = cmp_card.compare_cards(_card("L", []), _card("R", []))
        self.assertEqual(empty.compatibility_pct, 0.0)
        self.assertEqual(empty.tier, "Very Low")

    def test_tier_boundaries_and_ranking_order(self) -> None:
        # High (>= 50, < 75): 1 shared (10 vs 10) + 1 unique each (5 each)
        high = cmp_card.compare_cards(
            _card("L", [("Shared", 10), ("OnlyL", 5)]),
            _card("R", [("Shared", 10), ("OnlyR", 5)]),
        )
        self.assertEqual(high.tier, "High")

        # Medium (>= 25, < 50): 1 shared (6 vs 6) + 2 unique each (5 each)
        medium = cmp_card.compare_cards(
            _card("L", [("Shared", 6), ("L1", 5), ("L2", 5)]),
            _card("R", [("Shared", 6), ("R1", 5), ("R2", 5)]),
        )
        self.assertEqual(medium.tier, "Medium")

        # Low (>= 10, < 25): 1 shared (4 vs 4) + 3 unique each (6 each)
        low = cmp_card.compare_cards(
            _card("L", [("Shared", 4), ("L1", 6), ("L2", 6), ("L3", 6)]),
            _card("R", [("Shared", 4), ("R1", 6), ("R2", 6), ("R3", 6)]),
        )
        self.assertEqual(low.tier, "Low")

        # Shared ordering: min(l, r) desc, then l+r desc, then artist asc
        ranked = cmp_card.compare_cards(
            _card("L", [("Beta", 5), ("Alpha", 5), ("Gamma", 3), ("Delta", 4)]),
            _card("R", [("Beta", 10), ("Alpha", 10), ("Gamma", 9), ("Delta", 8)]),
            top=3,
        )
        self.assertEqual(
            [s.artist for s in ranked.shared_artists],
            ["Alpha", "Beta", "Delta"],
        )

    def test_merges_duplicate_normalized_artists_and_validates_top(self) -> None:
        left = _card("L", [("Band", 2), ("band", 3)])
        right = _card("R", [("BAND", 5)])
        report = cmp_card.compare_cards(left, right)
        self.assertEqual(report.compatibility_pct, 100.0)
        self.assertEqual(report.shared_artists, (cmp_types.SharedArtist("Band", 5, 5),))
        with self.assertRaises(ValueError):
            cmp_card.compare_cards(left, right, top=0)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
