"""`show` and `list`: inspect held artist, album, and song records from the cache.

`show` prints what is held for one artist, album, or song with `overrides.toml` applied,
either as labeled text lines or as one JSON object (`--json`). `list` enumerates cached
and override-only artists, albums, and songs read-only, with optional filtering by kind,
state, casefold substring query, and per-kind limit.

Entry point assumptions: imported by `linernotes.py`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from typing import Final

import ln_album_cache
import ln_cli
import ln_names
import ln_overrides
import ln_read
import ln_run
import ln_song_read
import ln_store_read
from ln_host import Host
from ln_types import AlbumOverride, ArtistOverride, Overrides, Paths, SongOverride

#: Exit message when `list` finds no matching artists, albums, or songs.
NOTHING_CACHED: Final = "nothing cached"
#: Refusal messages for blank show targets and negative list limits.
BAD_ALBUM: Final = "--album is blank"
BAD_TITLE: Final = "--title is blank"
BAD_LIMIT: Final = "--limit must be 0 or greater"
#: Valid `--kind` and `--state` choices for `list`.
LIST_KINDS: Final = ("artists", "albums", "songs", "all")
LIST_STATES: Final = ("sure", "review", "no_match", "failed", "pending", "all")


def _emit_json(host: Host, payload: dict[str, object]) -> None:
    """Emit one JSON object on stdout, escaping DEL before `spell_unsafe` runs."""
    ln_cli.say(host, json.dumps(payload).replace("\x7f", "\\u007f"))


def _emit_not_held(host: Host, label: str, *, as_json: bool) -> int:
    """Report a missing record (on stderr for `--json`, stdout for text) and exit 1."""
    message = f"not held: {label}"
    if as_json:
        ln_run.emit(message, host.err)
    else:
        ln_cli.say(host, message)
    return ln_cli.EXIT_REFUSED


def _credit_text(info: ln_read.ArtistInfo) -> str | None:
    """The credit line's value, or None when the photo has no credit."""
    credit = info.credit
    if credit is None:
        return None
    license_text = credit.license
    if credit.nonfree and license_text != "non-free":
        license_text = f"{license_text} (non-free)"
    parts = (license_text, credit.author, credit.source_url)
    return "; ".join(part for part in parts if part)


def _labeled(values: tuple[tuple[str, str | None], ...]) -> list[str]:
    """Render `(label, value)` pairs as `label: value` lines, substituting `none`."""
    return [f"{label}: {value or 'none'}" for label, value in values]


def show_lines(paths: Paths, info: ln_read.ArtistInfo) -> list[str]:
    """What `show` prints for an artist: the photo as a path inside the data folder."""
    photo = info.photo.relative_to(paths.root).as_posix() if info.photo else None
    lines = _labeled((
        ("artist", info.name), ("state", info.state), ("mbid", info.mbid),
        ("summary", info.summary), ("page", info.page_url), ("photo", photo),
    ))  # fmt: skip
    credit = _credit_text(info)
    if credit is not None:
        lines.append(f"credit: {credit}")
    return lines


def _album_show_lines(info: ln_read.AlbumInfo) -> list[str]:
    """Labeled text lines for one album record."""
    year = None if info.year is None else str(info.year)
    return _labeled((
        ("artist", info.artist), ("album", info.album), ("state", info.state),
        ("mbid", info.mbid), ("year", year), ("summary", info.summary),
        ("page", info.page_url), ("tracks", ", ".join(info.tracks) or None),
    ))  # fmt: skip


def _song_show_lines(info: ln_song_read.SongInfo) -> list[str]:
    """Labeled text lines for one song record."""
    return _labeled((
        ("artist", info.artist), ("title", info.title), ("album", info.album),
        ("state", info.state), ("mbid", info.mbid),
        ("writers", ", ".join(info.writers) or None),
        ("producers", ", ".join(info.producers) or None),
        ("featuring", ", ".join(info.featuring) or None),
        ("summary", info.summary), ("page", info.page_url),
    ))  # fmt: skip


