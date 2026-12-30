# relay

The relay role, `python listensmith.py relay`, shows what the Mac is playing on every live
page in the house. It takes `playing_now` records from the Mac's scrobbler or any other
client, decides what every page shows, reads that track's lyrics and art from the playing
file, and pushes the result to every page over server-sent events. It also serves the page
itself, `live/` ([live.md](../live/live.md)). It reads the listen store only for the idle
screen's cover wall, through linernotes' read-only opener, and never writes it.

The hand check is [`samples/README.md`](samples/README.md): an invented library and a
loopback relay on a temporary `HOME`, with nothing installed.

What the relay reads (the Mac's files, tags, `.lrc` lyrics, art, linernotes, and what it takes
from the store) is in the sibling [relay-reads.md](relay-reads.md).

## Design rules

- A record's live position is `ls_position_seconds` plus the elapsed time times `ls_rate`,
  which is 1.0 when absent.
- A playing feed silent past the contract's `stale_after_seconds` is stale: the page dims
  and its lyrics stop. Only a playing feed goes stale; a paused one holds. Either goes idle
  `idle_after_seconds` after its newest record, and `stopped` goes idle at once.
- A record without `ls_media_type` reads as music.
- The relay pushes to the pages over server-sent events; nothing polls.
- The relay keeps the newest record of each player, keyed on `submission_client` and
  `media_player`, and the pages follow the player whose event is newest.
- A track shows timed lyrics, else untimed lyrics beside the art. A track with no lyrics
  shows its art beside the artist panel, else large art alone, and an unknown artist's
  new play starts linernotes' `fetch_now`.
- A track's `.lrc` beats its SYLT frame. Word stamps are read from the `.lrc`; a line
  without them highlights whole.
- A track's art is its embedded front cover, else its first picture, else the folder's
  cover file, all under the roots check. A stream's art is the cover linernotes holds, by
  catalog ID and then by artist and album.
- `cover_art` reaches the relay only through linernotes, whose `ln_libs` adds it.
- A client posts each record to the relay as it happens, never queued, so the newest
  wins, and a `stopped` record ends a play at once.
- The write token is the store's, `~/.config/listensmith/token`.
- One process serves everything on one port, bound to every interface: the write path
  answers only loopback, the reads the home network.
- The reads take no token, only a home-network peer and a `Host` that is an IP literal or
  the configured `.local` name.
- Every file the relay opens for a record resolves, symlinks followed, to a regular file
  inside a configured root, and a page URL carries an opaque key, never a path.
- The `.lrc` reader is the relay's own, matched by test to the line grammar of lyricsmith,
  a separate lyrics tool, not part of this repository, that embeds lyrics in MP3s and
  writes `.lrc` sidecars beside them. Nothing is imported from it.

## The commands

`python listensmith.py relay <command>`, or `relay.py <command>` as launchd runs it. Each
command's `--help` lists its options with their defaults and states its exit
codes; the tables here say what each does. A refusal is one `ERROR:` line, with the home folder
written as `$HOME`, and exit 2.

| # | Command | Job |
| --- | --- | --- |
| 1 | `serve [--bind ADDRESS] [--no-fetch]` | Run the relay in the foreground, as the agent does, until SIGTERM or SIGINT. |
| 2 | `install [--music-root DIR ...] [--local-name NAME] [--bind ADDRESS] [--scrobbler FILE]` | Build Listensmith Relay.app, write `relay.toml`, and load the agent. |
| 3 | `uninstall` | Unload the agent and remove the app; the config stays. |
| 4 | `status [--session-check \| --json]` | The relay's health and the page's two addresses. `--session-check` always exits 0. |
| 5 | `now [--json]` | Show the relay's current now-playing view from `GET /now`. |
| 6 | `player --action {playpause,next,previous,seek} [--position SECONDS]` | Send a Music.app playback control command to the running relay. |
| 7 | `lyrics-offset --step {earlier,later,reset} [--key KEY]` | Nudge or reset a track's saved lyrics offset (defaults to the current track). |
| 8 | `lookup-prefs [--auto-fetch-lyrics {on,off}] [--online-lookup-notes {on,off}] [--json]` | Read or update online lookup preferences on the running relay. |
| 9 | `lyrics-never-search [--key KEY]` | Mark a track so the relay never auto-searches lyrics for it (defaults to the current track). |
| 10 | `open [--print-only]` | Open the relay's loopback live page URL in the default browser, or print it. |

| Option | Command | Meaning |
| --- | --- | --- |
| `--bind ADDRESS` | `serve`, `install` | Listen on this one IP address instead of every interface: for `serve`, this run, over the config's `bind`; for `install`, every run of the agent, recorded as the config's `bind`. |
| `--no-fetch` | `serve` | Start no artist fetch, so nothing leaves the Mac. |
| `--music-root DIR` | `install` | A folder the relay reads lyrics and art from, repeatable. |
| `--local-name NAME` | `install` | The Mac's `.local` name, the one a tablet reaches the page by. |
| `--scrobbler FILE` | `install` | The scrobbler's `scrobbler.py` for the Scrobbler row on `/status`; pass it if you run the scrobbler, which does not ship here; omitted when left out. |
| `--session-check` | `status` | One line per problem, nothing when healthy or not installed; always exit 0. |
| `--json` | `status`, `now`, `lookup-prefs` | Print the answer as JSON, for a program; the same exit codes. On `status`, not with `--session-check`. |
| `--action ACTION` | `player` | Playback command: `playpause`, `next`, `previous`, or `seek`. |
| `--position SECONDS` | `player` | Seek target in seconds (`0` to `86400`), required only with `--action seek`. |
| `--step STEP` | `lyrics-offset` | Offset step: `earlier`, `later`, or `reset`. |
| `--key KEY` | `lyrics-offset`, `lyrics-never-search` | Track key from `now`; defaults to the currently playing track when omitted. |
| `--auto-fetch-lyrics {on,off}` | `lookup-prefs` | Enable or disable automatic background lyrics lookup. |
| `--online-lookup-notes {on,off}` | `lookup-prefs` | Enable or disable automatic online album/song notes lookup. |
| `--print-only` | `open` | Print `http://127.0.0.1:<port>/` without launching a browser. |

### serve

`serve` reads `~/.config/listensmith/relay.toml` when present; when absent, it falls back
to zero-config streaming-only loopback defaults (`127.0.0.1:47832`, empty `roots`, and no
`local_name`, accepting `127.0.0.1` and `localhost` `Host` headers). It then reads the
token and the page's files, once (one that cannot be read is its own `ERROR:` line
and exit 2, before anything binds), then the contract's `stale_after_seconds`, builds the
feed, the track table, the hub, and the relay, and serves. Every log line goes to
stderr, as the store's do. `--no-fetch` starts no fetch worker, so an artist's info is
never fetched and nothing leaves the host; the sample runs this way.

