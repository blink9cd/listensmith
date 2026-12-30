"""Tests for rl_recent: the cover wall's album keys, the newest listen, and each cover."""

from __future__ import annotations

import sqlite3
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_overrides
import ln_paths
import rl_recent
import rl_tags
import store_db
from ln_store_read import RecentAlbum
from rl_types import Art


ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
PNG = Art(_rl_fixtures.tiny_png(), "image/png")
#: An invented catalog ID, digits only as linernotes' cover key wants.
CATALOG_ID = "1700000123"
#: An invented time a held cover was fetched.
NOW = 1793000000
#: How long before the fake clock's time the newest invented listen was heard.
AGO_S = 720
#: The bound on every wait for a test thread, so a broken bound fails rather than hangs.
_WAIT_S = 5.0
#: An invented home-network peer, from the RFC 5737 documentation block.
PEER = "192.0.2.1"


def album(index: int = 0, **changes: Any) -> RecentAlbum:
    """An invented recent album, distinct per `index`, heard `AGO_S` before the clock."""
    fields: dict[str, Any] = {
        "artist": ARTIST,
        "album": f"{ALBUM} {index}",
        "catalog_id": None,
        "file_path": None,
        "last_listened_at": int(_rl_fixtures.CLOCK_START) - AGO_S - index,
        "last_title": f"{TITLE} {index}",
        **changes,
    }
    return RecentAlbum(**fields)


class RecentCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.folder = self.root / ARTIST / ALBUM
        self.folder.mkdir(parents=True)
        self.paths = ln_paths.paths_for(self.home)
        self.albums: Sequence[RecentAlbum] = ()
        self.limits: list[int] = []
        self.error: Exception | None = None
        self.problems: list[str] = []
        self.counter = 0
        self.clock = _rl_fixtures.FakeClock()
        self.table = rl_recent.RecentTable(
            read=self.read,
            roots=[self.root],
            ln_paths=self.paths,
            clock=self.clock,
            mint=self.mint,
            on_problem=self.problems.append,
        )

    def read(self, limit: int) -> Sequence[RecentAlbum]:
        self.limits.append(limit)
        if self.error is not None:
            raise self.error
        return self.albums

    def mint(self) -> str:
        self.counter += 1
        return f"k_{self.counter:016x}"

    def keys(self) -> list[str]:
        return [entry["key"] for entry in self.table.refresh()["albums"]]

    def mp3(self, name: str = "01", *, art: Art | None = None) -> Path:
        """An invented MP3 in the album folder, with `art` embedded when given."""
        return _rl_fixtures.make_mp3(
            self.folder / f"{name}.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            pictures=() if art is None else (art,),
        )

    def hold_cover(self, key: str, data: bytes) -> None:
        """A held cover in a linernotes cache built through linernotes' own modules."""
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.img").write_bytes(data)
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.img")
        finally:
            conn.close()

    def cover_of(self, entry: RecentAlbum) -> Art | None:
        self.albums = (entry,)
        (key,) = self.keys()
        return self.table.cover(key, peer=PEER)


class IdentityTest(unittest.TestCase):
    def test_a_file_names_its_folder_and_album(self) -> None:
        entry = album(file_path="/invented/Music/Almanac/01.mp3", catalog_id=CATALOG_ID)
        self.assertEqual(
            rl_recent.album_identity(entry),
            ("file", "/invented/Music/Almanac", f"{ALBUM} 0"),
        )

    def test_compilation_tracks_in_one_folder_share_an_identity(self) -> None:
        first = album(
            artist="Band A",
            album="Holiday Compilation",
            file_path="/invented/Music/Comp/01.mp3",
        )
        second = album(
            artist="Band B",
            album="Holiday Compilation",
            file_path="/invented/Music/Comp/02.mp3",
        )
        self.assertEqual(
            rl_recent.album_identity(first), rl_recent.album_identity(second)
        )

    def test_a_catalog_listen_names_its_catalog_id(self) -> None:
        entry = album(catalog_id=CATALOG_ID)
        self.assertEqual(rl_recent.album_identity(entry), ("catalog", CATALOG_ID))

    def test_apple_music_catalog_provider_uses_catalog_id(self) -> None:
        entry = album(catalog_id=CATALOG_ID, catalog_provider="apple_music")
        self.assertEqual(rl_recent.album_identity(entry), ("catalog", CATALOG_ID))

    def test_non_apple_provider_groups_by_normalized_artist_and_album(self) -> None:
        first = album(
            artist=" The Band ",
            album="My Album",
            catalog_id="sp1",
            catalog_provider="spotify",
        )
        second = album(
            artist="the band",
            album="MY ALBUM",
            catalog_id="sp2",
            catalog_provider="spotify",
        )
        self.assertEqual(
            rl_recent.album_identity(first), rl_recent.album_identity(second)
        )
        self.assertEqual(rl_recent.album_identity(first)[0], "names")

    def test_else_the_artist_and_album(self) -> None:
        self.assertEqual(
            rl_recent.album_identity(album()),
            ("names", ln_names.name_key(ARTIST), ln_names.name_key(f"{ALBUM} 0")),
        )


