"""Tests for ln_names: the artist key and the two cover keys."""

from __future__ import annotations

import time
import unittest
from typing import Literal

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import cover_art  # noqa: F401 - its import puts artwork_match on sys.path
import ln_names
import stdio_utf8
from hypothesis import assume, example, given
from hypothesis import strategies as st

#: A name far past the bound, and how many key calls on one must finish in the budget: the
#: quadratic strip took seconds for one such call, the bounded key takes microseconds.
_LONG_NAME_CHARS = 10_000
_LONG_NAME_CALLS = 20
_LONG_NAME_BUDGET_S = 1.0
#: The Unicode category of every combining mark, typed as the strategy takes it.
_MARKS: tuple[Literal["M"], ...] = ("M",)
#: A variation selector from each end of both ranges: emoji/text, then ideographic.
_SELECTORS = ("\ufe00", "\ufe0e", "\ufe0f", "\U000e0100", "\U000e01ef")
#: Letters that casefold into a base and separate marks (or an iota) that NFKC composes
#: again: Latin, Greek with dialytika, and polytonic Greek with an ypogegrammeni. A plain
#: text strategy rarely draws one before a mark, so the property draws them on purpose.
_CASEFOLD_DECOMPOSES = (
    "\u01f0", "\u1e96", "\u0390", "\u03b0", "\u1f50", "\u1fb7", "\u1f82", "\u1ff7",
)  # fmt: skip
#: The marks that compose with what casefold split off: grave, acute, diaeresis, caron,
#: psili and perispomeni. Drawn among every mark they are too rare, and the other marks
#: stand between a letter and its own, so the property draws from these alone.
_COMPOSING_MARKS = ("\u0300", "\u0301", "\u0308", "\u030c", "\u0313", "\u0342")
#: The apostrophes the spelling folds delete, which can leave a letter beside a mark.
_APOSTROPHES = ("'", "’", "ʼ")
#: The property's whole alphabet: casefold's splitting letters, the marks they meet, a
#: plain letter, and the apostrophes that can stand between a letter and its mark.
_CASEFOLD_ALPHABET = _CASEFOLD_DECOMPOSES + _COMPOSING_MARKS + ("r",) + _APOSTROPHES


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

    @given(st.text(st.characters() | st.sampled_from(_SELECTORS), max_size=60))
    def test_a_key_of_a_name_with_selectors_keys_to_itself(self, name: str) -> None:
        key = ln_names.artist_key(name)
        self.assertEqual(ln_names.artist_key(key), key)

    @given(st.text(st.sampled_from(_CASEFOLD_ALPHABET), max_size=20))
    def test_a_key_of_letters_casefold_splits_keys_to_itself(self, name: str) -> None:
        key = ln_names.artist_key(name)
        self.assertEqual(ln_names.artist_key(key), key)

    def test_a_stacked_iota_and_acute_keys_composed(self) -> None:
        # Casefold splits the iota off U+1F82, and the acute then composes with it.
        self.assertEqual(ln_names.artist_key("ᾂ́"), "ἂί")
        self.assertEqual(ln_names.artist_key("ἂί"), "ἂί")

    def test_an_accent_left_beside_a_letter_by_a_deleted_apostrophe_composes(
        self,
    ) -> None:
        # Deleting the apostrophe puts the acute after the "r"; the key composes them.
        self.assertEqual(ln_names.artist_key("Writer’́s"), "writeŕs")
        self.assertEqual(ln_names.artist_key("writeŕs"), "writeŕs")

    def test_a_letter_casefold_decomposes_keys_as_its_composed_self(self) -> None:
        for name in ("ΐ", "ǰ", "ẖ"):
            with self.subTest(name=ascii(name)):
                self.assertEqual(ln_names.artist_key(name), name)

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


