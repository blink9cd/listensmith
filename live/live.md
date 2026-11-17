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

| File                    | Role                                                                     |
| ----------------------- | ------------------------------------------------------------------------ |
| `index.html`            | the shell: the file note and the `<main class="layout-split">` root      |
| `live.css`              | the one layout, every size a `clamp()` of the viewport                   |
| `page/position.js`      | `livePosition`: the position now, from the event and its arrival         |
| `page/lyrics.js`        | `currentLine` and `endMarkMs`: the current line and word, the end mark   |
| `page/steps.js`         | `fallbackStep`: which step a view draws                                  |
| `page/scroll.js`        | `untimedFraction`: how far untimed lyrics have scrolled                  |
| `page/clock.js`         | `timeHeader`: the time header's text and its bar's share                 |
| `page/idle_grace.js`    | `receiveView`: the view shown, holding a track through a brief idle      |
| `page/manual_scroll.js` | the drag and wheel state machine and its snap-back                       |
| `page/awake.js`         | `wakeMode` and `wantsWakeLock`: when the page holds the Wake Lock        |
| `page/panes.js`         | the art, caption, and artist panes, built once each                      |
| `page/lyrics_pane.js`   | the lyrics pane, updated each frame for as little as possible            |
| `page/render.js`        | `draw`: DOM work only, rebuilding a pane only when its own inputs change |
| `page/stream.js`        | the event stream, the once-per-key fetches, the Wake Lock                |
| `page/frame_loop.js`    | `frameLoop`: redraw each frame while playing, armed before each draw     |
| `page/main.js`          | the wiring, the grace timer, and the browser's clock and frames          |

The relay's policy, `rl_resources.CSP`, is `default-src 'self'; img-src 'self';
connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`, so
nothing is inline: no script body, no `<style>`, no `style` attribute. The page moves
the lyrics and the time bar through two CSS custom properties set with the CSSOM
(`style.setProperty`), which that policy allows, since it governs markup, not script-set
properties.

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

| Step      | When                                           | Drawn                                                                                                           |
| --------- | ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `timed`   | `lyrics` is `timed`                            | art and caption left; the time header, then the lines right, the current one at the anchor, its word emphasized |
| `untimed` | `lyrics` is `untimed`                          | art and caption left; the time header, then the text right, climbing `position / duration` of its height        |
| `artist`  | `artist_panel` is true                         | art and caption left; the photo, summary, credit line, and Read more link right                                 |
| `art`     | otherwise, or an artist record not yet fetched | the art centered large, the caption under it                                                                    |
| `idle`    | `state` is `idle`, or no track                 | a plain dark screen                                                                                             |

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

### The lyrics pane

- **The anchor.** The current timed line's center sits at `LYRIC_ANCHOR`, a third of the
  pane's height, for the whole song. Before the first line starts, line 0 already waits at
  the anchor, unmarked, so nothing jumps when it lights. Untimed text starts with its top
  at the anchor and climbs its own height over the song.
- **The time header.** In the band above the anchor, for timed and untimed lyrics alike:
  elapsed and total as `m:ss / m:ss` (`h:mm:ss` from one hour), dimmed and small, with a
  hairline bar under it that fills over the song. It is written once a second, and the
  bar's one-second linear transition turns that into a steady glide. With no known
  duration it shows the elapsed time alone, and no bar.
- **The end mark.** Timed lyrics close with a centered note, dim. It starts the median gap
  between the song's consecutive line starts after its last line (`END_MARK_FALLBACK_MS`,
  4 seconds, when it has fewer than two lines), and from then it is the current item: it
  takes the accent color and moves to the anchor like any line.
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
driving a screen that should show the page and nothing else. The browser drops the lock
whenever the page is hidden, so the page asks again on becoming visible, but only while
its mode wants the lock.

A browser offers the lock only on a secure origin, which the Mac's own
`http://127.0.0.1:<port>/` should count as (browsers treat loopback as potentially
trustworthy; not yet checked in Safari) and the tablet's plain-HTTP `.local` address does
not. So on the Mac the page is expected to hold the lock by itself, as its mode says, and
the tablet gets no lock in either mode: its own settings keep it awake.

### Setting up the tablet

These are an iPad's settings; another tablet has the same two choices under its own names.
These steps follow iPadOS's settings as documented; they have not yet been walked through
on the tablet.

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
