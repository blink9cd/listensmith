"""Tests for ln_overrides: the listener's overrides file, its round trip and its copy-in helpers."""

from __future__ import annotations

import os
import stat
import unittest
from pathlib import Path
from unittest import mock

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import ln_musicbrainz
import ln_names
import ln_overrides
import ln_paths
from hypothesis import assume, given
from hypothesis import strategies as st
from ln_types import ArtistOverride, Overrides, Paths

ARTIST = _ln_fixtures.ARTIST
MBID_1 = _ln_fixtures.MBID_1
MBID_2 = _ln_fixtures.MBID_2
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
EMPTY = Overrides(artists={}, covers={})


def make_paths(test: unittest.TestCase) -> Paths:
    """Linernotes paths under a fresh temporary home."""
    return ln_paths.paths_for(_ln_fixtures.temp_home(test))


def artist(name: str = ARTIST, **fields: object) -> ArtistOverride:
    """An override for `name` carrying `fields`."""
    return ArtistOverride(name=name, **fields)  # type: ignore[arg-type]  # test helper


def holding(*found: ArtistOverride, covers: dict[str, str] | None = None) -> Overrides:
    """Overrides keyed the way the module keys them."""
    return Overrides(
        artists={ln_names.artist_key(e.name): e for e in found},
        covers=covers or {},
    )


def load_text(test: unittest.TestCase, text: str) -> Overrides:
    """Write `text` as the overrides file and load it."""
    paths = make_paths(test)
    paths.root.mkdir(parents=True)
    paths.overrides_file.write_bytes(text.encode("utf-8"))
    return ln_overrides.load(paths)


def refusal(test: unittest.TestCase, text: str) -> str:
    """The message of the OverrideError loading `text` raises."""
    with test.assertRaises(ln_overrides.OverrideError) as caught:
        load_text(test, text)
    return str(caught.exception)


FULL = artist(
    mbid=MBID_1,
    summary="An invented band from an invented harbor town.",
    photo="artist-1a2b3c4d.jpg",
    photo_credit="Photo by an invented photographer",
)

optional_text = st.none() | st.text(max_size=20)
entries = st.builds(
    lambda name, summary, credit, choice: ArtistOverride(
        name=name,
        mbid=MBID_2 if choice == "mbid" else None,
        no_match=choice == "no_match",
        summary=summary,
        photo="artist-1.png" if credit is not None else None,
        photo_credit=credit,
    ),
    st.text(max_size=12),
    optional_text,
    optional_text,
    st.sampled_from(["mbid", "no_match", "none"]),
)
# Keys a hand edit could hold: quotes, non-ASCII and punctuation, but no separators or
# control characters, which the bare-name check refuses.
cover_keys = st.sampled_from(
    [
        "catalog-1700000001",
        "album-0123456789abcdef",
        "q\"uote's",
        "café \U0001f3b5",
    ]
)