class VariationSelectorTest(unittest.TestCase):
    """A selector chooses how a character is drawn, never which name it spells."""

    def test_two_emoji_only_names_stay_apart(self) -> None:
        self.assertNotEqual(
            ln_names.artist_key("\u2764\ufe0f"), ln_names.artist_key("\u2b50\ufe0f")
        )
        self.assertNotEqual(
            ln_names.album_cover_key("\u2764\ufe0f", "A"),
            ln_names.album_cover_key("\u2b50\ufe0f", "A"),
        )

    def test_a_name_keys_the_same_with_and_without_a_selector(self) -> None:
        self.assertEqual(ln_names.artist_key("I \u2764\ufe0f NY"), "i ny")
        self.assertEqual(ln_names.artist_key("I \u2764 NY"), "i ny")
        self.assertEqual(
            ln_names.album_cover_key("I \u2764\ufe0f NY", "Harbor Lights"),
            ln_names.album_cover_key("I \u2764 NY", "Harbor Lights"),
        )

    def test_an_emoji_only_name_keys_by_its_text_without_the_selector(self) -> None:
        # The selector is deleted before the punctuation-only fallback is judged, so
        # the emoji with its selector and without it are one artist.
        self.assertEqual(ln_names.artist_key("\u2764\ufe0f"), "\u2764")
        self.assertEqual(ln_names.artist_key("\u2764"), "\u2764")

    def test_every_selector_of_both_ranges_is_deleted(self) -> None:
        for selector in _SELECTORS:
            with self.subTest(selector=ascii(selector)):
                self.assertEqual(
                    ln_names.artist_key(f"\u6f22{selector}\u5b57"), "\u6f22\u5b57"
                )

    def test_a_name_of_selectors_alone_keys_empty(self) -> None:
        self.assertEqual(ln_names.artist_key("".join(_SELECTORS)), "")

    def test_selectors_do_not_count_against_the_bound(self) -> None:
        # Deleted before the name is cut, as cover_art's matcher does.
        base = "a" * ln_names.NAME_MAX_CHARS
        self.assertEqual(
            ln_names.artist_key("\ufe0f" * 8 + base + "b"), ln_names.artist_key(base)
        )


#: Key schema 2 is stored on disk as overrides-file cover keys, so its album keys are
#: frozen. Each value was recorded from `album_cover_key` before it deleted variation
#: selectors; the names are invented.
_SCHEMA_2_KEYS = (
    (("I \u2764\ufe0f NY", "Harbor Lights"), "album-f041a4755b76a74b"),
    (("\u2764\ufe0f", "\u2b50\ufe0f"), "album-b2f397fe1f8d5edb"),
    (("A", "\u6f22\U000e0100\u5b57"), "album-cca16bdba62287b3"),
    (("The Paper Lanterns", "Night Ferry"), "album-b029468dfbf72450"),
    (("Caf\u00e9 Lantern", "Harbor Lights (Teal)"), "album-92884fac5d2e7ad6"),
)  # fmt: skip


class Schema2KeyFreezeTest(unittest.TestCase):
    def test_the_schema_2_keys_are_the_ones_recorded(self) -> None:
        for (artist, album), expected in _SCHEMA_2_KEYS:
            with self.subTest(artist=ascii(artist), album=ascii(album)):
                self.assertEqual(
                    ln_names.schema_2_album_cover_key(artist, album), expected
                )

    def test_the_schema_2_name_kept_the_selector(self) -> None:
        name = ln_names._schema_2_name  # noqa: SLF001 - the frozen rule has no public name
        self.assertEqual(name("I \u2764\ufe0f NY"), "i \ufe0f ny")
        self.assertEqual(name("\u2764\ufe0f"), "\ufe0f")
        self.assertEqual(name("!!!"), "!!!")

    def test_the_schema_2_key_is_bounded(self) -> None:
        bound = ln_names.NAME_MAX_CHARS
        self.assertEqual(
            ln_names.schema_2_album_cover_key("A", "a" * bound + "b"),
            ln_names.schema_2_album_cover_key("A", "a" * bound),
        )


