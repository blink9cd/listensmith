// The lyrics pane: built once per track and kind, then updated every frame
// for as little as possible. A frame writes the time header only when the
// whole second changes, moves the line and word marks only when their index
// changes, measures the layout only when the line changes or the pane was
// resized, and writes the shift only when it moves by a whole pixel. Drag
// and wheel input add a manual offset (manual_scroll.js) that snaps back,
// on one timer per pane that each input replaces.
import { timeHeader } from "./clock.js";
import { currentLine, endMarkMs } from "./lyrics.js";
import {
  NOT_MANUAL,
  dragTo,
  pressAt,
  release,
  settle,
  shiftBounds,
  shiftFor,
  snapBackIn,
  wheel,
  wheelPixels,
} from "./manual_scroll.js";
import { element } from "./panes.js";
import { untimedFraction } from "./scroll.js";

/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./lyrics.js").Line} Line */
/** @typedef {import("./manual_scroll.js").Manual} Manual */

/** Where the current line's center sits: this share of the pane's height. */
export const LYRIC_ANCHOR = 1 / 3;

const MS_PER_SECOND = 1000;
const END_MARK = "♪";

/**
 * The page's clock and timers, passed in so that tests can drive them.
 * @typedef {object} PageHost
 * @property {() => number} now  a monotonic clock in milliseconds
 * @property {(ms: number, run: () => void) => () => void} after  run once,
 *   later; the function it returns cancels the run
 * @property {() => void} redraw  draw the page again now (after a resize)
 */

/**
 * One lyrics pane and what its last frame wrote.
 * @typedef {object} LyricsPane
 * @property {HTMLElement} pane
 * @property {HTMLElement | null} body  the moving list or text; null until fetched
 * @property {"timed" | "untimed" | null} kind
 * @property {Line[]} stamps  the lines, then the end mark
 * @property {HTMLElement[]} items  the list's items, the end mark last
 * @property {HTMLElement[][]} words  each item's word spans
 * @property {HTMLElement} timeText
 * @property {HTMLElement | null} timeFill  null when the duration is unknown
 * @property {number} second  the whole second the header shows
 * @property {number} line  the marked item, -1 for none
 * @property {number} word  the marked word, -1 for none
 * @property {boolean} dirty  the layout must be measured again
 * @property {number} paneHeight  the pane's height when last measured
 * @property {number} anchorY
 * @property {number} contentHeight
 * @property {number} autoShift  the shift the song's position asks for
 * @property {number | null} written  the shift last written, whole pixels
 * @property {Manual} manual
 * @property {() => void} dispose  stop watching the pane's size and cancel
 *   its snap-back timer
 */

/**
 * The header above the anchor: the time, and a bar when the duration is known.
 * @param {Document} doc
 * @param {boolean} durationKnown
 */
function header(doc, durationKnown) {
  const block = element(doc, "div", "time-header");
  const timeText = element(doc, "p", "time-text");
  block.append(timeText);
  /** @type {HTMLElement | null} */
  let timeFill = null;
  if (durationKnown) {
    const bar = element(doc, "div", "time-bar");
    timeFill = element(doc, "div", "time-fill");
    bar.append(timeFill);
    block.append(bar);
  }
  return { block, timeText, timeFill };
}

/**
 * One list item, its words in their own spans when stamped.
 * @param {Document} doc
 * @param {Line} line
 * @returns {{item: HTMLElement, words: HTMLElement[]}}
 */
