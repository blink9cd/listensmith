# Changelog

Notable changes to this project, newest first.

## 1.0.1 - 2026-12-29

### Fixed

- **Windows SMTC adapter (`windows_adapter`):** Handled `PlaybackState.Stopped` before
  blank-title guards so stopped sessions close eligible plays and emit `stopped`; enforced
  the 10,240-byte per-listen cap; quarantined permanently refused queue entries; bounded
  SMTC property fetches with a 5 s timeout; aligned `playbackRate` extrapolation and
  `StartTime` subtraction; hardened Win32 PID checks, config path normalization,
  `refused_count` validation, and rollback restarts.
- **YouTube Music extension (`ytm_adapter`):** Propagated `playbackRate` (`ls_rate`) through
  snapshot, engine, and records; clamped duration/position and enforced the 10,240-byte
  listen cap; enforced `redirect: "error"` and capped streaming reads in `transport.js`;
  guarded backoff resets with a generation epoch and `relayStatus` with monotonic request
  IDs; flushed `stopped` and eligible `single` records on token clear; emitted `paused`
  `playing_now` on ads.
- **macOS adapters & Monitor (`apple_music_adapter`, `spotify_adapter`, `podcasts_adapter`,
  `monitor`):** Enforced token file ownership/permission/format checks, `O_NOFOLLOW` reads,
  exclusive `0600` `flock` instance locks, streaming capped HTTP reads, off-`@MainActor`
  AppleScript execution with timeouts, SSE event caps, finiteness and overflow guards,
  piece-999 rollover, and shared hardened loopback `URLSession` configuration.
- **Documentation & packaging:** Reconciled `apple_music_adapter` and `icons/` across
  `README.md`, `pyproject.toml`, `.swiftlint.yml`, and `samples/README.md`.

## 1.0.0 - 2026-12-27

### Added

- Year-in-review and date-range listening analysis (`recap` role), emitting Markdown, JSON,
  and offline HTML reports.
- Historical listen importers (`import` role) for Spotify Extended Streaming History,
  Last.fm scrobble archives, Apple Music Privacy Exports, and Google Takeout YouTube Music
  watch-history exports, with deterministic deduplication.
- Undoable metadata cleanup suggestions and offline deep-cut analytics (`insights` role):
  On This Day, Forgotten Favorites, Album Listener vs. Track Hopper, and Skip Rate.
- Optional read-only Last.fm enrichment cache (`lastfm` role) powering offline Obscurity
  Score, Top Genres, and Cult Favorites, plus an optional outbound scrobbler bridge.
- Privacy-safe taste-card export, multi-source Blend matching, and offline 3×3 / 5×5 Album
  Collage and 9:16 Listening Receipt SVGs (`compare` role).
- Listensmith Studio (`studio` role), a loopback-only (`127.0.0.1`) GUI dashboard and
  guided setup (`studio init`) with full CLI parity.
- Native `WKWebView` Dock windows in Listensmith Monitor for **Open Live Page**,
  **Recap…**, and **Open Studio**, promoting Monitor into the Dock while open and
  returning to menu-bar-only on close.
- Platform adapters and Windows tray: `spotify`, `podcasts`, `windows`, `tray`, and the
  Chromium Manifest V3 YouTube Music extension (`ytm_adapter`), along with bundled
  `schtasks_agent`, `agent_scheduler`, `tray_kit`, and `desktop_notify` utilities.

## 0.4.0 - 2026-12-07

### Added

- Composable live-page tile layouts (`One`, `Two`, `Three`, `Four`) with an on-page Layout
  picker, per-device storage, shareable `?cells=` links via `Copy link`, and views for
  Cover, Lyrics, Artist, Album, Song, Track facts, Artist and album, Lyrics over cover,
  Recent wall, and Status. Cells with nothing to show display a quiet icon and note.
- Album notes (release year, track list, and English Wikipedia summary) and song notes
  (recording match, writers, producers, featured performers, and summary) in `linernotes`,
  fetched on first play and by `bulk`, with `review` listing and `override` rulings for
  album and song notes.
- Relay endpoints `/album/<key>`, `/song/<key>`, `/track-facts/<key>`, and `/status`, plus
  `relay install --scrobbler` to include the scrobbler row on `/status` when you run it.
- Lyrics timing nudge (`POST /1/lyrics-offset`) and `.lrc` `[offset:]` tag support: shift
  timed lyrics earlier or later in 250 ms steps, saved per track in
  `~/.config/listensmith/lyric_offsets.json` without editing music files, with optional
  timing controls in Listensmith Monitor.
- Credit-line filtering on served lyrics (`hide_lyric_lines` in `relay.toml`), hiding
  leading credit labels and bare URLs from timed and untimed lyrics without modifying files.
