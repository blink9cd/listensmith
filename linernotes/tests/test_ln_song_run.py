"""Tests for song notes' triggers: new store rows, the tags walk, a watch pass, `bulk`."""

from __future__ import annotations

import io
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_album
import ln_artist
import ln_cache
import ln_cover
import ln_run
import ln_song
import ln_song_cache
import ln_store_read
import ln_tags
from _ln_cases import NOW, PLAY_1, PLAY_2, RunCase, catalog_listen
from ln_types import (
    AlbumRequest,
    ArtistSeed,
    Context,
    CoverRequest,
    Outcome,
    SongRequest,
)
from mutagen.id3 import ID3, TALB, TIT2, TPE1

ARTIST = "Marigold Static"
SEED = ArtistSeed(ARTIST, frozenset({"Night Transit"}))
SONG = ln_song.song_request(ARTIST, "Quiet Engines", "Night Transit")


def tagged(path: Path, title: str | None, album: str = "Night Transit") -> None:
    """An empty file at `path` carrying ID3 tags only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    frames = ID3()
    frames.add(TPE1(encoding=3, text=[ARTIST]))
    frames.add(TALB(encoding=3, text=[album]))
    if title is not None:
        frames.add(TIT2(encoding=3, text=[title]))
    frames.save(path)


class Recorder:
    """Stand-ins for the four fetches, logging each call in order."""

    def __init__(self, song_state: str = "sure") -> None:
        self.calls: list[str] = []
        self.songs: list[SongRequest] = []
        self.options: list[dict[str, bool]] = []
        self.song_state = song_state

    def artist(self, ctx: Context, seed: ArtistSeed, **kw: bool) -> Outcome:
        self.calls.append("artist")
        return Outcome("k", seed.name, "sure", "found")

    def cover(self, ctx: Context, cover: CoverRequest, **kw: bool) -> Outcome:
        self.calls.append("cover")
        return Outcome(cover.key, "x", "held", "x.jpg")

    def album(self, ctx: Context, album: AlbumRequest, **kw: object) -> Outcome:
        self.calls.append("album")
        return Outcome(album.key, "x", "sure", "noted")

    def song(self, ctx: Context, song: SongRequest, **kw: bool) -> Outcome:
        self.calls.append("song")
        self.songs.append(song)
        self.options.append(kw)
        label = ln_song.song_label(song.artist, song.title)
        return Outcome(song.key, label, self.song_state, "credited")

    def patches(self) -> list[mock._patch[mock.MagicMock]]:
        return [
            mock.patch.object(ln_artist, "fetch_artist", side_effect=self.artist),
            mock.patch.object(ln_cover, "fetch_cover", side_effect=self.cover),
            mock.patch.object(ln_album, "fetch_album", side_effect=self.album),
            mock.patch.object(ln_song, "fetch_song", side_effect=self.song),
        ]


def walk(
    root: Path,
    *,
    on_skip: Callable[[str], None],
    on_song: Callable[[SongRequest], None],
) -> list[ArtistSeed]:
    """A stand-in for the tags walk that meets one artist and one song."""
    on_song(SONG)
    return [SEED]


def unlistable(root: Path, **callbacks: Callable[..., None]) -> list[ArtistSeed]:
    """A stand-in for the tags walk that meets a song, then a folder it cannot list."""
    callbacks["on_song"](SONG)
    raise PermissionError("invented")


class SongRunCase(RunCase):
    def watch(self, recorder: Recorder) -> list[Outcome]:
        for patch in recorder.patches():
            self.enterContext(patch)
        return ln_run.watch_pass(self.ctx(), out=self.out)

    def bulk(self, recorder: Recorder, *, retry_failed: bool = False) -> int:
        for patch in recorder.patches():
            self.enterContext(patch)
        albums = self.home / "Albums"
        albums.mkdir(exist_ok=True)
        self.enterContext(
            mock.patch.object(ln_run.ln_tags, "seeds_from_folder", side_effect=walk)
        )
        return ln_run.bulk(
            self.ctx(), albums, retry_failed=retry_failed, out=self.out,
            err=io.StringIO(), sleep=lambda _: None,
        )  # fmt: skip


class NewRowsSongTest(SongRunCase):
    def test_each_song_heard_is_asked_for_once(self) -> None:
        self.make_store(
            catalog_listen(PLAY_1, ARTIST, "1700000001"),
            catalog_listen(PLAY_2, "MARIGOLD STATIC", "1700000002"),
        )
        rows = ln_store_read.read_new(self.paths.store_db, 0)
        self.assertEqual(rows.songs, [SONG])

    def test_a_listen_without_an_album_asks_with_none(self) -> None:
        listen = catalog_listen(PLAY_1, ARTIST, "1700000001")
        metadata = listen["track_metadata"]
        assert isinstance(metadata, dict)
        del metadata["release_name"]
        self.make_store(listen)
        rows = ln_store_read.read_new(self.paths.store_db, 0)
        self.assertEqual(
            rows.songs, [ln_song.song_request(ARTIST, "Quiet Engines", None)]
        )

    def test_a_store_row_without_a_title_asks_for_no_song(self) -> None:
        # The store refuses an empty title on ingest; a row damaged after it is read
        # defensively, as any store row is.
        self.make_store(catalog_listen(PLAY_1, ARTIST, "1700000001"))
        with closing(sqlite3.connect(self.paths.store_db)) as conn, conn:
            conn.execute("UPDATE listens SET track_name = ''")
        rows = ln_store_read.read_new(self.paths.store_db, 0)
        self.assertEqual(rows.songs, [])


class TagsSongTest(SongRunCase):
    def test_each_titled_track_is_a_song_of_its_album(self) -> None:
        root = self.home / "Albums"
        tagged(root / ARTIST / "Night Transit" / "01.mp3", "Quiet Engines")
        tagged(root / ARTIST / "Night Transit" / "02.mp3", None)
        tagged(root / ARTIST / "Night Transit" / "03.mp3", "Quiet Engines")
        (root / ARTIST / "Night Transit" / "04.mp3").write_bytes(b"not audio")
        songs = ln_tags.SongSet()
        ln_tags.seeds_from_folder(root, on_skip=lambda _name: None, on_song=songs.add)
        self.assertEqual(songs.sorted(), [SONG])
        track = ln_tags.read_track(root / ARTIST / "Night Transit" / "01.mp3")
        assert track is not None
        self.assertEqual(track.title, "Quiet Engines")

    def test_bulk_reads_each_file_s_tags_once(self) -> None:
        root = self.home / "Albums"
        tagged(root / ARTIST / "Night Transit" / "01.mp3", "Quiet Engines")
        tagged(root / ARTIST / "Night Transit" / "02.mp3", "Lamplight")
        recorder = Recorder()
        for patch in recorder.patches():
            self.enterContext(patch)
        with mock.patch.object(ln_tags, "read_track", wraps=ln_tags.read_track) as read:
            ln_run.bulk(
                self.ctx(), root, retry_failed=False, out=self.out,
                err=io.StringIO(), sleep=lambda _: None,
            )  # fmt: skip
        self.assertEqual(read.call_count, 2)
        self.assertEqual(
            {song.title for song in recorder.songs}, {"Quiet Engines", "Lamplight"}
        )


class WatchSongTest(SongRunCase):
    def test_a_new_song_is_fetched_last(self) -> None:
        self.make_store(catalog_listen(PLAY_1, ARTIST, "1700000001"))
        recorder = Recorder()
        self.watch(recorder)
        self.assertEqual(recorder.calls, ["artist", "cover", "album", "song"])
        self.assertIn(f"sure  {ARTIST} / Quiet Engines  credited", self.out.getvalue())

    def test_a_due_failed_song_is_retried_from_its_row(self) -> None:
        ln_song_cache.mark_song_failed(
            self.cache, key=SONG.key, artist=ARTIST, title=SONG.title,
            album=SONG.album, reason="x", now=NOW - 2 * ln_cache.RETRY_FIRST_S,
        )  # fmt: skip
        recorder = Recorder()
        self.watch(recorder)
        self.assertEqual(recorder.songs, [SONG])

    def test_a_song_fetch_that_raises_is_recorded_as_failed(self) -> None:
        self.make_store(catalog_listen(PLAY_1, ARTIST, "1700000001"))
        recorder = Recorder()
        for patch in recorder.patches()[:3]:
            self.enterContext(patch)
        self.enterContext(
            mock.patch.object(ln_song, "fetch_song", side_effect=KeyError("x"))
        )
        outcomes = ln_run.watch_pass(self.ctx(), out=self.out)
        self.assertEqual(
            (outcomes[-1].state, outcomes[-1].label),
            ("failed", f"{ARTIST} / Quiet Engines"),
        )
        row = ln_song_cache.song_row(self.cache, SONG.key)
        assert row is not None
        self.assertEqual((row["state"], row["reason"]), ("failed", "KeyError"))


class BulkSongTest(SongRunCase):
    def test_the_folder_s_songs_follow_the_albums(self) -> None:
        recorder = Recorder()
        self.assertEqual(self.bulk(recorder), 0)
        self.assertEqual(recorder.calls, ["artist", "album", "song"])
        self.assertEqual(recorder.options, [{"retry_failed": False}])
        self.assertEqual(
            self.out.getvalue().splitlines()[-1],
            "songs: 1 sure, 0 review, 0 no match, 0 failed, 0 skipped",
        )

    def test_retry_failed_reaches_the_song_fetch(self) -> None:
        recorder = Recorder()
        self.bulk(recorder, retry_failed=True)
        self.assertEqual(recorder.options, [{"retry_failed": True}])

    def test_a_failed_song_exits_1(self) -> None:
        self.assertEqual(self.bulk(Recorder("failed")), 1)

    def test_a_folder_the_song_walk_cannot_list_exits_2(self) -> None:
        recorder = Recorder()
        for patch in recorder.patches():
            self.enterContext(patch)
        albums = self.home / "Albums"
        albums.mkdir()
        err = io.StringIO()
        with mock.patch.object(
            ln_run.ln_tags, "seeds_from_folder", side_effect=unlistable
        ):
            code = ln_run.bulk(
                self.ctx(), albums, retry_failed=False, out=self.out, err=err,
                sleep=lambda _: None,
            )  # fmt: skip
        self.assertEqual(code, 2)
        self.assertIn(ln_run.UNLISTABLE_ALBUMS_MESSAGE, err.getvalue())
        self.assertEqual(recorder.calls, [])
