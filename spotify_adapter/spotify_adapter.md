# spotify_adapter

`spotify_adapter.py` builds, signs, installs, uninstalls, and inspects the macOS
`Listensmith Spotify.app` adapter, which watches the local Spotify desktop app and
forwards listens to Listensmith `store` and live playback to `relay`.

Run it through the family dispatcher (`python listensmith.py spotify <command>`) or
directly (`python spotify_adapter.py <command>`).

## Files and paths

| Item | Path |
| --- | --- |
| App bundle | `~/Applications/Listensmith Spotify.app` |
| LaunchAgent plist | `~/Library/LaunchAgents/local.listensmith.spotify.plist` |
| Config file | `~/.config/listensmith/spotify.json` (optional `store_port`, `relay_port`, `device` up to 64 trimmed chars, and `device_type` in `desktop`/`laptop`/`phone`/`tablet`/`other`; device fields are opt-in and omitted when unset) |
| Shared write token | `~/.config/listensmith/token` |
| Runtime state | `$HOME/Library/Application Support/listensmith/spotify` (`queue`, `refused`, `state`, `logs`) |
| Status snapshot | `status.json` inside the runtime `state` directory |
| Signing identity | `~/.config/swift_gate/signing.toml` |

Bundle identifier and launchd label: `local.listensmith.spotify`.

## Commands

| Command | What it does | Exit codes |
| --- | --- | --- |
| `build --out DIR [--sign]` | Builds `SpotifyApp` via `swift build -c release`, renders `icon/app-icon.svg` into `AppIcon.icns`, and assembles `Listensmith Spotify.app` in `DIR`; with `--sign`, signs and verifies it | `0` built, `1` failed, `2` refused |
| `install [--store-port PORT] [--relay-port PORT]` | Validates ports, builds and signs the bundle, swaps it into `~/Applications`, writes `~/.config/listensmith/spotify.json` atomically (`0600`), and loads `local.listensmith.spotify` via `launchd` (never launches Spotify) | `0` installed, `1` failed, `2` refused |
| `uninstall` | Unloads `local.listensmith.spotify` and removes `~/Applications/Listensmith Spotify.app`, preserving `queue/`, `refused/`, `state/`, `logs/`, `spotify.json`, and `token` | `0` uninstalled, `1` failed |
| `status [--json]` | Reads `status.json` from the runtime `state` directory and reports `running`, `automation_state`, `spotify_running`, `queue_depth`, `refused_count`, `dropped_notices`, `last_store_ok_at`, `last_relay_ok_at`, and `last_error` | `0` healthy, `1` degraded or unreadable, `2` status file missing |

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--out DIR` | `build` | yes | none | Folder to assemble `Listensmith Spotify.app` in |
| `--sign` | `build` | no | off | Sign the bundle with the identity in `~/.config/swift_gate/signing.toml` and verify it strictly |
| `--store-port PORT` | `install` | no | `47831` | Loopback TCP port of the Listensmith `store` (`1`–`65535`) |
| `--relay-port PORT` | `install` | no | `47832` | Loopback TCP port of the Listensmith `relay` (`1`–`65535`) |
| `--json` | `status` | no | off | Print the status report as one JSON object |

## Prerequisites

- Python 3.12+ (matching `pyproject.toml`).
- macOS 14 or later, the Swift toolchain, and Inkscape (plus macOS `sips`/`iconutil`) for
  `build` and `install`.
- `codesign` and a signing identity in `~/.config/swift_gate/signing.toml` (outside every
  git checkout) for `build --sign` and `install`.
- Run `install` from the repository's main checkout, never a linked git worktree.

## Samples

`samples/spotify.json` shows the default port configuration written by `install`, and
`samples/status.json` shows a healthy runtime health snapshot read by `status`.

## Tests

`test_spotify_adapter.py` runs entry-point checks and discovers `tests/test_sp_cli.py` and
`tests/test_sp_contract_golden.py` (which validates the Swift-generated fixtures in
`tests/golden/` against `contract.py`). All external seams (`signed_app`, `launchd_agent`,
and `swift_build`) are replaced with in-memory fakes inside temporary directories so nothing
touches the host.
