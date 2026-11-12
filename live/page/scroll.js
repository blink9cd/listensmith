// How far untimed lyrics have scrolled: the share of the song played, which
// the page applies to the text's height.

/**
 * The scroll fraction, 0 at the start, 1 at or past the end, 0 when the
 * duration is unknown (the text then stays at its top).
 * @param {number} positionSeconds
 * @param {number | undefined} durationSeconds
 * @returns {number} 0 to 1
 */
export function untimedFraction(positionSeconds, durationSeconds) {
  if (!durationSeconds || durationSeconds <= 0) {
    return 0;
  }
  return Math.min(Math.max(positionSeconds / durationSeconds, 0), 1);
}
