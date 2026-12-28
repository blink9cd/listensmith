# Tray contract

The files a tool hands the shared tray so the tray can show that tool's state without
knowing anything else about it. Two halves read this contract: a C# tray app on Windows and
a Python tray half. Both load `samples/` in their tests, so the samples are the contract's
worked example, not decoration.

## Why it exists

A tray is the same on every tool: a light, a short list of items needing a look, a few
pages to open, and a switch for starting at login. What differs is only where the tool keeps
its state. Putting that difference in one small settings file, and reading the tool's own
state file for only three keys, lets one tray serve every tool, and lets a tool change its
state file freely as long as those three keys keep their meaning.

## `settings.json`

Written by the tool; read by the tray at start. `format` is `1`. Unknown extra keys are
ignored. The other keys:

| Key | What it holds |
| --- | --- |
| `display_name` | the name the tray shows for the tool |
| `version` | the tool's version, shown in the tray's menu |
| `python` | the absolute interpreter that runs `command` |
| `command` | the tool's tray script, run by `python` |
| `tray_file` | the absolute path of the tool's state file (the tray file below) |
| `attention_key` | the key in the tray file holding the attention items |
| `stale_after_minutes` | how old `built` may be before the file counts as stale |
| `pages` | a list of `{name, path}`: each page the tray menu offers to open |
| `login_job` | the job that starts the tray at login: an `agent_scheduler.JobSpec` name |
| `icon_small` | optional; absolute local path without traversal to the small tray icon (must be set together with `icon_large`, or both omitted) |
| `icon_large` | optional; absolute local path without traversal to the large tray icon (must be set together with `icon_small`, or both omitted) |
| `actions` | optional; a list of declarative menu actions (`command`, `open`, `open_url`, or `page_app`), empty when omitted |
| `left_click_action` | optional; non-empty string matching an entry's `name` in `actions` to invoke on tray icon left-click (right-click opens the context menu) |

### Declarative `actions`

When `actions` is present in `settings.json`, it is a JSON array of action objects. Every
action has a non-empty `name` (free of control characters), a `kind` of `"command"`,
`"open"`, `"open_url"`, or `"page_app"`, and an optional `group` of `"primary"` (default) or
`"settings"`:

- `kind: "command"` runs a local script or command via `python` (`<python> <command> [args...]`).
  - `command` (required): absolute local path without traversal.
  - `args` (optional): array of strings free of control characters; defaults to `[]`.
  - `timeout_seconds` (optional): positive JSON integer; defaults to `300`.
  - `busy_label` (optional): non-empty string free of control characters shown while the command
    runs; defaults to `<name>…`.
  - `check_file` and `check_key` (optional pair; must both be set or both omitted): `check_file`
    is an absolute local path without traversal and `check_key` is a non-empty string free of
    control characters naming a boolean state key in that file.
- `kind: "open"` opens a local file with the shell's default handler.
  - `path` (required): absolute local path without traversal.
- `kind: "open_url"` opens an allowlisted external URL in the default browser.
  - `url` (required): an `https://` URL with a non-empty host, or an `http://` URL targeting
    `127.0.0.1` or `localhost` (case-insensitive), without userinfo, control characters,
    surrounding whitespace, or length above 2048 characters.
- `kind: "page_app"` opens a local interactive page application window.
  - `settings_path` (required): absolute local path without traversal to `page-app.json`.
  - `web_root` (required): absolute local path without traversal to the directory of web assets.
  - `fragment` (optional): non-empty URL fragment starting with `#`, at most 64 characters long,
    containing only ASCII letters, digits, `-`, or `_` after `#` (for example, `#settings` or
    `#doctor`).
  - `PageAppWindow` also exposes a reserved `"open-url"` native bridge action accepting
    `{"url": "<string>"}` under the same URL allowlist and returning `{"opened": true}`.

When `left_click_action` is omitted, left-clicking or right-clicking the tray icon opens the
context menu. When `left_click_action` is set, it must match the `name` of an entry in `actions`;
left-clicking the tray icon invokes that action (focusing an existing `PageAppWindow` without
spawning a duplicate when `kind` is `"page_app"`), while right-clicking opens the context menu.