class RoundTripTest(unittest.TestCase):
    def test_save_then_load_returns_the_same_overrides(self) -> None:
        paths = make_paths(self)
        original = holding(FULL, artist("Second Act", no_match=True))
        original = ln_overrides.with_cover(original, "catalog-1700000001", "c.jpg")
        ln_overrides.save(paths, original)
        self.assertEqual(ln_overrides.load(paths), original)

    @given(
        name=st.text(st.characters(codec=None), max_size=8),
        key=st.text(st.characters(codec=None), max_size=8),
        summary=st.text(st.characters(codec=None), max_size=8),
    )
    def test_arbitrary_text_is_refused_or_round_trips(
        self, name: str, key: str, summary: str
    ) -> None:
        original = Overrides(
            artists={
                ln_names.artist_key(name): artist(name, no_match=True, summary=summary)
            },
            covers={key: "c.jpg"},
        )
        try:
            text = ln_overrides.render(original)
        except ln_overrides.OverrideError:
            return
        self.assertEqual(ln_overrides.parse(text), original)

    def test_a_refused_save_creates_no_folder(self) -> None:
        paths = make_paths(self)
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.save(paths, holding(artist(photo="../x")))
        self.assertFalse(paths.root.exists())

    def test_a_non_ascii_name_reads_naturally_in_an_error(self) -> None:
        message = refusal(self, '[artist."café"]\nphoto = "a/b"\n')
        self.assertIn("café", message)

    # The property: render must read back as the same overrides.
    @given(
        found=st.lists(entries, max_size=4),
        covers=st.dictionaries(cover_keys, st.just("cover.jpg")),
    )
    def test_fuzz_render(
        self, found: list[ArtistOverride], covers: dict[str, str]
    ) -> None:
        keyed = {ln_names.artist_key(e.name): e for e in found}
        assume("" not in keyed)
        original = Overrides(artists=keyed, covers=covers)
        self.assertEqual(ln_overrides.parse(ln_overrides.render(original)), original)

    def test_awkward_characters_survive(self) -> None:
        name = 'Quote " Back \\ New\nLine éè \U0001f3b5'
        original = holding(artist(name, summary='one\nline "two" \\ ü'))
        paths = make_paths(self)
        ln_overrides.save(paths, original)
        self.assertEqual(ln_overrides.load(paths), original)

    def test_render_is_sorted_and_deterministic(self) -> None:
        a = artist("Alpha Band", no_match=True)
        b = artist("Zeta Band", no_match=True)
        covers = {"catalog-1700000002": "b.jpg", "catalog-1700000001": "a.jpg"}
        one = ln_overrides.render(holding(b, a, covers=covers))
        two = ln_overrides.render(holding(a, b, covers=dict(sorted(covers.items()))))
        self.assertEqual(one, two)
        self.assertLess(one.index("Alpha Band"), one.index("Zeta Band"))
        self.assertLess(one.index("Zeta Band"), one.index("catalog-1700000001"))
        c1, c2 = one.index("catalog-1700000001"), one.index("catalog-1700000002")
        self.assertLess(c1, c2)

    def test_an_empty_overrides_renders_to_nothing(self) -> None:
        self.assertEqual(ln_overrides.render(EMPTY), "")

    def test_save_is_private_and_makes_the_folder(self) -> None:
        paths = make_paths(self)
        ln_overrides.save(paths, holding(FULL))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(paths.overrides_file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(paths.root.stat().st_mode), 0o700)


class SaveValidationTest(unittest.TestCase):
    def refused(self, bad: Overrides) -> None:
        """`save` of `bad` raises and leaves an existing file byte for byte as it was."""
        paths = make_paths(self)
        ln_overrides.save(paths, holding(FULL))
        before = paths.overrides_file.read_bytes()
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.save(paths, bad)
        self.assertEqual(paths.overrides_file.read_bytes(), before)
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.render(bad)

    def test_each_hand_built_case_load_would_refuse_is_refused(self) -> None:
        wrong_key = Overrides(artists={"other": artist(no_match=True)}, covers={})
        cases = {
            "photo": holding(artist(photo="../x")),
            "cover image": Overrides(artists={}, covers={"k": "a/b"}),
            "cover key": Overrides(artists={}, covers={"a/b": "a.jpg"}),
            "bad mbid": holding(artist(mbid="bad")),
            "upper mbid": holding(artist(mbid=MBID_1[:-1] + "A")),
            "both": holding(artist(mbid=MBID_1, no_match=True)),
            "no key": holding(artist("  ", no_match=True)),
            "wrong key": wrong_key,
            "surrogate summary": holding(artist(summary="\ud800")),
            "surrogate cover": Overrides(artists={}, covers={"k": "\ud800.jpg"}),
        }
        for label, bad in cases.items():
            with self.subTest(case=label):
                self.refused(bad)

    def test_a_surrogate_name_is_refused_and_printable(self) -> None:
        bad = Overrides(artists={"x": artist("\ud800x", no_match=True)}, covers={})
        with self.assertRaises(ln_overrides.OverrideError) as caught:
            ln_overrides.validate(bad)
        str(caught.exception).encode("utf-8")


class BareNameTest(unittest.TestCase):
    def test_refused_and_accepted_names(self) -> None:
        refused = ["", ".", "..", ".hidden", "a..b", "a/b", "a\\b"]
        refused += ["a\x00b", "a\nb", "a\x7fb", "a\tb"]
        for bad in refused:
            with self.subTest(bad=bad):
                self.assertFalse(ln_overrides.is_bare_name(bad))
        for good in ("a.jpg", "café.png", "cover-catalog-1.jpg"):
            with self.subTest(good=good):
                self.assertTrue(ln_overrides.is_bare_name(good))


