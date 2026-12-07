// The timer: elapsed on the left, a hairline bar filling over the song, and
// the total on the right. The Cover view draws it under the art, as wide as
// the art, and a Lyrics tile with no Cover beside it draws it in its footer.
// Written only when the whole second changes; the bar's one-second linear
// transition (views.css) turns that into a glide.
import { timeHeader } from "./clock.js";
import { element } from "./panes.js";

/**
 * One timer and the whole second it last wrote.
 * @typedef {object} Timer
 * @property {HTMLElement} block  role timer, labeled `elapsed / total`
 * @property {HTMLElement} elapsed
 * @property {HTMLElement | null} total  null when the duration is unknown
 * @property {HTMLElement | null} timeFill  null when the duration is unknown
 * @property {number} second
 */

/**
 * A part of the timer drawn for the eye: the block's label is what is read,
 * so assistive tech reads the time once, not the parts again.
 * @param {Document} doc
 * @param {string} tag
 * @param {string} className
 * @returns {HTMLElement}
 */
function drawnPart(doc, tag, className) {
  const part = element(doc, tag, className);
  part.setAttribute("aria-hidden", "true");
  return part;
}

/**
 * The timer's DOM: the elapsed time, then, when the duration is known, the
 * bar and the total.
 * @param {Document} doc
 * @param {boolean} durationKnown
 * @returns {Timer}
 */
export function createTimer(doc, durationKnown) {
  const block = element(doc, "div", "time-header");
  block.setAttribute("role", "timer");
  const elapsed = drawnPart(doc, "span", "time-elapsed");
  block.append(elapsed);
  /** @type {HTMLElement | null} */
  let timeFill = null;
  /** @type {HTMLElement | null} */
  let total = null;
  if (durationKnown) {
    const bar = drawnPart(doc, "div", "time-bar");
    timeFill = element(doc, "div", "time-fill");
    bar.append(timeFill);
    total = drawnPart(doc, "span", "time-total");
    block.append(bar, total);
  }
  return { block, elapsed, total, timeFill, second: Number.NaN };
}

/**
 * Write the timer when its whole second has changed.
 * @param {Timer} timer
 * @param {number} seconds
 * @param {number | undefined} duration
 */
export function updateTimer(timer, seconds, duration) {
  // The whole second first, so a frame within it formats nothing.
  if (Math.floor(seconds) === timer.second) {
    return;
  }
  const shown = timeHeader(seconds, duration);
  timer.second = shown.second;
  timer.block.setAttribute("aria-label", shown.text);
  timer.elapsed.textContent = shown.elapsed;
  // The total holds for a whole track, so it is written only when it
  // differs: rewriting the same text would still replace its text node.
  if (timer.total && timer.total.textContent !== shown.total) {
    timer.total.textContent = shown.total;
  }
  if (timer.timeFill) {
    timer.timeFill.style.setProperty("--progress", String(shown.progress));
  }
}
