// The lyrics header: one line at the top of the Lyrics tile, in the accent
// color, naming the lyrics' kind (word-synced, line-synced, or untimed) and
// where the song is in them. It follows the song, never a hand scroll, and
// counts only the lines with words: a blank line draws a mark
// (timed_list.js), not a line. Pure: the pane writes the text only when it
// changes, so it moves once per line, or once a second in a countdown.
import { formatClock } from "./clock.js";
import { currentLine } from "./lyrics.js";
import { isWordless, shownStamps } from "./timed_list.js";

/** @typedef {import("./lyrics.js").Line} Line */
/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */

/** The least wait the header counts down; a nearer line is not counted down. */
export const COUNTDOWN_MIN_MS = 10000;

const MS_PER_SECOND = 1000;
const WORD_SYNCED = "Word-synced lyrics";
const LINE_SYNCED = "Line-synced lyrics";
const UNTIMED = "Untimed lyrics";

/**
 * `count` lines, as words: `1 line`, else `<count> lines`.
 * @param {number} count
 * @returns {string}
 */
function lineCount(count) {
  return count === 1 ? "1 line" : `${count} lines`;
}

/**
 * A wait as the countdown shows it, rounded up to the whole second, so it
 * never reads less than is left.
 * @param {number} waitMs
 * @returns {string}
 */
function countdown(waitMs) {
  return formatClock(Math.ceil(waitMs / MS_PER_SECOND));
}

/**
 * The header's detail for timed lyrics at `ms`: on a sung line, its place
 * among the sung lines; on a mark (the intro, a gap, the outro), a countdown
 * to the next sung line when it is at least COUNTDOWN_MIN_MS away. Nearer,
 * a gap keeps the last sung line and the intro gives the count, as does the
 * outro, which has no next line.
 * @param {Line[] | undefined} lines
 * @param {number} ms
 * @returns {string}
 */
function timedDetail(lines, ms) {
  const stamps = shownStamps(lines);
  const sung = stamps.map((line) => !isWordless(line));
  const total = sung.filter(Boolean).length;
  const current = currentLine(stamps, ms).line;
  // The sung lines up to the current stamp: its place when it is sung itself.
  const sungSoFar = sung.slice(0, current + 1).filter(Boolean).length;
  if (current >= 0 && sung[current]) {
    return `line ${sungSoFar} of ${total}`;
  }
  const next = sung.indexOf(true, current + 1);
  if (next < 0) {
    return lineCount(total);
  }
  const waitMs = stamps[next].ms - ms;
  if (waitMs >= COUNTDOWN_MIN_MS) {
    const lead = sungSoFar === 0 ? "starts in" : "next line in";
    return `${lead} ${countdown(waitMs)}`;
  }
  return sungSoFar === 0 ? lineCount(total) : `line ${sungSoFar} of ${total}`;
}

/**
 * The count of untimed text's lines that hold anything but spaces.
 * @param {unknown} text
 * @returns {number}
 */
function untimedLineCount(text) {
  if (typeof text !== "string") {
    return 0;
  }
  return text.split("\n").filter((line) => line.trim() !== "").length;
}

/**
 * Whether `lines` carries at least one non-blank word-timed entry.
 * @param {Line[] | undefined} lines
 * @returns {boolean}
 */
function hasWordTiming(lines) {
  return (
    Array.isArray(lines) &&
    lines.some(
      (line) =>
        Array.isArray(line.words) &&
        line.words.some(
          (w) => typeof w?.text === "string" && w.text.trim() !== "",
        ),
    )
  );
}

/**
 * The lyrics header's text for `lyrics` at `ms`, empty for no lyrics.
 * @param {LyricsDoc} lyrics
 * @param {number} ms
 * @returns {string}
 */
export function lyricsHeader(lyrics, ms) {
  if (lyrics.kind === "timed") {
    const label = hasWordTiming(lyrics.lines) ? WORD_SYNCED : LINE_SYNCED;
    return `${label} · ${timedDetail(lyrics.lines, ms)}`;
  }
  if (lyrics.kind === "untimed") {
    return `${UNTIMED} · ${lineCount(untimedLineCount(lyrics.text))}`;
  }
  return "";
}
