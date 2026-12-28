"""The listener's overrides file (`overrides.toml`) and the files it points at.

The file holds the listener's rulings: an MBID or a no-match for an artist, a summary of their
own, a photo and its credit, a cover image for an album, and album or song note overrides
(`ln_overrides_notes`). It is TOML the listener may edit
by hand (comments survive a read, though not a `save`, which rewrites the file whole). `load`
refuses a bad entry with an `OverrideError` that names the entry and never quotes the value;
the CLI prints it as one `ERROR:` line. `render` is deterministic (artists, covers, albums,
then songs, sorted by key), so `parse(render(x)) == x`.

The listener's images are copied into `overrides/` by `copy_in`, which checks the suffix,
the size and the magic bytes first; a summary file's text is read by `read_summary` and
stored in the overrides file itself. Every file name stored in the file is a bare name, so
nothing in it can point outside `overrides/`.

Entry point assumptions: imported only; every function takes the `Paths` explicitly.
"""

from __future__ import annotations

import json
import os
import stat
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import atomic_write
import ln_musicbrainz
import ln_names
import ln_overrides_notes
import store_config
from ln_http import is_image
from ln_names import artist_key
from ln_types import AlbumOverride, ArtistOverride, Overrides, Paths, SongOverride

SUMMARY_MAX_BYTES: Final = 64 * 1024
#: The largest overrides file `load` reads; a hand-edited file past it is refused unread.
OVERRIDES_MAX_BYTES: Final = 1024 * 1024
IMAGE_MAX_BYTES: Final = 20 * 1024 * 1024
IMAGE_SUFFIXES: Final = frozenset({".jpg", ".jpeg", ".png", ".webp"})

#: The fields an `[artist."<name>"]` table may hold.
_ARTIST_FIELDS: Final = frozenset(
    {"mbid", "no_match", "summary", "photo", "photo_credit"}
)
#: The prefix of a cover key made from names, which schema 2 of the cache re-keyed.
_ALBUM_KEY_PREFIX: Final = "album-"
#: The fields a `[cover."<key>"]` table may hold.
_COVER_FIELDS: Final = frozenset({"image"})
#: Characters a bare file name may not hold: the path separators (`is_bare_name` refuses
#: NUL and the other control characters separately).
_NAME_FORBIDDEN: Final = ("/", "\\")
#: The first printable ASCII code point, and DEL: a character below the first, or DEL
#: itself, is a control character.
_SPACE: Final = 0x20
_DELETE: Final = 0x7F
#: Flags for `_read_bounded`: read-only, binary, never blocking on a FIFO, and never
#: following a final symlink where the platform supports those flags.
_READ_FLAGS: Final = (
    os.O_RDONLY
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_BINARY", 0)
)


class OverrideError(Exception):
    """A refusal; the message names the entry, never a value."""


