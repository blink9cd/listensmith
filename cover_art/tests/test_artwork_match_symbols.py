"""A title with no letter, digit or mark is compared by its own text.

The defect this pins: the flatten keeps only letters, digits and combining marks, so a
title made of symbols alone ("+", "×", "÷", "=", "★", "!!!") reduced to the empty base,
and `pick_album` read every such title by one artist as a name match and returned
whichever came first. An artist whose albums are each one symbol would get the wrong
album's cover, stated as fact. Such a base is now its own NFKC, casefolded text, with
outer whitespace stripped and each inner run one space.

That choice is made before the spelling folds, so "&" stays apart from "And": folding
first would turn the ampersand into the word "and" and match the two.

Every name here is invented, never library data. A sibling of
`test_artwork_match_scripts.py` rather than more of it, because that file sits near the
per-file line cap.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parent.parent
# The pure matcher under test, and this folder for the offline tripwire.
sys.path[:0] = [str(_TOOL_ROOT / "src"), str(Path(__file__).resolve().parent)]

from artwork_match import (  # noqa: E402 - import follows the sys.path bootstrap above
    _MAX_NAME_CHARS,
    normalize,
    pick_album,
    same_artist_ids,
    split_name,
)
from _offline_guard import setUpModule, tearDownModule  # noqa: E402, F401 - the bootstrap above; unittest calls the hooks by name

#: The invented artist every candidate below is credited to.
_ARTIST = "The Paper Lanterns"


def _pick(names: list[str], album: str) -> str | None:
    """The `collectionName` `pick_album` chooses for `album` from same-artist `names`."""
    pool = [{"artistName": _ARTIST, "collectionName": name} for name in names]
    chosen = pick_album(pool, artist=_ARTIST, album=album, year=None, tracks=None)
    return None if chosen is None else str(chosen["collectionName"])


class SymbolTitlePickTest(unittest.TestCase):
    """`pick_album` tells one symbol title from another by the same artist."""

    def test_the_wanted_symbol_title_is_chosen_when_it_is_not_first(self) -> None:
        self.assertEqual(_pick(["+", "×"], "×"), "×")

    def test_a_different_symbol_title_is_not_chosen(self) -> None:
        self.assertIsNone(_pick(["+", "×"], "÷"))

    def test_a_symbol_title_with_an_edition_qualifier_is_still_its_album(self) -> None:
        # The symbols are the base and "(Deluxe)" the qualifier, as for any title.
        self.assertEqual(_pick(["× (Deluxe)", "+ (Deluxe)"], "+"), "+ (Deluxe)")

    def test_two_symbol_bases_with_one_qualifier_stay_two_albums(self) -> None:
        self.assertEqual(_pick(["+ (Live)", "× (Live)"], "× (Live)"), "× (Live)")

    def test_a_bracketed_symbol_title_is_not_another_one(self) -> None:
        # The whole name has no word character, so it is compared whole: the brackets
        # are not read as a qualifier that would leave both bases empty.
        self.assertIsNone(_pick(["(+)"], "(×)"))
        self.assertEqual(_pick(["(+)", "(×)"], "(×)"), "(×)")


class AmpersandIsNotAndTest(unittest.TestCase):
    """The no-word-character test runs before "&" is folded to "and"."""

    def test_an_ampersand_title_is_not_the_word_and(self) -> None:
        self.assertNotEqual(normalize("&"), normalize("And"))
        self.assertIsNone(_pick(["And"], "&"))
        self.assertIsNone(_pick(["&"], "And"))

    def test_an_ampersand_title_still_matches_itself(self) -> None:
        self.assertEqual(_pick(["And", "&"], "&"), "&")

    def test_an_ampersand_between_words_still_folds(self) -> None:
        self.assertEqual(normalize("Salt & Brine"), normalize("Salt and Brine"))


class SymbolSpellingTest(unittest.TestCase):
    """One symbol title spelled two ways is still one title."""

    def test_a_full_width_symbol_is_its_ascii_form(self) -> None:
        self.assertEqual(normalize("＋"), normalize("+"))
        self.assertEqual(normalize("！！！"), "!!!")
        self.assertEqual(_pick(["×", "＋"], "+"), "＋")

    def test_an_emoji_selector_does_not_change_the_title(self) -> None:
        # The selector is deleted before the no-word-character test, so a name whose
        # only mark was a selector takes the symbol comparison too.
        self.assertEqual(normalize("★️"), normalize("★"))
        self.assertEqual(normalize("★️"), "★")

    def test_outer_whitespace_is_ignored(self) -> None:
        self.assertEqual(normalize(" + "), normalize("+"))
        self.assertEqual(normalize("+ "), "+")

    def test_an_inner_whitespace_run_is_one_space(self) -> None:
        self.assertEqual(normalize("+  \t+"), "+ +")


class EmptyBaseTest(unittest.TestCase):
    """A base with nothing in it at all is still the empty base, as it always was."""

    def test_a_title_that_is_only_a_qualifier_keeps_an_empty_base(self) -> None:
        self.assertEqual(split_name("(Live)"), ("", "live"))

    def test_two_qualifier_only_titles_are_told_apart_by_the_qualifier(self) -> None:
        self.assertIsNone(_pick(["(Demo)"], "(Live)"))
        self.assertEqual(_pick(["(Demo)", "(Live)"], "(Live)"), "(Live)")

    def test_a_blank_name_has_an_empty_base(self) -> None:
        self.assertEqual(split_name(" \t"), ("", ""))


class SymbolArtistIdsTest(unittest.TestCase):
    """`same_artist_ids` reads a symbol-only artist by its own text too."""

    def test_a_symbol_artist_lends_only_its_own_id(self) -> None:
        pool = [
            {"artistId": 1, "artistName": "???"},
            {"artistId": 2, "artistName": " "},
            {"artistId": 3, "artistName": "!!!"},
        ]
        self.assertEqual(same_artist_ids(pool, artist="!!!"), [3])


class SymbolBoundTest(unittest.TestCase):
    """The symbol comparison text is bounded like every other."""

    def test_a_long_symbol_name_reads_only_the_first_cap_characters(self) -> None:
        self.assertEqual(normalize("+" * (_MAX_NAME_CHARS * 3)), "+" * _MAX_NAME_CHARS)


if __name__ == "__main__":
    unittest.main()
