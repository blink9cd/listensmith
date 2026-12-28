"""Tests for linernotes' commands for the listener's answers through `main`: override and show."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_cache
import ln_cli_browse
import ln_cli_override
import ln_names
import ln_overrides
import ln_read
from _ln_cases import ARTIST, JPEG, CliCase
from _ln_fixtures import MBID_1, MBID_2
from _ln_host_fixtures import NOW_EPOCH
from ln_types import Credit

import unittest

#: The PNG signature and some invented bytes: a photo of another suffix than JPEG's.
PNG = b"\x89PNG\r\n\x1a\n" + b"invented"


class OverrideTest(CliCase):
    def held(self) -> None:
        ln_cache.put_artist(
            self.cache(), key=ln_names.artist_key(ARTIST), name=ARTIST, state="review",
            now=NOW_EPOCH,
        )  # fmt: skip

    def file(self, name: str, data: bytes) -> Path:
        path = self.kit.home / name
        path.write_bytes(data)
        return path

    def test_mbid_is_saved_and_clears_the_row(self) -> None:
        self.held()
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--mbid", MBID_2.upper()), 0
        )
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        self.assertEqual(saved.mbid, MBID_2)
        self.assertIsNone(
            ln_cache.artist_row(self.cache(), ln_names.artist_key(ARTIST))
        )
        self.assertEqual(
            self.out(),
            f"override saved: {ARTIST}: mbid; run `fetch --artist NAME`, "
            "or the next bulk, to fetch it\n",
        )

    def test_an_invalid_mbid_is_refused_and_nothing_saved(self) -> None:
        self.assertEqual(self.main("override", "--artist", ARTIST, "--mbid", "nope"), 1)
        self.assertIn("ERROR: --mbid", self.err())
        self.assertFalse(self.paths.overrides_file.exists())

    def test_no_match_replaces_an_mbid(self) -> None:
        self.main("override", "--artist", ARTIST, "--mbid", MBID_2)
        self.assertEqual(self.main("override", "--artist", ARTIST, "--no-match"), 0)
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        self.assertEqual((saved.mbid, saved.no_match), (None, True))

    def test_a_summary_file_keeps_the_row(self) -> None:
        self.held()
        summary = self.file("summary.txt", "  The owner's words.\n".encode())
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--summary-file", str(summary)), 0
        )
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        self.assertEqual(saved.summary, "The owner's words.")
        self.assertIsNotNone(
            ln_cache.artist_row(self.cache(), ln_names.artist_key(ARTIST))
        )

    def test_a_photo_is_copied_in_with_its_credit(self) -> None:
        photo = self.file("photo.JPG", JPEG)
        code = self.main(
            "override",
            "--artist",
            ARTIST,
            "--photo",
            str(photo),
            "--photo-credit",
            "Invented",
        )
        self.assertEqual(code, 0)
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        self.assertRegex(saved.photo or "", r"^photo-[0-9a-f]{16}\.jpg$")
        self.assertEqual(saved.photo_credit, "Invented")
        self.assertEqual(
            (self.paths.overrides_dir / (saved.photo or "")).read_bytes(), JPEG
        )

    def saved_photo(self) -> str:
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        assert saved.photo is not None
        return saved.photo

    def test_a_photo_of_another_suffix_removes_the_earlier_file(self) -> None:
        self.main(
            "override", "--artist", ARTIST, "--photo", str(self.file("a.jpg", JPEG))
        )
        earlier = self.saved_photo()
        png = self.file("b.png", PNG)
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--photo", str(png)), 0
        )
        self.assertNotEqual(self.saved_photo(), earlier)
        self.assertFalse((self.paths.overrides_dir / earlier).exists())
        self.assertEqual(
            (self.paths.overrides_dir / self.saved_photo()).read_bytes(), PNG
        )

    def test_a_photo_of_the_same_name_is_replaced_in_place(self) -> None:
        self.main(
            "override", "--artist", ARTIST, "--photo", str(self.file("a.jpg", JPEG))
        )
        again = self.file("c.jpg", JPEG + b"-again")
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--photo", str(again)), 0
        )
        self.assertEqual(
            (self.paths.overrides_dir / self.saved_photo()).read_bytes(),
            JPEG + b"-again",
        )

    def test_an_earlier_photo_another_entry_names_is_kept(self) -> None:
        self.main(
            "override", "--artist", ARTIST, "--photo", str(self.file("a.jpg", JPEG))
        )
        earlier = self.saved_photo()
        ln_overrides.save(
            self.paths,
            ln_overrides.with_artist(
                ln_overrides.load(self.paths),
                ln_overrides.ArtistOverride("Glass Orchards", photo=earlier),
            ),
        )
        png = self.file("b.png", PNG)
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--photo", str(png)), 0
        )
        self.assertTrue((self.paths.overrides_dir / earlier).exists())

    def test_an_earlier_photo_a_cover_entry_names_is_kept(self) -> None:
        self.main(
            "override", "--artist", ARTIST, "--photo", str(self.file("a.jpg", JPEG))
        )
        earlier = self.saved_photo()
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(
                ln_overrides.load(self.paths), "catalog-1700000001", earlier
            ),
        )
        png = self.file("b.png", PNG)
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--photo", str(png)), 0
        )
        self.assertTrue((self.paths.overrides_dir / earlier).exists())

    def test_an_earlier_photo_named_in_another_case_is_kept(self) -> None:
        # On a case-insensitive file system "X.JPG" is the file "x.jpg".
        for cover in (False, True):
            with self.subTest(cover=cover):
                first = self.file("a.jpg", JPEG)
                self.main("override", "--artist", ARTIST, "--photo", str(first))
                earlier = self.saved_photo()
                current = ln_overrides.load(self.paths)
                other = earlier.upper()
                updated = (
                    ln_overrides.with_cover(current, "catalog-1700000001", other)
                    if cover
                    else ln_overrides.with_artist(
                        current,
                        ln_overrides.ArtistOverride("Glass Orchards", photo=other),
                    )
                )
                ln_overrides.save(self.paths, updated)
                png = self.file("b.png", PNG)
                self.assertEqual(
                    self.main("override", "--artist", ARTIST, "--photo", str(png)), 0
                )
                self.assertTrue((self.paths.overrides_dir / earlier).exists())
                self.paths.overrides_file.unlink()

    def named_by_another(self, file_name: str, *, cover: bool) -> Path:
        """An entry other than ARTIST's naming `file_name`, its file holding JPEG."""
        current = ln_overrides.load(self.paths)
        if cover:
            updated = ln_overrides.with_cover(current, "catalog-1700000009", file_name)
        else:
            updated = ln_overrides.with_artist(
                current, ln_overrides.ArtistOverride("Glass Orchards", photo=file_name)
            )
        ln_overrides.save(self.paths, updated)
        self.paths.overrides_dir.mkdir(parents=True, exist_ok=True)
        held = self.paths.overrides_dir / file_name
        held.write_bytes(JPEG)
        return held

    def test_a_schema_1_photo_of_a_qualified_name_survives_a_bare_ruling(
        self,
    ) -> None:
        # Schema 1 named "The Band (UK)"'s photo after the key "the band", which is the
        # key "The Band" has now: its ruling must not overwrite that file.
        import hashlib

        digest = hashlib.sha256(b"the band").hexdigest()[:8]
        ln_overrides.save(
            self.paths,
            ln_overrides.with_artist(
                ln_overrides.load(self.paths),
                ln_overrides.ArtistOverride(
                    "The Band (UK)", photo=f"artist-{digest}.jpg"
                ),
            ),
        )
        self.paths.overrides_dir.mkdir(parents=True, exist_ok=True)
        held = self.paths.overrides_dir / f"artist-{digest}.jpg"
        held.write_bytes(JPEG)
        newer = self.file("b.jpg", JPEG + b"-newer")
        code = self.main("override", "--artist", "The Band", "--photo", str(newer))
        self.assertEqual(code, 0)
        self.assertEqual(held.read_bytes(), JPEG)
        artists = ln_overrides.load(self.paths).artists
        self.assertNotEqual(
            artists[ln_names.artist_key("The Band")].photo,
            artists[ln_names.artist_key("The Band (UK)")].photo,
        )

    def test_a_photo_name_another_entry_holds_is_refused_unwritten(self) -> None:
        target = ln_cli_override.photo_stem(ARTIST) + ".jpg"
        for cover in (False, True):
            with self.subTest(cover=cover):
                held = self.named_by_another(target, cover=cover)
                again = self.file("c.jpg", JPEG + b"-again")
                code = self.main("override", "--artist", ARTIST, "--photo", str(again))
                self.assertEqual(code, 1)
                self.assertIn(ln_cli_override.NAME_HELD, self.err())
                self.assertEqual(held.read_bytes(), JPEG)
                self.assertNotIn(
                    ln_names.artist_key(ARTIST), ln_overrides.load(self.paths).artists
                )
                self.paths.overrides_file.unlink()

    def test_a_photo_name_held_in_another_case_is_refused(self) -> None:
        target = (ln_cli_override.photo_stem(ARTIST) + ".jpg").upper()
        for cover in (False, True):
            with self.subTest(cover=cover):
                self.named_by_another(target, cover=cover)
                again = self.file("c.jpg", JPEG + b"-again")
                code = self.main("override", "--artist", ARTIST, "--photo", str(again))
                self.assertEqual(code, 1)
                self.assertIn(ln_cli_override.NAME_HELD, self.err())
                self.paths.overrides_file.unlink()

    def test_a_cover_image_name_another_entry_holds_is_refused_unwritten(
        self,
    ) -> None:
        key = "catalog-1700000001"
        held = self.named_by_another(f"cover-{key}.jpg", cover=False)
        image = self.file("cover.jpg", JPEG + b"-cover")
        code = self.main("override", "--cover-key", key, "--image", str(image))
        self.assertEqual(code, 1)
        self.assertIn(ln_cli_override.NAME_HELD, self.err())
        self.assertEqual(held.read_bytes(), JPEG)

    def test_a_cover_image_replaces_its_own_entrys_file(self) -> None:
        key = "catalog-1700000001"
        for data in (JPEG, JPEG + b"-again"):
            image = self.file("cover.jpg", data)
            self.assertEqual(
                self.main("override", "--cover-key", key, "--image", str(image)), 0
            )
        held = self.paths.overrides_dir / f"cover-{key}.jpg"
        self.assertEqual(held.read_bytes(), JPEG + b"-again")

    def test_a_copy_named_otherwise_is_refused_with_1(self) -> None:
        with mock.patch.object(ln_overrides, "copy_in", return_value="elsewhere.jpg"):
            code = self.main(
                "override", "--artist", ARTIST, "--photo", str(self.file("a.jpg", JPEG))
            )
        self.assertEqual(code, 1)
        self.assertIn("ERROR: ", self.err())
        self.assertFalse(self.paths.overrides_file.exists())

    def test_a_refused_photo_ruling_leaves_the_earlier_photo_in_place(self) -> None:
        first = self.file("first.jpg", JPEG)
        self.main("override", "--artist", ARTIST, "--photo", str(first))
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key(ARTIST)]
        second = self.file("second.jpg", JPEG + b"-second")
        code = self.main(
            "override", "--artist", ARTIST, "--photo", str(second),
            "--photo-credit", "lone \udcff surrogate",
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertEqual(
            (self.paths.overrides_dir / (saved.photo or "")).read_bytes(), JPEG
        )

    def test_a_text_file_named_jpg_is_refused_with_1(self) -> None:
        photo = self.file("photo.jpg", b"invented text")
        self.assertEqual(
            self.main("override", "--artist", ARTIST, "--photo", str(photo)), 1
        )
        self.assertIn("ERROR: the image file is not a JPEG", self.err())

    def test_a_cover_image_is_saved_and_clears_the_cover_row(self) -> None:
        key = "catalog-1700000001"
        ln_cache.put_cover(self.cache(), key=key, state="review", now=NOW_EPOCH)
        image = self.file("cover.jpg", JPEG)
        self.assertEqual(
            self.main("override", "--cover-key", key, "--image", str(image)), 0
        )
        self.assertEqual(
            ln_overrides.load(self.paths).covers, {key: f"cover-{key}.jpg"}
        )
        self.assertIsNone(ln_cache.cover_row(self.cache(), key))

    def test_a_cover_key_of_the_wrong_shape_is_refused(self) -> None:
        image = self.file("cover.jpg", JPEG)
        self.assertEqual(
            self.main("override", "--cover-key", "../x", "--image", str(image)), 1
        )
        self.assertIn("ERROR: --cover-key", self.err())
        self.assertNotIn("../x", self.err())

    def test_a_blank_name_is_refused_by_the_overrides(self) -> None:
        self.assertEqual(self.main("override", "--artist", "  ", "--no-match"), 1)
        self.assertIn("ERROR: artist", self.err())
        self.assertIn("the name is blank", self.err())

    def test_a_name_of_punctuation_only_is_ruled_on(self) -> None:
        self.assertEqual(self.main("override", "--artist", "!!!", "--no-match"), 0)
        saved = ln_overrides.load(self.paths).artists[ln_names.artist_key("!!!")]
        self.assertTrue(saved.no_match)


class ReviewSkipsOverriddenTest(CliCase):
    """Review leaves out what an override already answers."""

    def waiting(self) -> None:
        conn = self.cache()
        for name in (ARTIST, "Glass Orchards", "Marigold Static"):
            ln_cache.put_artist(
                conn, key=ln_names.artist_key(name), name=name, state="review",
                now=NOW_EPOCH, reason="r",
            )  # fmt: skip
        for key in ("catalog-1700000001", "catalog-1700000002"):
            ln_cache.put_cover(conn, key=key, state="review", now=NOW_EPOCH, reason="r")

    def test_an_mbid_or_no_match_ruling_and_a_cover_image_drop_their_entries(
        self,
    ) -> None:
        self.waiting()
        overrides = ln_overrides.with_artist(
            ln_overrides.load(self.paths),
            ln_overrides.ArtistOverride(ARTIST, mbid=MBID_1),
        )
        overrides = ln_overrides.with_artist(
            overrides, ln_overrides.ArtistOverride("Glass Orchards", no_match=True)
        )
        overrides = ln_overrides.with_cover(
            overrides, "catalog-1700000001", "cover-catalog-1700000001.jpg"
        )
        ln_overrides.save(self.paths, overrides)
        self.assertEqual(self.main("review"), 0)
        self.assertNotIn(f"artist: {ARTIST} ", self.out())
        self.assertNotIn("artist: Glass Orchards", self.out())
        self.assertIn("artist: Marigold Static", self.out())
        self.assertNotIn("catalog-1700000001", self.out())
        self.assertIn("catalog-1700000002", self.out())

    def test_a_cover_image_under_the_schema_1_album_key_drops_its_entry(
        self,
    ) -> None:
        conn = self.cache()
        for album in ("Harbor Lights", "Night Ferry"):
            ln_cache.put_cover(
                conn, key=ln_names.album_cover_key(ARTIST, album), state="review",
                now=NOW_EPOCH, reason="r", artist=ARTIST, album=album,
            )  # fmt: skip
        legacy = ln_names.legacy_album_cover_key(ARTIST, "Harbor Lights")
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(ln_overrides.load(self.paths), legacy, "c.jpg"),
        )
        self.main("review")
        self.assertNotIn("Harbor Lights", self.out())
        self.assertIn("Night Ferry", self.out())

    def test_a_summary_ruling_leaves_the_entry_waiting(self) -> None:
        self.waiting()
        ln_overrides.save(
            self.paths,
            ln_overrides.with_artist(
                ln_overrides.load(self.paths),
                ln_overrides.ArtistOverride(ARTIST, summary="The owner's words."),
            ),
        )
        self.main("review")
        self.assertIn(f"artist: {ARTIST} (r)", self.out())

    def test_everything_answered_is_nothing_to_review(self) -> None:
        ln_cache.put_cover(
            self.cache(), key="catalog-1700000001", state="review", now=NOW_EPOCH
        )
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(
                ln_overrides.load(self.paths), "catalog-1700000001", "c.jpg"
            ),
        )
        self.main("review")
        self.assertEqual(self.out(), "nothing to review\n")