function lineItem(doc, line) {
  // A record is data from the relay: anything but a list draws the line whole.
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
 * The timed list: every line, then the end mark, a centered note. Lines
 * that are not a list draw the end mark alone.
 * @param {Document} doc
 * @param {Line[] | undefined} given
 */
function timedList(doc, given) {
  const lines = Array.isArray(given) ? given : [];
  const body = element(doc, "ol", "lyrics-timed");
  const built = lines.map((line) => lineItem(doc, line));
  const mark = element(doc, "li", "end-mark", END_MARK);
  mark.setAttribute("aria-hidden", "true");
  body.append(...built.map((entry) => entry.item), mark);
  return {
    body,
    stamps: [...lines, { ms: endMarkMs(lines), text: END_MARK }],
    items: [...built.map((entry) => entry.item), mark],
    words: [...built.map((entry) => entry.words), []],
  };
}

/**
 * The moving part of the pane for the fetched lyrics, when their kind
 * matches the step; nothing until then.
 * @param {Document} doc
 * @param {"timed" | "untimed"} step
 * @param {LyricsDoc | undefined} lyrics
 */
function lyricsBody(doc, step, lyrics) {
  if (step === "timed" && lyrics?.kind === "timed") {
    return { kind: step, ...timedList(doc, lyrics.lines) };
  }
  const empty = { stamps: [], items: [], words: [] };
  if (step === "untimed" && lyrics?.kind === "untimed") {
    const body = element(doc, "div", "lyrics-untimed", lyrics.text);
    return { kind: step, body, ...empty };
  }
  return { kind: null, body: null, ...empty };
}

/**
 * Build the pane for `step`.
 * @param {Document} doc
 * @param {"timed" | "untimed"} step
 * @param {LyricsDoc | undefined} lyrics
 * @param {boolean} durationKnown
 * @param {PageHost | undefined} host  none: the pane takes no input
 * @returns {LyricsPane}
 */
export function createLyricsPane(doc, step, lyrics, durationKnown, host) {
  const pane = element(doc, "section", "lyrics-pane");
  pane.setAttribute("aria-label", "Lyrics");
  const top = header(doc, durationKnown);
  const built = lyricsBody(doc, step, lyrics);
  pane.append(top.block);
  if (built.body) {
    pane.append(built.body);
  }
  /** @type {LyricsPane} */
  const state = {
    pane,
    ...built,
    timeText: top.timeText,
    timeFill: top.timeFill,
    second: Number.NaN,
    line: -1,
    word: -1,
    dirty: true,
    paneHeight: 0,
    anchorY: 0,
    contentHeight: 0,
    autoShift: 0,
    written: null,
    manual: NOT_MANUAL,
    dispose: watchSize(pane, built.body, () => {
      state.dirty = true;
      host?.redraw();
    }),
  };
  if (host) {
    const unwatch = state.dispose;
    const stopInput = listen(state, host);
    state.dispose = () => {
      unwatch();
      stopInput();
    };
  }
  return state;
}

/**
 * Call `resized` whenever the pane or its text resizes, by a ResizeObserver
 * where the browser has one, else on the window's resize.
 * @param {HTMLElement} pane
 * @param {HTMLElement | null} body
 * @param {() => void} resized
 * @returns {() => void}  stops watching
 */
function watchSize(pane, body, resized) {
  const win = /** @type {Window & typeof globalThis} */ (
    pane.ownerDocument.defaultView
  );
  if (win.ResizeObserver) {
    const observer = new win.ResizeObserver(resized);
    observer.observe(pane);
    if (body) {
      observer.observe(body);
    }
    return () => observer.disconnect();
  }
  win.addEventListener("resize", resized);
  return () => win.removeEventListener("resize", resized);
}

/**
 * Write the shift, the automatic one or the manual one, when it has moved by
 * a whole pixel.
 * @param {LyricsPane} state
 */
function applyShift(state) {
  const shift = Math.round(shiftFor(state.manual, state.autoShift));
  if (state.body && shift !== state.written) {
    state.body.style.setProperty("--lyrics-shift", `${shift}px`);
    state.written = shift;
  }
}

/**
 * Measure the pane's anchor and the moving text's height.
 * @param {LyricsPane} state
 * @param {HTMLElement} body
 */
function measure(state, body) {
  state.paneHeight = state.pane.clientHeight;
  state.anchorY = state.paneHeight * LYRIC_ANCHOR;
  state.contentHeight = body.offsetHeight;
  state.dirty = false;
}

/**
 * The pane's one snap-back timer: `schedule` (re)arms it for whatever the
 * manual state still has to wait, so every input replaces the timer rather
 * than adding one. A timer that fires early by the page's clock (coarsened
 * in some browsers) finds the state still manual and arms for the rest.
 * @param {LyricsPane} state
 * @param {PageHost} host
 */
function snapBackTimer(state, host) {
  let cancel = () => {};
  // Canceling a timer that already ran or was canceled does nothing, so
  // `cancel` may go on naming the last one after it is spent.
  const schedule = () => {
    cancel();
    const wait = snapBackIn(state.manual, host.now());
    if (wait !== null) {
      cancel = host.after(wait, fire);
    }
  };
  const fire = () => {
    state.manual = settle(state.manual, host.now());
    applyShift(state);
    schedule();
  };
  return { schedule, cancel: () => cancel() };
}

/**
 * Wire one pointer's drag to the manual offset: the first primary press
 * owns the gesture, and other pointers are ignored until it ends.
 * @param {LyricsPane} state
 * @param {PageHost} host
 * @param {{schedule: () => void, cancel: () => void}} timer
 * @param {AbortSignal} signal  removes every listener when aborted
 */
function listenPointer(state, host, timer, signal) {
  const { pane } = state;
  /** @type {number | null} */
  let active = null;
  pane.addEventListener(
    "pointerdown",
    (event) => {
      if (state.body && active === null && event.button === 0) {
        active = event.pointerId;
        state.manual = pressAt(state.manual, event.clientY);
        pane.setPointerCapture?.(event.pointerId);
        timer.cancel();
      }
    },
    { signal },
  );
  pane.addEventListener(
    "pointermove",
    (event) => {
      if (event.pointerId === active) {
        const bounds = shiftBounds(state.anchorY, state.contentHeight);
        const { autoShift } = state;
        const now = host.now();
        state.manual = dragTo(
          state.manual,
          autoShift,
          event.clientY,
          bounds,
          now,
        );
        pane.classList.toggle("is-dragging", state.manual.dragging);
        applyShift(state);
      }
    },
    { signal },
  );
  /** @param {PointerEvent} event */
  const lift = (event) => {
    if (event.pointerId === active) {
      active = null;
      state.manual = release(state.manual, host.now());
      pane.classList.remove("is-dragging");
      timer.schedule();
    }
  };
  pane.addEventListener("pointerup", lift, { signal });
  pane.addEventListener("pointercancel", lift, { signal });
  pane.addEventListener("lostpointercapture", lift, { signal });
}

/**
 * Wire the wheel to the manual offset. A trackpad pinch arrives as a wheel
 * with ctrlKey set; it is left to the browser to zoom.
 * @param {LyricsPane} state
 * @param {PageHost} host
 * @param {{schedule: () => void}} timer
 * @param {AbortSignal} signal  removes the listener when aborted
 */
function listenWheel(state, host, timer, signal) {
  /** @param {WheelEvent} event */
  const onWheel = (event) => {
    if (!state.body || event.ctrlKey) {
      return;
    }
    event.preventDefault(); // the lyrics scroll, not the page
    // The height measured with the layout: reading clientHeight here, after
    // the last shift was written, would force a style recalc per event.
    const { deltaY, deltaMode } = event;
    const pixels = wheelPixels(deltaY, deltaMode, state.paneHeight);
    const bounds = shiftBounds(state.anchorY, state.contentHeight);
    const { autoShift } = state;
    state.manual = wheel(state.manual, autoShift, pixels, bounds, host.now());
    applyShift(state);
    timer.schedule();
  };
  // Not passive, so preventDefault can keep the page from scrolling.
  state.pane.addEventListener("wheel", onWheel, { passive: false, signal });
}

/**
 * Wire drag and wheel input to the manual offset, and its snap-back timer.
 * @param {LyricsPane} state
 * @param {PageHost} host
 * @returns {() => void}  removes the input listeners and cancels the
 *   pending snap-back, so a dropped pane mid-drag (whose removal releases the
 *   pointer capture) can arm nothing afterward
 */
function listen(state, host) {
  const timer = snapBackTimer(state, host);
  // The pane's own window's controller: an event target accepts only a
  // signal from its own realm (jsdom enforces it, as an iframe would).
  // lib.dom's Window omits the constructors it carries, hence globalThis.
  const win = /** @type {typeof globalThis} */ (
    /** @type {unknown} */ (state.pane.ownerDocument.defaultView)
  );
  const input = new win.AbortController();
  listenPointer(state, host, timer, input.signal);
  listenWheel(state, host, timer, input.signal);
  return () => {
    input.abort();
    timer.cancel();
  };
}

/**
 * Write the time header when its whole second has changed.
 * @param {LyricsPane} state
 * @param {number} seconds
 * @param {number | undefined} duration
 */
function updateHeader(state, seconds, duration) {
  // The whole second first, so a frame within it formats nothing.
  if (Math.floor(seconds) === state.second) {
    return;
  }
  const shown = timeHeader(seconds, duration);
  state.second = shown.second;
  state.timeText.textContent = shown.text;
  if (state.timeFill) {
    state.timeFill.style.setProperty("--progress", String(shown.progress));
  }
}

/**
 * Move the current marks to `at`, touching only the items that change.
 * @param {LyricsPane} state
 * @param {{line: number, word: number}} at
 */
function moveMarks(state, at) {
  if (at.line !== state.line) {
    state.items[state.line]?.classList.remove("is-current");
    state.items[at.line]?.classList.add("is-current");
  }
  state.words[state.line]?.[state.word]?.classList.remove("is-current-word");
  state.words[at.line]?.[at.word]?.classList.add("is-current-word");
  state.line = at.line;
  state.word = at.word;
}

/**
 * Mark the current item and word, and put the item's center at the anchor;
 * before the first line, line 0 waits there unmarked.
 * @param {LyricsPane} state
 * @param {HTMLElement} body
 * @param {number} seconds
 */
function markTimed(state, body, seconds) {
  const at = currentLine(state.stamps, seconds * MS_PER_SECOND);
  const lineMoved = at.line !== state.line;
  if (lineMoved || at.word !== state.word) {
    moveMarks(state, at);
  }
  if (lineMoved || state.dirty) {
    measure(state, body);
    const item = state.items[Math.max(at.line, 0)];
    const center = item.offsetTop + item.offsetHeight / 2;
    state.autoShift = state.anchorY - center;
    applyShift(state);
  }
}

/**
 * Untimed text: its top starts at the anchor and climbs its own height over
 * the song, so its last line reaches the anchor as the song ends.
 * @param {LyricsPane} state
 * @param {HTMLElement} body
 * @param {number} seconds
 * @param {number | undefined} duration
 */
function scrollUntimed(state, body, seconds, duration) {
  if (state.dirty) {
    measure(state, body);
  }
  const climbed = untimedFraction(seconds, duration) * state.contentHeight;
  state.autoShift = state.anchorY - climbed;
  applyShift(state);
}

/**
 * Bring the pane up to `seconds` with as little DOM work as possible.
 * @param {LyricsPane} state
 * @param {number} seconds
 * @param {number | undefined} duration
 */
export function updateLyricsPane(state, seconds, duration) {
  updateHeader(state, seconds, duration);
  const { body } = state;
  if (!body) {
    return; // not fetched yet: the header alone
  }
  if (state.kind === "timed") {
    markTimed(state, body, seconds);
  } else {
    scrollUntimed(state, body, seconds, duration);
  }
}
