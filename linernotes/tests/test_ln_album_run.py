"""Tests for album notes' triggers: new store rows, a watch pass, its retries, and `bulk`."""

from __future__ import annotations

import io
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_album
import ln_album_cache
import ln_artist
import ln_cache
import ln_cover
import ln_names
import ln_run
import ln_store_read
from _ln_cases import NOW, PLAY_1, PLAY_2, RunCase, catalog_listen
from ln_types import (
    AlbumRequest,
    ArtistSeed,
    Context,
    CoverRequest,
    Outcome,
    ReleaseGroup,
)

import run_lock

#: An invented artist and the albums the listener holds of it.
ARTIST = "Marigold Static"
SEED = ArtistSeed(ARTIST, frozenset({"Night Transit", "Low Tide"}))


def request(album: str, artist: str = ARTIST) -> AlbumRequest:
    return AlbumRequest(ln_names.album_cover_key(artist, album), artist, album)


class Recorder:
    """Stand-ins for the three fetches, logging each call in order."""

    def __init__(self, album_state: str = "sure") -> None:
        self.calls: list[str] = []
        self.requests: list[AlbumRequest] = []
        self.memos: list[int] = []
        self.options: list[dict[str, bool]] = []
        self.album_state = album_state

    def artist(self, ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
        self.calls.append(f"artist {seed.name}")
        return Outcome("k", seed.name, "sure", "found")

    def cover(self, ctx: Context, cover: CoverRequest, **kw: bool) -> Outcome:
        self.calls.append("cover")
        return Outcome(cover.key, "x", "held", "x.jpg")

    def album(
        self,
        ctx: Context,
        album: AlbumRequest,
        *,
        groups: dict[str, list[ReleaseGroup]],
        **kw: bool,
    ) -> Outcome:
        self.calls.append(f"album {album.album}")
        self.requests.append(album)
        self.memos.append(id(groups))
        self.options.append(kw)
        label = ln_album.album_label(album.artist, album.album)
        return Outcome(album.key, label, self.album_state, "noted")

    def patches(self) -> list[mock._patch[mock.MagicMock]]:
        return [
            mock.patch.object(ln_artist, "fetch_artist", side_effect=self.artist),
            mock.patch.object(ln_cover, "fetch_cover", side_effect=self.cover),
            mock.patch.object(ln_album, "fetch_album", side_effect=self.album),
        ]


class AlbumRunCase(RunCase):
    def run_with(self, recorder: Recorder, action: str) -> int:
        for patch in recorder.patches():
            self.enterContext(patch)
        if action == "watch":
            ln_run.watch_pass(self.ctx(), out=self.out)
            return 0
        return self.bulk([SEED], retry_failed=action == "retry")

    def bulk(self, seeds: list[ArtistSeed], *, retry_failed: bool) -> int:
        albums = self.home / "Albums"
        albums.mkdir(exist_ok=True)
        with mock.patch.object(ln_run.ln_tags, "seeds_from_folder", return_value=seeds):
            return ln_run.bulk(
                self.ctx(), albums, retry_failed=retry_failed, out=self.out,
                err=io.StringIO(), sleep=lambda _: None,
            )  # fmt: skip


class NewRowsAlbumTest(AlbumRunCase):
    def test_each_album_heard_is_asked_for_once_catalog_listens_included(self) -> None:
        self.make_store(
            catalog_listen(PLAY_1, ARTIST, "1700000001"),
            catalog_listen(PLAY_2, "MARIGOLD STATIC", "1700000002"),
        )
        rows = ln_store_read.read_new(self.paths.store_db, 0)
        self.assertEqual(rows.albums, [request("Night Transit")])

    def test_no_store_asks_for_no_album(self) -> None:
        self.assertEqual(ln_store_read.read_new(self.paths.store_db, 0).albums, [])


class WatchAlbumTest(AlbumRunCase):
    def test_a_new_album_is_fetched_after_its_artist_and_cover(self) -> None:
        self.make_store(catalog_listen(PLAY_1, ARTIST, "1700000001"))
        recorder = Recorder()
        self.run_with(recorder, "watch")
        self.assertEqual(
            recorder.calls, [f"artist {ARTIST}", "cover", "album Night Transit"]
        )
        self.assertIn(f"sure  {ARTIST} / Night Transit  noted", self.out.getvalue())

    def test_a_due_failed_album_is_retried_from_its_row(self) -> None:
        wanted = request("Low Tide")
        ln_album_cache.mark_album_failed(
            self.cache, key=wanted.key, artist=ARTIST, album="Low Tide", reason="x",
            now=NOW - 2 * ln_cache.RETRY_FIRST_S,
        )  # fmt: skip
        recorder = Recorder()
        self.run_with(recorder, "watch")
        self.assertEqual(recorder.requests, [wanted])

    def test_an_album_failure_not_yet_due_is_left_alone(self) -> None:
        wanted = request("Low Tide")
        ln_album_cache.mark_album_failed(
            self.cache, key=wanted.key, artist=ARTIST, album="Low Tide", reason="x",
            now=NOW,
        )  # fmt: skip
        recorder = Recorder()
        self.run_with(recorder, "watch")
        self.assertEqual(recorder.requests, [])

    def test_an_album_fetch_that_raises_is_recorded_as_failed(self) -> None:
        self.make_store(catalog_listen(PLAY_1, ARTIST, "1700000001"))
        recorder = Recorder()
        for patch in recorder.patches()[:2]:
            self.enterContext(patch)
        self.enterContext(
            mock.patch.object(ln_album, "fetch_album", side_effect=KeyError("x"))
        )
        outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        (album,) = [o for o in outcomes if o.key == request("Night Transit").key]
        self.assertEqual(
            (album.state, album.label), ("failed", f"{ARTIST} / Night Transit")
        )
        row = ln_album_cache.album_row(self.cache, request("Night Transit").key)
        assert row is not None
        self.assertEqual((row["state"], row["reason"]), ("failed", "KeyError"))


class BulkAlbumTest(AlbumRunCase):
    def test_every_album_of_the_folder_follows_the_artists(self) -> None:
        recorder = Recorder()
        self.assertEqual(self.run_with(recorder, "bulk"), 0)
        self.assertEqual(
            recorder.calls,
            [f"artist {ARTIST}", "album Low Tide", "album Night Transit"],
        )
        self.assertEqual(len(set(recorder.memos)), 1)
        self.assertEqual(recorder.options, [{"retry_failed": False}] * 2)
        self.assertEqual(
            self.out.getvalue().splitlines()[-3:-1],
            [
                "1 sure, 0 review, 0 no match, 0 held, 0 failed, 0 skipped",
                "albums: 2 sure, 0 review, 0 no match, 0 failed, 0 skipped",
            ],
        )

    def test_retry_failed_reaches_the_album_fetch(self) -> None:
        recorder = Recorder()
        self.run_with(recorder, "retry")
        self.assertEqual(recorder.options, [{"retry_failed": True}] * 2)

    def test_a_failed_album_exits_1(self) -> None:
        self.assertEqual(self.run_with(Recorder("failed"), "bulk"), 1)

    def test_skipped_albums_print_no_line(self) -> None:
        self.run_with(Recorder("skipped"), "bulk")
        self.assertNotIn("Low Tide", self.out.getvalue())
        self.assertIn(
            "albums: 0 sure, 0 review, 0 no match, 0 failed, 2 skipped",
            self.out.getvalue(),
        )


class BulkLockTest(AlbumRunCase):
    """A long bulk run lets go of the run lock between batches of notes."""

    def test_the_lock_is_free_between_batches_and_held_within_them(self) -> None:
        batch = ln_run.NOTES_BATCH
        names = frozenset(f"Album {n:03}" for n in range(2 * batch + 1))
        recorder = Recorder()
        held: list[bool] = []
        gaps: list[tuple[float, bool]] = []

        def album(ctx: Context, wanted: AlbumRequest, **kw: object) -> Outcome:
            held.append(run_lock.is_held(self.paths.lock))
            return Outcome(wanted.key, wanted.album, "sure", "noted")

        def sleep(seconds: float) -> None:
            gaps.append((seconds, run_lock.is_held(self.paths.lock)))

        for patch in recorder.patches()[:2]:
            self.enterContext(patch)
        self.enterContext(mock.patch.object(ln_album, "fetch_album", side_effect=album))
        albums = self.home / "Albums"
        albums.mkdir()
        seeds = [ArtistSeed(ARTIST, names)]
        with mock.patch.object(ln_run.ln_tags, "seeds_from_folder", return_value=seeds):
            code = ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out,
                err=io.StringIO(), sleep=sleep,
            )  # fmt: skip
        self.assertEqual(code, 0)
        self.assertEqual(len(held), 2 * batch + 1)
        self.assertTrue(all(held))
        self.assertEqual(gaps, [(ln_run.BATCH_GAP_S, False)] * 2)

    def test_a_lock_kept_past_the_wait_between_batches_ends_the_run(self) -> None:
        batch = ln_run.NOTES_BATCH
        names = frozenset(f"Album {n:03}" for n in range(batch + 1))
        recorder = Recorder()
        for patch in recorder.patches():
            self.enterContext(patch)
        takes = iter([True, True])

        def take(path: object, sleep: object) -> run_lock.Lock | None:
            return run_lock.acquire(self.paths.lock) if next(takes, False) else None

        self.enterContext(mock.patch.object(ln_run, "_take_lock", side_effect=take))
        err = io.StringIO()
        albums = self.home / "Albums"
        albums.mkdir()
        seeds = [ArtistSeed(ARTIST, names)]
        with mock.patch.object(ln_run.ln_tags, "seeds_from_folder", return_value=seeds):
            code = ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out, err=err,
                sleep=lambda _: None,
            )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertEqual(len(recorder.requests), batch)
        self.assertEqual(err.getvalue(), f"ERROR: {ln_run.LOCK_LOST_MESSAGE}\n")