- Global hotkeys in Listensmith Monitor (Lyrics Earlier `⌃⌥⌘[`, Lyrics Later `⌃⌥⌘]`,
  Lyrics Reset `⌃⌥⌘\`, toggle menu-bar lyric line `⌃⌥⌘L`, Open Live Page `⌃⌥⌘O`) via macOS
  Carbon hotkeys (no Accessibility or Input Monitoring permission required), plus a Start
  at login switch (`monitor enable` / `monitor disable`) and a Show lyrics timing controls
  toggle.
- Icon generator (`icons/`) producing the crossed hammer and guitar-head SVGs and
  metadata-stripped PNG for Listensmith Monitor.app, Listensmith Relay.app, the live-page
  favicon, and `apple-touch-icon.png` (rendered via Inkscape).
- Hardened Runtime (`--options runtime`) enabled when signing Listensmith Monitor.app, and
  `AssociatedBundleIdentifiers` on LaunchAgents so macOS Login Items lists each agent under
  its app.
- Bundled `menubar_kit` (shared Swift and Python menu-bar framework) and `inkscape_locate`
  (Inkscape discovery).

### Changed

- Listensmith Monitor is built on the bundled `menubar_kit` frame, rows, and seams, with a
  template menu-bar mark drawn in code, inline Settings disclosure, and aligned
  three-column health rows.
- Retired server-side named layouts (`relay.toml` `layouts` and `/layouts`); each device
  composes its own layout in the live page's picker or via `?cells=`.
- The live page's end mark follows the relay's `ended` flag from the player state, with a
  drawn final barline for timed, untimed, and no-lyrics tracks.

### Fixed

- Store and relay write endpoints reject requests with duplicate `Authorization` headers
  (401), and the relay preserves `close_connection` across `read_capped_body`.
- Standalone `mypy` resolves `store/tests` for `relay/tests/test_rl_soak.py`, and the
  README SwiftLint command targets `Sources`, `Tests`, and `Package.swift` directly so it
  stays clean after `swift test` writes `.build/`.
- Bundled `bounded_run` adds `memory_limit=` process-tree bounds and `stream_bounded`;
  bundled `launchd_agent` classifies launch-constraint failures and supports enabling and
  disabling agents.

## 0.3.0 - 2026-11-18

### Added

- `relay install --bind 127.0.0.1` keeps the installed relay to this Mac on a network
  that is not yours. It takes `127.0.0.1` alone, the address the scrobbler, the Monitor,
  and the other clients post to; a reinstall without `--bind` keeps it, and
  `--bind ""` opens the relay to every interface again. `relay install` prints the bind
  it recorded and `relay status` shows it as the `bind` row. With it, the Monitor's Copy
  Page Address for a Tablet is disabled, since no tablet can reach the page.
- Listensmith Monitor, a menu-bar app, ships as a fourth role, `monitor`. It shows what is
  playing with its lyrics, the health of the relay, the store, and linernotes (and of the
  scrobbler, when `install --scrobbler` names its script), and a window with each tool's
  full status, and it can open the live page or copy its address for a tablet. `install`
  builds and signs the app, writes its settings, and loads a login agent that starts it at
  login and restarts it after a crash; Quit keeps it closed until the next login. A
  Settings window (⌘,) can put the current lyric line beside the menu-bar icon. See
  `monitor/monitor.md`.
- Every role's `status --json` prints its health as one JSON object, with the text form's
  exit code, for the Monitor or any other program.
- The relay's agent runs Listensmith Relay.app, a signed copy of the interpreter's
  launcher linked to the stable framework path, so the firewall and iCloud Drive prompts
  are tied to one stable signed app rather than to each Homebrew Python build. `relay
  install` builds, signs, checks, and swaps in the app before it writes the config or the
  agent, and needs a codesign identity in the signing setting; `uninstall` removes it, and
  `status` reports a missing app or an agent that does not run it.
- When nothing plays, the live page shows a cover wall: one square tile per recently
  played album, at most 12, drifting slowly, with a caption for the last listen; past 12,
  one tile every 10 seconds takes the next cover. The relay serves it from `/recent` and
  `/cover/<key>`.
- The live page reloads itself when the relay serves new page files, so a reinstalled
  relay's page reaches an open tablet without a browser restart.
- The bundled `signed_app` can sign an app with the hardened runtime and an entitlements
  file, each off unless a caller asks for it. Listensmith asks for neither, so its apps
  are signed as before.

### Changed

- The live page and the Monitor mark the lyrics alike: one note from 0:00 until the first
  sung line (three times a line's size on the page), three notes, `♪ ♪ ♪`, for a wordless
  break mid-song, and an end mark after the last line.
- The store and the relay run at ordinary priority rather than as background jobs, which
  macOS throttled on a busy machine. Reinstall each to apply it.

### Fixed

- linernotes keys an artist name made only of characters the key's normalization removes,
  such as a lone modifier apostrophe ("ʼ"), by its own text rather than as a blank name
  every such name shared. The cache moves to schema 5 when it is first opened, re-keying
  its rows in one pass, and a cover override filed under the old key still applies.
- `store status` now asks again when the server answers late, waiting 2, 4, then 8
  seconds; a refused connection is still reported at once.
- The relay caps this Mac's own connections at 32 rather than 8, since 8 reset the live
  page's parallel module loads while another client held a stream, and now lets 64
  connections wait to be accepted rather than Python's default of 5. A device on the
  network still holds at most 8.
- The relay reads at most a few covers' tags at once for `/cover/<key>`, which any device
  on the home network may ask for, and answers one that finds no slot in time with 503.
  The live page asks for a failed cover once more after a short wait.
- The relay reads the store for `/recent` at most once every few seconds, sharing that
  read with every request meanwhile, so a device on the home network asking in a loop no
  longer slows the live page, its stream, or the scrobbler's writes. A cover read is one
  at a time per address, with one more kept for this Mac, so one address asking for
  covers in a loop cannot leave another's wall dark.
- A correction whose `additional_info` meets a stored `additional_info` that is not an
  object marks that listen as damaged rather than failing the read.
- linernotes `status` writes the home folder as `$HOME` in a failed lookup's reason and
  an overrides refusal before cutting the text to its length, so a long home path is no
  longer printed in part.
- The bundled `launchd_agent` reads every number `launchctl print` gives by its leading
  digits, so a last exit shown as `78: EX_CONFIG` reads as 78, and reports a running
  agent's process ID and run count.
- The bundled `swift_gate` finds the coverage report among the lines SwiftPM prints, so a
  run that waited on another SwiftPM process's lock no longer fails with no coverage
  report, and reads that report only from inside its own scratch folder.

## 0.2.0 - 2026-11-17

### Added

- The live page shows a caption under the art: the title (with a heart when the track is
  favorited in Music), the artist, and the album and year. The relay's `now` event carries
  `track.year` and `track.favorited` when the record has them, and reads a year sent as a
  whole float, such as `2021.0`, as an integer.
- Timed lyrics hold the current line a third of the way down the pane, under an
  elapsed / total header with a progress bar, and close with an end mark. The lyrics can
  be dragged or scrolled by mouse, touch, or wheel, and glide back to the current line 4
  seconds after the last input.

### Changed

- By default the live page holds the screen Wake Lock only while a track is playing or
  paused; add `?awake=always` to the page's address to keep a dedicated display awake at
  all times.
- linernotes' artist and album keys delete emoji and ideographic variation selectors, so
  "I ❤️ NY" and "I ❤ NY" are one artist, and apply NFKC again after casefolding and once
  more to the finished key, so a key always keys to itself and a key `review` prints
  names the same artist when pasted back as `--artist=`. The cache moves to schema 4 on
  open, re-keying its rows from their stored names in one pass; a moved row that names a
  photo or cover file is dropped to be fetched again, its file left on disk. An overrides
  file holding entries for two names the key now merges is refused until you merge them.
  See `linernotes.md`.
- linernotes paces its MusicBrainz requests through one record, `musicbrainz.last`
  beside the run lock, so the relay and the watch agent share one interval rather than
  each keeping its own. A missing record means no wait; an unreadable, malformed, or
  future-dated one waits one interval. The record is read without following a link or
  blocking on a pipe.
- Each store subcommand's `--help` states its own exit codes. A status time no calendar
  holds reads `out of range` in every report, and the relay's exit 2 reads
  `CANNOT JUDGE`, as the store's and linernotes' do.
- The bundled `cover_art` matcher keeps the letters of every script, deletes variation
  selectors, compares a title with no letter, digit, or mark by its own text, and matches
  a blank album name to nothing, so a non-Latin or symbol-only title no longer matches
  the wrong album.
- The bundled `run_lock` takes `private=True`, which refuses a symlinked, foreign, or
  multiply linked lock file and creates the file `0600` in `0700` folders, and `atomic_write` gains `create_bytes`
  and `read_bytes_nofollow` and creates a staging file `0600` when its final mode is set
  after; see each library's companion doc.
- Tests and comments only otherwise: the property tests load one deterministic Hypothesis
  profile, invisible characters in tests are written as escapes, `relay.md` is split, its
  "What the relay reads" section now in `relay-reads.md`, and comments and docstrings
  gain serial commas.

### Fixed

- The live page no longer redoes style and layout on every animation frame, no longer
  flashes black between tracks (a brief idle holds the last track for 5 seconds), and no
  longer reloads the art when the lyrics arrive.
- The store refuses a request carrying two `Host` headers with 403, as the relay does:
  it accepts exactly one, its own loopback origin.
- The relay reads a cover atom that declares a size far past the end of its file as over
  the cap on every file system. On Linux, ext4 refused the seek, and the cover read as an
  error instead.
- `install` makes a missing export folder, mode `0700`, before writing its config. Before,
  it exited 0 and the export agent's first run failed on the missing folder. Only the
  folder itself is made: a missing parent, such as an unmounted drive's path, is refused
  and named, and so is a name held by something that is not a folder, a dangling link
  included, each with exit 2 and nothing written. The folder is made with an exclusive
  `mkdir` and its mode set through a descriptor that refuses a link, so a link planted at
  that name while `install` runs is refused rather than having its target's mode changed.
- The relay's replay sample refuses a bad `--port` with the relay's own message, exit 2,
  before the relay starts.
- The bundled `bounded_fetch` and `cover_art` refuse a URL with a backslash anywhere in
  its host part, which Python's `urlsplit` and a browser read as different hosts.
