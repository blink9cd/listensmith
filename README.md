# listensmith

A local listen log, a now-playing relay, and a synced-lyrics page, built around one record
format: ListenBrainz JSON with optional `ls_` fields. Everything runs locally on your own
Mac or Windows PC. There is no account, and nothing is sent to the hosted ListenBrainz
service.

The project is a family of parts that share that format, the contract. Each role in the
table below has its own command; the contract and the live page are the pieces the roles
share and serve:

| Part | Folder | What it does | Its reference |
| --- | --- | --- | --- |
| `contract` | `contract/` | The schemas, the shared defaults, and a checker for one record file | [contract/contract.md](contract/contract.md) |
| `store` | `store/` | The listen log: a SQLite store with a ListenBrainz-style endpoint on `127.0.0.1`, imports, corrections, and a daily export | [store/store.md](store/store.md) |
| `relay` | `relay/` | Takes now-playing records, reads the playing file's lyrics and art, and pushes what to show to every live page over server-sent events | [relay/relay.md](relay/relay.md) |
| `live` | `live/` | The page the relay serves to a tablet or a browser: 1 to 4 tiles choosing from Cover, Lyrics, Artist, Album, Song, Track facts, Artist and album, Lyrics over cover, Recent wall, History, and Status | [live/live.md](live/live.md) |
| `linernotes` | `linernotes/` | Finds and keeps artist summaries and photos, album and song notes, and covers for streamed songs, from open sources | [linernotes/linernotes.md](linernotes/linernotes.md) |
| `monitor` | `monitor/` | A menu-bar app, Listensmith Monitor: what is playing and its lyrics (with timing nudge and global hotkeys), each role's health, and native Dock windows for Live, Recap, and Studio | [monitor/monitor.md](monitor/monitor.md) |
| `recap` | `recap/` | Year-in-review and date-range listening analysis (Markdown, JSON, and offline HTML) | [recap/recap.md](recap/recap.md) |
| `import` | `importers/` | Historical listen importers for Spotify Extended History, Last.fm, Apple Music Privacy Export, and Google Takeout YouTube Music | [importers/importers.md](importers/importers.md) |
| `insights` | `insights/` | Smart undoable metadata cleanup and offline On This Day, Forgotten Favorites, Album Sessions, and Skip Rate analytics | [insights/insights.md](insights/insights.md) |
| `lastfm` | `lastfm/` | Optional read-only Last.fm enrichment cache, offline obscurity/genre stats, and outbound scrobbler bridge | [lastfm/lastfm.md](lastfm/lastfm.md) |
| `compare` | `compare/` | Privacy-safe taste-card export, multi-source Blend matching, and offline 3×3 / 5×5 Album Collage and 9:16 Listening Receipt SVGs | [compare/compare.md](compare/compare.md) |
| `studio` | `studio/` | Local loopback (`127.0.0.1`) GUI dashboard and guided setup (`studio init`) with full CLI parity | [studio/studio.md](studio/studio.md) |
| `apple-music` | `apple_music_adapter/` | Builds, installs, and inspects the macOS `Listensmith Apple Music.app` adapter for Apple Music | [apple_music_adapter/apple_music_adapter.md](apple_music_adapter/apple_music_adapter.md) |
| `spotify` | `spotify_adapter/` | Builds, installs, and inspects the macOS `Listensmith Spotify.app` adapter for the local Spotify desktop app | [spotify_adapter/spotify_adapter.md](spotify_adapter/spotify_adapter.md) |
| `podcasts` | `podcasts_adapter/` | Builds, installs, and inspects the macOS `Listensmith Podcasts.app` adapter for Apple Podcasts | [podcasts_adapter/podcasts_adapter.md](podcasts_adapter/podcasts_adapter.md) |
| `windows` | `windows_adapter/` | Builds, runs, installs, and configures the Windows SMTC adapter (`WindowsAdapter.Host.exe`) | [windows_adapter/windows_adapter.md](windows_adapter/windows_adapter.md) |
| `tray` | `tray/` | The Windows system tray companion (`ListenSmith.exe`) and interactive `PageAppWindow` control panel | [tray/tray.md](tray/tray.md) |
| `ytm_adapter` | `ytm_adapter/` | Chromium Manifest V3 extension that observes YouTube Music playback and forwards listens to `store` and live playback to `relay` | [ytm_adapter/ytm_adapter.md](ytm_adapter/ytm_adapter.md) |
| `icons` | `icons/` | Generates the SVG app and web icons and metadata-stripped PNG touch icon | [icons/icons.md](icons/icons.md) |

