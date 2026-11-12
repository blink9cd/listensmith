# The live page

The page the listensmith relay serves to a landscape tablet: the album art on the left at
full height, the song's lyrics on the right with the current line centered and
highlighted, word by word where the lyrics are stamped. It is static HTML, one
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

| File               | Role                                                                |
| ------------------ | ------------------------------------------------------------------- |
| `index.html`       | the shell: the file note and the `<main class="layout-split">` root |
| `live.css`         | the one layout, every size a `clamp()` of the viewport              |
| `page/position.js` | `livePosition`: the position now, from the event and its arrival    |
| `page/lyrics.js`   | `currentLine`: the current line and word for a position             |
| `page/steps.js`    | `fallbackStep`: which step a view draws                             |
| `page/scroll.js`   | `untimedFraction`: how far untimed lyrics have scrolled             |
| `page/render.js`   | `draw`: DOM work only, no timers and no fetches                     |
| `page/stream.js`   | the event stream, the once-per-key fetches, the Wake Lock           |
| `page/main.js`     | the wiring and the animation-frame loop                             |

The relay's policy, `rl_resources.CSP`, is `default-src 'self'; img-src 'self';
connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`, so
nothing is inline: no script body, no `<style>`, no `style` attribute. `render.js` moves
the lyrics through two CSS custom properties set with the CSSOM (`style.setProperty`),
which that policy allows, since it governs markup, not script-set properties.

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

A dropped stream is `EventSource`'s own retry. A refused one (a 503 or a 403) the browser
closes for good, so when the stream reaches `CLOSED` the page opens a new one itself, after
5, 10, 30, and then every 60 seconds (`RECONNECT_SCHEDULE_MS` in `stream.js`). A successful
open starts that schedule again from 5 seconds.

### The records, fetched once per key

| Route                 | Fetched when                                       | Shape                                                 |
| --------------------- | -------------------------------------------------- | ----------------------------------------------------- |
| `/lyrics/<key>`       | the view's `lyrics` is not `none`                  | the lyrics JSON (`LyricsDoc` in `lyrics.js`)          |
| `/artist/<key>`       | the view's `artist_panel` is true                  | the artist record below (`ArtistInfo` in `render.js`) |
| `/art/<key>`          | the view's `art` is true, as an `<img>`            | JPEG or PNG                                           |
| `/artist-photo/<key>` | the artist record's `photo` is true, as an `<img>` | JPEG or PNG                                           |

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

| Step      | When                                           | Drawn                                                                                                          |
| --------- | ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `timed`   | `lyrics` is `timed`                            | art left; the lines right, the current one centered and highlighted, its current word emphasized where stamped |
| `untimed` | `lyrics` is `untimed`                          | art left; the text right, scrolled by `position / duration` of its height                                      |
| `artist`  | `artist_panel` is true                         | art left; the photo, summary, credit line, and Read more link right                                            |
| `art`     | otherwise, or an artist record not yet fetched | the art centered large                                                                                         |
| `idle`    | `state` is `idle`, or no track                 | a plain dark screen                                                                                            |

A view in state `stale` dims the page and freezes the lyrics where they were, because the
animation-frame loop runs only while `playing`. Missing art, in any step, is a plain dark
square tile with no text and no glyph. The layout is a class on the
root (`layout-split`), so the second layout (full-screen art behind the lyrics) is a
stylesheet and a toggle later.

## Staying awake

The page asks for a screen Wake Lock where the browser offers one, and asks again whenever
it becomes visible. A browser offers it only on a secure origin, which the Mac's own
`http://127.0.0.1:<port>/` should count as (browsers treat loopback as potentially
trustworthy; not yet checked in Safari) and the tablet's plain-HTTP `.local` address does
not. So on the Mac the page is expected to keep the screen on by itself, and on the tablet
the tablet's own settings do.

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
