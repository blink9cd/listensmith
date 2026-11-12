"""Tests for ln_run's retries: a watch pass retries the failures whose time has come."""

from __future__ import annotations

import unittest
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_artist
import ln_cache
import ln_cover
import ln_names
import ln_run
from ln_types import ArtistSeed, Context, CoverRequest, Outcome
from test_ln_run import NOW, PLAY_1, PLAY_2, RunCase, catalog_listen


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


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