The store keeps two sibling pages for its deeper sections:
[store/store-data.md](store/store-data.md) (the data model, corrections, and counting) and
[store/store-files.md](store/store-files.md) (imports and the daily export).

## Where the listens come from

listensmith ships player-side adapters that write the contract's records: `apple-music`,
`spotify`, and `podcasts` on macOS, `windows` on Windows, and the `ytm_adapter` Chromium
extension for YouTube Music. Each watches its player, posts finished listens to the store
and now-playing records to the relay on `127.0.0.1`, and reads the store's token file to
do it. The store, the relay, the live page, linernotes, and the Monitor also work without
any adapter installed.

Any other client that writes the contract's records works the same way: a `single` or
`import` submission to the store, a `playing_now` submission to the relay, each with the
token. [contract/contract.md](contract/contract.md) says what each record must carry, and
the schemas under `contract/schemas/` are the authority.

The store listens only on `127.0.0.1`, and the relay takes records only from it. That
keeps other machines from writing, but not other accounts on the same Mac: listensmith
assumes there is no hostile second account ([store/store.md](store/store.md), *No hostile
second account*).

## Requirements

- Python 3.12 or newer. macOS's own `python3` is 3.9, so name a newer one when you make
  the virtual environment (*Install*, below).
- macOS for the LaunchAgent `install`, `uninstall`, and `status` commands (`store`,
  `relay`, `linernotes`, `monitor`, `apple-music`, `spotify`, and `podcasts`), which load
  and read LaunchAgents through `launchctl` (on Windows, `store`, `relay`, `linernotes`,
  `windows`, and `tray` run via Task Scheduler instead). The relay's `install` also asks
  `scutil` for the Mac's `.local` name.
- For the relay's `install`, which builds Listensmith Relay.app, a signed copy of the
  interpreter ([relay/relay.md](relay/relay.md)): a framework build of Python, such as
  Homebrew's, as the virtual environment's base (*Install* says how to check); `otool`,
  `install_name_tool`, and `codesign`, from Xcode or its Command Line Tools; and a
  codesign identity (*The signing identity*, below).
- For the Monitor, `apple-music`, `spotify`, and `podcasts`, macOS 14 or newer and the
  Swift toolchain, from Xcode or its Command Line Tools, which builds each app and runs
  its Swift tests. Their `install` commands, and `build --sign`, also need `codesign` and
  the same codesign identity as the relay's `install` (`~/.config/swift_gate/signing.toml`;
  see *The signing identity*, below).
- For `windows` and `tray`, Windows 10 (2004 / build 19041 or newer) or Windows 11, and
  the `.NET 10` SDK (`dotnet`) to build and publish `WindowsAdapter.Host.exe` and
  `ListenSmith.exe`.