class RefreshTest(RecentCase):
    def test_keys_come_newest_first_with_the_last_listen(self) -> None:
        self.albums = (album(0), album(1))
        self.assertEqual(
            self.table.refresh(),
            {
                "albums": [
                    {"key": "k_0000000000000002"},
                    {"key": "k_0000000000000001"},
                ],
                "last": {"title": f"{TITLE} 0", "artist": ARTIST, "ago_seconds": AGO_S},
            },
        )

    def test_non_music_media_type_is_emitted_on_albums_last_and_tracks(self) -> None:
        pod_album = album(0, media_type="podcast")
        music_album = album(1, media_type="music")
        pod_track = rl_recent.RecentTrack(
            title="Episode 1",
            artist="Host",
            album="Show",
            listened_at=int(_rl_fixtures.CLOCK_START) - AGO_S,
            media_type="podcast",
        )
        music_track = rl_recent.RecentTrack(
            title="Song 1",
            artist=ARTIST,
            album=ALBUM,
            listened_at=int(_rl_fixtures.CLOCK_START) - AGO_S - 10,
            media_type="music",
        )
        table = rl_recent.RecentTable(
            read=lambda _limit: (pod_album, music_album),
            read_tracks=lambda _limit: (pod_track, music_track),
            roots=[self.root],
            ln_paths=self.paths,
            clock=self.clock,
            mint=self.mint,
        )
        body = table.refresh()
        self.assertEqual(
            body["albums"],
            [
                {"key": "k_0000000000000002", "media_type": "podcast"},
                {"key": "k_0000000000000001"},
            ],
        )
        self.assertEqual(body["last"]["media_type"], "podcast")
        self.assertEqual(body["tracks"][0]["media_type"], "podcast")
        self.assertNotIn("media_type", body["tracks"][1])

    def test_the_read_asks_for_recent_max(self) -> None:
        self.keys()
        self.assertEqual(self.limits, [rl_recent.RECENT_MAX])

    def test_the_same_album_keeps_its_key(self) -> None:
        self.albums = (album(0), album(1))
        first = self.keys()
        self.albums = (album(2), album(1), album(0))
        second = self.keys()
        self.assertEqual(second[1:], [first[1], first[0]])
        self.assertNotIn(second[0], first)

    def test_another_track_of_a_file_album_keeps_its_key(self) -> None:
        self.albums = (album(file_path=str(self.folder / "01.mp3")),)
        first = self.keys()
        self.albums = (album(file_path=str(self.folder / "02.mp3")),)
        self.assertEqual(self.keys(), first)

    def test_a_minted_key_already_held_is_minted_again(self) -> None:
        self.albums = (album(0),)
        (held,) = self.keys()
        self.counter = 0  # the next mint repeats the held key once
        self.albums = (album(1), album(0))
        self.assertEqual(self.keys(), ["k_0000000000000002", held])

    def test_two_albums_sharing_a_catalog_id_list_one_key(self) -> None:
        self.albums = (album(0, catalog_id=CATALOG_ID), album(1, catalog_id=CATALOG_ID))
        self.assertEqual(self.keys(), ["k_0000000000000001"])
        self.assertEqual(self.table.get("k_0000000000000001"), self.albums[0])

    def test_two_albums_in_one_folder_get_two_keys(self) -> None:
        path = str(self.folder / "01.mp3")
        self.albums = (album(0, file_path=path), album(1, file_path=path))
        keys = self.keys()
        self.assertEqual(len(set(keys)), 2)

    def test_at_most_recent_max_albums(self) -> None:
        self.albums = tuple(album(index) for index in range(rl_recent.RECENT_MAX + 4))
        self.assertEqual(len(self.keys()), rl_recent.RECENT_MAX)

    def test_albums_past_recent_max_drop_their_keys(self) -> None:
        count = rl_recent.RECENT_MAX
        self.albums = tuple(album(index) for index in range(count))
        old = self.keys()
        self.albums = tuple(album(count + index) for index in range(count))
        self.keys()
        self.assertIsNone(self.table.get(old[0]))
        self.assertIsNone(self.table.get(old[-1]))

    def test_no_listen_has_no_last(self) -> None:
        self.assertEqual(self.table.refresh(), {"albums": []})

    def test_a_listen_from_the_future_was_heard_zero_seconds_ago(self) -> None:
        self.albums = (album(last_listened_at=int(self.clock()) + 60),)
        self.assertEqual(self.table.refresh()["last"]["ago_seconds"], 0)

    def test_a_refusing_store_answers_no_albums(self) -> None:
        for error in (
            sqlite3.OperationalError("database is locked"),
            store_db.StoreError("invented schema mismatch"),
            PermissionError(13, "invented"),
        ):
            with self.subTest(error=type(error).__name__):
                self.error, self.albums = None, (album(),)
                held = self.keys()
                self.error = error
                self.assertEqual(self.table.refresh(), {"albums": []})
                self.assertEqual(self.problems[-1], type(error).__name__)
                self.assertIsNotNone(self.table.get(held[0]))


