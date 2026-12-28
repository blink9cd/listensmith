// The tiles under the page's root: one `section.tile` per cell of the setup
// (layouts.js), in order, and the layout as a `shape-*` class on the root
// beside its `step-*` and `state-*` classes. The sections are rebuilt only
// when the layout or a cell's view changes; render.js then moves each view's
// pane into its new tile rather than building it again. A cell whose view
// has nothing to show holds its note: placed once, kept
// through every frame, and taken out once the view has something to show.
// The note draws a quiet line icon for its view above its words,
// built with DOM calls alone (the relay's CSP) and stroked by live.css.
// No layout is ever changed here: Four is four tiles on a phone too.
import { cellNote } from "./layouts.js";
import { element } from "./panes.js";

/** @typedef {import("./layouts.js").Shape} Shape */

/**
 * The tiles a setup draws: its layout and each cell's view, as resolveTiles
 * gives them.
 * @typedef {object} Resolved
 * @property {Shape} shape
 * @property {string[]} tiles
 */

const SHAPE_PREFIX = "shape-";

/**
 * What a root's tiles were built from, and the sections built.
 * @typedef {object} Placed
 * @property {Shape} shape
 * @property {string[]} views
 * @property {HTMLElement[]} nodes
 */

/** @type {WeakMap<HTMLElement, Placed>} */
const placed = new WeakMap();

/**
 * Whether `held` was built for `resolved`: the same shape and views.
 * @param {Placed} held
 * @param {Resolved} resolved
 * @returns {boolean}
 */
function samePlacement(held, resolved) {
  const { views } = held;
  return (
    held.shape === resolved.shape &&
    views.length === resolved.tiles.length &&
    views.every((view, i) => view === resolved.tiles[i])
  );
}

/**
 * The root's tiles for `resolved`, in order: the sections already there when
 * they were built for the same shape and views, else new ones in their place,
 * appended after anything else in the root.
 * @param {HTMLElement} root
 * @param {Resolved} resolved
 * @param {Document} doc
 * @returns {HTMLElement[]}
 */
export function placeTiles(root, resolved, doc) {
  const held = placed.get(root);
  if (held && samePlacement(held, resolved)) {
    return held.nodes;
  }
  clearTiles(root);
  const nodes = resolved.tiles.map((view) =>
    element(doc, "section", `tile tile-${view}`),
  );
  root.append(...nodes);
  root.classList.add(SHAPE_PREFIX + resolved.shape);
  placed.set(root, {
    shape: resolved.shape,
    views: [...resolved.tiles],
    nodes,
  });
  return nodes;
}

/**
 * Take the root's tiles and its shape class away, for idle; nothing to do
 * for a root with none.
 * @param {HTMLElement} root
 */
export function clearTiles(root) {
  const held = placed.get(root);
  if (!held) {
    return;
  }
  for (const node of held.nodes) {
    node.remove();
  }
  root.classList.remove(SHAPE_PREFIX + held.shape);
  placed.delete(root);
}

const SVG_NS = "http://www.w3.org/2000/svg";

/**
 * One part of an icon: an SVG element's tag and its attributes.
 * @typedef {readonly [string, Readonly<Record<string, string>>]} IconPart
 */

/**
 * Each view's icon, as parts in a 24-unit box: lines of text for Lyrics, a
 * person for Artist, a disc for Album, the two side by side for Artist and
 * album, beamed notes for Song, and bars for Track facts. Stroked only, so
 * live.css gives every part its color, width, and caps.
 * @type {Readonly<Record<string, readonly IconPart[]>>}
 */
const ICONS = Object.freeze({
  lyrics: [["path", { d: "M5 7h14M5 12h10M5 17h12" }]],
  artist: [
    ["circle", { cx: "12", cy: "8", r: "4" }],
    ["path", { d: "M4 20c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5" }],
  ],
  album: [
    ["circle", { cx: "12", cy: "12", r: "8" }],
    ["circle", { cx: "12", cy: "12", r: "2.5" }],
  ],
  "artist-album": [
    ["circle", { cx: "7", cy: "9", r: "2.6" }],
    ["path", { d: "M2.5 18c0-3 2-4.6 4.5-4.6s4.5 1.6 4.5 4.6" }],
    ["circle", { cx: "17.5", cy: "13", r: "4.5" }],
    ["circle", { cx: "17.5", cy: "13", r: "1.3" }],
  ],
  song: [
    ["path", { d: "M9 18V6l10-2v12" }],
    ["circle", { cx: "7", cy: "18", r: "2" }],
    ["circle", { cx: "17", cy: "16", r: "2" }],
  ],
  facts: [["path", { d: "M6 20v-6M12 20V6M18 20V10" }]],
});

/**
 * `view`'s icon: an SVG of its parts, hidden from assistive technology, so
 * the note reads as its words alone.
 * @param {Document} doc
 * @param {string} view  one of CELL_NOTES' views
 * @returns {SVGElement}
 */
function cellIcon(doc, view) {
  const svg = doc.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "cell-icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const [tag, attributes] of ICONS[view]) {
    const part = doc.createElementNS(SVG_NS, tag);
    for (const [name, value] of Object.entries(attributes)) {
      part.setAttribute(name, value);
    }
    svg.append(part);
  }
  return svg;
}

/** Each tile's note, while its view has nothing to show. */
/** @type {WeakMap<HTMLElement, HTMLElement>} */
const notes = new WeakMap();

/**
 * Each tile's note: drawn in a tile whose view is blank, kept untouched
 * while its words still match, replaced when the media type changes its
 * wording, and taken out of the others.
 * @param {HTMLElement[]} nodes  the tiles, as placeTiles gave them
 * @param {string[]} views  each tile's view, in the same order
 * @param {string[]} blank  the views with nothing to show
 * @param {string} [mediaType]  the playing track's `media_type`
 */
export function placeNotes(nodes, views, blank, mediaType) {
  nodes.forEach((tile, i) => {
    const view = views[i];
    const note = notes.get(tile);
    if (!blank.includes(view)) {
      note?.remove();
      notes.delete(tile);
      return;
    }
    const words = cellNote(view, mediaType);
    if (note && note.textContent === words) {
      return;
    }
    note?.remove();
    const made = element(tile.ownerDocument, "p", "cell-note", words);
    made.prepend(cellIcon(tile.ownerDocument, view));
    tile.append(made);
    notes.set(tile, made);
  });
}