- Inkscape (`brew install --cask inkscape`), for rendering the `.icns` app icons during
  `relay install`, `monitor build`, `monitor install`, `apple-music build`,
  `apple-music install`, `spotify build`, `spotify install`, `podcasts build`, and
  `podcasts install` (together with macOS's `sips` and `iconutil`), and for regenerating
  the live page's PNG touch icon with `icons/icons.py --mode write`. Not needed for the
  samples, tests, or `store` and `linernotes` commands.
- git. The store refuses a data folder or an export destination, and the relay its config
  file, unless git says the folder is outside every git work tree, and each role's
  `install` asks git whether its own folder is a linked git worktree. A copy that is not a
  git checkout at all, an unpacked archive for example, may run `install`: git's own "not a
  git repository" answer counts as outside. Without git, every one of those checks
  refuses.
- Node.js and npm for the live page's and `ytm_adapter`'s lint and tests only. Both
  ship without a runtime npm dependency or build step. The locked dev packages need
  Node.js 22.22.2 or a later 22, 24.15.0 or a later 24, or 26 or later, which is what
  jsdom 30.0.1's `engines` field allows.

## Install

Install into a virtual environment, because Homebrew and Debian Python refuse a system-wide
`pip install`. Make it with a Python 3.12 or newer, named by its version. Under macOS's
own `python3`, which is 3.9, `pip install .` fails with "No matching distribution found"
for one of the pinned packages, a message that never names the Python version. Homebrew's
`brew install python@3.14`, for example, gives `python3.14`:

```bash
python3.14 -m venv .venv
# shellcheck source=/dev/null # the activate script exists only once the line above has run
source .venv/bin/activate
pip install .
```

The commands below assume the venv is active, so `python` is the venv's interpreter.

If you will install the relay, make the venv from a framework build of Python, such as
Homebrew's. The relay's `install` copies the build's own `Python.app` launcher and
refuses a build that has none, such as most pyenv, uv, and conda builds, although the
samples and tests run under them. This prints a name, `Python` for Homebrew's, for a
framework build, and an empty line for any other:

```bash
python -c 'import sysconfig; print(sysconfig.get_config_var("PYTHONFRAMEWORK"))'
```

`pip install .` installs the pinned packages the roles import, listed under
`[project].dependencies` in `pyproject.toml`: `jsonschema` and the packages it needs, which
check every record against the contract, and `mutagen`, which reads the tags of your audio
files. It installs no code into the venv and no `listensmith` command: run
`python listensmith.py ROLE` from the clone's root folder. It builds in place, leaving a
build folder and an egg-info folder in the clone, both ignored by git.

Keep the clone and its `.venv` where they are once a role is installed: each role's
agents, the relay's app, and the Monitor's settings name this clone's scripts and the
venv's interpreter or packages by path. After you move the clone, or delete or rebuild
the venv, activate the venv and run each installed role's `install` again, with the
options you first gave it.

### The signing identity

The relay's `install`, the Monitor's `install`, `apple-music install`, `spotify install`,
`podcasts install`, and `build --sign` sign an app with a codesign identity named in
`~/.config/swift_gate/signing.toml`. Nothing else reads it: the samples, the tests,
`relay serve` run by hand, and `build` without `--sign` need no identity.

Any identity `codesign --sign` accepts works, and two need no paid Apple Developer
membership: an Apple Development certificate, which Xcode makes for a free Apple
account, and a self-made code-signing certificate, which Keychain Access's Certificate
Assistant can create. A self-made certificate is not trusted until you say so: open it
in Keychain Access, and under Trust set Code Signing to Always Trust, or the list below
leaves it out (`-v` lists valid identities only). A Developer ID Application certificate
works too. Make the folder, and list the identities in your keychain:

```bash
mkdir -p ~/.config/swift_gate
security find-identity -v -p codesigning
```

Then write the file with one key, the identity's name as that list quotes it, or its
40-character SHA-1 hash:

```toml
identity = "Apple Development: Example (ABCDE12345)"
```

The file must sit outside every git checkout: if your home folder or `~/.config` is
itself one (a dotfiles repository, say), `install` refuses it. The identity is never
printed in full. `identity = "-"`, codesign's ad hoc signature, is accepted too, but it
ties each app to its exact bytes rather than to a certificate, so macOS may treat every
rebuilt app as a new program and ask its firewall and privacy questions again.
[swift_gate/swift_gate.md](swift_gate/swift_gate.md), *Signing*, has the file's full
rules.

The roles import a few small libraries, each vendored whole at the top of this repository
with its own tests and doc: `stdio_utf8`, `help_formatter`, `atomic_write`, `run_lock`,
`bounded_run`, `os_schedule_gen`, `launchd_agent`, `bounded_fetch`, `library_walk`, and
`cover_art`. The roles use only part of three of them: of `os_schedule_gen`, its launchd
helpers (the plist builder, the plist path, and the daily-time parser); of
`bounded_fetch`, `fetch_url`; and of `cover_art`, its lookup in Apple's public iTunes
Search service and the matching that judges its answers, which linernotes alone calls, to
find a streamed song's cover and to match an artist to your albums. The relay shows the
covers linernotes keeps and never calls `cover_art` itself. `live_pid_guard` ships only
for `bounded_run`'s tests and samples.

Five apps are built with `signed_app`: the relay's `install` builds Listensmith Relay.app,
the Monitor's `install` builds Listensmith Monitor.app, `apple-music install` builds
Listensmith Apple Music.app, `spotify install` builds Listensmith Spotify.app, and
`podcasts install` builds Listensmith Podcasts.app. `signed_app` holds the steps all five
share, to bundle, sign, and install an app, and uses `inkscape_locate` to find Inkscape
when rendering each app's `.icns` icon from its own `icon/` folder (the Relay, Monitor,
and Podcasts SVGs are generated by `icons/`, while Apple Music's and Spotify's are
maintained in their own `icon/` folders). It imports the signing-setting reader
and redaction from `swift_gate`. `swift_gate` ships whole, with the libraries its modules
import (`pyproject_config`, `venv_prune`, `nested_checkout`) and `tool_subdirs`, which
`pyproject_config`'s test aggregator imports. The Monitor reaches `signed_app` through
`menubar_kit`, the menu-bar kit: its Python half holds the Monitor's build, install, and
status steps over `signed_app`, and its Swift package, `menubar_kit/swift/`, the seams,
process runner, clock, and menu window the Monitor's app is written against. Five more
libraries support cross-platform status and Windows tray scheduling: `status_report`
formats role health reports, `schtasks_agent` and `agent_scheduler` manage Windows Task
Scheduler jobs, `tray_kit` provides the Windows system tray and `PageAppWindow` shell,
and `desktop_notify` sends desktop notifications. Each
library has its reference beside it, for example
[bounded_run/bounded_run.md](bounded_run/bounded_run.md) and
[launchd_agent/launchd_agent.md](launchd_agent/launchd_agent.md).

