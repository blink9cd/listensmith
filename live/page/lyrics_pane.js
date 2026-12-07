// The lyrics pane: built once per track and lyrics document, then updated
// every frame for as little as possible. A frame moves the line and word marks only when
// their index changes, measures the layout only when the line changes or the
// pane was resized, and writes the shift only when it moves by a whole pixel;
// the header line and the footer (lyrics_chrome.js) write only when their
// text changes. Drag and wheel input add a manual offset (manual_scroll.js)
// that snaps back, on one timer per pane that each input replaces.
import { currentLine } from "./lyrics.js";
import { lyricsChrome, updateChrome } from "./lyrics_chrome.js";
import {
  DRAG_SLOP_PX,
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
import { barline, element } from "./panes.js";
import { untimedFraction } from "./scroll.js";
import { GAP_MARK, timedList } from "./timed_list.js";

/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./lyrics.js").Line} Line */
/** @typedef {import("./manual_scroll.js").Manual} Manual */
/** @typedef {import("./lyrics_chrome.js").Chrome} Chrome */
/** @typedef {import("./lyrics_chrome.js").FooterSpec} FooterSpec */

/** Where the current line's center sits: this share of the pane's height. */
export const LYRIC_ANCHOR = 1 / 3;

const MS_PER_SECOND = 1000;
/**
 * The page's clock and timers, passed in so that tests can drive them.
 * @typedef {object} PageHost
 * @property {() => number} now  a monotonic clock in milliseconds
 * @property {(ms: number, run: () => void) => () => void} after  run once,
 *   later; the function it returns cancels the run
 * @property {() => void} redraw  draw the page again now (after a resize)
 * @property {() => void} [tap]  told of a press released inside the drag
 *   slop, so the page can show its picker button (a drag never opens it)
 */

/**
 * One lyrics pane and what its last frame wrote.
 * @typedef {object} LyricsPane
 * @property {HTMLElement} pane
 * @property {HTMLElement | null} body  the moving list or text; null until fetched
 * @property {"timed" | "untimed" | null} kind
 * @property {LyricsDoc | undefined} drawn  the lyrics the body draws; none
 *   until fetched, or when they are of another kind than the step
 * @property {Chrome} chrome  the header line and the footer
 * @property {HTMLElement | null} mark  untimed text's mark row under it: the
 *   gap mark until the track ends, then the barline; null for timed lyrics
 * @property {boolean} ended  whether the mark row last drew the end
 * @property {Line[]} stamps  the drawn lines, the outro gap mark's among them
 * @property {HTMLElement[]} items  the list's items: one per stamp, then the
 *   end mark, which has no stamp
 * @property {HTMLElement[][]} words  each item's word spans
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
 * The moving part of the pane for the fetched lyrics, when their kind
 * matches the step; nothing until then.
 * @param {Document} doc
 * @param {"timed" | "untimed"} step
 * @param {LyricsDoc | undefined} lyrics
 */
function lyricsBody(doc, step, lyrics) {
  if (step === "timed" && lyrics?.kind === "timed") {
    const list = timedList(doc, lyrics.lines);
    return { kind: step, drawn: lyrics, ...list, mark: null };
  }
  const empty = { stamps: [], items: [], words: [], mark: null };
  if (step === "untimed" && lyrics?.kind === "untimed") {
    const body = element(doc, "div", "lyrics-untimed");
    // The mark row is inside the moving body, so it climbs with the text.
    const mark = element(doc, "div", "untimed-mark line gap-mark", GAP_MARK);
    mark.setAttribute("aria-hidden", "true");
    body.append(element(doc, "div", "untimed-text", lyrics.text), mark);
    return { kind: step, drawn: lyrics, body, ...empty, mark };
  }
  return { kind: null, drawn: undefined, body: null, ...empty };
}

/**
 * Build the pane for `step`: the header line, the moving body in its still
 * window, and the footer when `footer` is given.
 * @param {Document} doc
 * @param {"timed" | "untimed"} step
 * @param {LyricsDoc | undefined} lyrics
 * @param {PageHost | undefined} host  none: the pane takes no input
 * @param {FooterSpec | null} [footer]  none: no footer
 * @returns {LyricsPane}
 */
export function createLyricsPane(doc, step, lyrics, host, footer = null) {
  const pane = element(doc, "section", "lyrics-pane");
  pane.setAttribute("aria-label", "Lyrics");
  const chrome = lyricsChrome(doc, footer);
  const built = lyricsBody(doc, step, lyrics);
  pane.append(chrome.header);
  if (built.body) {
    // A still window around the moving body: views.css fades its top band, so
    // a line fades out before it reaches the header. On the body itself the
    // fade would slide with the lyrics' transform.
    const frame = element(doc, "div", "lyrics-window");
    frame.append(built.body);
    pane.append(frame);
  }
  if (chrome.footer) {
    pane.classList.add("has-footer");
    pane.append(chrome.footer);
  }
  /** @type {LyricsPane} */
  const state = {
    pane,
    ...built,
    chrome,
    ended: false,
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
 * owns the gesture, and other pointers are ignored until it ends. A press
 * steers the lyrics only once they are drawn; any press lifted without
 * passing the drag slop is a tap, told to the host.
 * @param {LyricsPane} state
 * @param {PageHost} host
 * @param {{schedule: () => void, cancel: () => void}} timer
 * @param {AbortSignal} signal  removes every listener when aborted
 */
function listenPointer(state, host, timer, signal) {
  const { pane } = state;
  /** @type {number | null} */
  let active = null;
  // Whether the active press found lyrics to steer.
  let steering = false;
  // Where the active press began, for a lift that never steered.
  let pressY = 0;
  pane.addEventListener(
    "pointerdown",
    (event) => {
      if (active === null && event.button === 0) {
        active = event.pointerId;
        steering = !!state.body;
        pressY = event.clientY;
      }
      if (steering && active === event.pointerId) {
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
      if (steering && event.pointerId === active) {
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
    if (event.pointerId !== active) {
      return;
    }
    active = null;
    // With no lyrics to steer, manual.dragging never moves: the press's
    // own travel tells a tap from a drag, as dragTo's slop does.
    const still = steering
      ? !state.manual.dragging
      : Math.abs(event.clientY - pressY) < DRAG_SLOP_PX;
    const tapped = still && event.type === "pointerup";
    if (steering) {
      state.manual = release(state.manual, host.now());
      pane.classList.remove("is-dragging");
      timer.schedule();
    }
    if (tapped) {
      host.tap?.();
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
 * before the first line, line 0 waits there unmarked. Once the track has
 * ended the end mark, the last item, is current whatever the position;
 * until then it never is, since it has no stamp.
 * @param {LyricsPane} state
 * @param {HTMLElement} body
 * @param {number} seconds
 * @param {boolean} ended
 */
function markTimed(state, body, seconds, ended) {
  const at = ended
    ? { line: state.items.length - 1, word: -1 }
    : currentLine(state.stamps, seconds * MS_PER_SECOND);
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
 * Draw untimed text's mark row for `ended`, only when it changes: the gap
 * mark while the track plays on, the barline, current, once it has ended.
 * The row's height may change with it, so the layout is measured again.
 * @param {LyricsPane} state
 * @param {HTMLElement} mark
 * @param {boolean} ended
 */
function markUntimed(state, mark, ended) {
  if (ended === state.ended) {
    return;
  }
  state.ended = ended;
  if (ended) {
    mark.className = "untimed-mark end-mark is-current";
    mark.replaceChildren(barline(mark.ownerDocument));
  } else {
    mark.className = "untimed-mark line gap-mark";
    mark.replaceChildren(GAP_MARK);
  }
  state.dirty = true;
}

/**
 * Untimed text: its top starts at the anchor and climbs its own height over
 * the song, so its last row reaches the anchor as the song ends. That height
 * is the body's, so it counts the mark row under the text: the climb ends
 * with the mark at the anchor and the whole text above it.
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
 * `ended` is the view's own (the relay decides it from the player); the pane
 * never compares the position with the duration to decide it.
 * @param {LyricsPane} state
 * @param {number} seconds
 * @param {number | undefined} duration
 * @param {boolean} ended
 */
export function updateLyricsPane(state, seconds, duration, ended) {
  const { body } = state;
  if (body && state.kind === "timed") {
    markTimed(state, body, seconds, ended);
  } else if (body) {
    markUntimed(state, /** @type {HTMLElement} */ (state.mark), ended);
    scrollUntimed(state, body, seconds, duration);
  }
  // After the marks, so the header is worked out for the line just marked.
  const at = { seconds, duration, line: state.line, ended };
  updateChrome(state.chrome, state.drawn, at);
}
