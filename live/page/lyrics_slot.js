// One lyrics pane in its place, as the Lyrics view and Lyrics over cover
// each hold one: rebuilt only when its own inputs change (the key, the step,
// the fetched lyrics document, or its footer), then brought to the position.
// The artist record is not among its inputs, so a late one never rebuilds it
// (and loses its manual scroll). lyrics_pane.js draws the pane itself.
import { createLyricsPane, updateLyricsPane } from "./lyrics_pane.js";
import { rebuilt } from "./panes.js";

/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./lyrics_pane.js").LyricsPane} LyricsPane */
/** @typedef {import("./render.js").DrawData} DrawData */
/** @typedef {import("./steps.js").Track} Track */

/**
 * A pane's place: its node and signature, and its state.
 * @typedef {object} LyricsSlot
 * @property {Built | null} view
 * @property {LyricsPane | null} pane
 */

/** @returns {LyricsSlot} an empty slot */
export function lyricsSlot() {
  return { view: null, pane: null };
}

/**
 * Put `node` in `parent`, moving it there only when it is elsewhere.
 * @param {HTMLElement} parent
 * @param {HTMLElement} node
 */
export function seat(parent, node) {
  if (node.parentElement !== parent) {
    parent.append(node);
  }
}

/**
 * Take the pane down, stopping its size watch and snap-back timer.
 * @param {LyricsSlot} slot
 */
export function dropLyricsPane(slot) {
  slot.pane?.dispose();
  slot.view?.node.remove();
  slot.pane = null;
  slot.view = null;
}

/**
 * The pane in `parent`, rebuilt only for new inputs, then brought to the
 * position.
 * @param {LyricsSlot} slot
 * @param {HTMLElement} parent
 * @param {"timed" | "untimed"} step
 * @param {DrawData} data
 * @param {boolean} footer  whether it shows the title and timer (no Cover)
 */
export function placeLyricsPane(slot, parent, step, data, footer) {
  const { view } = data;
  const track = /** @type {Track} */ (view.track);
  const duration = track.duration_seconds;
  const spec = footer
    ? { title: track.title, durationKnown: !!duration }
    : null;
  const mediaType = track.media_type;
  const signature = [
    view.key,
    step,
    // The document itself, not its kind: retimed lyrics for the same key
    // arrive as a new document and must be drawn (main.js keeps one per fetch).
    data.lyrics,
    spec?.title,
    spec?.durationKnown,
    mediaType,
  ];
  slot.view = rebuilt(parent, slot.view, signature, () => {
    slot.pane?.dispose();
    const doc = parent.ownerDocument;
    slot.pane = createLyricsPane(
      doc,
      step,
      data.lyrics,
      data.host,
      spec,
      mediaType,
    );
    return slot.pane.pane;
  });
  seat(parent, slot.view.node);
  const pane = /** @type {LyricsPane} */ (slot.pane);
  const karaokeFill = data.display?.karaokeFill ?? false;
  updateLyricsPane(
    pane,
    data.positionSeconds,
    duration,
    view.ended === true,
    karaokeFill,
  );
}