## Running the roles

`listensmith.py` is a thin dispatcher for the project's roles: `python listensmith.py ROLE ...`
hands everything after the role, untouched, to that role's own command line. `python listensmith.py --help` lists
the roles, and `python listensmith.py ROLE --help` prints the role's own help, with each
option's default, its prerequisites, and its exit codes. Each role also runs alone from
its own folder (`<role>/<role>.py`, or `<folder>/<folder>.py` where the folder name
differs: `importers/importers.py`, `apple_music_adapter/apple_music_adapter.py`,
`spotify_adapter/spotify_adapter.py`, `podcasts_adapter/podcasts_adapter.py`, and
`windows_adapter/windows_adapter.py`), which is how its LaunchAgents run it. The contract's checker runs
directly, and the live page is served by the relay.

### contract

```bash
python contract/contract.py --record contract/samples/invalid/missing-artist.json
```

It checks one submission or one baseline file. It exits `0` when the record is valid, `1`
with one `path: message` line per finding, and `2` when the record or the contract cannot
be read (a defaults file, when a listen needs its limit).

### store

```bash
python listensmith.py store install --export-destination "<a folder outside every git work tree>"
python listensmith.py store status
```

`install` writes `~/.config/listensmith/store.toml`, makes the write token
`~/.config/listensmith/token` when it is absent, and on macOS loads two LaunchAgents: the
server, which keeps `store.py serve` running on `127.0.0.1`, and a daily export. Run it
from a clone you keep, since both agents run this checkout's `store.py`; it refuses a
linked git worktree. On Windows, `python listensmith.py store install` (with optional
`--port`) writes `store.toml` when absent or updates `port`, ensures the write token
exists, and registers and starts only the `local.listensmith.store` Task Scheduler server
task (no daily export task), exiting `0` once loopback answers or `1` if readiness times
out; it refuses `--export-destination`, `--data-dir`, and `--export-time` with exit `2`
(edit `store.toml` directly to customize those fields and run `store export` when needed). The database and every export are refused inside a git work tree, so a listen
can never be staged by accident. The other commands are `serve`, `import`, `export`,
`correct`, and `uninstall`, which keeps the data, the config, and the token.
[store/store.md](store/store.md) covers each one, the endpoint, and the token.

### relay

