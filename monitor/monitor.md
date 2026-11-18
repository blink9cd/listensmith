# monitor

Listensmith Monitor is a menu-bar app for the Mac that shows what is playing, the health
of the listensmith pieces (the relay, the store, linernotes, and the scrobbler when one is
named), and a few actions: open the live page, copy its address for a tablet, and show
each tool's full status. `python listensmith.py monitor <command>`, or `monitor.py` run
directly, is the command line that builds, signs, installs, uninstalls, and checks it.

## The two halves

- **The app**, a SwiftPM package under `app/`: a tested core (`MonitorCore`), a thin live
  layer for the processes, the relay's event stream, and the windows (`MonitorLive`), and
  the `listensmith-monitor` executable. The live layer and the executable are the
  real-host seams, excluded from the region-coverage bar in the project's
  `pyproject.toml`; `MonitorLiveTests` smoke-tests them against throwaway scripts and a
  stub server on 127.0.0.1.
- **The command line**, `monitor.py` and its modules under `src/`, which this document
  describes.

Both read one layout file, `layout.json`: the version, the bundle ID, the launch agent's
label, the names, and every home-relative path. The Python half reads it at runtime
through `src/mon_layout.py`; the Swift half restates it as constants in `MonitorCore`'s
`Layout`, and `LayoutTests` fails when the two disagree.

## The app

The app reads `settings.json` once, at start. Without it the menu holds one row saying
the Monitor is not set up; with a file it refuses (another format, a path that is not
absolute, a `relay_url` that is not an http address), one row saying why. Otherwise the
menu, opened from the menu-bar glyph, shows from top to bottom:

- **What is playing.** The relay's event stream (`<relay_url>events`) gives the current
  view: the cover from `<relay_url>art/<key>` when the view says the relay has art, the
  title with a heart when favorited, the artist, "album · year", and a progress bar with
  the elapsed time, counted on from the view's arrival, and the length. Before the first
  view, while the stream is down, and while nothing plays, one line says which
  (`MenuText`). A dropped stream reconnects after each of `NowPlayingFeed.retryDelays` in
  turn, the last repeating; a stream silent past
  `URLSessionEventSource.idleTimeoutSeconds` (the relay sends a keepalive well inside it)
  counts as dropped; a line longer than `SSEParser.maxLineBytes` is dropped whole.
