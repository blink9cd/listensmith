"""Tests for ln_names: the artist key and the two cover keys."""

from __future__ import annotations

import time
import unittest
from typing import Literal

import _ln_fixtures
import cover_art  # noqa: F401 - its import puts artwork_match on sys.path
import ln_names
import stdio_utf8
from hypothesis import given
from hypothesis import strategies as st

#: A name far past the bound, and how many key calls on one must finish in the budget: the
#: quadratic strip took seconds for one such call, the bounded key takes microseconds.
_LONG_NAME_CHARS = 10_000
_LONG_NAME_CALLS = 20
_LONG_NAME_BUDGET_S = 1.0
#: The Unicode category of every combining mark, typed as the strategy takes it.
_MARKS: tuple[Literal["M"], ...] = ("M",)


class ArtistKeyTest(unittest.TestCase):
    def test_a_plain_name_keys_lower_cased_and_single_spaced(self) -> None:
        self.assertEqual(ln_names.artist_key(_ln_fixtures.ARTIST), "the paper lanterns")

    def test_ignores_case(self) -> None:
        self.assertEqual(
            ln_names.artist_key("THE PAPER LANTERNS"),
            ln_names.artist_key("the paper lanterns"),
        )

    def test_punctuation_runs_become_one_space(self) -> None:
        self.assertEqual(
            ln_names.artist_key("  The -- Paper, Lanterns!  "), "the paper lanterns"
        )

    def test_two_non_latin_names_do_not_collide(self) -> None:
        # Invented names in two scripts; the ASCII-only key gave both "".
        han, cyrillic = "\u6728\u66fd\u6c34", "\u0422\u0438\u0448\u044c"
        self.assertNotEqual(ln_names.artist_key(han), ln_names.artist_key(cyrillic))
        self.assertEqual(ln_names.artist_key(cyrillic), cyrillic.casefold())

    def test_a_non_latin_name_keys_by_its_own_letters(self) -> None:
        name = "\u6728\u66fd\u6c34"
        self.assertEqual(ln_names.artist_key(name), name)

    def test_an_accented_letter_is_kept(self) -> None:
        self.assertEqual(
            ln_names.artist_key("Br\u00f8nja Fj\u00f6rd"), "br\u00f8nja fj\u00f6rd"
        )

    def test_a_decomposed_accent_keys_as_the_composed_one(self) -> None:
        self.assertEqual(
            ln_names.artist_key("Fjo\u0308rd"), ln_names.artist_key("Fj\u00f6rd")
        )

    def test_a_combining_mark_stays_inside_its_word(self) -> None:
        # Devanagari vowel signs are marks, not letters: they must not split the word.
        name = "\u0915\u093f\u0924\u093e\u092c"
        self.assertEqual(ln_names.artist_key(name), name)

    def test_a_qualifier_is_kept(self) -> None:
        self.assertNotEqual(
            ln_names.artist_key("The Lamplighters (UK)"),
            ln_names.artist_key("The Lamplighters"),
        )
        self.assertEqual(
            ln_names.artist_key("The Lamplighters (UK)"), "the lamplighters uk"
        )

    def test_an_ampersand_keys_as_and(self) -> None:
        for spelling in ("Peter Bjorn & John", "Peter Bjorn&John"):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    ln_names.artist_key(spelling),
                    ln_names.artist_key("Peter Bjorn and John"),
                )

    def test_a_plus_is_a_separator_not_and(self) -> None:
        # cover_art's matcher folds only "&", so a "+" fold would merge names that
        # schema 1 of the keys kept apart.
        self.assertNotEqual(ln_names.artist_key("A+"), ln_names.artist_key("A and"))
        self.assertNotEqual(ln_names.artist_key("+44"), ln_names.artist_key("And 44"))
        self.assertEqual(ln_names.artist_key("A+"), "a")

    def test_punctuation_alone_keys_by_its_text_before_the_folds(self) -> None:
        keys = {ln_names.artist_key(t) for t in ("&", "&&", "+", "+/-", "And")}
        self.assertEqual(len(keys), 5)
        self.assertEqual(ln_names.artist_key("+/-"), "+/-")
        self.assertEqual(ln_names.artist_key(" &  & "), "& &")
        self.assertNotEqual(ln_names.artist_key("+"), ln_names.artist_key("&"))
        self.assertNotEqual(ln_names.artist_key("&"), ln_names.artist_key("And"))

    def test_a_fullwidth_ampersand_keys_as_and(self) -> None:
        self.assertEqual(ln_names.artist_key("A \uff06 B"), "a and b")

    def test_an_apostrophe_inside_a_word_joins_it(self) -> None:
        for apostrophe in ("'", "\u2019", "\u02bc"):
            with self.subTest(apostrophe=apostrophe):
                self.assertEqual(
                    ln_names.artist_key(f"Writer{apostrophe}s Block"),
                    ln_names.artist_key("Writers Block"),
                )
        self.assertEqual(ln_names.artist_key("Don't"), "dont")

    def test_a_name_of_apostrophes_only_keys_by_its_text(self) -> None:
        self.assertEqual(ln_names.artist_key("''"), "''")

    def test_a_name_of_punctuation_only_keys_by_its_text(self) -> None:
        self.assertEqual(ln_names.artist_key("!!!"), "!!!")
        self.assertEqual(ln_names.artist_key(" ?!  ?! "), "?! ?!")
        self.assertNotEqual(ln_names.artist_key("!!!"), ln_names.artist_key("???"))

    def test_only_a_blank_name_keys_empty(self) -> None:
        for blank in ("", "   ", "\t\n"):
            with self.subTest(blank=blank):
                self.assertEqual(ln_names.artist_key(blank), "")

    def test_a_key_never_holds_the_field_separator(self) -> None:
        for name in ("a\x1fb", "!\x1f!", "\x1f"):
            with self.subTest(name=name):
                self.assertNotIn("\x1f", ln_names.artist_key(name))

    def test_the_key_reads_only_the_first_name_max_chars(self) -> None:
        bound = ln_names.NAME_MAX_CHARS
        base = "a" * bound
        self.assertEqual(ln_names.artist_key(base + "b"), ln_names.artist_key(base))

    def test_a_long_bracket_run_keys_in_linear_time(self) -> None:
        # The schema-1 key's qualifier strip is quadratic: 10,000 "(" took seconds a call.
        started = time.perf_counter()
        for _ in range(_LONG_NAME_CALLS):
            ln_names.artist_key("(" * _LONG_NAME_CHARS)
            ln_names.album_cover_key("(" * _LONG_NAME_CHARS, "[" * _LONG_NAME_CHARS)
        self.assertLess(time.perf_counter() - started, _LONG_NAME_BUDGET_S)

    def test_the_bound_is_cover_arts_own(self) -> None:
        import artwork_match

        self.assertEqual(
            ln_names.NAME_MAX_CHARS,
            artwork_match._MAX_NAME_CHARS,  # noqa: SLF001 - pins the copy to its source
        )


