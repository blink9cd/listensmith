// The cover wall's decisions: the idle screen's recently played album
// covers, newest at the top left, one square tile per album up to
// WALL_SHOWN_MAX, as large as fit the screen. Pure: the screen's size, the
// page's clock, and the relay's `/recent` answer are passed in; wall_pane.js
// builds the DOM, and idle_wall.js runs the fetch and the one timer.
//
// The wall moves so a screen kept awake never holds one picture still: the
// whole grid drifts a few pixels over minutes, a CSS animation (live.css),
// so the frame loop stays stopped while idle, and with more albums than
// tiles one tile at a time takes the next cover off the wall.

import { isRecord, textOrNull } from "./checks.js";

/**
 * The relay's `/recent` answer, as it arrives: every
 * field is checked before use, since it is parsed from the network.
 * @typedef {object} RecentAnswer
 * @property {unknown} [albums]  `[{key}]`, newest first
 * @property {unknown} [last]  `{title, artist, ago_seconds}`, absent with no listen
 * @property {unknown} [tracks]  `[{title, artist, album, ago_seconds, cover_key}]`, newest first
 */

/**
 * One chronological recent listen entry from `/recent`.
 * @typedef {object} RecentTrackEntry
 * @property {string} title
 * @property {string} artist
 * @property {string | null} album
 * @property {number} agoSeconds
 * @property {string | null} coverKey
 */

/**
 * Parsed `/recent` answer: album keys, optional last listen, and chronological tracks.
 * @typedef {object} Recent
 * @property {string[]} albums
 * @property {LastPlayed | null} last
 * @property {RecentTrackEntry[]} tracks
 */

/**
 * The caption's three lines, ready to draw.
 * @typedef {object} LastPlayed
 * @property {string} ago  "Last played 12 min ago"
 * @property {string} title
 * @property {string} artist
 */

/**
 * The wall's columns, rows, and square tile size in CSS pixels (gridFor's
 * answer).
 * @typedef {object} WallGrid
 * @property {number} cols
 * @property {number} rows
 * @property {number} size
 */

/** The most covers on the wall at once: about 6 by 2 wide, 4 by 3 on an iPad. */
export const WALL_SHOWN_MAX = 12;

/** The space between tiles, in CSS pixels; live.css reads it as --wall-gap. */
export const WALL_GAP_PX = 6;

/**
 * How far the drift moves the wall each way, in CSS pixels; live.css reads it
 * as --wall-drift-px, and idle_wall.js keeps the tiles that far from each
 * edge so the drift never carries one off the screen.
 */
export const WALL_DRIFT_PX = 12;

/** One way of the drift; the animation runs there and back, alternately. */
export const DRIFT_PERIOD_MS = 240000;

/** How often, with more albums than tiles, one tile takes the next cover. */
export const SWAP_INTERVAL_MS = 10000;

/**
 * How often a wall that never swaps redraws its caption, whose age reads in
 * whole minutes, so a tick a minute keeps it at most a minute behind.
 */
export const CAPTION_INTERVAL_MS = 60000;

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_DAY = 86400;

/**
 * How many tiles a wall with `albums` albums shows: each album, up to
 * WALL_SHOWN_MAX; a count that is not a whole positive number shows none.
 * @param {number} albums
 * @returns {number}
 */
export function shownCount(albums) {
  const whole = Math.floor(albums);
  return whole > 0 ? Math.min(whole, WALL_SHOWN_MAX) : 0;
}

/**
 * A screen length fit to divide: NaN, Infinity, or below zero (a screen not
 * measured) is zero, which gives a zero tile rather than a NaN one.
 * @param {number} length
 * @returns {number}
 */
function measured(length) {
  return Number.isFinite(length) && length > 0 ? length : 0;
}

/**
 * The grid for `count` albums on a `width` by `height` screen: of every
 * column count from 1 to the shown count, the one giving the largest square
 * tile, less the gap, with rows enough for every tile; on a tie the fewer
 * rows win, and on a tie in rows too the fewer columns. No albums is no grid.
 * @param {number} count  the albums in the answer; past WALL_SHOWN_MAX, that many
 * @param {number} width  CSS pixels
 * @param {number} height  CSS pixels
 * @returns {WallGrid}
 */
export function gridFor(count, width, height) {
  const shown = shownCount(count);
  const across = measured(width);
  const down = measured(height);
  let best = { cols: 0, rows: 0, size: 0 };
  // At most WALL_SHOWN_MAX tries, so even an unmeasured screen never hangs.
  for (let cols = 1; cols <= shown; cols += 1) {
    const rows = Math.ceil(shown / cols);
    const cell = Math.floor(Math.min(across / cols, down / rows));
    const size = Math.max(0, cell - WALL_GAP_PX);
    if (
      best.cols === 0 ||
      size > best.size ||
      (size === best.size && rows < best.rows)
    ) {
      best = { cols, rows, size };
    }
  }
  return best;
}

/**
 * How wide a full row of `grid` is, in CSS pixels: its tiles and the gaps
 * between them. The stylesheet holds the rows to this width, so each row
 * wraps after `grid.cols` tiles.
 * @param {WallGrid} grid
 * @returns {number}
 */
export function rowWidth(grid) {
  return grid.cols > 0
    ? grid.cols * grid.size + (grid.cols - 1) * WALL_GAP_PX
    : 0;
}

/**
 * The drift's phase at page time `ms`, as the negative CSS animation delay
 * that starts a new wall there: a wall rebuilt mid-drift (a new answer, a
 * turned screen) then carries on from where the last one was, not from the
 * start of its path.
 * @param {number} ms  the page's monotonic clock
 * @returns {string}  e.g. "-1.5s"
 */
