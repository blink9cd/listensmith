# icons.py

listensmith's icons tool. One art module, `src/ic_art.py`, holds the icon art once (the
palette and the geometry of the crossed hammer and guitar head, each app's badge, and the
two detail levels) and every icon the family commits is written from it. The icons of
lyricsmith, tagsmith, and albumsmith (separate tools, not part of this repository) come
from it too: the same tile shape and hammer, crossed with a ribbon microphone
(lyricsmith), a copper price tag (tagsmith, drawn by `src/ic_tag.py`), or a sideways
copper vinyl record (albumsmith, drawn by `src/ic_vinyl.py`) in the guitar head's place
and no badge, and for each a menu icon, drawn by `src/ic_menu.py`, of the same crossed
pair as a line glyph in one ink, as a template image is drawn. The tool writes those
outputs, or checks that each committed one is still what the art makes now.

**The rule:** edit `src/ic_art.py` (or `src/ic_tag.py` for the tag, `src/ic_vinyl.py` for
the vinyl, `src/ic_menu.py` for the menu icons), run `--mode write`, and commit every
output it changed in the same commit as the edit. The suite runs the check over the real
tree, so an art edit without a regenerate fails the gate.

## Grounds

Each app's tile is drawn on its own ground: a two-stop gradient, and a dark that every
channel stroke takes (the hammer's channel, the badge ring and signs, the guitar's frets
and tuner posts, the microphone's ribs, and the tag's hole, note and label lines), so the
strokes read as cut into that tile. The red and navy darks are their stops' midpoint;
tagsmith's is darker than its midpoint, as the owner's pick drew it.

| Ground | Gradient | Channel | Worn by |
| --- | --- | --- | --- |
| `GROUND`, dark red | `#3d1015` to `#1a0507` | `#2a0a0e` | The Monitor, the Launcher, the Relay, the Apple Music adapter, the Podcasts adapter, the Windows Tray, the favicon, and the home icon |
| `LYRICSMITH_GROUND`, deep navy | `#163a6b` to `#081a36` | `#0f2a50` | lyricsmith's app icon |
| `TAGSMITH_GROUND`, deep teal | `#12545c` to `#062a30` | `#0a3036` | tagsmith's app icon |
| `ALBUMSMITH_GROUND`, royal plum | `#4a1d6b` to `#1d082e` | `#301148` | albumsmith's app icon |

lyricsmith's tile is navy, tagsmith's teal, and albumsmith's royal plum so each tells
apart from the listensmith family's red ones, and from each other, in the Dock and the app
switcher, where the shared hammer and copper on one red made them look alike. `ground_of`
picks an app's ground; the menu icons are one ink and have none.

## Outputs

| Path | What it is | How it is judged |
| --- | --- | --- |
| `live/icon.svg` | The live page's favicon: the tile cropped to its edges, the small mark | Text, against what the art writes now |
| `live/apple-touch-icon.png` | The home-screen icon, 180 by 180, a square ground (iOS rounds it), metadata stripped | The SHA-256 of the SVG it was rendered from, in `png-sources.json` |
| `monitor/icon/app-icon.svg`, `app-icon-small.svg` | The Monitor's icon, full and small detail | Text |
| `monitor/icon/launcher-icon.svg`, `launcher-icon-small.svg` | The Launcher's icon, full and small detail | Text |
| `relay/icon/app-icon.svg`, `app-icon-small.svg` | The Relay's icon, full and small detail | Text |
| `apple_music_adapter/icon/app-icon.svg`, `app-icon-small.svg` | The Apple Music adapter's icon (brushed-rose corner badge with beamed eighth notes), full and small detail | Text |
| `podcasts_adapter/icon/app-icon.svg`, `app-icon-small.svg` | The Podcasts adapter's icon (brushed-amethyst corner badge with copper broadcast tower), full and small detail | Text |
| `tray/icon/app-icon.svg`, `app-icon-small.svg` | The Windows Tray's icon, full and small detail | Text |

The PNG is judged by its source rather than its bytes because Inkscape's bytes vary by
version. Inkscape renders into a private temporary folder; the PNG is read back, every
chunk but the image's own and its color chunks is dropped (Inkscape writes a `Software`
text chunk and a pixel size), and only then is the committed file replaced, atomically.
Each app's installer reads its own two SVGs and never imports this tool. A target whose
project is absent from the tree (such as lyricsmith's, tagsmith's, and albumsmith's icons,
from sibling repositories) is skipped and named, never counted stale.

The root is the nearest folder upward holding `listensmith.py`, so the tool judges its
own files from any working directory.

## Options

| Option | Required | Meaning |
| --- | --- | --- |
| `--mode {write,check}` | yes | `write` regenerates every present output and the manifest; `check` names each stale one and never renders. |
| `--root PATH` | no | The repository root (holding `listensmith.py`); found upward from this file when left out. |

Each skipped target prints on its own `skipped:` line with the project that is absent,
each stale one on a `stale:` line, and the run ends with a summary line counting each.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every present output is current (`check`), or every one was written (`write`). |
| `1` | One or more outputs are stale (`check`). |
| `2` | Cannot judge or write: no root found, `png-sources.json` unreadable, or Inkscape missing, failing, or writing no usable PNG. |

## Prerequisites

Inkscape, for `--mode write` only: `inkscape_locate`'s lookup finds it through
`$INKSCAPE`, then on `PATH`, then as the macOS app. The
run is bounded by `bounded_run`. `--mode check` needs nothing beyond Python 3.12 or newer.

## Layout

| File | What it is |
| --- | --- |
| `src/ic_art.py` | The art: palette, geometry, and each SVG document, as pure functions. |
| `src/ic_signs.py` | Corner-badge signs for each badged listensmith app; `ic_art` imports and re-exports `sign` and `BADGED_APPS`. |
| `src/ic_mic.py` | lyricsmith's copper ribbon microphone, the subject its app icon crosses behind the hammer, at both detail levels; `ic_art` imports it, and it imports nothing of this tool's. |
| `src/ic_tag.py` | tagsmith's copper price tag, the subject its app icon crosses behind the hammer, at both detail levels; `ic_art` imports it, and it imports nothing of this tool's. |
| `src/ic_vinyl.py` | albumsmith's sideways copper vinyl record, the subject its app icon crosses behind the hammer, at both detail levels; `ic_art` imports it, and it imports nothing of this tool's. |
| `src/ic_menu.py` | The menu icons of lyricsmith, tagsmith, and albumsmith: the hammer crossed with the microphone, tag, or sideways vinyl in one ink on its own small grid; it imports `ic_art`, never the reverse. |
| `src/ic_outputs.py` | Where each output goes, writing them, the PNG strip, the manifest, and the staleness check. |
| `src/ic_libs.py` | Puts the shared libraries on `sys.path`, in this tree's shape or an export's. |
| `png-sources.json` | The manifest: the PNG's path and the SHA-256 of its source SVG. |
| `samples/` | The hand check: [`icon_gallery.md`](samples/icon_gallery.md). |
| `test_icons.py`, `tests/` | The front test and its grouped suites, `test_ic_<module>.py`. |
