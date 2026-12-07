// Recent wall in a tile: the cover wall (wall_pane.js) sized to its tile,
// not the screen, under a small now-playing card (the cover, the title, and
// the artist). The tile is measured once when drawn and again only after it
// resizes, never in a frame. The wall's own caption names the last listen,
// which a playing track makes stale, so the tile draws the answer without
// it; the card says what plays instead. Idle still draws the wall over the
// whole screen (render.js).
import { element, rebuilt } from "./panes.js";
import { WALL_DRIFT_PX, gridFor, recentKeys } from "./wall.js";
import { updateWall, wallPane } from "./wall_pane.js";

/** @typedef {import("./panes.js").Built} Built */
/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */
/** @typedef {import("./render.js").RecentHeld} RecentHeld */
/** @typedef {import("./wall_pane.js").After} After */

/**
 * One Recent wall tile.
 * @typedef {object} WallTile
 * @property {HTMLElement} node
 * @property {Built | null} card
 * @property {Built | null} wall
 * @property {{width: number, height: number} | null} size  null: measure again
 * @property {RecentAnswer | undefined} source  the answer last drawn from
 * @property {RecentAnswer | undefined} shown  that answer without its caption
 * @property {() => void} stop  stops watching the tile's size
 */

/**
 * Call `resized` whenever `node` resizes, by a ResizeObserver where the
 * browser has one, else on the window's resize.
 * @param {HTMLElement} node
 * @param {() => void} resized
 * @returns {() => void}  stops watching
 */
function watchSize(node, resized) {
  const win = /** @type {Window & typeof globalThis} */ (
    node.ownerDocument.defaultView
  );
  if (win.ResizeObserver) {
    const observer = new win.ResizeObserver(resized);
    observer.observe(node);
    return () => observer.disconnect();
  }
  win.addEventListener("resize", resized);
  return () => win.removeEventListener("resize", resized);
}

/**
 * An empty Recent wall tile, watching its own size.
 * @param {Document} doc
 * @param {() => void} [redraw]  the page's redraw, after a resize
 * @returns {WallTile}
 */
export function wallTileView(doc, redraw) {
  const node = element(doc, "section", "wall-view");
  /** @type {WallTile} */
  const tile = {
    node,
    card: null,
    wall: null,
    size: null,
    source: undefined,
    shown: undefined,
    // Fires only after a resize, by which time `tile` is assigned.
    stop: watchSize(node, () => {
      tile.size = null;
      redraw?.();
    }),
  };
  return tile;
}

/**
 * The now-playing card: a small cover when the track has art, the title,
 * and the artist.
 * @param {Document} doc
 * @param {View} view
 * @returns {HTMLElement}
 */
function wallCard(doc, view) {
  const card = element(doc, "div", "wall-card");
  const track = /** @type {Track} */ (view.track);
  if (view.art) {
    const cover = /** @type {HTMLImageElement} */ (
      element(doc, "img", "wall-card-cover")
    );
    cover.alt = "";
    cover.src = `/art/${encodeURIComponent(/** @type {string} */ (view.key))}`;
    cover.addEventListener("error", () => cover.remove());
    card.append(cover);
  }
  const words = element(doc, "div", "wall-card-words");
  words.append(
    element(doc, "p", "wall-card-title", track.title),
    element(doc, "p", "wall-card-artist", track.artist),
  );
  card.append(words);
  return card;
}

/**
 * The answer as the tile draws it: its albums, without its last listen.
 * Kept per answer, so a frame compares the same object.
 * @param {WallTile} tile
 * @param {RecentAnswer} recent
 * @returns {RecentAnswer}
 */
function withoutCaption(tile, recent) {
  if (tile.source !== recent) {
    tile.source = recent;
    tile.shown = { albums: recent.albums };
  }
  return /** @type {RecentAnswer} */ (tile.shown);
}

/**
 * Bring the tile up to `view` and the held answer: the card, then the wall
 * for the tile's size, rebuilt only for a new answer or size; none before
 * the answer arrives. The node must be in its tile, to be measured.
 * @param {WallTile} tile
 * @param {View} view
 * @param {RecentHeld | undefined} held
 * @param {After} [after]  the page's timer, for a cover's retry
 */
export function updateWallTile(tile, view, held, after) {
  const doc = tile.node.ownerDocument;
  const track = /** @type {Track} */ (view.track);
  const sign = [view.key, !!view.art, track.title, track.artist];
  tile.card = rebuilt(tile.node, tile.card, sign, () => wallCard(doc, view));
  const recent = held?.recent;
  if (!recent) {
    tile.wall?.node.remove();
    tile.wall = null;
    return;
  }
  const look = /** @type {RecentHeld} */ (held);
  tile.size ??= {
    width: tile.node.clientWidth,
    height: tile.node.clientHeight,
  };
  const shown = withoutCaption(tile, recent);
  // The covers keep the drift's reach from each edge, as idle's do.
  const room = 2 * WALL_DRIFT_PX;
  const count = recentKeys(shown).length;
  const grid = gridFor(count, tile.size.width - room, tile.size.height - room);
  const before = tile.wall;
  const wallSign = [shown, grid.cols, grid.rows, grid.size];
  tile.wall = rebuilt(tile.node, before, wallSign, () =>
    wallPane(doc, shown, grid, look, after),
  );
  if (tile.wall === before) {
    updateWall(tile.wall.node, shown, look, after);
  }
}

/**
 * Stop watching the tile's size, when it is taken down.
 * @param {WallTile} tile
 */
export function disposeWallTile(tile) {
  tile.stop();
}
