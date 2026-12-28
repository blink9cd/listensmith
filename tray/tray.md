# listensmith Windows Tray

The Windows system tray companion and interactive `PageAppWindow` control panel for listensmith,
built on top of `tray_kit`.

## Purpose

`tray/` provides a self-sufficient Windows desktop front end for listensmith:

- A system tray icon (`ListenSmith.exe`) that shows live health for `store`, `relay`,
  `windows_adapter`, and `linernotes`, plus any newly seen Windows media players waiting for
  triage.
- A 5-minute scheduled check (`local.listensmith.tray-check`) that refreshes `tray.json` and sends
  one deduplicated Windows toast per newly seen unknown player.
- An interactive `PageAppWindow` control panel (opened by left-clicking the tray icon) with six
  tabs: **Now Playing**, **Players**, **Services**, **Store & Recap**, **Edit Plays**, and
  **Liner Notes**.

All authenticated HTTP calls to `store` and `relay` stay inside the Python backend
(`tray.py --mode action`). The `WebView2` front end never reads tokens or calls `relay` directly.

## Installation

Run once on a fresh Windows PC to publish `ListenSmith.exe`, register the login and 5-minute check
scheduled tasks, create the Start-menu entry, and start the tray icon:

```powershell
python listensmith.py tray --mode install
```

After installation, day-to-day setup and maintenance (installing, starting, stopping, and
uninstalling `store`, `relay`, `windows_adapter`, and `linernotes`, triaging players, editing
device metadata, exporting, importing, or validating store records, editing recent plays, managing
liner notes, and opening Recaps or the Live page) run from the tray and `PageAppWindow`.

## CLI Options and Modes

All arguments are named options (`--mode` is required):

| Option | Purpose |
| --- | --- |
| `--mode` | Required action: `install`, `uninstall`, `status`, `enable`, `disable`, `check`, or `action`. |
| `--json` | For `--mode status`: emit one-line ASCII `status_report` JSON. |
| `--no-notify` | For `--mode check`: update `tray.json` without sending desktop toasts. |
| `--request` | For `--mode action`: path to the `PageApp` JSON bridge request file. |
| `--action` | For `--mode action`: explicit `PageApp` action name override. |

| Mode | Purpose |
| --- | --- |
| `--mode install` | Publish `ListenSmith.exe`, write `page-app.json`, register `local.listensmith.tray` and `local.listensmith.tray-check`, and run an immediate check. |
| `--mode uninstall` | Remove `local.listensmith.tray-check` and uninstall `local.listensmith.tray`, preserving data and config files. |
| `--mode status [--json]` | Report tray installation, login state, and `local.listensmith.tray-check` task state. |
| `--mode enable` | Enable both `local.listensmith.tray` and `local.listensmith.tray-check` at sign-in and start the tray. |
| `--mode disable` | Disable both `local.listensmith.tray` and `local.listensmith.tray-check` at sign-in. |
| `--mode check [--no-notify]` | Poll `store`, `relay`, `windows_adapter`, and `linernotes`, atomically rewrite `tray.json`, and emit deduplicated Windows toasts for new unknown players (unless `--no-notify` is passed). |
| `--mode action --request <path>` | Execute one `PageAppWindow` backend action from a JSON request file and print a `schema: 1` JSON reply on stdout. |

## Tray Icon and Context Menu

- **Left-click:** Opens or focuses `PageAppWindow` (`Open ListenSmith...`).
- **Right-click:** Opens the tray context menu:
  - Status rows from `tray.json` with per-row **Acknowledge** and **Undo** controls.
  - **Open ListenSmith...**: Opens or focuses the interactive `PageAppWindow`.
  - **Open Live Page**: Opens the local `relay` Live page (`http://127.0.0.1:<relay_port>`) in
    the default browser via `tray_kit`'s allowlisted `open_url` action.
  - **Check status now**: Runs `tray.py --mode check` immediately.
  - **Start at login**: Toggles both `local.listensmith.tray` and `local.listensmith.tray-check`.
  - **Quit**: Exits the tray until the next sign-in or Start-menu launch.

