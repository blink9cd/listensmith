"""`ack` and `unack`: shared health-problem acknowledgments for Monitor CLI and app.

Persists acknowledged tool causes at `<home>/.local/share/listensmith/monitor/acks.json`
in format 1:

    {"format": 1, "acks": {"<tool>": ["<cause>", ...]}}

where `<tool>` is one of `scrobbler`, `apple-music`, `spotify`, `podcasts`, `relay`, `store`,
`linernotes` (matching Swift `MonitorCore`'s `Tool` raw values) and each value is the sorted list of deduplicated
causes extracted from the tool's `status --json` report using the same rules as Swift
`HealthProblems.of` and `MenubarKitCore`'s `Cause.steady`. Legacy string-valued entries
joined by `"; "` are still accepted on read.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the store's
`src/`, the kit's `src/`, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Final

import atomic_write
import bounded_run
import mk_layout
import mon_layout
import mon_podcasts
import mon_spotify
import mon_status
import store_config

#: The seven watched tools, matching Swift `MonitorCore`'s `Tool.allCases` order.
TOOLS: Final[tuple[str, ...]] = (
    "scrobbler",
    "apple-music",
    "spotify",
    "podcasts",
    "relay",
    "store",
    "linernotes",
)
#: The one `acks.json` schema format version.
ACKS_FORMAT: Final = 1
#: Maximum size read from `acks.json`.
ACKS_MAX_BYTES: Final = 64 * 1024
#: Home-relative path of the shared acknowledgment file.
ACKS_RELATIVE_PATH: Final = (
    Path(".local") / "share" / "listensmith" / "monitor" / "acks.json"
)
#: Per-tool status command timeout, matching Swift `StatusCommands.timeoutSeconds`.
STATUS_TIMEOUT_S: Final = 60.0
#: Exit code meaning a status check only ran out of time (not a problem).
TIMED_OUT_EXIT_CODE: Final = 75
#: Valid C-status exit codes.
_VALID_EXIT_CODES: Final = frozenset({0, 1, 2, TIMED_OUT_EXIT_CODE})
#: Separator joining multiple sorted causes into one tool signature.
SIGNATURE_SEPARATOR: Final = "; "

#: Runner signature for executing one `<tool> status --json` command.
StatusRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[bytes]]

# Cause.steady regexes ported 1-for-1 from menubar_kit/.../Cause.swift.
_LONG_UNIT: Final = (
    r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)"
)
_SHORT_UNIT: Final = r"[smhdw]"
_NUMBER: Final = r"(?<![\w.,:/#$-])\d[\d,]*(?:\.\d+)?"
_PIECE: Final = rf"{_NUMBER}\s?(?:{_LONG_UNIT}|{_SHORT_UNIT})(?!\w)"
_CHAIN: Final = rf"{_PIECE}(?:(?:,\s*|\s+and\s+|\s+){_PIECE})*"
_WORDED: Final = (
    rf"(?<!\w)(?:(?:an?|one|a few|several)\s+{_LONG_UNIT}|(?:a moment|moments))"
)
_QUALIFIER: Final = (
    r"(?:(?<!\w)(?:for|about|around|roughly|nearly|almost|over|"
    r"more than|less than|at least)\s+|[<>~]=?\s*)"
)
_LEAD: Final = r"(?<!\w)(?:in|within|after|past|last|idle)\s+"
_TRAIL: Final = r"\s+(?:ago|old)(?!\w)"

_ELAPSED_RE: Final = re.compile(
    "|".join(
        (
            rf"{_QUALIFIER}*(?:{_CHAIN}|{_WORDED}){_TRAIL}",
            rf"{_NUMBER}-{_LONG_UNIT}-old(?!\w)",
            r"(?<!\w)just now(?!\w)",
            rf"{_QUALIFIER}*{_CHAIN}(?=\s+(?:since|after)(?!\w))",
            rf"({_LEAD}){_QUALIFIER}*{_CHAIN}",
            rf"{_QUALIFIER}+{_CHAIN}",
            rf"(?:{_PIECE}\s+)*{_NUMBER}\s?{_LONG_UNIT}(?!\w)(?:\s+{_PIECE})*",
        )
    ),
    re.IGNORECASE,
)
_MOMENT: Final = (
    r"(?:an earlier check|\d{4}-\d\d-\d\d[T ]\d\d:\d\d[\w:.+-]*(?: UTC)?"
    r"|(?:yesterday |[a-z]{3} \d{1,2} )?\d{1,2}:\d\d(?: ?[ap]m)?)(?!\w)"
)
_READ_AT_RE: Final = re.compile(rf",?\s*(?<!\w)as of {_MOMENT}(?::\s)?", re.IGNORECASE)
_EMPTY_PARENS_RE: Final = re.compile(r"\(\s*\)")
_WHITESPACE_RE: Final = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT_RE: Final = re.compile(r" (?=[,;:.)])")


class AckError(ValueError):
    """Raised when `acks.json` or a status payload is unreadable or malformed."""


def acks_path(home: Path) -> Path:
    """Return the shared `acks.json` path under `home`."""
    return home / ACKS_RELATIVE_PATH


def steady_cause(text: str) -> str:
    """Strip elapsed ages and 'as of' timestamps from `text`, matching Swift `Cause.steady`."""
    line = _READ_AT_RE.sub("", text)
    line = _ELAPSED_RE.sub(lambda match: match.group(1) or "", line)
    line = _EMPTY_PARENS_RE.sub("", line)
    line = _WHITESPACE_RE.sub(" ", line)
    line = _SPACE_BEFORE_PUNCT_RE.sub("", line)
    return line.strip()


def _reason_causes(reason: dict[str, object]) -> list[str]:
    """Extract cause strings from one C-status reason dict, matching `HealthProblems.causes`."""
    causes = reason.get("causes")
    if (
        isinstance(causes, list)
        and causes
        and all(isinstance(item, str) and item for item in causes)
    ):
        return [str(item) for item in causes]
    cause = reason.get("cause")
    if isinstance(cause, str) and cause:
        return [cause]
    text = reason.get("text")
    if isinstance(text, str):
        cleaned = steady_cause(text)
        return [cleaned] if cleaned else []
    return []


def extract_causes(
    report: dict[str, object], tool: str, exit_code: int
) -> list[str] | None:
    """Extract sorted deduplicated problem causes from a status JSON object.

    Returns None when the tool is healthy (`exit_code == 0`) or only slow (`75`).
    Raises `AckError` when the report is malformed or disagrees with `tool` / `exit_code`.
    """
    if tool == "spotify" and "format" not in report:
        try:
            return mon_spotify.extract_spotify_causes(report, exit_code, steady_cause)
        except ValueError as error:
            raise AckError(str(error)) from None
    if tool == "podcasts" and "format" not in report:
        try:
            return mon_podcasts.extract_podcasts_causes(report, exit_code, steady_cause)
        except ValueError as error:
            raise AckError(str(error)) from None
    form = report.get("format")
    if type(form) is not int or form != 1:
        raise AckError(f"{tool}: unsupported status format")
    if report.get("tool") != tool:
        raise AckError(f"{tool}: status answer was for {report.get('tool')!r}")
    reported_code = report.get("exit_code")
    if type(reported_code) is not int or reported_code != exit_code:
        raise AckError(
            f"{tool}: status exit_code {reported_code!r} disagrees with exit {exit_code}"
        )
    if exit_code not in _VALID_EXIT_CODES:
        raise AckError(f"{tool}: unexpected status exit code {exit_code}")
    if exit_code in (0, TIMED_OUT_EXIT_CODE):
        return None

    collected: list[str] = []
    reasons = report.get("reasons")
    if isinstance(reasons, list):
        for entry in reasons:
            if not isinstance(entry, dict) or entry.get("timed_out") is True:
                continue
            collected.extend(_reason_causes(entry))
    if not collected:
        summary = report.get("summary")
        if isinstance(summary, str) and summary:
            collected.append(steady_cause(summary))
    unique_sorted = sorted({item for item in collected if item})
    if not unique_sorted:
        raise AckError(f"{tool}: status report named no problem or summary")
    return unique_sorted


def _parse_stored_causes(key: str, value: object) -> list[str]:
    """Decode one tool's stored causes from a list of strings or legacy `"; "` string."""
    if isinstance(value, list):
        if not value or not all(isinstance(item, str) and item for item in value):
            raise AckError(
                f"acks.json causes for {key!r} must be a non-empty list of strings"
            )
        return sorted(set(value))
    if isinstance(value, str):
        parsed = sorted({part for part in value.split(SIGNATURE_SEPARATOR) if part})
        if not parsed:
            raise AckError(
                f"acks.json signature for {key!r} must be a non-empty string"
            )
        return parsed
    raise AckError(f"acks.json causes for {key!r} must be a non-empty list of strings")


