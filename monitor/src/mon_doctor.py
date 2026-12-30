"""`doctor` and `configure`: preflight checks and atomic settings updates for Monitor.

Mirrors the Swift app's `SetupDoctor.swift` 1-for-1:
- `doctor` inspects `settings.json` (refusing symlinks, missing files, invalid JSON, or
  unsupported format) and validates `python`, `listensmith`, optional `scrobbler`, and
  `relay_url` (warning when the port is omitted, which disables lyrics timing nudges).
- `configure` merges supplied CLI flags with existing `settings.json` (if present),
  validates with the same preflight checks, and writes `settings.json` atomically with
  mode `0600` without rebuilding `Listensmith Monitor.app`.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the store's
`src/`, the kit's `src/`, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal

import atomic_write
import mk_layout
import mon_apple_music
import mon_layout
import mon_podcasts
import mon_spotify
import mon_status
import store_config

#: Severity of one preflight check, matching Swift's `DoctorCheckStatus`.
CheckStatus = Literal["pass", "warning", "fail"]
#: Runner signature for executing an adapter's ``status --json`` command.
StatusRunner = mon_apple_music.StatusRunner

#: Accepted schemes for `relay_url`.
_RELAY_SCHEMES: Final = frozenset({"http", "https"})


@dataclass(frozen=True)
class DoctorCheck:
    """One row of the Monitor preflight checklist."""

    name: str
    status: CheckStatus
    message: str

    def to_dict(self) -> dict[str, str]:
        """Serialize as a plain JSON-ready dictionary."""
        return {
            "name": self.name,
            "status": self.status,
            "message": self.message,
        }


def parse_relay_url(raw: str) -> tuple[str, bool] | None:
    """Parse an http(s) URL with a non-empty host; return `(normalized, has_port)` or None.

    Rejects query, fragment, or userinfo and ensures the path ends with `/`.
    """
    text = raw.strip()
    if "?" in text or "#" in text:
        return None
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if (
        scheme not in _RELAY_SCHEMES
        or not parts.hostname
        or (port is not None and not (1 <= port <= 65535))
        or parts.username is not None
        or parts.password is not None
    ):
        return None
    path = parts.path if parts.path.endswith("/") else f"{parts.path}/"
    return urllib.parse.urlunsplit(
        (scheme, parts.netloc, path, "", "")
    ), port is not None


def check_required_file(name: str, raw: str) -> DoctorCheck:
    """Preflight check for a required absolute file path."""
    path_text = raw.strip()
    candidate = Path(path_text)
    if not path_text or not candidate.is_absolute():
        return DoctorCheck(name, "fail", f"{name} must be an absolute path")
    if not candidate.is_file():
        return DoctorCheck(name, "fail", f"file not found at {path_text}")
    return DoctorCheck(name, "pass", f"found at {path_text}")


def check_optional_file(name: str, raw: str | None) -> DoctorCheck:
    """Preflight check for an optional absolute file path (`None` passes as unset)."""
    if raw is None:
        return DoctorCheck(name, "pass", "Optional (no Scrobbler row will be shown)")
    return check_required_file(name, raw)


def check_relay_url(raw: str) -> DoctorCheck:
    """Preflight check for the relay base URL."""
    parsed = parse_relay_url(raw)
    if parsed is None:
        return DoctorCheck(
            "relay_url",
            "fail",
            "must be an http:// or https:// address with a host",
        )
    normalized, has_port = parsed
    if not has_port:
        return DoctorCheck(
            "relay_url",
            "warning",
            "reachable, but lyrics timing nudges require an explicit port",
        )
    return DoctorCheck("relay_url", "pass", normalized)


def check_settings_target(settings_path: Path) -> DoctorCheck:
    """Preflight check that `settings_path` is not a symbolic link."""
    if settings_path.is_symlink():
        return DoctorCheck(
            "settings",
            "fail",
            f"refused: {settings_path} is a symbolic link",
        )
    return DoctorCheck(
        "settings",
        "pass",
        f"ready to write atomically to {settings_path}",
    )


def preflight_checks(
    *,
    python: str,
    listensmith: str,
    scrobbler: str | None,
    relay_url: str,
    settings_path: Path,
) -> list[DoctorCheck]:
    """Run all five preflight checks on candidate settings."""
    return [
        check_required_file("python", python),
        check_required_file("listensmith", listensmith),
        check_optional_file("scrobbler", scrobbler),
        check_relay_url(relay_url),
        check_settings_target(settings_path),
    ]


def _decode_json_object(data: bytes) -> dict[str, object] | None:
    """Decode UTF-8 JSON bytes into a dict, or return None on malformed input."""
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _load_raw_settings(
    settings_path: Path,
) -> tuple[dict[str, object] | None, DoctorCheck]:
    """Read and minimally validate `settings.json` for `doctor`."""
    if settings_path.is_symlink():
        return None, DoctorCheck(
            "settings",
            "fail",
            f"refused: {settings_path} is a symbolic link",
        )
    try:
        data = atomic_write.read_bytes_nofollow(
            settings_path, max_bytes=mon_status.SETTINGS_MAX_BYTES
        ).data
    except FileNotFoundError:
        return None, DoctorCheck(
            "settings",
            "fail",
            f"settings.json not found at {settings_path}",
        )
    except OSError as error:
        return None, DoctorCheck(
            "settings",
            "fail",
            f"settings.json cannot be read ({type(error).__name__})",
        )
    document = _decode_json_object(data)
    if document is None:
        return None, DoctorCheck(
            "settings",
            "fail",
            "settings.json is not a valid JSON object",
        )
    form = document.get("format")
    if type(form) is not int or form != mon_layout.SETTINGS_FORMAT:
        return None, DoctorCheck(
            "settings",
            "fail",
            f"settings.json format is not {mon_layout.SETTINGS_FORMAT}",
        )
    return document, DoctorCheck(
        "settings", "pass", f"valid settings at {settings_path}"
    )


def _string_field(document: dict[str, object], key: str) -> str:
    """Extract a string field from `document`, or empty string if missing/wrong type."""
    value = document.get(key)
    return value if isinstance(value, str) else ""


def _optional_string_field(document: dict[str, object], key: str) -> str | None:
    """Extract an optional string field; non-string non-null values fail path check."""
    value = document.get(key)
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def check_apple_music_adapter(
    python: str,
    listensmith: str,
    *,
    run_status: StatusRunner = mon_apple_music.default_run_status,
) -> DoctorCheck:
    """Preflight check for an installed optional Apple Music adapter."""
    status, message = mon_apple_music.evaluate_doctor_check(
        python, listensmith, run_status=run_status
    )
    check_status: CheckStatus = (
        "pass" if status == "pass" else "fail" if status == "fail" else "warning"
    )
    return DoctorCheck(mon_apple_music.TOOL_NAME, check_status, message)


def check_spotify_adapter(home: Path, layout: mk_layout.Layout) -> DoctorCheck:
    """Preflight check for an installed optional Spotify adapter."""
    payload, error = mon_spotify.read_status_file(
        mon_layout.spotify_status_path(home, layout)
    )
    if error == "missing":
        return DoctorCheck(
            "spotify",
            "warning",
            "installed, but status.json not found yet",
        )
    if error is not None or payload is None:
        return DoctorCheck(
            "spotify",
            "fail",
            f"spotify status.json cannot be read ({error})",
        )
    problems = mon_spotify.evaluate_status(payload)
    if problems:
        return DoctorCheck(
            "spotify",
            "warning",
            "; ".join(text for text, _cause in problems),
        )
    automation = payload.get("automation_state")
    state_label = automation if isinstance(automation, str) else "unknown"
    return DoctorCheck("spotify", "pass", f"running (automation {state_label})")


def check_podcasts_adapter(home: Path, layout: mk_layout.Layout) -> DoctorCheck:
    """Preflight check for an installed optional Apple Podcasts adapter."""
    payload, error = mon_podcasts.read_status_file(
        mon_layout.podcasts_status_path(home, layout)
    )
    if error == "missing":
        return DoctorCheck(
            "podcasts",
            "warning",
            "installed, but status.json not found yet",
        )
    if error is not None or payload is None:
        return DoctorCheck(
            "podcasts",
            "fail",
            f"podcasts status.json cannot be read ({error})",
        )
    problems = mon_podcasts.evaluate_status(payload)
    if problems:
        return DoctorCheck(
            "podcasts",
            "warning",
            "; ".join(text for text, _cause in problems),
        )
    access = payload.get("access_state")
    state_label = access if isinstance(access, str) else "unknown"
    return DoctorCheck("podcasts", "pass", f"running (access {state_label})")


def doctor_checks(
    home: Path,
    *,
    layout: mk_layout.Layout | None = None,
    run_status: StatusRunner = mon_apple_music.default_run_status,
) -> list[DoctorCheck]:
    """Inspect `settings.json` under `home` and return every preflight check."""
    resolved = layout if layout is not None else mon_layout.load_layout()
    paths = resolved.paths(home)
    document, settings_check = _load_raw_settings(paths.settings_file)
    if document is None:
        return [settings_check]
    python_str = _string_field(document, "python")
    listensmith_str = _string_field(document, "listensmith")
    python_check = check_required_file("python", python_str)
    listensmith_check = check_required_file("listensmith", listensmith_str)
    checks = [
        settings_check,
        python_check,
        listensmith_check,
        check_optional_file("scrobbler", _optional_string_field(document, "scrobbler")),
        check_relay_url(_string_field(document, "relay_url")),
    ]
    if mon_layout.apple_music_installed(home, resolved):
        if python_check.status == "fail" or listensmith_check.status == "fail":
            checks.append(
                DoctorCheck(
                    mon_apple_music.TOOL_NAME,
                    "warning",
                    "cannot check status while python or listensmith is missing",
                )
            )
        else:
            checks.append(
                check_apple_music_adapter(
                    python_str, listensmith_str, run_status=run_status
                )
            )
    if mon_layout.spotify_installed(home, resolved):
        checks.append(check_spotify_adapter(home, resolved))
    if mon_layout.podcasts_installed(home, resolved):
        checks.append(check_podcasts_adapter(home, resolved))
    return checks


def run_doctor(
    args: argparse.Namespace,
    home: Path,
    out: IO[str],
    _err: IO[str],
    *,
    layout: mk_layout.Layout | None = None,
    run_status: StatusRunner = mon_apple_music.default_run_status,
) -> int:
    """Run Monitor preflight checks; exit 0 when no check fails, 1 otherwise."""
    checks = doctor_checks(home, layout=layout, run_status=run_status)
    has_fail = any(check.status == "fail" for check in checks)
    if args.json:
        payload = {
            "ok": not has_fail,
            "checks": [check.to_dict() for check in checks],
        }
        print(json.dumps(payload), file=out)
    else:
        for check in checks:
            print(
                f"[{check.status.upper()}] {check.name}: {check.message}",
                file=out,
            )
    return 1 if has_fail else 0


def _load_existing_for_configure(
    settings_path: Path,
) -> tuple[dict[str, object] | None, str | None]:
    """Load existing `settings.json` if present; return `(doc, error_message)`."""
    if settings_path.is_symlink():
        return (
            None,
            f"settings.json at {settings_path} is a symbolic link and cannot be overwritten",
        )
    try:
        data = atomic_write.read_bytes_nofollow(
            settings_path, max_bytes=mon_status.SETTINGS_MAX_BYTES
        ).data
    except FileNotFoundError:
        return {}, None
    except OSError as error:
        return (
            None,
            f"existing settings.json cannot be read ({type(error).__name__})",
        )
    document = _decode_json_object(data)
    if document is None:
        return None, "existing settings.json is not a valid JSON object"
    return document, None


def _has_configure_option(args: argparse.Namespace) -> bool:
    """Return True when at least one `configure` mutation flag was supplied."""
    return any(
        (
            args.python is not None,
            args.listensmith is not None,
            args.scrobbler is not None,
            args.clear_scrobbler,
            args.relay_url is not None,
        )
    )


def run_configure(
    args: argparse.Namespace,
    home: Path,
    out: IO[str],
    err: IO[str],
    *,
    layout: mk_layout.Layout | None = None,
) -> int:
    """Merge supplied options into `settings.json`, validate, and write atomically (0600)."""
    if not _has_configure_option(args):
        print(
            "ERROR: configure requires at least one option "
            "(--python, --listensmith, --scrobbler, --clear-scrobbler, or --relay-url)",
            file=err,
        )
        return 2
    resolved = layout if layout is not None else mon_layout.load_layout()
    settings_path = resolved.paths(home).settings_file
    existing, load_error = _load_existing_for_configure(settings_path)
    if load_error is not None or existing is None:
        print(f"ERROR: {load_error}", file=err)
        return 2

    default_relay = mon_layout.relay_url(store_config.relay_port(home))
    python_val = (
        args.python if args.python is not None else _string_field(existing, "python")
    )
    listensmith_val = (
        args.listensmith
        if args.listensmith is not None
        else _string_field(existing, "listensmith")
    )
    if args.clear_scrobbler:
        scrobbler_val: str | None = None
    elif args.scrobbler is not None:
        scrobbler_val = args.scrobbler
    else:
        scrobbler_val = _optional_string_field(existing, "scrobbler")
    relay_raw = (
        args.relay_url
        if args.relay_url is not None
        else (_string_field(existing, "relay_url") or default_relay)
    )

    checks = preflight_checks(
        python=python_val,
        listensmith=listensmith_val,
        scrobbler=scrobbler_val,
        relay_url=relay_raw,
        settings_path=settings_path,
    )
    failures = [check for check in checks if check.status == "fail"]
    if failures:
        for check in failures:
            print(f"ERROR: {check.name}: {check.message}", file=err)
        return 2

    parsed_relay = parse_relay_url(relay_raw)
    assert parsed_relay is not None  # validated by preflight_checks above
    normalized_relay, _has_port = parsed_relay

    document: dict[str, object] = {
        "format": mon_layout.SETTINGS_FORMAT,
        "python": python_val.strip(),
        "listensmith": listensmith_val.strip(),
    }
    if scrobbler_val is not None:
        document["scrobbler"] = scrobbler_val.strip()
    document["relay_url"] = normalized_relay

    store_config.make_private_folder(settings_path.parent, keep_existing=True)
    payload = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    replaced = atomic_write.replace_bytes(
        settings_path,
        payload,
        mode=store_config.FILE_MODE,
        before_rename=lambda _staging: not settings_path.is_symlink(),
    )
    if not replaced:
        print(
            f"ERROR: settings.json at {settings_path} is a symbolic link and cannot be overwritten",
            file=err,
        )
        return 2

    for check in checks:
        if check.status == "warning":
            print(f"WARNING: {check.name}: {check.message}", file=err)
    print(f"settings updated: {settings_path}", file=out)
    return 0