def _artist_json(paths: Paths, info: ln_read.ArtistInfo) -> dict[str, object]:
    """Structured JSON object for one artist record."""
    photo = info.photo.relative_to(paths.root).as_posix() if info.photo else None
    credit: dict[str, object] | None = None
    if info.credit is not None:
        credit = {
            "license": info.credit.license, "author": info.credit.author,
            "source_url": info.credit.source_url, "nonfree": info.credit.nonfree,
        }  # fmt: skip
    return {
        "format": 1, "kind": "artist", "artist": info.name, "state": info.state,
        "mbid": info.mbid, "summary": info.summary, "page_url": info.page_url,
        "photo": photo, "credit": credit,
    }  # fmt: skip


def _album_json(info: ln_read.AlbumInfo) -> dict[str, object]:
    """Structured JSON object for one album record."""
    return {
        "format": 1, "kind": "album", "artist": info.artist, "album": info.album,
        "state": info.state, "mbid": info.mbid, "year": info.year,
        "summary": info.summary, "page_url": info.page_url, "tracks": list(info.tracks),
    }  # fmt: skip


def _song_json(info: ln_song_read.SongInfo) -> dict[str, object]:
    """Structured JSON object for one song record."""
    return {
        "format": 1, "kind": "song", "artist": info.artist, "title": info.title,
        "album": info.album, "state": info.state, "mbid": info.mbid,
        "writers": list(info.writers), "producers": list(info.producers),
        "featuring": list(info.featuring), "summary": info.summary,
        "page_url": info.page_url,
    }  # fmt: skip


def _emit_record(
    host: Host, *, as_json: bool, payload: dict[str, object], lines: list[str]
) -> int:
    """Emit one held record as JSON or labeled lines and exit 0."""
    if as_json:
        _emit_json(host, payload)
    else:
        for line in lines:
            ln_cli.say(host, line)
    return ln_cli.EXIT_OK


def _show_artist(host: Host, paths: Paths, args: argparse.Namespace) -> int:
    """Show one artist record in text or JSON form."""
    info = ln_read.artist_info(paths, args.artist)
    if info is None:
        return _emit_not_held(host, args.artist, as_json=args.json)
    return _emit_record(
        host,
        as_json=args.json,
        payload=_artist_json(paths, info),
        lines=show_lines(paths, info),
    )


def _show_album(host: Host, paths: Paths, args: argparse.Namespace) -> int:
    """Show one album record in text or JSON form."""
    info = ln_read.album_info(paths, args.artist, args.album)
    if info is None:
        return _emit_not_held(host, f"{args.artist} / {args.album}", as_json=args.json)
    return _emit_record(
        host,
        as_json=args.json,
        payload=_album_json(info),
        lines=_album_show_lines(info),
    )


def _show_song(host: Host, paths: Paths, args: argparse.Namespace) -> int:
    """Show one song record in text or JSON form."""
    info = ln_song_read.song_info(paths, args.artist, args.title, args.album)
    if info is None:
        suffix = f" [{args.album}]" if args.album else ""
        return _emit_not_held(
            host, f"{args.artist} / {args.title}{suffix}", as_json=args.json
        )
    return _emit_record(
        host,
        as_json=args.json,
        payload=_song_json(info),
        lines=_song_show_lines(info),
    )


def run_show(host: Host, args: argparse.Namespace) -> int:
    """Print what is held for one artist, album, or song, overrides applied."""
    paths = ln_cli.paths_of(host)
    if args.album is not None and not ln_names.name_key(args.album):
        ln_cli.complain(host, BAD_ALBUM)
        return ln_cli.EXIT_CANNOT
    if args.title is not None and not ln_names.name_key(args.title):
        ln_cli.complain(host, BAD_TITLE)
        return ln_cli.EXIT_CANNOT
    if (args.album is not None or args.title is not None) and not ln_names.artist_key(
        args.artist
    ):
        ln_cli.complain(host, ln_cli.NO_KEY)
        return ln_cli.EXIT_CANNOT
    if args.title is not None:
        return _show_song(host, paths, args)
    if args.album is not None:
        return _show_album(host, paths, args)
    return _show_artist(host, paths, args)


