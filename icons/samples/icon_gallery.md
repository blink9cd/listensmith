# icon_gallery.py

The hand check of the icons tool: it writes every SVG the art module makes into one
folder, freshly drawn, with an `index.html` showing each at 256, 64, 32 and 16 pixels.
It touches nothing in the tree and renders nothing, so it needs no Inkscape; any browser
draws the SVGs. The committed outputs are checked by the tool's own suite; this is for
looking at the drawings themselves, as after an edit to `src/ic_art.py`, `src/ic_tag.py` or
`src/ic_menu.py`.

| Option | Required | Meaning |
| --- | --- | --- |
| `--out DIR` | yes | The folder to write the drawings and the page into; made when absent. |

Exit `0` once written, `2` on a usage error. Its test is `test_icon_gallery.py`.

## Run it

From the repository root, with the venv active:

```bash
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/icons.XXXXXX")"
python icons/samples/icon_gallery.py --out "$SCRATCH"
open "$SCRATCH/index.html"
```

What to look for: the hammer in front of the guitar, crossed at the same tilt in every
drawing; the mark centered in its tile; each app's badge in the corner with its own sign;
the small drawings keeping the badge but dropping the frets, dots, tuner keys, bevel and
wrap; and the home-screen source square, since iOS rounds it. The two drawings of
lyricsmith (a separate lyrics tool, not part of this repository) cross the hammer with a
ribbon microphone instead and carry no badge, the small one with three bold ribs where
the full has six; `lyricsmith-menu-icon.svg` is that crossed hammer
and microphone as a line glyph in black on a clear ground, the stem parted where the handle
crosses it, which is how a template image is drawn. lyricsmith's two app drawings sit on a
deep navy tile where every other drawing's is dark red, the hammer's channel and the ribs
in a navy dark to match. The two drawings of tagsmith (a separate tagging tool, not part
of this repository) cross the hammer with a copper price tag on a deep teal tile, its hole, note and label lines in the teal's dark, the small one with no string
and two bold label lines where the full has three; `tagsmith-menu-icon.svg` is the hammer
crossed with the tag's outline, its hole and its note, the outline parted where the handle
crosses it.

When done, remove the scratch folder, since nothing else does:

```bash
rm -rf "$SCRATCH"
```