class CoverTest(RecentCase):
    def test_an_unknown_key_has_no_cover(self) -> None:
        self.assertIsNone(self.table.cover("k_ffffffffffffffff", peer=PEER))

    def test_the_embedded_picture_wins(self) -> None:
        (self.folder / "cover.png").write_bytes(PNG.data)
        audio = self.mp3(art=JPEG)
        self.assertEqual(self.cover_of(album(file_path=str(audio))), JPEG)

    def test_then_the_folder_cover(self) -> None:
        (self.folder / "cover.png").write_bytes(PNG.data)
        self.assertEqual(self.cover_of(album(file_path=str(self.mp3()))), PNG)

    def test_a_file_with_no_art_has_none(self) -> None:
        self.hold_cover(ln_names.catalog_cover_key(CATALOG_ID), PNG.data)
        entry = album(file_path=str(self.mp3()), catalog_id=CATALOG_ID)
        self.assertIsNone(self.cover_of(entry))

    def test_a_catalog_listen_takes_linernotes_cover(self) -> None:
        self.hold_cover(ln_names.catalog_cover_key(CATALOG_ID), PNG.data)
        self.assertEqual(self.cover_of(album(catalog_id=CATALOG_ID)), PNG)

    def test_non_apple_cover_lookup_passes_catalog_provider(self) -> None:
        webp = Art(
            b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00",
            "image/webp",
        )
        self.hold_cover(ln_names.catalog_cover_key("sp999", "spotify"), webp.data)
        entry = album(catalog_id="sp999", catalog_provider="spotify")
        self.assertEqual(self.cover_of(entry), webp)

    def test_a_named_album_takes_linernotes_cover_by_names(self) -> None:
        entry = album()
        self.hold_cover(ln_names.album_cover_key(ARTIST, entry.album), JPEG.data)
        self.assertEqual(self.cover_of(entry), JPEG)

    def test_a_file_outside_the_roots_is_never_read(self) -> None:
        outside = self.home / "Elsewhere"
        outside.mkdir()
        audio = _rl_fixtures.make_mp3(
            outside / "01.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            pictures=(JPEG,),
        )
        (outside / "cover.jpg").write_bytes(JPEG.data)
        with mock.patch.object(rl_tags, "read_tags", wraps=rl_tags.read_tags) as read:
            self.assertIsNone(self.cover_of(album(file_path=str(audio))))
        read.assert_not_called()

    def test_a_tag_problem_is_named_by_class(self) -> None:
        audio = self.folder / "01.mp3"
        audio.write_bytes(b"invented, not an mp3")
        self.assertIsNone(self.cover_of(album(file_path=str(audio))))
        self.assertTrue(self.problems)
        for problem in self.problems:
            self.assertNotIn(str(self.home), problem)

    def test_a_refusing_linernotes_is_named_by_class(self) -> None:
        with mock.patch.object(
            rl_recent.rl_art,
            "art_for",
            side_effect=ln_overrides.OverrideError("invented"),
        ):
            self.assertIsNone(self.cover_of(album(catalog_id=CATALOG_ID)))
        self.assertEqual(self.problems, ["OverrideError"])

    def test_the_cover_reads_the_album_s_newest_file(self) -> None:
        first = self.mp3("01")
        self.albums = (album(file_path=str(first)),)
        (key,) = self.keys()
        second = self.mp3("02", art=PNG)
        self.albums = (album(file_path=str(second)),)
        self.assertEqual(self.keys(), [key])
        self.assertEqual(self.table.cover(key, peer=PEER), PNG)