def _artist_has_photo(
    paths: Paths,
    row: sqlite3.Row | None,
    override: ArtistOverride | None,
    state: str,
) -> bool:
    """Whether an artist has a photo file currently present on disk."""
    if override is not None and override.photo is not None:
        return (paths.overrides_dir / override.photo).is_file()
    if row is not None and state == "sure" and row["photo_file"]:
        return (paths.photos / str(row["photo_file"])).is_file()
    return False


def _entry_state(
    row: sqlite3.Row | None,
    override: ArtistOverride | AlbumOverride | SongOverride | None,
) -> str:
    """Effective state: a no-match ruling wins, then the row's, else pending."""
    if override is not None and override.no_match:
        return "no_match"
    if row is None:
        return ln_read.PENDING
    return str(row["state"])


def _load_rows(
    conn: sqlite3.Connection | None, table: str, *, optional: bool = False
) -> dict[str, sqlite3.Row]:
    """Read all rows from `table` keyed by `key`; empty when DB or optional table is absent."""
    if conn is None or (optional and not ln_album_cache.has_table(conn, table)):
        return {}
    return {str(row["key"]): row for row in conn.execute(f"SELECT * FROM {table}")}  # noqa: S608 - table is a code constant


def _entry_facts(
    row: sqlite3.Row | None,
    override: ArtistOverride | AlbumOverride | SongOverride | None,
    state: str,
    *,
    sure_only_mbid: bool = True,
) -> tuple[object, bool]:
    """Effective `(mbid, has_summary)` for one artist, album, or song entry."""
    mbid_ok = state == "sure" if sure_only_mbid else state != "no_match"
    mbid = row["mbid"] if row is not None and mbid_ok else None
    if override is not None and state != "no_match" and override.mbid is not None:
        mbid = override.mbid
    held_summary = row["summary"] if row is not None and state == "sure" else None
    has_summary = bool(
        (override.summary if override is not None else None) or held_summary
    )
    return mbid, has_summary


def _artist_entries(
    paths: Paths, conn: sqlite3.Connection | None, overrides: Overrides
) -> list[dict[str, object]]:
    """Merged artist entries from the cache and overrides."""
    rows = _load_rows(conn, "artists")
    entries: list[dict[str, object]] = []
    for key in set(rows) | set(overrides.artists):
        row = rows.get(key)
        override = overrides.artists.get(key)
        state = _entry_state(row, override)
        name = str(row["name"]) if row is not None else ""
        if override is not None:
            name = name or override.name
        mbid, has_summary = _entry_facts(row, override, state, sure_only_mbid=False)
        entries.append(
            {
                "artist": name,
                "state": state,
                "mbid": mbid,
                "has_summary": has_summary,
                "has_photo": _artist_has_photo(paths, row, override, state),
                "overridden": override is not None,
            }
        )
    return entries


def _album_entries(
    conn: sqlite3.Connection | None, overrides: Overrides
) -> list[dict[str, object]]:
    """Merged album entries from the cache and overrides."""
    rows = _load_rows(conn, "albums", optional=True)
    entries: list[dict[str, object]] = []
    for key in set(rows) | set(overrides.albums):
        row = rows.get(key)
        override = overrides.albums.get(key)
        state = _entry_state(row, override)
        artist = str(row["artist"]) if row is not None else ""
        album = str(row["album"]) if row is not None else ""
        if override is not None:
            artist = artist or override.artist
            album = album or override.album
        mbid, has_summary = _entry_facts(row, override, state)
        entries.append(
            {
                "artist": artist,
                "album": album,
                "state": state,
                "mbid": mbid,
                "has_summary": has_summary,
                "overridden": override is not None,
            }
        )
    return entries


