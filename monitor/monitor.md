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
through `src/mon_layout.py`, which reads it with the kit's `mk_layout`; the Swift half
restates it as constants in `MonitorCore`'s `Layout`, and `LayoutTests` fails when the
two disagree. Its `token_file` key, the store's
write token that a lyrics nudge carries, is read only by the app; the Python suite holds it
equal to the store's own `store_token.token_path`, so the path has one source.

## The app

The app reads `settings.json` once, at start. Without it, or with a file it refuses (another
format, a path that is not absolute, a `relay_url` that is not an http address), the menu
shows what is missing or wrong and offers **Setup & Doctor…** so the user can validate
paths, run preflight checks, write `settings.json` atomically (mode 0600, refusing symlinks),
and connect in place without restarting. Otherwise the menu, opened from the menu-bar glyph,
shows from top to bottom:

- **SONG: what is playing.** Headed SONG in every state. The relay's event stream (`<relay_url>events`) gives the current
  view: the cover from `<relay_url>art/<key>` when the view says the relay has art, the
  title with a heart when favorited, the artist, "album · year", and a progress bar with
  the elapsed time, counted on from the view's arrival, and the length. Before the first
  view, while the stream is down, and while nothing plays, one line says which
  (`MenuText`): the section's empty message (`NowPlayingLine.isEmpty` and `whenEmpty`),
  which the kit's `MenuSection` draws under the heading. A dropped stream reconnects after each of `NowPlayingFeed.retryDelays` in
  turn, the last repeating; a stream silent past
  `URLSessionEventSource.idleTimeoutSeconds` (the relay sends a keepalive well inside it)
  counts as dropped; a line longer than `SSEParser.maxLineBytes` is dropped whole.
