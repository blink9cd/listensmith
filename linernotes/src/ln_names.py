"""The keys that name an artist and a cover in the cache and on disk.

An artist key keeps the letters, digits and marks of every script, casefolded after NFKC,
with every run of anything else collapsed to one space, so "The Paper Lanterns" and
"the paper lanterns!" are one artist, while two names in another script stay two and a
trailing qualifier ("(UK)") stays part of the name. Before the collapse it folds "&" to
the word "and" and deletes apostrophes, so "&" and "and" are one word, and "Writer's"
and "Writers" one name; "+" is a separator. First of all it deletes every variation
selector, so "I \u2764\ufe0f NY" and "I \u2764 NY" are one artist: a selector chooses how a
character is drawn, never which name it spells. The deletion, the folds and the character
rule copy `cover_art`'s matcher by intent, and tests hold the deletion, the character
rule and the two fold steps below equal to the matcher's. A name with no letter, digit
or mark keys by its own casefolded text, selectors already gone and judged before the
folds so "&" is not "and",
so "\u2764\ufe0f" keys as "\u2764", apart from "\u2b50\ufe0f". So does a name the folds
erase, as the matcher reads one: U+02BC MODIFIER LETTER APOSTROPHE is a letter, so "\u02bc"
passes the word test, and then the folds delete it, so without this every such name keyed
empty, one artist. Only a blank name keys empty. NFKC runs again after casefold and once
more on the finished key, as Unicode's caseless match does: casefold can split a letter
into a base and marks (or an iota), and a deleted apostrophe can leave a letter beside a
mark, which NFKC composes. Without them a key of "\u1f82\u0301" or
"Writer\u2019\u0301s" would not key to itself, and `review`'s pasted key relies on that.
A cover key is either `catalog-<digits>` (an Apple catalog ID) or `album-<hash>` (a hash
of the artist's and the album's keys), so a key is always safe to use as a file name.

Judging Apple's or MusicBrainz's results is not keying: that stays with `cover_art`'s
`normalize`. `legacy_album_cover_key` finds a cover override filed under the key schema 1
of the cache gave, which was the hash of that `normalize` as it stood then (ASCII letters
and digits only), so it reads a frozen private copy of that rule, never the live one:
a stored key must not move when the matcher learns more scripts, or no stored cover
would be found under it again. `schema_2_album_cover_key` does the same for schema 2's
rule, without the selector deletion, whose keys kept a selector as a mark, and
`schema_3_album_cover_key` for schema 3's, schema 4's with a single NFKC, and
`schema_4_album_cover_key` for schema 4's, today's without the own-text key for a name
the folds erase.

Entry point assumptions: imported only; standard library alone, so it imports nothing of
`cover_art`'s and puts nothing on `sys.path`.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Final

#: How many characters of a name are read: `artwork_match._MAX_NAME_CHARS`, which is
#: private, so copied here (a test holds the two equal). Real names are far shorter, and
#: the schema-1 qualifier strip is quadratic in the length it is given.
NAME_MAX_CHARS: Final = 512
#: Separates the artist from the album in the hashed text; never in a key, because every
#: character that is not a letter, digit or mark, and every whitespace, becomes a space.
_FIELD_SEPARATOR = "\x1f"
#: How many hex digits of the SHA-256 an album key keeps.
_HASH_DIGITS = 16
_CATALOG_ID = re.compile(r"[0-9]+")
_PROVIDER = re.compile(r"[a-z0-9_]+")
#: Either shape of cover key, as `catalog_cover_key` and `album_cover_key` make them.
_COVER_KEY = re.compile(
    r"catalog-[0-9]+|catalog-[a-z0-9_]+-[0-9a-f]{16}|album-[0-9a-f]{16}"
)
#: The Unicode category prefix of a combining mark: a vowel sign or an accent is part of
#: its word, not a separator.
_MARK: Final = "M"
#: The spelling folds, copied from `artwork_match` so two spellings of one name stay one
#: key: "&" reads as the word "and", and an apostrophe is deleted so "Writer's" and
#: "Writers" meet. It folds nothing else, so "+" is a separator.
_SPELLING_FOLDS: Final = str.maketrans(
    {"&": " and ", "'": "", "\u2019": "", "\u02bc": ""}
)
#: The variation selectors, emoji and text (U+FE00 to U+FE0F) and ideographic (U+E0100
#: to U+E01EF), as a deletion table: `artwork_match._VARIATION_SELECTORS`, which is
#: private, so copied here (a test holds the two equal).
_VARIATION_SELECTORS: Final = dict.fromkeys(
    [*range(0xFE00, 0xFE0F + 1), *range(0xE0100, 0xE01EF + 1)]
)


# Key schema 1's name rule, frozen: `cover_art`'s `normalize` as it was before it kept
# every script. The "&" fold, then the trailing-qualifier strip, then
# everything outside `[a-z0-9]` to a space. Keys made with it are stored on disk, so it
# never changes; a test pins its outputs as literals.
_SCHEMA_1_QUALIFIER: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*$")
_SCHEMA_1_NON_ALPHANUMERIC: Final = re.compile(r"[^a-z0-9]+")
_SCHEMA_1_ELIDED: Final = str.maketrans({"'": "", "\u2019": "", "\u02bc": ""})


# Key schema 2's name rule, frozen: schema 3's without the selector deletion. Keys
# made with it are stored on disk as overrides-file cover keys, so it never changes; a
# test pins its outputs as literals. Its word rule and folds are its own copies, so a
# later change to the live ones cannot move it.
_SCHEMA_2_FOLDS: Final = str.maketrans(
    {"&": " and ", "'": "", "\u2019": "", "\u02bc": ""}
)


# Key schema 3's name rule, frozen: today's rule with a single NFKC, before casefold.
# Keys made with it are stored on disk as overrides-file cover keys, so it never
# changes; a test pins its outputs as literals. Its tables are its own copies, as
# schema 2's are.
_SCHEMA_3_FOLDS: Final = str.maketrans(
    {"&": " and ", "'": "", "\u2019": "", "\u02bc": ""}
)
_SCHEMA_3_SELECTORS: Final = dict.fromkeys(
    [*range(0xFE00, 0xFE0F + 1), *range(0xE0100, 0xE01EF + 1)]
)


# Key schema 4's name rule, frozen: today's rule, except that a name the folds erase
# keyed empty. Keys made with it are stored on disk as overrides-file cover keys, so it
# never changes; a test pins its outputs as literals. Its tables are its own copies.
_SCHEMA_4_FOLDS: Final = str.maketrans(
    {"&": " and ", "'": "", "\u2019": "", "\u02bc": ""}
)
_SCHEMA_4_SELECTORS: Final = dict.fromkeys(
    [*range(0xFE00, 0xFE0F + 1), *range(0xE0100, 0xE01EF + 1)]
)


def bounded(text: str) -> str:
    """The first `NAME_MAX_CHARS` characters of `text`."""
    return text[:NAME_MAX_CHARS]


def _is_word_character(char: str) -> bool:
    """Whether `char` belongs to a word: a letter or digit of any script, or a mark."""
    return char.isalnum() or unicodedata.category(char).startswith(_MARK)


def _without_variation_selectors(text: str) -> str:
    """`text` with every variation selector deleted (see `_VARIATION_SELECTORS`)."""
    return text.translate(_VARIATION_SELECTORS)


def _fold_case(text: str) -> str:
    """`text` casefolded, then in NFKC again, which composes what casefold split.

    `artwork_match._fold_case`, which is private, so copied here (a test holds the two
    equal on any text).
    """
    return unicodedata.normalize("NFKC", text.casefold())


def _own_text(folded: str) -> str:
    """A name the word rule or the folds erase, as itself: whitespace single-spaced."""
    return " ".join(folded.split())


def _join_words(text: str) -> str:
    """Each run of non-word characters one space, then NFKC once more.

    The last NFKC composes a letter and the mark a deleted apostrophe left beside it.
    `artwork_match._join_words`, which is private, so copied here (a test holds the
    two equal on any text).
    """
    words = " ".join("".join(c if _is_word_character(c) else " " for c in text).split())
    return unicodedata.normalize("NFKC", words)


def name_key(text: str) -> str:
    """The key of a name: its letters, digits and marks, single-spaced; see the module."""
    # Selectors go before the cut, as in the matcher, so they never spend the bound.
    plain = bounded(_without_variation_selectors(text))
    # NFKC again after casefold, which can split what NFKC composed (see the module).
    folded = _fold_case(unicodedata.normalize("NFKC", plain))
    if not any(_is_word_character(c) for c in folded):
        # A name of punctuation alone ("!!!", "&", "+/-") keys by its own text, decided
        # before the folds so that "&" stays apart from "and".
        return _own_text(folded)
    # And once more on the words: a deleted apostrophe can leave a letter beside its mark.
    # A name the folds erase ("\u02bc" alone) keys by its own text too, as in the matcher.
    return _join_words(folded.translate(_SPELLING_FOLDS)) or _own_text(folded)


def artist_key(name: str) -> str:
    """The cache key of the artist called `name`; empty only for a blank name."""
    return name_key(name)


def catalog_cover_key(catalog_id: str, provider: str | None = None) -> str:
    """`catalog-<digits>` for Apple Music, or `catalog-<provider>-<hash>` for other providers."""
    if provider is None or provider == "apple_music":
        if not _CATALOG_ID.fullmatch(catalog_id):
            raise ValueError("a catalog ID is digits only")
        return f"catalog-{catalog_id}"
    if not _PROVIDER.fullmatch(provider):
        raise ValueError(
            "a catalog provider is lowercase ASCII letters, digits, or underscores"
        )
    if not catalog_id:
        raise ValueError("a catalog ID must be non-empty")
    digest = hashlib.sha256(catalog_id.encode("utf-8")).hexdigest()[:_HASH_DIGITS]
    return f"catalog-{provider}-{digest}"


def _album_hash_key(artist: str, album: str) -> str:
    """`album-<hash>` of two already-keyed names."""
    text = artist + _FIELD_SEPARATOR + album
    return "album-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:_HASH_DIGITS]


def album_cover_key(artist: str, album: str) -> str:
    """`album-<hash>` of the artist's and the album's keys."""
    return _album_hash_key(name_key(artist), name_key(album))


def song_key(artist: str, title: str, album: str | None) -> str:
    """`song-<hash>` of the artist's, the title's and the album's keys ("" for no album)."""
    keys = (name_key(artist), name_key(title), name_key(album) if album else "")
    text = _FIELD_SEPARATOR.join(keys)
    return "song-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:_HASH_DIGITS]


