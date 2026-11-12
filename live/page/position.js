// The live position, counted on from the moment a `now` event arrived.
//
// Both times are the page's own monotonic clock (performance.now()), never a
// wall clock: the tablet's clock is not the Mac's, and the event's position is
// already advanced to the relay's send time, so the only error left is one LAN
// delivery.

const MS_PER_SECOND = 1000;

/**
 * The position now, in seconds: the event's position plus the time since it
 * arrived times its rate while playing, held still in any other state, kept
 * within 0 and the duration when one is known.
 * @param {{state: string, position_seconds?: number, rate?: number}} view
 * @param {number} arrivedMs  performance.now() when the event arrived
 * @param {number} nowMs  performance.now() now
 * @param {number | undefined} durationSeconds
 * @returns {number} seconds
 */
export function livePosition(view, arrivedMs, nowMs, durationSeconds) {
  let seconds = view.position_seconds ?? 0;
  if (view.state === "playing") {
    seconds += ((nowMs - arrivedMs) / MS_PER_SECOND) * (view.rate ?? 1);
  }
  if (durationSeconds !== undefined) {
    seconds = Math.min(seconds, durationSeconds);
  }
  return Math.max(seconds, 0);
}
