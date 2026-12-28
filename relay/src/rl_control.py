"""Player control parsing, HTTP handling, and Music.app execution (`POST /1/player-control`).

Validates bounded JSON requests (`playpause`, `next`, `previous`, or `seek` with a
finite non-negative `position_seconds`) and runs AppleScript with an
`if application id "com.apple.Music" is running` guard and a hard timeout so controls
never launch Music unexpectedly. On macOS, executes via a dedicated-thread cached
in-process `NSAppleScript` runner (falling back to `/usr/bin/osascript` via `bounded_run`).

Entry point assumptions: imported only, with `src/` on `sys.path` via `rl_libs`.
"""

from __future__ import annotations

import json
import math
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import rl_libs  # noqa: F401 - puts bounded_run on sys.path
import rl_feed
import rl_net
import rl_osascript
from rl_osascript import CONTROL_TIMEOUT_S

if TYPE_CHECKING:  # pragma: no cover - typing only
    from rl_relay import Relay
    from rl_server import RelayHandler
    from rl_types import NowRecord, PlayerKey

#: Largest player-control POST body accepted.
MAX_REQUEST_BYTES: Final = 256
#: Maximum seek position accepted (24 hours, in seconds).
MAX_SEEK_SECONDS: Final = 86_400.0
#: Allowed playback actions.
VALID_ACTIONS: Final = frozenset({"playpause", "next", "previous", "seek"})
#: Allowed JSON keys.
_ALLOWED_KEYS: Final = frozenset({"action", "position_seconds"})
#: Sentinel printed by AppleScript when Music.app is not running.
_NOT_RUNNING: Final = "not_running"


@dataclass(frozen=True)
class ControlCommand:
    """One validated player-control command."""

    action: str
    position_seconds: float | None = None


_CONTROL_LOCK: Final = threading.Lock()
_READBACK_STATES: Final = frozenset({"playing", "paused"})


@dataclass(frozen=True)
class ControlResult:
    """Outcome of running one player-control command."""

    ok: bool
    status: HTTPStatus
    message: str
    state: str | None = None
    position_s: float | None = None