def _entry(kind: str, name: str) -> str:
    """How a message names one entry: `artist "<name>"`, the name as a TOML string."""
    text = json.dumps(name, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # A lone surrogate: escape everything so the message still prints on a UTF-8 stream.
        text = json.dumps(name)
    return f"{kind} {text}"


def is_bare_name(name: str) -> bool:
    """Whether `name` is a plain file name.

    Refused: empty, a leading dot (hidden files and `.`), any `..` anywhere (so `a..b` is
    refused too: stricter than needed, but nothing linernotes writes has one), a `/` or
    backslash, and any control character (NUL, newline, DEL and the rest).
    """
    if not name or name.startswith(".") or ".." in name:
        return False
    if any(bad in name for bad in _NAME_FORBIDDEN):
        return False
    return not any(ord(c) < _SPACE or ord(c) == _DELETE for c in name)


def _check_bare(entry: str, field: str, name: str) -> None:
    """Refuse a `name` that is not a bare file name."""
    if not is_bare_name(name):
        raise OverrideError(f"{entry}: {field} is not a bare file name")


def _check_artist(override: ArtistOverride) -> str:
    """Validate one artist ruling; the artist key it files under."""
    entry = _entry("artist", override.name)
    key = artist_key(override.name)
    if not key:
        raise OverrideError(f"{entry}: the name is blank")
    if override.mbid is not None and override.no_match:
        raise OverrideError(f"{entry}: has both mbid and no_match")
    if override.mbid is not None and not ln_musicbrainz.valid_mbid(override.mbid):
        raise OverrideError(f"{entry}: mbid is not a lower-case UUID")
    if override.photo is not None:
        _check_bare(entry, "photo", override.photo)
    return key


def _typed(table: Mapping[str, object], entry: str, field: str, kind: type) -> object:
    """`table[field]`, or None when absent; OverrideError when it is not a `kind`."""
    if field not in table:
        return None
    value = table[field]
    if not isinstance(value, kind):
        raise OverrideError(f"{entry}: {field} must be a {kind.__name__}")
    return value


def _artist_from_table(name: str, table: object) -> ArtistOverride:
    """Build one validated artist ruling from its TOML table."""
    entry = _entry("artist", name)
    if not isinstance(table, dict):
        raise OverrideError(f"{entry}: must be a table")
    if not set(table) <= _ARTIST_FIELDS:
        raise OverrideError(f"{entry}: holds a field linernotes does not know")
    mbid = _typed(table, entry, "mbid", str)
    override = ArtistOverride(
        name=name,
        mbid=mbid.lower() if isinstance(mbid, str) else None,
        no_match=_typed(table, entry, "no_match", bool) is True,
        summary=_typed(table, entry, "summary", str),  # type: ignore[arg-type]  # _typed checked it
        photo=_typed(table, entry, "photo", str),  # type: ignore[arg-type]  # _typed checked it
        photo_credit=_typed(table, entry, "photo_credit", str),  # type: ignore[arg-type]  # _typed checked it
    )
    _check_artist(override)
    return override


def _check_cover(key: str, image: str) -> None:
    """Validate one cover entry: a bare key and a bare image name."""
    entry = _entry("cover", key)
    _check_bare(entry, "key", key)
    _check_bare(entry, "image", image)


def validate(overrides: Overrides) -> None:
    """Refuse any `Overrides` that `load` would refuse or read back changed.

    Checks each artist like `with_artist` does, that each dict key is the artist key of its
    entry, that an MBID is already lower-case (`valid_mbid` admits no other), each cover,
    and that every string encodes as UTF-8. The message names the entry, never the value.
    """
    for key, override in overrides.artists.items():
        entry = _entry("artist", override.name)
        if _check_artist(override) != key:
            raise OverrideError(f"{entry}: filed under a key that is not its own")
        _check_encodes(
            entry,
            (override.name, override.summary, override.photo, override.photo_credit),
        )
    for key, image in overrides.covers.items():
        _check_cover(key, image)
        _check_encodes(_entry("cover", key), (key, image))
    ln_overrides_notes.validate_notes(
        overrides,
        entry_of=_entry,
        check_bare=_check_bare,
        check_encodes=_check_encodes,
        err=OverrideError,
    )


def _check_encodes(entry: str, values: tuple[str | None, ...]) -> None:
    """Refuse a value that is not encodable as UTF-8 (a lone surrogate)."""
    for value in values:
        if value is not None:
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise OverrideError(
                    f"{entry}: holds text that is not valid Unicode"
                ) from None


def _cover_from_table(key: str, table: object) -> str:
    """The validated image name of one cover table."""
    entry = _entry("cover", key)
    if not isinstance(table, dict):
        raise OverrideError(f"{entry}: must be a table")
    if set(table) != _COVER_FIELDS:
        raise OverrideError(f"{entry}: must hold exactly an image")
    image = _typed(table, entry, "image", str)
    assert isinstance(image, str)  # the field is required above
    _check_cover(key, image)
    return image


def _section(document: Mapping[str, object], name: str) -> Mapping[str, object]:
    """The top-level table `name`, empty when absent; OverrideError when not a table."""
    value = document.get(name, {})
    if not isinstance(value, dict):
        raise OverrideError(f"{name}: must be a table of entries")
    return value


def parse(text: str) -> Overrides:
    """The overrides `text` holds; OverrideError naming the first bad entry."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise OverrideError(f"overrides file is not valid TOML: {error}") from None
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so a few thousand levels
        # exhaust the stack; that is a bad file, not a crash.
        raise OverrideError("overrides file is nested too deeply") from None
    unknown = sorted(set(document) - {"artist", "cover", "album", "song"})
    if unknown:
        raise OverrideError(f"{_entry('section', unknown[0])}: not a known section")
    artists: dict[str, ArtistOverride] = {}
    for name, table in _section(document, "artist").items():
        override = _artist_from_table(name, table)
        key = artist_key(name)
        if key in artists:
            raise OverrideError(
                f"{_entry('artist', name)}: the same artist as another entry"
            )
        artists[key] = override
    covers = {
        k: _cover_from_table(k, t) for k, t in _section(document, "cover").items()
    }
    albums = {
        k: ln_overrides_notes.album_from_table(
            k,
            t,
            entry_of=_entry,
            typed=_typed,
            check_bare=_check_bare,
            err=OverrideError,
        )
        for k, t in _section(document, "album").items()
    }
    songs = {
        k: ln_overrides_notes.song_from_table(
            k,
            t,
            entry_of=_entry,
            typed=_typed,
            check_bare=_check_bare,
            err=OverrideError,
        )
        for k, t in _section(document, "song").items()
    }
    return Overrides(artists=artists, covers=covers, albums=albums, songs=songs)


def load(paths: Paths) -> Overrides:
    """The listener's overrides; empty when the file is absent.

    The file is read through `_read_bounded`, so one past `OVERRIDES_MAX_BYTES` is refused
    without being read whole.
    """
    if not paths.overrides_file.exists() and not paths.overrides_file.is_symlink():
        return Overrides(artists={}, covers={})
    data = _read_bounded(paths.overrides_file, OVERRIDES_MAX_BYTES, "overrides")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise OverrideError(
            "overrides file cannot be read (UnicodeDecodeError)"
        ) from None
    return parse(text)


def _artist_lines(override: ArtistOverride) -> list[str]:
    """The TOML lines of one artist table, header first."""
    lines = [f"[artist.{store_config.toml_string(override.name)}]"]
    if override.mbid is not None:
        lines.append(f"mbid = {store_config.toml_string(override.mbid)}")
    if override.no_match:
        lines.append("no_match = true")
    for field in ("summary", "photo", "photo_credit"):
        value = getattr(override, field)
        if value is not None:
            lines.append(f"{field} = {store_config.toml_string(value)}")
    return lines


def render(overrides: Overrides) -> str:
    """The overrides as TOML: artists, covers, albums, then songs, each sorted by key."""
    validate(overrides)
    blocks = [_artist_lines(overrides.artists[k]) for k in sorted(overrides.artists)]
    for key in sorted(overrides.covers):
        image = store_config.toml_string(overrides.covers[key])
        blocks.append([f"[cover.{store_config.toml_string(key)}]", f"image = {image}"])
    blocks += [
        ln_overrides_notes.album_lines(overrides.albums[k])
        for k in sorted(overrides.albums)
    ]
    blocks += [
        ln_overrides_notes.song_lines(overrides.songs[k])
        for k in sorted(overrides.songs)
    ]
    return "".join("\n".join(block) + "\n\n" for block in blocks).rstrip("\n") + (
        "\n" if blocks else ""
    )


def save(paths: Paths, overrides: Overrides) -> None:
    """Write the overrides atomically, owner-only, in an owner-only folder."""
    # Render (and so validate) first: a refused save must touch no folder and no file.
    data = render(overrides).encode("utf-8")
    store_config.make_private_folder(paths.overrides_file.parent)
    atomic_write.replace_bytes(paths.overrides_file, data, mode=store_config.FILE_MODE)


def with_artist(overrides: Overrides, override: ArtistOverride) -> Overrides:
    """`overrides` with `override` merged into any entry for the same artist.

    A field the new ruling leaves unset keeps the old value; an `mbid` and a `no_match`
    replace each other.
    """
    key = _check_artist(override)
    old = overrides.artists.get(key)
    mbid, no_match = override.mbid, override.no_match
    if mbid is None and not no_match and old is not None:
        mbid, no_match = old.mbid, old.no_match
    merged = ArtistOverride(
        name=override.name,
        mbid=mbid,
        no_match=no_match,
        summary=_first(override.summary, old.summary if old else None),
        photo=_first(override.photo, old.photo if old else None),
        photo_credit=_first(override.photo_credit, old.photo_credit if old else None),
    )
    return Overrides(
        artists={**overrides.artists, key: merged},
        covers=overrides.covers,
        albums=overrides.albums,
        songs=overrides.songs,
    )


def _first(new: str | None, old: str | None) -> str | None:
    """`new` unless it is unset, then `old`."""
    return old if new is None else new


def with_cover(overrides: Overrides, key: str, file_name: str) -> Overrides:
    """`overrides` with the cover `key` set to the image `file_name`."""
    _check_cover(key, file_name)
    return Overrides(
        artists=overrides.artists,
        covers={**overrides.covers, key: file_name},
        albums=overrides.albums,
        songs=overrides.songs,
    )


def with_album(overrides: Overrides, override: AlbumOverride) -> Overrides:
    """`overrides` with `override` merged into any entry for the same album."""
    return ln_overrides_notes.merge_album(
        overrides, override, entry_of=_entry, check_bare=_check_bare, err=OverrideError
    )


def with_song(overrides: Overrides, override: SongOverride) -> Overrides:
    """`overrides` with `override` merged into any entry for the same song."""
    return ln_overrides_notes.merge_song(
        overrides, override, entry_of=_entry, check_bare=_check_bare, err=OverrideError
    )


def cover_image(
    covers: Mapping[str, str], key: str, artist: str | None, album: str | None
) -> str | None:
    """The override image for the cover `key`, or None.

    An album key also answers to the keys schemas 4, 3, 2, and 1 gave the same names,
    newest first (`ln_names.schema_4_album_cover_key`, `schema_3_album_cover_key`,
    `schema_2_album_cover_key`, then `legacy_album_cover_key`): the overrides file is
    never rewritten by an upgrade, so a cover ruled on before it is still found.
    """
    image = covers.get(key)
    if image is not None or not (
        key.startswith(_ALBUM_KEY_PREFIX) and artist and album
    ):
        return image
    for older in (
        ln_names.schema_4_album_cover_key,
        ln_names.schema_3_album_cover_key,
        ln_names.schema_2_album_cover_key,
        ln_names.legacy_album_cover_key,
    ):
        image = covers.get(older(artist, album))
        if image is not None:
            return image
    return None


def _read_bounded(source: Path, limit: int, what: str) -> bytes:
    """Up to `limit` bytes of regular file `source`; OverrideError when unreadable, non-regular, or longer."""
    if source.is_symlink():
        raise OverrideError(f"the {what} file must be a regular file")
    try:
        with os.fdopen(os.open(source, _READ_FLAGS), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise OverrideError(f"the {what} file must be a regular file")
            data = handle.read(limit + 1)
    except OSError as error:
        raise OverrideError(
            f"the {what} file cannot be read ({type(error).__name__})"
        ) from None
    if len(data) > limit:
        raise OverrideError(f"the {what} file is over {limit} bytes")
    return data


def copy_in(paths: Paths, source: Path, *, stem: str) -> str:
    """Copy the image `source` to `overrides/<stem><suffix>`; the new file name.

    Refuses a suffix outside `IMAGE_SUFFIXES`, a file over `IMAGE_MAX_BYTES`, content that
    is not a JPEG, PNG or WebP, and a `stem` that is not a bare name.
    """
    _check_bare("image", "stem", stem)
    suffix = source.suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        raise OverrideError("the image file must be a jpg, jpeg, png, or webp")
    name = stem + suffix
    data = _read_bounded(source, IMAGE_MAX_BYTES, "image")
    if not is_image(data):
        raise OverrideError("the image file is not a JPEG, PNG or WebP")
    store_config.make_private_folder(paths.overrides_dir)
    atomic_write.replace_bytes(
        paths.overrides_dir / name, data, mode=store_config.FILE_MODE
    )
    return name


def read_summary(source: Path) -> str:
    """The summary text in `source`: UTF-8, stripped, non-empty, at most `SUMMARY_MAX_BYTES`."""
    data = _read_bounded(source, SUMMARY_MAX_BYTES, "summary")
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise OverrideError("the summary file is not UTF-8") from None
    if not text:
        raise OverrideError("the summary file is empty")
    return text
