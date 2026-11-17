// The idle grace. Music often reports `stopped` for a moment between tracks,
// so the relay sends an idle view there; drawing it would blank the page
// between every two songs. An idle view arriving while a track is shown holds
// that track still for IDLE_GRACE_MS instead, and a track arriving within the
// window replaces it directly. Pure: the clock is passed in, and the timer
// that calls expireGrace lives in main.js.
import { livePosition } from "./position.js";
import { fallbackStep } from "./steps.js";

/** @typedef {import("./steps.js").View} View */

/** How long an idle view holds the last track before the page goes idle. */
export const IDLE_GRACE_MS = 5000;

/**
 * The view the page shows, when its position was taken, and when a pending
 * grace ends (null when none is pending).
 * @typedef {object} Shown
 * @property {View} view
 * @property {number} arrivedMs  the page's monotonic clock, as livePosition takes it
 * @property {number | null} graceUntilMs
 */

/**
 * The page before its first event: idle, no grace pending.
 * @param {number} nowMs
 * @returns {Shown}
 */
export function initialShown(nowMs) {
  return { view: { state: "idle" }, arrivedMs: nowMs, graceUntilMs: null };
}

/**
 * `view` held still where it has reached at `nowMs`: a playing view becomes
 * paused at its live position; paused and stale ones already hold still.
 * @param {Shown} shown
 * @param {number} nowMs
 * @returns {View}
 */
function holdStill(shown, nowMs) {
  const { view } = shown;
  if (view.state !== "playing") {
    return view;
  }
  const duration = view.track?.duration_seconds;
  const position = livePosition(view, shown.arrivedMs, nowMs, duration);
  return { ...view, state: "paused", position_seconds: position };
}

/**
 * What the page shows once `incoming` arrives at `nowMs`.
 * @param {Shown} shown
 * @param {View} incoming
 * @param {number} nowMs
 * @returns {Shown}
 */
export function receiveView(shown, incoming, nowMs) {
  const showingTrack = fallbackStep(shown.view) !== "idle";
  if (fallbackStep(incoming) !== "idle" || !showingTrack) {
    return { view: incoming, arrivedMs: nowMs, graceUntilMs: null };
  }
  if (shown.graceUntilMs !== null) {
    return shown; // already holding: a repeated idle view does not extend it
  }
  return {
    view: holdStill(shown, nowMs),
    arrivedMs: nowMs,
    graceUntilMs: nowMs + IDLE_GRACE_MS,
  };
}

/**
 * Idle once a pending grace has run out by `nowMs`; otherwise unchanged.
 * @param {Shown} shown
 * @param {number} nowMs
 * @returns {Shown}
 */
export function expireGrace(shown, nowMs) {
  if (shown.graceUntilMs === null || nowMs < shown.graceUntilMs) {
    return shown;
  }
  return initialShown(nowMs);
}
