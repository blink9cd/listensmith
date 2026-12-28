"""Read/write lyrics cache and per-track "never search" opt-out for `listensmith relay`.

Stores auto-fetched lyrics under `<store data_dir>/lyrics-cache/` keyed by a SHA-256
digest of the track's identity so:
- Paid Apple Music streams (no local audio file) and local library files both work,
- Local library files are never modified,
- Local `.ttml`/`.lrc`/embedded tags always take priority over cached lyrics,
- Marking a track "never search" deletes its cached file and records its hash in
  `never-search.json` so the relay will not search for it again.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rl_libs`.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Final

import rl_libs  # noqa: F401 - puts atomic_write and store_config on sys.path
import atomic_write
import rl_files
import rl_health
import rl_lrc
import store_config
from rl_types import Lyrics, TimedLyrics, UntimedLyrics

if TYPE_CHECKING:  # pragma: no cover - typing only
    from rl_server import RelayHandler
    from rl_tracks import Resolved, Tracks

#: Cache subfolder inside the store data directory.
CACHE_DIR_NAME: Final = "lyrics-cache"
#: JSON list of track identity hashes excluded from auto-fetch.
NEVER_SEARCH_FILE: Final = "never-search.json"
#: Maximum POST body accepted by `/1/lyrics-never-search`.
MAX_NEVER_SEARCH_BYTES: Final = 256
#: Hard timeout for a background `lyricsmith fetch` subprocess.
FETCH_TIMEOUT_S: Final = 20.0
#: Maximum stdout read from `lyricsmith fetch`, aligned with `rl_health.TreeRunner`.
MAX_FETCH_OUTPUT_BYTES: Final = rl_health.MAX_ANSWER_BYTES
#: Maximum cached lyrics file size read back from disk (matches `MAX_FETCH_OUTPUT_BYTES`).
_MAX_CACHED_BYTES: Final = MAX_FETCH_OUTPUT_BYTES
#: Maximum persisted `never-search.json` size read from disk.
_MAX_NEVER_SEARCH_FILE_BYTES: Final = MAX_FETCH_OUTPUT_BYTES


def identity_hash(identity: tuple[str, ...]) -> str:
    """Stable 32-hex-char filename key derived from `identity` (contains no PII)."""
    raw = json.dumps(list(identity), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _load_never_search(path: Path) -> set[str]:
    """Read the set of excluded hashes from `path`; empty when missing or damaged."""
    text = rl_files.read_text_capped(path, _MAX_NEVER_SEARCH_FILE_BYTES)
    if text is None:
        return set()
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return set()
    if not isinstance(raw, list):
        return set()
    return {item for item in raw if isinstance(item, str) and item}


class LyricsCache:
    """Thread-safe cache of auto-fetched lyrics and per-track never-search entries."""

    def __init__(self, root: Path) -> None:
        """Open the lyrics cache rooted at `root` and load `never-search.json`."""
        self._root = root
        self._never_path = root / NEVER_SEARCH_FILE
        self._lock = threading.Lock()
        self._never = _load_never_search(self._never_path)

    def is_never_search(self, identity: tuple[str, ...]) -> bool:
        """True when `identity` has been marked never-search by the listener."""
        digest = identity_hash(identity)
        with self._lock:
            return digest in self._never

    def mark_never_search(self, identity: tuple[str, ...]) -> None:
        """Record `identity` in `never-search.json` and remove any cached lyrics for it."""
        digest = identity_hash(identity)
        with self._lock:
            self._never.add(digest)
            store_config.make_private_folder(self._root)
            payload = json.dumps(sorted(self._never), indent=2) + "\n"
            atomic_write.replace_text(self._never_path, payload)
            for ext in (".lrc", ".txt"):
                (self._root / f"{digest}{ext}").unlink(missing_ok=True)

    def read(self, identity: tuple[str, ...]) -> Lyrics:
        """Read cached timed or untimed lyrics for `identity`; None if absent or excluded."""
        digest = identity_hash(identity)
        with self._lock:
            if digest in self._never:
                return None
        lrc_path = self._root / f"{digest}.lrc"
        text = self._read_text(lrc_path)
        if text is not None:
            parsed = rl_lrc.parse_lrc(text)
            if isinstance(parsed, TimedLyrics):
                return parsed
        txt_path = self._root / f"{digest}.txt"
        plain = self._read_text(txt_path)
        if plain is not None and plain.strip():
            return UntimedLyrics(plain.strip())
        return None

    def write(self, identity: tuple[str, ...], *, kind: str, text: str) -> bool:
        """Cache `text` (`timed` or `untimed`) for `identity`; False if excluded or invalid."""
        cleaned = text.strip()
        if not cleaned or kind not in {"timed", "untimed"}:
            return False
        digest = identity_hash(identity)
        with self._lock:
            if digest in self._never:
                return False
            store_config.make_private_folder(self._root)
            ext = ".lrc" if kind == "timed" else ".txt"
            other = ".txt" if kind == "timed" else ".lrc"
            atomic_write.replace_text(self._root / f"{digest}{ext}", cleaned + "\n")
            (self._root / f"{digest}{other}").unlink(missing_ok=True)
            return True

    @staticmethod
    def _read_text(path: Path) -> str | None:
        """Read a bounded regular text file; None when missing, symlink, or oversized."""
        raw = rl_files.read_regular_capped(path, _MAX_CACHED_BYTES)
        if not raw:
            return None
        return raw.decode("utf-8", errors="replace")


def fetch_lyrics_via_cli(
    command_prefix: Sequence[str],
    *,
    artist: str,
    title: str,
    album: str | None = None,
    duration_s: float | None = None,
    run: Callable[[Sequence[str], float], tuple[int, str]] | None = None,
) -> tuple[str, str] | None:
    """Invoke `<command_prefix> fetch` and return `(kind, text)` when lyrics are found."""
    argv = [
        *command_prefix,
        "fetch",
        f"--artist={artist}",
        f"--title={title}",
    ]
    if album:
        argv.append(f"--album={album}")
    if duration_s is not None and duration_s > 0:
        argv.append(f"--duration={duration_s:.1f}")
    runner = (
        rl_health.real_runner(max_bytes=MAX_FETCH_OUTPUT_BYTES) if run is None else run
    )
    try:
        code, stdout = runner(argv, FETCH_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if code != 0:
        return None
    try:
        data = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("kind")
    text = data.get("text")
    if kind in {"timed", "untimed"} and isinstance(text, str) and text.strip():
        return str(kind), text
    return None


def parse_never_search_key(body: bytes) -> str | None:
    """Parse `{"key": "<track key>"}` from `body`, else None."""
    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict) or set(raw) != {"key"}:
        return None
    key = raw.get("key")
    return key if isinstance(key, str) and key else None


def serve_never_search(handler: RelayHandler) -> None:
    """Handle `POST /1/lyrics-never-search` (loopback + token guarded)."""
    body = handler.guarded_body(MAX_NEVER_SEARCH_BYTES)
    if body is None:
        return
    key = parse_never_search_key(body)
    if key is None:
        handler.answer_error(HTTPStatus.BAD_REQUEST, "invalid never-search request")
        return
    if not handler.relay_server().relay.mark_never_search(key):
        handler.answer_error(HTTPStatus.NOT_FOUND, "nothing held for this key")
        return
    handler.send_json(HTTPStatus.OK, {"status": "ok"})


def patch_track(
    tracks: Tracks,
    identity: tuple[str, ...],
    transform: Callable[[Resolved], Resolved],
) -> str | None:
    """Update the held entry for `identity` via `transform`; return its key or None."""
    from rl_tracks import held_size

    with tracks._lock:
        current = tracks._by_identity.get(identity)
        if current is None:
            return None
        resolved = transform(current.resolved)
        tracks._by_identity[identity] = replace(current, resolved=resolved)
        tracks._held_bytes += held_size(resolved) - held_size(current.resolved)
        return resolved.key
