# windows_adapter

`windows_adapter.py` builds, runs, inspects, and configures the Windows SMTC
(System Media Transport Controls) adapter (`WindowsAdapter.Host.exe`), which watches
local Windows media sessions and forwards listens to Listensmith `store` and live
playback to `relay`.

Run it through the family dispatcher (`python listensmith.py windows <command>`) or
directly (`python windows_adapter.py <command>`).

## Prerequisites

- Python 3.12+.
- Windows 10 2004+ (build 19041) or Windows 11 for SMTC capture and `serve`.
- `.NET 10` SDK (`dotnet`) for `build`.

## Files and paths

| Item | Default path |
| --- | --- |
| Solution | `app/WindowsAdapter.slnx` |
| Built host executable | `WindowsAdapter.Host.exe` under `app/Host/bin/<Configuration>/net10.0-windows10.0.19041.0/` (`Release`, then `Debug`) |
| Installed host executable | `%LOCALAPPDATA%\listensmith\windows_adapter\WindowsAdapter.Host.exe` (windowless `WinExe` copy registered by `install`) |
| Task Scheduler job | `\LocalAgents\local.listensmith.windows-adapter` |
| Config file | `~/.config/listensmith/windows.json` |
| Shared write token | `~/.config/listensmith/token` |
| Runtime state | `~/.local/share/listensmith/windows` (`queue`, `refused`, `state`) |
| Status snapshot | `<data_dir>/state/status.json` |

## Commands

| Command | What it does | Exit codes |
| --- | --- | --- |
| `build [--configuration Release\|Debug]` | Runs `dotnet build app/WindowsAdapter.slnx -c <cfg> -warnaserror` | `0` built, `1` failed |
| `serve [--config PATH]` | Locates `WindowsAdapter.Host.exe` (Release, then Debug) and runs it in the foreground | `0` clean exit, `1` error, `2` executable missing |
| `status [--json] [--config PATH]` | Reads `<data_dir>/state/status.json`, verifies `pid` liveness, queries `task_state` from Task Scheduler, and reports health (including JSON errors on unreadable config/status) plus sanitized `allow`/`ignore` hints for unknown players | `0` healthy, `1` degraded or unreadable, `2` status file missing |
| `allow --player APP_ID [--name LABEL] [--config PATH]` | Atomically adds `APP_ID` (with optional friendly `LABEL`) to `allowed_players` and removes it from `ignored_players` | `0` updated, `1` config unreadable, `2` refused |
| `ignore --player APP_ID [--config PATH]` | Atomically adds `APP_ID` to `ignored_players` and removes it from `allowed_players` | `0` updated, `1` config unreadable, `2` refused |
| `install [--config PATH]` | Publishes `WindowsAdapter.Host.csproj` as `WinExe` into `%LOCALAPPDATA%\listensmith\windows_adapter.staging`, atomically swaps it into `%LOCALAPPDATA%\listensmith\windows_adapter\`, registers `local.listensmith.windows-adapter`, starts it, and polls `status.json` for a fresh `started_at` and live PID (rolling back and restarting any previously running task on failure) | `0` installed and running, `1` installed but not confirmed running, `2` refused, publish, swap, or scheduler error |
| `uninstall` | Stops and removes `local.listensmith.windows-adapter` while keeping `%LOCALAPPDATA%\listensmith\windows_adapter\`, `windows.json`, and `<data_dir>` intact | `0` removed, `2` scheduler error |

## Options

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--configuration {Release,Debug}` | `build` | no | `Release` | MSBuild configuration to compile |
| `--config PATH` | `serve`, `status`, `allow`, `ignore`, `install` | no | `~/.config/listensmith/windows.json` | Path to the adapter JSON config file |
| `--json` | `status` | no | off | Print the status report as one JSON object |
| `--player APP_ID` | `allow`, `ignore` | yes | none | SMTC source AppId or executable name to allow or ignore |
| `--name LABEL` | `allow` | no | none | Optional friendly display name for the player |

## Config schema

`windows.json` is an optional UTF-8 JSON object:

| Key | Default | Meaning |
| --- | --- | --- |
| `store_url` | `http://127.0.0.1:47831` | Base URL of the Listensmith `store` |
| `relay_url` | `http://127.0.0.1:47832` | Base URL of the Listensmith `relay` |
| `token_path` | `~/.config/listensmith/token` | Path to the shared bearer token file |
| `data_dir` | `~/.local/share/listensmith/windows` | Runtime directory holding `queue`, `refused`, and `state` |
| `device` | `null` | Optional device label (up to 64 trimmed characters) |
| `device_type` | `null` | Optional category: `desktop`, `laptop`, `phone`, `tablet`, or `other` |
| `include_default_players` | `true` | Enable built-in allowed music players and ignored browsers/chat apps |
| `allow_non_loopback` | `false` | Permit non-loopback `store_url` or `relay_url` targets |
| `allowed_players` | `[]` | Array of `APP_ID` strings or `{"app_id": "...", "name": "..."}` objects |
| `ignored_players` | `[]` | Array of ignored `APP_ID` strings |

## Three-bucket player model

Every SMTC session is classified into one of three buckets:

- **Allowed**: built-in music players (when `include_default_players` is `true`) plus
  entries in `allowed_players`. Eligible for scrobbling and now-playing updates.
- **Ignored**: built-in browsers and chat apps (when `include_default_players` is `true`)
  plus entries in `ignored_players`. Silently skipped.
- **Unknown**: any other audio player observed by SMTC. Recorded in `unknown_players` in
  `status.json` without failing health checks, so `status` prints ready-to-run `allow`
  and `ignore` commands for one-step triage.

## Hand-verification with samples

`samples/windows.json` and `samples/status.json` provide zero-PII examples for manual
verification:

```powershell
python windows_adapter.py allow --player ExamplePlayer.exe --name "Example Player" --config samples\windows.json
python windows_adapter.py status --json
```

(Copy `samples/windows.json` to a temporary file before running `allow` or `ignore` so
the committed sample stays untouched.)
