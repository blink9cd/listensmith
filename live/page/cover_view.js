// The Cover view: the art, the timer under it, and the caption under that.
// Each part is rebuilt only when its own inputs change (the art for a new key
// or art flag, the timer when the duration becomes known or unknown, the
// caption for new text or end mark), and the timer is otherwise written only
// when its whole second changes, so a frame here costs next to nothing. A
// new cover waits off the page until its image decodes (art_hold.js), while
// the caption and timer change at once.
import { artSlot, dropPendingArt, placeArt } from "./art_hold.js";
import {
  artFrame,
  caption,
  captionSignature,
  element,
  rebuilt,
} from "./panes.js";
import { createTimer, updateTimer } from "./timer.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./art_hold.js").ArtSlot} ArtSlot */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */
/** @typedef {import("./timer.js").Timer} Timer */

/**
 * One Cover view and its parts as last built.
 * @typedef {object} CoverView
 * @property {HTMLElement} node
 * @property {HTMLElement} stack  the art and the timer, first in the node
 * @property {ArtSlot} art  the cover shown, and any waiting to replace it
 * @property {Built | null} timerPane  the timer's block and its signature
 * @property {Timer | null} timer
 * @property {Built | null} caption
 */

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
 * An empty Cover view; updateCover builds its parts.
 * @param {Document} doc
 * @returns {CoverView}
 */
export function coverView(doc) {
  const node = element(doc, "section", "art-pane");
  // The art and its timer share a stack, so views.css can size both from
  // one side and the timer runs exactly as wide as the art.
  const stack = element(doc, "div", "art-stack");
  node.append(stack);
  return {
    node,
    stack,
    art: artSlot(),
    timerPane: null,
    timer: null,
    caption: null,
  };
}

/**
 * Bring the Cover view up to `view` at `seconds`: the art, then the timer,
 * then the caption, each rebuilt only for its own inputs.
 * @param {CoverView} cover
 * @param {View} view  a view with a track (steps.js makes no-track idle)
 * @param {number} seconds
 * @param {boolean} endMark  whether the caption draws the end mark
 * @param {PageHost["after"]} [after]  the page's timer, for a new cover's
 *   hold limit
 */
export function updateCover(cover, view, seconds, endMark, after) {
  const doc = cover.node.ownerDocument;
  const key = /** @type {string} */ (view.key);
  const track = /** @type {Track} */ (view.track);
  const showArt = !!view.art && !missingArt.has(key);
  placeArt(
    cover.stack,
    cover.art,
    [key, !!view.art],
    () => artFrame(doc, view, key, showArt, () => rememberMissingArt(key)),
    after,
  );
  const duration = track.duration_seconds;
  cover.timerPane = rebuilt(cover.stack, cover.timerPane, [!!duration], () => {
    cover.timer = createTimer(doc, !!duration);
    return cover.timer.block;
  });
  updateTimer(/** @type {Timer} */ (cover.timer), seconds, duration);
  const signature = captionSignature(track, endMark);
  cover.caption = rebuilt(cover.node, cover.caption, signature, () =>
    caption(doc, track, endMark),
  );
}

/**
 * Drop the cover waiting to be shown, when the Cover view is taken down.
 * @param {CoverView} cover
 */
export function disposeCover(cover) {
  dropPendingArt(cover.art);
}
