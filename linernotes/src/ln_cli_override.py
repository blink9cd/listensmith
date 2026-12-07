"""`override`: record the listener's answer and reset what it answers.

An artist ruling is one of an MBID, a no-match, a summary file or a photo (with an optional
credit); a cover ruling is an image for one cover key. The listener's files are copied into
`overrides/` first (`ln_overrides.copy_in` checks suffix, size and magic bytes), then the
overrides file is saved whole; a file another entry names, in any case, is never written
(`NAME_HELD`). An MBID or a no-match clears the artist's cache row and every album and
song noted under the artist (they were looked up under the identity it replaces), and a
cover image clears the cover's, so the review list drops it and the artist is fetched with
the answer by `fetch --artist NAME`, the next bulk, or a watch pass that meets a new listen
of it; a summary or photo is applied at read time and clears nothing. A refusal names
the option or the entry, never the value; `linernotes.main` prints an `OverrideError` as one
`ERROR:` line, exit 1.

Entry point assumptions: imported by `linernotes.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import hashlib
from typing import Final

import ln_album_cache
import ln_cache
import ln_cli
import ln_names
import ln_overrides
import ln_song_cache
from ln_host import Host
from ln_names import artist_key
from ln_types import AlbumOverride, ArtistOverride, Overrides, Paths, SongOverride

#: How many hex digits of the artist key's SHA-256 name the listener's photo file.
PHOTO_HASH_DIGITS: Final = 16
#: The stem prefix of the listener's photo. Schema 1 of the keys named it `artist-`, after
#: a key a different name may have now, so a new ruling never writes that namespace.
PHOTO_STEM_PREFIX: Final = "photo-"
#: The stem prefix of the listener's cover image.
COVER_STEM_PREFIX: Final = "cover-"
#: What an identity ruling's saved line says fetches the artist again: watch fetches only
#: the artists of new listens, so it is not promised here.
REFETCH_HINT: Final = "run `fetch --artist NAME`, or the next bulk, to fetch it"
#: The refusal when copy_in names the photo otherwise than the ruling does.
PHOTO_NAME_MISMATCH: Final = "the photo was copied under another name than the ruling's"
#: The refusal when the file a ruling would write is one another entry names.
NAME_HELD: Final = (
    "another entry names the file this ruling would write; "
    "rename that entry's file by hand first"
)
BAD_COVER_KEY: Final = (
    "--cover-key is not a cover key (catalog-<digits> or album-<16 hex digits>); "
    "copy it from `review`"
)
NO_ALBUM_KEY: Final = "--album is blank"
NO_TITLE_KEY: Final = "--title is blank"


def photo_stem(name: str) -> str:
    """`photo-<sha256(key)[:16]>`, the stem of the listener's photo for `name`."""
    digest = hashlib.sha256(artist_key(name).encode("utf-8")).hexdigest()
    return f"{PHOTO_STEM_PREFIX}{digest[:PHOTO_HASH_DIGITS]}"


def _same_file_name(one: str | None, other: str) -> bool:
    """Whether `one` names the file `other` does, on a file system that may ignore case."""
    return one is not None and one.casefold() == other.casefold()


def _named_elsewhere(
    overrides: Overrides,
    file_name: str,
    *,
    artist: str | None = None,
    cover: str | None = None,
) -> bool:
    """Whether an entry other than the artist key `artist` or cover `cover` names the file."""
    if any(
        k != artist and _same_file_name(o.photo, file_name)
        for k, o in overrides.artists.items()
    ):
        return True
    return any(
        k != cover and _same_file_name(f, file_name)
        for k, f in overrides.covers.items()
    )


def _refuse_held_name(held: bool) -> None:
    """Refuse a ruling whose file another entry names, before anything is written."""
    if held:
        raise ln_overrides.OverrideError(NAME_HELD)


