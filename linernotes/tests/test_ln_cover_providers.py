"""Tests for provider-aware cover resolution, CDN allowlist, WebP, and direct artwork in ln_cover."""

from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.parse
from email.message import Message

import _ln_fixtures
import cover_art
import ln_cache
import ln_cover
import ln_names
import ln_paths
from ln_types import Context, CoverRequest, Overrides

NOW = 1_800_000_000
ARTIST = "The Paper Lanterns"
ALBUM = "Harbor Lights"
APPLE_ID = "1700000001"
SPOTIFY_ID = "4uLU6hMCjMI75M1A2tKUQC"
YT_ID = "dQw4w9WgXcQ"
SPOTIFY_ART = "https://i.scdn.co/image/ab67616d0000b2730123456789abcdef"
YT_ART = "https://lh3.googleusercontent.com/abc123=w544-h544-l90-rj"
YTIMG_ART = "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
THUMB = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/ab/cd/100x100bb.jpg"
COVER = THUMB.replace("100x100bb.jpg", "1200x1200bb.jpg")
JPEG = b"\xff\xd8\xff\xe0 not a real jpeg"
PNG = b"\x89PNG\r\n\x1a\n not a real png"
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8  not a real webp"


def lookup_url(catalog_id: str) -> str:
    return f"{ln_cover.LOOKUP}?{urllib.parse.urlencode({'id': catalog_id})}"


def search_url(term: str) -> str:
    params = {"term": term, "entity": "album", "limit": cover_art._SEARCH_LIMIT}
    return f"{cover_art._SEARCH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def results(*records: dict[str, object]) -> bytes:
    return json.dumps({"results": list(records)}).encode()


def album_record() -> dict[str, object]:
    return {
        "artistName": ARTIST,
        "collectionName": ALBUM,
        "collectionId": 1,
        "artworkUrl100": THUMB,
    }


def search_responses(body: bytes = JPEG) -> dict[str, bytes | Exception]:
    return {
        search_url(f"{ARTIST} {ALBUM}"): results(album_record()),
        search_url(ARTIST): results(album_record()),
        COVER: body,
    }


def http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, f"HTTP {code}", Message(), None)


class ProviderCoverCase(unittest.TestCase):
    def build(
        self,
        responses: dict[str, bytes | Exception],
        covers: dict[str, str] | None = None,
    ) -> tuple[Context, _ln_fixtures.FakeFetch]:
        home = _ln_fixtures.temp_home(self)
        paths = ln_paths.paths_for(home)
        cache = ln_cache.open_cache(paths.cache_db)
        self.addCleanup(cache.close)
        fake = _ln_fixtures.FakeFetch(responses)
        ctx = Context(
            fetch=_ln_fixtures.as_fetcher(fake),
            cache=cache,
            paths=paths,
            overrides=Overrides(artists={}, covers=covers or {}),
            now=lambda: NOW,
        )
        return ctx, fake


class CoverHostsAllowlistTest(unittest.TestCase):
    def test_all_curated_cdn_hosts_and_subdomains_are_allowed(self) -> None:
        self.assertEqual(
            ln_cover.COVER_HOSTS,
            ("mzstatic.com", "i.scdn.co", "lh3.googleusercontent.com", "i.ytimg.com"),
        )
        for url in (
            "https://mzstatic.com/a.jpg",
            "https://is1-ssl.mzstatic.com/a.jpg",
            SPOTIFY_ART,
            "https://sub.i.scdn.co/a.jpg",
            YT_ART,
            YTIMG_ART,
        ):
            with self.subTest(url=url):
                self.assertTrue(ln_cover.on_cover_host(url))

    def test_lookalikes_and_non_https_are_rejected(self) -> None:
        for url in (
            "http://i.scdn.co/image/abc",
            "https://evil-i.scdn.co/image/abc",
            "https://i.scdn.co.example/image/abc",
            "https://googleusercontent.com/abc",
            "https://example.org/cover.jpg",
        ):
            with self.subTest(url=url):
                self.assertFalse(ln_cover.on_cover_host(url))


