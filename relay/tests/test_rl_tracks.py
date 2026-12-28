"""Tests for rl_tracks: identities, opaque keys, the LRU table and what a track resolves to."""

from __future__ import annotations

import re
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_paths
import ln_read
import rl_tracks
from rl_types import Art, Line, NowRecord, TimedLyrics, TrackInfo, UntimedLyrics


ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
PNG = Art(_rl_fixtures.tiny_png(), "image/png")
LRC = "[00:12.00]Lanterns low\n"
TIMED = TimedLyrics((Line(12000, "Lanterns low", ()),))
SUMMARY = "An invented band from an invented harbor town."
PAGE = "https://en.wikipedia.org/wiki/The_Paper_Lanterns_(invented)"
#: An invented time the artist was fetched.
NOW = 1793000000
#: The size of each held image in the art-budget test: three overflow a budget of two.
IMAGE_BYTES = 1000
#: An invented catalog ID, digits only.
CATALOG_ID = "1700000123"


def stream(index: int = 0, **changes: Any) -> NowRecord:
    """An invented stream record, distinct per `index`."""
    fields: dict[str, Any] = {
        "file_path": None,
        "title": f"{TITLE} {index}",
        **changes,
    }
    return _rl_fixtures.now_record(**fields)


class TracksCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.album = self.root / ARTIST / ALBUM
        self.album.mkdir(parents=True)
        self.paths = ln_paths.paths_for(self.home)
        self.problems: list[str] = []
        self.tracks = rl_tracks.Tracks(
            roots=[self.root], ln_paths=self.paths, on_problem=self.problems.append
        )

    def mp3(self, folder: Path | None = None, **tags: Any) -> Path:
        return _rl_fixtures.make_mp3(
            (folder or self.album) / "03 Harbor Lights at Noon.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            **tags,
        )

    def local(self, path: Path) -> NowRecord:
        return _rl_fixtures.now_record(file_path=str(path))

    def hold_artist(self, **fields: object) -> None:
        """A sure artist in linernotes' cache, written through its own cache API."""
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_artist(
                conn,
                key=ln_names.artist_key(ARTIST),
                name=ARTIST,
                state="sure",
                now=NOW,
                **fields,
            )
        finally:
            conn.close()

    def hold_cover(self, data: bytes) -> None:
        """A held stream cover by artist and album, through linernotes' cache API."""
        key = ln_names.album_cover_key(ARTIST, ALBUM)
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.img").write_bytes(data)
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.img")
        finally:
            conn.close()


#: A `const NAME = <expression>;` line in a page module.
_CONST_LINE = r"^(?:export )?const {name} = ([0-9 *]+);$"


def page_const(module: str, name: str) -> int:
    """The integer `name` is set to in `live/page/<module>`, a product of literals."""
    text = (_rl_fixtures.PROJECT / "live" / "page" / module).read_text(encoding="utf-8")
    found = re.findall(_CONST_LINE.format(name=name), text, flags=re.MULTILINE)
    if len(found) != 1:
        raise AssertionError(f"{module}: {len(found)} `const {name}` lines")
    product = 1
    for factor in found[0].split("*"):
        product *= int(factor)
    return product


class PageCapTest(unittest.TestCase):
    """The page's caches restate the table's size, so this holds them to it."""

    def test_the_stream_s_cache_holds_twice_the_table(self) -> None:
        self.assertEqual(page_const("stream.js", "CACHE_CAP"), 2 * rl_tracks.CAPACITY)

    def test_the_missing_art_cap_is_the_table(self) -> None:
        self.assertEqual(
            page_const("cover_view.js", "MISSING_ART_CAP"), rl_tracks.CAPACITY
        )

    def test_a_missing_const_line_is_named(self) -> None:
        with self.assertRaises(AssertionError) as caught:
            page_const("render.js", "NO_SUCH_CAP")
        self.assertIn("0 `const NO_SUCH_CAP` lines", str(caught.exception))


