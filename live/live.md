# The live page

The page the listensmith relay serves to a landscape tablet: the album art on the left
with the track's caption under it, the song's lyrics on the right with the current line
held a third of the way down and highlighted, word by word where the lyrics are stamped.
It is static HTML, one
stylesheet, and plain ES modules annotated with JSDoc (a `tsconfig.json` for `checkJs`
ships, unrun): no framework, no build step, and no runtime npm dependency. The npm
packages in `package.json` are dev-only, for the linters and the tests. The relay
([relay.md](../relay/relay.md)) serves it and is the only thing it talks to.

## Opening the page

`python listensmith.py relay status` prints the page's two addresses:
`http://<local_name>:<port>/` for a tablet on the home network, for example
`http://sample-mac.local:<port>/`, and
`http://127.0.0.1:<port>/` in a browser on the Mac itself. The relay answers only a peer on
the home network, and only by an IP address or the configured `.local` name, so a tablet on
another network, or one using some other name for the Mac, is refused. The first time the
relay listens on every interface, the Mac's firewall may ask whether to allow it; while
the firewall is on, the tablet reaches the page only if you allow it (relay.md's
_The firewall prompt_).

## What the relay serves

The relay answers exactly these files, under `/live/<file>`, and `index.html` at `/` too.
`index.html` names its stylesheet and entry module by absolute `/live/` paths, so the page
loads the same from either address.

| File                    | Role                                                                                           |
| ----------------------- | ---------------------------------------------------------------------------------------------- |
| `index.html`            | the shell: the file note and the `<main class="layout-split">` root                            |
| `live.css`              | the one layout, every size a `clamp()` of the viewport                                         |
| `page/position.js`      | `livePosition`: the position now, from the event and its arrival                               |
| `page/lyrics.js`        | `currentLine` and `endMarkMs`: the current line and word, the end mark                         |
| `page/steps.js`         | `fallbackStep`: which step a view draws                                                        |
| `page/scroll.js`        | `untimedFraction`: how far untimed lyrics have scrolled                                        |
| `page/clock.js`         | `timeHeader`: the time header's text and its bar's share                                       |
| `page/idle_grace.js`    | `receiveView`: the view shown, holding a track through a brief idle                            |
| `page/manual_scroll.js` | the drag and wheel state machine and its snap-back                                             |
| `page/awake.js`         | `wakeMode` and `wantsWakeLock`: when the page holds the Wake Lock                              |
| `page/panes.js`         | the art, caption, and artist panes, built once each                                            |
| `page/lyrics_pane.js`   | the lyrics pane, updated each frame for as little as possible                                  |
| `page/timed_list.js`    | the timed list's items and its marks: intro, gap, and end                                      |
| `page/wall.js`          | the cover wall's tile count, its grid, drift, swap, and timer math, and the caption's words    |
| `page/idle_wall.js`     | when the wall fetches `/recent` and whether it runs its one timer, its browser seams passed in |
| `page/wall_pane.js`     | the cover wall's DOM: a square tile per album and the caption, built once, changed where moved |
| `page/render.js`        | `draw`: DOM work only, rebuilding a pane only when its own inputs change                       |
| `page/build.js`         | `buildWatcher`: reload once for newer page files; a same-id reconnect refreshes the wall       |
| `page/stream.js`        | the event stream, the once-per-key fetches, the uncached `/recent` fetch, the Wake Lock        |
| `page/frame_loop.js`    | `frameLoop`: redraw each frame while playing, armed before each draw                           |
| `page/main.js`          | the wiring, the grace timer, the idle wall's browser seams, and the browser's clock and frames |