def load_acks(path: Path) -> dict[str, list[str]]:
    """Load `acks.json` without following symlinks; empty dict when absent."""
    if path.is_symlink():
        raise AckError(f"acks.json at {path} is a symbolic link")
    try:
        data = atomic_write.read_bytes_nofollow(path, max_bytes=ACKS_MAX_BYTES).data
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise AckError(
            f"cannot read acks.json at {path} ({type(error).__name__})"
        ) from None
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise AckError("acks.json is not valid JSON") from None
    if not isinstance(document, dict):
        raise AckError("acks.json must hold a JSON object")
    form = document.get("format")
    if type(form) is not int or form != ACKS_FORMAT:
        raise AckError(f"acks.json format is not {ACKS_FORMAT}")
    acks = document.get("acks")
    if not isinstance(acks, dict):
        raise AckError("acks.json acks field must be an object")
    result: dict[str, list[str]] = {}
    for key, value in acks.items():
        if key not in TOOLS:
            raise AckError(f"acks.json contains unknown tool {key!r}")
        result[key] = _parse_stored_causes(key, value)
    return result


def save_acks(path: Path, acks: dict[str, list[str]]) -> None:
    """Atomically write `acks.json` with mode 0600, refusing any symlink at `path`."""
    if path.is_symlink():
        raise AckError(f"acks.json at {path} is a symbolic link")
    normalized: dict[str, list[str]] = {}
    for key in sorted(acks):
        if key not in TOOLS:
            raise AckError(f"acks.json contains unknown tool {key!r}")
        normalized[key] = _parse_stored_causes(key, acks[key])
    store_config.make_private_folder(path.parent, keep_existing=True)
    document = {"format": ACKS_FORMAT, "acks": normalized}
    payload = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    replaced = atomic_write.replace_bytes(
        path,
        payload,
        mode=store_config.FILE_MODE,
        before_rename=lambda _staging: not path.is_symlink(),
    )
    if not replaced:
        raise AckError(f"acks.json at {path} is a symbolic link")


