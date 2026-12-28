# podcasts_adapter

`podcasts_adapter.py` builds, signs, installs, uninstalls, and inspects the macOS
`Listensmith Podcasts.app` adapter, which watches Apple Podcasts' local Core Data SQLite
WAL database read-only and forwards completed or partial `single` listens to Listensmith
`store` and live playback updates to `relay`.

Run it through the family dispatcher (`python listensmith.py podcasts <command>`) or
directly (`python podcasts_adapter.py <command>`).

## Files and paths

| Item | Path |
| --- | --- |
| App bundle | `~/Applications/Listensmith Podcasts.app` |
| LaunchAgent plist | `~/Library/LaunchAgents/local.listensmith.podcasts.plist` |
| Config file | `~/.config/listensmith/podcasts.json` (optional `store_port`, `relay_port`, `db_path`, `transcript_mode` in `"lines"` (default) / `"words"` / `"off"`, `device` up to 64 trimmed chars, and `device_type` in `desktop`/`laptop`/`phone`/`tablet`/`other`; device fields are opt-in and attached to live Mac plays only) |
| Shared write token | `~/.config/listensmith/token` |
| Runtime state | `$HOME/Library/Application Support/listensmith/podcasts` (`queue`, `refused`, `state`, `logs`) |
| Status snapshot | `status.json` inside the runtime `state` directory |
| Watermark baseline | `watermark.json` inside the runtime `state` directory |
| Signing identity | `~/.config/swift_gate/signing.toml` |

Bundle identifier and launchd label: `local.listensmith.podcasts`.

## Commands

| Command | What it does | Exit codes |
| --- | --- | --- |
| `build --out DIR [--sign]` | Builds `PodcastsApp` via `swift build -c release`, renders `AppIcon.icns`, and assembles `Listensmith Podcasts.app` in `DIR`; with `--sign`, signs and verifies it | `0` built, `1` failed, `2` refused |
| `install [--store-port PORT] [--relay-port PORT]` | Validates ports, builds and signs the bundle, swaps it into `~/Applications`, writes `~/.config/listensmith/podcasts.json` atomically (`0600`), and loads `local.listensmith.podcasts` via `launchd` | `0` installed, `1` failed, `2` refused |
| `uninstall` | Unloads `local.listensmith.podcasts` and removes `~/Applications/Listensmith Podcasts.app`, preserving `queue/`, `refused/`, `state/`, `logs/`, `podcasts.json`, and `token` | `0` uninstalled, `1` failed |
| `status [--json]` | Reads `status.json` from the runtime `state` directory and reports `running`, `access_state`, `db_found`, `queue_depth`, `refused_count`, `skipped_rows`, `last_store_ok_at`, `last_relay_ok_at`, and `last_error` | `0` healthy, `1` degraded or unreadable, `2` status file missing |

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--out DIR` | `build` | yes | none | Folder to assemble `Listensmith Podcasts.app` in |
| `--sign` | `build` | no | off | Sign the bundle with the identity in `~/.config/swift_gate/signing.toml` and verify it strictly |
| `--store-port PORT` | `install` | no | `47831` | Loopback TCP port of the Listensmith `store` (`1` to `65535`) |
| `--relay-port PORT` | `install` | no | `47832` | Loopback TCP port of the Listensmith `relay` (`1` to `65535`) |
| `--json` | `status` | no | off | Print the status report as one JSON object |

## Prerequisites

- Python 3.12+ (matching `pyproject.toml`).
- macOS 14 or later and the Swift toolchain for `build` and `install`.
- Inkscape, `sips`, and `iconutil` to compile `icon/app-icon.svg` and
  `icon/app-icon-small.svg` into `AppIcon.icns` (skipped when a prebuilt `AppIcon.icns`
  sits beside the SVG).
- `codesign` and a signing identity in `~/.config/swift_gate/signing.toml` (outside every
  git checkout) for `build --sign` and `install`.
- Run `install` from the repository's main checkout, never a linked git worktree.
- Grant Full Disk Access to `~/Applications/Listensmith Podcasts.app` in System Settings so
  it can read Apple Podcasts' `MTLibrary.sqlite` database; when denied, the daemon backs
  off to a 15-second poll and recovers automatically once access is granted.

## Samples

`samples/podcasts.json` shows the default port configuration written by `install`, and
`samples/status.json` shows a healthy runtime health snapshot read by `status`.

## Tests

`test_podcasts_adapter.py` runs entry-point checks and discovers `tests/test_pc_cli.py` and
`tests/test_pc_contract_golden.py` (which validates the Swift-generated fixtures in
`tests/golden/` against `contract.py`). All external seams (`signed_app`, `app_icon`,
`launchd_agent`, and `swift_build`) are replaced with in-memory fakes inside temporary
directories so nothing touches the host.
