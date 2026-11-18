// Draws one step of the live page into its root. DOM work only: no timers
// and no fetches of its own. main.js calls draw() on every event and, while
// playing, on every animation frame, so a frame must cost next to nothing:
// each pane is rebuilt only when its own inputs change (the art for a new key
// or art flag, the caption for new text, the right-hand pane for its step,
// record, or duration), a root class is touched only when it differs, and
// the lyrics pane does the least work a frame allows (lyrics_pane.js).
//
// Idle draws the cover wall (wall_pane.js) once idle_wall.js has fetched its
// answer, and nothing before; the wall is rebuilt only for a new answer,
// grid, or mode, and otherwise only the tile a swap changed is touched.
//
// The root keeps its layout class (`layout-split`); draw() owns only the
// `step-*` and `state-*` classes beside it, so a second layout later is a
// stylesheet and a class toggle, not a rewrite.
import { createLyricsPane, updateLyricsPane } from "./lyrics_pane.js";
import {
  artFrame,
  artistPanel,
  caption,
  captionSignature,
  element,
} from "./panes.js";
import { updateWall, wallPane } from "./wall_pane.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./steps.js").Step} Step */
/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./panes.js").ArtistInfo} ArtistInfo */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */
/** @typedef {import("./lyrics_pane.js").LyricsPane} LyricsPane */
/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */
/** @typedef {import("./wall.js").WallGrid} WallGrid */

/**
 * What the idle wall needs: the relay's `/recent` answer once fetched (none
 * before, which draws nothing), the grid for the screen, and its look.
 * @typedef {object} WallData
 * @property {RecentAnswer | undefined} recent
 * @property {WallGrid} grid
 * @property {number} nowMs  the page's monotonic clock
 * @property {number} sinceMs  how long ago the answer arrived
 * @property {() => void} [lost]  told when a cover fails its retry too
 */

/**
 * What one draw needs: the event's view, the live position, the records
 * fetched for its key so far, and the page's clock and timers (without
 * them the lyrics pane takes no drag or wheel input).
 * @typedef {object} DrawData
 * @property {View} view
 * @property {number} positionSeconds
 * @property {LyricsDoc} [lyrics]
 * @property {ArtistInfo} [artist]
 * @property {PageHost} [host]
 * @property {WallData} [wall]  read only while idle
 */

/**
 * One pane in the root and the signature of the inputs it was built from,
 * compared field by field.
 * @typedef {object} Built
 * @property {HTMLElement} node
 * @property {unknown[]} signature
 */

/**
 * What a root shows now, kept between draws so each one can skip the work
 * an earlier one already did.
 * @typedef {object} RootState
 * @property {Map<string, string>} modifiers  each class prefix's value
 * @property {HTMLElement | null} left  the art pane: the art and the caption
 * @property {Built | null} art
 * @property {Built | null} caption
 * @property {Built | null} right
 * @property {LyricsPane | null} lyrics  the right pane's state, when it is lyrics
 * @property {Built | null} wall  the cover wall, while idle
 */

/** @type {WeakMap<HTMLElement, RootState>} */
const roots = new WeakMap();

// The relay's key table holds this many tracks, so remembering more failed
// keys than that would only keep ones the relay has already forgotten.
const MISSING_ART_CAP = 64;

// Keys whose art failed to load, oldest first, so a rebuild for the same key
// draws the placeholder rather than asking for the missing art again.
/** @type {Set<string>} */
const missingArt = new Set();

/**
 * Remember that `key`'s art failed, dropping the oldest key past the cap.
 * @param {string} key
 */
function rememberMissingArt(key) {
  missingArt.add(key);
  if (missingArt.size > MISSING_ART_CAP) {
    missingArt.delete(/** @type {string} */ (missingArt.values().next().value));
  }
}

/**
 * `root`'s state, made on its first draw.
 * @param {HTMLElement} root
 * @returns {RootState}
 */
function stateOf(root) {
  let state = roots.get(root);
  if (!state) {
    state = {
      modifiers: new Map(),
      left: null,
      art: null,
      caption: null,
      right: null,
      lyrics: null,
      wall: null,
    };
    roots.set(root, state);
  }
  return state;
}

/**
 * Draw `step` for `state` into `root`.
 * @param {HTMLElement} root
 * @param {Step} step
 * @param {string} state
 * @param {DrawData} data
 */
export function draw(root, step, state, data) {
  // An artist step whose record has not arrived (or was refused) is large art.
  const shown = step === "artist" && !data.artist ? "art" : step;
  const held = stateOf(root);
  setModifier(root, held, "step-", shown);
  setModifier(root, held, "state-", state);
  if (shown === "idle") {
    clearTrack(held);
    placeWall(root, held, data.wall, data.host?.after);
    return;
  }
  dropWall(held);
  placeLeft(root, held, data.view);
  placeRight(root, held, shown, data);
  if (held.lyrics) {
    const duration = data.view.track?.duration_seconds;
    updateLyricsPane(held.lyrics, data.positionSeconds, duration);
  }
}