def _schema_1_name(text: str) -> str:
    """A name as key schema 1 read it: qualifiers dropped, ASCII letters and digits only.

    Schema 1 keyed an artist by exactly this, of the whole name, so it bounds nothing:
    its caller bounds a name the network or a folder chose, because the strip is
    quadratic.
    """
    text = text.replace("&", " and ")
    while (found := _SCHEMA_1_QUALIFIER.search(text)) is not None:
        text = text[: found.start()]
    flat = text.casefold().translate(_SCHEMA_1_ELIDED)
    return _SCHEMA_1_NON_ALPHANUMERIC.sub(" ", flat).strip()


def _schema_2_is_word_character(char: str) -> bool:
    """Schema 2's word rule: a letter or digit of any script, or a mark (a selector too)."""
    return char.isalnum() or unicodedata.category(char).startswith(_MARK)


def _schema_2_name(text: str) -> str:
    """A name as key schema 2 read it: `name_key` before it deleted selectors."""
    folded = unicodedata.normalize("NFKC", bounded(text)).casefold()
    if not any(_schema_2_is_word_character(c) for c in folded):
        return " ".join(folded.split())
    spelled = folded.translate(_SCHEMA_2_FOLDS)
    return " ".join(
        "".join(c if _schema_2_is_word_character(c) else " " for c in spelled).split()
    )


