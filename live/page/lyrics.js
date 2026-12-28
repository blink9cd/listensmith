// The lyrics JSON /lyrics/<key> answers with, the current line and word of
// timed lyrics for a position, and when the outro gap mark after the last
// sung line becomes current. The end of the track is never derived here: it
// is the view's `ended`, which the relay decides from the player.

/** The outro gap's lead when a song has too few lines to measure a gap. */
export const OUTRO_GAP_FALLBACK_MS = 4000;

/**
 * Maximum inferred duration for a word without an explicit `end` (enhanced
 * LRC), so a trailing word before a long instrumental gap does not crawl.
 */
export const WORD_FALLBACK_DURATION_MS = 4000;

/**
 * How early a sung line becomes current before its stamp, so the eye is
 * already on the next line when the singing begins. Clamped to half the gap
 * from the previous stamp so rapid lines never overlap, and never applied to
 * wordless marks (intro/gap/outro) or to word-level stamps.
 */
export const LINE_LEAD_MS = 500;

/**
 * @typedef {object} Word
 * @property {number} ms  the word's start
 * @property {string} text
 * @property {number} [end]  the word's end, when TTML provides it
 * @property {boolean} [space]  false when joined to the next word with no space
 */

/**
 * Backing-vocal sub-line attached to a main line (`ttm:role="x-bg"`).
 * @typedef {object} BackgroundLine
 * @property {number} ms
 * @property {string} text
 * @property {Word[]} [words]
 * @property {number} [end]
 */

/**
 * One timed line. No words, or an empty list, means the line highlights whole.
 * @typedef {object} Line
 * @property {number} ms
 * @property {string} text
 * @property {Word[]} [words]
 * @property {number} [end]
 * @property {"right"} [side]
 * @property {BackgroundLine} [bg]
 */

/**
 * @typedef {{kind: "timed", lines: Line[]}
 *   | {kind: "untimed", text: string}
 *   | {kind: "none"}} LyricsDoc
 */

/**
 * Valid word entries from `words`, dropping non-array inputs and nullish or
 * non-object elements so DOM spans and word indices stay 1:1.
 * @param {Word[] | undefined} words
 * @returns {Word[]}
 */
export function validWords(words) {
  return Array.isArray(words)
    ? words.filter((w) => Boolean(w) && typeof w === "object")
    : [];
}

/**
 * The index of the last stamped item starting at or before `ms`, else -1.
 * The relay sends the stamps in order, so the scan stops at the first later one.
 * @param {{ms: number}[]} items
 * @param {number} ms
 * @returns {number}
 */
export function lastStarted(items, ms) {
  let found = -1;
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (!item) {
      continue;
    }
    if (item.ms > ms) {
      break;
    }
    found = i;
  }
  return found;
}

/**
 * Whether a line would draw blank: every stamped word, or unstamped its text,
 * blank or not a string.
 * @param {Line | BackgroundLine} line
 * @returns {boolean}
 */
export function isWordless(line) {
  // A record is data from the relay: anything but a list draws the line whole.
  const stamped = validWords(line.words);
  const shown = stamped.length > 0 ? stamped.map((w) => w.text) : [line.text];
  return shown.every((text) => typeof text !== "string" || text.trim() === "");
}

/**
 * When `lines[index]` becomes current, applying `leadMs` to sung lines while
 * leaving wordless marks on their own stamps and clamping tight gaps to half
 * the distance from the previous stamp.
 * @param {Line[]} lines
 * @param {number} index
 * @param {number} [leadMs]
 * @returns {number}
 */
export function lineStartMs(lines, index, leadMs = LINE_LEAD_MS) {
  const line = lines[index];
  if (isWordless(line)) {
    return line.ms;
  }
  const maxLead =
    index === 0
      ? Math.max(0, line.ms)
      : Math.max(0, line.ms - lines[index - 1].ms) / 2;
  return line.ms - Math.min(leadMs, maxLead);
}

/**
 * The current line and word at `ms`. Lines activate up to `leadMs` early via
 * `lineStartMs`, while words keep their true stamps.
 * @param {Line[]} lines
 * @param {number} ms
 * @param {number} [leadMs]
 * @returns {{line: number, word: number}}  line -1 before the first line;
 *   word -1 when the line is unstamped or its first word has not started
 */
export function currentLine(lines, ms, leadMs = LINE_LEAD_MS) {
  let line = -1;
  for (
    let i = 0;
    i < lines.length && lineStartMs(lines, i, leadMs) <= ms;
    i += 1
  ) {
    line = i;
  }
  if (line < 0) {
    return { line, word: -1 };
  }
  return { line, word: lastStarted(validWords(lines[line].words), ms) };
}

/**
 * Fill fraction (0 to 1) of `words[index]` at `ms`, using explicit `end` when
 * present, else the next word's start, else `lineEndMs` capped at
 * `WORD_FALLBACK_DURATION_MS`.
 * @param {Word[]} words
 * @param {number} index
 * @param {number} ms
 * @param {number | undefined} lineEndMs
 * @returns {number}
 */
export function wordFill(words, index, ms, lineEndMs) {
  const word = words[index];
  if (!word || ms <= word.ms) {
    return 0;
  }
  const nextWord = words[index + 1];
  let end;
  if (typeof word.end === "number") {
    end = word.end;
  } else if (nextWord) {
    end = nextWord.ms;
  } else {
    const cap = word.ms + WORD_FALLBACK_DURATION_MS;
    end =
      typeof lineEndMs === "number" && lineEndMs > word.ms
        ? Math.min(lineEndMs, cap)
        : cap;
  }
  if (end <= word.ms || ms >= end) {
    return 1;
  }
  return (ms - word.ms) / (end - word.ms);
}

/**
 * Whether backing vocal `bg` is active at `ms`.
 * @param {BackgroundLine | undefined} bg
 * @param {number} ms
 * @param {number | undefined} lineEndMs
 * @returns {boolean}
 */
export function bgActive(bg, ms, lineEndMs) {
  if (!bg || ms < bg.ms) {
    return false;
  }
  const end = typeof bg.end === "number" ? bg.end : lineEndMs;
  return typeof end !== "number" || ms <= end;
}

/**
 * Fraction (0 to 1) elapsed across an instrumental gap from `startMs` to `nextMs`.
 * @param {number} startMs
 * @param {number | undefined} nextMs
 * @param {number} ms
 * @returns {number}
 */
export function gapProgress(startMs, nextMs, ms) {
  if (typeof nextMs !== "number" || nextMs <= startMs || ms <= startMs) {
    return 0;
  }
  if (ms >= nextMs) {
    return 1;
  }
  return (ms - startMs) / (nextMs - startMs);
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
 * When the outro gap mark after the last line starts, roughly when the last
 * line has been sung: its start plus the median gap between consecutive line
 * starts in the song, or plus OUTRO_GAP_FALLBACK_MS when there are fewer than
 * two lines (0 when none). A median of 0 or less (duplicate or out-of-order
 * stamps) also takes the fallback, so the last line is current before the
 * gap mark rather than never.
 * @param {Line[]} lines
 * @returns {number} milliseconds
 */
export function outroGapMs(lines) {
  const last = lines.at(-1)?.ms ?? 0;
  if (lines.length < 2) {
    return last + OUTRO_GAP_FALLBACK_MS;
  }
  const gaps = lines.slice(1).map((line, index) => line.ms - lines[index].ms);
  const gap = median(gaps);
  return last + (gap > 0 ? gap : OUTRO_GAP_FALLBACK_MS);
}
