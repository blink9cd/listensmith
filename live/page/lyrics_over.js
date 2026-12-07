// Lyrics over cover: the track's cover blurred and dimmed full-bleed in the
// tile (the blur and dimming are tile_views.css's), and the lyrics pane over
// it, the same pane the Lyrics view draws, anchored a third down. The
// backdrop is rebuilt only for a new key or art flag; the pane only for its
// own inputs (lyrics_slot.js). A track with no lyrics draws the cover
// alone, sharp and with no note: the view is marked
// `is-bare`, which tile_views.css draws unblurred. Lyrics the frame flags
// draw their pane at once, and a fetch that settled with none draws the
// view bare, as the Lyrics cell shows its note (render.js). A track with no art, or
// art that fails to load, leaves the backdrop plain dark.
import { dropLyricsPane, lyricsSlot, placeLyricsPane } from "./lyrics_slot.js";
import { element, rebuilt } from "./panes.js";

/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./render.js").DrawData} DrawData */
/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Step} Step */
/** @typedef {import("./lyrics_slot.js").LyricsSlot} LyricsSlot */

/**
 * One Lyrics over cover view.
 * @typedef {object} LyricsOver
 * @property {HTMLElement} node
 * @property {Built | null} backdrop
 * @property {LyricsSlot} slot
 */

/**
 * An empty view; updateLyricsOver builds its parts.
 * @param {Document} doc
 * @returns {LyricsOver}
 */
export function lyricsOverView(doc) {
  const node = element(doc, "section", "lyrics-over");
  return { node, backdrop: null, slot: lyricsSlot() };
}

/**
 * The backdrop: the cover as a decorative image, or nothing to show.
 * @param {Document} doc
 * @param {View} view
 * @returns {HTMLElement}
 */
function backdrop(doc, view) {
  const layer = element(doc, "div", "lyrics-over-backdrop");
  layer.setAttribute("aria-hidden", "true");
  if (view.art) {
    const img = doc.createElement("img");
    img.alt = "";
    img.src = `/art/${encodeURIComponent(/** @type {string} */ (view.key))}`;
    img.addEventListener("error", () => img.remove());
    layer.append(img);
  }
  return layer;
}

/**
 * Bring the view up to `data`: the backdrop, then the lyrics over it, or,
 * for a step with no lyrics or lyrics a settled fetch brought none of, the
 * backdrop alone.
 * @param {LyricsOver} over
 * @param {Step} step
 * @param {DrawData} data
 * @param {boolean} footer  whether the pane shows the title and timer
 */
export function updateLyricsOver(over, step, data, footer) {
  const { view } = data;
  const doc = over.node.ownerDocument;
  over.backdrop = rebuilt(
    over.node,
    over.backdrop,
    [view.key, !!view.art],
    () => backdrop(doc, view),
  );
  // No lyrics step, or flagged lyrics a settled fetch brought none of.
  const bare =
    (step !== "timed" && step !== "untimed") ||
    (!data.lyrics && !!data.settled?.lyrics);
  // With force, a class already as asked is left untouched.
  over.node.classList.toggle("is-bare", bare);
  if (bare) {
    dropLyricsPane(over.slot);
    return;
  }
  placeLyricsPane(over.slot, over.node, step, data, footer);
}

/**
 * Take the view's pane down, stopping its size watch and timers.
 * @param {LyricsOver} over
 */
export function disposeLyricsOver(over) {
  dropLyricsPane(over.slot);
}