class DirectArtworkUrlTest(ProviderCoverCase):
    def test_direct_artwork_saves_detected_extension_jpg_png_webp(self) -> None:
        for ext, payload in (("jpg", JPEG), ("png", PNG), ("webp", WEBP)):
            with self.subTest(ext=ext):
                ctx, fake = self.build({SPOTIFY_ART: payload})
                key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
                req = CoverRequest(
                    key=key,
                    artist=ARTIST,
                    album=ALBUM,
                    catalog_id=SPOTIFY_ID,
                    catalog_provider="spotify",
                    artwork_url=SPOTIFY_ART,
                )
                outcome = ln_cover.fetch_cover(ctx, req)
                self.assertEqual(
                    (outcome.state, outcome.detail), ("held", f"{key}.{ext}")
                )
                self.assertEqual(
                    (ctx.paths.covers / f"{key}.{ext}").read_bytes(), payload
                )
                self.assertEqual(fake.calls, [SPOTIFY_ART])
                row = ln_cache.cover_row(ctx.cache, key)
                assert row is not None
                self.assertEqual(row["source_url"], SPOTIFY_ART)
                self.assertEqual(row["catalog_provider"], "spotify")
                self.assertEqual(row["artwork_url"], SPOTIFY_ART)

    def test_transient_artwork_failure_marks_failed_and_persists_provider_and_url(
        self,
    ) -> None:
        for err in (
            http_error(SPOTIFY_ART, 500),
            TimeoutError("slow"),
            urllib.error.URLError("down"),
            OSError("reset"),
        ):
            with self.subTest(err=type(err).__name__):
                ctx, fake = self.build({SPOTIFY_ART: err})
                key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
                req = CoverRequest(
                    key=key,
                    artist=ARTIST,
                    album=ALBUM,
                    catalog_id=SPOTIFY_ID,
                    catalog_provider="spotify",
                    artwork_url=SPOTIFY_ART,
                )
                outcome = ln_cover.fetch_cover(ctx, req)
                self.assertEqual(outcome.state, "failed")
                self.assertEqual(fake.calls, [SPOTIFY_ART])
                row = ln_cache.cover_row(ctx.cache, key)
                assert row is not None
                self.assertEqual(row["state"], "failed")
                self.assertEqual(row["catalog_provider"], "spotify")
                self.assertEqual(row["artwork_url"], SPOTIFY_ART)
                self.assertEqual(row["retry_at"], NOW + 86_400)

    def test_transient_client_statuses_408_and_429_mark_failed_and_persist_metadata(
        self,
    ) -> None:
        for code in (408, 429):
            with self.subTest(code=code):
                ctx, fake = self.build({SPOTIFY_ART: http_error(SPOTIFY_ART, code)})
                key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
                req = CoverRequest(
                    key=key,
                    artist=ARTIST,
                    album=ALBUM,
                    catalog_id=SPOTIFY_ID,
                    catalog_provider="spotify",
                    artwork_url=SPOTIFY_ART,
                )
                outcome = ln_cover.fetch_cover(ctx, req)
                self.assertEqual(outcome.state, "failed")
                self.assertEqual(fake.calls, [SPOTIFY_ART])
                row = ln_cache.cover_row(ctx.cache, key)
                assert row is not None
                self.assertEqual(row["state"], "failed")
                self.assertEqual(row["catalog_provider"], "spotify")
                self.assertEqual(row["artwork_url"], SPOTIFY_ART)
                self.assertEqual(row["retry_at"], NOW + ln_cache.RETRY_FIRST_S)

    def test_permanent_artwork_failures_fall_through_to_itunes_search_under_album_key(
        self,
    ) -> None:
        cases: tuple[tuple[str, bytes | Exception], ...] = (
            ("404", http_error(SPOTIFY_ART, 404)),
            ("403", http_error(SPOTIFY_ART, 403)),
            ("410", http_error(SPOTIFY_ART, 410)),
            ("non_image", b"<html>not an image</html>"),
            ("disallowed_redirect", ValueError("refused redirect")),
        )
        for label, response in cases:
            with self.subTest(case=label):
                responses = search_responses(WEBP)
                responses[SPOTIFY_ART] = response
                ctx, _ = self.build(responses)
                key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
                album_key = ln_names.album_cover_key(ARTIST, ALBUM)
                req = CoverRequest(
                    key=key,
                    artist=ARTIST,
                    album=ALBUM,
                    catalog_id=SPOTIFY_ID,
                    catalog_provider="spotify",
                    artwork_url=SPOTIFY_ART,
                )
                outcome = ln_cover.fetch_cover(ctx, req)
                self.assertEqual(outcome.state, "held")
                self.assertEqual(outcome.key, album_key)
                self.assertTrue((ctx.paths.covers / f"{album_key}.webp").is_file())
                row = ln_cache.cover_row(ctx.cache, album_key)
                assert row is not None
                self.assertEqual(row["state"], "held")

    def test_apple_permanent_artwork_failure_falls_through_to_apple_lookup(
        self,
    ) -> None:
        responses = search_responses(PNG)
        responses[SPOTIFY_ART] = http_error(SPOTIFY_ART, 404)
        responses[lookup_url(APPLE_ID)] = results(
            {"artistName": ARTIST, "collectionName": ALBUM}
        )
        ctx, _ = self.build(responses)
        key = ln_names.catalog_cover_key(APPLE_ID, "apple_music")
        req = CoverRequest(
            key=key,
            artist=ARTIST,
            album=ALBUM,
            catalog_id=APPLE_ID,
            catalog_provider="apple_music",
            artwork_url=SPOTIFY_ART,
        )
        outcome = ln_cover.fetch_cover(ctx, req)
        self.assertEqual((outcome.state, outcome.key), ("held", key))
        self.assertTrue((ctx.paths.covers / f"{key}.png").is_file())

    def test_non_apple_fallback_with_missing_artist_or_album_reviews_cleanly(
        self,
    ) -> None:
        for artist, album in ((ARTIST, None), (None, ALBUM), (None, None)):
            with self.subTest(artist=artist, album=album):
                ctx, _ = self.build({YT_ART: http_error(YT_ART, 404)})
                key = ln_names.catalog_cover_key(YT_ID, "youtube_music")
                req = CoverRequest(
                    key=key,
                    artist=artist,
                    album=album,
                    catalog_id=YT_ID,
                    catalog_provider="youtube_music",
                    artwork_url=YT_ART,
                )
                outcome = ln_cover.fetch_cover(ctx, req)
                self.assertEqual(outcome.state, "review")
                self.assertEqual(outcome.detail, ln_cover.NOTHING_TO_LOOK_UP)

    def test_non_apple_without_artwork_url_falls_back_to_album_search(self) -> None:
        ctx, _ = self.build(search_responses(JPEG))
        key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        req = CoverRequest(
            key=key,
            artist=ARTIST,
            album=ALBUM,
            catalog_id=SPOTIFY_ID,
            catalog_provider="spotify",
            artwork_url="https://untrusted.example/cover.jpg",
        )
        outcome = ln_cover.fetch_cover(ctx, req)
        self.assertEqual((outcome.state, outcome.key), ("held", album_key))

    def test_fallback_skips_when_album_key_already_settled_or_overridden(self) -> None:
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
        req = CoverRequest(
            key=key,
            artist=ARTIST,
            album=ALBUM,
            catalog_id=SPOTIFY_ID,
            catalog_provider="spotify",
            artwork_url=None,
        )
        ctx, fake = self.build({}, covers={album_key: "mine.jpg"})
        outcome = ln_cover.fetch_cover(ctx, req)
        self.assertEqual((outcome.state, outcome.detail), ("held", "mine.jpg"))
        self.assertEqual(fake.calls, [])

        ctx2, fake2 = self.build({})
        ln_cache.put_cover(
            ctx2.cache, key=album_key, state="held", now=NOW, file=f"{album_key}.jpg"
        )
        outcome2 = ln_cover.fetch_cover(ctx2, req)
        self.assertEqual((outcome2.state, outcome2.key), ("skipped", album_key))
        self.assertEqual(fake2.calls, [])

    def test_retried_artwork_permanent_failure_clears_stale_failed_row(self) -> None:
        key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        req = CoverRequest(
            key=key,
            artist=ARTIST,
            album=ALBUM,
            catalog_id=SPOTIFY_ID,
            catalog_provider="spotify",
            artwork_url=SPOTIFY_ART,
        )
        # First attempt: transient 500 records a failed row on `key`.
        ctx, _ = self.build({SPOTIFY_ART: http_error(SPOTIFY_ART, 500)})
        self.assertEqual(ln_cover.fetch_cover(ctx, req).state, "failed")
        later = NOW + 2 * ln_cache.RETRY_FIRST_S
        self.assertEqual(
            [d.key for d in ln_cache.due_failures(ctx.cache, later)], [key]
        )

        # Retry: artwork_url now returns permanent 404; falls back to album_key and
        # clears the stale failed row on `key` so due_failures is empty.
        responses = search_responses(JPEG)
        responses[SPOTIFY_ART] = http_error(SPOTIFY_ART, 404)
        retry_ctx = Context(
            fetch=_ln_fixtures.as_fetcher(_ln_fixtures.FakeFetch(responses)),
            cache=ctx.cache,
            paths=ctx.paths,
            overrides=ctx.overrides,
            now=lambda: later,
        )
        outcome = ln_cover.fetch_cover(retry_ctx, req)
        self.assertEqual((outcome.state, outcome.key), ("held", album_key))
        self.assertIsNone(ln_cache.cover_row(ctx.cache, key))
        self.assertEqual(ln_cache.due_failures(ctx.cache, later), [])

    def test_retried_artwork_permanent_failure_without_album_becomes_review(
        self,
    ) -> None:
        key = ln_names.catalog_cover_key(YT_ID, "youtube_music")
        req = CoverRequest(
            key=key,
            artist=ARTIST,
            album=None,
            catalog_id=YT_ID,
            catalog_provider="youtube_music",
            artwork_url=YT_ART,
        )
        ctx, _ = self.build({YT_ART: http_error(YT_ART, 500)})
        self.assertEqual(ln_cover.fetch_cover(ctx, req).state, "failed")
        later = NOW + 2 * ln_cache.RETRY_FIRST_S
        retry_ctx = Context(
            fetch=_ln_fixtures.as_fetcher(
                _ln_fixtures.FakeFetch({YT_ART: http_error(YT_ART, 404)})
            ),
            cache=ctx.cache,
            paths=ctx.paths,
            overrides=ctx.overrides,
            now=lambda: later,
        )
        outcome = ln_cover.fetch_cover(retry_ctx, req)
        self.assertEqual((outcome.state, outcome.key), ("review", key))
        self.assertEqual(ln_cache.due_failures(ctx.cache, later), [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