With no `--bind` and no `bind` in the config, the relay listens on every interface,
dual-stack: one IPv6 socket
bound to `::` with `IPV6_V6ONLY` off, so an IPv4 peer arrives as `::ffff:a.b.c.d`, which
the read checks judge as the IPv4 address it wraps. On a host without IPv6 (Python built
without it, or the IPv6 bind refused as unsupported or unavailable) it falls back to
IPv4's every interface and logs `bind ipv4 only: no IPv6` when Python has none, or
`bind ipv4 only: <class>` when the IPv6 bind is refused. `--bind`, else the config's
`bind` (which `install --bind` writes), names one IP address instead; the sample uses
`127.0.0.1`. The bind looks no host name up:
`HTTPServer` would call `socket.getfqdn` on the bound address, a lookup with no timeout,
for a name nothing reads.

### The firewall prompt

When the macOS firewall is on, macOS asks, the first time a program it has not judged
listens on every interface, whether that program may accept incoming connections. Until
Listensmith Relay.app, that program was Homebrew's Python: the prompt was seen naming
"Python.app", and again after a Homebrew patch upgrade, together with an iCloud Drive
prompt naming "python3.14" (the music roots were in iCloud Drive). The answer is given
at the Mac when the prompt appears; no command answers it, and
no command here reads or changes firewall or privacy settings. If it is denied, the Mac's
own `http://127.0.0.1:<port>/` should still work and the tablet should be unable to
connect; the choice can be changed later in the firewall's options in System Settings. A
`--bind 127.0.0.1` run, as the sample makes, is loopback only.

### Listensmith Relay.app

The agent runs the relay under Listensmith Relay.app (bundle ID `local.listensmith.relay`),
a signed copy of the interpreter, rather than under the virtual environment's `python`.

- **Why.** The firewall judges the process that owns the listening socket, and TCC, which
  keeps the iCloud Drive grant, charges the process launchd starts. A virtual
  environment's `python` runs Homebrew's Python.app, ad hoc signed at a version-stamped
  path, so each Homebrew Python upgrade, even a patch, is a new program to both, and both
  prompts return. The app is one stable identity that is both processes.
- **What it is.** The small launcher inside the interpreter build's own Python.app
  (`<sys.base_prefix>/Resources/Python.app/Contents/MacOS/Python`), copied into its own
  bundle, relinked with `install_name_tool -change` from the version-stamped framework path
  `otool -L` names to the stable `<sys.base_prefix>/Python`, and signed with the signing
  setting's identity, `~/.config/swift_gate/signing.toml`, the file swift_gate's `--sign`
  and the Monitor read. It lives in `~/Applications` (where macOS keeps an app record,
  and so a Login Items row, for it); the relay's folder in the store's data folder keeps
  its `logs/` and staging work folders. Both interpreter paths are read from the running
  interpreter, never named here.
- **Its Login Items row.** The agent's plist names Listensmith Relay.app
  (`AssociatedBundleIdentifiers`), so System Settings' Login Items lists it under that app.
- **Its packages.** The agent's plist sets `PYTHONPATH` to the site-packages of the
  environment `install` ran under, so the relay finds `mutagen` and `referencing` while
  `sys.executable` stays the app. A `pyvenv.cfg` in the bundle was measured and rejected: it
  makes the bundle a virtual environment of its own, with none of those packages.
  `__PYVENV_LAUNCHER__` is an interpreter-internal variable, not an interface to build on.
  A `.pth` file in that environment is not read through `PYTHONPATH`, which is one reason
  `install` confirms the imports. Two consequences of the app not being a virtual
  environment: the `PYTHONPATH` folders come before the standard library on `sys.path`, and
  the build's own global site-packages (Homebrew's, with its `.pth` files) loads too. So a
  module in either that shares a name with one the relay imports wins, and the confirm
  run, which only imports, cannot tell.
- **Its build.** `install` checks `~/Applications` (making it when missing, never
  chmodding it, refusing a link, another user's, a group- or world-writable folder, or
  another volume), rebuilds the app every time in a staging folder in the relay's data
  folder, and runs the staged copy once, as the agent will, importing `mutagen`,
  `referencing`, `ssl`, and `sqlite3`; only a copy that passes is swapped into
  `~/Applications`, in one atomic step, and registered with LaunchServices
  (`lsregister -f`), so a failed build leaves the installed app as it was. It refuses an
  interpreter that is not a framework build or has no launcher, and an absent signing
  setting, before building anything. The identity never appears in any output, and
  `codesign`, `sips`, `iconutil`, and `lsregister` run from their fixed system paths,
  never from whichever program of that name is first on `PATH`.
- **Earlier copy.** Earlier versions installed Listensmith Relay.app in the relay's
  folder inside the store's data folder. Once `install` has confirmed the agent on the new
  path (or `uninstall` has removed the agent and the app), it retires that earlier copy —
  unregistering it with `lsregister -u` and deleting it — only when its
  `CFBundleIdentifier` is `local.listensmith.relay` and no readable agent plist in
  `~/Library/LaunchAgents` still names it. If an earlier copy remains, `status` reports it
  as needing attention (exit 1) and says why it was kept or to run `install` again to
  retire it.
- **Its icon.** The bundle carries `AppIcon.icns` in its `Resources` folder, named by
  `CFBundleIconFile`. The build makes it from the committed drawings in `icon/`
  (`app-icon.svg`, with `app-icon-small.svg` for the smallest sizes) through signed_app's
  `app_icon`, in a private folder beside the staging folder, never inside it, named so that a later
  install's sweep removes it if this one is killed, and removed afterward. That step runs Inkscape, `sips`, and `iconutil`, so
  Inkscape is a prerequisite of `install`
  (found through `$INKSCAPE`, then on `PATH`, then as the macOS app); a missing or failing tool is an
  `InstallError` naming it, and the installed app stays as it was.
- **When to reinstall.** Within one Python minor version the copy's code never changes, so
  a Homebrew patch upgrade needs nothing. A move to a new minor version (3.14 to 3.15, say)
  needs `install` again, from an environment on the new version.
- **What the grants attach to.** The firewall and iCloud Drive grants belong to the app's
  signature, not to `relay.py`, and the app is a general Python launcher: any process
  running as the same user can start it with `-c`, a script of its own, or a module left
  in a `PYTHONPATH` folder, and that code runs under both grants. Homebrew's Python.app,
  which held the grants before the app, was just as open. Code already running as the
  same user is outside what the relay defends against.
- **Your part.** The move to `~/Applications` is a new path to the firewall and TCC, so
  the first run after it is supervised and any firewall or iCloud Drive prompt naming
  "Listensmith Relay" is yours to answer at the Mac; no command here reads or changes
  firewall or privacy settings. Whether those grants survive the next Homebrew upgrade is
  not yet measured.
- **Icons.** The page's tab icon and home-screen icon are `live/icon.svg` and
  `live/apple-touch-icon.png`, served from `/live/`. The app's own icon is in its bundle.

### install and uninstall