/**
 * Set `root`'s class starting with `prefix` to `prefix + value`, touching
 * the class list only when the value differs from the last one set.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {string} prefix
 * @param {string} value
 */
function setModifier(root, held, prefix, value) {
  const old = held.modifiers.get(prefix);
  if (old === value) {
    return;
  }
  if (old !== undefined) {
    root.classList.remove(prefix + old);
  }
  root.classList.add(prefix + value);
  held.modifiers.set(prefix, value);
}

/**
 * Take down the track's panes, for idle.
 * @param {RootState} held
 */
function clearTrack(held) {
  held.lyrics?.dispose();
  held.left?.remove();
  held.right?.node.remove();
  Object.assign(held, {
    left: null,
    art: null,
    caption: null,
    right: null,
    lyrics: null,
  });
}

/**
 * Take down the cover wall, on leaving idle or losing its answer.
 * @param {RootState} held
 */
function dropWall(held) {
  held.wall?.node.remove();
  held.wall = null;
}

/**
 * The idle screen: the cover wall for the answer held, rebuilt only for a
 * new answer or grid (a turned screen), else brought to the time; nothing before the
 * answer arrives.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {WallData | undefined} wall
 * @param {PageHost["after"]} [after]  the page's timer, for a cover's retry
 */
function placeWall(root, held, wall, after) {
  const recent = wall?.recent;
  if (!wall || !recent) {
    dropWall(held);
    return;
  }
  const { grid } = wall;
  const before = held.wall;
  const sign = [recent, grid.cols, grid.rows, grid.size];
  held.wall = rebuilt(root, before, sign, () =>
    wallPane(root.ownerDocument, recent, grid, wall, after),
  );
  if (held.wall === before) {
    updateWall(held.wall.node, recent, wall, after);
  }
}

/**
 * Whether two signatures hold the same fields, in order.
 * @param {unknown[]} a
 * @param {unknown[]} b
 * @returns {boolean}
 */
function sameSignature(a, b) {
  return a.length === b.length && a.every((field, i) => field === b[i]);
}

/**
 * `built` when its signature matches `signature`, else a new pane from
 * `make` put in its place (or appended to `parent` when there was none).
 * @param {HTMLElement} parent
 * @param {Built | null} built
 * @param {unknown[]} signature
 * @param {() => HTMLElement} make
 * @returns {Built}
 */
function rebuilt(parent, built, signature, make) {
  if (built && sameSignature(built.signature, signature)) {
    return built;
  }
  const node = make();
  if (built) {
    built.node.replaceWith(node);
  } else {
    parent.append(node);
  }
  return { node, signature };
}

/**
 * The left pane: the art, rebuilt for a new key or art flag, and the
 * caption under it, rebuilt when its text changes.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {View} view
 */
function placeLeft(root, held, view) {
  const doc = root.ownerDocument;
  if (!held.left) {
    held.left = element(doc, "section", "art-pane");
    root.prepend(held.left);
  }
  const left = held.left;
  // A view with a track always carries its key (steps.js makes no-track idle).
  const key = /** @type {string} */ (view.key);
  const track = /** @type {Track} */ (view.track);
  const showArt = !!view.art && !missingArt.has(key);
  held.art = rebuilt(left, held.art, [key, !!view.art], () =>
    artFrame(doc, view, key, showArt, () => rememberMissingArt(key)),
  );
  held.caption = rebuilt(left, held.caption, captionSignature(track), () =>
    caption(doc, track),
  );
}

/**
 * The right pane: lyrics, the artist panel, or none for large art, rebuilt
 * only when its own inputs change.
 * @param {HTMLElement} root
 * @param {RootState} held
 * @param {Step} shown
 * @param {DrawData} data
 */
function placeRight(root, held, shown, data) {
  if (shown === "art") {
    held.lyrics?.dispose();
    held.right?.node.remove();
    held.right = null;
    held.lyrics = null;
    return;
  }
  const durationKnown = !!data.view.track?.duration_seconds;
  // The artist flag only where the step draws the record: a late artist
  // record must not rebuild a lyrics pane (and lose its manual scroll).
  const signature = [
    data.view.key,
    shown,
    data.lyrics?.kind,
    shown === "artist" && !!data.artist,
    durationKnown,
  ];
  held.right = rebuilt(root, held.right, signature, () => {
    held.lyrics?.dispose();
    held.lyrics = null;
    return rightPane(root.ownerDocument, held, shown, data, durationKnown);
  });
}

/**
 * Build the right pane for `shown`, keeping the lyrics pane's state.
 * @param {Document} doc
 * @param {RootState} held
 * @param {Step} shown
 * @param {DrawData} data
 * @param {boolean} durationKnown
 * @returns {HTMLElement}
 */
function rightPane(doc, held, shown, data, durationKnown) {
  if (shown === "artist") {
    const key = /** @type {string} */ (data.view.key);
    return artistPanel(doc, key, /** @type {ArtistInfo} */ (data.artist));
  }
  const step = /** @type {"timed" | "untimed"} */ (shown);
  held.lyrics = createLyricsPane(
    doc,
    step,
    data.lyrics,
    durationKnown,
    data.host,
  );
  return held.lyrics.pane;
}
