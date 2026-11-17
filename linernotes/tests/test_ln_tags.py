"""Tests for ln_tags: the albums-folder tags walk that turns audio tags into artist seeds."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _ln_fixtures  # noqa: F401 - first: puts src/ and the libraries on sys.path
import ln_musicbrainz
import ln_tags
from _ln_fixtures import ARTIST, MBID_1, MBID_2, temp_home
from ln_types import ArtistSeed
from mutagen.id3 import ID3, TALB, TPE1, TPE2, TXXX


def write_tags(path: Path, tags: dict[str, str]) -> None:
    """Write `tags` into an empty file at `path` as ID3 frames (no audio data)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    frames = ID3()
    if "TPE1" in tags:
        frames.add(TPE1(encoding=3, text=[tags["TPE1"]]))
    if "TPE2" in tags:
        frames.add(TPE2(encoding=3, text=[tags["TPE2"]]))
    if "TALB" in tags:
        frames.add(TALB(encoding=3, text=[tags["TALB"]]))
    if "MBID" in tags:
        frames.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[tags["MBID"]]))
    if "AAMBID" in tags:
        desc = "MusicBrainz Album Artist Id"
        frames.add(TXXX(encoding=3, desc=desc, text=[tags["AAMBID"]]))
    frames.save(path)


class FakeFile:
    """Stands in for a mutagen file: just a `tags` mapping."""

    def __init__(self, tags: Any) -> None:
        self.tags = tags


class TagsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = temp_home(self)

    def make_album(
        self, artist_dir: str, album_dir: str, tracks: list[dict[str, str]]
    ) -> Path:
        """Add one album of tagged tracks to the library root and return the root."""
        folder = self.root / artist_dir / album_dir
        existing = len(list(folder.glob("*.mp3"))) if folder.exists() else 0
        for index, tags in enumerate(tracks, existing + 1):
            write_tags(folder / f"{index:02d}.mp3", tags)
        return self.root