The store installs first: `python listensmith.py store install` makes the token every write
carries, and `install` refuses, writing and loading nothing, until that token reads.
`install` refuses a `relay.py` in a linked git worktree, since such a checkout is often
removed with its branch, and the agent would then run nothing. The music roots are each
`--music-root` given (`~` and a relative path made absolute), else linernotes' albums
folder; with neither it refuses, and so it does for a root that is not a folder. The
`.local` name is `--local-name`, lower-cased, else the Mac's `LocalHostName` from
`scutil --get LocalHostName`, lower-cased, with `.local`. The scrobbler script is
`--scrobbler` when given (expanded and checked to be a file), and omitted from the config
when left out (`install` never searches above the checkout for one). A config already
there keeps its port, idle window, and bind. `--bind` is recorded as the config's `bind`,
the one address the agent's `serve` listens on: `install --bind 127.0.0.1` keeps the installed
relay to this Mac, and `--bind ""` opens it to every interface again. Left out, a
reinstall keeps the bind already recorded, so the reinstall `status` asks for never opens
a relay bound to this Mac to the network; a first install binds every interface.
`install` prints the bind it recorded. `--bind` takes `127.0.0.1` alone, and so does the
config's `bind`: the scrobbler, the Monitor, and the other clients post to `127.0.0.1`,
so any other address, `::1` and the rest of 127.0.0.0/8 included (macOS gives no other
127 address to bind), would stop their writes, and is a usage error (exit 2) that says
so. `serve --bind` by hand still takes any address. Once
the token reads, it builds and swaps in Listensmith
Relay.app (above), so a build that fails writes no config and loads nothing. The config is
then written, every value checked, and the file refused inside a git work tree, and the
keep-alive agent `local.listensmith.relay` is loaded through `launchd_agent`, confirmed by
its read-back. It runs `relay.py serve` under the app's executable, with `PYTHONPATH` set,
and logs to `relay/logs/relay.{out,err}.log` in the store's data folder. `install` prints
the app's path and the page's addresses. `uninstall` unloads the agent, removes its plist,
then the app, and says so; the config stays.

### Windows runtime parity

On Windows, `serve`, `install`, `uninstall`, and `status` run without `os.getuid()` or
`launchctl`. `serve` starts directly on `127.0.0.1:47832` with empty `roots` and no
`local_name` when `relay.toml` is absent. `install` verifies the store token, registers
`local.listensmith.relay` in Windows Task Scheduler under `\LocalAgents\` running
`pythonw.exe <listensmith.py> relay serve`, starts the task, and polls `GET /now` on
`127.0.0.1:<port>` until it answers (`exit 0`, or `exit 1` on readiness timeout). It does
not write `relay.toml` and refuses `--music-root`, `--local-name`, `--bind`, and
`--scrobbler` with exit `2`.
`uninstall` removes the Task Scheduler task while keeping `relay.toml`. `status` reports
the Task Scheduler task state alongside the `GET /now` loopback probe (`exit 0` running,
or disabled and stopped; `exit 1` enabled/absent and stopped; `exit 2` unreadable
`relay.toml`; or `exit 75` timed out).

### status

`status` checks the agent's plist and the config (either absent is not installed, an
unreadable config cannot be judged: both print "CANNOT JUDGE", exit 2), then the agent
(anything but loaded needs attention; no answer in time cannot be judged), the app (a plist that cannot be read, a plist whose
program is not Listensmith Relay.app's executable, an app that is missing, or an earlier
copy left in the relay's data folder needs attention, and says to run `install` again; `--json`
says instead that Claude can do it on request),
each music root (a non-folder needs
attention), and the token (unreadable needs attention). It prints the verdict, each reason, the page's
addresses, `http://<local_name>:<port>/` for the tablet and `http://127.0.0.1:<port>/`
on the Mac (with a `bind`, only that loopback address), then a table of rows, among them `bind`, the config's
address or `every interface`, and each music root as a `music root` row with the home written as
`$HOME` and its state (`present` or `missing`). `--session-check` prints one line per reason, the home written as `$HOME`, and
nothing when healthy or when the plist is absent; a check that
fails is one line naming its type, never a traceback, and every git and launchctl call
is clamped to what remains of `SESSION_BUDGET_S`, so a hook run at the start of each
session stays quick.

In a session check a launchctl call also gets the short `SESSION_CALL_TIMEOUT_S`; in every form, an agent
launchctl gave no answer about in time reads `was not checked`, which cannot be judged.
A config git was too slow to check reads `was not checked` too, and the checks after it go on
with the values it states. When running out of time is the only thing wrong (that call, or
git's while the config is checked), `status` exits 75 in both forms; any other problem keeps its own code (*Status* in
[store.md](../store/store.md)).

`--json` prints the same report as the one JSON object the store's `status --json`
prints (*The JSON form* in [store.md](../store/store.md)), with `tool` `relay` and each
page address a `["page", <address>]` row after the others, and exits with the text form's
code; `--json` with `--session-check` is refused, exit 2. Its git and launchctl calls
are clamped to the store's `JSON_BUDGET_S`, under the Monitor's 60-second limit on a
status command, and the launchctl call to `BUDGETED_CALL_TIMEOUT_S` as well.

## The config

`~/.config/listensmith/relay.toml`, which `install` writes on macOS. A missing file means
the relay is not installed on macOS `status`, while `serve` (and Windows `status`) falls
back to loopback streaming defaults (`127.0.0.1:47832`, `roots = []`, no `local_name`).