- **Lyrics.** Under the track, the relay's lyrics for it (`<relay_url>lyrics/<key>`,
  fetched once per track by `LyricsFeed`, `MenuModel.addingLyrics` laying them out). Timed
  lyrics sit in a box `LyricsBox.visibleRows` text rows tall, every line in it and the
  current one in semibold. The current line wraps to at most `LyricsBox.currentLineLimit`
  rows and every other line takes one (`LyricsBox.otherLineLimit`), each ending in an
  ellipsis past its cap, so the box never changes height and the menu holds still; the
  full text stays on the live page. As the song goes the box keeps
  the line before the current one at its top (`LyricsBox.topRow`), so the current line and
  the next follow in whole rows, timed by the same stamps the live page highlights
  (`LyricsTiming`). It opens on the start
  mark until the first sung line, a later wordless line shows the gap mark rather than an
  empty row, and the box ends on the end mark; each sits centered
  in its row, drawn as in the menu bar (`LyricMark`, below), and the current row's
  highlight falls on a mark as on a line. Scrolling the box by
  hand holds it where it was put; it glides back to the current line 4 s after the last
  hand scroll (`ScrollFollow.snapBackSeconds`, the live page's own rule). Lyrics without
  timing show their note over the whole text in a box of the same height, which does not
  follow; a track the relay has no lyrics for shows its note alone (`MenuText`). The
  section is hidden while the lyrics load, when the relay does not answer or answers
  something unusable, and when switched off in Settings; a failed fetch is tried again
  only on the next track. When the section goes away or gets shorter, the menu shrinks to
  fit, its top edge staying under the menu bar (`MenuWindowRef.fit(contentHeight:)`): a
  window-style menu-bar extra grows on its own but never shrinks.
- **HEALTH.** One row per tool, in `Tool`'s order: the scrobbler, the relay, the store,
  and linernotes. The Scrobbler row shows only when the settings name a scrobbler: with
  none, the app runs no scrobbler status command and has no row for it, so it never
  lights the dot (`MonitorSettings.statusCommands`). Each row runs that tool's
  `status --json` under the settings' interpreter (`MonitorSettings.statusCommand`) and
  shows the answer's summary beside a dot: green for exit 0, orange for exit 1, gray for
  exit 2 or for an answer the app cannot use (a command that failed to start, outlived
  `StatusCommands.timeoutSeconds`, printed something that is not a `status --json` answer
  for that tool, or whose exit code disagrees with its answer), and gray while a row has
  not answered yet (`Light`). Every row is asked at start, every
  `HealthMonitor.intervalSeconds` after, whenever the menu or the status window opens, and
  on the window's Refresh; a tool still being asked is not asked again.
- **Open Live Page** opens `relay_url` in the default browser.
- **Copy Page Address for a Tablet** puts the page's address for a tablet on the
  pasteboard: the first `page` row of the relay's own status answer that is not a
  loopback address (`HealthBoard.relayPageAddress`), which the relay derives from its
  config's port and `.local` name. Before the relay answers, or when its answer lists no
  page, it falls back to `relay_url` with a loopback host swapped for the Mac's Bonjour
  name (`TabletAddress`). When the relay lists loopback pages only (`relay install
  --bind 127.0.0.1`, which keeps it to this Mac), no tablet can reach the page, so the
  item is disabled.
- **Show Full Status…** opens one window (`StatusWindowController`) with a section per
  tool: its verdict, every row and reason of its answer, or why there is no usable answer,
  and a Refresh button that asks every tool again.
- **Settings…** opens one window (`PreferencesWindowController`) with the two lyrics
  switches: the lyric line in the menu bar, and the lyrics section in the menu. It shows in
  the unconfigured menu too, since the switches need no settings file.
- **Quit** quits; the login agent leaves the app quit until the next login.

Choosing any item closes the menu first, as a menu does (`MenuWindowRef`): a window-style
menu-bar extra otherwise stays open when the item opens one of the app's own windows.

The menu-bar glyph is an SF Symbol whose center is filled while a track plays
(`Glyph.playingSymbol`) and hollow otherwise (`Glyph.quietSymbol`), from
`MenuModel.playing`. The symbol stands in until the app has an icon of its own. An orange
dot is drawn over it whenever any row is orange or gray from an answer
(`HealthBoard.needsAttention`), so a tool that is not installed, or cannot judge, lights
it too, since a missing piece is worth a look; a row not yet asked does not. A first answer that would light the dot on a row not
already lit is held, and that tool is asked again 5 s later
(`HealthMonitor.recheckSeconds`); its next answer is the one shown, so a moment's busy
store never blinks the dot.
Each change of a row's light is written to the Mac's log under the subsystem
`local.listensmith.monitor`, so a dot that came and went can be read back with
`/usr/bin/log show --predicate 'subsystem == "local.listensmith.monitor"'`.
With no usable settings the dot always shows, since nothing can be watched. The menu
redraws every second while open, so the elapsed time counts on.

The current lyric line can follow the glyph in the menu bar, as one image in the menu
bar's own font. It is off by default and turned on in Settings. The line always takes
one fixed slot, `Glyph.lineMaxWidth` points wide and the font's line height tall, whatever
the line says, so the item never changes size between lines or tracks; a longer line is
cut with an ellipsis. It shows only for timed lyrics. While the track is held still the
slot opens with a pause symbol (`BarPlayState`), and then shows the line's words; while it
plays there is no symbol and the words start at the slot's left (a play symbol there was
tried and dropped). Three marks stand in where no words are current (`LyricMark`), each
centered in the whole slot, the same marks as the live page's: the
start mark, one note (`music.note`), from 0:00 until the first sung line, so a track just
begun never reads as ended (every wordless line before the first sung one folds into it,
`LyricsTiming.withIntro`); the gap mark, three notes a space apart (`music.note` three
times), on a wordless line after it; and the end mark, a filled square (`stop.fill`),
after the last. The core hands the bar and the box typed
content, a line or a mark, never a finished string, and the live layer draws every symbol
as an SF Symbol at the bar font's size, small scale, and light weight
(`Glyph.markConfiguration`). They were characters first, and characters borrowed from
different fonts drew at mismatched sizes beside the menu bar's text (one tiny, another
heavy), while regular-weight symbols drew as heavy as the characters had. Symbols and words
are drawn in one color, so the menu bar tints them together, and the whole slot is dimmed
while the track is paused (`Glyph.dimmedAlpha`). Each symbol carries an accessibility
description (placeholder words), so the item reads as, say, "playing, instrumental";
and untimed lyrics, no lyrics, lyrics still loading, or nothing playing leave the icon
alone. A line changes when its stamp comes, timed by one timer rather than the menu's
redraw. That timer has no slack (`RunLoopClock.tolerance(forInterval:repeats:)`: only
repeating timers may run late), and while a song's lines are followed
(`MonitorController.followingLyrics`) the app holds a latency-critical activity, since
macOS otherwise naps a menu-bar app with no window on screen and lets its timers run
seconds late. The activity ends when nothing is followed, and idle sleep stays allowed.
How late each line timer ran goes to the Mac's log:
`/usr/bin/log show --info --predicate 'subsystem == "local.listensmith.monitor" && category == "lyrics"'`.
On a Mac with a notch, macOS hides a menu-bar item that does not fit beside the
notch, so a long line can push the whole item, icon and all, out of sight: turn the line
off if the icon goes missing.