class ArtistKeyIdempotenceTest(unittest.TestCase):
    """`review` prints a key in place of a name holding controls; it must key to itself."""

    @given(st.text(max_size=60))
    def test_a_key_keys_to_itself(self, name: str) -> None:
        key = ln_names.artist_key(name)
        self.assertEqual(ln_names.artist_key(key), key)

    def test_the_key_of_a_worded_name_with_controls_holds_none(self) -> None:
        for name in ("Velvet\x1b]8;; Orchard\u202e", "Shir\u200f Hadash"):
            with self.subTest(name=name):
                key = ln_names.artist_key(name)
                self.assertEqual(stdio_utf8.spell_unsafe(key), key)


class CoverKeyTest(unittest.TestCase):
    def test_album_key_ignores_case_and_punctuation(self) -> None:
        self.assertEqual(
            ln_names.album_cover_key("The Paper Lanterns", "Harbor Lights"),
            ln_names.album_cover_key("the paper lanterns", "Harbor Lights!"),
        )

    def test_album_key_folds_the_ampersand_and_the_apostrophe(self) -> None:
        self.assertEqual(
            ln_names.album_cover_key("Peter Bjorn & John", "Writer's Block"),
            ln_names.album_cover_key("Peter Bjorn and John", "Writers Block"),
        )

    def test_album_key_keeps_the_qualifier(self) -> None:
        self.assertNotEqual(
            ln_names.album_cover_key("A", "Harbor Lights (Teal)"),
            ln_names.album_cover_key("A", "Harbor Lights (Gold)"),
        )

    def test_album_key_tells_non_latin_albums_apart(self) -> None:
        self.assertNotEqual(
            ln_names.album_cover_key("A", "\u6728\u66fd\u6c34"),
            ln_names.album_cover_key("A", "\u0422\u0438\u0448\u044c"),
        )

    def test_legacy_album_key_is_the_schema_1_hash(self) -> None:
        # Recorded from schema 1's rule (the hash of "a", the separator and "one"),
        # never from the live matcher, which no longer reads names that way.
        self.assertEqual(
            ln_names.legacy_album_cover_key("A", "One (Gold)"), "album-a084d8ba4aad1303"
        )
        self.assertEqual(
            ln_names.legacy_album_cover_key("A", "One (Gold)"),
            ln_names.legacy_album_cover_key("A", "One (Teal)"),
        )

    def test_legacy_album_key_is_bounded(self) -> None:
        bound = ln_names.NAME_MAX_CHARS
        self.assertEqual(
            ln_names.legacy_album_cover_key("A", "(" * bound + "x"),
            ln_names.legacy_album_cover_key("A", "(" * bound),
        )

    def test_album_key_shape(self) -> None:
        key = ln_names.album_cover_key("The Paper Lanterns", "Night Ferry")
        self.assertRegex(key, r"^album-[0-9a-f]{16}$")

    def test_different_albums_differ(self) -> None:
        self.assertNotEqual(
            ln_names.album_cover_key("A", "One"), ln_names.album_cover_key("A", "Two")
        )

    def test_catalog_key(self) -> None:
        self.assertEqual(ln_names.catalog_cover_key("1700000001"), "catalog-1700000001")

    def test_catalog_key_refuses_non_digits(self) -> None:
        for bad in ("17/../x", "", "12 3", "²"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ln_names.catalog_cover_key(bad)


#: Key schema 1 is stored on disk, so its keys are frozen: a moved key strands the cover
#: stored under it. Each value was recorded from `legacy_album_cover_key` before
#: `cover_art`'s matcher learned every script, so these prove the freeze; the names are
#: invented.
_SCHEMA_1_KEYS = (
    (("Björk Lantern", "Harbor Lights"), "album-8db1b7b710cadaba"),
    (("Björk Lantern", "Harbor Lights"), "album-dc84fe55ebdba096"),
    (("Тишь", "Ночь (Gold)"), "album-ffe679bb831c95b6"),
    (("木曽水", "夜航"), "album-ffe679bb831c95b6"),
    (("A", "Harbor Lights (Teal)"), "album-c1b2b21e7b4aec17"),
    (("A", "Harbor Lights（Teal）"), "album-01905b3e5b8b5196"),
    (("Peter Bjorn & John", "Writer's Block"), "album-cbc293a16f84d0df"),
)  # fmt: skip


class LegacyKeyFreezeTest(unittest.TestCase):
    def test_the_schema_1_keys_are_the_ones_recorded(self) -> None:
        for (artist, album), expected in _SCHEMA_1_KEYS:
            with self.subTest(artist=artist, album=album):
                self.assertEqual(
                    ln_names.legacy_album_cover_key(artist, album), expected
                )


class OneCharacterRuleTest(unittest.TestCase):
    """The key and `cover_art`'s matcher judge a word character by one rule."""

    # Any character, plus the marks drawn on purpose: the default draw favors low code
    # points, where a mark is rare, and the mark clause is the half most likely to drift.
    @given(st.characters() | st.characters(categories=_MARKS))
    def test_both_rules_agree_on_every_character(self, char: str) -> None:
        import artwork_match  # after cover_art's import has put it on the path

        self.assertEqual(
            ln_names._is_word_character(char),  # noqa: SLF001 - pins the copy
            artwork_match._is_word_character(char),  # noqa: SLF001 - to its source
        )


class IsCoverKeyTest(unittest.TestCase):
    def test_both_key_shapes_are_cover_keys(self) -> None:
        self.assertTrue(ln_names.is_cover_key("catalog-1700000001"))
        album = ln_names.album_cover_key("The Paper Lanterns", "Night Ferry")
        self.assertTrue(ln_names.is_cover_key(album))

    def test_anything_else_is_not(self) -> None:
        for bad in ("catalog-", "catalog-12a", "album-123", "album-" + "g" * 16, "x"):
            with self.subTest(bad=bad):
                self.assertFalse(ln_names.is_cover_key(bad))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
