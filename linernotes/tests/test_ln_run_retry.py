"""Tests for ln_run's retries: a watch pass retries the failures whose time has come."""

from __future__ import annotations

import unittest
from collections.abc import Callable
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_album
import ln_album_cache
import ln_artist
import ln_cache
import ln_cover
import ln_names
import ln_run
import ln_song
import ln_song_cache
from _ln_cases import NOW, PLAY_1, PLAY_2, RunCase, catalog_listen
from ln_types import ArtistSeed, Context, CoverRequest, Outcome


class RetryDueTest(RunCase):
    """A watch pass also retries failures whose retry time has come, from the cache."""

    DAY = ln_cache.RETRY_FIRST_S

    def fail_cover(self, key: str, *, at: int) -> None:
        ln_cache.mark_cover_failed(
            self.cache, key=key, reason="invented", now=at,
            artist="Marigold Static", album="Night Transit", catalog_id=key[8:],
        )  # fmt: skip

    def run_pass(self) -> tuple[list[ArtistSeed], list[CoverRequest]]:
        seeds: list[ArtistSeed] = []
        requests: list[CoverRequest] = []

        def artist(ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
            seeds.append(seed)
            return Outcome("k", seed.name, "sure", "found")

        def cover(ctx: Context, request: CoverRequest, **kw: bool) -> Outcome:
            requests.append(request)
            return Outcome(request.key, "x", "held", "x.jpg")

        with (
            mock.patch.object(ln_artist, "fetch_artist", side_effect=artist),
            mock.patch.object(ln_cover, "fetch_cover", side_effect=cover),
        ):
            ln_run.watch_pass(self.ctx(), out=self.out)
        return seeds, requests

    def test_a_due_failed_cover_is_rebuilt_from_its_row_and_retried(self) -> None:
        self.fail_cover("catalog-1700000001", at=NOW - 2 * self.DAY)
        _, requests = self.run_pass()
        self.assertEqual(
            requests,
            [
                CoverRequest(
                    "catalog-1700000001",
                    "Marigold Static",
                    "Night Transit",
                    "1700000001",
                )
            ],
        )

    def test_a_due_failed_provider_cover_rebuilds_provider_and_artwork_url(
        self,
    ) -> None:
        key = ln_names.catalog_cover_key("spTrack1", "spotify")
        art = "https://i.scdn.co/image/ab67616d0000b2730123456789abcdef"
        ln_cache.mark_cover_failed(
            self.cache, key=key, reason="timeout", now=NOW - 2 * self.DAY,
            artist="Marigold Static", album="Night Transit", catalog_id="spTrack1",
            catalog_provider="spotify", artwork_url=art,
        )  # fmt: skip
        _, requests = self.run_pass()
        self.assertEqual(
            requests,
            [
                CoverRequest(
                    key, "Marigold Static", "Night Transit", "spTrack1", "spotify", art
                )
            ],
        )

    def test_a_failure_not_yet_due_is_left_alone(self) -> None:
        self.fail_cover("catalog-1700000001", at=NOW)
        ln_cache.mark_artist_failed(
            self.cache,
            key="marigold static",
            name="Marigold Static",
            reason="x",
            now=NOW,
        )
        self.assertEqual(self.run_pass(), ([], []))

    def test_a_due_listen_only_artist_is_retried_with_the_stores_albums(self) -> None:
        self.make_store(
            catalog_listen(PLAY_1, "Marigold Static", "1700000001"),
            catalog_listen(PLAY_2, "MARIGOLD STATIC", "1700000002"),
        )
        ln_cache.set_cursor(self.cache, 10**6)  # the rows were read by an earlier pass
        key = ln_names.artist_key("Marigold Static")
        ln_cache.mark_artist_failed(
            self.cache,
            key=key,
            name="Marigold Static",
            reason="x",
            now=NOW - 2 * self.DAY,
        )
        seeds, _ = self.run_pass()
        self.assertEqual(
            seeds, [ArtistSeed("Marigold Static", frozenset({"Night Transit"}))]
        )

    def test_a_due_artist_with_no_listens_is_left_to_bulk(self) -> None:
        ln_cache.mark_artist_failed(
            self.cache, key="velvet orchard", name="Velvet Orchard", reason="x",
            now=NOW - 2 * self.DAY,
        )  # fmt: skip
        self.assertEqual(self.run_pass(), ([], []))

    def test_at_most_the_bound_per_pass_oldest_first(self) -> None:
        bound = ln_run.RETRIES_PER_PASS
        for index in range(bound + 5):
            self.fail_cover(
                f"catalog-{1700000100 + index}", at=NOW - 3 * self.DAY + index
            )
        _, requests = self.run_pass()
        self.assertEqual(
            [r.key for r in requests],
            [f"catalog-{1700000100 + index}" for index in range(bound)],
        )


class NotesRetryBoundTest(RunCase):
    """Album and song retries share what the artists and covers leave of the bound."""

    DAY = ln_cache.RETRY_FIRST_S

    def fail_covers(self, count: int) -> None:
        for index in range(count):
            ln_cache.mark_cover_failed(
                self.cache, key=f"catalog-{1700000100 + index}", reason="x",
                now=NOW - 3 * self.DAY, artist="A", album="B",
                catalog_id=str(1700000100 + index),
            )  # fmt: skip

    def fail_albums(self, count: int) -> None:
        for index in range(count):
            request = ln_album.album_request("Marigold Static", f"Album {index}")
            ln_album_cache.mark_album_failed(
                self.cache, key=request.key, artist=request.artist,
                album=request.album, reason="x", now=NOW - 3 * self.DAY,
            )  # fmt: skip

    def fail_songs(self, count: int) -> None:
        for index in range(count):
            song = ln_song.song_request("Marigold Static", f"Song {index}", None)
            ln_song_cache.mark_song_failed(
                self.cache, key=song.key, artist=song.artist, title=song.title,
                album=None, reason="x", now=NOW - 3 * self.DAY,
            )  # fmt: skip

    def run_pass(self) -> list[str]:
        """One watch pass with every fetch stood in for; the kinds retried, in order."""
        kinds: list[str] = []

        def stand_in(kind: str) -> Callable[..., Outcome]:
            def fetch(ctx: Context, request: object, **kw: object) -> Outcome:
                kinds.append(kind)
                return Outcome("k", kind, "sure", "found")

            return fetch

        with (
            mock.patch.object(
                ln_artist, "fetch_artist", side_effect=stand_in("artist")
            ),
            mock.patch.object(ln_cover, "fetch_cover", side_effect=stand_in("cover")),
            mock.patch.object(ln_album, "fetch_album", side_effect=stand_in("album")),
            mock.patch.object(ln_song, "fetch_song", side_effect=stand_in("song")),
        ):
            ln_run.watch_pass(self.ctx(), out=self.out)
        return kinds

    def test_artists_and_covers_filling_the_bound_leave_no_notes_retry(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        ln_cache.set_cursor(self.cache, 10**6)  # the row was read by an earlier pass
        ln_cache.mark_artist_failed(
            self.cache, key=ln_names.artist_key("Marigold Static"),
            name="Marigold Static", reason="x", now=NOW - 3 * self.DAY,
        )  # fmt: skip
        self.fail_covers(ln_run.RETRIES_PER_PASS - 1)
        self.fail_albums(2)
        self.fail_songs(2)
        kinds = self.run_pass()
        self.assertEqual(len(kinds), ln_run.RETRIES_PER_PASS)
        self.assertEqual(kinds.count("artist"), 1)
        self.assertNotIn("album", kinds)
        self.assertNotIn("song", kinds)

    def test_albums_filling_what_is_left_leave_no_song_retry(self) -> None:
        covers = 5
        self.fail_covers(covers)
        self.fail_albums(ln_run.RETRIES_PER_PASS)
        self.fail_songs(2)
        self.assertEqual(
            self.run_pass(),
            ["cover"] * covers + ["album"] * (ln_run.RETRIES_PER_PASS - covers),
        )

    def test_songs_take_what_the_albums_leave(self) -> None:
        self.fail_covers(ln_run.RETRIES_PER_PASS - 3)
        self.fail_albums(1)
        self.fail_songs(5)
        self.assertEqual(
            self.run_pass()[-3:],
            ["album", "song", "song"],
        )


class UnaskableNotesRetryTest(RunCase):
    """A due album or song failure that cannot be asked yet stops being due."""

    def test_a_due_album_and_song_with_no_artist_identity_are_rearmed(self) -> None:
        then = NOW - 3 * ln_cache.RETRY_FIRST_S
        album = ln_album.album_request("Marigold Static", "Night Transit")
        ln_album_cache.mark_album_failed(
            self.cache, key=album.key, artist=album.artist, album=album.album,
            reason="x", now=then,
        )  # fmt: skip
        song = ln_song.song_request("Marigold Static", "Quiet Engines", None)
        ln_song_cache.mark_song_failed(
            self.cache, key=song.key, artist=song.artist, title=song.title,
            album=None, reason="x", now=then,
        )  # fmt: skip
        ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(ln_album_cache.due_failures(self.cache, NOW), [])
        self.assertEqual(ln_song_cache.due_failures(self.cache, NOW), [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
