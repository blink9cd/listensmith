// The timed lyrics list: each line as a list item, its words in spans, and
// the marks drawn in place of what has no words: the intro mark before the
// first sung line, the gap mark for a wordless line after it and for the
// outro once the last line is sung, and the end mark, a drawn final barline,
// closing the list. The lyrics pane (lyrics_pane.js) moves it, and lights the
// end mark only when the view says the track ended.
import {
  bgActive,
  gapProgress,
  isWordless,
  lastStarted,
  outroGapMs,
  validWords,
  wordFill,
} from "./lyrics.js";
import { barline, element } from "./panes.js";

export { isWordless };

/** @typedef {import("./lyrics.js").BackgroundLine} BackgroundLine */
/** @typedef {import("./lyrics.js").Line} Line */
/** @typedef {import("./lyrics.js").Word} Word */

/**
 * What a wordless line mid-song draws instead of a blank line: a row of three
 * notes, a pause that lasts a while. Untimed text draws it under itself too,
 * until the track ends (lyrics_pane.js).
 */
export const GAP_MARK = "♪ ♪ ♪";
/**
 * What a wordless line before the first sung line draws: one note, drawn large
 * (views.css) so the intro fills the band above the first line.
 */
const INTRO_MARK = "♪";

/**
 * Append word spans for `stamped` into `container`, inserting spaces unless
 * the preceding word explicitly sets `space: false`.
 * @param {Document} doc
 * @param {HTMLElement} container
 * @param {Word[]} stamped
 * @returns {HTMLElement[]}
 */
function appendWords(doc, container, stamped) {
  const valid = validWords(stamped);
  const words = valid.map((word) => element(doc, "span", "word", word.text));
  words.forEach((span, index) => {
    const spaced = index > 0 && valid[index - 1].space !== false;
    container.append(...(spaced ? [" ", span] : [span]));
  });
  return words;
}

/**
 * Build the optional backing-vocal sub-row for `bg`, or null when absent/blank.
 * @param {Document} doc
 * @param {BackgroundLine | undefined} bg
 * @returns {{bgItem: HTMLElement | null, bgWords: HTMLElement[]}}
 */
function buildBg(doc, bg) {
  if (!bg || isWordless(bg)) {
    return { bgItem: null, bgWords: [] };
  }
  const stamped = validWords(bg.words);
  if (stamped.length === 0) {
    return { bgItem: element(doc, "div", "line-bg", bg.text), bgWords: [] };
  }
  const bgItem = element(doc, "div", "line-bg");
  return { bgItem, bgWords: appendWords(doc, bgItem, stamped) };
}

/**
 * One list item, its words in their own spans when stamped. A wordless line
 * draws a mark in its own place, so it keeps the line's timing and becomes
 * current like any line: the intro mark when `intro` (it comes before the
 * first sung line), else the gap mark.
 * @param {Document} doc
 * @param {Line} line
 * @param {boolean} intro
 * @returns {{item: HTMLElement, words: HTMLElement[], bgItem: HTMLElement | null, bgWords: HTMLElement[]}}
 */