## `PageAppWindow` Tabs

1. **Now Playing:** Displays album artwork, track title, artist, album, playback progress, and
   timed or untimed lyrics. Polls `now-playing` every 2 seconds while active, pauses automatically
   while any tab's user action is in flight, and silently ignores `"busy"` replies. Includes
   **Earlier**, **Later**, **Reset**, confirmed one-way **Never search lyrics**, **Open Live Page
   in Browser**, and **Copy Live Page Link** (enabled when `live_page_share_url` is available,
   copying the LAN share link to the clipboard).
2. **Players:** Lists `unknown_players` with an optional custom display-name field and one-click
   **Allow** and **Ignore** buttons. Below that, lists user-configured Allowed and Ignored players
   (with **Switch** and **Remove** actions) and a **Device Metadata** form (`device` and
   `device_type`) with **Save**.
3. **Services:** Displays health cards for **Store**, **Relay**, **Windows Adapter**, and **Liner
   Notes** (`linernotes`), each with **Install / Update**, **Start**, **Stop**, **Uninstall**, and
   **Refresh All**, plus **Reveal Refused Folder** on Windows Adapter whenever `refused_count > 0`.
4. **Store & Recap:** Provides **Export Handoff Bundle** (native folder picker plus optional
   `Since` filter, writing into a fresh timestamped `listensmith-export-YYYYMMDD-HHMMSSZ`
   subfolder), **Import Handoff Bundle** (native folder picker), **Generate Recap** (Past Week,
   Past Month, Past Year, or All Time, opening the generated HTML file in the default browser),
   and **Validate Record** (native file picker checking a JSON listen record against the contract
   schema and listing any validation findings).
5. **Edit Plays:** Loads recent plays and corrections history (`25`, `50`, `100`, or `250` rows,
   default `50`) via `store-recent`. Supports inline **Edit / Amend** (`artist_name`,
   `track_name`, and `release_name`), confirmed **Ignore**, and **Undo** on active corrections.
6. **Liner Notes:** Organizes liner notes management into four sub-views matching macOS `monitor`:
   - **Review Queue:** Lists pending artist, album, song, and cover reviews with **Approve MBID**,
     **No Match**, and **Pick Cover Image...** actions.
   - **Manual Override:** Applies MBID, No Match, custom summary, artist photo (with optional
     credit), or cover image overrides directly.
   - **Fetch & Bulk:** Runs **Run Bulk** (with optional albums folder and Retry failed artists
     toggle), **Watch Once**, and **Fetch Artist** (with optional comma-separated albums and MBID),
     showing the last run output.
   - **Browse Cache:** Filters cached entries by kind (`all`, `artists`, `albums`, or `songs`),
     state (`all`, `sure`, `review`, `no_match`, `failed`, or `pending`), search query, and limit,
     and inspects full details when an entry is selected.

## Toast Deduplication (`notified-players.json`)

Each `tray.py --mode check` run tracks notified `unknown_players` entries in
`notified-players.json` inside the tray data directory (`format: 1`, `notified: ["app_id", ...]`).
Each unseen `app_id` triggers at most one Windows toast under AUMID `local.listensmith.tray`. Once
the player is allowed, ignored, or no longer present in `unknown_players`, its entry is pruned so a
later reappearance notifies again. A corrupt or missing `notified-players.json` fails open as an
empty set and is rewritten cleanly on the next check.

## Command-Line-Only Tasks

Only the following tasks require a terminal:

1. **Initial tray installation on a fresh Windows PC:** Running
   `python listensmith.py tray --mode install` once before the tray icon and
   Start-menu entry exist.
2. **Developer-only workflows:** Running repository gates (`check_all`), building Debug
   configurations (`python windows_adapter/windows_adapter.py build --configuration Debug`), or running `store serve`,
   `relay serve`, or `windows serve` in a foreground console for debugging.
