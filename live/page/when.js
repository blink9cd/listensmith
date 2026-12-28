// When something happened, worded on this device's clock and calendar: what
// Track facts and Status share.

export const MS_PER_SECOND = 1000;

const HOURS_ON_FACE = 12;

/** Before AM or PM, so a narrow tile's line never splits a time. */
const NO_BREAK_SPACE = "\u00a0";

/** The months as a date names them, fixed rather than the locale's. */
export const MONTHS = Object.freeze([
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
]);

/**
 * Whether two dates fall on the same day on this device's calendar.
 * @param {Date} a
 * @param {Date} b
 * @returns {boolean}
 */
export function sameDay(a, b) {
  return a.toDateString() === b.toDateString();
}

/**
 * `date`'s time on a 12-hour clock: `9:05 AM`.
 * @param {Date} date
 * @returns {string}
 */
function clockTime(date) {
  const hours = date.getHours();
  const face = hours % HOURS_ON_FACE || HOURS_ON_FACE;
  const minutes = String(date.getMinutes()).padStart(2, "0");
  const half = hours < HOURS_ON_FACE ? "AM" : "PM";
  return `${face}:${minutes}${NO_BREAK_SPACE}${half}`;
}

/**
 * A moment worded to follow "as of" or "from" in a sentence: `9:05 AM`
 * today, `yesterday at 9:05 AM`, else `Feb 27 at 9:05 AM`. One ahead of
 * `nowMs`, from clocks that differ, is its time alone, never a day that
 * reads as long ago.
 * @param {number} seconds  the moment, epoch seconds
 * @param {number} nowMs  the device's clock, epoch milliseconds
 * @returns {string}
 */
export function whenText(seconds, nowMs) {
  const then = new Date(seconds * MS_PER_SECOND);
  const now = new Date(nowMs);
  const time = clockTime(then);
  if (then >= now || sameDay(then, now)) {
    return time;
  }
  const dayBefore = new Date(now);
  dayBefore.setDate(now.getDate() - 1);
  if (sameDay(then, dayBefore)) {
    return `yesterday at ${time}`;
  }
  return `${MONTHS[then.getMonth()]} ${then.getDate()} at ${time}`;
}