def status_command(
    settings: mon_layout.Settings,
    tool: str,
    *,
    apple_music_installed: bool = True,
    spotify_installed: bool = True,
    podcasts_installed: bool = True,
) -> list[str] | None:
    """Build `<tool> status --json` argv matching `MonitorSettings.statusCommand`."""
    if tool == "scrobbler":
        if settings.scrobbler is None:
            return None
        return [str(settings.python), str(settings.scrobbler), "status", "--json"]
    optional = {
        "apple-music": apple_music_installed,
        "spotify": spotify_installed,
        "podcasts": podcasts_installed,
    }
    if not optional.get(tool, True):
        return None
    return [str(settings.python), str(settings.listensmith), tool, "status", "--json"]


def _default_run_status(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[bytes]:  # pragma: no cover - real subprocess seam
    """Run one status command with a hard tree-killing timeout."""
    return bounded_run.run_bounded_bytes(argv, timeout=timeout)


def _load_settings(home: Path, layout: mk_layout.Layout | None) -> mon_layout.Settings:
    """Read and parse `settings.json` for querying tool statuses."""
    resolved = layout if layout is not None else mon_layout.load_layout()
    settings_path = resolved.paths(home).settings_file
    try:
        data = atomic_write.read_bytes_nofollow(
            settings_path, max_bytes=mon_status.SETTINGS_MAX_BYTES
        ).data
    except OSError as error:
        raise AckError(
            f"cannot read settings.json at {settings_path} ({type(error).__name__})"
        ) from None
    try:
        return mon_layout.parse_settings(data)
    except mon_layout.SettingsError as error:
        raise AckError(f"settings.json is invalid: {error}") from None


def _query_tool_causes(
    settings: mon_layout.Settings, tool: str, run_status: StatusRunner
) -> list[str] | None:
    """Run `<tool> status --json` and return its problem causes, or None if healthy."""
    argv = status_command(settings, tool)
    assert argv is not None  # caller filters unconfigured scrobbler
    try:
        done = run_status(argv, STATUS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AckError(
            f"{tool}: status command failed ({type(error).__name__})"
        ) from None
    try:
        parsed = json.loads(done.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise AckError(
            f"{tool}: status output was not valid JSON (exit {done.returncode})"
        ) from None
    if not isinstance(parsed, dict):
        raise AckError(f"{tool}: status output was not a JSON object")
    return extract_causes(parsed, tool, done.returncode)


def _print_ack_list(acks: dict[str, list[str]], *, as_json: bool, out: IO[str]) -> None:
    """Write the current acknowledgments to `out` in JSON or text form."""
    if as_json:
        body = {"format": ACKS_FORMAT, "acks": {k: acks[k] for k in sorted(acks)}}
        print(json.dumps(body), file=out)
        return
    if not acks:
        print("no acknowledged problems", file=out)
        return
    for tool in TOOLS:
        if tool in acks:
            print(f"{tool}: {SIGNATURE_SEPARATOR.join(acks[tool])}", file=out)


def _save_acks_or_report(path: Path, acks: dict[str, list[str]], err: IO[str]) -> bool:
    """Save `acks` to `path`; print ERROR and return False on `AckError`."""
    try:
        save_acks(path, acks)
    except AckError as error:
        print(f"ERROR: {error}", file=err)
        return False
    return True


def run_ack(
    args: argparse.Namespace,
    home: Path,
    out: IO[str],
    err: IO[str],
    *,
    run_status: StatusRunner = _default_run_status,
    layout: mk_layout.Layout | None = None,
) -> int:
    """List or record health-problem acknowledgments in `acks.json`."""
    path = acks_path(home)
    try:
        acks = load_acks(path)
    except AckError as error:
        print(f"ERROR: {error}", file=err)
        return 2

    if args.list:
        _print_ack_list(acks, as_json=args.json, out=out)
        return 0

    resolved = layout if layout is not None else mon_layout.load_layout()
    try:
        settings = _load_settings(home, resolved)
    except AckError as error:
        print(f"ERROR: {error}", file=err)
        return 2

    has_apple_music = mon_layout.apple_music_installed(home, resolved)
    has_spotify = mon_layout.spotify_installed(home, resolved)
    has_podcasts = mon_layout.podcasts_installed(home, resolved)
    optional = {
        "apple-music": has_apple_music,
        "spotify": has_spotify,
        "podcasts": has_podcasts,
    }
    active = [
        t
        for t in TOOLS
        if status_command(
            settings,
            t,
            apple_music_installed=has_apple_music,
            spotify_installed=has_spotify,
            podcasts_installed=has_podcasts,
        )
        is not None
    ]
    if args.tool is not None:
        if args.tool not in active:
            reason = (
                f"{args.tool} adapter is not installed"
                if args.tool in optional
                else "scrobbler is not configured in settings.json"
            )
            print(f"ERROR: {reason}", file=err)
            return 2
        targets = [args.tool]
    else:
        targets = active

    acknowledged: dict[str, list[str]] = {}
    skipped: list[str] = []
    had_error = False
    for tool in targets:
        try:
            causes = _query_tool_causes(settings, tool, run_status)
        except AckError as error:
            print(f"ERROR: {error}", file=err)
            had_error = True
            continue
        if causes is None:
            skipped.append(tool)
        else:
            acknowledged[tool] = causes

    if acknowledged:
        acks.update(acknowledged)
        if not _save_acks_or_report(path, acks, err):
            return 2

    if args.json:
        out_doc = {
            "format": ACKS_FORMAT,
            "acknowledged": acknowledged,
            "skipped": skipped,
        }
        print(json.dumps(out_doc), file=out)
    else:
        for tool, causes in acknowledged.items():
            print(f"acknowledged {tool}: {SIGNATURE_SEPARATOR.join(causes)}", file=out)
        for tool in skipped:
            print(f"{tool}: healthy (nothing to acknowledge)", file=out)
    return 1 if had_error else 0


def run_unack(
    args: argparse.Namespace,
    home: Path,
    out: IO[str],
    err: IO[str],
) -> int:
    """Remove one or all acknowledgments from `acks.json`."""
    path = acks_path(home)
    try:
        acks = load_acks(path)
    except AckError as error:
        print(f"ERROR: {error}", file=err)
        return 2

    if args.all:
        if not acks:
            print("no acknowledged problems to clear", file=out)
            return 0
        count = len(acks)
        if not _save_acks_or_report(path, {}, err):
            return 2
        print(f"cleared {count} acknowledgment(s)", file=out)
        return 0

    tool: str = args.tool
    if tool not in acks:
        print(f"{tool}: not acknowledged", file=out)
        return 0
    del acks[tool]
    if not _save_acks_or_report(path, acks, err):
        return 2
    print(f"cleared acknowledgment for {tool}", file=out)
    return 0
