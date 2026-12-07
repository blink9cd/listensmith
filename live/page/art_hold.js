// The cover's slot in the Cover view. The first cover is placed at once; a
// new one (a track change) is built off the page and takes the old one's
// place only once its image has decoded, or once ART_HOLD_MS has passed.
// Swapping in an image that has not loaded left the art empty for a frame
// or more, the page's dark ground showing between two covers, which read as
// a flash on every track change. Settling swaps the frame from the decode's
// own callback, not from a frame, so it works while the frame loop is still.

import { rebuilt, sameSignature } from "./panes.js";

/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./lyrics_pane.js").PageHost} PageHost */

/**
 * How long a new cover may wait for its image before it is shown anyway:
 * long enough for a tablet to fetch and decode a large cover over the home
 * network, short enough that a stalled one never holds the old cover for
 * long into the next track.
 */
export const ART_HOLD_MS = 1500;

/**
 * A cover built and waiting to be shown, and how to stop its time limit.
 * @typedef {object} PendingArt
 * @property {Built} built
 * @property {() => void} cancel
 */

/**
 * The cover shown, and the one waiting to replace it.
 * @typedef {object} ArtSlot
 * @property {Built | null} shown
 * @property {PendingArt | null} pending
 */

/**
 * An empty slot: placeArt fills it.
 * @returns {ArtSlot}
 */
export function artSlot() {
  return { shown: null, pending: null };
}

/**
 * Drop the cover waiting in `slot`, if any, and its time limit, so neither
 * its decode nor its limit can show it later.
 * @param {ArtSlot} slot
 */
export function dropPendingArt(slot) {
  slot.pending?.cancel();
  slot.pending = null;
}

/**
 * The decode of the image in `node`, or null when there is nothing to wait
 * for: no image (the placeholder), or a browser without decode().
 * @param {HTMLElement} node
 * @returns {Promise<void> | null}
 */
function imageDecode(node) {
  const img = node.querySelector("img");
  return img && typeof img.decode === "function" ? img.decode() : null;
}

/**
 * Put `built` where the slot's shown cover is.
 * @param {ArtSlot} slot
 * @param {Built} built
 */
function show(slot, built) {
  /** @type {Built} */ (slot.shown).node.replaceWith(built.node);
  slot.shown = built;
}

/**
 * Bring `slot` to the cover `signature` names: unchanged when it is shown
 * or already waiting, placed at once when the slot is empty or the new
 * frame has no image to wait for, and otherwise built off the page and
 * shown when its image decodes (or fails to), or after ART_HOLD_MS when
 * `after` is given.
 * @param {HTMLElement} parent  where the first cover is appended
 * @param {ArtSlot} slot
 * @param {unknown[]} signature
 * @param {() => HTMLElement} make
 * @param {PageHost["after"]} [after]  the page's timer, for the limit
 */
export function placeArt(parent, slot, signature, make, after) {
  if (!slot.shown) {
    slot.shown = rebuilt(parent, null, signature, make);
    return;
  }
  if (sameSignature(slot.shown.signature, signature)) {
    dropPendingArt(slot);
    return;
  }
  if (slot.pending && sameSignature(slot.pending.built.signature, signature)) {
    return;
  }
  dropPendingArt(slot);
  const built = { node: make(), signature };
  const decoding = imageDecode(built.node);
  if (!decoding) {
    show(slot, built);
    return;
  }
  /** @type {PendingArt} */
  const pending = { built, cancel: () => {} };
  const settle = () => {
    // A later cover, or a return to the shown one, has dropped this one.
    if (slot.pending !== pending) {
      return;
    }
    pending.cancel();
    slot.pending = null;
    show(slot, built);
  };
  slot.pending = pending;
  // A failed decode is settled too: artFrame has put the placeholder in.
  decoding.then(settle, settle);
  if (after) {
    pending.cancel = after(ART_HOLD_MS, settle);
  }
}
