"""Runtime lookup preferences and `lyricsmith` discovery for `listensmith relay`.

Persists the two opt-in online lookup switches (`auto_fetch_lyrics` and
`online_lookup_notes`) atomically in `<store data_dir>/lookup-prefs.json` so Monitor
Settings can toggle them live over `GET/POST /1/lookup-prefs` without restarting the relay.

Also discovers `lyricsmith` at runtime in strict precedence order:
1. Optional explicit configured path (e.g. from `relay.toml`),
2. `PATH` or standard Homebrew prefixes (`/opt/homebrew/bin/lyricsmith`, `/usr/local/bin/lyricsmith`).

Entry point assumptions: imported only, with `src/` on `sys.path` via `rl_libs`.
"""

from __future__ import annotations

import json
import shutil
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Final

import rl_libs  # noqa: F401 - puts atomic_write and store_config on sys.path
import atomic_write
import rl_files
import rl_net
import store_config

if TYPE_CHECKING:  # pragma: no cover - typing only
    from rl_server import RelayHandler

#: Persisted lookup preferences filename inside the store data folder.
PREFS_FILE_NAME: Final = "lookup-prefs.json"
#: Maximum POST body accepted by `/1/lookup-prefs`.
MAX_PREFS_BYTES: Final = 256
#: Maximum persisted `lookup-prefs.json` size read from disk.
MAX_PREFS_FILE_BYTES: Final = 64 * 1024
#: Allowed JSON keys for `/1/lookup-prefs`.
_ALLOWED_KEYS: Final = frozenset({"auto_fetch_lyrics", "online_lookup_notes"})
#: Standard Homebrew locations checked when launchd strips PATH to `/usr/bin:/bin`.
_BREW_CANDIDATES: Final = (
    Path("/opt/homebrew/bin/lyricsmith"),
    Path("/usr/local/bin/lyricsmith"),
)


@dataclass(frozen=True)
class LookupPrefs:
    """Opt-in online lookup switches (both off by default)."""

    auto_fetch_lyrics: bool = False
    online_lookup_notes: bool = False


def _load_prefs(path: Path) -> LookupPrefs:
    """Read `LookupPrefs` from `path`, falling back to defaults when missing or damaged."""
    text = rl_files.read_text_capped(path, MAX_PREFS_FILE_BYTES)
    if text is None:
        return LookupPrefs()
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        return LookupPrefs()
    if not isinstance(raw, dict):
        return LookupPrefs()
    auto = raw.get("auto_fetch_lyrics")
    notes = raw.get("online_lookup_notes")
    return LookupPrefs(
        auto_fetch_lyrics=auto if isinstance(auto, bool) else False,
        online_lookup_notes=notes if isinstance(notes, bool) else False,
    )


class LookupPrefsStore:
    """Thread-safe persisted store for `LookupPrefs`."""

    def __init__(self, path: Path) -> None:
        """Load lookup preferences from `path`, defaulting to off when absent."""
        self._path = path
        self._lock = threading.Lock()
        self._current = _load_prefs(path)

    def get(self) -> LookupPrefs:
        """Current lookup preferences."""
        with self._lock:
            return self._current

    def update(
        self,
        *,
        auto_fetch_lyrics: bool | None = None,
        online_lookup_notes: bool | None = None,
    ) -> LookupPrefs:
        """Update specified switches, persist atomically, and return the new state."""
        with self._lock:
            nxt = LookupPrefs(
                auto_fetch_lyrics=(
                    self._current.auto_fetch_lyrics
                    if auto_fetch_lyrics is None
                    else auto_fetch_lyrics
                ),
                online_lookup_notes=(
                    self._current.online_lookup_notes
                    if online_lookup_notes is None
                    else online_lookup_notes
                ),
            )
            store_config.make_private_folder(self._path.parent)
            payload = json.dumps(
                {
                    "auto_fetch_lyrics": nxt.auto_fetch_lyrics,
                    "online_lookup_notes": nxt.online_lookup_notes,
                },
                indent=2,
            )
            atomic_write.replace_text(self._path, payload + "\n")
            self._current = nxt
            return nxt


def _argv_for_path(path: Path, python_exe: str) -> tuple[str, ...]:
    """Command prefix for executing `path` directly or through `python_exe`."""
    if path.suffix.lower() == ".py":
        return (python_exe, str(path))
    return (str(path),)


def discover_lyricsmith(
    configured: Path | None = None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    python_exe: str = sys.executable,
    brew_paths: tuple[Path, ...] = _BREW_CANDIDATES,
) -> tuple[str, ...] | None:
    """Locate `lyricsmith` via explicit path -> PATH/Homebrew."""
    if configured is not None:
        return _argv_for_path(configured, python_exe) if configured.is_file() else None
    found = which("lyricsmith")
    if found is not None:
        return (found,)
    for candidate in brew_paths:
        if candidate.is_file():
            return (str(candidate),)
    return None


def parse_prefs_update(body: bytes) -> tuple[bool | None, bool | None] | None:
    """Parse a JSON update for `/1/lookup-prefs`; None when malformed or empty."""
    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict) or not raw or not set(raw).issubset(_ALLOWED_KEYS):
        return None
    auto = raw.get("auto_fetch_lyrics")
    notes = raw.get("online_lookup_notes")
    if auto is not None and not isinstance(auto, bool):
        return None
    if notes is not None and not isinstance(notes, bool):
        return None
    return auto, notes


def _prefs_json(prefs: LookupPrefs, *, lyricsmith_available: bool) -> dict[str, object]:
    """JSON body returned by `GET` and `POST /1/lookup-prefs`."""
    return {
        "auto_fetch_lyrics": prefs.auto_fetch_lyrics,
        "online_lookup_notes": prefs.online_lookup_notes,
        "lyricsmith_available": lyricsmith_available,
    }


def serve_get_prefs(handler: RelayHandler) -> None:
    """Answer `GET /1/lookup-prefs` (read-only booleans, loopback origin only)."""
    server = handler.relay_server()
    if not rl_net.peer_is_loopback(handler.peer()):
        handler.answer_error(HTTPStatus.FORBIDDEN, "writes come from this Mac only")
        return
    hosts = handler.headers.get_all("Host") or []
    if len(hosts) != 1 or not rl_net.host_is_loopback_origin(
        str(hosts[0]), port=server.port
    ):
        handler.answer_error(
            HTTPStatus.FORBIDDEN, "host is not this relay's loopback origin"
        )
        return
    prefs = server.lookup_prefs.get()
    handler.send_json(
        HTTPStatus.OK,
        _prefs_json(prefs, lyricsmith_available=server.lyricsmith_cmd is not None),
    )


def serve_post_prefs(handler: RelayHandler) -> None:
    """Answer `POST /1/lookup-prefs` after loopback + token verification."""
    body = handler.guarded_body(MAX_PREFS_BYTES)
    if body is None:
        return
    parsed = parse_prefs_update(body)
    if parsed is None:
        handler.answer_error(HTTPStatus.BAD_REQUEST, "invalid lookup preferences")
        return
    server = handler.relay_server()
    auto, notes = parsed
    prefs = server.lookup_prefs.update(
        auto_fetch_lyrics=auto, online_lookup_notes=notes
    )
    handler.send_json(
        HTTPStatus.OK,
        _prefs_json(prefs, lyricsmith_available=server.lyricsmith_cmd is not None),
    )
