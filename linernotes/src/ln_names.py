"""The keys that name an artist and a cover in the cache and on disk.

An artist key keeps the letters, digits and marks of every script, casefolded after NFKC,
with every run of anything else collapsed to one space, so "The Paper Lanterns" and
"the paper lanterns!" are one artist, while two names in another script stay two and a
trailing qualifier ("(UK)") stays part of the name. Before the collapse it folds "&" to
the word "and" and deletes apostrophes, so "&" and "and" are one word, and "Writer's"
and "Writers" one name; "+" is a separator. Those folds and the character rule copy
`cover_art`'s matcher by intent, and a test holds the two character rules equal. A
variation selector is a mark, so the key keeps it: deleting it, as the matcher does,
would move keys already stored, so that waits on a key upgrade. A name with no
letter, digit or mark keys by its own casefolded text, judged before the folds so "&" is
not "and", so only a blank name keys empty. A cover key is either `catalog-<digits>` (an
Apple catalog ID) or `album-<hash>` (a hash of the artist's and the album's keys), so a
key is always safe to use as a file name.

Judging Apple's or MusicBrainz's results is not keying: that stays with `cover_art`'s
`normalize`. `legacy_album_cover_key` finds a cover override filed under the key schema 1
of the cache gave, which was the hash of that `normalize` as it stood then (ASCII letters
and digits only), so it reads a frozen private copy of that rule, never the live one:
a stored key must not move when the matcher learns more scripts, or no stored cover
would be found under it again.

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
#: Either shape of cover key, as `catalog_cover_key` and `album_cover_key` make them.
_COVER_KEY = re.compile(r"catalog-[0-9]+|album-[0-9a-f]{16}")
#: The Unicode category prefix of a combining mark: a vowel sign or an accent is part of
#: its word, not a separator.
_MARK: Final = "M"
#: The spelling folds, copied from `artwork_match` so two spellings of one name stay one
#: key: "&" reads as the word "and", and an apostrophe is deleted so "Writer's" and
#: "Writers" meet. It folds nothing else, so "+" is a separator.
_SPELLING_FOLDS: Final = str.maketrans(
    {"&": " and ", "'": "", "\u2019": "", "\u02bc": ""}
)


# Key schema 1's name rule, frozen: `cover_art`'s `normalize` as it was before it kept
# every script. The "&" fold, then the trailing-qualifier strip, then
# everything outside `[a-z0-9]` to a space. Keys made with it are stored on disk, so it
# never changes; a test pins its outputs as literals.
_SCHEMA_1_QUALIFIER: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*$")
_SCHEMA_1_NON_ALPHANUMERIC: Final = re.compile(r"[^a-z0-9]+")
_SCHEMA_1_ELIDED: Final = str.maketrans({"'": "", "\u2019": "", "\u02bc": ""})


def bounded(text: str) -> str:
    """The first `NAME_MAX_CHARS` characters of `text`."""
    return text[:NAME_MAX_CHARS]


def _is_word_character(char: str) -> bool:
    """Whether `char` belongs to a word: a letter or digit of any script, or a mark."""
    return char.isalnum() or unicodedata.category(char).startswith(_MARK)


def name_key(text: str) -> str:
    """The key of a name: its letters, digits and marks, single-spaced; see the module."""
    folded = unicodedata.normalize("NFKC", bounded(text)).casefold()
    if not any(_is_word_character(c) for c in folded):
        # A name of punctuation alone ("!!!", "&", "+/-") keys by its own text, decided
        # before the folds so that "&" stays apart from "and".
        return " ".join(folded.split())
    spelled = folded.translate(_SPELLING_FOLDS)
    return " ".join(
        "".join(c if _is_word_character(c) else " " for c in spelled).split()
    )


def artist_key(name: str) -> str:
    """The cache key of the artist called `name`; empty only for a blank name."""
    return name_key(name)


def catalog_cover_key(catalog_id: str) -> str:
    """`catalog-<id>`; an ID that is not plain ASCII digits is a ValueError."""
    if not _CATALOG_ID.fullmatch(catalog_id):
        raise ValueError("a catalog ID is digits only")
    return f"catalog-{catalog_id}"


def _album_hash_key(artist: str, album: str) -> str:
    """`album-<hash>` of two already-keyed names."""
    text = artist + _FIELD_SEPARATOR + album
    return "album-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:_HASH_DIGITS]


def album_cover_key(artist: str, album: str) -> str:
    """`album-<hash>` of the artist's and the album's keys."""
    return _album_hash_key(name_key(artist), name_key(album))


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


def legacy_album_cover_key(artist: str, album: str) -> str:
    """The `album-<hash>` key schema 1 gave, of its frozen name rule (see the module)."""
    return _album_hash_key(
        _schema_1_name(bounded(artist)), _schema_1_name(bounded(album))
    )


def is_cover_key(text: str) -> bool:
    """Whether `text` has the shape of a cover key (either kind)."""
    return _COVER_KEY.fullmatch(text) is not None