class LoadTest(unittest.TestCase):
    def test_an_absent_file_is_empty(self) -> None:
        self.assertEqual(ln_overrides.load(make_paths(self)), EMPTY)

    def test_a_hand_edited_file_with_comments_loads(self) -> None:
        text = (
            "# my notes\n"
            f'[artist."{ARTIST}"]  # the band\n'
            f'mbid = "{MBID_1}"\n'
            "# a comment between keys\n"
            'summary = "Hand written."\n'
            '\n[cover."catalog-1700000001"]\nimage = "c.png"\n'
        )
        loaded = load_text(self, text)
        self.assertEqual(
            loaded.artists[ln_names.artist_key(ARTIST)],
            artist(mbid=MBID_1, summary="Hand written."),
        )
        self.assertEqual(loaded.covers, {"catalog-1700000001": "c.png"})

    def test_an_uppercase_mbid_loads_lower_cased(self) -> None:
        loaded = load_text(self, f'[artist."A"]\nmbid = "{MBID_1.upper()}"\n')
        self.assertEqual(loaded.artists[ln_names.artist_key("A")].mbid, MBID_1)

    def test_no_match_false_with_an_mbid_is_fine(self) -> None:
        loaded = load_text(self, f'[artist."A"]\nmbid = "{MBID_1}"\nno_match = false\n')
        self.assertFalse(loaded.artists[ln_names.artist_key("A")].no_match)

    def test_an_unreadable_file_is_refused(self) -> None:
        paths = make_paths(self)
        paths.root.mkdir(parents=True)
        paths.overrides_file.write_bytes(b"\xff\xfe")
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.load(paths)

    def test_a_directory_in_its_place_is_refused(self) -> None:
        paths = make_paths(self)
        paths.overrides_file.mkdir(parents=True)
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.load(paths)