## Opening the tray from the Start menu

The Start-menu entry runs the tray program with `--open <path>`, where `<path>` is the absolute
path of `settings.json`. The program then runs `python` with `command --mode enable` and exits
without an icon of its own, so Task Scheduler always owns the only copy:

- A tray its user quit comes back, because `enable` deletes the record **Quit** left.
- A tray that is already running stays as it is, and no second icon appears.
- **Start at login** is switched on if it was off, because a task that is off cannot run.
- If the command fails, a message says that the tray could not be opened.
- If the named file is missing, a link, defective, or not given by its full path on a drive
  (`C:\...`), nothing runs, and the message is `The tray could not be opened.` A relative path, a
  network path (`\\server\share`), and a device path (`\\?\`) are all refused, with either slash.

An entry to open never makes the program look in the folder it was started in, because the file
names a command to run and that folder may be someone else's. The scheduled task passes
`--settings <path>` instead, which makes the program start as the tray itself, and which wins when
both flags are given. **Quit** leaves its record only when that path is a full path on a drive too:
with any other, a tray its user quit returns at its next scheduled start. With neither path, the
program shows the gray icon described under
[A malformed `settings.json`](#a-malformed-settingsjson).

## The tray file

The tool's own file, at `tray_file`. The tray reads only three things from it and ignores
any unknown extra keys:

- `format`, an int. Any value above `1` shows one unknown row instead of the items, since a
  newer file may have changed what the items mean.
- `built`, an RFC 3339 timestamp matching `YYYY-MM-DDTHH:MM:SS[.fraction](Z|±HH:MM)` with a
  literal `T` (anything else, such as a space separator, `+0000`, basic format without
  separators, or a missing UTC offset, is a defect). A file built longer ago than
  `stale_after_minutes` counts as one attention item, because a tool that stopped writing
  cannot report its own failure.
- The array at `attention_key`. Each element is `{severity, text}` with an optional positive
  integer `count` (default `1`), and only the first 100 are read, so a runaway tool cannot
  flood the menu.

## Severities

Each severity maps to one of the kit's lights, the same lights as `MenubarKitCore.Light` on
macOS (`menubar_kit/swift/Sources/MenubarKitCore/Light.swift`). Severity strings
are matched exactly and case-sensitively, so `Bad` or `WARN` is an unrecognized severity:

| Severity | Light | Counted |
| --- | --- | --- |
| `bad`, `failed` | failed | yes |
| `warn`, `attention` | attention | yes |
| `unknown` | unknown | yes |
| `finding` | finding | yes |
| `info` | none: shown, not a light | no |
| anything else | unknown | yes |

An unrecognized severity reads as unknown rather than being dropped, so a typo in a tool
surfaces instead of hiding an item.

## The tray's own light

The tray's light is the worst light among the counted rows, ranked as `Light.rank` ranks
them, worst first: failed (0), attention (1), unknown (2), finding (3). With no counted row
the light is good (green). The count shown is the sum of `count` across the counted rows
(missing, non-integer, or non-positive values fall back to `1`, saturating at the 32-bit
signed integer maximum).

## Staleness

A file is stale when it was built strictly more than `stale_after_minutes` minutes before
now: exactly `stale_after_minutes` old is still fresh. A `built` in the future (a clock skew
between writer and reader) is fresh. A stale file adds one attention row, counted, after
the items.

## The 100 item cap

The tray reads the first 100 elements of the array as they appear, `info` and malformed
elements included; elements past the hundredth are ignored. The stale row is extra and does
not count toward the 100, so a full, stale file shows at most 101 rows.

## Malformed input

The tray never crashes on a tool's files and never guesses. Each defect below has one
answer, so both tray halves show the same rows. A row's text for a defect is a short reason
of the half's choosing; the rows, their lights and the count are the contract.

### Defects that replace the whole tray file with one unknown row

Any of these shows exactly one row, light unknown, counted, and nothing else from the file:
no items and no stale row.

- The file cannot be read, is not UTF-8 (a leading UTF-8 BOM is allowed and skipped), is not
  valid JSON, or its root is not an object.
- `format` is missing, is not a JSON integer (`"1"`, `1.0` and `true` are all defects), or
  is below `1`.
- `format` is above `1`. Nothing else is read from a newer file, so it adds no stale row.
- `built` is missing, is not a string, or does not match the RFC 3339 profile
  `YYYY-MM-DDTHH:MM:SS[.fraction](Z|±HH:MM)` with a literal `T`. A missing UTC offset
  (`2026-12-19T08:30:00`), a space separator (`2026-12-19 08:30:00Z`), an offset without a
  colon (`+0000`), and basic format (`20261219T083000Z`) are all defects; `...Z` and
  `...+00:00` (with or without fractional seconds) are valid.
- The key named by `attention_key` is missing, or its value is not an array. An empty array
  is not a defect: it shows no items.
- The file is over 1 MiB or is not a regular file (below).

### Defects that replace one item with one unknown row

An array element that is not an object, or whose `severity` or `text` is missing or not a
string, becomes one row, light unknown, counted, in its place. The rest of the array is
read as usual. Such an element still uses one of the 100 places.

### A malformed `settings.json`

`settings.json` is defective when it cannot be read, is not UTF-8 (a leading UTF-8 BOM is
allowed and skipped), is not valid JSON, is not a JSON object, has a `format` other than the
JSON integer `1` (`"1"`, `1.0` and `true` are defects), lacks any required key in the table above,
sets only one of `icon_small` or `icon_large` without the other, or holds a key of the wrong
shape: every key but two is a string, `stale_after_minutes` is a positive JSON integer (`1.0`,
`true`, `0` and negative numbers are defects), and `pages` is an array of objects each holding
string `name` and `path`. If `actions` is present, it must be an array of valid action objects
matching the rules under [Declarative `actions`](#declarative-actions). If `left_click_action` is
present, it must be a non-empty string without control characters matching the `name` of an entry
in `actions`. Unknown extra keys in `settings.json` are ignored. A defective settings file shows one gray (unknown) row saying
the settings could not be read, with every action (the pages, the login switch, running the
command) disabled. The tray file is not read, since its path and key come from the settings.

## Files the tray refuses to read

A `settings.json` or tray file over 1 MiB, or a path that is not a regular local disk file,
is refused and never parsed. Reparse points (Windows symbolic links or junctions) are opened
with `FILE_FLAG_OPEN_REPARSE_POINT` and rejected on the open handle so the tray reads only
the tool's own file, never what a link redirects it to.

## `acknowledged.json`

Acknowledged problems are persisted in a format-1 JSON file so quieted rows survive tray
restarts:

```json
{
  "format": 1,
  "entries": [
    {"key": "Backup failed", "light": "attention"}
  ]
}
```

- `format` must be the JSON integer `1`.
- `entries` is a JSON array of `{key, light}` objects, sorted by `key` when written.
- `key` is a non-empty steady-cause string produced by stripping moving elapsed-time and
  `as of ...` phrases from the row text while preserving dates, clock times, IDs, counts, and
  exit codes.
- `light` is one of `"failed"`, `"attention"`, `"unknown"`, or `"finding"`.
- A corrupt, unreadable, or malformed `acknowledged.json` fails open as an empty store so
  problems are never silently hidden. An entry stays suppressed across refreshes while the row
  remains at the same or less severe light (or `"unknown"`), and is automatically dropped when
  the row recovers or worsens.

## Samples

`samples/settings.json` and `samples/tray.json` are a fake tool's pair, with obvious
`C:\Example\...` paths. The tray file holds every severity above, including `info` and one
the tray does not know, plus a key the tray ignores. Six more tray files pin the
malformed-input answers, each isolated to one kind of defect: `tray_format2.json`,
`tray_format_string.json`, `tray_built_no_offset.json`, `tray_missing_attention_key.json`,
`tray_non_array_attention.json` and `tray_bad_items.json`. `samples/README.md` says what
each half should show for each.
