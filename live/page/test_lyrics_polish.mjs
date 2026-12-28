// Wave 2 lyrics polish: 3-state hybrid word highlighting, opt-in karaoke
// sweep and clean teardown, and the .is-manual class across drag, wheel,
// snap-back dwell, and dblclick seek reset.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeHost,
  fakeLayout,
  loadViews,
  makeRoot,
  timedLyrics,
  watchMutations,
} from "./live_test_helpers.mjs";
import { createLyricsPane, updateLyricsPane } from "./lyrics_pane.js";
import { DRAG_SLOP_PX, SNAP_BACK_MS } from "./manual_scroll.js";
import { draw } from "./render.js";
import { DEFAULT_DISPLAY_PREFS } from "./setup_store.js";
import { markWordStates } from "./timed_list.js";

const TIMED = loadViews()["playing-timed"];

/** Dispatch a pointer event of `type` at `clientY` on `pane`. */
function pointer(dom, pane, type, clientY, init = {}) {
  pane.dispatchEvent(
    new dom.window.PointerEvent(type, {
      clientY,
      pointerId: 7,
      bubbles: true,
      ...init,
    }),
  );
}

/** A root with a fake layout and host, drawn as timed at `seconds`. */
function timedPage(seconds, display = DEFAULT_DISPLAY_PREFS) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const host = fakeHost();
  const lyrics = timedLyrics();
  const redraw = (at, prefs = display) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
      host,
      display: prefs,
    });
  redraw(seconds);
  const pane = root.querySelector(".lyrics-pane");
  return { dom, root, host, pane, redraw };
}

test("3-state hybrid marks sung, current, and upcoming words with zero word-fill writes", () => {
  const { dom, root, redraw } = timedPage(61.6);
  const line = root.querySelector(".line.is-current");
  const words = [...line.querySelectorAll(":scope > .word")];
  // Line 2 words: ["Noon", "light", "on", "the", "water"]; at 61.6s, "on" (2) is active.
  assert.deepEqual(
    words.map((w) => [
      w.classList.contains("is-sung-word"),
      w.classList.contains("is-current-word"),
    ]),
    [
      [true, false],
      [true, false],
      [false, true],
      [false, false],
      [false, false],
    ],
  );
  assert.ok(words.every((w) => w.style.getPropertyValue("--word-fill") === ""));

  // Redrawing on the same word emits zero DOM / style mutations.
  const changes = watchMutations(dom, root);
  redraw(61.75);
  assert.deepEqual(changes.take(), []);

  // Advancing to "the" (index 3) marks "on" as sung.
  redraw(62.0);
  assert.ok(words[2].classList.contains("is-sung-word"));
  assert.ok(!words[2].classList.contains("is-current-word"));
  assert.ok(words[3].classList.contains("is-current-word"));
  assert.ok(!words[4].classList.contains("is-sung-word"));

  // Seeking backward on the same line clears sung marks on later words.
  redraw(60.2);
  assert.ok(words[0].classList.contains("is-current-word"));
  assert.ok(
    words
      .slice(1)
      .every(
        (w) =>
          !w.classList.contains("is-sung-word") &&
          !w.classList.contains("is-current-word"),
      ),
  );

  // Moving to another line clears both classes from the departed line.
  redraw(91);
  assert.ok(
    words.every(
      (w) =>
        !w.classList.contains("is-sung-word") &&
        !w.classList.contains("is-current-word"),
    ),
  );
});

test("markWordStates clears both classes when activeWord is negative", () => {
  const { dom } = makeRoot();
  const spans = ["a", "b", "c"].map((t) => {
    const s = dom.window.document.createElement("span");
    s.textContent = t;
    return s;
  });
  markWordStates(spans, 1);
  assert.ok(spans[0].classList.contains("is-sung-word"));
  assert.ok(spans[1].classList.contains("is-current-word"));
  markWordStates(spans, -1);
  assert.ok(
    spans.every(
      (s) =>
        !s.classList.contains("is-sung-word") &&
        !s.classList.contains("is-current-word"),
    ),
  );
});

