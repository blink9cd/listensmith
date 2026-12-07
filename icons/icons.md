# icons.py

listensmith's icons tool. One art module, `src/ic_art.py`, holds the icon art once (the
palette and the geometry of the crossed hammer and guitar head, each app's badge, and the
two detail levels) and every icon the family commits is written from it. The tool writes
those outputs, or checks that each committed one is still what the art makes now.

**The rule:** edit `src/ic_art.py`, run `--mode write`, and commit every output it changed
in the same commit as the edit. The suite runs the check over the real tree, so an art
edit without a regenerate fails the gate.

## Outputs

| Path | What it is | How it is judged |
| --- | --- | --- |
| `live/icon.svg` | The live page's favicon: the tile cropped to its edges, the small mark | Text, against what the art writes now |
| `live/apple-touch-icon.png` | The home-screen icon, 180 by 180, a square ground (iOS rounds it), metadata stripped | The SHA-256 of the SVG it was rendered from, in `png-sources.json` |
| `monitor/icon/app-icon.svg`, `app-icon-small.svg` | The Monitor's icon, full and small detail | Text |
| `monitor/icon/launcher-icon.svg`, `launcher-icon-small.svg` | The Launcher's icon, full and small detail | Text |
| `relay/icon/app-icon.svg`, `app-icon-small.svg` | The Relay's icon, full and small detail | Text |

The PNG is judged by its source rather than its bytes because Inkscape's bytes vary by
version. Inkscape renders into a private temporary folder; the PNG is read back, every
chunk but the image's own and its color chunks is dropped (Inkscape writes a `Software`
text chunk and a pixel size), and only then is the committed file replaced, atomically.
Each app's installer reads its own two SVGs and never imports this tool. A target whose
project is absent from the tree (such as the optional Scrobbler app from a sibling
repository) is skipped and named, never counted stale.

The root is the nearest folder upward holding `listensmith.py`, so the tool judges its
own files from any working directory.

## Options

| Option | Required | Meaning |
| --- | --- | --- |
| `--mode {write,check}` | yes | `write` regenerates every present output and the manifest; `check` names each stale one and never renders. |
| `--root PATH` | no | The repository root (holding `projects/listensmith`) or an export's root (holding `listensmith.py`); found upward from this file when left out. |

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
| `src/ic_outputs.py` | Where each output goes, writing them, the PNG strip, the manifest, and the staleness check. |
| `src/ic_libs.py` | Puts the shared libraries on `sys.path`, in this tree's shape or an export's. |
| `png-sources.json` | The manifest: the PNG's path and the SHA-256 of its source SVG. |
| `samples/` | The hand check: [`icon_gallery.md`](samples/icon_gallery.md). |
| `test_icons.py`, `tests/` | The front test and its grouped suites, `test_ic_<module>.py`. |
