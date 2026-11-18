"""Tests for ln_names: a name the spelling folds erase keys by its own text."""

from __future__ import annotations

import unittest

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures  # noqa: F401 - imported first: puts src and the libraries on sys.path
import cover_art  # noqa: F401 - its import puts artwork_match on sys.path
import ln_names
from hypothesis import given
from hypothesis import strategies as st

#: U+02BC MODIFIER LETTER APOSTROPHE: a letter, so it passes the word test, and an
#: apostrophe, so the spelling folds delete it.
_MODIFIER = "ʼ"
#: What a name the folds erase can be made of: the modifier apostrophe, the other two
#: apostrophes the folds delete, a selector, punctuation, and whitespace.
_ERASED_ALPHABET = (_MODIFIER, "'", "’", "️", "!", "+", " ", " ", "\t")


class ErasedNameKeyTest(unittest.TestCase):
    def test_two_names_of_deleted_letters_alone_key_apart_and_not_empty(self) -> None:
        one, two = ln_names.artist_key(_MODIFIER), ln_names.artist_key(_MODIFIER * 2)
        self.assertEqual(one, _MODIFIER)
        self.assertEqual(two, _MODIFIER * 2)
        self.assertNotEqual(one, two)

    def test_a_deleted_letter_beside_other_apostrophes_keys_by_its_text(self) -> None:
        keys = {
            ln_names.artist_key(name)
            for name in (_MODIFIER, f"{_MODIFIER}'", f"{_MODIFIER}’", f" {_MODIFIER}! ")
        }
        self.assertEqual(
            keys, {_MODIFIER, f"{_MODIFIER}'", f"{_MODIFIER}’", f"{_MODIFIER}!"}
        )

    def test_its_selector_is_still_deleted_first(self) -> None:
        self.assertEqual(ln_names.artist_key(f"{_MODIFIER}️"), _MODIFIER)

    def test_a_name_with_a_letter_the_folds_keep_is_unchanged(self) -> None:
        self.assertEqual(ln_names.artist_key(f"Don{_MODIFIER}t"), "dont")

    def test_two_albums_of_deleted_letters_alone_have_two_cover_keys(self) -> None:
        self.assertNotEqual(
            ln_names.album_cover_key("A", _MODIFIER),
            ln_names.album_cover_key("A", _MODIFIER * 2),
        )

    def test_the_key_is_what_the_matcher_reads(self) -> None:
        import artwork_match

        for name in (_MODIFIER, f"{_MODIFIER}{_MODIFIER}", f"{_MODIFIER}'!"):
            with self.subTest(name=ascii(name)):
                self.assertEqual(ln_names.name_key(name), artwork_match.normalize(name))

    @given(st.text(st.sampled_from(_ERASED_ALPHABET), max_size=12))
    def test_a_key_of_such_a_name_keys_to_itself(self, name: str) -> None:
        key = ln_names.artist_key(name)
        self.assertEqual(ln_names.artist_key(key), key)

    @given(st.text(st.sampled_from(_ERASED_ALPHABET), max_size=12))
    def test_only_a_name_blank_without_its_selectors_keys_empty(
        self, name: str
    ) -> None:
        blank = not name.replace("️", "").strip()
        self.assertEqual(ln_names.artist_key(name) == "", blank)


#: Key schema 4 is stored on disk as overrides-file cover keys, so its album keys are
#: frozen. Each value was recorded from `album_cover_key` before a name the folds erase
#: keyed by its own text; the names are invented.
_SCHEMA_4_KEYS = (
    (("A", "ʼ"), "album-69fc94c033d1f48c"),
    (("A", "ʼʼ"), "album-69fc94c033d1f48c"),
    (("Ζωΐ Lantern", "Harbor Lights"), "album-70a238115beafd22"),
    (("The Paper Lanterns", "Night Ferry"), "album-b029468dfbf72450"),
)  # fmt: skip


class Schema4KeyFreezeTest(unittest.TestCase):
    def test_the_schema_4_keys_are_the_ones_recorded(self) -> None:
        for (artist, album), expected in _SCHEMA_4_KEYS:
            with self.subTest(artist=ascii(artist), album=ascii(album)):
                self.assertEqual(
                    ln_names.schema_4_album_cover_key(artist, album), expected
                )

    def test_the_schema_4_name_erased_a_modifier_apostrophe(self) -> None:
        name = ln_names._schema_4_name  # noqa: SLF001 - the frozen rule has no public name
        self.assertEqual(name(_MODIFIER), "")
        self.assertEqual(name("ᾂ́"), "ἂί")
        self.assertEqual(name("!!!"), "!!!")

    def test_the_schema_4_key_is_bounded(self) -> None:
        bound = ln_names.NAME_MAX_CHARS
        self.assertEqual(
            ln_names.schema_4_album_cover_key("A", "a" * bound + "b"),
            ln_names.schema_4_album_cover_key("A", "a" * bound),
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