The relay's policy, `rl_resources.CSP`, is `default-src 'self'; img-src 'self';
connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`, so
nothing is inline: no script body, no `<style>`, no `style` attribute. The page moves
the lyrics and the time bar through two CSS custom properties set with the CSSOM
(`style.setProperty`), which that policy allows, since it governs markup, not script-set
properties. The cover wall sizes its tiles and times its drift the same way.

Opened from a file, the module never loads (its `/live/` path resolves nowhere on disk), so
the page shows only its one static line, "This page only works when served by listensmith
relay". `main.js` hides that line once it runs.

## What the page consumes

### The stream: `GET /events`

Server-sent events of type `now`, each one's data a view, the shape
`fixtures/views/*.json` fixes and `steps.js` types as `View`. The page counts the position
forward from the moment an event arrived on its own monotonic clock (`performance.now()`),
at the event's `rate`, only while `state` is `playing`; it never compares its clock with the
Mac's. The relay sends the current view on every connect, and an event whose data is not
JSON is skipped with a console warning.

Every stream opens with a `build` event, `{"id": "<16 hex digits>"}`, naming the page files
the relay serves. The page keeps the first id it hears as its own and reloads itself once
when a reconnect brings another, so a relay restarted with new page files reaches every
open tab without a hand reload. The same id again (a reconnect, or a restart with
unchanged files) reloads nothing but is told to the idle wall, which fetches `/recent`
again (_The cover wall_). A page reloads at most once however many ids follow, and a page
that has heard no id never reloads (`build.js`).

The track's fields, all from `Track` in `steps.js`: `artist` and `title` always;
`album`, `duration_seconds`, and `media_type` when known; and `year` (an integer) and
`favorited` (a boolean) when known, absent otherwise. The caption reads these.

#### The idle grace

Music often reports `stopped` for a moment between tracks, so the relay sends
`{"state": "idle"}` there. Drawn at once, that would blank the page between every two
songs. Instead, an idle view arriving while a track is shown holds that track still, as
if paused where it had reached, for `IDLE_GRACE_MS` (5 seconds, in `idle_grace.js`). A
track arriving within the window replaces it directly; when the window runs out, the page
goes idle. A second idle view during the window does not extend it.

A dropped stream is `EventSource`'s own retry. A refused one (a 503 or a 403) the browser
closes for good, so when the stream reaches `CLOSED` the page opens a new one itself, after
5, 10, 30, and then every 60 seconds (`RECONNECT_SCHEDULE_MS` in `stream.js`). A successful
open starts that schedule again from 5 seconds.

### The records, fetched once per key

| Route                 | Fetched when                                       | Shape                                                |
| --------------------- | -------------------------------------------------- | ---------------------------------------------------- |
| `/lyrics/<key>`       | the view's `lyrics` is not `none`                  | the lyrics JSON (`LyricsDoc` in `lyrics.js`)         |
| `/artist/<key>`       | the view's `artist_panel` is true                  | the artist record below (`ArtistInfo` in `panes.js`) |
| `/art/<key>`          | the view's `art` is true, as an `<img>`            | JPEG or PNG                                          |
| `/artist-photo/<key>` | the artist record's `photo` is true, as an `<img>` | JPEG or PNG                                          |

A fetched record is kept, since a key names one track, until newer ones push it out: the
cache holds twice the relay's table in paths, the two routes of each key the relay's
table holds, and drops the oldest first. A failure (a 404, a network error) is not kept,
so the next event for the key asks again. A missing art image draws the placeholder tile,
and the page does not ask for that key's art again, remembering as many such keys as the
relay's table size; a missing artist photo is left out of the panel, and its credit line
with it. The art's alt text is the album title, else the track title.

### The cover wall's answers

On going idle the page fetches `/recent`, uncached (`getFresh` in `stream.js`), since its
answer changes as music plays; the relay answers it `no-store`. While idle it fetches it
again only when the stream reconnects or a cover is lost (_The cover wall_).

| Route          | Fetched when                                                 | Shape                    |
| -------------- | ------------------------------------------------------------ | ------------------------ |
| `/recent`      | the page goes idle, and again on a reconnect or a lost cover | the recent albums, below |
| `/cover/<key>` | each wall tile, as an `<img>`                                | the album's art bytes    |

```json
{
  "albums": [{ "key": "k_0123456789abcdef" }, { "key": "k_fedcba9876543210" }],
  "last": { "title": "Glass Harbor", "artist": "Mara Vell", "ago_seconds": 720 }
}
```

`albums` is newest first, at most the relay's `RECENT_MAX` (`rl_recent.py`), the pool the
wall's swaps draw from;
each `key` is opaque, minted by the relay. `last` is the newest listen and how many seconds
ago it was, absent when the store holds none. An unreadable store answers
`{"albums": []}`. The page checks every field: an entry without a string key is skipped,
and a malformed `last` draws no caption. A failed first fetch leaves idle plain dark until
the next reconnect or the next time the page goes idle, since with no tiles no cover can
be lost; a later fetch that fails keeps the wall already shown.
`fixtures/recent/*.json` hold invented answers of this shape.

### The artist record

The relay builds it from `ln_read.artist_info`. Every field is present; the optional ones
are `null` when nothing is held.

```json
{
  "name": "The Paper Lanterns",
  "summary": "An invented harbor-town band that plays slow waltzes.",
  "page_url": "https://en.wikipedia.org/wiki/Invented_Band_Page",
  "photo": true,
  "credit": {
    "author": "Invented Photographer",
    "license": "CC BY-SA 4.0",
    "source_url": "https://commons.wikimedia.org/wiki/File:Invented_band.jpg"
  }
}
```

| Field               | From `ArtistInfo`   | Notes                                                         |
| ------------------- | ------------------- | ------------------------------------------------------------- |
| `name`              | `name`              | the photo's alt text                                          |
| `summary`           | `summary`           | `null` draws no summary                                       |
| `page_url`          | `page_url`          | linked as "Read more"; `null` or a non-HTTP URL draws no link |
| `photo`             | `photo is not None` | whether `/artist-photo/<key>` will answer                     |
| `credit`            | `credit`            | `null`, or no photo shown, draws no credit line               |
| `credit.author`     | `credit.author`     | plain text                                                    |
| `credit.license`    | `credit.license`    | `""` when none is held                                        |
| `credit.source_url` | `credit.source_url` | `""` when none is held                                        |

The credit line reads `Photo by <author> (<license>), via <source>.`, the source a link to
`source_url` named by its host. With no license the parentheses are dropped, and with no
usable source the "via" clause is, so an override photo with only an author reads
`Photo by <author>.` The line credits the photo, so it is drawn only with one: an
artist record with no photo, or a photo that fails to load, shows no credit line. A
separate "Read more" link opens the artist's page.
Both links open in a new tab, so the page keeps playing.

## The steps

`fallbackStep` picks the first that applies, and the root element carries it as
`step-<name>`, beside `state-<state>` and the layout class:

| Step      | When                                           | Drawn                                                                                                                       |
| --------- | ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `timed`   | `lyrics` is `timed`                            | art and caption left; the time header, then the lines right, the current one at the anchor, its word emphasized             |
| `untimed` | `lyrics` is `untimed`                          | art and caption left; the time header, then the text right, climbing `position / duration` of its height                    |
| `artist`  | `artist_panel` is true                         | art and caption left; the photo, summary, credit line, and Read more link right                                             |
| `art`     | otherwise, or an artist record not yet fetched | the art centered large, the caption under it                                                                                |
| `idle`    | `state` is `idle`, or no track                 | the cover wall: up to `WALL_SHOWN_MAX` recent covers, centered, a caption for the last listen; dark until `/recent` answers |

A view in state `stale` dims the page and freezes the lyrics where they were, because the
animation-frame loop runs only while `playing`. Missing art, in any step, is a plain dark
square tile with no text and no glyph. The layout is a class on the
root (`layout-split`), so the second layout (full-screen art behind the lyrics) is a
stylesheet and a toggle later.

### The caption

Under the art in every step but idle: the title, large, followed by a heart in the accent
color only when `favorited` is `true` (announced as "Favorited"); the artist on the next
line; and `album · year`, dimmed, on the line after: both when both are known, either
alone when only one is, and no line at all when neither is. The art shrinks to leave the
caption its room, so the caption never covers it.

Idle has its own caption, over the foot of the cover wall: "Last played 12 min ago"
dimmed, then the last listen's title and, dimmed, its artist. Its age
counts on from when `/recent` answered, in minutes, then hours, then days, and is redrawn
by the wall's timer. With no last listen there is no caption.

### The cover wall

Idle shows the covers of recently played albums, newest at the top left and reading
across, so a screen kept awake shows something rather than black. It draws one tile per
album in the `/recent` answer, at most `WALL_SHOWN_MAX` (in `wall.js`): three albums are
three big covers side by side over the dark page, never three covers among dozens of empty
tiles. The tiles are squares, as the covers are, so no cover is cropped, as large as fit
the screen: `gridFor` tries every column count from one to the tile count, with rows
enough for every tile, and keeps the one giving the largest square, less `WALL_GAP_PX`
(on a tie, fewer rows). A full wall is 6 by 2 on a wide screen and 4 by 3 on an iPad in
landscape. The rows are centered on the screen, the last row too, and the tiles keep the
drift's reach (`WALL_DRIFT_PX`) from each edge, so the drift never carries one off the
screen. A cover that fails to load leaves its tile dark and is asked for once more after
`COVER_RETRY_MS` (in `wall_pane.js`), since the relay sheds a burst of cover requests (a busy cover read is 503,
and the relay caps each peer's connections), so a first failure need not mean the album
has none; a second failure keeps the tile dark, and a tile that took another key meanwhile
is left alone. The relay mints its cover keys afresh each time it starts, so a restarted
relay serves none of the keys the page holds. While idle, the page therefore fetches
`/recent` again, and rebuilds the wall on new keys, whenever the event stream reconnects
with the same build id, and when a cover fails its second try, at most once per
`REFETCH_MIN_MS` (in `idle_wall.js`) however many tiles fail; a cover lost sooner after
the last fetch waits for one fetch at the window's end. A fetch that fails, or
brings the same answer, leaves the wall as it is. An empty answer draws no tiles, only the caption when there is a last
listen. A turned or resized screen takes a new grid.

The wall moves, so no picture holds still on an always-awake screen, in two ways at once,
and the page's address has no parameter for either:

- **Drift.** The whole wall drifts `WALL_DRIFT_PX` each way and back, `DRIFT_PERIOD_MS`
  each way.
- **Swaps.** With more albums than tiles, every `SWAP_INTERVAL_MS` one tile takes the next
  cover not on the wall. With no more albums than tiles nothing swaps.

The drift is a CSS animation (`DRIFT_PERIOD_MS` in `wall.js` sets its period), so the page's
animation-frame loop stays stopped while idle, and a browser asked for reduced motion
(`prefers-reduced-motion`) holds the wall still. A wall rebuilt mid-drift (a new answer, a
turned screen) carries on from the drift's place on the page's clock, not from its start.
The swaps change one tile at a time, in turn from the top left, each to the next cover not
on the wall, the oldest followed by the newest again, so no cover is ever on two tiles.
`SWAP_INTERVAL_MS` in `wall.js` sets the pace. The swaps are counted from the clock,
starting when `/recent` answers, which is also when the timer starts (`idle_wall.js`), so
each tick makes exactly one swap even when it fires late. A wall that never swaps redraws
only its caption's age, every `CAPTION_INTERVAL_MS` (enough, since the age reads in
minutes), and one with no caption either runs no timer at all. An unknown parameter,
such as `?wall=`, is ignored.

### The lyrics pane

- **The anchor.** The current timed line's center sits at `LYRIC_ANCHOR`, a third of the
  pane's height, for the whole song. Before the first sung line, the intro mark is the
  current item there. Untimed text starts with its top
  at the anchor and climbs its own height over the song.
- **The time header.** In the band above the anchor, for timed and untimed lyrics alike:
  elapsed and total as `m:ss / m:ss` (`h:mm:ss` from one hour), dimmed and small, with a
  hairline bar under it that fills over the song. It is written once a second, and the
  bar's one-second linear transition turns that into a steady glide. With no known
  duration it shows the elapsed time alone, and no bar.
- **The end mark.** Timed lyrics close with a square (`■`), dim and left-aligned like the
  lines, as the Monitor's lyrics do. It starts the median gap
  between the song's consecutive line starts after its last line (`END_MARK_FALLBACK_MS`,
  4 seconds, when it has fewer than two lines), and from then it is the current item: it
  takes the accent color and moves to the anchor like any line.
- **The gap mark.** A wordless timed line mid-song, one that would otherwise draw blank
  (its text blank, or every stamped word blank), draws a row of three notes (`♪ ♪ ♪`) in
  its place, dim and left-aligned. It keeps the line's timing: it becomes current at the
  line's start and moves to the anchor like any line, and highlights no word.
- **The intro mark.** From 0:00 until the song's first sung line, one note (`♪`), three
  times a line's size, so an intro fills the band above the first line. Every wordless line
  before the first sung one folds into it, and a first line that starts late gets it too
  (`withIntro` in `timed_list.js`); a song sung from 0:00 has none. It lights like the gap
  mark. When no line is sung at all, a wordless line is a gap mark. The Monitor shows the
  same marks, at its own size.
- **Scrolling by hand.** A drag (mouse, touch, or pen alike) or a mouse wheel on the
  lyrics moves them by hand. While moved, the automatic scroll is frozen where it was when
  the input began; the text follows the pointer with no transition, and cannot be dragged
  wholly out of the pane. `SNAP_BACK_MS` (4 seconds) after the last input, each new input
  restarting the wait, the text glides back to the current line. A drag begins only once
  the pointer has moved a few pixels (`DRAG_SLOP_PX`), so a tap freezes nothing; only the
  first pointer's primary button drags, and a trackpad pinch is left to the browser.

### What a frame costs

While playing, `main.js` redraws on every animation frame, so a frame does as little as it
can. A pane is rebuilt only when its own inputs change: the art for a new key or art flag
(so the image never blinks when the lyrics arrive a moment after a new track), the caption
when its text changes, and the right-hand pane when its step, the fetched lyrics' kind, or
the duration does (the artist record counts only for the artist step, so a late one never
rebuilds a lyrics pane mid-song). A class changes only when it differs. The current line
and word marks move only when the line or word changes, and the layout is measured only
when the line changes or after the pane resizes. The time header is written once a second,
and the shift only when it moves by a whole pixel. The loop arms the next frame before
each draw, so a draw that throws on a malformed record stops nothing: the next frame tries
again.

## Staying awake

The page holds a screen Wake Lock where the browser offers one, in one of two modes:

| Mode    | Address                       | Holds the lock                                      |
| ------- | ----------------------------- | --------------------------------------------------- |
| default | the page's plain address      | only while the page shows a track playing or paused |
| always  | the address + `?awake=always` | always, idle and stale included                     |

By default an idle or stale page lets the screen sleep, which suits a screen that is also
used for other things. `?awake=always` is for a dedicated display, such as a Raspberry Pi
driving a screen that should show the page and nothing else. Such a screen shows the cover
wall while nothing plays, and the wall's drift and its swapping tiles keep any one
picture from holding still on it for hours (_The cover wall_). The browser
drops the lock whenever the page is hidden, so the page asks again on becoming visible, but
only while its mode wants the lock.

A browser offers the lock only on a secure origin, which the Mac's own
`http://127.0.0.1:<port>/` should count as (browsers treat loopback as potentially
trustworthy; not yet checked in Safari) and the tablet's plain-HTTP `.local` address does
not. So on the Mac the page is expected to hold the lock by itself, as its mode says, and
the tablet gets no lock in either mode: its own settings keep it awake.

### Setting up the tablet

These are an iPad's settings; another tablet has the same two choices under its own names.
These steps follow iPadOS's settings as documented; they have not been walked through on
a tablet.

1. Open the page's tablet address in Safari, and check it shows what the Mac is playing.
2. Add it to the home screen: the Share button, then _Add to Home Screen_. The page then
   opens from its icon in one tap. It ships no icon of its own, so iPadOS draws one for it.
3. Keep the screen on, one of two ways:
   - **Auto-lock off**, for a tablet that stays plugged in: _Settings_, _Display &
     Brightness_, _Auto-Lock_, _Never_.
   - **Guided Access**, for a tablet that only shows the page: turn it on under
     _Settings_, _Accessibility_, _Guided Access_, set its _Display Auto-Lock_ to _Never_,
     then open the page and triple-click the top or Home button to start it. The tablet
     then stays on the page, awake, until Guided Access is ended with the same
     triple-click and its passcode.

Either way the screen stays lit, so keep the tablet on its charger.

### Later: HTTPS

HTTPS is left for later: the relay serving the page over HTTPS with a self-signed
certificate the tablet trusts. The tablet's address would then be a secure
origin, the page's Wake Lock request would succeed there, and step 3 would no longer be
needed. Until then the tablet's settings are the way.

## Tests and linters

From this folder: `npm test` runs every `page/test_*.mjs` under `node --test` with 100%
branch, line, and function coverage over `page/**/*.js`, excluding `page/main.js` and
`page/stream.js`, the two browser seams (`test_stream.mjs` still drives `stream.js` with a
fake `EventSource`, `fetch`, and timers). `npm run check` runs prettier, html-validate,
stylelint, and eslint over the page, and `npm ci --ignore-scripts`, from this folder,
installs its locked dev packages. TypeScript is not among them, and nothing here
type-checks the page: `tsconfig.json` holds the settings a `tsc --noEmit -p .` run would
use, for a reader who installs TypeScript themselves.
