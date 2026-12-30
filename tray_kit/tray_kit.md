# tray_kit

The Windows tray for workspace tools: the counterpart of `menubar_kit` on macOS. One tray
serves every tool, reading only a small settings file and three keys of the tool's own state
file, so a tool joins the tray by writing those files rather than by shipping tray code.

## Parts

- `tray_contract.md`: the contract both halves read: `settings.json`, the tray file, the
  severity-to-light mapping, staleness, the item cap, and the answer for every malformed
  input. This is the single source of truth for what the tray shows.
- `samples/`: a fake tool's `settings.json` and tray files, valid and malformed, with the
  expected rows in `samples/README.md`. Both halves' tests load them, and a human can check
  either half by hand against the README.
- `windows/`: the C# solution (`TrayKit.slnx`) holding the pure `TrayKit.Core` library
  (`net10.0`, no Windows APIs, builds and tests on macOS and Windows), its xUnit v3 test
  suite (`TrayKit.Core.Tests`, gated at 100% branch coverage), and the WPF tray shell
  (`TrayKit.Shell`).
- `tray_kit.py` and `src/`: the Python half (layout validation, install/uninstall, status
  reporting, and login-task switching).

## C# core and shell (`windows/`)

`TrayKit.Core` implements the pure logic of the tray contract and mirrors the pure types of
`MenubarKitCore`:

- `Light` and `LightExtensions`: severity lights (`Good`, `Attention`, `Failed`, `Unknown`,
  `Finding`, `Off`), worst-first `Rank()`, and `SpokenName()`.
- `SettingsReader`, `TraySettings`, `TrayPage`, `TrayAction`, `TrayActionKind`, `UrlGuard`,
  `Result<T>`: strict format-1 `settings.json` validation (bounded to 1 MiB, strict UTF-8 with
  optional BOM, strict JSON integers, optional `actions` with `command` (optional paired
  `check_file` and `check_key`), `open`, `open_url` (allowlisted `https://` or loopback
  `http://`), and `page_app` (`settings_path`, `web_root`, optional `fragment`) kinds and
  optional `group` of `primary` or `settings`, optional `left_click_action` matching an action
  name, unknown keys ignored).
- `AcknowledgmentStore`, `AcknowledgedEntry`, `ProblemSplit`, `CauseSteady`: per-row
  `Acknowledge` / `Undo` state and `acknowledged.json` serialization, splitting active rows
  from acknowledged ones so the tray light and count reflect only unacknowledged problems.
- `TrayReader`, `FileFacts`, `TraySummary`, `TrayRow`: strict tray-file evaluation (regular
  non-reparse files up to 1 MiB, strict RFC 3339 `built` timestamps, 100-item cap plus optional
  101st stale attention row, case-sensitive severity mapping, whole-file and per-item defect
  handling).
- `BarSpeech`: accessible spoken status strings for zero-count lights and light-specific
  singular/plural counts (`to triage`, `alert`/`alerts`, `failure`/`failures`, `unknown`).
- `PageLinkDecision` and `LinkAction`: pure link routing for the in-app HTML viewer (same-file
  fragments in place, `http`/`https` and allowlisted passive local documents external,
  executables/scripts/UNC/unknown schemes canceled, cross-root HTML reloaded only when under
  configured `settings.Pages` roots).
- `PageReloadTracker`, `FileFingerprint`, `PageReloadAction`: change detection for a watched
  file (used by `TrayIcon` to filter `FileSystemWatcher` events on `settings.TrayFile`).
- `OpenRequest`: tells a start from the Start menu, which passes `--open <path>`, from a scheduled
  one, which passes `--settings <path>`, and accepts only a full path on a drive.
- `DisplayTextSanitizer`: strips C0, DEL, C1, and Unicode bidirectional control characters and
  bounds display string lengths for WPF menus, tooltips, and flyout banners.
- `PageAppSecretParser`, `PageAppSecretFormat`, `PageAppSecretSpec`, and `TomlKeyUpdater`:
  strict parsing and atomic rendering for standalone PageApp `secrets` in `raw`, `env`, and
  `toml_key` (section + key, preserving unrelated sections and comments) formats.
- `PageAppDropPaths` and `PageAppSingleInstance`: pure validation of drag-and-drop local
  file/folder paths and user-scoped named-pipe protocol helpers for single-instance
  `--focus-job` activation.

`TrayKit.Shell` (`net10.0-windows`, `UseWPF`, `EnableWindowsTargeting`) is the thin WPF tray
shell that delegates all decisions to `TrayKit.Core`:

