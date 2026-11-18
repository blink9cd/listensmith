// The timed lyrics list: each line as a list item, its words in spans, and
// the marks drawn in place of what has no words: the intro mark before the
// first sung line, the gap mark for a wordless line after it, and the end
// mark after the last line. The lyrics pane (lyrics_pane.js) moves it.
import { endMarkMs } from "./lyrics.js";
import { element } from "./panes.js";

/** @typedef {import("./lyrics.js").Line} Line */

/** The end mark after the last line, the square the Monitor shows too. */
const END_MARK = "■";
/**
 * What a wordless line mid-song draws instead of a blank line: a row of three
 * notes, a pause that lasts a while.
 */
const GAP_MARK = "♪ ♪ ♪";
/**
 * What a wordless line before the first sung line draws: one note, drawn large
 * (live.css) so the intro fills the band above the first line.
 */
const INTRO_MARK = "♪";

/**
 * Whether a line would draw blank: every stamped word, or unstamped its text,
 * blank or not a string.
 * @param {Line} line
 * @returns {boolean}
 */
function isWordless(line) {
  // A record is data from the relay: anything but a list draws the line whole.
  const stamped = Array.isArray(line.words) ? line.words : [];
  const shown = stamped.length > 0 ? stamped.map((w) => w.text) : [line.text];
  return shown.every((text) => typeof text !== "string" || text.trim() === "");
}

/**
 * One list item, its words in their own spans when stamped. A wordless line
 * draws a mark in its own place, so it keeps the line's timing and becomes
 * current like any line: the intro mark when `intro` (it comes before the
 * first sung line), else the gap mark.
 * @param {Document} doc
 * @param {Line} line
 * @param {boolean} intro
 * @returns {{item: HTMLElement, words: HTMLElement[]}}
 */
function lineItem(doc, line, intro) {
  if (isWordless(line)) {
    const mark = intro
      ? element(doc, "li", "line intro-mark", INTRO_MARK)
      : element(doc, "li", "line gap-mark", GAP_MARK);
    mark.setAttribute("aria-hidden", "true");
    return { item: mark, words: [] };
  }
  const stamped = Array.isArray(line.words) ? line.words : [];
  if (stamped.length === 0) {
    return { item: element(doc, "li", "line", line.text), words: [] };
  }
  const item = element(doc, "li", "line");
  const words = stamped.map((word) => element(doc, "span", "word", word.text));
  words.forEach((span, index) => {
    item.append(...(index > 0 ? [" ", span] : [span]));
  });
  return { item, words };
}

/**
 * `lines` as shown, with the intro the Monitor draws too: every line before
 * the first sung one folds into one wordless line at 0:00, which is also
 * added when the first sung line starts late. A song sung from 0:00, or with
 * no sung line, is left as it is.
 * @param {Line[]} lines
 * @returns {Line[]}
 */
export function withIntro(lines) {
  const firstSung = lines.findIndex((line) => !isWordless(line));
  if (firstSung < 0 || (firstSung === 0 && lines[0].ms <= 0)) {
    return lines;
  }
  return [{ ms: 0, text: "" }, ...lines.slice(firstSung)];
}

/**
 * The timed list: every line as shown (`withIntro`), then the end mark, a
 * square, timed from the lines as given so the intro never moves it. Lines
 * that are not a list draw the end mark alone.
 * @param {Document} doc
 * @param {Line[] | undefined} given
 */
export function timedList(doc, given) {
  const lines = Array.isArray(given) ? given : [];
  const shown = withIntro(lines);
  const body = element(doc, "ol", "lyrics-timed");
  // The wordless line before the first sung one is the intro; none sung, none is.
  const firstSung = shown.findIndex((line) => !isWordless(line));
  const built = shown.map((line, index) =>
    lineItem(doc, line, index < firstSung),
  );
  const mark = element(doc, "li", "end-mark", END_MARK);
  mark.setAttribute("aria-hidden", "true");
  body.append(...built.map((entry) => entry.item), mark);
  return {
    body,
    stamps: [...shown, { ms: endMarkMs(lines), text: END_MARK }],
    items: [...built.map((entry) => entry.item), mark],
    words: [...built.map((entry) => entry.words), []],
  };
}
