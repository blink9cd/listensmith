"""Hardening regression tests for `cmp_card` (redirects, control chars, BOM, path traversal)."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import cmp_libs  # noqa: E402, F401 - bootstraps store, insights, and utilities
import cmp_card  # noqa: E402
import cmp_types  # noqa: E402
import contract  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402


def _seed_store(db_path: Path, items: list[dict[str, object]]) -> None:
    """Populate a Listensmith SQLite store with the given raw listen payloads."""
    record: dict[str, object] = {"listen_type": "import", "payload": items}
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        store_ingest.ingest_decoded(
            conn, body, record, now=1742090000, registry=contract.load_registry()
        )


def _listen(
    idx: int, artist: str, track: str, *, album: str | None = None
) -> dict[str, object]:
    """Build one contract-valid listen payload."""
    meta: dict[str, object] = {
        "artist_name": artist,
        "track_name": track,
        "additional_info": {
            "submission_client": "scrobbler",
            "submission_client_version": "0.1.0",
            "ls_play_id": f"99999999-2222-4333-8444-5555555555{idx:02d}",
            "duration_ms": 200000,
            "duration_played_ms": 180000,
        },
    }
    if album is not None:
        meta["release_name"] = album
    return {"listened_at": 1742041800 + idx * 200, "track_metadata": meta}


class CmpCardHardeningTest(unittest.TestCase):
    """Regression tests for H2, M4, and L5/L6 in `cmp_card`."""

    def test_parse_taste_card_bytes_rejects_oversized_payload(self) -> None:
        with self.assertRaisesRegex(ValueError, "exceeds"):
            cmp_card.parse_taste_card_bytes(b" " * (cmp_card._MAX_CARD_BYTES + 1))

    def test_no_redirect_handler_refuses_redirects(self) -> None:
        handler = cmp_card._NoRedirectHandler()
        req = urllib.request.Request("https://example.com/resource")
        stream = io.BytesIO(b"body")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(
                req,
                stream,
                302,
                "Found",
                http.client.HTTPMessage(),
                "http://127.0.0.1/internal",
            )
        self.assertTrue(stream.closed)
        self.assertIsNot(ctx.exception.fp, stream)
        ctx.exception.close()
        self.assertEqual(ctx.exception.code, 302)
        self.assertIn("Redirect refused", str(ctx.exception))
        with self.assertRaises(urllib.error.HTTPError) as ctx_none:
            handler.redirect_request(
                req,
                None,
                301,
                "Moved",
                http.client.HTTPMessage(),
                "http://127.0.0.1/internal",
            )
        ctx_none.exception.close()

    def test_build_card_strips_xml_illegal_chars_and_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(
                db_path,
                [
                    _listen(
                        1, "Glass\x00Harbor", "Harbor\x07Lights", album="Tide\x0bpool"
                    ),
                    _listen(2, "\x00\x01", "Dropped Artist Track", album="Dropped"),
                    _listen(3, "Cedar Echo", "\x00\x02", album="\x00\x03"),
                ],
            )
            card = cmp_card.build_taste_card_from_store(
                db_path, label="My\x00Library", top=10
            )
            self.assertEqual(card.label, "MyLibrary")
            self.assertEqual(card.total_plays, 2)
            self.assertEqual(
                card.artists,
                (
                    cmp_types.CardArtist("Cedar Echo", 1),
                    cmp_types.CardArtist("GlassHarbor", 1),
                ),
            )
            self.assertEqual(
                card.albums, (cmp_types.CardAlbum("GlassHarbor", "Tidepool", 1),)
            )
            self.assertEqual(
                card.tracks, (cmp_types.CardTrack("GlassHarbor", "HarborLights", 1),)
            )
            raw = json.dumps(card.to_dict()).encode("utf-8")
            self.assertEqual(cmp_card.parse_taste_card_bytes(raw), card)

            fallback_card = cmp_card.build_taste_card_from_store(
                db_path, label="\x00\x07", top=10
            )
            self.assertEqual(fallback_card.label, "Listener")

    def test_parse_taste_card_accepts_utf8_bom(self) -> None:
        card = cmp_types.TasteCard(
            label="BOM Card",
            total_plays=1,
            artists=(cmp_types.CardArtist("Glass Harbor", 1),),
            albums=(),
            tracks=(),
        )
        raw_with_bom = b"\xef\xbb\xbf" + json.dumps(card.to_dict()).encode("utf-8")
        self.assertEqual(cmp_card.parse_taste_card_bytes(raw_with_bom), card)

        bad_payload = {**card.to_dict(), "label": "Bad\x00Label"}
        with self.assertRaises(ValueError):
            cmp_card.parse_taste_card_bytes(json.dumps(bad_payload).encode("utf-8"))

    def test_listenbrainz_rejects_path_traversal_usernames(self) -> None:
        for bad_user in (".", "..", "alice/bob", "alice\\bob"):
            with self.assertRaises(ValueError):
                cmp_card.fetch_listenbrainz_taste_card(bad_user)

    def test_fetch_lastfm_does_not_leak_secret_on_exception_cause(self) -> None:
        dummy_key = "placeholder-key-987654"

        def boom(url: str, _timeout: float) -> bytes:
            raise OSError(f"connection failed for {url}")

        with self.assertRaises(ValueError) as ctx:
            cmp_card.fetch_lastfm_taste_card("alice", api_key=dummy_key, fetcher=boom)
        self.assertIn("[REDACTED]", str(ctx.exception))
        self.assertNotIn(dummy_key, str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertNotIn(dummy_key, repr(ctx.exception.__cause__))

    def test_compare_cards_handles_huge_playcounts_without_overflow(self) -> None:
        huge = 10**200
        left = cmp_types.TasteCard(
            label="Left",
            total_plays=huge,
            artists=(cmp_types.CardArtist("Glass Harbor", huge),),
            albums=(),
            tracks=(),
        )
        right = cmp_types.TasteCard(
            label="Right",
            total_plays=huge,
            artists=(cmp_types.CardArtist("Glass Harbor", huge),),
            albums=(),
            tracks=(),
        )
        report = cmp_card.compare_cards(left, right)
        self.assertEqual(report.compatibility_pct, 100.0)
        zero = cmp_types.TasteCard(
            label="Zero",
            total_plays=0,
            artists=(cmp_types.CardArtist("Glass Harbor", 0),),
            albums=(),
            tracks=(),
        )
        zero_report = cmp_card.compare_cards(left, zero)
        self.assertEqual(zero_report.compatibility_pct, 30.0)

    def test_rejects_lone_surrogates_and_non_ascii_playcounts(self) -> None:
        with self.assertRaises(ValueError) as direct_ctx:
            cmp_card._require_non_empty_str("bad\ud800label", "label")
        self.assertIn("surrogate", str(direct_ctx.exception).lower())
        surrogate_json = (
            f'{{"format":"{cmp_types.TASTE_CARD_FORMAT}","label":"\\uD800",'
            f'"total_plays":1,"artists":[],"albums":[],"tracks":[]}}'
        ).encode("utf-8")
        with self.assertRaises(ValueError) as parse_ctx:
            cmp_card.parse_taste_card_bytes(surrogate_json)
        self.assertIn("surrogate", str(parse_ctx.exception).lower())
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path, [_listen(1, "Glass Harbor", "Tidepool")])
            with self.assertRaises(ValueError) as build_ctx:
                cmp_card.build_taste_card_from_store(db_path, label="Bad\ud800Label")
            self.assertIn("surrogate", str(build_ctx.exception).lower())
        for bad_count in ("\u00b2", "\u0663"):
            with self.assertRaises(ValueError):
                cmp_card._parse_playcount(bad_count, "playcount")

    def test_round6_oversized_ints_redaction_and_http_error_close(self) -> None:
        huge = "9" * 5000
        with self.assertRaises(ValueError) as count_ctx:
            cmp_card._parse_playcount(huge, "playcount")
        self.assertEqual(
            str(count_ctx.exception), "playcount must be a non-negative integer"
        )
        self.assertIsNone(count_ctx.exception.__cause__)

        with self.assertRaises(ValueError):
            cmp_card.parse_taste_card_bytes(f'{{"x":{huge}}}'.encode("ascii"))

        secret_key = "placeholder-secret-code-r6"
        error_body = json.dumps({"error": secret_key, "message": "bad"}).encode("utf-8")
        with self.assertRaises(ValueError) as api_ctx:
            cmp_card.fetch_lastfm_taste_card(
                "alice", api_key=secret_key, fetcher=lambda _u, _t: error_body
            )
        self.assertNotIn(secret_key, str(api_ctx.exception))
        self.assertIn("[REDACTED]", str(api_ctx.exception))

        lfm_fp = io.BytesIO(b"fail")

        def lfm_http_err(url: str, _timeout: float) -> bytes:
            raise urllib.error.HTTPError(
                url, 500, "Server Error", http.client.HTTPMessage(), lfm_fp
            )

        with self.assertRaises(ValueError):
            cmp_card.fetch_lastfm_taste_card(
                "alice", api_key=secret_key, fetcher=lfm_http_err
            )
        self.assertTrue(lfm_fp.closed)

        lb_fp = io.BytesIO(b"fail")

        def lb_http_err(url: str, _timeout: float) -> bytes:
            raise urllib.error.HTTPError(
                url, 500, "Server Error", http.client.HTTPMessage(), lb_fp
            )

        with self.assertRaises(ValueError):
            cmp_card.fetch_listenbrainz_taste_card("alice", fetcher=lb_http_err)
        self.assertTrue(lb_fp.closed)

    def test_rejects_non_standard_json_constants(self) -> None:
        for raw in (b'{"format": NaN}', b'{"format": Infinity}'):
            with self.assertRaises(ValueError) as ctx:
                cmp_card.parse_taste_card_bytes(raw)
            self.assertIn("invalid UTF-8 JSON", str(ctx.exception))


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