def _schema_3_is_word_character(char: str) -> bool:
    """Schema 3's word rule: a letter or digit of any script, or a mark."""
    return char.isalnum() or unicodedata.category(char).startswith(_MARK)


def _schema_3_name(text: str) -> str:
    """A name as key schema 3 read it: `name_key` with a single NFKC."""
    plain = bounded(text.translate(_SCHEMA_3_SELECTORS))
    folded = unicodedata.normalize("NFKC", plain).casefold()
    if not any(_schema_3_is_word_character(c) for c in folded):
        return " ".join(folded.split())
    spelled = folded.translate(_SCHEMA_3_FOLDS)
    return " ".join(
        "".join(c if _schema_3_is_word_character(c) else " " for c in spelled).split()
    )


def _schema_4_is_word_character(char: str) -> bool:
    """Schema 4's word rule: a letter or digit of any script, or a mark."""
    return char.isalnum() or unicodedata.category(char).startswith(_MARK)


def _schema_4_name(text: str) -> str:
    """A name as key schema 4 read it: `name_key`, a name the folds erase keyed empty."""
    plain = bounded(text.translate(_SCHEMA_4_SELECTORS))
    folded = unicodedata.normalize(
        "NFKC", unicodedata.normalize("NFKC", plain).casefold()
    )
    if not any(_schema_4_is_word_character(c) for c in folded):
        return " ".join(folded.split())
    spelled = folded.translate(_SCHEMA_4_FOLDS)
    words = "".join(c if _schema_4_is_word_character(c) else " " for c in spelled)
    return unicodedata.normalize("NFKC", " ".join(words.split()))


def schema_4_album_cover_key(artist: str, album: str) -> str:
    """The `album-<hash>` key schema 4 gave, of its frozen name rule (see the module)."""
    return _album_hash_key(_schema_4_name(artist), _schema_4_name(album))


def schema_3_album_cover_key(artist: str, album: str) -> str:
    """The `album-<hash>` key schema 3 gave, of its frozen name rule (see the module)."""
    return _album_hash_key(_schema_3_name(artist), _schema_3_name(album))


def schema_2_album_cover_key(artist: str, album: str) -> str:
    """The `album-<hash>` key schema 2 gave, of its frozen name rule (see the module)."""
    return _album_hash_key(_schema_2_name(artist), _schema_2_name(album))


def legacy_album_cover_key(artist: str, album: str) -> str:
    """The `album-<hash>` key schema 1 gave, of its frozen name rule (see the module)."""
    return _album_hash_key(
        _schema_1_name(bounded(artist)), _schema_1_name(bounded(album))
    )


def is_cover_key(text: str) -> bool:
    """Whether `text` has the shape of a cover key (either kind)."""
    return _COVER_KEY.fullmatch(text) is not None