class IdentityTest(unittest.TestCase):
    def test_a_local_file_is_its_path(self) -> None:
        record = _rl_fixtures.now_record(file_path="/invented/03.mp3")
        self.assertEqual(rl_tracks.track_identity(record), ("file", "/invented/03.mp3"))

    def test_a_stream_is_its_catalog_id_and_names(self) -> None:
        record = stream(catalog_id=CATALOG_ID, title=TITLE)
        self.assertEqual(
            rl_tracks.track_identity(record),
            ("stream", "", CATALOG_ID, ARTIST, ALBUM, TITLE),
        )

    def test_a_stream_without_ids_uses_empty_text(self) -> None:
        record = stream(album=None, title=TITLE)
        self.assertEqual(
            rl_tracks.track_identity(record), ("stream", "", "", ARTIST, "", TITLE)
        )

    def test_streams_with_different_providers_have_distinct_identities(self) -> None:
        sp = stream(catalog_provider="spotify", catalog_id="id1", title=TITLE)
        yt = stream(catalog_provider="youtube_music", catalog_id="id1", title=TITLE)
        self.assertNotEqual(rl_tracks.track_identity(sp), rl_tracks.track_identity(yt))


class MintTest(unittest.TestCase):
    def test_the_default_key_is_unguessable(self) -> None:
        tracks = rl_tracks.Tracks(roots=[], ln_paths=ln_paths.paths_for(Path("/x")))
        keys = {tracks.mint() for _ in range(1000)}
        self.assertEqual(len(keys), 1000)
        for key in keys:
            self.assertEqual(len(key), 18)
            self.assertTrue(key.startswith("k_"))
            int(key[2:], 16)


class CacheTest(TracksCase):
    def test_one_key_per_identity(self) -> None:
        first = self.tracks.resolve(stream(1))
        again = self.tracks.resolve(stream(1, state="paused", position_s=99.0))
        other = self.tracks.resolve(stream(2))
        self.assertEqual(first.key, again.key)
        self.assertIs(first, again)
        self.assertNotEqual(first.key, other.key)
        self.assertIs(self.tracks.get(first.key), first)

    def test_an_unknown_key_is_none(self) -> None:
        self.assertIsNone(self.tracks.get("k_0000000000000000"))

    def test_the_65th_track_evicts_the_oldest(self) -> None:
        keys = [self.tracks.resolve(stream(i)).key for i in range(rl_tracks.CAPACITY)]
        self.assertTrue(all(self.tracks.get(key) for key in keys))
        newest = self.tracks.resolve(stream(rl_tracks.CAPACITY)).key
        self.assertIsNone(self.tracks.get(keys[0]))
        self.assertIsNotNone(self.tracks.get(keys[1]))
        self.assertIsNotNone(self.tracks.get(newest))
        self.assertNotEqual(self.tracks.resolve(stream(0)).key, keys[0])

    def test_a_resolve_hit_makes_the_track_newest(self) -> None:
        keys = [self.tracks.resolve(stream(i)).key for i in range(rl_tracks.CAPACITY)]
        self.tracks.resolve(stream(0))
        self.tracks.resolve(stream(rl_tracks.CAPACITY))
        self.assertIsNotNone(self.tracks.get(keys[0]))
        self.assertIsNone(self.tracks.get(keys[1]))

    def held_art(self, index: int) -> NowRecord:
        """A stream whose held cover is a fresh image of `IMAGE_BYTES`, distinct per index."""
        return stream(index, album=f"{ALBUM} {index}")

    def test_held_art_past_the_byte_budget_evicts_the_oldest(self) -> None:
        image = JPEG.data + b"\x00" * (IMAGE_BYTES - len(JPEG.data))
        for index in range(4):
            key = ln_names.album_cover_key(ARTIST, f"{ALBUM} {index}")
            self.paths.covers.mkdir(parents=True, exist_ok=True)
            (self.paths.covers / f"{key}.img").write_bytes(image)
            conn = ln_cache.open_cache(self.paths.cache_db)
            try:
                ln_cache.put_cover(
                    conn, key=key, state="held", now=NOW, file=f"{key}.img"
                )
            finally:
                conn.close()
        with mock.patch.object(rl_tracks, "HELD_BUDGET_BYTES", 2 * IMAGE_BYTES + 50):
            keys = [self.tracks.resolve(self.held_art(i)).key for i in range(3)]
            artless = self.tracks.resolve(stream(9)).key
            self.assertIsNone(self.tracks.get(keys[0]))
            self.assertIsNotNone(self.tracks.get(keys[1]))
            self.tracks.resolve(self.held_art(1))  # now the newest
            newest = self.tracks.resolve(self.held_art(3)).key
            self.assertIsNone(self.tracks.get(keys[2]))
            for key in (keys[1], artless, newest):
                self.assertIsNotNone(self.tracks.get(key))

    def test_one_image_past_the_whole_budget_is_still_held(self) -> None:
        self.hold_cover(JPEG.data)
        with mock.patch.object(rl_tracks, "HELD_BUDGET_BYTES", 1):
            old = self.tracks.resolve(stream(1, album=None)).key
            key = self.tracks.resolve(stream()).key
            self.assertIsNone(self.tracks.get(old))
            self.assertIsNotNone(self.tracks.get(key))

    def test_the_default_budget(self) -> None:
        self.assertEqual(rl_tracks.HELD_BUDGET_BYTES, 256 * 1024 * 1024)

    def test_a_minted_key_already_in_use_is_minted_again(self) -> None:
        minted = iter(["k_a", "k_a", "k_b"])
        tracks = rl_tracks.Tracks(
            roots=[], ln_paths=self.paths, mint=lambda: next(minted)
        )
        self.assertEqual(tracks.resolve(stream(1)).key, "k_a")
        self.assertEqual(tracks.resolve(stream(2)).key, "k_b")

    def test_a_track_held_meanwhile_is_kept_over_a_second_read(self) -> None:
        record = stream(1)
        first = self.tracks.resolve(record)
        late = self.tracks._hold(  # noqa: SLF001 - the race a second reader would lose
            rl_tracks.track_identity(record),
            record,
            rl_tracks.Resolved("", None, JPEG, None),
        )
        self.assertIs(late, first)

    def test_get_is_safe_from_another_thread(self) -> None:
        key = self.tracks.resolve(stream(1)).key
        seen: list[object] = []
        reader = threading.Thread(target=lambda: seen.append(self.tracks.get(key)))
        reader.start()
        reader.join(timeout=5.0)
        self.assertEqual([item.key for item in seen], [key])  # type: ignore[attr-defined]


