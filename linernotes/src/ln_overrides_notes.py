"""Album and song sections of `overrides.toml`: validation, parsing, rendering, and merging.

Split from `ln_overrides.py` to keep each module focused and short. Both sections share the
same shape: a bare key (`album-<hash>` or `song-<hash>` when written by `override`), optional
human-readable names (`artist`, `album`, and `title` for a song), an optional identity ruling
(`mbid` or `no_match`, never both), and an optional `summary`.

Entry point assumptions: imported by `ln_overrides.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_musicbrainz
import store_config
from ln_types import AlbumOverride, Overrides, SongOverride

#: The fields an `[album."<key>"]` table may hold.
ALBUM_FIELDS: Final = frozenset({"artist", "album", "mbid", "no_match", "summary"})
#: The fields a `[song."<key>"]` table may hold.
SONG_FIELDS: Final = frozenset(
    {"artist", "title", "album", "mbid", "no_match", "summary"}
)


def _check_identity(
    entry: str,
    mbid: str | None,
    no_match: bool,
    err: type[Exception],
) -> None:
    """Refuse an entry that sets both mbid and no_match, or a malformed MBID."""
    if mbid is not None and no_match:
        raise err(f"{entry}: has both mbid and no_match")
    if mbid is not None and not ln_musicbrainz.valid_mbid(mbid):
        raise err(f"{entry}: mbid is not a lower-case UUID")


def check_album(
    override: AlbumOverride,
    *,
    entry_of: Callable[[str, str], str],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> str:
    """Validate one album ruling; returns its key."""
    entry = entry_of("album", override.key)
    check_bare(entry, "key", override.key)
    _check_identity(entry, override.mbid, override.no_match, err)
    return override.key


def check_song(
    override: SongOverride,
    *,
    entry_of: Callable[[str, str], str],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> str:
    """Validate one song ruling; returns its key."""
    entry = entry_of("song", override.key)
    check_bare(entry, "key", override.key)
    _check_identity(entry, override.mbid, override.no_match, err)
    return override.key


def album_from_table(
    key: str,
    table: object,
    *,
    entry_of: Callable[[str, str], str],
    typed: Callable[[Mapping[str, object], str, str, type], object],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> AlbumOverride:
    """Build one validated album ruling from its TOML table."""
    entry = entry_of("album", key)
    if not isinstance(table, dict):
        raise err(f"{entry}: must be a table")
    if not set(table) <= ALBUM_FIELDS:
        raise err(f"{entry}: holds a field linernotes does not know")
    mbid = typed(table, entry, "mbid", str)
    artist = typed(table, entry, "artist", str)
    album = typed(table, entry, "album", str)
    summary = typed(table, entry, "summary", str)
    override = AlbumOverride(
        key=key,
        artist=artist if isinstance(artist, str) else "",
        album=album if isinstance(album, str) else "",
        mbid=mbid.lower() if isinstance(mbid, str) else None,
        no_match=typed(table, entry, "no_match", bool) is True,
        summary=summary if isinstance(summary, str) else None,
    )
    check_album(override, entry_of=entry_of, check_bare=check_bare, err=err)
    return override


def song_from_table(
    key: str,
    table: object,
    *,
    entry_of: Callable[[str, str], str],
    typed: Callable[[Mapping[str, object], str, str, type], object],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> SongOverride:
    """Build one validated song ruling from its TOML table."""
    entry = entry_of("song", key)
    if not isinstance(table, dict):
        raise err(f"{entry}: must be a table")
    if not set(table) <= SONG_FIELDS:
        raise err(f"{entry}: holds a field linernotes does not know")
    mbid = typed(table, entry, "mbid", str)
    artist = typed(table, entry, "artist", str)
    title = typed(table, entry, "title", str)
    album = typed(table, entry, "album", str)
    summary = typed(table, entry, "summary", str)
    override = SongOverride(
        key=key,
        artist=artist if isinstance(artist, str) else "",
        title=title if isinstance(title, str) else "",
        album=album if isinstance(album, str) else None,
        mbid=mbid.lower() if isinstance(mbid, str) else None,
        no_match=typed(table, entry, "no_match", bool) is True,
        summary=summary if isinstance(summary, str) else None,
    )
    check_song(override, entry_of=entry_of, check_bare=check_bare, err=err)
    return override


def validate_notes(
    overrides: Overrides,
    *,
    entry_of: Callable[[str, str], str],
    check_bare: Callable[[str, str, str], None],
    check_encodes: Callable[[str, tuple[str | None, ...]], None],
    err: type[Exception],
) -> None:
    """Validate every album and song entry in `overrides`."""
    for key, album in overrides.albums.items():
        entry = entry_of("album", album.key)
        if check_album(album, entry_of=entry_of, check_bare=check_bare, err=err) != key:
            raise err(f"{entry}: filed under a key that is not its own")
        check_encodes(entry, (album.key, album.artist, album.album, album.summary))
    for key, song in overrides.songs.items():
        entry = entry_of("song", song.key)
        if check_song(song, entry_of=entry_of, check_bare=check_bare, err=err) != key:
            raise err(f"{entry}: filed under a key that is not its own")
        check_encodes(
            entry, (song.key, song.artist, song.title, song.album, song.summary)
        )


def album_lines(override: AlbumOverride) -> list[str]:
    """The TOML lines of one album table, header first."""
    lines = [f"[album.{store_config.toml_string(override.key)}]"]
    if override.artist:
        lines.append(f"artist = {store_config.toml_string(override.artist)}")
    if override.album:
        lines.append(f"album = {store_config.toml_string(override.album)}")
    if override.mbid is not None:
        lines.append(f"mbid = {store_config.toml_string(override.mbid)}")
    if override.no_match:
        lines.append("no_match = true")
    if override.summary is not None:
        lines.append(f"summary = {store_config.toml_string(override.summary)}")
    return lines


def song_lines(override: SongOverride) -> list[str]:
    """The TOML lines of one song table, header first."""
    lines = [f"[song.{store_config.toml_string(override.key)}]"]
    if override.artist:
        lines.append(f"artist = {store_config.toml_string(override.artist)}")
    if override.title:
        lines.append(f"title = {store_config.toml_string(override.title)}")
    if override.album is not None:
        lines.append(f"album = {store_config.toml_string(override.album)}")
    if override.mbid is not None:
        lines.append(f"mbid = {store_config.toml_string(override.mbid)}")
    if override.no_match:
        lines.append("no_match = true")
    if override.summary is not None:
        lines.append(f"summary = {store_config.toml_string(override.summary)}")
    return lines


def merge_album(
    overrides: Overrides,
    override: AlbumOverride,
    *,
    entry_of: Callable[[str, str], str],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> Overrides:
    """`overrides` with `override` merged into any entry for the same album key."""
    key = check_album(override, entry_of=entry_of, check_bare=check_bare, err=err)
    old = overrides.albums.get(key)
    mbid, no_match = override.mbid, override.no_match
    if mbid is None and not no_match and old is not None:
        mbid, no_match = old.mbid, old.no_match
    summary = (
        old.summary
        if override.summary is None and old is not None
        else override.summary
    )
    merged = AlbumOverride(
        key=key,
        artist=override.artist or (old.artist if old else ""),
        album=override.album or (old.album if old else ""),
        mbid=mbid,
        no_match=no_match,
        summary=summary,
    )
    return Overrides(
        artists=overrides.artists,
        covers=overrides.covers,
        albums={**overrides.albums, key: merged},
        songs=overrides.songs,
    )


def merge_song(
    overrides: Overrides,
    override: SongOverride,
    *,
    entry_of: Callable[[str, str], str],
    check_bare: Callable[[str, str, str], None],
    err: type[Exception],
) -> Overrides:
    """`overrides` with `override` merged into any entry for the same song key."""
    key = check_song(override, entry_of=entry_of, check_bare=check_bare, err=err)
    old = overrides.songs.get(key)
    mbid, no_match = override.mbid, override.no_match
    if mbid is None and not no_match and old is not None:
        mbid, no_match = old.mbid, old.no_match
    album = old.album if override.album is None and old is not None else override.album
    summary = (
        old.summary
        if override.summary is None and old is not None
        else override.summary
    )
    merged = SongOverride(
        key=key,
        artist=override.artist or (old.artist if old else ""),
        title=override.title or (old.title if old else ""),
        album=album,
        mbid=mbid,
        no_match=no_match,
        summary=summary,
    )
    return Overrides(
        artists=overrides.artists,
        covers=overrides.covers,
        albums=overrides.albums,
        songs={**overrides.songs, key: merged},
    )