| Key | Required | Rule |
| --- | --- | --- |
| `roots` | no | A list of absolute folders (empty `[]` allowed for streaming-only hosts; `[]` when unset), the music the relay reads lyrics and art from. |
| `local_name` | no | One lower-case DNS label ending `.local`, the name a page's `Host` header may carry; omitted when unset (`127.0.0.1` and `localhost` still work on loopback). |
| `port` | no | What the contract's `check_defaults` accepts as `relay_port`, beside the store's port as `store_port` (its `store.toml`'s, else the contract default): 1024 to 49151, and not the store's; the contract's `relay_port` when unset. |
| `idle_after_seconds` | no | 60 to 86400; five minutes when unset. |
| `bind` | no | `127.0.0.1`, which `serve` then listens on alone, as `install --bind` checks it; every interface when unset. `install` writes it from `--bind`, keeps it on a reinstall without `--bind`, and leaves it out after `--bind ""`. |
| `hide_lyric_lines` | no | A list of regular expressions; a lyric line any of them finds is hidden from every served lyric, timed or not, and the files are never changed (`rl_credits`). Unset is the defaults: a credit label and its colon, Chinese or English (`作词：`, `Written by:`), or a line that is only a URL. A list replaces them, `[]` hides nothing, and a pattern that will not compile is refused by its place. Written only when it differs from the defaults; a reinstall keeps it. |
| `scrobbler` | no | An absolute path to the scrobbler's `scrobbler.py` for `/status`. When set, `/status` runs it first as the Scrobbler piece; when unset, the Scrobbler row is omitted. Written only when set. |

Any other key is refused as unknown. The retired `layouts` key (item 55) is refused by
name instead, as `relay.toml: layouts: retired; set the live page up on each device (open
it, tap, Layout)`, since each device now sets up its own page.

The contract's check keeps every port below the ephemeral range macOS hands out to
outgoing connections, and the relay applies it to the port you write into the config as
to the default, as every tool checks its overrides
([contract.md](../contract/contract.md)).

The file is written atomically, mode 0600, in a 0700 folder, every string through the
store's `toml_string`. The work-tree
check asks git about the file's folder, not the file: git's `-C` cannot enter a file, and
a file is in a work tree exactly when its folder is.

## The endpoints

### Who may call what

| Route | Peer | `Host` | Else |
| --- | --- | --- | --- |
| `POST /1/submit-listens`, `POST /1/lyrics-offset`, `POST /1/now-playing-supplement` | loopback | `127.0.0.1:<port>`, `[::1]:<port>`, or `localhost:<port>` | 403 |
| every `GET` | a home network | an IP literal, or the configured `.local` name in any case, with `:<port>`; also `localhost:<port>` from loopback | 403 |

Every read takes the same checks, `/track-facts/<key>` and `/status` included: they are
read by the home network, as `/recent` is.

A read and a write each carry exactly one `Host`; none, or two, is refused as a `Host` the
relay does not know (for a write, as not its loopback origin). The two read refusals say
different things: a peer off the home networks gets "reads come from the home network
only", and a `Host` the relay does not know gets "reads name this relay by its address or
local name". `localhost` is accepted only from a loopback peer, so the page opens at
`http://localhost:<port>/` on the Mac itself while a home device must use the `.local`
name or an address.

The home networks are the three RFC 1918 blocks, IPv4 link-local, IPv4 loopback, `::1`,
`fe80::/10`, and `fc00::/7`, written out rather than taken from `ipaddress`'s
`is_private`, which also counts the documentation and benchmarking ranges. An
IPv4-mapped IPv6 peer is judged as the IPv4 address it wraps. A name the relay was not
configured with is refused, which is what stops a page rebinding some name to a home
address, and an IP-literal `Host` must lie in the home networks too. A read is also
403 when any `Sec-Fetch-Site` it carries is other than `same-origin` or `none`
(`cross-site`, `same-site`, or a value a browser adds later), or when it carries an
`Origin` other than `http://` and its own `Host`, so another site's page open on a home
device, from a browser that sends `Sec-Fetch-Site`, cannot hold the stream's places.
A link from another site's page is refused too; open the page from a bookmark or by
typing its address. A read with neither header (an older browser, or curl) is allowed.
That gap was reviewed and accepted: on a browser that sends neither header, another
site's page can hold stream places, but cannot read anything, because each track's keys
are random and the browser keeps the answers from that page.

The write path then checks the token (401), the body length against the contract's
`MAX_LISTEN_SIZE` (413, or 400 for a missing or bad length or a `Transfer-Encoding`), and
the contract (400 with the findings). A Host or token refusal reads a body within the cap
first, so the client sees its answer rather than a reset; a peer refusal reads nothing, so
a peer off loopback cannot hold a thread by promising a body it never sends.
Success is 200 `{"status": "ok"}`. The server refuses to start with an empty or non-ASCII
token. Both writes share these checks, in this order, through one helper
(`RelayHandler.guarded_body`); only the body cap differs.

### The lyrics nudge

`POST /1/lyrics-offset` takes `{"key": "<the now frame's key>", "step":
"earlier" | "later" | "reset"}`, exactly those two keys, within 512 bytes
(`rl_offsets.MAX_REQUEST_BYTES`). `earlier` adds `rl_offsets.STEP_MS` (250 ms) to the
track's saved nudge, so lyrics show sooner, `later` subtracts it, and `reset` sets it to 0;
the nudge stays within 60 seconds either way, and clients send the word, never a number.
The answer is 200 `{"lyrics_offset_ms": <the new nudge>}`; 400 for a malformed body or an
unknown step; 404 for a key the track table no longer holds; 409 for a stream, a track with
no timed lyrics, or a full table; 500 when the table cannot be saved, the problem named
`offsets_unwritable` and nothing changed.

A served stamp is `max(0, stamp_ms - (tag_ms + nudge_ms))`, `tag_ms` the `.lrc`'s
`[offset:]` tag (*The `.lrc` reader* in [relay-reads.md](relay-reads.md)), each part
clamped first, and the nudge applies to a timed `.lrc` or SYLT alike, never to untimed
lyrics. On success the track is held again under the same key with no encoded answer, so
the next `/lyrics/<key>` carries the new timing, and when it is the followed track the
`now` frame is pushed again carrying `lyrics_offset_ms`.

The nudges live in `~/.config/listensmith/lyric_offsets.json`, `{"version": 1,
"offsets": {"<file path>": <ms>}}`, owner-only and replaced atomically, never in the
music library. Only file tracks are keyed, an entry back at 0 is removed, and the
table holds at most 10,000 tracks and 1 MiB: a new track past either is refused, while
changes to existing ones still work. `serve` reads it once; each change rewrites it. A
missing file is an empty table; one unreadable, over the cap, not JSON, or wrongly shaped
is an empty table too, named by class (`offsets_unreadable`, `offsets_malformed`) in the
log, and is replaced on the next change.

### A submission body

A body must be standard UTF-8 JSON that passes the contract. `NaN`, `Infinity`, and
`-Infinity` are refused at decode, as the store refuses them: the contract's bounds never
reject `NaN`, and the page could not parse one. A valid `single` or `import` is refused
with "listens go to the store", after the contract check, the order the store uses for its
own mirror rule. The findings are the contract's `path: message` lines; they go back to the
client and never into a log, because they can quote client text.

### What each read answers

| Route | Answer |
| --- | --- |
| `/`, `/live/<file>` | One of `STATIC_FILES` (page files and the two icon images), read once at start (a missing one stops the start), `Cache-Control: no-cache`; JS as `text/javascript`, images as `image/svg+xml` and `image/png`. Nothing else under `live/` is reachable. |
| `/events` | A `build` event at once, `{"id"}` naming the page's files as read (`rl_resources.build_id`: a short SHA-256 of their names and bytes, so unchanged files keep their id across a restart), then the current view, then each newer frame, then `: keepalive` after `KEEPALIVE_S` of quiet, until the page goes. Past `MAX_CLIENTS` open streams, 503. |
| `/now` | A one-shot JSON snapshot of the current view (`view_json(relay.current_view())`) plus `clients_seen` (map of client name to last-seen epoch seconds, updated on `playing_now` POSTs and optional `X-Listensmith-Client` headers on `GET /now`), `application/json` and `Cache-Control: no-store`, under the same `read_is_allowed()` guard as `/events`. |
| `/recent` | The idle screen's cover wall: `{"albums": [{"key"}], "last": {"title", "artist", "ago_seconds"}}`, the store's newest albums newest first, at most `RECENT_MAX`, each under an opaque key the recent table (`rl_recent`) mints and keeps while it holds the album, and the newest listen's title, artist, and seconds since it was heard. `last` is absent when the store holds no listen; an absent, locked, or unreadable store answers `{"albums": []}`. Read at most once per `RECENT_TTL_S` and shared by every request in that window (*How many at once*), `no-store`. |
| `/cover/<key>` | A listed album's art, read on each request in the art order (*Art* in [relay-reads.md](relay-reads.md)) from its newest listen's file, with the art's sniffed type and cache header; 404 when the key is unknown or the album has none, and 503 when every cover read slot stays taken (*How many at once*). |
| `/lyrics/<key>` | `{"kind": "timed", "lines": [{"ms", "text", "words": [{"ms", "text"}]}]}`, `{"kind": "untimed", "text"}`, or `{"kind": "none"}`, timed stamps shifted by the `.lrc` tag and the saved nudge (*The lyrics nudge*). Encoded once per resolved track and nudge (`Tracks.lyrics_body`) and reused, so many peers cannot each force a fresh encode of a large answer; the kept answer counts against the table's byte budget. |
| `/art/<key>` | The art bytes the track table holds, with their sniffed type and `Cache-Control: private, max-age=86400`; 404 when the track has none. |
| `/artist/<key>` | `{name, summary, page_url, photo, credit}`, the shape in *The artist the page receives* ([relay-reads.md](relay-reads.md)); 404 unless the view's `artist` is true, lyrics or not (P13). The trust boundary is unchanged: the same GET with the same peer and `Host` checks, and the same record already served to the home network when a track has no lyrics. |
| `/artist-photo/<key>` | linernotes' photo file, read through `rl_files` at the art cap and sniffed, with the art's cache header; 404 unless the view's `artist` is true, and when absent or not an image. |
| `/album/<key>` | `{"format": 1, "artist", "album", "year"?, "summary"?, "page_url"?, "tracks": [..]}`, linernotes' album notes as the track table read them (`rl_answers.album_json`; a part not held is left out, `tracks` is `[]` when unknown); 404 unless the view's `album` is true. |
| `/song/<key>` | `{"format": 1, "artist", "title", "writers": [..], "producers": [..], "featuring": [..], "summary"?, "page_url"?}`, linernotes' song notes (`rl_answers.song_json`; each list always, `[]` when unknown); 404 unless the view's `song` is true. |
| `/track-facts/<key>` | `{"format": 1, "track", "album", "artist", "first_played"}`: counted plays (`store_count.is_counted`, corrections applied) of the shown track, its album, and its artist since the store began, and the epoch seconds the track's first counted play started; `album` is `null` for a track whose record names no album, `first_played` `null` before a counted play. *Track facts* below says how it is counted and read. 404 for a key the table no longer holds; 503 `{"code": 503, "error": "store unreadable"}` while the store has never been read, rather than zero plays. |
| `/status` | `{"format": 1, "pieces": [{"tool", "name", "verdict", "summary", "rows": [[label, value]]}]}`: each piece's own `status --json`, the newest gathered answer, in the Monitor's order with its display names (*The status board* below); a slow piece adds `"slow": {"as_of", "verdict", "overdue_hours"}`; `"pieces": []` before the first gather. Never 404. |

A key the table no longer holds answers 404, as does a `/cover` key the recent table has
dropped. Every answer carries
`X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'self';
img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action
'none'` (`rl_resources.CSP`); JSON answers are `no-store`. Any method but GET and
POST is 405, a target that is not one leading `/` and a path is 400, and an HTTP/0.9
request is 400, answered as HTTP/1.0 so it carries the headers above.

### How many at once

The relay handles at most 64 connections at once (`MAX_CONNECTIONS` in `rl_server`),
since each open stream keeps a thread, and at most 16 of them may be event streams
(`MAX_CLIENTS` in `rl_events`). A connection past the first bound is closed without
an answer, and its slot comes back when a thread ends; a stream past the second is 503,
which the page retries on its own schedule ([live.md](../live/live.md)). Each read or
write on a request's socket waits at most `REQUEST_TIMEOUT_S`, so a silent client frees
its thread, and a request line with its headers must arrive within `HEADER_DEADLINE_S` in
all (the store's `store_deadline`, whose handler `RelayHandler` subclasses), so a client
sending one byte per timeout cannot hold its slot either; past it the connection closes
unanswered. The deadline lifts once the base header parse ends, whether it returned or
raised, so a body or a stream keeps the per-read timeout; a request refused before that
parse (an HTTP/0.9 line, an over-long line) closes with the deadline still set. One peer off this Mac holds at most
`MAX_PER_PEER` connections (`rl_serving`), a peer being an IPv4 address (a mapped one
counted with the plain one) or an IPv6 address under any zone. This Mac's loopback
addresses, counted together, hold at most `LOOPBACK_MAX`: its page loads its modules in
parallel beside two held streams (its own and the Monitor's), which a shared cap of 8 reset,
and a hostile page in a browser here reaches the relay from loopback too, so the
network always keeps the rest of `MAX_CONNECTIONS`. The listen backlog is `MAX_CONNECTIONS`
too, so connections arriving at once wait to be accepted rather than being reset by the
kernel, as socketserver's default of 5 did to the same page. IPv6 is keyed by the full address, not its /64, because a home network's /64
holds every device on it; a device that takes a fresh address per connection escapes
`MAX_PER_PEER`, and the bound on it is `MAX_CONNECTIONS` with the loopback reserve. Off
loopback every answer but a live stream closes its connection, and a peer off loopback
may take all but `LOOPBACK_SLOTS` of the connections, so no flood from the network can
take every slot or block the scrobbler's write. The reserve protects that write against
network peers only: a local reader shares `LOOPBACK_MAX` with it, bounded by the header
deadline.
`tests/test_rl_soak.py` holds those bounds for minutes, on demand: with
`LISTENSMITH_SOAK=1` it fills the network's slots and more with slow clients while this
Mac's reads, submits, and a large cover read slowly keep being served, then checks the
threads and descriptors recover and the memory stays bounded ([store.md](../store/store.md), *The soak*).

A `/recent` read walks the store's listens newest first until it holds `RECENT_MAX`
albums, about 200 ms for a store of 100,000 listens, and any home-network peer may ask in
a loop, so one read is shared: the recent table (`rl_recent`) reads the store at most once
per `RECENT_TTL_S`, a request that arrives while that read is in flight waits for it
rather than starting another, and every answer in the window lists the same keys, the
last listen's age counted at each answer. A refused read (a store locked past linernotes'
wait, say) is shared the same way, so the store is tried again once the window ends. The
relay does not see the store's writes, so a listen counted within the window shows at the
next read, never sooner.

A `/cover/<key>` read opens its album's newest file and reads its tags on each request,
for any home-network peer, so cover reads have their own bound (`rl_recent`): each peer,
keyed as the connection bound keys it, runs one at a time; the home network runs at most
`COVER_READS_MAX` at once; and this Mac's loopback runs one more beside those. Each waits
at most `COVER_WAIT_S` for its turn. So a peer looping one valid key holds one read, and
another device's page, or this Mac's own, still gets its turn. Several devices together
can still take the network's reads, and only this Mac's page keeps a turn of its own
then. One that gets no turn is 503, the answer the relay already gives when it sheds a stream, rather than 404, which
would tell the page the album has no cover; the page retries a failed cover once
([live.md](../live/live.md)).

### Track facts

`rl_facts` reads the store read-only, as `/recent` does: through `store_db.open_readonly`,
waiting at most linernotes' `READ_TIMEOUT_S` for a writer's lock, and refusing a store of
another schema. One read takes every play (`store_count.plays`) and tallies the counted
ones by track, album, and artist at once, so every key is answered from the same tally, and
the store is read again only when its files change (the database's or its write-ahead
log's size or time, `store_signature`): a new listen is a write, so it shows on the next
request after it lands. Names match by linernotes' `ln_names.name_key`, the key its cache
and covers use, so case, spacing, and punctuation do not split a count. A track is its
artist, album, and title, so one song heard on two albums counts apart on each, and the
counts never read more plays of a track than of its album. A refused read (a locked store,
another schema) is named by class, answers the last tally, and is tried again once the
files change. Before any read has succeeded there is no tally, and `/track-facts/<key>`
answers 503 rather than claim zero plays; a home with no store yet reads as an empty one,
zero plays, since that is true.

### The status board

`rl_health.StatusBoard` runs each piece's own `status --json` as the Listensmith Monitor's
`StatusCommands` does: `<python> <scrobbler> status --json` first for the scrobbler when
`relay.toml` sets `scrobbler` (omitted when unset), then
`<python> <listensmith.py> <tool> status --json` for the relay, the store, and linernotes,
the interpreter being the relay's own (under the agent, Listensmith Relay.app, whose
`PYTHONPATH` each command inherits). Each command
runs through `bounded_run`'s `stream_bounded`, which kills its whole tree past
`COMMAND_TIMEOUT_S` (60 s, the Monitor's limit), on the board's one refresher thread, never a
request's; its output is read to `MAX_ANSWER_BYTES` at most, and past that the tree is killed
and the answer refused. `/status` answers
the newest gather at once and, when that is `STATUS_TTL_S` (30 s) old or older, asks the
refresher for another, so the pieces are asked at most once per 30 s however many pages ask,
and never while none does. `serve_until_stopped` starts the refresher and closes it with
the server; `close` stops it between commands and waits for it at most `CLOSE_WAIT_S`
(3 s), then spends at most the tree kill's own limit (10 s) killing, so a stopping relay
ends inside launchd's 20 s grace: a command still running
then is abandoned with its thread, a daemon, and `close` kills that command's tree itself
(`TreeRunner.cancel`). The kill must be the board's: each command runs in a session of its
own, beyond launchd's kill of the relay's process group, and the daemon thread that would
have killed it at its timeout dies with the relay first. Each answer is read as the
Monitor's `HealthJudge` reads one: one that cannot start, is not status JSON
(past `MAX_ANSWER_CHARS` characters included), names another tool, or disagrees with its
exit code is a `cannot judge` piece whose summary says why in the Monitor's words, with no
rows. Any other failure of one command is that piece's `cannot judge`, named by class, so
the refresher lives on.

Slow is not broken, as in the Monitor (`rl_patience`). A command stopped at its limit, or a
tool's own answer with exit 75, says nothing about its piece, so the piece keeps its last
answer, good or bad, with its verdict and rows, and gains `slow`:

| Part of `slow` | What it holds |
| --- | --- |
| `as_of` | When the last answer came, epoch seconds; `null` when there was none. |
| `verdict` | That answer's verdict; `null` when there was none. |
| `overdue_hours` | Whole hours counted without an answer, from the first; `null` before that. |

With no earlier answer the verdict is `waiting`. Once an hour counts without one it is
`needs attention`, whose summary keeps the words of a last failure. Any answer the tool
itself gives, a failure included, ends the wait and shows once its gather is done.

The hour is counted on a clock that stops while the Mac sleeps. The board asks only while a
page watches, so the time after an answer may be time when nobody asked: the first slow
check after an answer adds at most `MAX_STEP_S` (7 minutes), and an answer from yesterday
is not overdue the moment a page opens. From one slow check to the next the awake time
counts in full, whether or not a page asked in between, so a hung piece turns
`needs attention` even when a page opens only briefly, now and then. A piece that never
answered counts from its first slow check.

The answers are held in memory, so after a restart a slow piece reads `waiting` until it
answers. `format` stays 1: a page that does not know `slow` draws the verdict and the rows
as ever.

### The log

One line per answer: the method (`GET`, `POST`, or `<other>`), the route class (`submit`,
`supplement`, `lyrics-offset`, `page`, `live`, `events`, `now`, `recent`, `status`, `lyrics`, `art`, `artist`,
`artist-photo`, `album`, `song`, `track-facts`, `cover`, or `<other>`), and the status, as the store's is. An event stream whose page goes away ends quietly: the stream
catches the socket error and returns, since a tablet on Wi-Fi drops its stream routinely.
A client that vanishes mid-answer on any other route (a reset, a broken pipe, an abort) is
logged as `client gone <type>`, so an expected drop never reads as a fault. Any other unexpected exception is
`error <type>`, and a problem the track table, the recent table, or the fetch worker names is
`problem <class>`, through `rl_serving.problem_logger(log)`, as is a problem with the
lyrics nudge table. No path, key, header, body,
artist, or title reaches the log.

## How a view is made

### The feed state

`rl_feed` is the feed state as a pure state machine: no threads, no I/O, and no clock of
its own. `Feed(stale_after_s=..., idle_after_s=...)` takes the contract's
`stale_after_seconds` and the config's `idle_after_seconds`.

| # | Call | What it does |
| --- | --- | --- |
| 1 | `accept(record, now)` | Keeps the record as its player's newest, with `now`, the relay's time of arrival. An event from any player makes it the followed one. |
| 2 | `advance(now)` | The only call that hands over: a followed player gone idle (stopped, or silent for `idle_after_s`) hands over to the player with the newest event whose record is `playing` or `buffering` and not stale, if any. |
| 3 | `shown(now)` | `idle`, `paused`, `stale`, or `playing` for the followed player: `idle` once it stopped or has been silent for `idle_after_s`, else `paused` for a paused record, else `stale` once silent past `stale_after_s`, else `playing`. A pure computation. |
| 4 | `followed()` | The followed player's newest record, or None before any arrives. A pure read. |

An event (`is_event`) is a player's first record, a new `ls_play_id`, a change into
`playing`, or a position more than `SCRUB_TOLERANCE_S` from where the previous record
predicts. A change from `buffering` back to `playing` counts, so a player recovering from
a buffering blip takes the display. `position_at(record, now)` is that prediction:
playing and buffering records run forward at their rate, capped at a known duration and
never backward; paused and stopped ones hold.

A record is aged on the relay's clock, from its arrival, never from `ls_measured_at`, so
the Mac's clock and the relay's never mix; `measured_at` is read only to predict a
position on the Mac's own clock. The newest record to arrive replaces its player's
previous one. A `buffering` record shows as `playing`, goes stale like one, and is handed
over to like one.

The feed holds at most `MAX_PLAYERS` players: past it the oldest by event order is
dropped, never the followed one, and `advance` forgets every idle player but the followed
one, so a later record from it counts as a first one and takes the display. A player
dropped past the bound while still playing likewise retakes the display on its next
record. `players()` names those held, and `arrival_of` answers when each one's newest
record arrived, the one source of arrival times the relay rebases positions by.

### The track table

A track's identity is `("file", ls_file_path)` for a local file, else `("stream", catalog ID
or "", artist, album or "", title)`. Its first record is read in full and every later one
answers from the table: the file path is confined by `resolve_inside`, then the tags, the
lyrics, the art, and the artist's cached record are read. A path refused
or missing reads no file at all and looks the art up as a stream would, so a cover
linernotes holds still shows. The table holds the `CAPACITY` tracks resolved most recently,
and no more than `HELD_BUDGET_BYTES` of their art and encoded `/lyrics` answers together,
since either can be tens of megabytes for one track: past either bound the least recently
resolved tracks drop, though the newest always stays. A kept answer is read without a lock,
and each track encodes its own under a lock of its own, so one track's encode never holds up
another's answer. Each is held under a key of `k_` and 16 random hex digits; a key it has
dropped answers None. One lock guards the table, and the files are read outside it.

Every track reads linernotes' local cache for its artist, lyrics or not (P13, overriding
M15's "only when there are no lyrics" for this local read only), and the same way for its
album notes (`ln_read.album_info`, only when the record names an album) and its song notes
(`ln_song_read.song_info`). `album` is true when the album notes hold a year, a summary, a
page link, or track titles, and `song` when the song notes hold a credit, a summary, or a
page link; `/album/<key>` and `/song/<key>` answer only then. linernotes fetches a
play's album and song notes about a minute after it is stored, after the track was
resolved, so each held track is stamped (on a monotonic clock) with when its notes were
read: a later record of a held track lacking its album notes (when its record names an
album), its song notes, or its artist record, once that stamp is `NOTES_RECHECK_S` (60 s)
old, reads the missing ones again outside the table's lock and restamps the track whether
or not it found any. A part found replaces the held copy, under the same key, and the
submit that carried the record pushes the changed `album`, `song`, or `artist` flag;
every record but a stop is resolved, heartbeats included. Each held track
also keeps the names its record played it under, which `/track-facts/<key>` counts by. Egress is unchanged: only
a lyricless track's artist goes to the fetch worker (`wants_fetch`).
`refresh_artist(name)` re-reads linernotes for every held track by that artist, lyrics or
not, and answers the keys whose artist changed, which the caller pushes as fresh `now`
events. When linernotes refuses that read, the class is named and every track stays as it
was. `artist` is true for a track whose artist holds a summary, a page link, or a photo,
lyrics or not, and `/artist/<key>` answers only then. `artist_panel` keeps the page's
fallback step: true only when `artist` is and the track has no lyrics, so an artist held
as `review` or `no_match`, with nothing to show, leaves the page on large art alone.

Every failure goes to `on_problem` by class only, never by a path, artist, or title:
each tag problem, the two sidecar classes (both in [relay-reads.md](relay-reads.md)), and
the type name of linernotes' `OverrideError` or a sqlite error. After either of those the track resolves without
the part that failed; any other exception propagates.

### The view and when it is pushed

`Relay` settles the feed at the relay's time on every call (`Feed.advance`), resolves the
followed record's track when it is a new one, and builds the `View`. Its `position_s` is
the record's position advanced by the time since the record arrived, on the relay's clock.
`submit` and the one-second `tick` push a `now` frame only when the shown state, the
followed record or its track info changed: a heartbeat of the followed player pushes a
fresh position, another player's heartbeat pushes nothing, and a hand-over between two
playing players pushes although the shown state stays `playing`. `current_view`, which a
new stream receives first, pushes nothing. `submit` reads a new track's files before it
takes the relay's lock, so a slow first read holds up neither the tick nor a new
page; a stop reads none.

Every view carries `ended`, the one end signal both views display (the rule is in
[contract.md](../contract/contract.md), *The view the relay serves*): `rl_feed.is_ended`
at the view's rebased position, with the contract's `end_tolerance_seconds`, which
`serve` reads through `contract.load_end_tolerance()`. Only the player decides, never the
lyrics; an idle view is never ended. `ended` is part of what "changed" compares, so a flip
pushes. Each view built also notes when, on the relay's clock, a running track not yet
ended reaches its end (`rl_feed.seconds_to_end`: the distance to the duration minus the
tolerance, divided by the rate), and the tick thread waits `Relay.next_wait`, given
`rl_server.TICK_S`: the lesser of a tick and that moment, so the ended view is pushed when
it falls due rather than up to a tick late. A paused or stopped track, or one of unknown
duration, sets no deadline. Each settle clears the deadline before anything that can
raise, and after a tick that raised the thread waits a whole `TICK_S` without asking, so
a failing tick never spins the thread.

On each new play of the followed player (a new play ID, or a new track) of a lyricless
music track whose artist linernotes holds nothing for, or holds as `failed`, the artist
goes to the fetch worker, so a failed artist is retried on its first new play after its
retry time, since the worker leaves linernotes' backoff in place (*Retries* in
[linernotes.md](../linernotes/linernotes.md)).
`on_artist_held`, the worker's `on_done`, re-reads the artist's held tracks, lyrics or
not, and pushes when the followed track's view changed.

The hub keeps only the newest unread frame per page, so a slow tablet skips and never
queues. `serve_until_stopped` runs the tick thread (one bad tick is logged by type and the
ticks go on), and on SIGTERM or SIGINT calls `Relay.close`, which closes the hub, ending
every stream at once, and stops the fetch worker, then closes the socket. A start that
cannot bind calls it too.

### The view samples

`live/fixtures/views/` holds one invented `now` event per shown case. The relay's suite
proves each is `view_json` of the view its fixtures build, so the page's tests read the
relay's real output shape.

A `now` event's `track` object holds `artist`, `title`, and `media_type`, plus `album`,
`duration_seconds`, `year` (an integer, the record's `ls_year`), and `favorited` (a
boolean, the record's `ls_music_favorited`, Music.app's heart as read when the play
started), each only when the record carries it. A key the record leaves out is omitted,
never sent as `null`; a `false` favorited is sent. Beside `key`, `lyrics`, and `art`, a
track's event carries two booleans: `artist`, whether an artist record worth showing
exists, lyrics or not, and `artist_panel`, whether the page's fallback step shows it
(no lyrics). Every event, an idle one too
(`{"state": "idle", "ended": false}`), carries the boolean `ended`. A track's event
carries `album` and `song` beside `key` (not the `track` object's album title), each
`true` only when linernotes holds notes worth showing for it and left out otherwise, as
the page reads a missing one as false. It also
carries `lyrics_offset_ms`, its saved nudge in integer ms, only when that is not 0;
clients read a missing one as 0, and refetch `/lyrics/<key>` when it changes for the
same key.

## Personal data

Real listens, artists, titles, paths, lyrics, and images never enter this folder:
every one in a test, fixture, or sample is invented, and the audio and images the tests
and the sample need are generated at run time.

What reaches the home network is what is playing, to any home-network peer with no token:
the artist, title, album, duration, media type, year, and favorited flag in each
`now` event, the position and state, the lyrics, the art, and the artist record's summary,
link, photo, and credit, with or without lyrics. Anyone on the home Wi-Fi who opens the
page sees it. The idle screen's cover wall adds a slice of listen history: the newest
albums (`RECENT_MAX`) as opaque keys and their art, and the newest listen's title and
artist with how many seconds ago it was heard. A shown track adds linernotes' album and
song notes and its track facts: how many counted plays the store holds of that track, its
album, and its artist, and when the track was first played. `/status` adds every piece's
status rows as its `status --json` prints them (counts, times, and paths with the home
written as `$HOME`, the music roots among them). No file path but those status rows, no
catalog ID, no play count beyond the shown track's, and no listen history beyond that
slice, leaves the Mac by the relay: a page URL carries
an opaque key, and the listen store is read only through linernotes' read-only opener
(`store_db.open_readonly`), never written. The log holds route classes, statuses, and
failure classes, never content.

A cover-wall key is opaque but not private: `/recent` lists every key to any home-network
peer, so any device on the network can read the last listen's title, artist, and age, and
the covers of up to `RECENT_MAX` recent albums, beside what is playing. The home networks
are every private address block (*Who may call what*), so a network that is not yours
but hands out private addresses, a hotel's or an office's Wi-Fi, say, counts as one. On
such a network, keep the relay to this Mac: `install --bind 127.0.0.1` records loopback
as the agent's address (*install and uninstall*), a later reinstall keeps it, and
`status` shows it as the `bind` row. Denying Listensmith Relay incoming connections in the firewall
(*The firewall prompt*) does the same without a reinstall.

What leaves the house is linernotes' doing, not the relay's: an artist fetch hands
linernotes the artist's name and the album title, which it compares on the Mac with what
MusicBrainz returns, and what goes out is what linernotes' own *What leaves the Mac*
section lists ([linernotes.md](../linernotes/linernotes.md)). `serve --no-fetch` sends
nothing.

## Known limits

- **No HTTPS.** The page is plain `http`, so the tablet's browser offers no screen Wake
  Lock and the tablet's own settings keep it awake ([live.md](../live/live.md)). HTTPS
  with a self-signed certificate is not built.
- **No pinning to a player.** Every page follows the newest event; pinning a page to
  one player is not built.
- **Symlinked folder covers are skipped.** A folder cover is never followed through
  a symlink, so a library whose cover files are symlinks gets embedded art or the
  placeholder.
- **No reordering by player clock.** Arrival order wins, so a delayed older record from one
  player could replace a newer one; one Mac posting in sequence never does this.
- **An end due within a tick of a record may push up to a tick late.** The tick thread
  reads its next wait after each tick, so a record arriving less than a second before
  its track's end (a scrub to the last moment) is pushed ended on the next tick, not at
  the moment. A record already past the end is pushed ended at once by its submit.

## Modules

The modules under `src/` carry the `rl_` prefix, because linernotes' and `cover_art`'s
modules share `sys.path` with them.

| Module | Job |
| --- | --- |
| `rl_libs` | Puts linernotes' `src/` on `sys.path` and imports `ln_libs`, which adds the store, the contract, and `cover_art`, then adds the shared libraries the store's one lookup finds, and signed_app. |
| `rl_types` | The value types (`NowRecord`, lyrics, art, `TrackInfo`, `View`) and `view_json`, the object a `now` event carries. |
| `rl_host` | Every process-level fact (home, uid, pid, the interpreter build's facts, script, wall clock, launchctl, the git runner, the app build's tool runner, streams) behind one injectable `Host`. |
| `rl_config` | `relay.toml`, read, checked, and written. |
| `rl_credits` | `hide_credits`: credit lines dropped from served lyrics (item 48). |
| `rl_record` | A submission body into a `NowRecord`, or the contract's findings. |
| `rl_clients` | In-memory `ClientRegistry` for `clients_seen`, `X-Listensmith-Client` header sanitization, and `relay status` client formatting. |
| `rl_supplement` | `POST /1/now-playing-supplement`: validates podcast episode notes, show descriptions, and timed transcripts, and merges them into the active track. |
| `rl_lrc` | The `.lrc` reader, and its `[offset:]` tag. |
| `rl_offsets` | The lyrics nudge: the saved table, the request, and how stamps shift. |
| `rl_feed` | The feed state, and the end rule (`is_ended`, `seconds_to_end`). |
| `rl_roots` | `resolve_inside`, the roots check. |
| `rl_files` | `open_regular`, `read_regular_capped`, `read_text_capped`, and `sniff`, an image's type from its first bytes. |
| `rl_tags` | `read_tags`: SYLT, the unsynced lyrics, and the embedded pictures, through mutagen. |
| `rl_capped` | `CappedReader`, the capped file view mutagen reads through, and `BoundedZlib`, its bounded inflate. |
| `rl_art` | `art_for`, in the art order *Design rules* gives. |
| `rl_lyrics` | `lyrics_for`, in the lyrics order *Design rules* gives. |
| `rl_tracks` | `Tracks`, the track table. |
| `rl_notes` | Whether linernotes' artist, album, and song notes hold anything to show, and `Notes`, what a notes recheck found. |
| `rl_fetch` | `FetchWorker`, the artist fetch. |
| `rl_net` | Who may reach the relay: the home networks, and the `Host` each path accepts. |
| `rl_events` | SSE framing, and the hub that hands every live page the newest frame. |
| `rl_relay` | `Relay`: records in, one view out, pushed when it changes. |
| `rl_resources` | The page's files, read at start, and the JSON `/lyrics/<key>` and `/artist/<key>` answer. |
| `rl_answers` | The JSON `/album/<key>`, `/song/<key>`, and `/track-facts/<key>` answer. |
| `rl_facts` | Track facts: the store's counted plays, tallied by track, album, and artist, read again when the store changes. |
| `rl_health` | The `/status` board: each piece's `status --json`, gathered on its own thread. |
| `rl_patience` | `LastAnswers`: what a slow piece shows, its last answer, `waiting`, or overdue. |
| `rl_server` | The HTTP server: the writes' checks, the read checks, the log, and `serve_until_stopped`. |
| `rl_reads` | `serve_read`, the answer each read route gives once `rl_server` allows it. |
| `rl_serving` | The connection bound, the bind fallback, the problem logger, and the tick thread; log lines and stop signals are the store's `store_serving`. |
| `rl_routes` | Each route's path, and the class a request is routed and logged as. |
| `rl_cli` | What each command does; `serve` builds the relay and opens its server. |
| `rl_app` | Listensmith Relay.app: its names; the copy, relink, signature, and confirm run; and the swap, through signed_app. |
| `rl_agents` | The agent's plist, `install` and `uninstall`. |
| `rl_status` | `status`'s checks and the session-start lines; the report's frame is the store's `store_report`. |

`test_relay.py` runs every suite under `tests/`, with a floor per file so a suite that
stops loading cannot pass unseen. From the repository root, `python relay/test_relay.py`
runs them all.

Every app build test runs on fakes but one: `test_rl_app_live` builds the app into a
temporary folder with the real `otool`, `install_name_tool`, and `codesign`, signed ad hoc
so no signing setting is read, and runs the confirm import. It installs nothing and never
reaches launchd or the real home, and it skips, saying why, off macOS, under an
interpreter that is not a framework build, or without those tools.