export function driftAt(ms) {
  const phase = ms % (2 * DRIFT_PERIOD_MS);
  return phase === 0 ? "0s" : `${-phase / 1000}s`;
}

/**
 * How many swaps the wall has made `ms` after its answer arrived, with
 * `waiting` keys off the wall: none when none wait, so a wall showing every
 * key it has never changes.
 * @param {number} ms
 * @param {number} waiting  the keys past the wall's tiles
 * @returns {number}
 */
export function swapAt(ms, waiting) {
  return waiting > 0 && ms > 0 ? Math.floor(ms / SWAP_INTERVAL_MS) : 0;
}

/**
 * The key each tile shows after `swaps` swaps, for at most `tiles` tiles
 * and never more tiles than keys. Swap n gives tile n mod tiles the next key
 * off the wall, oldest last and then the newest again, so the wall always
 * shows its keys in a row of the list and never one key twice.
 * @param {string[]} keys  newest first
 * @param {number} tiles
 * @param {number} swaps
 * @returns {string[]}
 */
export function wallKeys(keys, tiles, swaps) {
  const shown = Math.min(keys.length, tiles);
  const turns = keys.length > shown ? swaps : 0;
  return Array.from({ length: shown }, (_, tile) => {
    // How many times this tile has been swapped: at swaps tile, tile +
    // shown, tile + 2 shown, and so on.
    const swapped =
      turns > tile ? Math.floor((turns - tile - 1) / shown) + 1 : 0;
    return keys[(tile + swapped * shown) % keys.length];
  });
}

/**
 * How often the wall for `recent` needs redrawing: every SWAP_INTERVAL_MS
 * with more albums than tiles, else every CAPTION_INTERVAL_MS for the
 * caption's age, else never (0), since nothing on it changes.
 * @param {RecentAnswer} recent
 * @returns {number}
 */
export function wallTickMs(recent) {
  const albums = recentKeys(recent).length;
  if (albums > shownCount(albums)) {
    return SWAP_INTERVAL_MS;
  }
  return lastPlayed(recent, 0) ? CAPTION_INTERVAL_MS : 0;
}

/**
 * The answer's keys, newest first, skipping any entry without a string key.
 * @param {RecentAnswer} recent
 * @returns {string[]}
 */
export function recentKeys(recent) {
  const albums = Array.isArray(recent.albums) ? recent.albums : [];
  return albums
    .map((album) => album?.key)
    .filter((key) => typeof key === "string" && key !== "");
}

/**
 * How long ago a listen was, in the caption's words.
 * @param {number} seconds
 * @returns {string}
 */
export function agoText(seconds) {
  if (seconds < SECONDS_PER_MINUTE) {
    return "Last played just now";
  }
  if (seconds < SECONDS_PER_HOUR) {
    return `Last played ${Math.floor(seconds / SECONDS_PER_MINUTE)} min ago`;
  }
  if (seconds < SECONDS_PER_DAY) {
    return `Last played ${Math.floor(seconds / SECONDS_PER_HOUR)} hr ago`;
  }
  const days = Math.floor(seconds / SECONDS_PER_DAY);
  return `Last played ${days} ${days === 1 ? "day" : "days"} ago`;
}

/**
 * The caption for the answer's last listen, `sinceMs` after the answer
 * arrived, or null when it holds none (or a malformed one).
 * @param {RecentAnswer} recent
 * @param {number} sinceMs
 * @returns {LastPlayed | null}
 */
export function lastPlayed(recent, sinceMs) {
  const last = /** @type {Record<string, unknown> | null | undefined} */ (
    recent.last
  );
  if (
    typeof last?.title !== "string" ||
    typeof last.artist !== "string" ||
    typeof last.ago_seconds !== "number" ||
    !Number.isFinite(last.ago_seconds) ||
    !(last.ago_seconds >= 0)
  ) {
    return null;
  }
  const ago = agoText(last.ago_seconds + sinceMs / 1000);
  return { ago, title: last.title, artist: last.artist };
}

/**
 * Parse one chronological track entry from `/recent`, or null when malformed.
 * @param {unknown} entry
 * @returns {RecentTrackEntry | null}
 */
function parseRecentTrack(entry) {
  if (!isRecord(entry)) {
    return null;
  }
  const title = textOrNull(entry.title);
  const artist = textOrNull(entry.artist);
  const ago = entry.ago_seconds;
  if (
    title === null ||
    artist === null ||
    typeof ago !== "number" ||
    !Number.isFinite(ago) ||
    ago < 0
  ) {
    return null;
  }
  return {
    title,
    artist,
    album: textOrNull(entry.album),
    agoSeconds: ago,
    coverKey: textOrNull(entry.cover_key),
  };
}

/**
 * Parse a `/recent` JSON answer into album keys, optional last listen, and
 * chronological tracks; malformed entries are skipped and missing sections
 * default to empty.
 * @param {unknown} json
 * @param {number} [sinceMs]
 * @returns {Recent}
 */
export function parseRecent(json, sinceMs = 0) {
  if (!isRecord(json)) {
    return { albums: [], last: null, tracks: [] };
  }
  const answer = /** @type {RecentAnswer} */ (json);
  const tracks = Array.isArray(answer.tracks)
    ? /** @type {RecentTrackEntry[]} */ (
        answer.tracks.map(parseRecentTrack).filter(Boolean)
      )
    : [];
  return {
    albums: recentKeys(answer),
    last: lastPlayed(answer, sinceMs),
    tracks,
  };
}