- `App.xaml` / `App.xaml.cs`: WPF entry point with `ThemeMode="System"` for Windows dark-mode
  title bars and tray menus, passing CLI arguments (`--settings <path>`) and shutdown wiring to
  `TrayIcon`. It exits before drawing an icon when the user quit this tray since signing in.
  When the Start menu starts it, with `--open <path>`, it opens the tray through its scheduled
  task and exits (`tray_contract.md`, *Opening the tray from the Start menu*). Launching with
  `--page-app <page-app.json> <web_root>` opens `PageAppWindow` standalone without starting a
  tray icon; passing `--focus-job <job_id>` forwards activation to an already-running instance
  via `PageAppInstanceServer` (a user-scoped named pipe) or opens a fresh window focused on
  that job.
- `MenuText.cs`: builds the menu items whose words come from a tool. Long text wraps, and an
  underscore is shown, not taken as an access key.
- `SettingsFile.cs`: reads `settings.json` through `NativeFileOpener` and `SettingsReader`.
- `ClosedFile.cs`, `SignInTime.cs`, and `windows/Core/ClosedRecord.cs`: the record Quit leaves,
  `closed-until-sign-in.txt` beside `settings.json`, holding the time of the current Windows
  sign-in. A tray that starts and finds this sign-in's time stays closed. Any other content, or a
  time Windows cannot give, lets it start. A settings path that is not a full path on a drive gets
  no record.
- `NativeFileOpener.cs`: opens `settings.json` and `tray_file` via `CreateFileW` with
  `FILE_FLAG_OPEN_REPARSE_POINT`, verifying disk file type, non-reparse attributes, and size on
  the open handle to eliminate path-based TOCTOU races.
- `TrayIcon.cs`, `TrayMenuBuilder.cs`, `TrayActionController.cs`, `AcknowledgmentFile.cs`, and
  `windows/Shell/Resources/LightIcons.xaml`: `H.NotifyIcon.Wpf` taskbar icon with one drawn icon
  per `Light`, sanitized tooltip and menu rows from `BarSpeech` and `TraySummary`, per-row
  `Acknowledge` / `Undo` actions persisted to `acknowledged.json` beside `settings.json`,
  declarative `actions` (`command` out-of-process with busy label, timeout, and optional paired
  `check_file` / `check_key` checkmark state, `open` in the shell, `open_url` opening an
  allowlisted URL in the default browser, and `page_app` opening or focusing a `PageAppWindow`
  from `settings_path`, `web_root`, and optional `fragment`, with optional `left_click_action`
  binding tray left-click to a named action and `"open-url"` in `PageAppNativeHandler`), and a
  structured context menu: status at top, unified primary section (primary actions and per-page
  flyout triggers), a `Settings` submenu holding `Start at login` (invoking `CommandRunner`
  with `settings.Python` and `settings.Command --mode enable|disable`) plus `settings`-grouped
  actions, and `About` above `Quit`; plus filtered `FileSystemWatcher` (`TrayFileWatcher.cs`)
  with error recovery and `PageReloadTracker`, and a 1-minute staleness timer.
- `FlyoutWindow.xaml` / `FlyoutWindow.xaml.cs`: WebView2 HTML viewer with a per-job user data
  folder under `%LOCALAPPDATA%\TrayKit\WebView2\<login_job>` (reparse-point checked), user-initiated
  external link routing through `PageLinkDecision`, subframe navigation gating, canceled downloads,
  and non-crashing notices when WebView2 Runtime is missing or profile initialization fails.
- `CommandRunner.cs`: runs a configured executable and argument list out of process with
  `UseShellExecute = false`, `CreateNoWindow = true`, a safe `WorkingDirectory`, and a per-call
  timeout.
- `PageAppNativeHandler.cs`, `PageAppSecretActions.cs`, `PageAppBridgeEvents.cs`, and
  `PageAppInstanceServer.cs`: native WebView2 bridge for standalone `PageAppWindow` apps,
  supporting `choose-file` (with optional `multiple` multi-select returning `paths` and
  `initial_dir`), `toml_key` secret status/update/removal via `TomlKeyUpdater`,
  `postDroppedFiles` emitting `file-dropped` and `drop-rejected` host events for WPF
  drag-and-drop, and single-instance `--focus-job` forwarding into `focus-job` UI events.

### Pinned NuGet packages

All versions are pinned centrally in `windows/Directory.Packages.props` with exact `[x.y.z]`
ranges and lock files (`packages.lock.json`) committed for all three projects.
`install_tray` publishes with `RestoreLockedMode`, so an install never edits a lock file and
stops on a stale one. After changing a package, refresh the lock files with
`dotnet restore --force-evaluate` on each project and commit them.

