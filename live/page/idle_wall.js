// The idle wall's timing: on going idle, fetch the recent albums once and,
// once they arrive, run one interval timer that redraws the wall (its swaps
// every SWAP_INTERVAL_MS when there are more albums than tiles, else the
// caption's age; none when neither changes); on leaving idle, stop both.
// While idle, the answer is fetched again when the event stream reconnects
// and when a cover is lost: the relay mints its cover keys afresh each time
// it starts, so after a restart the keys held here name no cover, and only a
// new answer brings keys it serves.
// The browser's fetch, clock, timers, and screen size are passed in, so the
// suite drives it with fakes; main.js hands it the real ones.
//
// "Idle" here means the answer is wanted: main.js syncs it true while idle
// and while a Recent wall tile is shown (answer_keepers.js `wantedAnswers`),
// so a wall tile keeps the answer, its swap clock, and its refetches too.
import { filterRecent } from "./media_filter.js";
import { WALL_DRIFT_PX, gridFor, recentKeys, wallTickMs } from "./wall.js";

/** @typedef {import("./setup_store.js").MediaFilter} MediaFilter */
/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */
/** @typedef {import("./render.js").WallData} WallData */
/** @typedef {import("./render.js").RecentHeld} RecentHeld */

/**
 * The least time between two fetches a lost cover may ask for, so a cover
 * the relay never has (or a relay that is down) costs one fetch a minute at
 * most, however many tiles fail; one lost inside the window waits for its
 * end. A reconnect is not held to it.
 */
export const REFETCH_MIN_MS = 60000;

/** The cancel held while no interval runs: there is nothing to stop. */
function noTimer() {}

/**
 * The browser seams the keeper uses.
 * @typedef {object} WallSeams
 * @property {() => Promise<unknown>} fetchRecent  `/recent`, uncached; undefined on failure
 * @property {() => number} now  the page's monotonic clock
 * @property {(ms: number, run: () => void) => () => void} every  an interval; returns its cancel
 * @property {(ms: number, run: () => void) => () => void} after  a one-shot timer; returns its cancel
 * @property {() => {width: number, height: number}} screen  the viewport, in CSS pixels
 */

/**
 * The idle wall's keeper. Before the first answer arrives, or when it fails,
 * the wall's data holds none and idle stays plain dark; a later fetch that
 * fails keeps the answer already shown.
 * @param {() => void} redraw
 * @param {WallSeams} seams
 * @returns {{
 *   sync: (nowIdle: boolean) => void,
 *   reconnected: () => void,
 *   refresh: () => void,
 *   answer: (nowMs: number, filter?: MediaFilter) => RecentHeld,
 *   data: (nowMs: number, filter?: MediaFilter) => WallData,
 * }}
 */
export function idleWall(redraw, seams) {
  /** @type {RecentAnswer | undefined} */
  let recent;
  /** @type {RecentAnswer | undefined} */
  let cachedSource;
  /** @type {MediaFilter} */
  let cachedFilter = "both";
  /** @type {RecentAnswer | undefined} */
  let cachedFiltered;
  let arrivedMs = 0;
  let cancel = noTimer;
  let idle = false;
  // Each fetch's number, bumped too when idle starts or ends, so only the
  // newest fetch of the current idle spell is kept.
  let asked = 0;
  let pending = false;
  let askedMs = 0;

  /** @param {unknown} answer */
  const accept = (answer) => {
    if (!answer || typeof answer !== "object") {
      return;
    }
    // The same answer again (no restart, nothing played) keeps the wall and
    // its swap clock as they are.
    if (recent && JSON.stringify(answer) === JSON.stringify(recent)) {
      return;
    }
    cancel();
    recent = /** @type {RecentAnswer} */ (answer);
    arrivedMs = seams.now();
    // Started here, on the swap clock's own zero, so each tick lands a whole
    // interval (plus the timer's lateness) past a boundary and makes exactly
    // one swap; started at sync, a tick would sit one fetch latency before
    // each boundary and jitter could skip one.
    const tick = wallTickMs(recent);
    cancel = tick > 0 ? seams.every(tick, redraw) : noTimer;
    redraw();
  };

  // The one fetch a throttled lost cover waits for, armed at most once.
  let cancelDeferred = noTimer;
  const dropDeferred = () => {
    cancelDeferred();
    cancelDeferred = noTimer;
  };

  const fetchAnswer = () => {
    dropDeferred();
    asked += 1;
    const mine = asked;
    pending = true;
    askedMs = seams.now();
    seams.fetchRecent().then((answer) => {
      if (mine === asked) {
        pending = false;
        accept(answer);
      }
    });
  };

  // A fetch already pending is the answer to a lost cover. Past the window
  // a lost cover fetches at once; inside it, it arms the one deferred fetch
  // for the window's end, since a cover fails a few seconds after the fetch
  // that drew it and, with no swaps, no later loss would come to ask again.
  const coverLost = () => {
    if (!idle || pending) {
      return;
    }
    const wait = askedMs + REFETCH_MIN_MS - seams.now();
    if (wait <= 0) {
      fetchAnswer();
    } else if (cancelDeferred === noTimer) {
      cancelDeferred = seams.after(wait, fetchAnswer);
    }
  };

  /**
   * Filter `recent` by `filter`, memoized by `(recent, filter)` so animation
   * frames reuse the same object reference and never trigger DOM rebuilds.
   * @param {MediaFilter} filter
   * @returns {RecentAnswer | undefined}
   */
  const filtered = (filter) => {
    if (!recent || filter === "both") {
      return recent;
    }
    if (recent !== cachedSource || filter !== cachedFilter) {
      cachedSource = recent;
      cachedFilter = filter;
      cachedFiltered = filterRecent(recent, filter);
    }
    return cachedFiltered;
  };

  /**
   * The answer held and its age, without the grid: what a Recent wall tile
   * reads every frame, so it never measures the screen.
   * @param {number} nowMs
   * @param {MediaFilter} [filter]
   * @returns {RecentHeld}
   */
  const answer = (nowMs, filter = "both") => ({
    recent: filtered(filter),
    nowMs,
    sinceMs: nowMs - arrivedMs,
    lost: coverLost,
  });

  return {
    sync(nowIdle) {
      if (nowIdle === idle) {
        return;
      }
      idle = nowIdle;
      asked += 1;
      pending = false;
      dropDeferred();
      cancel();
      cancel = noTimer;
      recent = undefined;
      if (idle) {
        fetchAnswer();
      }
    },
    reconnected() {
      if (idle) {
        fetchAnswer();
      }
    },
    // A new track while a Recent wall tile is shown: the last one may now
    // be among the recent albums.
    refresh() {
      if (idle) {
        fetchAnswer();
      }
    },
    answer,
    data(nowMs, filter = "both") {
      const { width, height } = seams.screen();
      // The tiles keep the drift's reach from each edge, so the drift never
      // carries one off the screen.
      const room = 2 * WALL_DRIFT_PX;
      const shownRecent = filtered(filter);
      const albums = shownRecent ? recentKeys(shownRecent).length : 0;
      const grid = gridFor(albums, width - room, height - room);
      return { ...answer(nowMs, filter), grid };
    },
  };
}