class ShowTest(CliCase):
    def test_not_held_is_1(self) -> None:
        self.assertEqual(self.main("show", "--artist", ARTIST), 1)
        self.assertEqual(self.out(), f"not held: {ARTIST}\n")

    def test_what_is_held_with_overrides_applied(self) -> None:
        self.paths.photos.mkdir(parents=True)
        (self.paths.photos / "abc.jpg").write_bytes(JPEG)
        ln_cache.put_artist(
            self.cache(), key=ln_names.artist_key(ARTIST), name=ARTIST, state="sure",
            now=NOW_EPOCH, mbid=MBID_1, summary="An invented band.",
            page_url="https://en.wikipedia.org/wiki/Invented", photo_file="abc.jpg",
            photo_license="Fair use", photo_author="An Invented Photographer",
            photo_source="https://en.wikipedia.org/wiki/File:Invented.jpg", photo_nonfree=1,
        )  # fmt: skip
        self.assertEqual(self.main("show", "--artist", ARTIST), 0)
        self.assertEqual(
            self.out().splitlines(),
            [
                f"artist: {ARTIST}",
                "state: sure",
                f"mbid: {MBID_1}",
                "summary: An invented band.",
                "page: https://en.wikipedia.org/wiki/Invented",
                "photo: photos/abc.jpg",
                "credit: Fair use (non-free); An Invented Photographer; "
                "https://en.wikipedia.org/wiki/File:Invented.jpg",
            ],
        )

    def test_a_credit_that_is_free_or_already_says_non_free_is_not_marked_again(
        self,
    ) -> None:
        def info(license_text: str, *, nonfree: bool) -> ln_read.ArtistInfo:
            credit = Credit(license_text, "", "", nonfree, "")
            photo = self.paths.photos / "abc.jpg"
            return ln_read.ArtistInfo(ARTIST, "sure", None, None, None, photo, credit)

        for license_text, nonfree in (("CC BY 4.0", False), ("non-free", True)):
            with self.subTest(license=license_text):
                lines = ln_cli_browse.show_lines(
                    self.paths, info(license_text, nonfree=nonfree)
                )
                self.assertEqual(lines[-1], f"credit: {license_text}")

    def test_an_override_only_artist_shows_none_for_what_is_missing(self) -> None:
        self.main("override", "--artist", ARTIST, "--no-match")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("show", "--artist", ARTIST), 0)
        self.assertEqual(
            self.out().splitlines(),
            [
                f"artist: {ARTIST}",
                "state: no_match",
                "mbid: none",
                "summary: none",
                "page: none",
                "photo: none",
            ],
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