| Package | Version | License | Project URL |
| --- | --- | --- | --- |
| `H.NotifyIcon.Wpf` | `2.4.1` | MIT | <https://github.com/HavenDV/H.NotifyIcon> |
| `Microsoft.Web.WebView2` | `1.0.4402.50` | [Microsoft WebView2 License](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50/license) | <https://aka.ms/webview> |
| `StyleCop.Analyzers` | `1.2.0-beta.556` | MIT | <https://github.com/DotNetAnalyzers/StyleCopAnalyzers> |
| `xunit.v3` | `4.0.4` | Apache-2.0 | <https://xunit.net/> |
| `xunit.runner.visualstudio` | `4.0.2` | Apache-2.0 | <https://xunit.net/> |
| `Microsoft.NET.Test.Sdk` | `18.13.0` | MIT | <https://github.com/microsoft/vstest> |
| `coverlet.msbuild` | `10.1.1` | MIT | <https://github.com/coverlet-coverage/coverlet> |

`H.NotifyIcon.Wpf` (`2.4.1`, MIT) and `Microsoft.Web.WebView2` (`1.0.4402.50`) are consumed by
`TrayKit.Shell`.

## Why a contract file instead of shared code

The two halves are written in different languages and built in parallel. A written
contract with worked samples is the one artifact both can pin their tests to, so the shell
and the Python half cannot drift into different answers for the same file.

## Python half

Prerequisites on Windows: Python 3.11+, the .NET SDK (`dotnet.exe`, resolved as an absolute
local `.exe` path, never a bare command or `.bat`/`.cmd` wrapper), `schtasks.exe`, and
Windows PowerShell 5.1 (for Start-menu `.lnk` AUMID registration).

`tray_kit.py` is an import-only library (no CLI) that puts `src/` and its sibling shared
libraries (`agent_scheduler`, `atomic_write`, `bounded_run`, `os_schedule_gen`,
`schtasks_agent`, `status_report`) on `sys.path` and exposes the operations each tool's
own `tray.py` calls:

- `load_layout(path)` (`src/tk_layout.py`): reads without following symlinks (UTF-8 with
  optional BOM, capped at 1 MiB, rejecting `NaN`/`Infinity`) and validates a Windows tray
  layout JSON (`version`, `display_name`, `job_name`, `exe_name`, `data_dir`, `install_dir`,
  with `data_dir` and `install_dir` relative to `%LOCALAPPDATA%`, no `..` parts, `data_dir`
  not equal to or inside `install_dir`, and segments free of Windows reserved device names,
  reserved characters, `%VAR%` tokens, control/bidi characters, and trailing dots or spaces).
  `TrayLayout.__post_init__` enforces the same rules on direct construction.
  `validate_settings` checks a `settings.json` mapping against the format 1 contract in
  `tray_contract.md`, including absolute local paths, `.exe` `python`, 32-bit positive
  `stale_after_minutes`, valid `login_job`, optional `icon_small` / `icon_large` SVG paths
  (both set as absolute local paths, or both omitted), optional `actions` (`command` with
  optional paired `check_file` / `check_key`, `open`, `open_url`, and `page_app` with
  `settings_path`, `web_root`, and optional `fragment`, plus optional `group` of `primary` or
  `settings` on every action, validated by `src/tk_actions.py`), and optional
  `left_click_action` matching an action name.