The two switches are kept in the app's own preferences (its UserDefaults domain, under its
bundle ID, `Layout.bundleID`), each under its `PreferenceKey`; a switch never set reads as
its default (`MonitorPreferences.defaults`: the bar line off, the menu lyrics on).
`settings.json` is not touched, so `install` never resets them.

## Personal data

Real listens, artists, titles, and paths never enter this folder: every one in a test,
fixture, or sample is invented, and the settings sample holds placeholders.

Nothing leaves the Mac by the Monitor. The app makes only these requests, all to
`relay_url`, which `install` writes as a loopback address: the relay's `/events` stream,
`/art/<key>` for the cover shown, and `/lyrics/<key>` for the track playing. All go
through ephemeral sessions with no URL cache (`URLSessionEventSource`, `CoverLoader` for
the cover, and `URLSessionFetcher` for the lyrics), so a cover and a song's lyrics are held
in memory only and never written under the app's caches folder. Each read stops at a byte
cap (`BoundedRead`): a cover at `CoverLoader.maxBytes`, the relay's own art cap, and the
lyrics at theirs, so an answer from wherever `relay_url` points cannot fill memory. It runs one local status
command per health row, the `status --json` of each tool, and reads their answers; what
each of those reads is in its own document. It keeps no history: the view, the cover, the
lyrics, and the answers last only while the app runs. The only thing it stores is the two
Settings switches, two booleans in its own preferences.

Copy puts the Mac's address on the general pasteboard: its `.local` name and the relay's
port, never a track. Other apps on the Mac can read the pasteboard, and Universal
Clipboard can carry it to nearby devices signed in to the same Apple Account when
Handoff is on.

The command line sends nothing over the network either: `build` and `install` run the
local Swift toolchain, git, codesign, and launchctl, and `status` asks launchctl and
codesign.

## signed_app and the scrobbler

