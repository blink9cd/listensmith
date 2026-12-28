// When round two's changing answers are fetched, and which one is kept:
// Status polled every STATUS_POLL_MS while a Status tile is shown, Track
// facts on each key change while a Track facts tile is shown and again
// until its answer settles (facts.js `awaitsCountedPlay`), and which of
// those (and the recent wall) the drawn tiles want at all. Each keeper
// adopts only its newest answer, as recordsKeeper does for lyrics
// (steps.js), so a slow answer landing late never replaces a newer one.
// The browser's fetch and timer are passed in; main.js hands it the real
// ones, and the suite fakes.

/** How often a shown Status tile asks again: the relay's own refresh, 30 s. */
export const STATUS_POLL_MS = 30000;

/** Nothing to stop. */
function noTimer() {}

/**
 * Whether two parsed answers hold the same fields, in the same order.
 * @param {unknown} a
 * @param {unknown} b
 * @returns {boolean}
 */
function sameJson(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * Which answers the drawn tiles want: the recent albums while idle or while
 * a Recent wall or History tile is shown, Status while its tile is shown, and
 * Track facts while not idle and a Track facts, Album, or Artist and album
 * tile is shown.
 * @param {string} step  the step drawn (steps.js)
 * @param {string[]} tiles  the views drawn, as draw() answers
 * @returns {{recent: boolean, status: boolean, facts: boolean}}
 */
export function wantedAnswers(step, tiles) {
  const notIdle = step !== "idle";
  return {
    recent: !notIdle || tiles.includes("wall") || tiles.includes("history"),
    status: tiles.includes("status"),
    facts:
      notIdle &&
      (tiles.includes("facts") ||
        tiles.includes("album") ||
        tiles.includes("artist-album")),
  };
}

/**
 * A keeper polling one answer while shown: at once on being shown, then
 * every `intervalMs`; hidden, it stops and drops the answers in flight. A
 * failed or malformed answer keeps the one held, and an unchanged one draws
 * nothing new.
 * @template T
 * @param {() => void} redraw
 * @param {{
 *   fetch: () => Promise<unknown>,
 *   every: (ms: number, run: () => void) => () => void,
 * }} seams
 * @param {(json: unknown) => T | null} parse
 * @param {number} intervalMs
 * @returns {{sync: (shown: boolean) => void, current: () => T | undefined}}
 */
export function pollKeeper(redraw, seams, parse, intervalMs) {
  /** @type {T | undefined} */
  let held;
  let heldJson = "";
  let cancel = noTimer;
  let shown = false;
  // Each request's number; an answer counts only when newer than both the
  // last adopted and the last hiding.
  let asked = 0;
  let floor = 0;

  const ask = () => {
    asked += 1;
    const mine = asked;
    seams.fetch().then((json) => {
      const parsed = mine > floor ? parse(json) : null;
      if (parsed === null) {
        return;
      }
      floor = mine;
      const text = JSON.stringify(parsed);
      if (text !== heldJson) {
        held = parsed;
        heldJson = text;
        redraw();
      }
    });
  };

  return {
    sync(next) {
      if (next === shown) {
        return;
      }
      shown = next;
      cancel();
      cancel = noTimer;
      floor = asked;
      if (shown) {
        ask();
        cancel = seams.every(intervalMs, ask);
      }
    },
    current: () => held,
  };
}

/**
 * A keeper fetching one answer per key: asked when a shown tile's key
 * differs from the last asked (so a key that returns, or a tile shown
 * again, is asked again: its counts may have grown), then every
 * `intervalMs` until a good answer that `again` does not hold back
 * arrives. One timer at most, stopped when the tile goes or the key
 * changes. An answer is adopted only when newer than the last adopted and
 * the last key change, so the newest wins, and a failed or malformed one
 * never replaces a good one. A key is `failed` from its first such answer
 * (redrawn once, so its tile can say so) until a good one arrives; before
 * any answer it is still being asked, and not failed.
 * @template T
 * @param {() => void} redraw
 * @param {{
 *   fetch: (key: string) => Promise<unknown>,
 *   every: (ms: number, run: () => void) => () => void,
 * }} seams
 * @param {(json: unknown) => T | null} parse
 * @param {(value: T) => boolean} again  whether a good answer is asked again
 * @param {number} intervalMs
 * @returns {{
 *   sync: (key: string | null) => void,
 *   current: (key: string | undefined) => T | undefined,
 *   failed: (key: string | undefined) => boolean,
 * }}
 */
export function keyedKeeper(redraw, seams, parse, again, intervalMs) {
  /** @type {{key: string, value: T} | null} */
  let held = null;
  /** @type {string | null} */
  let askedKey = null;
  // The key whose ask brought a failed or malformed answer and no good one.
  /** @type {string | null} */
  let failedKey = null;
  let cancel = noTimer;
  let asked = 0;
  let floor = 0;

  /** @param {string} key */
  const ask = (key) => {
    asked += 1;
    const mine = asked;
    seams.fetch(key).then((json) => {
      if (mine <= floor) {
        return;
      }
      const value = parse(json);
      if (value === null) {
        noteFailure(key);
        return;
      }
      floor = mine;
      failedKey = null;
      if (!again(value)) {
        cancel();
        cancel = noTimer;
      }
      // The same answer again keeps the one held, so its view is not rebuilt.
      if (held?.key !== key || !sameJson(held.value, value)) {
        held = { key, value };
        redraw();
      }
    });
  };

  /**
   * Mark `key` failed, redrawing only when that is news: a key with a good
   * answer held, or already failed, is left as it is.
   * @param {string} key
   */
  const noteFailure = (key) => {
    if (held?.key === key || failedKey === key) {
      return;
    }
    failedKey = key;
    redraw();
  };

  return {
    sync(key) {
      if (key === askedKey) {
        return;
      }
      cancel();
      cancel = noTimer;
      floor = asked;
      askedKey = key;
      failedKey = null;
      if (key !== null) {
        ask(key);
        cancel = seams.every(intervalMs, () => ask(key));
      }
    },
    current: (key) => (held && held.key === key ? held.value : undefined),
    failed: (key) => failedKey === key,
  };
}