def _song_entries(
    conn: sqlite3.Connection | None, overrides: Overrides
) -> list[dict[str, object]]:
    """Merged song entries from the cache and overrides."""
    rows = _load_rows(conn, "songs", optional=True)
    entries: list[dict[str, object]] = []
    for key in set(rows) | set(overrides.songs):
        row = rows.get(key)
        override = overrides.songs.get(key)
        state = _entry_state(row, override)
        artist = str(row["artist"]) if row is not None else ""
        title = str(row["title"]) if row is not None else ""
        album: str | None = (
            (None if row["album"] is None else str(row["album"]))
            if row is not None
            else None
        )
        if override is not None:
            artist = artist or override.artist
            title = title or override.title
            if row is None:
                album = override.album
        mbid, has_summary = _entry_facts(row, override, state)
        entries.append(
            {
                "artist": artist,
                "title": title,
                "album": album,
                "state": state,
                "mbid": mbid,
                "has_summary": has_summary,
                "overridden": override is not None,
            }
        )
    return entries


def _filter_sort_limit(
    entries: list[dict[str, object]],
    *,
    state: str,
    needle: str,
    limit: int,
    fields: tuple[str, ...],
) -> list[dict[str, object]]:
    """Filter entries by state and casefold substring, sort deterministically, and limit."""
    out: list[dict[str, object]] = []
    for entry in entries:
        if state != "all" and entry["state"] != state:
            continue
        if needle and not any(
            isinstance(entry[f], str) and needle in str(entry[f]).casefold()
            for f in fields
        ):
            continue
        out.append(entry)
    out.sort(
        key=lambda e: (
            *(str(e[f] or "").casefold() for f in fields),
            *(str(e[f] or "") for f in fields),
        )
    )
    return out[:limit] if limit > 0 else out


def _song_label(entry: dict[str, object]) -> str:
    """Display label for one song entry."""
    suffix = f" [{entry['album']}]" if entry["album"] else ""
    return f"{entry['artist']} / {entry['title']}{suffix}"


def _list_text_lines(
    artists: list[dict[str, object]],
    albums: list[dict[str, object]],
    songs: list[dict[str, object]],
) -> list[str]:
    """Concise human-readable lines grouped by kind."""
    sections = (
        ("artists:", artists, lambda e: str(e["artist"])),
        ("albums:", albums, lambda e: f"{e['artist']} / {e['album']}"),
        ("songs:", songs, _song_label),
    )
    lines: list[str] = []
    for heading, items, label_of in sections:
        if items:
            lines.append(heading)
            for entry in items:
                tag = "  (override)" if entry["overridden"] else ""
                lines.append(f"  {label_of(entry)}  {entry['state']}{tag}")
    return lines or [NOTHING_CACHED]


def run_list(host: Host, args: argparse.Namespace) -> int:
    """List cached and override-only artists, albums, and songs."""
    if args.limit < 0:
        ln_cli.complain(host, BAD_LIMIT)
        return ln_cli.EXIT_CANNOT
    paths = ln_cli.paths_of(host)
    overrides = ln_overrides.load(paths)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=ln_read.READ_TIMEOUT_S)
    needle = str(args.query).casefold()
    want = args.kind
    try:
        raw = {
            "artists": _artist_entries(paths, conn, overrides)
            if want in ("artists", "all")
            else [],
            "albums": _album_entries(conn, overrides)
            if want in ("albums", "all")
            else [],
            "songs": _song_entries(conn, overrides) if want in ("songs", "all") else [],
        }
    finally:
        if conn is not None:
            conn.close()
    field_map = {
        "artists": ("artist",),
        "albums": ("artist", "album"),
        "songs": ("artist", "title", "album"),
    }
    filtered = {
        k: _filter_sort_limit(
            raw[k],
            state=args.state,
            needle=needle,
            limit=args.limit,
            fields=field_map[k],
        )
        for k in ("artists", "albums", "songs")
    }
    return _emit_record(
        host,
        as_json=args.json,
        payload={"format": 1, **filtered},
        lines=_list_text_lines(
            filtered["artists"], filtered["albums"], filtered["songs"]
        ),
    )