- **LYRICS.** Under the track, headed LYRICS like the health rows whenever the menu's
  lyrics are on: with no track, the same Nothing playing line SONG shows, both the kit's
  gray italic `MessageLine`, drawn by `MenuSection` as the section's empty message
  (`LyricsSection.isEmpty` and `whenEmpty`); while a track's lyrics load, the header alone,
  which is not the empty state, so the heading does not blink between tracks; else the relay's lyrics for it (`<relay_url>lyrics/<key>`,
  fetched once per track and saved nudge by `LyricsFeed`, `MenuModel.addingLyrics` laying
  them out). Timed
  lyrics sit in a box `LyricsBox.visibleRows` text rows tall, every line in it and the
  current one in semibold. The current line wraps to at most `LyricsBox.currentLineLimit`
  rows and every other line takes one (`LyricsBox.otherLineLimit`), each ending in an
  ellipsis past its cap, so the box never changes height and the menu holds still; the
  full text stays on the live page. As the song goes the box keeps
  the line before the current one at its top (`LyricsBox.topRow`), so the current line and
  the next follow in whole rows, timed by the same stamps the live page highlights
  (`LyricsTiming`). It opens on the start
  mark until the first sung line, a later wordless line shows the gap mark rather than an
  empty row, the outro after the last line shows it too, and the box ends on the end
  mark, current only while the relay says the track ended; each sits centered
  in its row, drawn as in the menu bar (`LyricMark`, below), and the current row's
  highlight falls on a mark as on a line. Scrolling the box by
  hand holds it where it was put; it glides back to the current line 4 s after the last
  hand scroll (`ScrollFollow.snapBackSeconds`, the live page's own rule). Lyrics without
  timing show their note over the whole text in a box of the same height, which does not
  follow; a track the relay has no lyrics for shows its note (`MenuText`). Under either
  comes one mark row, centered and drawn as the box's current row: the gap mark until the
  relay says the track ended, then the end mark, redrawn when the relay's `ended` flips.
  Neither adds a slot to the menu bar, whose line stays icon-only for them. The
  section is hidden while the lyrics load, when the relay does not answer or answers
  something unusable, and when switched off in Settings; a failed fetch is tried again
  only on the next track. When the section goes away or gets shorter, the menu shrinks to
  fit, its top edge staying under the menu bar (the kit's `menuBarWindow()`): a
  window-style menu-bar extra grows on its own but never shrinks.
- **Lyrics timing.** Under the lyrics, while the track shown has timed lyrics and the
  "Show lyrics timing controls" switch is on (on by default), one row nudges when they show:
  the label, the track's
  saved nudge as signed seconds with two decimals (`+0.50 s`, `-0.25 s`, `0.00 s`,
  `NudgeText`), and Earlier, Later, and Reset, which VoiceOver reads as "Lyrics earlier",
  "Lyrics later", and "Reset lyrics timing". Clicking one does not close the menu, so a
  nudge can be judged by ear and tried again. Each click posts the step's word to the
  relay's `/1/lyrics-offset` (`LyricsNudger`): the key the menu shows and `earlier`,
  `later`, or `reset`, at the relay's loopback origin, `http://127.0.0.1:<port>` with
  `relay_url`'s port (`MonitorSettings.lyricsOffsetURL`). A `relay_url` naming no port
  gives no such address, and the buttons then quietly do nothing: a scheme's default port
  is left out of `Host`, which the relay refuses, and `install` always writes one. Each
  post carries the store's write token, read afresh from `~/.config/listensmith/token`
  (`token_file`) and refused, as the store refuses it, unless it is a regular file of the
  user's own, mode 600, holding 64 lowercase hex characters (`TokenFile`). The relay owns
  the step's size and the saved table, and its lyrics come already shifted; the Monitor
  never moves a stamp. After the relay's 200 the row shows the nudge it answered and the
  lyrics are fetched afresh; when clicks overlap, only the newest post's answer counts,
  whatever order the answers arrive in. A `now` view whose `lyrics_offset_ms` changed for
  the same track fetches them afresh too (a missing field reads as 0). A failed step (no token, a refusal, no answer) leaves the lyrics and the
  nudge as they were and shows nothing louder than the health rows.
- **HEALTH.** One row per tool, in `Tool`'s order: the scrobbler, the relay, the store,
  and linernotes. The Scrobbler row shows only when the settings name a scrobbler: with
  none, the app runs no scrobbler status command and has no row for it, so it never
  lights the dot (`MonitorSettings.statusCommands`). Each row runs that tool's
  `status --json` under the settings' interpreter (`MonitorSettings.statusCommand`) and
  shows the answer's summary beside a dot: green for exit 0, orange for exit 1, gray for
  exit 2 or for an answer the app cannot use (a command that failed to start, printed
  something that is not a `status --json` answer for that tool, or whose exit code disagrees
  with its answer), and the kit's gray dash while a row has not answered yet or has
  only been slow (`Light`; *A slow check*, below). Every row is asked at start, every
  `HealthMonitor.intervalSeconds` after, whenever the menu or the status window opens, and
  on the window's Refresh; a tool still being asked is not asked again. Each row is the
  kit's `ProblemRow`, its light drawn as the kit's (`Light.kitLight`), with its reason in full
  and an Acknowledge button when something is wrong (*Acknowledging a row*, below); VoiceOver reads the dot's light by name, and hovering shows
  why a row has no usable answer and whether it is slow (`HealthRow.help`), else its
  summary.
- **The items.** Each starts with a plain SF Symbol in a column the health dots share,
  so a dot sits under an icon (`MenuItemKind`, `LeadingColumn`). Dividers set apart four
  groups (`MenuItemKind.groups`): the page's two actions, then **Liner Notes Review…** and
  **Edit Store Plays…**, then **Show Full Status…**, **Setup & Doctor…**, and **Settings…**,
  then **Quit**. An item with a Command-key shortcut (⌘O, ⌘S, ⌘,, and ⌘Q) shows it last on
  its row, turning white under the highlight as the rest of the row does.
- **Liner Notes Review…** opens one window (`LinernotesReviewWindowController`) showing the
  pending `linernotes review --json` queue (unsure artists, missed covers, albums, and songs
  with a search filter, MusicBrainz web links, and one-click Select Match, Skip, and
  cover-image actions) plus a Manual Override tab replacing `linernotes override` and
  manual `overrides.toml` editing.
- **Edit Store Plays…** opens one window (`StorePlayEditWindowController`) listing recent
  plays (`store correct --recent --json`) and corrections (`store correct --list --json`),
  with validated controls to amend play metadata, ignore a play, or undo active corrections.
- **Setup & Doctor…** opens one window (`SetupDoctorWindowController`) with guided fields
  for Python, `listensmith.py`, optional `scrobbler.py`, and `relay_url`, live preflight
  Doctor checks, atomic `settings.json` persistence, and immediate hot-reload.
- **Open Live Page** opens `relay_url` in a native macOS Dock window (`WKWebView`, with
  Reload and Open in Browser toolbar buttons); **Recap…** and **Open Studio** also open
  as native Dock windows.
- **Copy Live Page Link** puts the page's address for a tablet on the
  pasteboard: the first `page` row of the relay's own status answer that is not a
  loopback address (`HealthBoard.relayPageAddress`), which the relay derives from its
  config's port and `.local` name. Before the relay answers, or when its answer lists no
  page, it falls back to `relay_url` with a loopback host swapped for the Mac's Bonjour
  name (`TabletAddress`). When the relay lists loopback pages only (`relay install
  --bind 127.0.0.1`, which keeps it to this Mac), no tablet can reach the page, so the
  item is disabled. The address carries no query string.
- **Show Full Status…** opens one window (`StatusWindowController`) with a section per
  tool: its verdict, every row and reason of its answer, or why there is no usable answer,
  and a Refresh button that asks every tool again.
- **Settings…** opens one window (`SettingsWindowController`) via **Settings…** or ⌘,:
  under a LYRICS heading, the lyrics switches (the kit's `SwitchRow`) — the lyric line in
  the menu bar, the lyrics section in the menu, the lyrics timing controls row, the
  floating lyrics strip, auto-fetch lyrics, online liner-notes lookup, and podcast
  transcript mode when installed (each flip takes effect at once); then under a LISTENSMITH
  heading, **Global hotkeys** (on by default, registering all five system-wide shortcuts
  below and unregistering them when off) and **Start at login**, driven by
  launchd's override table (`LaunchdOverrides`, read at start and when the menu opens) and
  toggled through `monitor enable|disable` (`LoginToggle`, under the kit's
  `agentSwitchLimitSeconds`), quitting once switching it off
  succeeds. Settings… shows in the unconfigured menu too: the preference switches work as
  before, while Start at login draws disabled.
- **Global hotkeys.** When **Global hotkeys** is on (the default), the app registers five
  system-wide shortcuts through macOS Carbon `RegisterEventHotKey` (`CarbonHotkeyRegistrar`,
  requiring no Accessibility or Input Monitoring permission): Lyrics Earlier (`⌃⌥⌘[`),
  Lyrics Later (`⌃⌥⌘]`), Lyrics Reset (`⌃⌥⌘\`), toggle the menu-bar lyric line (`⌃⌥⌘L`),
  and Open Live Page (`⌃⌥⌘O`). Earlier, Later, and Reset still work when "Show lyrics
  timing controls" is off, as long as Global hotkeys is on and a timed-lyrics track is
  shown. Turning Global hotkeys off unregisters all five immediately.
- **Quit** quits; the login agent leaves the app quit until the next login.

Choosing any item, the Lyrics timing buttons apart, closes the menu first, as
a menu does (the kit's `closeMenu`): a window-style menu-bar extra otherwise stays open
when the item opens one of the app's own windows.

The menu is drawn in the menu-bar kit's frame, as every kit tray's is: its width, the gaps
between its parts, and each section's divider and heading (`MenuStack`, `MenuSection`,
`MenuGroup`) are the kit's (`../menubar_kit/menubar_kit.md`). Every section says
what it shows when empty, as the kit requires: SONG and LYRICS
their line, as above, and HEALTH is left out (`ReadyMenu.healthWhenEmpty`, `.hide`), since
an empty HEALTH heading would say nothing a row would not. The Monitor's
own five-state light has no `finding`: nothing it watches is a finding. The rows the kit has no kind for, the track, the lyrics, and the Lyrics timing row, take
a menu item's inset themselves: 10 at the sides and 4 above and below; the unconfigured
row is the kit's `MessageLine`.

The menu-bar glyph is the family's menu-bar mark, a hammer crossed with a guitar head,
drawn in code by `MenuMark` as a template image (no image file ships); when no track plays
(`MenuModel.playing`), only the guitar dims (`MenuMark.quietGuitarAlpha`). Its scale is
derived from the tilted tools' own outlines (`MenuMark.inkExtent`), so the ink's larger
dimension spans `MenuMark.inkFill` of the image, centered, as the neighboring menu-bar icons
fill theirs. An
orange dot is drawn over it whenever any row is orange or gray from an answer and not
acknowledged (`HealthBoard.needsAttention`), so a tool that is not installed, or cannot judge, lights
it too, since a missing piece is worth a look; a row not yet asked, or only slow, does not.
A first answer with a problem its row did not already show, or one that got worse, is held,
and that tool is asked again 5 s later (`HealthMonitor.recheckSeconds`); its next answer is
the one shown, so a moment's busy store never blinks the dot, not even beside an acknowledged
failure.
The recheck is for an answer that was bad: a slow check is not one, so it never asks for it.

**A slow check.** A command that outlives `StatusCommands.timeoutSeconds` (60 s, above the
tools' own `JSON_BUDGET_S`), or that answers exit 75 (it only ran out of time), says nothing
about its tool, so the row keeps its last answer, good or bad, with its light, as the kit's
`Patience` holds it: a held failure keeps its color and its dot. The row says when that
answer came (`healthy, as of 9:00 AM`), as the status window does beside the verdict, and its
hover text and that window say it is slow. A row with no answer to keep reads `waiting to answer`, with the kit's `waiting` light and no dot. After an hour awake with no
answer (`defaultPatienceSeconds`; the count stops while the Mac sleeps) the row turns orange,
`no answer for 1 h`, and lights the dot. A failure it last gave keeps its words, first in the
row (`queue is stuck, no answer for 1 h`) and at the end of its hover text, since nothing says
it was fixed. If the 5 s recheck of a bad answer is itself slow,
the bad answer is the last one, so it is shown.

An older tool's answer, whose exit codes stop at 2, reads as it always has. An older Monitor
reads exit 75 as an answer it cannot use: a gray row that also lights the dot, as any gray
answer does, until it is reinstalled. An older Monitor, or an older relay, also stops a status
command at 20 s, while the tools may now take their whole `JSON_BUDGET_S`, so on a busy
machine it can miss an answer the tool was about to give. Update the Monitor, the relay, and
the tools together.

**Acknowledging a row.** A row with something wrong says its first failure and how many more
there are (`the server agent is missing, and 2 more`); hovering over it says them all.
**Acknowledge** on it keeps it in place, drawn quiet with **Undo**, and off the dot; the status
window still shows it as it is. **Acknowledge all** stands under HEALTH once two rows need a
look. What is kept is each failure the tool named (`HealthProblems`), not the row, so one
failure ending leaves another quiet, and a new one beside it lights the dot again. The row then
says the new one: a failure already acknowledged is never told in front of one that is not.

- A failure is known by its reason's `cause`, or by its text without ages and durations
  (the kit's `Cause.steady`) when the tool gives none. `linernotes` gives one where its text
  moves by itself: a watch pass that fails every minute. The store gives one for an old export,
  since a second stale spell reads as the first did.
- A reason can speak for several failures, each named in its `causes`: `linernotes` names every
  failed lookup behind its count, due or not. The row tells them as one, and it is quiet only
  while every one of them is acknowledged, so lookups coming due in turn bring nothing back and
  a new one does. Those in the answer's `standing` list need nothing now, and have not
  recovered. An older answer without the lists reads by its one `cause`.
- It returns when it is a new failure, or when it recovers and then fails again. A tool that
  answered 0 or 1, with every check made, says what recovered. One that could not judge, ran
  out of time on part, or skipped checks for another reason (`partial` on a reason, as when
  its cache cannot be read) says only that it is no longer silent.
- A tool overdue is one failure until it next answers, and a slow check is none.

Acknowledgments live in the app's own defaults and change no tool's records. The Monitor has no
button for two standing failures, which Acknowledge covers. Artists only
`linernotes bulk --retry-failed` can retry: that run also walks the whole albums folder and
fetches everything not yet held, which can take hours. Store conflicts: no tool settles one yet.

Each change of a row's light is written to the Mac's log under the subsystem
`local.listensmith.monitor`, so a dot that came and went can be read back with
`/usr/bin/log show --predicate 'subsystem == "local.listensmith.monitor"'`.
With no usable settings the dot always shows, since nothing can be watched. The dot is
the kit's (`BarLabelDrawing.tintAndDot`, through `MenuModel.barDot`), drawn as every
tray's. VoiceOver reads the item as the app's name, then the lyric line when the bar shows
one, then, while the dot shows, the kit's words for it, as in "Listensmith Monitor:
playing, instrumental, alert" (`MenuModel.spokenLabel`, with
`BarSpeech.words(for:)`); the kit's `BarLabelImage` sets that on the label itself. The
menu redraws every second while open, so the elapsed time counts on.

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
times), on a wordless line after it and through the instrumental outro after the last
line (an outro stamp at the last line's start plus the median gap between line starts,
or a fixed lead, `LyricsTiming.outroGapFallbackMs`, when there are fewer than two lines or
the median is zero or less, so the last line is always current at its own moment,
`LyricsTiming.outroGapMs`); and the end mark, a final barline (a thin bar, a gap, and a
thick bar, `FinalBarline`), only while the relay's view says `ended`. The lyrics never
decide the end, whatever the position: the relay does, from the player alone, and a view
from an older relay, without the key, never ends. The view the relay pushes as `ended`
flips redraws the bar and the box like any other, so the end mark needs no timer of its
own. The core hands the bar and the box typed
content, a line or a mark, never a finished string, and the live layer draws every symbol
as an SF Symbol at the bar font's size, small scale, and light weight
(`Glyph.markConfiguration`), and the barline as a shape of its own as tall as the note
symbol's ink (`Glyph.inkSpan`, measured, since the symbol's frame pads its ink above and
below), since many fonts lack the barline character. They were characters first, and characters borrowed from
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

The four switches are kept in the app's own preferences (its UserDefaults domain, under its
bundle ID, `Layout.bundleID`), each under its `PreferenceKey`; a switch never set reads as
its default (`MonitorPreferences.defaults`: the bar line off, the menu lyrics on, the lyrics
timing controls on, and global hotkeys on). `settings.json` is not touched, so `install`
never resets them.

## Personal data

Real listens, artists, titles, and paths never enter this folder: every one in a test,
fixture, or sample is invented, and the settings sample holds placeholders.

Nothing leaves the Mac by the Monitor. The app makes only these requests, all to
`relay_url`, which `install` writes as a loopback address: the relay's `/events` stream,
`/art/<key>` for the cover shown, and `/lyrics/<key>` for the track playing; and one more,
always to `127.0.0.1` on `relay_url`'s port, the Lyrics timing row's `POST
/1/lyrics-offset`, carrying the store's write token, so the token goes only to this Mac's
own loopback. All go
through ephemeral sessions with no URL cache (`URLSessionEventSource`, `CoverLoader` for
the cover, `URLSessionFetcher` for the lyrics, and `URLSessionPoster` for a nudge), so a
cover and a song's lyrics are held in memory only and never written under the app's
caches folder. Each read stops at a byte cap (`BoundedRead`): a cover at
`CoverLoader.maxBytes`, the relay's own art cap, the lyrics at theirs, and a nudge's answer
at `LyricsNudger.maxBytes`, so an answer from wherever `relay_url` points cannot fill
memory. The token is read from its file on each click (`TokenFileReader`) and held no
longer than the request. It runs one local status
command per health row, the `status --json` of each tool, and reads their answers; what
each of those reads is in its own document. It keeps no history: the view, the cover, the
lyrics, and the answers last only while the app runs. The only thing it stores is the four
Settings switches, four booleans in its own preferences.

Copy puts the Mac's address on the general pasteboard: its `.local` name and the relay's
port, never a track. Other apps on the Mac can read the pasteboard, and Universal
Clipboard can carry it to nearby devices signed in to the same Apple Account when
Handoff is on.

The command line sends nothing over the network either: `build` and `install` run the
local Swift toolchain, git, codesign, and launchctl, and `status` asks launchctl and
codesign.

## The kit and the scrobbler

The layout reader, the build, sign, and install steps, the agent and app checks, and the
Swift seams are the menu-bar kit's ([`menubar_kit`](../menubar_kit/menubar_kit.md)); the
kit's steps are signed_app's, the same shared library the relay uses
([`signed_app`](../signed_app/signed_app.md)), which imports swift_gate's signing reader.
`src/mon_libs.py` finds the kit as every other library is found: the folder of that name
at the repository root, where the kit finds signed_app too.

The scrobbler is the one piece the Monitor watches that does not ship here, and the
Monitor only runs its `status --json`. No scrobbler ships in this repository, and
`install` never searches for one, since a search above the clone could take a same-named
script planted outside it, which the app would then run every 60 seconds. If you run the
scrobbler, pass its `scrobbler.py` to `install --scrobbler`. Without it, `install`
installs with no scrobbler and says so in one line: listens can come from any client
that writes the contract's records, so a Mac without the scrobbler is set up, not
broken, and the Monitor watches the relay, the store, and linernotes, with no Scrobbler
row.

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
| `install [--scrobbler FILE]` | builds, signs, and verifies the app, swaps it into `~/Applications`, writes its settings in the data folder, loads its login agent, waits for the app to run, and retires any earlier copy left in the data folder | 0 running, 1 failed or not confirmed running, 2 refused |
| `uninstall` | unloads the login agent and removes its plist; keeps the app in `~/Applications` and its settings in the data folder | 0, 1 when launchd will not settle |
| `enable` | enables the login agent and starts the app if loaded and stopped (run by Settings' Start at login) | 0 switched, 2 could not |
| `disable` | disables the login agent while keeping it loaded until quit (run by Settings' Start at login) | 0 switched, 2 could not |
| `status [--session-check \| --json]` | the health report below | 0 healthy or off, 1 needs attention, 2 cannot judge or not installed, 75 only ran out of time |
| `doctor [--json]` | runs the same preflight checks as the app's Setup & Doctor window against `settings.json` | 0 no failures, 1 any failure |
| `configure [--python PATH] [--listensmith PATH] [--scrobbler PATH \| --clear-scrobbler] [--relay-url URL]` | merges supplied fields with `settings.json`, validates with Doctor checks, and writes atomically (mode 0600) without rebuilding the app | 0 saved, 2 refused |
| `ack (--list \| --tool TOOL \| --all) [--json]` | lists or records active health-problem causes in `~/.local/share/listensmith/monitor/acks.json` | 0 ok, 1 tool status failed, 2 refused |
| `unack (--tool TOOL \| --all)` | clears one or all acknowledgments from `~/.local/share/listensmith/monitor/acks.json` | 0 cleared, 2 refused |

| Option | Command | Required | Default | Meaning |
| --- | --- | --- | --- | --- |
| `--out DIR` | `build` | yes | none | the folder to assemble `Listensmith Monitor.app` in; one already holding the bundle is refused, never overwritten |
| `--sign` | `build` | no | off | sign the bundle with the configured identity, then verify it strictly |
| `--scrobbler FILE` | `install` | no | none: no scrobbler, and no Scrobbler row | the scrobbler's `scrobbler.py`, whose status the Scrobbler row shows; pass it if you run the scrobbler, which does not ship here; refused unless it is a file, and written as an absolute path |
| `--session-check` | `status` | no | off | one line per problem, nothing when healthy or not installed, always exit 0 |
| `--json` | `status`, `doctor`, `ack` | no | off | print output as one JSON object, for a program; not with `--session-check` on `status` |
| `--python PATH` | `configure` | no | existing value | absolute path to the Python interpreter |
| `--listensmith PATH` | `configure` | no | existing value | absolute path to `listensmith.py` |
| `--scrobbler PATH` | `configure` | no | existing value | absolute path to `scrobbler.py`; not with `--clear-scrobbler` |
| `--clear-scrobbler` | `configure` | no | off | remove the optional `scrobbler` key from `settings.json`; not with `--scrobbler` |
| `--relay-url URL` | `configure` | no | existing value or default loopback URL | base `http` or `https` URL of the local relay |
| `--list` | `ack` | one of `--list`, `--tool`, `--all` | off | print currently acknowledged tools and their problem causes |
| `--tool TOOL` | `ack`, `unack` | one of `--list` (`ack`), `--tool`, `--all` | none | target one watched tool (`scrobbler`, `apple-music`, `relay`, `store`, `linernotes`, `spotify`, or `podcasts`) |
| `--all` | `ack`, `unack` | one of `--list` (`ack`), `--tool`, `--all` | off | target all configured tools (`ack`) or clear every acknowledgment (`unack`) |

### build

`swift build -c release` on the package under `app/`, with its scratch folder in the
data folder's `.scratch` folder, keyed on the package's path, so a build never writes into
the checkout or a shared temporary folder. The data folder, the scratch folder, and its
parent are each mode 0700, made by the kit's `make_private`, which refuses a symbolic
link planted in place of any of them. SwiftPM is asked where it put the product rather
than the layout being assumed.

The bundle's `Info.plist` names the bundle ID, the display name, the executable, the
layout's version, and the macOS floor `app_bundle.MINIMUM_SYSTEM`, and sets three
things the app needs, besides `CFBundleIconFile` (below):

- `LSUIElement`, true: a menu-bar app, with no Dock icon and no app menu.
- `NSAppTransportSecurity` with `NSAllowsLocalNetworking`, true: the app reads the relay
  and its event stream over plain http on 127.0.0.1, and this allows loopback and local
  addresses only, never an arbitrary insecure load.
- `NSFileProviderDomainUsageDescription`: the reason the iCloud Drive prompt shows. A
  status check the app runs may read a music library kept in iCloud Drive, and macOS
  charges a child's file access to the app that ran it, so without this key the prompt
  names the Monitor and gives no reason. The text
  promises the checks only read; a status check that ever writes there must change it.

The kit's `info_plist`, through `mon_bundle.OPTIONS`, also carries the Automation prompt
text (`NSAppleEventsUsageDescription`). The Monitor sends no Apple event, so macOS has no
reason to show it; its wording is a placeholder.

The bundle also holds the app icon, `AppIcon.icns` in its `Resources` folder, named by
`CFBundleIconFile`. `build` makes it from the committed drawings in `icon/`
(`app-icon.svg`, with `app-icon-small.svg` for the smallest sizes) through signed_app's
`app_icon`, in the private scratch folder, never the output folder. That step runs
Inkscape, `sips`, and `iconutil`, so Inkscape is a prerequisite
(found through `$INKSCAPE`, then on `PATH`, then as the macOS app); a missing or failing tool is a build
failure naming it.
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

A signed build's `--out` folder is made mode 0700 when missing, and a folder that is not
the user's own, or is open to others, is refused before anything compiles (the kit's
rule).

### install

1. Names the files the settings hold, refusing when one is missing: the interpreter
   `install` runs under (an absolute path, kept as launched and never resolved, since a
   virtual environment's interpreter is a link whose target lacks the environment), and
   the dispatcher `listensmith.py` in the folder above this one. Then the scrobbler's
   `scrobbler.py`: the file `--scrobbler` names, refused when it is not a file, and never
   one searched for (*The kit and the scrobbler* says why). With none named, one line
   says the Monitor has no scrobbler and shows no Scrobbler row, and install goes on. Run
   `install` under the interpreter the app should run every status command with.
2. Refuses an entry script in a linked git worktree: such a checkout is often removed once
   its work is done, and the agent should run from the repository's main checkout, which
   stays. A copy outside every repository may install.
3. Reads the signing identity, refusing as above.
4. Refuses a symbolic link in the settings file's place, before anything is built.
5. Removes the `.staging-<pid>/` folders an install whose process is gone left, then
   builds, signs, and verifies a new bundle in its own `.staging-<pid>/`, so a failed
   build leaves the running app, its agent, and its settings untouched.
6. Writes the agent's plist, then asks launchd about the agent: an unexpected answer is
   exit 1 before the app is stopped or replaced, and a loaded agent is stopped with the new plist in
   place. The agent runs the installed app's executable from the data folder, logging to
   `out.log` and `err.log` in its `logs` folder, with `PATH` `/usr/bin:/bin`. It starts
   the app at load and at every login, and restarts it only after a crash or a failed
   exit (`launchd_agent.RESTART_AFTER_FAILURE`): Quit exits 0, so the app stays quit until
   the next login. It names its own app (`AssociatedBundleIdentifiers`, the layout's
   `bundle_id`, written by menubar_kit), so Login Items lists it under the app's row. It runs with `ProcessType` `Interactive`
   (`launchd_agent.PROCESS_TYPE_INTERACTIVE`), since a menu a person clicks must not be
   throttled as a background job.
7. Swaps the bundle into `~/Applications` (`app_dir` in `layout.json`) and registers it
   with LaunchServices: the new one and the old one exchanged in one atomic step, then the
   staging folder in the data folder, now holding the old one, deleted; an old app that
   cannot be deleted is a warning, since the new app is already in place. Everything else
   (`settings.json`, logs, and build scratch) stays in the data folder.
8. Writes `settings.json` (below), mode 0600, in one atomic replace, only once the new
   app is in place, so a failed swap leaves the old app with its own settings. Then loads
   the agent, confirmed by launchd's own read-back.
9. Polls `launchctl print` until the app's process is running, waiting each of
   `mk_agent.RUNNING_WAITS_S` in turn, the last repeating, inside
   `mk_agent.RUNNING_DEADLINE_S`. An app never seen running is exit 1:
   `ERROR: <label> loaded; not confirmed running ...`, with the app's last exit or signal
   when the print gives one, and its error log. An app that runs under a launch
   constraint keyed on its cdhash, as an ad-hoc signature leaves it, adds one `WARNING:`
   line saying the next rebuild may not launch. Once the app is confirmed running,
   `install` retires any earlier copy left in the data folder once no LaunchAgent plist
   names it (`app_location.retire_legacy`); if an earlier copy remains, `status` reports
   it as a needs-attention reason.

A file-system failure on the way is one `ERROR:` line and exit 1. A failure after step 6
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

### enable and disable

Run by the app itself from Settings' **Start at login**, or by hand. Both go through the
kit's `mk_switch.switch_own`: `disable` writes launchd's disabled override while keeping
the agent loaded (since the app runs it on itself and quits once it succeeds), and
`enable` clears the override and starts a loaded but stopped app. Each prints one outcome
line on stdout (`listensmith monitor: switched on|off`, exit 0, or
`listensmith monitor: could not switch on|off: <reason>` with an `ERROR:` line on stderr,
exit 2).

### status

Checks launchd's disabled override first (`mk_status.check_switch`): an agent switched off
with `disable` is reported as `off (switched off)` (exit 0, verdict `off`, no reasons, and
no session lines), ahead of every other check. Otherwise, exit 2 "not installed" when the
agent's plist is absent, asking nothing else. Otherwise,
"cannot judge" (exit 2) when launchctl gives an unexpected answer or codesign cannot start,
and "needs attention" (exit 1) for each of: the agent
not loaded; the app missing; the app failing `codesign --verify --strict`; the settings
missing, unreadable (a symbolic link or anything else not a regular file, or over
`mon_status.SETTINGS_MAX_BYTES`), or refused by the app's own checks or for a path that is
not absolute; the settings naming an interpreter or script that is no longer there, as
after a checkout moved (settings that name no scrobbler are fine, since `install` was given
none); and an app that is not running whose last exit code was not 0, or that a signal
ended, since it never started or keeps crashing. An app not running after exit 0, or not
yet started, is healthy: Quit keeps the app closed until the next login, as whoever quit it
chose.

A launchctl call or a codesign check that only ran out of time
(`mk_status.VERIFY_TIMEOUT_S`) cannot be judged either, and is marked as late: when nothing
else is wrong the exit is 75, and any other reason decides the code without it. An absent
agent whose switch was read late counts as late too, since it may be switched off.

The process row comes from the same `launchctl print` that says the agent is loaded, read
by `launchd_agent.print_fields` (its `state`, `last exit code`, and
`last terminating signal`); a state other than `running` is shown as launchd prints it,
such as `not running` or `spawn scheduled`. That text is not a documented format, so a
print those fields cannot be read from shows the process as `unknown` and adds no reason,
never a "cannot judge" one: the print's exit code, which says the agent is loaded, stays
the documented signal.

The launch-constraint row names the key launchd's launch constraint on the app is checked
by, from the same print: `none`, `cdhash` (an ad-hoc signature: the next rebuild may not
launch), `signing-identity`, or `other`. It is information, never a reason.

The output is the verdict line, one `- <kind>: <text>` line per reason, then a table:

```text
listensmith monitor: HEALTHY (exit 0)

| Item | State |
| --- | --- |
| agent | loaded |
| process | running |
| launch constraint | signing-identity |
| app | signed |
| settings | ok |
| relay | http://127.0.0.1:47832/ |
```

`--session-check` is the session-start form: one line per reason,
`listensmith monitor: <kind> -- <text>; details: python listensmith.py monitor status`,
with the home folder written as `$HOME`, nothing when healthy or not installed, and
always exit 0; a layout file it cannot trust is one `session check failed` line, naming no
path. Every launchctl and codesign call it makes is clamped to one budget,
`store_report.SESSION_BUDGET_S`, and each launchctl call to launchd_agent's shorter
`SESSION_CALL_TIMEOUT_S` besides.

`--json` prints the same report as one JSON object, in the shape every listensmith role's
`status --json` prints (*The JSON form* in the store's `store.md`), with `tool`
`monitor`. `--json` with `--session-check` is refused (exit 2). Its calls share one budget,
`store_report.JSON_BUDGET_S` (48 s), under the 60 s the relay gives a status command. Each of
its two launchctl calls takes at most `store_report.BUDGETED_CALL_TIMEOUT_S` (10 s), so even
with both hung codesign keeps 28 s, and a broken signature is still found.

### doctor and configure

`doctor` runs the same preflight checks as the app's **Setup & Doctor…** window: it verifies
that `settings.json` is not a symbolic link, exists, and is valid format-1 JSON, and checks
`python`, `listensmith`, optional `scrobbler`, and `relay_url` (warning when `relay_url`
omits an explicit port, which disables lyrics timing nudges). `--json` prints
`{"ok": <bool>, "checks": [{"name", "status", "message"}, ...]}`; exit is `0` when no check
fails and `1` otherwise.

`configure` merges supplied options (`--python`, `--listensmith`, `--scrobbler`,
`--clear-scrobbler`, `--relay-url`) with existing `settings.json` when present (refusing a
symlink or corrupt JSON), validates with the same preflight checks, and writes `settings.json`
atomically (mode `0600`) without rebuilding `Listensmith Monitor.app`.

### ack and unack

`ack` and `unack` manage shared health-problem acknowledgments stored at
`~/.local/share/listensmith/monitor/acks.json` (mode `0600`, atomic replace, refusing symlinks):

```json
{
  "format": 1,
  "acks": {
    "relay": ["agent-missing"]
  }
}
```

Valid tool keys are `scrobbler`, `apple-music`, `relay`, `store`, `linernotes`, `spotify`, and `podcasts`. Each value is the sorted
array of deduplicated causes extracted from the tool's `status --json` report using the same
rules as `MonitorCore`'s `HealthProblems` and `Cause.steady` (`causes`, then `cause`, then
age-stripped reason text, falling back to age-stripped `summary`). Legacy string-valued entries
joined by `"; "` remain readable for backward compatibility. Healthy (`exit 0`) and timed-out
(`exit 75`) tools have no problem to acknowledge.

## Tests

`test_monitor.py` runs the entry point's tests and every suite under `tests/`, each named
for the module it is about, and fails when a suite yields fewer tests than its floor.
Every suite runs on signed_app's fake host (`_app_fixtures`): a temporary home, a fake
launchd, and fake swift, codesign, and git, so no test reaches the real launchd, the real
`~/Library`, or a signing identity. The kit's own suites hold the generic checks; these
hold what is the Monitor's. `parse_settings` has a property test that any bytes
give settings or a refusal, never a crash.

## The sample

`samples/README.md` is a hand check that touches nothing real: `status` on an empty,
temporary home, which is "not installed" when the agent is not switched off.