- `shortcut_path(app_data, display_name)` (`src/tk_shortcut.py`): validates `display_name`,
  resolves the Start-menu shortcut
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\<display_name>.lnk`, and creates or
  removes it with `PKEY_AppUserModel_ID` set to `layout.job_name` (and `SetIconLocation` set
  to `icon_path` when supplied via `TRAY_KIT_LNK_ICON`) via a constant PowerShell
  5.1 `-EncodedCommand` script (passing fields strictly through `TRAY_KIT_SHORTCUT_*` /
  `TRAY_KIT_LNK_ICON` variables in an allowlisted child environment, with symlink/reparse-point
  refusal in both Python and C#). This registers the AUMID so Windows delivers WinRT toasts
  instead of silently dropping them.
- `install_tray(host, layout, settings)` and `uninstall_tray(host, layout)`
  (`src/tk_install.py`): every refusal runs before any write (including `dotnet_exe`
  validation and symlink/reparse-point refusal on `data_dir`, `settings.json`, `install_dir`,
  the Start-menu `.lnk`, and their ancestors under `%LOCALAPPDATA%` / `%APPDATA%`).
  `install_tray` publishes the C# shell via `dotnet publish` (`Release`, `win-x64`,
  `--no-self-contained`, setting `AssemblyName` from `layout.exe_name` and `Product` /
  `AssemblyTitle` from `layout.display_name`) into a sibling staging folder; when `icon_small`
  and `icon_large` are present in `settings`, it runs the staged executable with `--make-ico`
  to generate `app.ico` inside staging before touching the live install. It then switches an
  existing task
  off so its five-minute start cannot relaunch the old copy, stops any running copy with
  `schtasks_agent.end_task`, renames the old install aside and the staged folder in, writes
  `settings.json` atomically, writes the Start-menu `.lnk` with
  `PKEY_AppUserModel_ID = layout.job_name`, the arguments `--open <settings.json path>`, and
  `SetIconLocation` pointing at `<install_dir>\app.ico` when icons are configured,
  deletes the record Quit leaves, registers a
  `JobSpec(keep_running=True, at_login=True, schedule=None, ...)` through
  `agent_scheduler.Scheduler`, cleans up the backup without descending into junctions
  (restoring the backup if settings, shortcut, or scheduler registration fails), starts the
  task, and polls until confirmed running (exit 0) or not (exit 1). Any refusal or failure
  before confirmation returns exit 2, and a task that was on is switched on again; a publish failure leaves the previous install,
  settings, shortcut, and task registration untouched. An installer that is killed part way
  through an update cannot switch the task on again, so it can leave the task off with no tray
  running. Installing again always brings it back, and opening the tray from the Start menu does
  so when the program folder is still in place.
  `uninstall_tray` refuses symlinked shortcuts or an `UNKNOWN` scheduler state before
  mutating, stops a running copy if needed, removes the Task Scheduler task and Start-menu
  `.lnk`, and keeps both `install_dir` and `data_dir` intact (returning 0 on success, 2 on
  refusal or failure).
- `check_tray(host, layout)` (`src/tk_status.py`): composes a `status_report.StatusReport`
  in the `menubar_kit` order: switched-off (`DISABLED`) short-circuits as an `off` report
  (exit 0), then not installed (`ABSENT`, exit 2), then job and process checks plus
  executable and `settings.json` file checks (refusing symlinks/reparse points and files
  over 1 MiB). An idle task needs attention (`the tray is not running`), unless the record Quit
  leaves is there as a plain file with no link above it: the process row then says
  `closed until the next sign-in`, with no reason, as Quit is not a fault on macOS either.
- `switch_login(host, layout, *, on)` (`src/tk_switch.py`): switches the tray's login task
  on or off via `Scheduler.set_enabled`. Switching off leaves a running tray alive so the
  tray itself can invoke the switch; switching on deletes the record Quit leaves, and starts
  the task when it is not already running. Returns 0 on success and 2 on refusal or failure.
- `install_page_app(host, layout, page_app_settings, *, web_root, icon_small=None, icon_large=None)`,
  `uninstall_page_app(host, layout)`, `check_page_app(host, layout)`, and
  `page_app_arguments(page_app_file, web_root, *, icon_small=None)` (`src/tk_page_app.py`):
  standalone desktop PageApp installer, uninstaller, and status report for on-demand Windows
  GUI apps that do not register a Task Scheduler logon job or background tray icon.
  `install_page_app` validates `web_root` and optional icon pairs, stages `dotnet publish`
  (setting `AssemblyName` from `layout.exe_name`) and optional `--make-ico` (`app.ico`),
  swaps the staged folder into `paths.install_dir`, atomically writes `page-app.json` into
  `paths.data_dir`, and writes the Start-menu `.lnk` pointing at
  `<exe> --page-app <page-app.json> <web_root>` (plus `--icon <icon_small>` when icons are
  supplied). `uninstall_page_app` removes the Start-menu shortcut, `paths.install_dir`, and
  `page-app.json` while keeping `paths.data_dir` and any user state intact. `check_page_app`
  returns a `StatusReport` checking `app`, `page-app.json`, and `shortcut` (exit 0 when all
  present, 1 when any is missing or invalid, 2 when unreadable).

**Verified on** Windows 11 Pro (English), Python 3.14, 2026-12-23, by hand with the sample layout
([the checklist](../agent_scheduler/samples/windows_smoke.md), section 3):

- Install, the icon color and count, the page, and an outside link opening in the browser.
- A tray that was ended returned at the next five-minute mark, with one icon.
- **Quit** held past a mark, and past another while the screen was locked.
- The Start-menu entry brought the tray back, and opening it twice left one copy.
- Installing over a running copy left one new copy and no staging or backup folder.
- **Start at login** switched off in the menu quit the tray within a few seconds.
