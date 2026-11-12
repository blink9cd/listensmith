// The lyrics JSON /lyrics/<key> answers with, and the current line and word
// of timed lyrics for a position.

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