class LocalFileTest(TracksCase):
    def test_a_file_inside_the_roots_gives_lyrics_and_art(self) -> None:
        audio = self.mp3(pictures=[JPEG])
        audio.with_suffix(".lrc").write_text(LRC, encoding="utf-8", newline="\n")
        resolved = self.tracks.resolve(self.local(audio))
        self.assertEqual(resolved.lyrics, TIMED)
        self.assertEqual(resolved.art, JPEG)
        self.assertIsNone(resolved.artist)
        self.assertEqual(self.problems, [])

    def test_the_folder_cover_when_the_tags_have_none(self) -> None:
        audio = self.mp3(uslt="Lanterns low\n")
        (self.album / "cover.png").write_bytes(PNG.data)
        resolved = self.tracks.resolve(self.local(audio))
        self.assertEqual(resolved.lyrics, UntimedLyrics("Lanterns low\n"))
        self.assertEqual(resolved.art, PNG)

    def test_a_path_outside_the_roots_gives_no_lyrics_and_no_file_art(self) -> None:
        outside = self.home / "Elsewhere"
        audio = self.mp3(outside, uslt="Lanterns low\n", pictures=[JPEG])
        audio.with_suffix(".lrc").write_text(LRC, encoding="utf-8", newline="\n")
        (outside / "cover.png").write_bytes(PNG.data)
        resolved = self.tracks.resolve(self.local(audio))
        self.assertIsNone(resolved.lyrics)
        self.assertIsNone(resolved.art)

    def test_a_refused_path_still_takes_the_stream_cover(self) -> None:
        self.hold_cover(PNG.data)
        resolved = self.tracks.resolve(self.local(self.home / "absent.mp3"))
        self.assertIsNone(resolved.lyrics)
        self.assertEqual(resolved.art, PNG)

    def test_a_stream_takes_the_held_cover(self) -> None:
        self.hold_cover(JPEG.data)
        self.assertEqual(self.tracks.resolve(stream()).art, JPEG)

    def test_a_provider_stream_resolves_its_provider_cover(self) -> None:
        webp = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00"
        key = ln_names.catalog_cover_key("sp123", "spotify")
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.webp").write_bytes(webp)
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.webp")
        finally:
            conn.close()
        rec = stream(catalog_provider="spotify", catalog_id="sp123")
        self.assertEqual(self.tracks.resolve(rec).art, Art(webp, "image/webp"))

    def test_a_stream_with_nothing_held_has_nothing(self) -> None:
        resolved = self.tracks.resolve(stream())
        self.assertEqual((resolved.lyrics, resolved.art, resolved.artist), (None,) * 3)