class SeedsTest(TagsCase):
    def test_album_artist_wins_with_the_album_artist_id(self) -> None:
        root = self.make_album(
            "The Paper Lanterns",
            "Harbor Lights",
            [
                {
                    "TPE1": "Guest Singer",
                    "TPE2": ARTIST,
                    "TALB": "Harbor Lights",
                    "MBID": MBID_1,
                    "AAMBID": MBID_2,
                }
            ],
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual(seed, ArtistSeed(ARTIST, frozenset({"Harbor Lights"}), MBID_2))

    def test_album_artist_without_its_own_id_never_takes_the_track_artists(
        self,
    ) -> None:
        root = self.make_album(
            "The Paper Lanterns",
            "Harbor Lights",
            [{"TPE1": "Guest Singer", "TPE2": ARTIST, "MBID": MBID_1}],
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual((seed.name, seed.mbid), (ARTIST, None))

    def test_a_track_artist_standing_in_keeps_the_track_artist_id(self) -> None:
        root = self.make_album(
            "Various Artists",
            "Mixtape",
            [
                {
                    "TPE1": ARTIST,
                    "TPE2": "Various Artists",
                    "MBID": MBID_1,
                    "AAMBID": MBID_2,
                }
            ],
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual((seed.name, seed.mbid), (ARTIST, MBID_1))

    def fake_files(self, tags: dict[str, Any], suffix: str) -> Path:
        """An album of one empty file whose tags mutagen is made to answer as `tags`."""
        folder = self.root / "a" / "b"
        folder.mkdir(parents=True)
        (folder / f"01{suffix}").write_bytes(b"")
        real = ln_tags.mutagen.File
        ln_tags.mutagen.File = lambda *a, **k: FakeFile(tags)  # type: ignore[assignment]  # a stand-in reader
        self.addCleanup(setattr, ln_tags.mutagen, "File", real)
        return self.root

    def test_mp4_album_artist_id(self) -> None:
        root = self.fake_files(
            {
                "\xa9ART": ["Guest Singer"],
                "aART": [ARTIST],
                "----:com.apple.iTunes:MusicBrainz Artist Id": [MBID_1.encode()],
                "----:com.apple.iTunes:MusicBrainz Album Artist Id": [MBID_2.encode()],
            },
            ".m4a",
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual((seed.name, seed.mbid), (ARTIST, MBID_2))

    def test_vorbis_album_artist_id(self) -> None:
        root = self.fake_files(
            {
                "artist": ["Guest Singer"],
                "albumartist": [ARTIST],
                "musicbrainz_artistid": [MBID_1],
                "musicbrainz_albumartistid": [MBID_2],
            },
            ".flac",
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual((seed.name, seed.mbid), (ARTIST, MBID_2))

    def test_various_artists_falls_back_to_each_track_artist(self) -> None:
        root = self.make_album(
            "Various Artists",
            "Mixtape",
            [
                {"TPE1": "Guest Singer", "TPE2": "Various Artists", "TALB": "Mixtape"},
                {"TPE1": ARTIST, "TPE2": "various artists", "TALB": "Mixtape"},
            ],
        )
        seeds = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual([seed.name for seed in seeds], ["Guest Singer", ARTIST])

    def test_track_artist_stands_in_without_album_artist(self) -> None:
        root = self.make_album("x", "y", [{"TPE1": ARTIST, "TALB": "Night Ferry"}])
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual(seed, ArtistSeed(ARTIST, frozenset({"Night Ferry"}), None))

    def test_an_mbid_is_read_by_the_one_musicbrainz_check(self) -> None:
        # One MBID pattern, `ln_musicbrainz.valid_mbid`, for every reader.
        root = self.make_album("a", "b", [{"TPE2": ARTIST, "AAMBID": MBID_1}])
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual(seed.mbid, MBID_1)
        with mock.patch.object(ln_musicbrainz, "valid_mbid", return_value=False):
            [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertIsNone(seed.mbid)

    def test_two_mbids_give_none(self) -> None:
        root = self.make_album(
            "a", "b", [{"TPE2": ARTIST, "TALB": "A", "MBID": f"{MBID_1};{MBID_2}"}]
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertIsNone(seed.mbid)

    def test_different_mbids_across_tracks_give_none(self) -> None:
        root = self.make_album(
            "a",
            "b",
            [
                {"TPE2": ARTIST, "TALB": "A", "MBID": MBID_1},
                {"TPE2": ARTIST, "TALB": "A", "MBID": MBID_2},
            ],
        )
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertIsNone(seed.mbid)

    def test_folder_name_stands_in_for_missing_album_tag(self) -> None:
        root = self.make_album("a", "Night Ferry", [{"TPE2": ARTIST}])
        [seed] = ln_tags.seeds_from_folder(root, on_skip=self.fail)
        self.assertEqual(seed.albums, frozenset({"Night Ferry"}))

    def test_two_spellings_merge_keeping_the_first_sorted_by_key(self) -> None:
        self.make_album("a", "One", [{"TPE2": ARTIST, "TALB": "One", "AAMBID": MBID_1}])
        self.make_album("b", "Two", [{"TPE2": "the paper lanterns!", "TALB": "Two"}])
        self.make_album("c", "Three", [{"TPE2": "Another Band", "TALB": "Three"}])
        seeds = ln_tags.seeds_from_folder(self.root, on_skip=self.fail)
        self.assertEqual([seed.name for seed in seeds], ["Another Band", ARTIST])
        self.assertEqual(seeds[1].albums, frozenset({"One", "Two"}))
        self.assertEqual(seeds[1].mbid, MBID_1)

    def test_unreadable_file_is_named_and_skipped(self) -> None:
        root = self.make_album("a", "b", [{"TPE2": ARTIST, "TALB": "A"}])
        (root / "a" / "b" / "broken.flac").write_bytes(b"\x00\x17not audio" * 20)
        (root / "a" / "b" / "notes.txt").write_bytes(b"not audio")
        skipped: list[str] = []
        [seed] = ln_tags.seeds_from_folder(root, on_skip=skipped.append)
        self.assertEqual(skipped, ["broken.flac"])
        self.assertEqual(seed.name, ARTIST)

    def test_untagged_track_yields_no_seed(self) -> None:
        root = self.make_album("a", "b", [{"TALB": "A"}])
        self.assertEqual(ln_tags.seeds_from_folder(root, on_skip=self.fail), [])

    def test_disc_subfolders_belong_to_the_album(self) -> None:
        write_tags(self.root / "a" / "b" / "Disc 2" / "01.mp3", {"TPE2": ARTIST})
        [seed] = ln_tags.seeds_from_folder(self.root, on_skip=self.fail)
        self.assertEqual(seed.albums, frozenset({"b"}))


class ReadTrackTest(TagsCase):
    def _fake(self, tags: Any) -> ln_tags.TrackTags | None:
        """read_track over a stand-in mutagen file holding `tags`."""
        real = ln_tags.mutagen.File
        ln_tags.mutagen.File = lambda *a, **k: FakeFile(tags)  # type: ignore[assignment]
        self.addCleanup(setattr, ln_tags.mutagen, "File", real)
        return ln_tags.read_track(Path("x.m4a"))

    def test_reads_the_four_fields(self) -> None:
        root = self.make_album(
            "a", "b", [{"TPE1": "T", "TPE2": "AA", "TALB": "Al", "MBID": MBID_1}]
        )
        tags = ln_tags.read_track(root / "a" / "b" / "01.mp3")
        assert tags is not None
        self.assertEqual(
            (tags.artist, tags.album_artist, tags.album, tags.artist_mbid),
            ("T", "AA", "Al", MBID_1),
        )

    def test_unreadable_file_is_none(self) -> None:
        path = self.root / "x.flac"
        path.write_bytes(b"junk" * 50)
        self.assertIsNone(ln_tags.read_track(path))

    def test_missing_file_is_none(self) -> None:
        self.assertIsNone(ln_tags.read_track(self.root / "gone.mp3"))

    def test_file_without_tags_reads_as_empty(self) -> None:
        path = self.root / "x.mp3"
        path.write_bytes(b"")
        ID3().save(path)
        tags = ln_tags.read_track(path)
        assert tags is not None
        self.assertEqual(
            (tags.artist, tags.album_artist, tags.album, tags.artist_mbid),
            (None, None, None, None),
        )

    def test_mp4_style_tags(self) -> None:
        tags = self._fake(
            {
                "\xa9ART": ["T"],
                "aART": ["AA"],
                "\xa9alb": ["Al"],
                "----:com.apple.iTunes:MusicBrainz Artist Id": [MBID_2.encode()],
            }
        )
        assert tags is not None
        self.assertEqual(
            (tags.artist, tags.album_artist, tags.album, tags.artist_mbid),
            ("T", "AA", "Al", MBID_2),
        )

    def test_vorbis_style_tags_and_list_of_ids(self) -> None:
        tags = self._fake({"artist": ["T"], "musicbrainz_artistid": [MBID_1, MBID_2]})
        assert tags is not None
        self.assertEqual(tags.artist_mbid, MBID_1)
        self.assertEqual(tags.all_mbids, (MBID_1, MBID_2))

    def test_invalid_and_blank_values_are_ignored(self) -> None:
        tags = self._fake(
            {"artist": ["  "], "musicbrainz_artistid": ["junk/" + MBID_1.upper()]}
        )
        assert tags is not None
        self.assertIsNone(tags.artist)
        self.assertEqual(tags.all_mbids, (MBID_1,))

    def test_no_file_object_is_none(self) -> None:
        real = ln_tags.mutagen.File
        ln_tags.mutagen.File = lambda *a, **k: None  # type: ignore[assignment]
        self.addCleanup(setattr, ln_tags.mutagen, "File", real)
        self.assertIsNone(ln_tags.read_track(Path("x.mp3")))

    def test_string_and_text_frame_values(self) -> None:
        class Frame:
            text = ["Framed"]

        tags = self._fake({"artist": "Plain", "album": Frame()})
        assert tags is not None
        self.assertEqual((tags.artist, tags.album), ("Plain", "Framed"))

    def test_empty_value_list_reads_as_none(self) -> None:
        tags = self._fake({"artist": []})
        assert tags is not None
        self.assertIsNone(tags.artist)

    def test_album_artist_ids_are_read_apart(self) -> None:
        tags = self._fake(
            {"musicbrainz_artistid": [MBID_1], "musicbrainz_albumartistid": [MBID_2]}
        )
        assert tags is not None
        self.assertEqual(
            (tags.all_mbids, tags.album_artist_mbids), ((MBID_1,), (MBID_2,))
        )

    def test_constants(self) -> None:
        self.assertIn(".mp3", ln_tags.AUDIO_SUFFIXES)
        self.assertEqual(len(ln_tags.MBID_TAG_KEYS), 3)
        self.assertEqual(len(ln_tags.ALBUM_ARTIST_MBID_TAG_KEYS), 3)


if __name__ == "__main__":
    unittest.main()