The build, sign, and install steps are signed_app's, the same shared library the
relay uses ([`signed_app`](../signed_app/signed_app.md)), which imports swift_gate's
signing reader. `src/mon_libs.py` finds it as every other library is found: the folder
of that name at the repository root.

The scrobbler is the one piece the Monitor watches that does not ship here: it is the
apple-music-toolbox project's, and the Monitor only runs its `status --json`. No
scrobbler ships in this repository, and `install` never searches for one, since a
search above the clone could take a same-named script planted outside it, which the app
would then run every 60 seconds. If you run the scrobbler, pass its `scrobbler.py` to
`install --scrobbler`. Without it, `install` installs with no scrobbler and says so in
one line: listens can come from any client that writes the contract's records, so a
Mac without the scrobbler is set up, not broken, and the Monitor watches the relay, the
store, and linernotes, with no Scrobbler row.

## Commands

A refusal (a linked worktree, no signing identity, a signing setting inside a checkout,
an interpreter or dispatcher that cannot be named, a `--scrobbler` that is not a file, a
layout file the tool cannot trust) is one `ERROR:` line and exit 2; a build, sign, verify,
or launchd step that fails, or any other `OSError`, is one `ERROR:` line and exit 1, never
a traceback.

| Command | What it does | Exit |
| --- | --- | --- |
| `version` | prints the layout's version | 0, 2 refused |
| `build --out DIR [--sign]` | builds and assembles the bundle in `DIR`; with `--sign`, signs and verifies it | 0 built, 1 failed, 2 refused |
| `install [--scrobbler FILE]` | builds, signs, and verifies the app, swaps it into the data folder, writes its settings, loads its login agent, and waits for the app to run | 0 running, 1 failed or not confirmed running, 2 refused |
| `uninstall` | unloads the login agent and removes its plist; keeps the app and its settings | 0, 1 when launchd will not settle |
| `status [--session-check \| --json]` | the health report below | 0 healthy, 1 needs attention, 2 cannot judge or not installed |

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--out DIR` | `build` | yes | none | the folder to assemble `Listensmith Monitor.app` in; one already holding the bundle is refused, never overwritten |
| `--sign` | `build` | no | off | sign the bundle with the configured identity, then verify it strictly |
| `--scrobbler FILE` | `install` | no | none: no scrobbler, and no Scrobbler row | the scrobbler's `scrobbler.py`, whose status the Scrobbler row shows; pass it if you run the scrobbler, which does not ship here; refused unless it is a file, and written as an absolute path |
| `--session-check` | `status` | no | off | one line per problem, nothing when healthy or not installed, always exit 0 |
| `--json` | `status` | no | off | the health report as one JSON object, for a program; the same exit codes; not with `--session-check` |

### build

`swift build -c release` on the package under `app/`, with its scratch folder in the
data folder's `.scratch` folder, keyed on the package's path, so a build never writes into
the checkout or a shared temporary folder. The data folder, the scratch folder, and its
parent are each mode 0700, made by signed_app's `make_private`, which refuses a symbolic
link planted in place of any of them. SwiftPM is asked where it put the product rather
than the layout being assumed.

The bundle's `Info.plist` names the bundle ID, the display name, the executable, the
layout's version, and the macOS floor `app_bundle.MINIMUM_SYSTEM`, and sets three
things the app needs:

- `LSUIElement`, true: a menu-bar app, with no Dock icon and no app menu.
- `NSAppTransportSecurity` with `NSAllowsLocalNetworking`, true: the app reads the relay
  and its event stream over plain http on 127.0.0.1, and this allows loopback and local
  addresses only, never an arbitrary insecure load.
- `NSFileProviderDomainUsageDescription`: the reason the iCloud Drive prompt shows. A
  status check the app runs may read a music library kept in iCloud Drive, and macOS
  charges a child's file access to the app that ran it, so without this key the prompt
  names the Monitor and gives no reason. The text
  promises the checks only read; a status check that ever writes there must change it.

signed_app's `info_plist` also requires the Automation prompt text
(`NSAppleEventsUsageDescription`). The Monitor sends no Apple event, so macOS has no
reason to show it; its wording is a placeholder. The app ships with no icon.
`tests/golden/info_plist.xml` is the exact property list, checked in so any change shows.

### Signing

The identity is read from the signing setting `layout.json` names
(`~/.config/swift_gate/signing.toml`), the file and format swift_gate's `--sign` and the
scrobbler read, by swift_gate's own reader:

```toml
identity = "<codesign identity>"
```

The file must live outside every checkout; one inside a checkout, or none at all, is
refused with how to write it. The identity is never printed in full, and every line of
codesign's output passes through swift_gate's redaction before it is shown.

### install

1. Refuses an entry script in a linked git worktree: such a checkout is often removed once
   its work is done, and the agent should run from the repository's main checkout, which
   stays. A copy outside every repository may install.
2. Reads the signing identity, refusing as above.
3. Names the files the settings hold, refusing when one is missing: the interpreter
   `install` runs under (an absolute path, kept as launched and never resolved, since a
   virtual environment's interpreter is a link whose target lacks the environment), and
   the dispatcher `listensmith.py` in the folder above this one. Then the scrobbler's
   `scrobbler.py`: the file `--scrobbler` names, refused when it is not a file, and never
   one searched for (*signed_app and the scrobbler* says why). With none named, one line
   says the Monitor has no scrobbler and shows no Scrobbler row, and install goes on. Run
   `install` under the interpreter the app should run every status command with.
4. Removes the `.staging-<pid>/` folders an install whose process is gone left, then
   builds, signs, and verifies a new bundle in its own `.staging-<pid>/`, so a failed
   build leaves the running app, its agent, and its settings untouched.
5. Asks launchd about the agent. An unexpected answer is exit 1 before anything is
   replaced. A loaded agent is stopped with its plist kept.
6. Swaps the bundle in: the new one and the old one exchanged in one atomic step, then the
   staging folder, now holding the old one, deleted; an old app that cannot be deleted is
   a warning, since the new app is already in place.
7. Writes `settings.json` (below), mode 0600, in one atomic replace, only once the new
   app is in place, so a failed swap leaves the old app with its own settings.
8. Writes the agent's plist and loads it, confirmed by launchd's own read-back. The agent
   runs the installed app's executable from the data folder, logging to `out.log` and
   `err.log` in its `logs` folder, with `PATH` `/usr/bin:/bin`. It starts the app at load
   and at every login, and restarts it only after a crash or a failed exit
   (`launchd_agent.RESTART_AFTER_FAILURE`): Quit exits 0, so the app stays quit until the
   next login. It runs with `ProcessType` `Interactive`
   (`launchd_agent.PROCESS_TYPE_INTERACTIVE`), since a menu a person clicks must not be
   throttled as a background job.
9. Polls `launchctl print` until the app's process is running, waiting each of
   `mon_agent.RUNNING_WAITS_S` in turn, the last repeating, inside
   `mon_agent.RUNNING_DEADLINE_S`. An app never seen running is exit 1:
   `ERROR: <label> loaded; not confirmed running ...`, with the app's last exit or signal
   when the print gives one, and its error log.

A file-system failure on the way is one `ERROR:` line and exit 1. A failure after step 5
stopped an old agent (the swap, a settings write, or the load) adds "the Monitor is
stopped until the next login or a re-run of install" to that line. Installing starts the
app at once, so run the first install on a Mac while someone is at it.

### The settings

`settings.json`, at the `settings_file` path in `layout.json`, is what the app reads at
start, as `MonitorCore`'s `MonitorSettings` decodes it:

| Key | Value |
| --- | --- |
| `format` | `1` |
| `python` | the interpreter `install` ran under, which runs every status command |
| `listensmith` | the absolute path of `listensmith.py` |
| `scrobbler` | the absolute path of `scrobbler.py`; left out when `install` had none, and a null reads as left out |
| `relay_url` | the relay on loopback, `http://127.0.0.1:<port>/`, the port being the one the relay's own config names, else the contract's `relay_port` |

