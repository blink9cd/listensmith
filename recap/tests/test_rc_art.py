"""Tests for rc_art (read-only local artist photos and album cover embedding)."""

from __future__ import annotations

import datetime
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402, F401 - puts recap/src and linernotes on sys.path
import ln_overrides  # noqa: E402
import ln_paths  # noqa: E402
import ln_read  # noqa: E402
import rc_art  # noqa: E402
import rc_stats  # noqa: E402
import rl_files  # noqa: E402

_FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF"
_FAKE_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_FAKE_WEBP = b"RIFF\x12\x00\x00\x00WEBPVP8 "


class RecapArtTest(unittest.TestCase):
    def test_image_mime_identifies_jpeg_png_webp_and_rejects_other(self) -> None:
        self.assertEqual(rc_art.image_mime(_FAKE_JPEG), "image/jpeg")
        self.assertEqual(rc_art.image_mime(_FAKE_PNG), "image/png")
        self.assertEqual(rc_art.image_mime(_FAKE_WEBP), "image/webp")
        self.assertIsNone(rc_art.image_mime(b"not an image"))
        self.assertIsNone(rc_art.image_mime(b"RIFF1234"))

    def test_encode_image_file_validates_type_size_symlinks_and_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jpg = root / "ok.jpg"
            jpg.write_bytes(_FAKE_JPEG)
            uri = rc_art.encode_image_file(jpg)
            self.assertIsNotNone(uri)
            assert uri is not None
            self.assertTrue(uri.startswith("data:image/jpeg;base64,"))

            # Oversized, empty, unknown magic, directory, missing, symlink, OSError.
            self.assertIsNone(rc_art.encode_image_file(jpg, max_bytes=4))
            empty = root / "empty.jpg"
            empty.write_bytes(b"")
            self.assertIsNone(rc_art.encode_image_file(empty))
            txt = root / "note.txt"
            txt.write_bytes(b"hello world")
            self.assertIsNone(rc_art.encode_image_file(txt))
            self.assertIsNone(rc_art.encode_image_file(root))
            self.assertIsNone(rc_art.encode_image_file(root / "missing.jpg"))

            link = root / "link.jpg"
            try:
                os.symlink(jpg, link)
            except OSError:  # pragma: no cover - Windows without symlink privilege
                pass
            else:
                self.assertIsNone(rc_art.encode_image_file(link))

            with mock.patch.object(os, "open", side_effect=OSError("boom")):
                self.assertIsNone(rc_art.encode_image_file(jpg))

            with mock.patch.object(
                rl_files, "read_regular_capped", return_value=_FAKE_JPEG
            ) as spy:
                self.assertIsNotNone(rc_art.encode_image_file(jpg, max_bytes=128))
                spy.assert_called_once_with(jpg, 128)

    def test_load_recap_art_reads_folder_covers_without_cache_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            alb_dir = Path(tmp) / "alb"
            alb_dir.mkdir()
            (alb_dir / "cover.png").write_bytes(_FAKE_PNG)
            no_art_dir = Path(tmp) / "plain"
            no_art_dir.mkdir()

            listens = (
                rc_stats.Listen(
                    int(datetime.datetime(2026, 1, 2, tzinfo=datetime.UTC).timestamp()),
                    "Alpha",
                    "First",
                    "Album A",
                    200,
                    None,
                    None,
                    None,
                ),
                rc_stats.Listen(
                    int(datetime.datetime(2026, 1, 3, tzinfo=datetime.UTC).timestamp()),
                    "Alpha",
                    "Second",
                    "Album A",
                    200,
                    str(alb_dir / "02.flac"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    int(datetime.datetime(2026, 1, 7, tzinfo=datetime.UTC).timestamp()),
                    "Beta",
                    "Solo",
                    None,
                    180,
                    None,
                    None,
                    None,
                ),
                rc_stats.Listen(
                    int(datetime.datetime(2026, 1, 5, tzinfo=datetime.UTC).timestamp()),
                    "Gamma",
                    "Quiet",
                    "Plain LP",
                    180,
                    str(no_art_dir / "01.mp3"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    int(datetime.datetime(2026, 1, 6, tzinfo=datetime.UTC).timestamp()),
                    "Delta",
                    "Cloud",
                    "Streamed LP",
                    180,
                    None,
                    None,
                    None,
                ),
            )
            report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
            assert report is not None

            art = rc_art.load_recap_art(report, listens, paths=None)
            self.assertIn(("Alpha", "Album A"), art.album_covers)
            self.assertTrue(
                art.album_covers[("Alpha", "Album A")].startswith(
                    "data:image/png;base64,"
                )
            )
            # Artist without a linernotes portrait falls back to their album cover.
            self.assertEqual(
                art.artist_photos.get("Alpha"), art.album_covers[("Alpha", "Album A")]
            )
            self.assertNotIn("Beta", art.artist_photos)
            self.assertNotIn(("Gamma", "Plain LP"), art.album_covers)
            self.assertNotIn(("Delta", "Streamed LP"), art.album_covers)

    def test_embedded_art_and_various_artists_compilation_fallback(self) -> None:
        import rl_tags
        from rl_types import Art

        with tempfile.TemporaryDirectory() as tmp:
            comp_file = Path(tmp) / "01.m4a"
            comp_file.write_bytes(b"stub")
            ts = int(datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC).timestamp())
            listens = (
                rc_stats.Listen(
                    ts,
                    "Track Artist A",
                    "One",
                    "Comp LP",
                    180,
                    str(comp_file),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    ts + 200,
                    "Track Artist B",
                    "Two",
                    "Comp LP",
                    180,
                    str(Path(tmp) / "02.m4a"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    ts + 400,
                    "Track Artist C",
                    "Three",
                    "Comp LP",
                    180,
                    str(Path(tmp) / "03.m4a"),
                    None,
                    None,
                ),
            )
            report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
            assert report is not None
            # Report groups multi-artist album under "Various Artists".
            self.assertEqual(report.top_albums[0].artist, "Various Artists")

            fake_tags = rl_tags.FileTags(
                sylt=None,
                unsynced=None,
                pictures=(Art(_FAKE_JPEG, "image/jpeg"),),
            )
            with mock.patch.object(rl_tags, "read_tags", return_value=fake_tags):
                art = rc_art.load_recap_art(report, listens, paths=None)

            self.assertIn(("Various Artists", "Comp LP"), art.album_covers)
            self.assertTrue(
                art.album_covers[("Various Artists", "Comp LP")].startswith(
                    "data:image/jpeg;base64,"
                )
            )
            self.assertIn("Track Artist A", art.artist_photos)
            self.assertEqual(
                rc_art.load_recap_art(report, (), paths=None), rc_art.EMPTY_ART
            )

    def test_load_recap_art_reads_linernotes_cache_and_skips_bad_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo_ok = root / "artist.jpg"
            photo_ok.write_bytes(_FAKE_JPEG)
            photo_bad = root / "bad.bin"
            photo_bad.write_bytes(b"corrupt")
            cover_ok = root / "cover.webp"
            cover_ok.write_bytes(_FAKE_WEBP)

            # Build a report where closing track's album is outside top 6 albums.
            listens = []
            for idx in range(7):
                plays = 3 if idx < 6 else 1
                for play in range(plays):
                    ts = int(
                        datetime.datetime(
                            2026, 1, 1 + idx, 10 + play, tzinfo=datetime.UTC
                        ).timestamp()
                    )
                    listens.append(
                        rc_stats.Listen(
                            ts,
                            f"Artist {idx}",
                            f"Track {idx}-{play}",
                            f"Album {idx}",
                            200,
                            None,
                            f"100{idx}",
                            None,
                        )
                    )
            report = rc_stats.build_recap(
                tuple(listens), period_label="2026", tz=datetime.UTC
            )
            assert report is not None
            paths = ln_paths.paths_for(root)

            def fake_artist_info(_paths: object, name: str) -> object:
                if name == "Artist 0":
                    return types.SimpleNamespace(photo=photo_ok)
                if name == "Artist 1":
                    return types.SimpleNamespace(photo=photo_bad)
                return None

            def fake_cover_for(
                _paths: object,
                *,
                catalog_id: str | None = None,
                catalog_provider: str | None = None,
                artist: str | None = None,
                album: str | None = None,
            ) -> Path | None:
                del catalog_provider, artist, album
                if catalog_id == "1000":
                    return cover_ok
                if catalog_id == "1001":
                    return photo_bad
                return None

            with (
                mock.patch.object(ln_read, "artist_info", side_effect=fake_artist_info),
                mock.patch.object(ln_read, "cover_for", side_effect=fake_cover_for),
            ):
                art = rc_art.load_recap_art(report, tuple(listens), paths=paths)

            self.assertIn("Artist 0", art.artist_photos)
            self.assertNotIn("Artist 1", art.artist_photos)
            self.assertIn(("Artist 0", "Album 0"), art.album_covers)
            self.assertTrue(
                art.album_covers[("Artist 0", "Album 0")].startswith(
                    "data:image/webp;base64,"
                )
            )
            self.assertNotIn(("Artist 1", "Album 1"), art.album_covers)

    def test_same_album_title_isolation_and_multi_listen_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_dir = root / "good"
            good_dir.mkdir()
            (good_dir / "cover.jpg").write_bytes(_FAKE_JPEG)
            bad_dir = root / "bad"
            bad_dir.mkdir()
            (bad_dir / "cover.jpg").write_bytes(b"not an image")
            ts = int(datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC).timestamp())
            listens = (
                rc_stats.Listen(
                    ts,
                    "Band One",
                    "T1",
                    "Greatest Hits",
                    180,
                    str(bad_dir / "1.mp3"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    ts + 100,
                    "Band One",
                    "T1",
                    "Greatest Hits",
                    180,
                    str(bad_dir / "1.mp3"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    ts + 200,
                    "Band One",
                    "T2",
                    "Greatest Hits",
                    180,
                    str(good_dir / "2.mp3"),
                    None,
                    None,
                ),
                rc_stats.Listen(
                    ts + 300, "Band Two", "T3", "Greatest Hits", 180, None, None, None
                ),
            )
            report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
            assert report is not None
            # Band One's second listen provides art; Band Two must NOT borrow it.
            art = rc_art.load_recap_art(report, listens, paths=None)
            self.assertIn(("Band One", "Greatest Hits"), art.album_covers)
            self.assertNotIn(("Band Two", "Greatest Hits"), art.album_covers)

    def test_load_recap_art_degrades_on_override_and_sqlite_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ts = int(datetime.datetime(2026, 4, 1, tzinfo=datetime.UTC).timestamp())
            listens = (
                rc_stats.Listen(
                    ts, "Alpha", "Track 1", "Album A", 180, None, "1001", None
                ),
                rc_stats.Listen(
                    ts + 60, "Beta", "Track 2", "Album B", 180, None, "1002", None
                ),
            )
            report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
            assert report is not None
            paths = ln_paths.paths_for(root)

            for exc in (
                ln_overrides.OverrideError("bad overrides"),
                sqlite3.OperationalError("locked"),
            ):
                with (
                    mock.patch.object(ln_read, "cover_for", side_effect=exc),
                    mock.patch.object(ln_read, "artist_info", side_effect=exc),
                ):
                    art = rc_art.load_recap_art(report, listens, paths=paths)
                self.assertEqual(art, rc_art.EMPTY_ART)

    def test_load_recap_art_forwards_catalog_provider_and_embeds_webp_cover(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            webp_cover = root / "spotify.webp"
            webp_cover.write_bytes(_FAKE_WEBP)
            ts = int(datetime.datetime(2026, 5, 1, tzinfo=datetime.UTC).timestamp())
            listens = (
                rc_stats.Listen(
                    ts,
                    "Synth Duo",
                    "Track 1",
                    "Neon LP",
                    200,
                    None,
                    "sp-track-1",
                    None,
                    "spotify",
                ),
                rc_stats.Listen(
                    ts + 200,
                    "Synth Duo",
                    "Track 2",
                    "Neon LP",
                    200,
                    None,
                    "sp-track-2",
                    None,
                    "spotify",
                ),
                rc_stats.Listen(
                    ts + 400,
                    "Local Band",
                    "Acoustic",
                    "Room Tape",
                    180,
                    str(root / "room.flac"),
                    None,
                    None,
                    None,
                ),
            )
            report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
            assert report is not None
            paths = ln_paths.paths_for(root)
            calls: list[tuple[str | None, str | None, str | None, str | None]] = []

            def fake_cover_for(
                _paths: object,
                *,
                catalog_id: str | None = None,
                catalog_provider: str | None = None,
                artist: str | None = None,
                album: str | None = None,
            ) -> Path | None:
                calls.append((catalog_id, catalog_provider, artist, album))
                if catalog_id == "sp-track-2" and catalog_provider == "spotify":
                    return webp_cover
                return None

            with (
                mock.patch.object(ln_read, "artist_info", return_value=None),
                mock.patch.object(
                    ln_read, "cover_for", autospec=True, side_effect=fake_cover_for
                ),
            ):
                art = rc_art.load_recap_art(report, listens, paths=paths)

            self.assertIn(("Synth Duo", "Neon LP"), art.album_covers)
            self.assertTrue(
                art.album_covers[("Synth Duo", "Neon LP")].startswith(
                    "data:image/webp;base64,"
                )
            )
            self.assertIn(("sp-track-1", "spotify", "Synth Duo", "Neon LP"), calls)
            self.assertIn(("sp-track-2", "spotify", "Synth Duo", "Neon LP"), calls)
            self.assertIn((None, None, "Local Band", "Room Tape"), calls)