test("karaoke mode sweeps --word-fill per frame and switching off clears it without rebuilding pane", () => {
  const karaoke = { ...DEFAULT_DISPLAY_PREFS, karaokeFill: true };
  const { root, pane, redraw } = timedPage(61.1, karaoke);
  const words = [...root.querySelectorAll(".line.is-current > .word")];
  assert.ok(words[0].classList.contains("is-sung-word"));
  assert.ok(words[1].classList.contains("is-current-word"));
  assert.equal(words[0].style.getPropertyValue("--word-fill"), "100%");
  const initialFill = words[1].style.getPropertyValue("--word-fill");
  assert.notEqual(initialFill, "");
  assert.equal(words[2].style.getPropertyValue("--word-fill"), "0%");

  redraw(61.3, karaoke);
  assert.notEqual(words[1].style.getPropertyValue("--word-fill"), initialFill);

  // Switching karaokeFill back to false clears --word-fill without rebuilding the pane.
  redraw(61.3, DEFAULT_DISPLAY_PREFS);
  assert.equal(root.querySelector(".lyrics-pane"), pane);
  assert.ok(words.every((w) => w.style.getPropertyValue("--word-fill") === ""));
});

test("is-manual tracks pointer drag, stays through snap-back dwell, and clears on settle", () => {
  const { dom, host, pane } = timedPage(61.25);
  assert.ok(!pane.classList.contains("is-manual"));

  // Press and move within drag slop: not manual yet.
  pointer(dom, pane, "pointerdown", 200, { button: 0 });
  pointer(dom, pane, "pointermove", 200 + DRAG_SLOP_PX - 1);
  assert.ok(!pane.classList.contains("is-manual"));

  // Move past drag slop: dragging and manual.
  pointer(dom, pane, "pointermove", 260);
  assert.ok(pane.classList.contains("is-dragging"));
  assert.ok(pane.classList.contains("is-manual"));

  // Release: dragging clears, but is-manual stays during the snap-back dwell.
  pointer(dom, pane, "pointerup", 260);
  assert.ok(!pane.classList.contains("is-dragging"));
  assert.ok(pane.classList.contains("is-manual"));

  host.advance(SNAP_BACK_MS - 1);
  assert.ok(pane.classList.contains("is-manual"));
  host.advance(1);
  assert.ok(!pane.classList.contains("is-manual"));
});

test("is-manual tracks wheel scroll and clears on snap-back or dblclick seek reset", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  const wheelEvent = () =>
    new dom.window.WheelEvent("wheel", { deltaY: 80, cancelable: true });

  pane.dispatchEvent(wheelEvent());
  assert.ok(pane.classList.contains("is-manual"));
  host.advance(SNAP_BACK_MS);
  assert.ok(!pane.classList.contains("is-manual"));

  // Wheel again, then reset immediately with dblclick on a seekable line.
  pane.dispatchEvent(wheelEvent());
  assert.ok(pane.classList.contains("is-manual"));
  const seekLine = root.querySelector(".line[data-seek-ms]");
  seekLine.dispatchEvent(
    new dom.window.MouseEvent("dblclick", { bubbles: true }),
  );
  assert.ok(!pane.classList.contains("is-manual"));
});

test("updateLyricsPane defaults karaokeFill to false when omitted", () => {
  const { dom } = makeRoot();
  fakeLayout(dom);
  const pane = createLyricsPane(dom.window.document, "timed", timedLyrics());
  updateLyricsPane(pane, 61.25, 180, false);
  const words = [...pane.pane.querySelectorAll(".line.is-current > .word")];
  assert.ok(words[0].classList.contains("is-sung-word"));
  assert.ok(words[1].classList.contains("is-current-word"));
  assert.ok(words.every((w) => w.style.getPropertyValue("--word-fill") === ""));
  // Seeking before the first stamp (at.line === -1) clears current marks cleanly.
  updateLyricsPane(pane, -1, 180, false);
  assert.equal(pane.pane.querySelector(".is-current"), null);
  assert.ok(
    words.every(
      (w) =>
        !w.classList.contains("is-sung-word") &&
        !w.classList.contains("is-current-word"),
    ),
  );
});