The `scrobbler` key became optional without a new `format`: a file that holds it reads
as it always did, and `install` writes the settings only once the new app is in place,
so no app that requires the key ever reads a file without it.

`install` reads the relay's port with the store's `store_config.relay_port`, the reader
every listensmith role shares, so a relay moved to another port by its own config is the
one the app reads. Every `install` rewrites the file whole, so an edit made by hand lasts
only until the next one: to follow a relay moved to another port, change the relay's
config and run `install` again. The file always holds the loopback form; the address a
tablet needs comes from the relay itself (*The app*). `samples/settings.json` is the
shape, with placeholders.

### uninstall

Unloads the agent and removes its plist once launchd confirms it gone; the app and its
settings stay, so a later `install` replaces them.

### status

Exit 2 "not installed" when the agent's plist is absent, asking nothing else. Otherwise,
"cannot judge" (exit 2) when launchctl gives an unexpected answer or codesign cannot run,
and "needs attention" (exit 1) for each of: the agent not loaded; the app missing; the app
failing `codesign --verify --strict`; the settings missing, unreadable (a symbolic link or
anything else not a regular file, or over `mon_status.SETTINGS_MAX_BYTES`), or refused
by the app's own checks or for a path that is not absolute; the settings naming an
interpreter or script that is no longer there, as after a checkout moved (settings that
name no scrobbler are fine, since `install` was given none); and an app that
is not running whose last exit code was not 0, or that a signal ended, since it never
started or keeps crashing. An app not running after exit 0, or not yet started, is
healthy: Quit keeps the app closed until the next login, as whoever quit it chose.