function lineItem(doc, line, intro) {
  if (isWordless(line)) {
    const mark = intro
      ? element(doc, "li", "line intro-mark", INTRO_MARK)
      : element(doc, "li", "line gap-mark");
    if (!intro) {
      const notes = GAP_MARK.split(" ").map((ch) =>
        element(doc, "span", "gap-note", ch),
      );
      notes.forEach((span, idx) => {
        mark.append(...(idx > 0 ? [" ", span] : [span]));
      });
    }
    mark.setAttribute("aria-hidden", "true");
    return { item: mark, words: [], bgItem: null, bgWords: [] };
  }
  const className = line.side === "right" ? "line is-duet-right" : "line";
  const stamped = validWords(line.words);
  const item =
    stamped.length === 0
      ? element(doc, "li", className, line.text)
      : element(doc, "li", className);
  item.dataset.seekMs = String(line.ms);
  const words = stamped.length > 0 ? appendWords(doc, item, stamped) : [];
  const { bgItem, bgWords } = buildBg(doc, line.bg);
  if (bgItem) {
    item.append(bgItem);
  }
  return { item, words, bgItem, bgWords };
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
 * The wordless line that draws the outro gap mark once the last shown line
 * has been sung, timed from the lines as given so the intro never moves it;
 * at 0:00 when there are no lines at all. None when the last shown line is
 * already wordless: its own gap mark covers the outro.
 * @param {Line[]} lines  as given
 * @param {Line[]} shown  as shown (`withIntro`)
 * @returns {Line | null}
 */
function outroLine(lines, shown) {
  const last = shown.at(-1);
  if (last && isWordless(last)) {
    return null;
  }
  return { ms: last ? outroGapMs(lines) : 0, text: "" };
}

/**
 * The lines the timed list draws, in order: every line as shown
 * (`withIntro`), then the outro gap mark (`outroLine`). The end mark has no
 * stamp: no position makes it current, only the view's `ended`. Lines that
 * are not a list give the outro gap mark alone. The lyrics header
 * (lyrics_header.js) reads these too, so it follows the line the pane lights.
 * @param {Line[] | undefined} given
 * @returns {Line[]}
 */
export function shownStamps(given) {
  const lines = Array.isArray(given) ? given : [];
  const shown = withIntro(lines);
  const outro = outroLine(lines, shown);
  return outro ? [...shown, outro] : shown;
}

/**
 * The timed list: the drawn lines (`shownStamps`), then the end mark.
 * @param {Document} doc
 * @param {Line[] | undefined} given
 */
export function timedList(doc, given) {
  const stamps = shownStamps(given);
  const body = element(doc, "ol", "lyrics-timed");
  // The wordless line before the first sung one is the intro; none sung, none is.
  // The outro line comes after every sung one, so it never moves this index.
  const firstSung = stamps.findIndex((line) => !isWordless(line));
  const built = stamps.map((line, index) =>
    lineItem(doc, line, index < firstSung),
  );
  const mark = element(doc, "li", "end-mark");
  mark.setAttribute("aria-hidden", "true");
  mark.append(barline(doc));
  body.append(...built.map((entry) => entry.item), mark);
  return {
    body,
    stamps,
    items: [...built.map((entry) => entry.item), mark],
    words: [...built.map((entry) => entry.words), []],
    bgItems: [...built.map((entry) => entry.bgItem), null],
    bgWords: [...built.map((entry) => entry.bgWords), []],
  };
}

/**
 * Set `--word-fill` on `spans` for `words` at `ms`, skipping unchanged writes.
 * @param {HTMLElement[]} spans
 * @param {Word[]} words
 * @param {number} ms
 * @param {number | undefined} lineEndMs
 */
function setWordFills(spans, words, ms, lineEndMs) {
  for (let i = 0; i < spans.length; i += 1) {
    const pct = `${Math.round(wordFill(words, i, ms, lineEndMs) * 100)}%`;
    if (spans[i].style.getPropertyValue("--word-fill") !== pct) {
      spans[i].style.setProperty("--word-fill", pct);
    }
  }
}

/**
 * Remove any `--word-fill` property from `spans`, skipping spans without one.
 * @param {HTMLElement[]} spans
 */
function clearWordFills(spans) {
  for (const span of spans) {
    if (span.style.getPropertyValue("--word-fill") !== "") {
      span.style.removeProperty("--word-fill");
    }
  }
}

/**
 * Mark word spans by position relative to `activeWord`: `.is-sung-word`
 * before it, `.is-current-word` at it, neither after it (or when negative).
 * @param {HTMLElement[]} spans
 * @param {number} activeWord
 */
export function markWordStates(spans, activeWord) {
  for (let i = 0; i < spans.length; i += 1) {
    spans[i].classList.toggle("is-sung-word", i < activeWord);
    spans[i].classList.toggle("is-current-word", i === activeWord);
  }
}

/**
 * @typedef {object} TimedProgressTarget
 * @property {Line[]} stamps
 * @property {HTMLElement[]} items
 * @property {HTMLElement[][]} words
 * @property {(HTMLElement | null)[]} bgItems
 * @property {HTMLElement[][]} bgWords
 */

const GAP_THRESHOLDS = [1 / 3, 2 / 3, 0.95];

/**
 * Tag non-current lines with `data-depth` ("1".."3") by distance from `current`.
 * Called only when the active line changes, never per frame.
 * @param {HTMLElement[]} items
 * @param {number} current
 */
export function applyDepthCues(items, current) {
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (current < 0 || i === current || item.classList.contains("end-mark")) {
      item.removeAttribute("data-depth");
    } else {
      const dist = Math.min(3, Math.abs(i - current));
      item.setAttribute("data-depth", String(dist));
    }
  }
}

/**
 * Clear per-word fill properties, gap-note lights, and backing-vocal state when leaving a line.
 * @param {TimedProgressTarget} state
 * @param {number} index
 */
export function clearLineProgress(state, index) {
  for (const span of state.words[index] ?? []) {
    span.style.removeProperty("--word-fill");
    span.classList.remove("is-sung-word", "is-current-word");
  }
  const item = state.items[index];
  if (item?.classList.contains("gap-mark")) {
    for (const note of item.querySelectorAll(".gap-note")) {
      note.classList.remove("is-lit");
    }
  }
  state.bgItems[index]?.classList.remove("is-active");
  for (const span of state.bgWords[index] ?? []) {
    span.style.removeProperty("--word-fill");
    span.classList.remove("is-sung-word", "is-current-word");
  }
}

/**
 * Update per-frame word fill sweep, gap-note fill, and backing-vocal activation for `index`.
 * @param {TimedProgressTarget} state
 * @param {number} index
 * @param {number} ms
 * @param {boolean} [karaokeFill]
 */
export function updateLineProgress(state, index, ms, karaokeFill = false) {
  const line = state.stamps[index];
  const nextLineMs = state.stamps[index + 1]?.ms;
  const item = state.items[index];
  if (item?.classList.contains("gap-mark")) {
    const pct = gapProgress(line.ms, nextLineMs, ms);
    const notes = item.querySelectorAll(".gap-note");
    notes.forEach((note, i) => {
      note.classList.toggle("is-lit", pct >= GAP_THRESHOLDS[i]);
    });
    return;
  }
  const spans = state.words[index];
  const bgItem = state.bgItems[index];
  const bgSpans = state.bgWords[index];
  const lineEnd = typeof line.end === "number" ? line.end : nextLineMs;
  const lineWords = validWords(line.words);
  if (spans.length > 0 && lineWords.length > 0) {
    if (karaokeFill) {
      setWordFills(spans, lineWords, ms, lineEnd);
    } else {
      clearWordFills(spans);
    }
  }
  if (!bgItem || !line.bg) {
    return;
  }
  const active = bgActive(line.bg, ms, lineEnd);
  bgItem.classList.toggle("is-active", active);
  const bgWords = validWords(line.bg.words);
  if (bgSpans.length > 0 && bgWords.length > 0) {
    markWordStates(bgSpans, active ? lastStarted(bgWords, ms) : -1);
    if (karaokeFill) {
      const bgEnd = typeof line.bg.end === "number" ? line.bg.end : lineEnd;
      setWordFills(bgSpans, bgWords, ms, bgEnd);
    } else {
      clearWordFills(bgSpans);
    }
  }
}
