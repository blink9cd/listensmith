"""Tests for ln_run: the bulk run, one watch pass, the watch loop and the summary.

A watch pass's retries of due failures are in `test_ln_run_retry.py`, and the per-item
guards (one bad item never stops a run) and the value-free watch log in
`test_ln_run_guard.py`.
"""

from __future__ import annotations

import io
import json
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import _ln_fixtures
import ln_artist
import ln_cache
import ln_cover
import ln_names
import ln_overrides
import ln_paths
import ln_run
import ln_store_read
from ln_types import ArtistSeed, Context, CoverRequest, Outcome, Overrides

import contract
import run_lock
import store_db
import store_ingest

NOW = 1_800_000_000
REGISTRY = contract.load_registry()
PLAY_1 = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PLAY_2 = "1b2c3d4e-5f60-4b7c-9d8e-0f1a2b3c4d5e"
SEED = ArtistSeed("Marigold Static", frozenset({"Night Transit"}))
SEED_2 = ArtistSeed("Velvet Orchard", frozenset({"Low Tide"}))


def catalog_listen(play_id: str, artist: str, catalog_id: str) -> dict[str, object]:
    """One invented catalog listen."""
    return {
        "listened_at": 1793000000,
        "track_metadata": {
            "artist_name": artist,
            "track_name": "Quiet Engines",
            "release_name": "Night Transit",
            "additional_info": {
                "submission_client": "scrobbler",
                "submission_client_version": "0.1.0",
                "duration_played": 201,
                "ls_source": "catalog",
                "ls_catalog_id": catalog_id,
                "ls_play_id": play_id,
                "ls_piece": 1,
            },
        },
    }


def settle_artist(
    ctx: Context, seed: ArtistSeed, *, retry_failed: bool = False
) -> Outcome:
    """A stand-in for fetch_artist with its contract: a held artist is skipped."""
    key = ln_names.artist_key(seed.name)
    if not ln_cache.artist_due(ctx.cache, key, ctx.now(), retry_failed=retry_failed):
        return Outcome(key, seed.name, "skipped", "already held")
    ln_cache.put_artist(ctx.cache, key=key, name=seed.name, state="sure", now=ctx.now())
    return Outcome(key, seed.name, "sure", "found")


class RunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _ln_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(self.home)
        self.cache = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)
        self.out = io.StringIO()

    def ctx(self) -> Context:
        return Context(
            fetch=_ln_fixtures.as_fetcher(_ln_fixtures.FakeFetch({})),
            cache=self.cache,
            paths=self.paths,
            overrides=Overrides(artists={}, covers={}),
            now=lambda: NOW,
        )

    def hold_lock(self) -> run_lock.Lock:
        lock = run_lock.acquire(self.paths.lock)
        assert lock is not None
        self.addCleanup(lock.release)
        return lock

    def make_store(self, *listens: dict[str, object]) -> None:
        conn = store_db.open_store(self.paths.store_db)
        self.addCleanup(conn.close)
        body = json.dumps({"listen_type": "import", "payload": list(listens)}).encode()
        result = store_ingest.ingest(conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)


class SummaryLinesTest(unittest.TestCase):
    def test_lines_skip_the_skipped_and_end_with_counts(self) -> None:
        outcomes = [
            Outcome("a", "A", "sure", "found"),
            Outcome("b", "B", "review", "two candidates"),
            Outcome("c", "C", "no_match", "ruled"),
            Outcome("d", "D", "held", "cover kept"),
            Outcome("e", "E", "failed", "timed out"),
            Outcome("f", "F", "skipped", "held"),
            Outcome("g", "G", "sure", "found"),
        ]
        self.assertEqual(
            ln_run.summary_lines(outcomes),
            [
                "sure  A  found",
                "review  B  two candidates",
                "no_match  C  ruled",
                "held  D  cover kept",
                "failed  E  timed out",
                "sure  G  found",
                "2 sure, 1 review, 1 no match, 1 held, 1 failed, 1 skipped",
            ],
        )

    def test_no_outcomes_give_only_the_counts(self) -> None:
        self.assertEqual(
            ln_run.summary_lines([]),
            ["0 sure, 0 review, 0 no match, 0 held, 0 failed, 0 skipped"],
        )