The process row comes from the same `launchctl print` that says the agent is loaded, read
by `launchd_agent.print_fields` (its `state`, `last exit code`, and
`last terminating signal`); a state other than `running` is shown as launchd prints it,
such as `not running` or `spawn scheduled`. That text is not a documented format, so a
print those fields cannot be read from shows the process as `unknown` and adds no reason,
never a "cannot judge" one: the print's exit code, which says the agent is loaded, stays
the documented signal. The output is the verdict line, one `- <kind>: <text>` line per
reason, then a table:

```text
listensmith monitor: HEALTHY (exit 0)

| Item | State |
| --- | --- |
| agent | loaded |
| process | running |
| app | signed |
| settings | ok |
| relay | http://127.0.0.1:47832/ |
```

`--session-check` is the session-start form: one line per reason,
`listensmith monitor: <kind> -- <text>; details: python listensmith.py monitor status`,
with the home folder written as `$HOME`, nothing when healthy or not installed, and
always exit 0; a layout file it cannot trust is one `session check failed` line, naming no
path. Every launchctl and codesign call it makes is clamped to one budget,
`store_report.SESSION_BUDGET_S`.

`--json` prints the same report as one JSON object, in the shape every listensmith role's
`status --json` prints (*The JSON form* in the store's `store.md`), with `tool`
`monitor`. `--json` with `--session-check` is refused (exit 2).

## Tests

`test_monitor.py` runs the entry point's tests and every suite under `tests/`, each named
for the module it is about, and fails when a suite yields fewer tests than its floor.
Every suite runs on signed_app's fake host (`_app_fixtures`): a temporary home, a fake
launchd, and fake swift, codesign, and git, so no test reaches the real launchd, the real
`~/Library`, or a signing identity. `parse_settings` has a property test that any bytes
give settings or a refusal, never a crash.

## The sample

`samples/README.md` is a hand check that touches nothing real: `status` on an empty,
temporary home, which is "not installed" and asks launchd nothing.