#: Key schema 3 is stored on disk as overrides-file cover keys, so its album keys are
#: frozen. Each value was recorded from `album_cover_key` before it applied NFKC again
#: after casefold; the names are invented.
_SCHEMA_3_KEYS = (
    (("Ζωΐ Lantern", "Harbor Lights"), "album-5b64d4be473369d2"),
    (("A", "ᾂ́"), "album-1e92d6b9b8924104"),
    (("ǰ", "Night Ferry"), "album-3ac6d9aa38bd7637"),
    (("I ❤️ NY", "Harbor Lights"), "album-4f69ec6be32e48f3"),
    (("The Paper Lanterns", "Night Ferry"), "album-b029468dfbf72450"),
)  # fmt: skip


class Schema3KeyFreezeTest(unittest.TestCase):
    def test_the_schema_3_keys_are_the_ones_recorded(self) -> None:
        for (artist, album), expected in _SCHEMA_3_KEYS:
            with self.subTest(artist=ascii(artist), album=ascii(album)):
                self.assertEqual(
                    ln_names.schema_3_album_cover_key(artist, album), expected
                )

    def test_the_schema_3_name_left_what_casefold_split_apart(self) -> None:
        name = ln_names._schema_3_name  # noqa: SLF001 - the frozen rule has no public name
        self.assertEqual(name("ᾂ́"), "ἂί")
        self.assertEqual(name("ǰ"), "ǰ")
        self.assertEqual(name("I ❤️ NY"), "i ny")
        self.assertEqual(name("❤️"), "❤")

    def test_the_schema_3_key_is_bounded(self) -> None:
        bound = ln_names.NAME_MAX_CHARS
        self.assertEqual(
            ln_names.schema_3_album_cover_key("A", "a" * bound + "b"),
            ln_names.schema_3_album_cover_key("A", "a" * bound),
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

    def test_both_delete_the_same_selectors(self) -> None:
        import artwork_match

        self.assertEqual(
            ln_names._VARIATION_SELECTORS,  # noqa: SLF001 - pins the copy
            artwork_match._VARIATION_SELECTORS,  # noqa: SLF001 - to its source
        )

    @given(st.text(st.characters() | st.sampled_from(_SELECTORS), max_size=20))
    def test_both_delete_selectors_from_any_text_alike(self, text: str) -> None:
        import artwork_match

        self.assertEqual(
            ln_names._without_variation_selectors(text),  # noqa: SLF001 - pins the copy
            artwork_match._without_variation_selectors(text),  # noqa: SLF001 - its source
        )

    # The two fold steps a worded name takes in both: casefold with NFKC again after
    # it, and the words joined with NFKC once more. Drawn from any text and casefold's
    # splitting letters, their marks and the apostrophes, which a plain draw rarely meets.
    @given(st.text(st.characters() | st.sampled_from(_CASEFOLD_ALPHABET), max_size=20))
    def test_both_fold_case_alike_on_any_text(self, text: str) -> None:
        import artwork_match

        self.assertEqual(
            ln_names._fold_case(text),  # noqa: SLF001 - pins the copy
            artwork_match._fold_case(text),  # noqa: SLF001 - to its source
        )

    @given(st.text(st.characters() | st.sampled_from(_CASEFOLD_ALPHABET), max_size=20))
    def test_both_join_words_alike_on_any_text(self, text: str) -> None:
        import artwork_match

        self.assertEqual(
            ln_names._join_words(text),  # noqa: SLF001 - pins the copy
            artwork_match._join_words(text),  # noqa: SLF001 - to its source
        )

    # Where the two are meant to agree: a name with a letter or mark the folds keep,
    # and no bracket, so the matcher strips no qualifier. A name of apostrophes alone
    # differs by design: the matcher keeps a modifier apostrophe's own text.
    @given(st.text(st.sampled_from(_CASEFOLD_ALPHABET), max_size=20))
    @example("\u1f82\u0301")
    @example("Writer\u2019\u0301s")
    def test_a_worded_name_keys_as_the_matcher_reads_it(self, name: str) -> None:
        import artwork_match

        assume(any(c not in _APOSTROPHES for c in name))
        self.assertEqual(ln_names.name_key(name), artwork_match.normalize(name))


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