class WatchPassTest(RunCase):
    def test_fetches_each_artist_and_cover_and_advances_the_cursor(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        ctx = self.ctx()
        cover = Outcome(
            "catalog-1700000001", "Marigold Static / Night Transit", "held", "kept"
        )
        with (
            mock.patch.object(
                ln_artist, "fetch_artist", side_effect=settle_artist
            ) as artist,
            mock.patch.object(
                ln_cover, "fetch_cover", return_value=cover
            ) as fetch_cover,
        ):
            outcomes = ln_run.watch_pass(ctx, out=self.out)
        artist.assert_called_once()
        fetch_cover.assert_called_once()
        request = fetch_cover.call_args.args[1]
        self.assertEqual(
            request,
            CoverRequest(
                "catalog-1700000001", "Marigold Static", "Night Transit", "1700000001"
            ),
        )
        self.assertEqual([o.state for o in outcomes], ["sure", "held"])
        self.assertGreater(ln_cache.get_cursor(self.cache), 0)
        self.assertIn("sure  Marigold Static  found", self.out.getvalue())

    def test_the_cursor_advances_even_when_the_fetch_failed(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        failed = Outcome("k", "L", "failed", "timed out")
        with (
            mock.patch.object(ln_artist, "fetch_artist", return_value=failed) as artist,
            mock.patch.object(ln_cover, "fetch_cover", return_value=failed),
        ):
            outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
            first = ln_cache.get_cursor(self.cache)
            ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual([o.state for o in outcomes], ["failed", "failed"])
        self.assertGreater(first, 0)
        artist.assert_called_once()  # the second pass found nothing new

    def test_a_held_lock_is_a_quiet_empty_pass(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        self.hold_lock()
        with mock.patch.object(ln_artist, "fetch_artist") as artist:
            outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        artist.assert_not_called()
        self.assertEqual((outcomes, self.out.getvalue()), ([], ""))
        self.assertEqual(ln_cache.get_cursor(self.cache), 0)

    def test_the_lock_is_released_afterwards(self) -> None:
        ln_run.watch_pass(self.ctx(), out=self.out)
        lock = run_lock.acquire(self.paths.lock)
        self.assertIsNotNone(lock)
        assert lock is not None
        lock.release()

    def test_a_missing_store_is_quiet(self) -> None:
        self.assertEqual(ln_run.watch_pass(self.ctx(), out=self.out), [])
        self.assertEqual(self.out.getvalue(), "")

    def test_only_skipped_outcomes_print_nothing(self) -> None:
        self.make_store(catalog_listen(PLAY_1, "Marigold Static", "1700000001"))
        skipped = Outcome("k", "L", "skipped", "held")
        with (
            mock.patch.object(ln_artist, "fetch_artist", return_value=skipped),
            mock.patch.object(ln_cover, "fetch_cover", return_value=skipped),
        ):
            ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(self.out.getvalue(), "")

    def test_reads_again_while_a_full_batch_came_back(self) -> None:
        self.make_store(
            catalog_listen(PLAY_1, "Marigold Static", "1700000001"),
            catalog_listen(PLAY_2, "Velvet Orchard", "1700000002"),
        )
        self.enterContext(mock.patch.object(ln_store_read, "BATCH", 1))
        seen: list[str] = []

        def record(ctx: Context, seed: ArtistSeed, **_: object) -> Outcome:
            seen.append(seed.name)
            return settle_artist(ctx, seed)

        sure = Outcome("k", "L", "held", "kept")
        with (
            mock.patch.object(ln_artist, "fetch_artist", side_effect=record),
            mock.patch.object(ln_cover, "fetch_cover", return_value=sure),
        ):
            ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(seen, ["Marigold Static", "Velvet Orchard"])
        self.assertEqual(ln_cache.get_cursor(self.cache), 2)


class WatchLoopTest(RunCase):
    def run_loop(self, passes: int, make_ctx: mock.Mock) -> list[float]:
        sleeps: list[float] = []
        remaining = [passes]

        def stop() -> bool:
            if remaining[0] == 0:
                return True
            remaining[0] -= 1
            return False

        code = ln_run.watch_loop(make_ctx, out=self.out, sleep=sleeps.append, stop=stop)
        self.assertEqual(code, 0)
        return sleeps

    def fresh(self) -> Context:
        cache = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(cache.close)
        return Context(
            fetch=self.ctx().fetch,
            cache=cache,
            paths=self.paths,
            overrides=Overrides(artists={}, covers={}),
            now=lambda: NOW,
        )

    def test_sleeps_the_interval_between_passes_and_builds_a_context_each(self) -> None:
        make_ctx = mock.Mock(side_effect=lambda: self.fresh())
        sleeps = self.run_loop(2, make_ctx)
        self.assertEqual(sleeps, [ln_run.WATCH_INTERVAL_S, ln_run.WATCH_INTERVAL_S])
        self.assertEqual(ln_run.WATCH_INTERVAL_S, 60.0)
        self.assertEqual(make_ctx.call_count, 2)

    def test_survives_a_raising_pass(self) -> None:
        make_ctx = mock.Mock(side_effect=lambda: self.fresh())
        calls: list[int] = []

        def flaky(ctx: Context, *, out: object) -> list[Outcome]:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("store unreadable\nsecond line")
            return []

        with mock.patch.object(ln_run, "watch_pass", side_effect=flaky):
            sleeps = self.run_loop(2, make_ctx)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(
            self.out.getvalue(),
            "watch pass failed: RuntimeError\n",
        )

    def test_survives_a_context_that_cannot_be_built(self) -> None:
        make_ctx = mock.Mock(side_effect=OSError("disk gone"))
        sleeps = self.run_loop(1, make_ctx)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(self.out.getvalue(), "watch pass failed: OSError\n")

    def meta(self, key: str) -> str | None:
        return ln_cache.get_meta(self.cache, key)

    def test_a_good_pass_records_its_time(self) -> None:
        make_ctx = mock.Mock(side_effect=lambda: self.fresh())
        self.run_loop(1, make_ctx)
        self.assertEqual(self.meta(ln_cache.PASS_OK_AT), str(NOW))
        self.assertIsNone(self.meta(ln_cache.PASS_FAILED_AT))

    def test_a_failed_pass_records_its_time_and_type_never_its_message(self) -> None:
        make_ctx = mock.Mock(side_effect=lambda: self.fresh())
        error = OSError("/invented/path?name=secret")
        with mock.patch.object(ln_run, "watch_pass", side_effect=error):
            self.run_loop(1, make_ctx)
        self.assertEqual(self.meta(ln_cache.PASS_FAILED_AT), str(NOW))
        self.assertEqual(self.meta(ln_cache.PASS_FAILED_REASON), "OSError")
        self.assertIsNone(self.meta(ln_cache.PASS_OK_AT))

    def test_a_good_pass_clears_an_earlier_failure(self) -> None:
        make_ctx = mock.Mock(side_effect=lambda: self.fresh())
        with mock.patch.object(ln_run, "watch_pass", side_effect=RuntimeError("x")):
            self.run_loop(1, make_ctx)
        self.run_loop(1, make_ctx)
        self.assertIsNone(self.meta(ln_cache.PASS_FAILED_AT))
        self.assertIsNone(self.meta(ln_cache.PASS_FAILED_REASON))
        self.assertEqual(self.meta(ln_cache.PASS_OK_AT), str(NOW))

    def test_a_context_that_cannot_be_built_is_recorded_as_a_failed_pass(self) -> None:
        refused = ln_overrides.OverrideError('artist "X": must be a table')
        make_ctx = mock.Mock(side_effect=refused)
        sleeps: list[float] = []
        ln_run.watch_loop(
            make_ctx, out=self.out, sleep=sleeps.append, stop=self.stop_after(1),
            cache_path=self.paths.cache_db, now=lambda: NOW,
        )  # fmt: skip
        self.assertEqual(self.meta(ln_cache.PASS_FAILED_AT), str(NOW))
        self.assertEqual(self.meta(ln_cache.PASS_FAILED_REASON), "OverrideError")
        self.assertIn("watch pass failed: OverrideError", self.out.getvalue())

    def test_a_cache_that_cannot_record_the_failure_still_lets_the_loop_go_on(
        self,
    ) -> None:
        blocker = self.home / "a-file"
        blocker.write_bytes(b"")
        make_ctx = mock.Mock(side_effect=OSError("disk gone"))
        sleeps: list[float] = []
        ln_run.watch_loop(
            make_ctx, out=self.out, sleep=sleeps.append, stop=self.stop_after(2),
            cache_path=blocker / "cache.sqlite3", now=lambda: NOW,
        )  # fmt: skip
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(self.out.getvalue().count("watch pass failed: OSError"), 2)

    def stop_after(self, passes: int) -> Callable[[], bool]:
        remaining = [passes]

        def stop() -> bool:
            remaining[0] -= 1
            return remaining[0] < 0

        return stop

    def test_epoch_now_is_the_clock_in_whole_seconds(self) -> None:
        with mock.patch.object(ln_run.time, "time", return_value=NOW + 0.75):
            self.assertEqual(ln_run.epoch_now(), NOW)

    def test_the_default_stop_never_stops(self) -> None:
        self.assertFalse(ln_run.never_stop())


class BulkTest(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.albums = self.home / "Albums"
        self.albums.mkdir()
        self.sleeps: list[float] = []
        self.err = io.StringIO()

    def run_bulk(self, seeds: list[ArtistSeed], *, retry_failed: bool = False) -> int:
        with mock.patch.object(
            ln_run.ln_tags, "seeds_from_folder", return_value=seeds
        ) as walk:
            self.walk = walk
            return ln_run.bulk(
                self.ctx(),
                self.albums,
                retry_failed=retry_failed,
                out=self.out,
                err=self.err,
                sleep=self.sleeps.append,
            )

    def test_prints_a_line_per_artist_then_the_summary(self) -> None:
        with mock.patch.object(ln_artist, "fetch_artist", side_effect=settle_artist):
            code = self.run_bulk([SEED, SEED_2])
        self.assertEqual(code, 0)
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [
                "sure  Marigold Static  found",
                "sure  Velvet Orchard  found",
                "2 sure, 0 review, 0 no match, 0 held, 0 failed, 0 skipped",
            ],
        )

    def test_a_second_run_skips_held_artists_with_no_fetch(self) -> None:
        with mock.patch.object(ln_artist, "fetch_artist", side_effect=settle_artist):
            self.run_bulk([SEED])
        calls: list[ArtistSeed] = []

        def counting(ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
            outcome = settle_artist(ctx, seed, **kw)
            if outcome.state != "skipped":
                calls.append(seed)
            return outcome

        self.out.truncate(0)
        self.out.seek(0)
        with mock.patch.object(ln_artist, "fetch_artist", side_effect=counting):
            code = self.run_bulk([SEED])
        self.assertEqual((code, calls), (0, []))
        self.assertEqual(
            self.out.getvalue().splitlines(),
            ["0 sure, 0 review, 0 no match, 0 held, 0 failed, 1 skipped"],
        )

    def test_retry_failed_reaches_fetch_artist(self) -> None:
        with mock.patch.object(
            ln_artist, "fetch_artist", side_effect=settle_artist
        ) as fetch:
            self.run_bulk([SEED], retry_failed=True)
        self.assertEqual(fetch.call_args.kwargs, {"retry_failed": True})

    def test_a_failure_exits_1(self) -> None:
        failed = Outcome("k", "Marigold Static", "failed", "timed out")
        with mock.patch.object(ln_artist, "fetch_artist", return_value=failed):
            self.assertEqual(self.run_bulk([SEED]), 1)
        self.assertIn("failed  Marigold Static  timed out", self.out.getvalue())

    def test_a_missing_albums_folder_exits_2_with_an_error_line(self) -> None:
        code = ln_run.bulk(
            self.ctx(), self.home / "nope", retry_failed=False, out=self.out,
            err=self.err, sleep=self.sleeps.append,
        )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertEqual(
            self.err.getvalue(), f"ERROR: {ln_run.MISSING_ALBUMS_MESSAGE}\n"
        )
        self.assertEqual(self.out.getvalue(), "")

    def test_unreadable_files_are_named_as_the_walk_meets_them(self) -> None:
        def walk(root: Path, *, on_skip: object) -> list[ArtistSeed]:
            assert callable(on_skip)
            on_skip("broken.mp3")
            return []

        with mock.patch.object(ln_run.ln_tags, "seeds_from_folder", side_effect=walk):
            code = ln_run.bulk(
                self.ctx(), self.albums, retry_failed=False, out=self.out,
                err=self.err, sleep=self.sleeps.append,
            )  # fmt: skip
        self.assertEqual(code, 0)
        self.assertIn("unreadable broken.mp3", self.out.getvalue())
        self.assertNotIn("skipped broken.mp3", self.out.getvalue())

    def test_a_lock_held_the_whole_wait_exits_2(self) -> None:
        self.hold_lock()
        with mock.patch.object(ln_artist, "fetch_artist") as fetch:
            code = self.run_bulk([SEED])
        self.assertEqual(code, 2)
        fetch.assert_not_called()
        self.assertEqual(self.sleeps, [1.0] * int(ln_run.BULK_LOCK_WAIT_S))
        self.assertEqual(self.err.getvalue(), f"ERROR: {ln_run.LOCK_HELD_MESSAGE}\n")
        self.assertEqual(self.out.getvalue(), "")

    def test_a_lock_freed_during_the_wait_lets_the_run_proceed(self) -> None:
        lock = self.hold_lock()

        def release_on_third(seconds: float) -> None:
            self.sleeps.append(seconds)
            if len(self.sleeps) == 3:
                lock.release()

        with mock.patch.object(ln_artist, "fetch_artist", side_effect=settle_artist):
            with mock.patch.object(
                ln_run.ln_tags, "seeds_from_folder", return_value=[SEED]
            ):
                code = ln_run.bulk(
                    self.ctx(), self.albums, retry_failed=False, out=self.out,
                    err=self.err, sleep=release_on_third,
                )  # fmt: skip
        self.assertEqual((code, len(self.sleeps)), (0, 3))

    def test_the_lock_is_released_afterwards(self) -> None:
        with mock.patch.object(ln_artist, "fetch_artist", side_effect=settle_artist):
            self.run_bulk([SEED])
        lock = run_lock.acquire(self.paths.lock)
        self.assertIsNotNone(lock)
        assert lock is not None
        lock.release()


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