def _photo_ruling(
    paths: Paths, current: Overrides, args: argparse.Namespace
) -> ArtistOverride:
    """Copy the listener's photo in, once the overrides it makes are known to save.

    The file name is fixed by the stem and suffix, so the merged overrides are validated
    with it first: a ruling `save` would refuse never overwrites an earlier photo.
    """
    name = args.artist
    photo = photo_stem(name) + args.photo.suffix.lower()
    override = ArtistOverride(name, photo=photo, photo_credit=args.photo_credit)
    ln_overrides.validate(ln_overrides.with_artist(current, override))
    _refuse_held_name(_named_elsewhere(current, photo, artist=artist_key(name)))
    copied = ln_overrides.copy_in(paths, args.photo, stem=photo_stem(name))
    if copied != photo:
        # copy_in names the file stem + lower-cased suffix, so this is a bug, refused
        # before the overrides file could name a photo that is not there.
        raise ln_overrides.OverrideError(PHOTO_NAME_MISMATCH)
    return override


def _drop_replaced_photo(
    paths: Paths, before: Overrides, after: Overrides, name: str
) -> None:
    """Remove the artist's earlier photo once a saved ruling names another file.

    A file some other entry, artist or cover, still names is kept: a hand-edited
    overrides file may share one.
    """
    earlier = before.artists.get(artist_key(name))
    if earlier is None or earlier.photo is None:
        return
    named = [o.photo for o in after.artists.values()] + list(after.covers.values())
    if any(_same_file_name(n, earlier.photo) for n in named):
        return
    (paths.overrides_dir / earlier.photo).unlink(missing_ok=True)


def _ruling(
    paths: Paths, current: Overrides, args: argparse.Namespace
) -> tuple[ArtistOverride, str]:
    """The artist ruling the options make, and a word for what it set."""
    name = args.artist
    if args.mbid is not None:
        return ArtistOverride(name, mbid=ln_cli.checked_mbid(args.mbid)), "mbid"
    if args.no_match:
        return ArtistOverride(name, no_match=True), "no match"
    if args.summary_file is not None:
        summary = ln_overrides.read_summary(args.summary_file)
        return ArtistOverride(name, summary=summary), "summary"
    return _photo_ruling(paths, current, args), "photo"


def _clear_artist(paths: Paths, key: str) -> None:
    """Forget the artist's row and every album and song noted under it, in one unit.

    Notes were looked up under the identity the ruling replaces, so they go with it, and
    are fetched again under the new ruling (or, for a no-match, not at all).
    """
    conn = ln_cache.open_cache(paths.cache_db)
    try:
        with ln_cache.transaction(conn):
            ln_cache.clear_artist(conn, key)
            for table in ("albums", "songs"):
                ln_album_cache.clear_artist_rows(conn, table, key)
    finally:
        conn.close()


def _override_artist(host: Host, args: argparse.Namespace) -> int:
    """Save one artist ruling; an identity ruling clears the cached row."""
    paths = ln_cli.paths_of(host)
    current = ln_overrides.load(paths)
    # Refuse a name with nothing to match on before any file is copied in.
    ln_overrides.with_artist(current, ArtistOverride(args.artist))
    try:
        override, what = _ruling(paths, current, args)
    except ValueError as error:
        ln_cli.complain(host, str(error))
        return ln_cli.EXIT_REFUSED
    updated = ln_overrides.with_artist(current, override)
    ln_overrides.save(paths, updated)
    _drop_replaced_photo(paths, current, updated, args.artist)
    if override.mbid is not None or override.no_match:
        _clear_artist(paths, artist_key(override.name))
        ln_cli.say(host, f"override saved: {args.artist}: {what}; {REFETCH_HINT}")
    else:
        ln_cli.say(host, f"override saved: {args.artist}: {what}")
    return ln_cli.EXIT_OK


def _override_cover(host: Host, args: argparse.Namespace) -> int:
    """Save one cover image and clear the cover's cached row."""
    key = args.cover_key
    if not ln_names.is_cover_key(key):
        ln_cli.complain(host, BAD_COVER_KEY)
        return ln_cli.EXIT_REFUSED
    paths = ln_cli.paths_of(host)
    current = ln_overrides.load(paths)
    stem = f"{COVER_STEM_PREFIX}{key}"
    target = stem + args.image.suffix.lower()
    _refuse_held_name(_named_elsewhere(current, target, cover=key))
    image = ln_overrides.copy_in(paths, args.image, stem=stem)
    ln_overrides.save(paths, ln_overrides.with_cover(current, key, image))
    conn = ln_cache.open_cache(paths.cache_db)
    try:
        ln_cache.clear_cover(conn, key)
    finally:
        conn.close()
    ln_cli.say(host, f"override saved: cover {key}")
    return ln_cli.EXIT_OK