class ArtistPanelTest(TracksCase):
    def test_the_artist_with_or_without_lyrics(self) -> None:
        self.hold_artist(summary=SUMMARY, page_url=PAGE)
        with_lyrics = self.mp3(uslt="Lanterns low\n")
        for record in (self.local(with_lyrics), stream()):
            artist = self.tracks.resolve(record).artist
            assert artist is not None
            self.assertEqual((artist.summary, artist.page_url), (SUMMARY, PAGE))

    def test_refresh_artist_after_the_cache_gains_the_artist(self) -> None:
        resolved = self.tracks.resolve(stream())
        lyrical = self.tracks.resolve(self.local(self.mp3(uslt="Lanterns low\n")))
        other = self.tracks.resolve(stream(1, artist="The Invented Tide"))
        self.assertIsNone(resolved.artist)
        self.hold_artist(summary=SUMMARY)
        self.assertEqual(
            self.tracks.refresh_artist(ARTIST), [resolved.key, lyrical.key]
        )
        refreshed = self.tracks.get(resolved.key)
        assert refreshed is not None and refreshed.artist is not None
        self.assertEqual(refreshed.artist.summary, SUMMARY)
        self.assertEqual(refreshed.key, resolved.key)
        self.assertEqual(refreshed.lyrics, resolved.lyrics)
        self.assertIs(self.tracks.resolve(stream()), refreshed)
        kept = self.tracks.get(lyrical.key)
        assert kept is not None
        # The lyrics track gains its artist and keeps its lyrics: a stream's lyrics are
        # None, so the check on `refreshed` above cannot catch a copy that drops them.
        self.assertIsNotNone(kept.artist)
        self.assertIsNotNone(kept.lyrics)
        self.assertEqual(kept.lyrics, lyrical.lyrics)
        self.assertIs(self.tracks.get(other.key), other)

    def test_a_track_dropped_during_the_refresh_is_skipped(self) -> None:
        resolved = self.tracks.resolve(stream())
        self.hold_artist(summary=SUMMARY)
        real = ln_read.artist_info

        def evict_then_read(paths: ln_paths.Paths, name: str) -> object:
            if name == ARTIST:
                for index in range(rl_tracks.CAPACITY):
                    self.tracks.resolve(stream(100 + index, artist="The Invented Tide"))
            return real(paths, name)

        with mock.patch.object(ln_read, "artist_info", side_effect=evict_then_read):
            self.assertEqual(self.tracks.refresh_artist(ARTIST), [])
        self.assertIsNone(self.tracks.get(resolved.key))

    def test_a_failed_refresh_leaves_every_track_as_it_was(self) -> None:
        before = self.tracks.resolve(stream(1))
        self.hold_artist(summary=SUMMARY)
        after = self.tracks.resolve(stream(2))
        self.assertNotEqual(before.artist, after.artist)
        self.paths.root.mkdir(parents=True, exist_ok=True)
        self.paths.overrides_file.write_bytes(b"\xff\xfe")
        self.assertEqual(self.tracks.refresh_artist(ARTIST), [])
        self.assertIs(self.tracks.get(before.key), before)
        self.assertIs(self.tracks.get(after.key), after)
        self.assertEqual(self.problems, ["OverrideError"])

    def test_refresh_with_nothing_new_changes_nothing(self) -> None:
        self.hold_artist(summary=SUMMARY)
        self.tracks.resolve(stream())
        self.assertEqual(self.tracks.refresh_artist(ARTIST), [])
        self.assertEqual(self.tracks.refresh_artist("The Invented Tide"), [])

    def test_a_refresh_that_fails_keeps_the_track_and_names_the_class(self) -> None:
        resolved = self.tracks.resolve(stream())
        self.paths.root.mkdir(parents=True)
        self.paths.overrides_file.write_bytes(b"\xff\xfe")
        self.assertEqual(self.tracks.refresh_artist(ARTIST), [])
        self.assertIs(self.tracks.get(resolved.key), resolved)
        self.assertEqual(self.problems, ["OverrideError"])