```bash
python listensmith.py relay install --music-root "<your music folder>"
python listensmith.py relay status
```

Install the store first: the relay refuses to install until the store's token reads. On
macOS, `install` builds Listensmith Relay.app in `~/Applications` (the relay's logs stay in
the store's data folder, `~/.local/share/listensmith/relay/` by default). Its agent runs
that app, which keeps `relay.py serve` running on one port, bound to every interface: the
write path answers only `127.0.0.1`, and the page and its reads answer the home network.
`status` prints the page's two addresses, `http://<name>.local:<port>/` for a tablet and
`http://127.0.0.1:<port>/` on the Mac. With the macOS firewall on, macOS may ask once
whether "Listensmith Relay" may accept incoming connections; the tablet reaches the page
only if you allow it. The port is 47832 by default, the contract's `relay_port` in
`contract/defaults.json`. On macOS, `install` writes it as `port` in
`~/.config/listensmith/relay.toml` and keeps a port already there on a reinstall, so to
change it, edit that line and run `install` again with the same options. If you run the
scrobbler, pass `install --scrobbler "<path to scrobbler.py>"` so the `/status` endpoint
includes its row; without it, `/status` omits the Scrobbler row. On Windows,
`python listensmith.py relay install` registers and starts the `local.listensmith.relay`
Task Scheduler task running `relay serve` windowless (reading `relay.toml` when present or
falling back to loopback defaults on `127.0.0.1:47832`), exiting `0` once loopback answers
or `1` if readiness times out; it does not write `relay.toml` and refuses the macOS-only
`--music-root`, `--local-name`, `--bind`, and `--scrobbler` flags with exit `2` (edit
`relay.toml` directly if you need custom settings).
[relay/relay.md](relay/relay.md) covers the config, every endpoint, and the known limits.

### live

The page needs no command of its own: the relay serves it. [live/live.md](live/live.md)
covers what it shows, how it stays awake, and how to set up a tablet to show it.

### linernotes

Install the store first: linernotes reads the store's listens and keeps its own data in
the store's data folder.

```bash
python listensmith.py linernotes install --albums "<your albums folder>"
python listensmith.py linernotes bulk
python listensmith.py linernotes status
```

`install` loads a watch agent that reads the store's new listens, read-only, and fetches
each new artist's info; `--daily` adds a daily `bulk` run over the albums folder. Without
`--daily`, the watch agent fetches only the artists of new listens, so the artists already
in your albums folder are not fetched until a `bulk` runs: run it once after `install`, as
above, then `status`. Only artist names, album names, IDs, page titles, file names, and
catalog IDs leave the Mac, sent to MusicBrainz, Wikidata, Wikipedia, and Apple's lookup;
the artist photos are then downloaded from Wikimedia's hosts and the covers from Apple's
artwork host (`mzstatic.com`) or streaming artwork CDNs (`i.scdn.co`,
`lh3.googleusercontent.com`, `i.ytimg.com`). Never a listen, a path, or a play count leaves
it. (Opt-in `import lastfm`, `lastfm enrich`/`bridge`, and `compare match --lastfm` /
`--listenbrainz` talk only to `https://ws.audioscrobbler.com/2.0/` and
`https://api.listenbrainz.org/1/` when explicitly invoked by the user.) The installed relay also
hands each newly played artist and album to linernotes' fetch; only a relay run by hand
with `serve --no-fetch` sends nothing. `review` lists the unsure matches with the commands
that answer them, and `override` records your answer.
[linernotes/linernotes.md](linernotes/linernotes.md) covers every command and what leaves
the Mac.

### monitor

The Monitor shows the health of the other roles, so install them first.

```bash
python listensmith.py monitor install
python listensmith.py monitor status
```

`install` builds Listensmith Monitor.app from the Swift package under `monitor/app/`,
signs it with the identity above, puts it in `~/Applications/`, writes its settings in
`~/Library/Application Support/listensmith/monitor/`, and loads a login agent that starts
it at once and at every login. Run it from a clone you
keep, with the venv active: the app runs every role's `status --json` under the
interpreter `install` ran under. It refuses a linked git worktree. The app's menu shows
what the relay says is playing, with its lyrics (including optional timing-nudge buttons
and global hotkeys), a health row for the relay, the store,
and linernotes, and actions to open the live page or copy its address for a tablet. No
scrobbler ships here, and `install` never searches for one, so if you run the
scrobbler, pass it as `install --scrobbler "<path to scrobbler.py>"` to get its
Scrobbler row; without it, `install` says in one line that the Monitor has none. Quit
keeps the app closed until the next login. [monitor/monitor.md](monitor/monitor.md)
covers every command, the settings, and what the app shows.

Each role's `uninstall` unloads its agents and keeps its data and config; the Monitor's
also keeps its app.

### recap

```bash
python listensmith.py recap --year 2025
```

Reads the listen store read-only and produces a year-in-review or date-range listening
report as Markdown, JSON, or offline HTML. [recap/recap.md](recap/recap.md) covers every
option and output format.

### import

```bash
python listensmith.py import spotify --input "<path to Streaming_History_Audio.json>"
```

Imports historical listens from Spotify Extended Streaming History, Last.fm scrobble
archives, Apple Music Privacy Exports, and Google Takeout YouTube Music exports into the
store with deterministic deduplication. [importers/importers.md](importers/importers.md)
covers each source format and resume checkpoints.

### insights

```bash
python listensmith.py insights cleanup
python listensmith.py insights on-this-day
```

Scans the store for undoable metadata cleanup suggestions (remaster/edition splits,
featured-artist splits, and cross-player near-duplicates) and runs offline On This Day,
Forgotten Favorites, Album Sessions, and Skip Rate analytics.
[insights/insights.md](insights/insights.md) covers every subcommand.

### lastfm

```bash
python listensmith.py lastfm stats
```

Maintains an optional read-only local SQLite enrichment cache for offline Obscurity Score,
Top Genres, and Cult Favorites, plus an optional outbound scrobbler bridge.
[lastfm/lastfm.md](lastfm/lastfm.md) covers caching, stats, and the bridge.

### compare

```bash
python listensmith.py compare match --right "<path to taste-card.json>"
python listensmith.py compare collage --grid 3 --out collage.svg
```

Exports privacy-safe taste cards (counts only; no timestamps, paths, or device IDs), runs
multi-source Blend comparisons, and renders offline 3×3 / 5×5 Album Collage and 9:16
Listening Receipt SVGs. [compare/compare.md](compare/compare.md) covers every subcommand.

### studio

```bash
python listensmith.py studio serve
python listensmith.py studio init
```

Serves Listensmith Studio, a loopback-only (`127.0.0.1`) GUI dashboard with full CLI
parity across Import, Cleanup, Discover, Last.fm, and Compare & Share, plus guided setup
(`studio init`). [studio/studio.md](studio/studio.md) covers the server and views.

### apple-music

```bash
python listensmith.py apple-music install
python listensmith.py apple-music status
```

Builds, signs, installs, and inspects the macOS Apple Music adapter, which watches Apple
Music playback and forwards listens to `store` and live playback to `relay`.
[apple_music_adapter/apple_music_adapter.md](apple_music_adapter/apple_music_adapter.md)
covers every command and option.

### spotify

```bash
python listensmith.py spotify install
python listensmith.py spotify status
```

Builds, signs, installs, and inspects the macOS `Listensmith Spotify.app` adapter, which
watches the local Spotify desktop app and forwards listens to `store` and live playback
to `relay`. [spotify_adapter/spotify_adapter.md](spotify_adapter/spotify_adapter.md)
covers every command and option.

### podcasts

```bash
python listensmith.py podcasts install
python listensmith.py podcasts status
```

Builds, signs, installs, and inspects the macOS `Listensmith Podcasts.app` adapter, which
reads Apple Podcasts' local database read-only and forwards listens to `store` and live
playback to `relay`.
[podcasts_adapter/podcasts_adapter.md](podcasts_adapter/podcasts_adapter.md) covers every
command and option.

### windows

```powershell
python listensmith.py windows install
python listensmith.py windows status
```

Builds, installs, runs, and configures the Windows SMTC adapter
(`WindowsAdapter.Host.exe`), which watches local Windows media sessions and forwards
listens to `store` and live playback to `relay`, with `allow` and `ignore` player
controls. [windows_adapter/windows_adapter.md](windows_adapter/windows_adapter.md) covers
every command and option.

### tray

```powershell
python listensmith.py tray --mode install
python listensmith.py tray --mode status
```

Publishes `ListenSmith.exe`, registers the Windows system tray and 5-minute status check
scheduled tasks, and serves the interactive `PageAppWindow` control panel (`--mode`
`install`, `uninstall`, `status`, `enable`, `disable`, `check`, or `action`).
[tray/tray.md](tray/tray.md) covers every mode and tab.

## Samples

Each runnable role, the contract, `ytm_adapter`, and `icons` ship a hand check under
their `samples/` folder, with every value in it invented; `spotify_adapter/samples/`,
`podcasts_adapter/samples/`, and `windows_adapter/samples/` hold sample config and
status JSON fixtures rather than runnable hand checks. None installs anything, and each
role's hand check runs with `HOME` set to a fresh temporary folder, so it never touches
your real config, token, or data. Run them from the clone's root folder;
[samples/README.md](samples/README.md) lists them all (including
[ytm_adapter/samples/README.md](ytm_adapter/samples/README.md)) and what each one checks.

## Running the tests

Install the `test` extra into the same venv, which adds the test-only libraries,
hypothesis for the property tests and mypy for the type check:

```bash
pip install '.[test]'
```

Each folder has one test file at its top that runs its whole suite, and several sample
folders carry their own. Where a folder keeps its suites in a `tests/` folder, its
`test_<folder>.py` runs them, and every one of those but `cover_art`'s also holds a
per-file floor of tests, so a suite that stops being found fails the run. This loop runs
them all and lists any suite that failed. As written it
also runs `cover_art`'s live class, which asks Apple's real lookup; on a host with no
network, or to keep every request on the machine, run `export COVER_ART_OFFLINE=1` first
(see the switches below):

```bash
failed=""
for suite in test_*.py */test_*.py */samples/test_*.py */smoke/test_*.py; do
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

The roles' suites run against fakes and temporary folders, and never touch your real home
folder, launchd, or a host beyond loopback. Three switches govern the tests that do reach
something real, and a fourth the tests that run for minutes:

- `cover_art`'s live class asks Apple's real lookup. Set `COVER_ART_OFFLINE=1` to skip it
  on a host with no network.
- linernotes' live smoke test fetches one artist from the real services. It runs only with
  `LISTENSMITH_LIVE=1` and an artist and one of its albums in `LISTENSMITH_LIVE_ARTIST` and
  `LISTENSMITH_LIVE_ALBUM` (and, optionally, a catalog ID in `LISTENSMITH_LIVE_CATALOG_ID`).
  [linernotes/linernotes.md](linernotes/linernotes.md), *Tests and the live check*, says
  more.
- `launchd_agent`'s live test installs a throwaway agent in the real launchd, reads it
  back, and removes it. It runs only with `LAUNCHD_AGENT_LIVE=1`, on macOS.
- The store's and the relay's soaks each hold their server at its connection cap for
  minutes, then check that its threads, descriptors, and memory stay bounded. They run only
  with `LISTENSMITH_SOAK=1`, for `LISTENSMITH_SOAK_SECONDS` seconds each when it is set.
  [store/store.md](store/store.md), *The soak*, says more.

The Monitor's app, the menu-bar kit it is built on, and the macOS Apple Music, Spotify,
and Podcasts adapters have their own tests, in Swift, each run from its package on macOS:

```bash
(cd menubar_kit/swift && swift test)
(cd monitor/app && swift test)
(cd apple_music_adapter/app && swift test)
(cd spotify_adapter/app && swift test)
(cd podcasts_adapter/app && swift test)
```

`swift_gate` runs them with the bar the repository holds them to, 100% region coverage
of each package's tested core, apart from the Monitor's live layer and executable, the
kit's views, the Apple Music adapter's live layer and executable, and the Spotify and
Podcasts adapter executables. The Monitor and kit seams are smoke-tested instead:
`MonitorLiveTests` against a stub server on `127.0.0.1`, and the kit's
`MenubarKitViewsSmokeTests` against throwaway scripts and folders of its own:

```bash
python swift_gate/swift_gate.py --path menubar_kit/swift
python swift_gate/swift_gate.py --path monitor/app
python swift_gate/swift_gate.py --path apple_music_adapter/app
python swift_gate/swift_gate.py --path spotify_adapter/app
python swift_gate/swift_gate.py --path podcasts_adapter/app
```

The live page's tests run under Node.js, from its own folder:

```bash
(cd live && npm ci --ignore-scripts && npm test)
```

`npm test` runs every `live/page/test_*.mjs` under `node --test`, in jsdom, with 100%
branch, line, and function coverage over the page's modules, apart from the two that only
wire the page to the browser and the relay's stream, `live/page/main.js` and
`live/page/stream.js`. The page's linters, prettier, html-validate, stylelint, and ESLint,
run the same way:

```bash
(cd live && npm run check)
```

The YouTube Music extension's Node.js tests and linters run the same way from
`ytm_adapter/`:

```bash
(cd ytm_adapter && npm ci --ignore-scripts && npm test && npm run check)
```

The Windows SMTC adapter's C# core tests run under the `.NET 10` SDK:

```bash
dotnet test windows_adapter/app/Tests/WindowsAdapter.Core.Tests.csproj
```

To type-check, run mypy, which the `test` extra above installs, over one top-level folder
at a time from the repository root. Each folder with Python code has a `test_*.py` at
its top, and `live/` and `samples/` hold none, so this loop runs it over every folder
that does:

```bash
failed=""
for suite in */test_*.py; do
  folder="${suite%%/*}"
  python -m mypy "$folder" || failed="$failed $folder"
done
echo "failed:${failed:- none}"
```

The dispatcher and its suite, which sit at the root beside the folders, take their own
run:

```bash
python -m mypy listensmith.py test_listensmith.py
```

Never run it over the repository root itself: several folders ship test files of the same
name, such as `_fixtures.py` and `test_cli.py`, so a run over the root refuses them as
duplicate modules.

The `test` extra also installs ruff, the Python linter and formatter, which reads its
rules from `pyproject.toml`. Its format check covers the Python files and leaves the
examples inside the Markdown references alone:

```bash
python -m ruff check .
python -m ruff format --check .
```

The Swift sources (`monitor/app`, `menubar_kit/swift`, `apple_music_adapter/app`,
`spotify_adapter/app`, and `podcasts_adapter/app`) are linted by swift-format, which comes
with Xcode, and SwiftLint, a separate install (`brew install swiftlint`). SwiftLint reads
its rules from `.swiftlint.yml` at the repository root, which turns off or adjusts only
the default rules that would reject swift-format's layout:

```bash
xcrun swift-format lint --strict --recursive monitor/app menubar_kit/swift \
  apple_music_adapter/app spotify_adapter/app podcasts_adapter/app
swiftlint lint --strict monitor/app/Sources monitor/app/Tests monitor/app/Package.swift \
  menubar_kit/swift/Sources menubar_kit/swift/Tests menubar_kit/swift/Package.swift \
  apple_music_adapter/app/Sources apple_music_adapter/app/Tests apple_music_adapter/app/Package.swift \
  spotify_adapter/app/Sources spotify_adapter/app/Tests spotify_adapter/app/Package.swift \
  podcasts_adapter/app/Sources podcasts_adapter/app/Tests podcasts_adapter/app/Package.swift
```

## Personal data

Every listen is personal data, so none is ever stored inside a git work tree: the store
refuses a data folder or an export destination there, and linernotes keeps its cache
inside the store's data folder. The relay refuses its config file there too. Every record,
artist, album, and path in the samples and the tests is invented.

## The export record

`export-record.json`, at the root, is written by the export that made this repository and
never by hand. It records the source commit, the name, the version, and each shipped file's
content hash, so a re-export of the same commit changes no file here.

## License

GNU Affero General Public License v3.0 or later; see `LICENSE`. The version is
`[project] version` in `pyproject.toml`, and `CHANGELOG.md` says what each version
changed.