def _note_answer(args: argparse.Namespace) -> tuple[str | None, bool, str | None, str]:
    """The (mbid, no_match, summary, label) carried by an album or song override."""
    if args.mbid is not None:
        return ln_cli.checked_mbid(args.mbid), False, None, "mbid"
    if args.no_match:
        return None, True, None, "no match"
    return None, False, ln_overrides.read_summary(args.summary_file), "summary"


def _clear_note(paths: Paths, *, kind: str, key: str) -> None:
    """Forget one cached album or song row so the next lookup uses the new ruling."""
    conn = ln_cache.open_cache(paths.cache_db)
    try:
        if kind == "album":
            ln_album_cache.clear_album(conn, key)
        else:
            ln_song_cache.clear_song(conn, key)
    finally:
        conn.close()


def _override_album(host: Host, args: argparse.Namespace) -> int:
    """Save one album ruling; an identity ruling clears the cached album row."""
    if not artist_key(args.artist):
        ln_cli.complain(host, ln_cli.NO_KEY)
        return ln_cli.EXIT_REFUSED
    if not ln_names.name_key(args.album):
        ln_cli.complain(host, NO_ALBUM_KEY)
        return ln_cli.EXIT_REFUSED
    paths = ln_cli.paths_of(host)
    current = ln_overrides.load(paths)
    try:
        mbid, no_match, summary, what = _note_answer(args)
    except ValueError as error:
        ln_cli.complain(host, str(error))
        return ln_cli.EXIT_REFUSED
    key = ln_names.album_cover_key(args.artist, args.album)
    override = AlbumOverride(
        key=key, artist=args.artist, album=args.album,
        mbid=mbid, no_match=no_match, summary=summary,
    )  # fmt: skip
    ln_overrides.save(paths, ln_overrides.with_album(current, override))
    if mbid is not None or no_match:
        _clear_note(paths, kind="album", key=key)
    ln_cli.say(host, f"override saved: album {args.artist} / {args.album}: {what}")
    return ln_cli.EXIT_OK


def _override_song(host: Host, args: argparse.Namespace) -> int:
    """Save one song ruling; an identity ruling clears the cached song row."""
    if not artist_key(args.artist):
        ln_cli.complain(host, ln_cli.NO_KEY)
        return ln_cli.EXIT_REFUSED
    if not ln_names.name_key(args.title):
        ln_cli.complain(host, NO_TITLE_KEY)
        return ln_cli.EXIT_REFUSED
    if args.album is not None and not ln_names.name_key(args.album):
        ln_cli.complain(host, NO_ALBUM_KEY)
        return ln_cli.EXIT_REFUSED
    paths = ln_cli.paths_of(host)
    current = ln_overrides.load(paths)
    try:
        mbid, no_match, summary, what = _note_answer(args)
    except ValueError as error:
        ln_cli.complain(host, str(error))
        return ln_cli.EXIT_REFUSED
    key = ln_names.song_key(args.artist, args.title, args.album)
    override = SongOverride(
        key=key, artist=args.artist, title=args.title, album=args.album,
        mbid=mbid, no_match=no_match, summary=summary,
    )  # fmt: skip
    ln_overrides.save(paths, ln_overrides.with_song(current, override))
    if mbid is not None or no_match:
        _clear_note(paths, kind="song", key=key)
    ln_cli.say(host, f"override saved: song {args.artist} / {args.title}: {what}")
    return ln_cli.EXIT_OK


def run_override(host: Host, args: argparse.Namespace) -> int:
    """Record one artist, album, song, or cover ruling; 1 when it is refused."""
    if args.cover_key is not None:
        return _override_cover(host, args)
    if args.title is not None:
        return _override_song(host, args)
    if args.album is not None:
        return _override_album(host, args)
    return _override_artist(host, args)