class RefusalTest(unittest.TestCase):
    def test_both_mbid_and_no_match_names_the_entry(self) -> None:
        message = refusal(self, f'[artist."A"]\nmbid = "{MBID_1}"\nno_match = true\n')
        self.assertIn('artist "A"', message)

    def test_an_mbid_is_checked_by_the_one_musicbrainz_check(self) -> None:
        # One MBID pattern, `ln_musicbrainz.valid_mbid`, for every reader.
        with mock.patch.object(ln_musicbrainz, "valid_mbid", return_value=False):
            message = refusal(self, f'[artist."A"]\nmbid = "{MBID_1}"\n')
        self.assertIn('artist "A"', message)

    def test_an_invalid_mbid_is_named_but_never_quoted(self) -> None:
        message = refusal(self, '[artist."A"]\nmbid = "SECRET-NOT-A-UUID"\n')
        self.assertIn('artist "A"', message)
        self.assertNotIn("SECRET", message)

    def test_a_photo_that_is_not_a_bare_name_is_refused(self) -> None:
        # Each escape is TOML source for a value: slash, dot-dot, backslash, NUL, empty.
        for bad in (
            "evil/a.jpg",
            "../evil.jpg",
            "..",
            "evil\\\\a.jpg",
            "evil\\u0000",
            "",
        ):
            with self.subTest(bad=bad):
                message = refusal(self, f'[artist."A"]\nphoto = "{bad}"\n')
                self.assertIn('artist "A"', message)
                self.assertNotIn("evil", message)

    def test_a_cover_key_that_is_not_a_bare_name_is_refused(self) -> None:
        message = refusal(self, '[cover."a/b"]\nimage = "evil.png"\n')
        self.assertIn('cover "a/b"', message)
        self.assertNotIn("evil", message)

    def test_a_cover_image_that_is_not_a_bare_name_is_refused(self) -> None:
        message = refusal(self, '[cover."catalog-1"]\nimage = "../evil.png"\n')
        self.assertIn('cover "catalog-1"', message)
        self.assertNotIn("evil", message)

    def test_wrong_value_types_are_refused(self) -> None:
        cases = (
            "mbid = 3",
            'no_match = "yes"',
            "summary = 3",
            "photo = 3",
            "photo_credit = 3",
            "surprise = 1",
        )
        for line in cases:
            with self.subTest(line=line):
                self.assertIn('artist "A"', refusal(self, f'[artist."A"]\n{line}\n'))

    def test_wrong_table_shapes_are_refused(self) -> None:
        cases = (
            ("artist = 3\n", "artist"),
            ("cover = 3\n", "cover"),
            ("[artist]\nA = 3\n", 'artist "A"'),
            ("[cover]\nk = 3\n", 'cover "k"'),
            ('[cover."k"]\nimage = 3\n', 'cover "k"'),
            ('[cover."k"]\nimage = "a.jpg"\nextra = 1\n', 'cover "k"'),
            ('[cover."k"]\n', 'cover "k"'),
            ("surprise = 1\n", "surprise"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertIn(expected, refusal(self, text))

    def test_invalid_toml_is_refused(self) -> None:
        self.assertIn("not valid TOML", refusal(self, "[artist\n"))

    def test_two_names_with_one_key_are_refused(self) -> None:
        text = (
            '[artist."The Paper Lanterns"]\nno_match = true\n'
            '[artist."the paper lanterns!"]\nno_match = true\n'
        )
        self.assertIn("same artist", refusal(self, text))

    def test_a_blank_name_is_refused(self) -> None:
        self.assertIn("is blank", refusal(self, '[artist."  "]\nno_match = true\n'))

    def test_a_name_of_punctuation_only_is_read(self) -> None:
        loaded = load_text(self, '[artist."!!!"]\nno_match = true\n')
        self.assertTrue(loaded.artists["!!!"].no_match)


class WithArtistTest(unittest.TestCase):
    def test_a_new_artist_is_added(self) -> None:
        self.assertEqual(ln_overrides.with_artist(EMPTY, FULL), holding(FULL))

    def test_an_mbid_replaces_no_match(self) -> None:
        start = holding(artist(no_match=True, summary="kept"))
        merged = ln_overrides.with_artist(start, artist(mbid=MBID_1))
        self.assertEqual(
            merged.artists[ln_names.artist_key(ARTIST)],
            artist(mbid=MBID_1, summary="kept"),
        )

    def test_no_match_replaces_an_mbid(self) -> None:
        start = holding(artist(mbid=MBID_1))
        merged = ln_overrides.with_artist(start, artist(no_match=True))
        self.assertEqual(
            merged.artists[ln_names.artist_key(ARTIST)], artist(no_match=True)
        )

    def test_unset_fields_keep_the_existing_ones(self) -> None:
        merged = ln_overrides.with_artist(holding(FULL), artist(summary="new"))
        got = merged.artists[ln_names.artist_key(ARTIST)]
        self.assertEqual(got.summary, "new")
        self.assertEqual(got.mbid, MBID_1)
        self.assertEqual(got.photo, FULL.photo)
        self.assertEqual(got.photo_credit, FULL.photo_credit)

    def test_the_input_is_not_mutated(self) -> None:
        start = holding(artist(no_match=True))
        ln_overrides.with_artist(start, artist(mbid=MBID_1))
        self.assertTrue(start.artists[ln_names.artist_key(ARTIST)].no_match)

    def test_an_override_with_both_is_refused(self) -> None:
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.with_artist(EMPTY, artist(mbid=MBID_1, no_match=True))

    def test_a_bad_mbid_or_photo_is_refused(self) -> None:
        for bad in (artist(mbid="nope"), artist(photo="a/b.jpg")):
            with self.subTest(bad=bad), self.assertRaises(ln_overrides.OverrideError):
                ln_overrides.with_artist(EMPTY, bad)

    def test_a_blank_name_is_refused(self) -> None:
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.with_artist(EMPTY, artist(" ", no_match=True))


class WithCoverTest(unittest.TestCase):
    def test_a_cover_is_added_and_replaced(self) -> None:
        one = ln_overrides.with_cover(EMPTY, "catalog-1", "a.jpg")
        two = ln_overrides.with_cover(one, "catalog-1", "b.jpg")
        self.assertEqual(one.covers, {"catalog-1": "a.jpg"})
        self.assertEqual(two.covers, {"catalog-1": "b.jpg"})

    def test_a_bad_file_name_or_key_is_refused(self) -> None:
        for key, name in (("catalog-1", "../a.jpg"), ("", "a.jpg"), ("a/b", "a.jpg")):
            with self.subTest(key=key, name=name):
                with self.assertRaises(ln_overrides.OverrideError):
                    ln_overrides.with_cover(EMPTY, key, name)


class CopyInTest(unittest.TestCase):
    def setUp(self) -> None:
        self.paths = make_paths(self)
        self.src = _ln_fixtures.temp_home(self)

    def source(self, name: str, data: bytes) -> Path:
        path = self.src / name
        path.write_bytes(data)
        return path

    def test_a_jpeg_is_copied_privately_and_named(self) -> None:
        name = ln_overrides.copy_in(self.paths, self.source("Me.JPG", JPEG), stem="artist-1a2b3c4d")  # fmt: skip
        self.assertEqual(name, "artist-1a2b3c4d.jpg")
        target = self.paths.overrides_dir / name
        self.assertEqual(target.read_bytes(), JPEG)
        if os.name == "posix":
            m = stat.S_IMODE
            self.assertEqual(
                (m(target.stat().st_mode), m(self.paths.overrides_dir.stat().st_mode)),
                (0o600, 0o700),
            )

    def test_a_png_and_a_webp_are_accepted(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        webp = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8
        for file, data in (("a.png", png), ("a.webp", webp)):
            with self.subTest(file=file):
                got = ln_overrides.copy_in(
                    self.paths, self.source(file, data), stem="s"
                )
                self.assertEqual(got, "s" + Path(file).suffix)

    def test_a_gif_is_refused(self) -> None:
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.copy_in(self.paths, self.source("a.gif", JPEG), stem="s")

    def test_an_oversize_file_is_refused(self) -> None:
        source = self.source("a.jpg", JPEG + b"\x00" * 100)
        with mock.patch.object(ln_overrides, "IMAGE_MAX_BYTES", 50):
            with self.assertRaises(ln_overrides.OverrideError):
                ln_overrides.copy_in(self.paths, source, stem="s")
        self.assertFalse((self.paths.overrides_dir / "s.jpg").exists())

    def test_a_text_file_named_jpg_is_refused(self) -> None:
        source = self.source("a.jpg", b"just some text")
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.copy_in(self.paths, source, stem="s")

    def test_a_missing_source_is_refused(self) -> None:
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.copy_in(self.paths, self.src / "none.jpg", stem="s")

    def test_a_stem_that_is_not_a_bare_name_is_refused(self) -> None:
        source = self.source("a.jpg", JPEG)
        for stem in ("../x", "a/b", "", "..", ".hidden", "a\nb"):
            with self.subTest(stem=stem):
                with self.assertRaises(ln_overrides.OverrideError):
                    ln_overrides.copy_in(self.paths, source, stem=stem)


class ReadSummaryTest(unittest.TestCase):
    def write(self, data: bytes) -> Path:
        path = _ln_fixtures.temp_home(self) / "s.txt"
        path.write_bytes(data)
        return path

    def test_utf8_text_is_returned_stripped(self) -> None:
        text = ln_overrides.read_summary(self.write("  Café band.\n".encode()))
        self.assertEqual(text, "Café band.")

    def test_oversize_is_refused(self) -> None:
        with mock.patch.object(ln_overrides, "SUMMARY_MAX_BYTES", 10):
            with self.assertRaises(ln_overrides.OverrideError):
                ln_overrides.read_summary(self.write(b"x" * 11))

    def test_not_utf8_empty_and_missing_are_refused(self) -> None:
        for data in (b"\xff\xfe", b"  \n"):
            with self.subTest(data=data):
                with self.assertRaises(ln_overrides.OverrideError):
                    ln_overrides.read_summary(self.write(data))
        with self.assertRaises(ln_overrides.OverrideError):
            ln_overrides.read_summary(self.write(b"x").parent / "none.txt")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