class InfoTest(TracksCase):
    def info(self, resolved: rl_tracks.Resolved) -> TrackInfo:
        return self.tracks.info(resolved)

    def test_timed_lyrics_and_art(self) -> None:
        resolved = rl_tracks.Resolved("k_a", TIMED, JPEG, None)
        self.assertEqual(
            self.info(resolved), TrackInfo("k_a", "timed", True, False, False)
        )

    def test_untimed_lyrics_without_art(self) -> None:
        resolved = rl_tracks.Resolved("k_a", UntimedLyrics("x"), None, None)
        self.assertEqual(
            self.info(resolved), TrackInfo("k_a", "untimed", False, False, False)
        )

    def test_no_lyrics_and_no_artist(self) -> None:
        resolved = rl_tracks.Resolved("k_a", None, None, None)
        self.assertEqual(
            self.info(resolved), TrackInfo("k_a", "none", False, False, False)
        )

    def test_no_lyrics_with_an_artist_holding_something(self) -> None:
        self.hold_artist(summary=SUMMARY)
        resolved = self.tracks.resolve(stream())
        self.assertEqual(
            self.info(resolved), TrackInfo(resolved.key, "none", False, True, True)
        )

    def test_lyrics_with_an_artist_holding_something(self) -> None:
        self.hold_artist(summary=SUMMARY)
        resolved = self.tracks.resolve(self.local(self.mp3(uslt="Lanterns low\n")))
        self.assertEqual(
            self.info(resolved), TrackInfo(resolved.key, "untimed", False, False, True)
        )

    def test_an_artist_holding_nothing_shows_no_panel(self) -> None:
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_artist(
                conn, key=ln_names.artist_key(ARTIST), name=ARTIST, state="review",
                now=NOW,
            )  # fmt: skip
        finally:
            conn.close()
        resolved = self.tracks.resolve(stream())
        self.assertIsNotNone(resolved.artist)
        self.assertFalse(self.info(resolved).artist_panel)
        self.assertFalse(self.info(resolved).artist)


class ProblemTest(TracksCase):
    def test_tag_problems_are_passed_on_by_class(self) -> None:
        audio = self.album / "03.mp3"
        audio.write_bytes(bytes(range(256)) * 8)
        self.tracks.resolve(self.local(audio))
        self.assertIn("ID3NoHeaderError", self.problems)

    def test_an_unreadable_sidecar_is_passed_on(self) -> None:
        audio = self.mp3()
        audio.with_suffix(".lrc").write_bytes(b"\xff")
        self.assertIsNone(self.tracks.resolve(self.local(audio)).lyrics)
        self.assertIn("lrc_unreadable", self.problems)

    def test_a_broken_overrides_file_resolves_without_art_or_artist(self) -> None:
        self.paths.root.mkdir(parents=True)
        self.paths.overrides_file.write_bytes(b"\xff\xfe")
        resolved = self.tracks.resolve(stream())
        self.assertEqual((resolved.art, resolved.artist), (None, None))
        # Cover, artist, album notes and song notes each read the overrides file, and
        # each is guarded on its own, so each names the broken file once.
        self.assertEqual(self.problems, ["OverrideError"] * 4)

    def test_a_broken_cache_resolves_without_art_or_artist(self) -> None:
        self.paths.root.mkdir(parents=True)
        self.paths.cache_db.write_bytes(b"invented, not a database" * 100)
        resolved = self.tracks.resolve(stream())
        self.assertEqual((resolved.art, resolved.artist), (None, None))
        # Cover, artist, album notes and song notes each read the cache, and each is
        # guarded on its own, so each names the broken cache once.
        self.assertEqual(self.problems, ["DatabaseError"] * 4)

    def test_any_other_error_is_not_swallowed(self) -> None:
        with mock.patch.object(ln_read, "cover_for", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                self.tracks.resolve(stream())

    def test_no_problem_carries_a_path_or_a_name(self) -> None:
        audio = self.album / "03.mp3"
        audio.write_bytes(b"\x00" * 64)
        audio.with_suffix(".lrc").write_bytes(b"\xff")
        audio.with_suffix(".txt").write_bytes(b"\xff")
        self.paths.root.mkdir(parents=True)
        self.paths.overrides_file.write_bytes(b"\xff\xfe")
        self.tracks.resolve(self.local(audio))
        self.assertGreaterEqual(len(self.problems), 4)
        for problem in self.problems:
            for leak in (str(self.home), ARTIST, TITLE, ALBUM, "03"):
                self.assertNotIn(leak, problem)

    def test_the_default_on_problem_is_silent(self) -> None:
        tracks = rl_tracks.Tracks(roots=[self.root], ln_paths=self.paths)
        audio = self.mp3()
        audio.with_suffix(".lrc").write_bytes(b"\xff")
        self.assertIsNone(tracks.resolve(self.local(audio)).lyrics)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