def _valid_position(value: object) -> float | None:
    """Finite non-negative seek position in seconds within `MAX_SEEK_SECONDS`, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    pos = float(value)
    if not math.isfinite(pos) or pos < 0.0 or pos > MAX_SEEK_SECONDS:
        return None
    return pos


def parse_request(body: bytes) -> ControlCommand | None:
    """Parse a JSON player-control body into a `ControlCommand`, or None when invalid."""
    try:
        raw = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict) or not set(raw).issubset(_ALLOWED_KEYS):
        return None
    action = raw.get("action")
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        return None
    pos_raw = raw.get("position_seconds")
    if action == "seek":
        pos = _valid_position(pos_raw)
        if pos is None:
            return None
        return ControlCommand(action=action, position_seconds=pos)
    if pos_raw is not None:
        return None
    return ControlCommand(action=action)


def script_for(command: ControlCommand) -> str:
    """AppleScript for `command`, guarded so Music.app is never launched when closed."""
    if command.action == "playpause":
        verb = "playpause"
    elif command.action == "next":
        verb = "next track"
    elif command.action == "previous":
        verb = "previous track"
    else:
        pos = 0.0 if command.position_seconds is None else command.position_seconds
        verb = f"set player position to {pos:.3f}"
    reply = (
        '    return "ok" & tab & (player state as text) & tab & (player position as text)\n'
        if command.action in ("playpause", "seek")
        else '    return "ok"\n'
    )
    return (
        f"with timeout of {int(CONTROL_TIMEOUT_S)} seconds\n"
        '  if application id "com.apple.Music" is running then\n'
        '    tell application id "com.apple.Music"\n'
        f"      {verb}\n"
        f"{reply}"
        "    end tell\n"
        "  else\n"
        f'    return "{_NOT_RUNNING}"\n'
        "  end if\n"
        "end timeout"
    )


def _parse_readback(stdout: str) -> tuple[str | None, float | None]:
    r"""Parse optional `ok\t<state>\t<pos>` AppleScript readback."""
    parts = stdout.strip().split("\t")
    if len(parts) < 3 or parts[0] != "ok":
        return None, None
    state = parts[1].strip().lower()
    if state not in _READBACK_STATES:
        return None, None
    try:
        pos = float(parts[2].strip())
    except ValueError:
        return state, None
    return (state, pos) if math.isfinite(pos) and pos >= 0.0 else (state, None)


def execute_command(
    command: ControlCommand,
    *,
    run: Callable[[str], tuple[int, str]] | None = None,
) -> ControlResult:
    """Run `command` against Music.app through `run` (defaulting to `/usr/bin/osascript`)."""
    runner = rl_osascript.run_osascript if run is None else run
    script = script_for(command)
    try:
        code, stdout = runner(script)
    except subprocess.TimeoutExpired:
        return ControlResult(
            False,
            HTTPStatus.GATEWAY_TIMEOUT,
            "Music did not answer the playback command in time",
        )
    except OSError:
        return ControlResult(
            False,
            HTTPStatus.SERVICE_UNAVAILABLE,
            "player control is unavailable on this host",
        )
    if code != 0:
        return ControlResult(
            False,
            HTTPStatus.BAD_GATEWAY,
            "Music could not complete the playback command",
        )
    if stdout.strip() == _NOT_RUNNING:
        return ControlResult(False, HTTPStatus.CONFLICT, "Music is not running")
    state, pos = _parse_readback(stdout)
    return ControlResult(
        ok=True, status=HTTPStatus.OK, message="ok", state=state, position_s=pos
    )


def _control_body(handler: RelayHandler) -> bytes | None:
    """Body for `/1/player-control` after home-network + same-origin or token checks."""
    server = handler.relay_server()
    peer = handler.peer()
    if not rl_net.peer_is_private(peer):
        handler.refuse_write(HTTPStatus.FORBIDDEN, rl_net.OFF_NETWORK)
        return None
    hosts = handler.headers.get_all("Host") or []
    loopback = rl_net.peer_is_loopback(peer)
    if len(hosts) != 1 or not rl_net.host_is_allowed(
        str(hosts[0]),
        port=server.port,
        local_name=server.local_name,
        loopback_peer=loopback,
    ):
        handler.refuse_write(
            HTTPStatus.FORBIDDEN, rl_net.UNKNOWN_HOST, cap=MAX_REQUEST_BYTES
        )
        return None
    host = str(hosts[0])
    if not (
        (loopback and handler.token_is_valid())
        or rl_net.control_is_same_origin(handler.headers, host)
    ):
        handler.refuse_write(
            HTTPStatus.FORBIDDEN, rl_net.CROSS_SITE_READ, cap=MAX_REQUEST_BYTES
        )
        return None
    return handler.read_capped_body(MAX_REQUEST_BYTES)


def _clamp_position(pos: float, duration_s: float | None) -> float:
    """Clamp `pos` into `[0.0, duration_s]` when track duration is known."""
    clamped = max(0.0, pos)
    return min(clamped, duration_s) if duration_s is not None else clamped


def optimistic_record(
    record: NowRecord,
    action: str,
    position_seconds: float | None,
    current_position: float,
    now: float,
    *,
    reported_state: str | None = None,
    reported_position: float | None = None,
) -> NowRecord | None:
    """Updated `NowRecord` after `seek`/`playpause`, preferring authoritative readback."""
    if record.state == "stopped" or action not in ("seek", "playpause"):
        return None
    if reported_state in _READBACK_STATES:
        raw_pos = current_position if reported_position is None else reported_position
        return replace(
            record,
            state=reported_state,
            position_s=_clamp_position(raw_pos, record.duration_s),
            measured_at=now,
        )
    if action == "seek" and position_seconds is not None:
        return replace(
            record,
            position_s=_clamp_position(position_seconds, record.duration_s),
            measured_at=now,
        )
    if action == "playpause":
        new_state = "paused" if record.state in ("playing", "buffering") else "playing"
        return replace(
            record,
            state=new_state,
            position_s=_clamp_position(current_position, record.duration_s),
            measured_at=now,
        )
    return None


def is_stale_after_control(
    guard: tuple[PlayerKey, str | None, float, float] | None,
    record: NowRecord,
    now: float,
) -> bool:
    """True when `record` is a pre-control poll for the same active play within the guard window."""
    if guard is None or record.state == "stopped" or now > guard[3]:
        return False
    return (
        record.player == guard[0]
        and record.play_id == guard[1]
        and record.measured_at < guard[2]
    )


def apply_to_relay(
    relay: Relay,
    action: str,
    position_seconds: float | None = None,
    *,
    reported_state: str | None = None,
    reported_position: float | None = None,
    started_at: float | None = None,
) -> None:
    """Apply a confirmed `seek`/`playpause` to `relay` under its lock and push `now`."""
    with relay._lock:
        now = relay._clock()
        relay._feed.advance(now)
        rec = relay._feed.followed()
        if relay._feed.shown(now) == "idle" or rec is None:
            return
        elapsed = max(0.0, now - relay._feed.arrival_of(rec.player))
        pos = rl_feed.position_at(rec, rec.measured_at + elapsed)
        upd = optimistic_record(
            rec,
            action,
            position_seconds,
            pos,
            now,
            reported_state=reported_state,
            reported_position=reported_position,
        )
        if upd is None:
            return
        relay._feed.accept(upd, now)
        cutoff = now if started_at is None else started_at
        relay._control_guard = (upd.player, upd.play_id, cutoff, now + 3.0)
        view = relay._settle(now)
        relay._sent = relay._signature(view)
        relay._publish(relay._frame(view))


def serve_control(handler: RelayHandler) -> None:
    """Handle `POST /1/player-control` for `handler`."""
    body = _control_body(handler)
    if body is None:
        return
    command = parse_request(body)
    if command is None:
        handler.answer_error(HTTPStatus.BAD_REQUEST, "invalid player control request")
        return
    server = handler.relay_server()
    with _CONTROL_LOCK:
        started_at = server.relay.clock_now()
        result = server.control_runner(command)
        if result.ok and command.action in ("playpause", "seek"):
            apply_to_relay(
                server.relay,
                command.action,
                command.position_seconds,
                reported_state=result.state,
                reported_position=result.position_s,
                started_at=started_at,
            )
    if result.ok:
        payload: dict[str, object] = {"status": "ok", "action": command.action}
        if result.state is not None:
            payload["state"] = result.state
        if result.position_s is not None:
            payload["position_s"] = result.position_s
        handler.send_json(HTTPStatus.OK, payload)
        return
    handler.answer_error(result.status, result.message)
