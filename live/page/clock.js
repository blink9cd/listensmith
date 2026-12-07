// The timer's text (timer.js draws it under the cover): elapsed and total,
// each on its own and together as the timer's accessible text, and the share
// played that its hairline bar shows.
import { untimedFraction } from "./scroll.js";

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;

/**
 * A two-digit field, zero-padded.
 * @param {number} value
 * @returns {string}
 */
function pad(value) {
  return String(value).padStart(2, "0");
}

/**
 * Whole seconds as `m:ss`, or `h:mm:ss` from one hour; below zero reads 0:00.
 * @param {number} seconds
 * @returns {string}
 */
export function formatClock(seconds) {
  const whole = Math.max(Math.floor(seconds), 0);
  const hours = Math.floor(whole / SECONDS_PER_HOUR);
  const minutes = Math.floor((whole % SECONDS_PER_HOUR) / SECONDS_PER_MINUTE);
  const rest = pad(whole % SECONDS_PER_MINUTE);
  return hours > 0 ? `${hours}:${pad(minutes)}:${rest}` : `${minutes}:${rest}`;
}

/**
 * What the timer shows at `positionSeconds`: its whole second (the
 * page writes the timer only when that changes), its accessible text
 * (`elapsed / total`), the elapsed and total it draws either side of the bar
 * (total "" when unknown), and the bar's share played, null when the
 * duration is unknown (then neither the bar nor the total is drawn).
 * @param {number} positionSeconds
 * @param {number | undefined} durationSeconds
 * @returns {{second: number, text: string, elapsed: string, total: string,
 *   progress: number | null}}
 */
export function timeHeader(positionSeconds, durationSeconds) {
  const second = Math.floor(positionSeconds);
  const elapsed = formatClock(positionSeconds);
  if (!durationSeconds || durationSeconds <= 0) {
    return { second, text: elapsed, elapsed, total: "", progress: null };
  }
  const total = formatClock(durationSeconds);
  return {
    second,
    text: `${elapsed} / ${total}`,
    elapsed,
    total,
    progress: untimedFraction(positionSeconds, durationSeconds),
  };
}
