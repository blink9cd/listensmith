// The cover wall's DOM: one square tile per recently played album, up to
// WALL_SHOWN_MAX, each holding its cover (dark until it loads, or if it
// never does), and a caption naming the last listen. Built once per answer
// and grid by wallPane; updateWall then changes only what moved: the one
// tile a swap gave a new key, and the caption's age. The decisions are
// wall.js's; render.js decides when to build or update.
import { element } from "./panes.js";
import {
  DRIFT_PERIOD_MS,
  WALL_DRIFT_PX,
  WALL_GAP_PX,
  driftAt,
  lastPlayed,
  recentKeys,
  rowWidth,
  shownCount,
  swapAt,
  wallKeys,
} from "./wall.js";

/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */
/** @typedef {import("./wall.js").WallGrid} WallGrid */

/**
 * Where the wall is in time.
 * @typedef {object} WallLook
 * @property {number} nowMs  the page's monotonic clock, for the drift's phase
 * @property {number} sinceMs  how long ago the answer arrived
 * @property {() => void} [lost]  told when a cover fails its retry too, so
 *   the keeper can ask for keys the relay serves now (idle_wall.js)
 */

const META_SEPARATOR = " · ";

/**
 * How long a cover that failed to load waits before it is asked for once
 * more. The relay refuses a burst past its per-peer or cover-read bound, so
 * a first failure may be load shed rather than a missing cover.
 */
export const COVER_RETRY_MS = 5000;

/**
 * The page's one-shot timer (PageHost's `after`): run later, cancellable.
 * @typedef {(ms: number, run: () => void) => () => void} After
 */

/** @type {WeakMap<HTMLElement, () => void>} */
const retryCancels = new WeakMap();

/**
 * Cancel any pending cover-retry timer on `tile`.
 * @param {HTMLElement} tile
 */
function cancelRetry(tile) {
  const cancel = retryCancels.get(tile);
  if (cancel) {
    retryCancels.delete(tile);
    cancel();
  }
}

/**
 * Show `key`'s cover in `tile`, in place of the one it held.
 * @param {HTMLElement} tile
 * @param {string} key
 * @param {After | undefined} after
 * @param {(() => void) | undefined} lost
 */
function showTile(tile, key, after, lost) {
  cancelRetry(tile);
  tile.dataset.key = key;
  tile.replaceChildren();
  addCover(tile, key, after, lost);
}

/**
 * Put `key`'s cover in `tile`. One that fails to load is removed, leaving
 * the tile dark; with a timer it is asked for once more after
 * COVER_RETRY_MS, unless the tile took another key or left the page. The
 * last failure, with no try left, is told to `lost`: the key may be one a
 * restarted relay never minted.
 * @param {HTMLElement} tile
 * @param {string} key
 * @param {After | undefined} after  undefined: no second try
 * @param {(() => void) | undefined} lost
 */
function addCover(tile, key, after, lost) {
  const doc = /** @type {Document} */ (tile.ownerDocument);
  const img = /** @type {HTMLImageElement} */ (
    element(doc, "img", "wall-cover")
  );
  // Decorative: the answer names no album, and the caption names the last.
  img.alt = "";
  img.src = `/cover/${encodeURIComponent(key)}`;
  // Whether the tile still shows `key` on the page: a cover that fails after
  // its tile moved on, or after the wall came down, concerns nobody.
  const current = () => tile.isConnected && tile.dataset.key === key;
  img.addEventListener(
    "error",
    () => {
      const stillShown = img.isConnected && current();
      img.remove();
      if (!stillShown) {
        return;
      }
      if (!after) {
        lost?.();
        return;
      }
      retryCancels.set(
        tile,
        after(COVER_RETRY_MS, () => {
          retryCancels.delete(tile);
          if (current()) {
            addCover(tile, key, undefined, lost);
          }
        }),
      );
    },
    { once: true },
  );
  tile.append(img);
}

/**
 * The caption over the wall's foot: how long ago, then the title and artist.
 * @param {Document} doc
 * @param {import("./wall.js").LastPlayed} last
 * @returns {HTMLElement}
 */
function wallCaption(doc, last) {
  const block = element(doc, "div", "wall-caption");
  const track = element(doc, "p", "wall-track");
  track.append(
    element(doc, "span", "wall-title", last.title),
    META_SEPARATOR,
    element(doc, "span", "wall-artist", last.artist),
  );
  block.append(element(doc, "p", "wall-ago", last.ago), track);
  return block;
}

/**
 * The wall for `recent` on a `grid`, its tiles and caption as `look` says:
 * one tile per album, up to WALL_SHOWN_MAX, and none for an empty answer.
 * The sizes, and the drift's reach and phase, reach the stylesheet as custom
 * properties set through the CSSOM, which the page's CSP allows where a
 * style attribute in markup would be refused.
 * @param {Document} doc
 * @param {RecentAnswer} recent
 * @param {WallGrid} grid
 * @param {WallLook} look
 * @param {After} [after]  the page's timer, for a failed cover's second try
 * @returns {HTMLElement}
 */
export function wallPane(doc, recent, grid, look, after) {
  const pane = element(doc, "section", "wall");
  pane.setAttribute("aria-label", "Recently played");
  pane.style.setProperty("--wall-drift-px", `${WALL_DRIFT_PX}px`);
  const tiles = element(doc, "div", "wall-grid");
  tiles.style.setProperty("--wall-tile", `${grid.size}px`);
  tiles.style.setProperty("--wall-gap", `${WALL_GAP_PX}px`);
  tiles.style.setProperty("--wall-width", `${rowWidth(grid)}px`);
  tiles.style.setProperty("--wall-drift-period", `${DRIFT_PERIOD_MS / 1000}s`);
  tiles.style.setProperty("--wall-drift-delay", driftAt(look.nowMs));
  const count = shownCount(recentKeys(recent).length);
  for (let i = 0; i < count; i += 1) {
    tiles.append(element(doc, "div", "wall-tile"));
  }
  pane.append(tiles);
  const last = lastPlayed(recent, look.sinceMs);
  if (last) {
    pane.append(wallCaption(doc, last));
  }
  updateWall(pane, recent, look, after);
  return pane;
}

/**
 * Bring `pane` to `look`'s time: each tile whose key changed (only one per
 * swap, and only with more albums than tiles) gets its new cover, and the
 * caption its age, while every other image stays as loaded.
 * @param {HTMLElement} pane  built by wallPane for the same answer
 * @param {RecentAnswer} recent
 * @param {WallLook} look
 * @param {After} [after]  the page's timer, for a failed cover's second try
 */
export function updateWall(pane, recent, look, after) {
  const keys = recentKeys(recent);
  const count = shownCount(keys.length);
  const swaps = swapAt(look.sinceMs, keys.length - count);
  const shown = wallKeys(keys, count, swaps);
  const tiles = pane.querySelectorAll(".wall-tile");
  tiles.forEach((node, i) => {
    const tile = /** @type {HTMLElement} */ (node);
    // A new tile has no key yet, which differs from every key.
    if (tile.dataset.key !== shown[i]) {
      showTile(tile, shown[i], after, look.lost);
    }
  });
  const last = lastPlayed(recent, look.sinceMs);
  if (!last) {
    return;
  }
  // wallPane drew the caption, since the same answer holds a last listen.
  const ago = /** @type {HTMLElement} */ (pane.querySelector(".wall-ago"));
  if (ago.textContent !== last.ago) {
    ago.textContent = last.ago;
  }
}
