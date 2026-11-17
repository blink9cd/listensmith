// The lyrics JSON /lyrics/<key> answers with, the current line and word of
// timed lyrics for a position, and when the end mark after the last line
// becomes current.

/** The end mark's lead when a song has too few lines to measure a gap. */
export const END_MARK_FALLBACK_MS = 4000;

/**
 * @typedef {object} Word
 * @property {number} ms  the word's start
 * @property {string} text
 */

/**
 * One timed line. No words, or an empty list, means the line highlights whole.
 * @typedef {object} Line
 * @property {number} ms
 * @property {string} text
 * @property {Word[]} [words]
 */

/**
 * @typedef {{kind: "timed", lines: Line[]}
 *   | {kind: "untimed", text: string}
 *   | {kind: "none"}} LyricsDoc
 */

/**
 * The index of the last stamped item starting at or before `ms`, else -1.
 * The relay sends the stamps in order, so the scan stops at the first later one.
 * @param {{ms: number}[]} items
 * @param {number} ms
 * @returns {number}
 */
function lastStarted(items, ms) {
  let found = -1;
  for (let i = 0; i < items.length && items[i].ms <= ms; i += 1) {
    found = i;
  }
  return found;
}

/**
 * The current line and word at `ms`.
 * @param {Line[]} lines
 * @param {number} ms
 * @returns {{line: number, word: number}}  line -1 before the first line;
 *   word -1 when the line is unstamped or its first word has not started
 */
export function currentLine(lines, ms) {
  const line = lastStarted(lines, ms);
  if (line < 0) {
    return { line, word: -1 };
  }
  return { line, word: lastStarted(lines[line].words ?? [], ms) };
}

/**
 * The median of `values`, which must not be empty; the mean of the middle two
 * when their count is even.
 * @param {number[]} values
 * @returns {number}
 */
function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) {
    return sorted[middle];
  }
  return (sorted[middle - 1] + sorted[middle]) / 2;
}

/**
 * When the end mark after the last line starts: the last line's start plus
 * the median gap between consecutive line starts in the song, or plus
 * END_MARK_FALLBACK_MS when there are fewer than two lines (0 when none).
 * @param {Line[]} lines
 * @returns {number} milliseconds
 */
export function endMarkMs(lines) {
  const last = lines.at(-1)?.ms ?? 0;
  if (lines.length < 2) {
    return last + END_MARK_FALLBACK_MS;
  }
  const gaps = lines.slice(1).map((line, index) => line.ms - lines[index].ms);
  return last + median(gaps);
}