class CoverBoundTest(RecentCase):
    """At most `COVER_READS_MAX` cover reads at once; one more waits briefly, then is refused."""

    def setUp(self) -> None:
        super().setUp()
        self.albums = (album(file_path=str(self.mp3(art=JPEG))),)
        (self.key,) = self.keys()
        self.started = threading.Semaphore(0)
        self.release = threading.Event()
        self.real_read = rl_tags.read_tags

    def held_read(self, path: Path) -> rl_tags.FileTags:
        """A tag read that signals it started, then waits for the test to release it."""
        self.started.release()
        self.release.wait(timeout=_WAIT_S)
        return self.real_read(path)

    def start_held_reads(self) -> list[threading.Thread]:
        """`COVER_READS_MAX` cover reads, each inside its slot and held there."""
        threads = [
            threading.Thread(
                target=self.table.cover,
                args=(self.key,),
                kwargs={"peer": f"192.0.2.{index + 10}"},
            )
            for index in range(rl_recent.COVER_READS_MAX)
        ]
        for thread in threads:
            thread.start()
        for _ in threads:
            self.assertTrue(self.started.acquire(timeout=_WAIT_S))
        return threads

    def test_a_read_past_the_bound_is_refused_after_the_wait(self) -> None:
        with (
            mock.patch.object(rl_tags, "read_tags", side_effect=self.held_read),
            mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05),
        ):
            threads = self.start_held_reads()
            try:
                with self.assertRaises(rl_recent.CoversBusy):
                    self.table.cover(self.key, peer=PEER)
            finally:
                self.release.set()
                for thread in threads:
                    thread.join(timeout=_WAIT_S)
        self.assertEqual(self.table.cover(self.key, peer=PEER), JPEG)

    def test_a_slot_freed_within_the_wait_is_taken(self) -> None:
        with mock.patch.object(rl_tags, "read_tags", side_effect=self.held_read):
            threads = self.start_held_reads()
            timer = threading.Timer(0.05, self.release.set)
            timer.start()
            try:
                self.assertEqual(self.table.cover(self.key, peer=PEER), JPEG)
            finally:
                self.release.set()
                timer.join(timeout=_WAIT_S)
                for thread in threads:
                    thread.join(timeout=_WAIT_S)

    def test_a_failed_read_frees_its_slot(self) -> None:
        failing = mock.patch.object(
            rl_recent.rl_art, "art_for", side_effect=ln_overrides.OverrideError("x")
        )
        with failing:
            for _ in range(rl_recent.COVER_READS_MAX + 1):
                self.assertIsNone(self.table.cover(self.key, peer=PEER))
        with mock.patch.object(rl_recent, "COVER_WAIT_S", 0.0):
            self.assertEqual(self.table.cover(self.key, peer=PEER), JPEG)

    def test_an_unknown_key_takes_no_slot(self) -> None:
        with mock.patch.object(rl_tags, "read_tags", side_effect=self.held_read):
            threads = self.start_held_reads()
            try:
                self.assertIsNone(self.table.cover("k_ffffffffffffffff", peer=PEER))
            finally:
                self.release.set()
                for thread in threads:
                    thread.join(timeout=_WAIT_S)


class StoreReaderTest(unittest.TestCase):
    def test_it_reads_linernotes_recent_albums(self) -> None:
        paths = ln_paths.paths_for(Path("/invented/home"))
        with mock.patch.object(
            rl_recent.ln_read, "recent_albums", return_value=(album(),)
        ) as recent:
            self.assertEqual(rl_recent.store_reader(paths)(7), (album(),))
        recent.assert_called_once_with(paths, limit=7)

    def test_no_store_reads_as_no_albums(self) -> None:
        home = _rl_fixtures.temp_home(self)
        reader = rl_recent.store_reader(ln_paths.paths_for(home))
        self.assertEqual(tuple(reader(rl_recent.RECENT_MAX)), ())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
