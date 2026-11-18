// The lyrics pane under a fake layout: the anchor a third down, the end
// mark, the time header, and manual scrolling with its
// snap-back.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeHost,
  fakeLayout,
  loadViews,
  makeRoot,
  shiftOf,
  text,
  timedLyrics,
  untimedLyrics,
  watchMutations,
} from "./live_test_helpers.mjs";
import { LYRIC_ANCHOR } from "./lyrics_pane.js";
import { SNAP_BACK_MS } from "./manual_scroll.js";
import { draw } from "./render.js";

const views = loadViews();
const TIMED = views["playing-timed"];
const UNTIMED = views["paused-untimed"];

// With the fake layout: the pane is 600 px, so the anchor is at 200 px, and
// each line is 40 px; item i's center is at 40 i + 20.

/** A root with a fake layout and host, drawn as timed at `seconds`. */
function timedPage(seconds, host = fakeHost()) {
  const { dom, root } = makeRoot();
  const reads = fakeLayout(dom);
  const lyrics = timedLyrics();
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
      host,
    });
  redraw(seconds);
  const pane = root.querySelector(".lyrics-pane");
  return { dom, root, host, pane, redraw, reads };
}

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

/** Dispatch a cancelable wheel event on `pane`; return it. */
function turnWheel(dom, pane, init) {
  const event = new dom.window.WheelEvent("wheel", {
    cancelable: true,
    ...init,
  });
  pane.dispatchEvent(event);
  return event;
}

test("the anchor is a third of the pane", () => {
  assert.equal(LYRIC_ANCHOR, 1 / 3);
});

test("the current line's center sits at the anchor", () => {
  const { root } = timedPage(61.25);
  // Line 2 is item 3, after the intro mark: its center at 140 px, shifted 60 px to 200.
  assert.equal(shiftOf(root), "60px");
});

test("before the first line, the intro mark is current, at the anchor", () => {
  const { root } = timedPage(1);
  assert.equal(shiftOf(root), "180px");
  assert.ok(root.querySelector(".is-current").classList.contains("intro-mark"));
});

test("the end mark closes the list, dim, a square", () => {
  const { root } = timedPage(61.25);
  const items = root.querySelectorAll(".lyrics-timed > li");
  // The intro mark (the first line starts late), the lines, the end mark.
  assert.equal(items.length, timedLyrics().lines.length + 2);
  const mark = items[items.length - 1];
  assert.ok(mark.classList.contains("end-mark"));
  assert.equal(mark.textContent, "■");
  assert.equal(mark.getAttribute("aria-hidden"), "true");
  assert.ok(!mark.classList.contains("is-current"));
});

test("past the end mark's start it is current, at the anchor", () => {
  // The end mark starts at 120 s: the last line (90 s) plus the 30 s median.
  const { root, redraw } = timedPage(119);
  assert.equal(text(root.querySelector(".is-current")), "Ferry bells");
  redraw(120);
  assert.ok(root.querySelector(".is-current").classList.contains("end-mark"));
  // The end mark is item 5, after the intro mark and the four lines.
  assert.equal(shiftOf(root), `${200 - (5 * 40 + 20)}px`);
});

test("the time header reads elapsed / total and fills its bar", () => {
  const { root } = timedPage(61.25);
  const header = root.querySelector(".lyrics-pane > .time-header");
  assert.equal(text(header.querySelector(".time-text")), "1:01 / 3:34");
  const fill = header.querySelector(".time-bar > .time-fill");
  assert.equal(Number(fill.style.getPropertyValue("--progress")), 61.25 / 214);
});

test("the time header is written only when the whole second changes", () => {
  const { dom, root, redraw } = timedPage(61.25);
  const changes = watchMutations(dom, root.querySelector(".time-header"));
  redraw(61.9);
  assert.deepEqual(changes.take(), []);
  redraw(62.05);
  assert.ok(changes.take().length > 0);
  assert.equal(text(root.querySelector(".time-text")), "1:02 / 3:34");
});

test("with no duration the header shows elapsed alone, and no bar", () => {
  const { root } = makeRoot();
  const track = { ...UNTIMED.track, duration_seconds: undefined };
  draw(root, "untimed", "paused", {
    view: { ...UNTIMED, track },
    positionSeconds: 95.5,
    lyrics: untimedLyrics(),
  });
  assert.equal(text(root.querySelector(".time-text")), "1:35");
  assert.equal(root.querySelector(".time-bar"), null);
});

test("the header shows before the lyrics arrive", () => {
  const { root } = makeRoot();
  draw(root, "timed", "playing", { view: TIMED, positionSeconds: 5 });
  assert.equal(text(root.querySelector(".time-text")), "0:05 / 3:34");
});

test("untimed text starts at the anchor and climbs its height", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lyrics = untimedLyrics();
  draw(root, "untimed", "paused", {
    view: UNTIMED,
    positionSeconds: 0,
    lyrics,
  });
  assert.equal(shiftOf(root), "200px");
  draw(root, "untimed", "paused", {
    view: UNTIMED,
    positionSeconds: 95.5,
    lyrics,
  });
  // 200 - (95.5 / 187) * 900, to the whole pixel.
  assert.equal(shiftOf(root), "-260px");
});

test("a drag moves the lyrics with the pointer, and snaps back later", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  const captured = [];
  pane.setPointerCapture = (id) => captured.push(id);
  pointer(dom, pane, "pointerdown", 300);
  assert.deepEqual(captured, [7]);
  pointer(dom, pane, "pointermove", 340);
  assert.ok(pane.classList.contains("is-dragging"));
  assert.equal(shiftOf(root), "100px");
  pointer(dom, pane, "pointerup", 340);
  assert.ok(!pane.classList.contains("is-dragging"));
  host.advance(SNAP_BACK_MS - 1);
  assert.equal(shiftOf(root), "100px");
  host.advance(1);
  assert.equal(shiftOf(root), "60px");
});

test("while manual, a new line moves the marks but not the text", () => {
  const { dom, root, pane, redraw } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 320);
  redraw(91);
  assert.equal(text(root.querySelector(".is-current")), "Ferry bells");
  assert.equal(shiftOf(root), "80px");
});

test("a drag cannot take the text wholly out of the pane", () => {
  const { dom, root, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 0);
  pointer(dom, pane, "pointermove", 5000);
  // The list's top may come down to the anchor, no further.
  assert.equal(shiftOf(root), "200px");
  pointer(dom, pane, "pointermove", -5000);
  // Its bottom (six 40 px items) may rise to the anchor, no further.
  assert.equal(shiftOf(root), "-40px");
});

test("a canceled pointer ends the drag like a lift", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 310);
  pointer(dom, pane, "pointercancel", 310);
  assert.ok(!pane.classList.contains("is-dragging"));
  host.advance(SNAP_BACK_MS);
  assert.equal(shiftOf(root), "60px");
});

test("a move or lift with no pointer pressed does nothing", () => {
  const { dom, root, pane } = timedPage(61.25);
  pointer(dom, pane, "pointermove", 999);
  pointer(dom, pane, "pointerup", 999);
  assert.equal(shiftOf(root), "60px");
});

test("a wheel scrolls, each turn restarting the snap-back wait", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  const turn = (deltaY) =>
    pane.dispatchEvent(new dom.window.WheelEvent("wheel", { deltaY }));
  turn(30);
  assert.equal(shiftOf(root), "30px");
  host.advance(SNAP_BACK_MS - 1000);
  turn(-10);
  assert.equal(shiftOf(root), "40px");
  host.advance(1000);
  assert.equal(shiftOf(root), "40px");
  host.advance(SNAP_BACK_MS);
  assert.equal(shiftOf(root), "60px");
});

test("untimed text can be dragged too", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  draw(root, "untimed", "paused", {
    view: UNTIMED,
    positionSeconds: 95.5,
    lyrics: untimedLyrics(),
    host: fakeHost(),
  });
  const pane = root.querySelector(".lyrics-pane");
  pointer(dom, pane, "pointerdown", 100);
  pointer(dom, pane, "pointermove", 150);
  assert.equal(shiftOf(root), "-210px");
});

test("input before the lyrics arrive does nothing", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 5,
    host: fakeHost(),
  });
  const pane = root.querySelector(".lyrics-pane");
  pointer(dom, pane, "pointerdown", 100);
  pointer(dom, pane, "pointermove", 150);
  pane.dispatchEvent(new dom.window.WheelEvent("wheel", { deltaY: 30 }));
  assert.ok(!pane.classList.contains("is-dragging"));
  assert.equal(root.querySelector(".lyrics-timed"), null);
});

test("with no host the pane takes no input", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.25,
    lyrics: timedLyrics(),
  });
  const pane = root.querySelector(".lyrics-pane");
  pointer(dom, pane, "pointerdown", 100);
  pointer(dom, pane, "pointermove", 150);
  assert.equal(shiftOf(root), "60px");
});

test("a snap-back timer that fires early waits out the rest", () => {
  // A coarsened clock can make the timer look a moment early; the lyrics
  // must still glide back, not stay frozen until the next touch.
  const { dom, root, host, pane } = timedPage(61.25, fakeHost({ earlyMs: 1 }));
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 340);
  pointer(dom, pane, "pointerup", 340);
  host.advance(SNAP_BACK_MS - 1);
  assert.equal(shiftOf(root), "100px");
  host.advance(1);
  assert.equal(shiftOf(root), "60px");
  assert.equal(host.pending(), 0);
});

test("each input replaces the snap-back timer, never adds one", () => {
  const { dom, host, pane } = timedPage(61.25);
  for (const deltaY of [10, 10, 10]) {
    turnWheel(dom, pane, { deltaY });
  }
  assert.equal(host.pending(), 1);
  pointer(dom, pane, "pointerdown", 300);
  assert.equal(host.pending(), 0);
  pointer(dom, pane, "pointermove", 340);
  pointer(dom, pane, "pointerup", 340);
  assert.equal(host.pending(), 1);
});

test("dropping the pane cancels its snap-back timer", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  turnWheel(dom, pane, { deltaY: 10 });
  draw(root, "idle", "idle", { view: views.idle, positionSeconds: 0 });
  assert.equal(host.pending(), 0);
});

test("a dropped pane mid-drag takes no more input and arms no timer", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 340);
  draw(root, "idle", "idle", { view: views.idle, positionSeconds: 0 });
  // Removing the node releases the capture; a browser may still deliver it.
  pointer(dom, pane, "lostpointercapture", 340);
  turnWheel(dom, pane, { deltaY: 10 });
  assert.equal(host.pending(), 0);
});

test("a wheel is taken from the page, but a pinch is left to it", () => {
  const { dom, root, pane } = timedPage(61.25);
  const pinch = turnWheel(dom, pane, { deltaY: 30, ctrlKey: true });
  assert.equal(shiftOf(root), "60px");
  assert.equal(pinch.defaultPrevented, false);
  const scroll = turnWheel(dom, pane, { deltaY: 30 });
  assert.equal(shiftOf(root), "30px");
  assert.equal(scroll.defaultPrevented, true);
});

test("a wheel reads no layout: it uses the pane height already measured", () => {
  const { dom, root, pane, reads } = timedPage(61.25);
  reads.count = 0;
  // One page down: the 600 px pane, clamped to the list's bottom.
  turnWheel(dom, pane, { deltaY: 1, deltaMode: 2 });
  assert.equal(reads.count, 0);
  assert.equal(shiftOf(root), "-40px");
});

test("a second pointer neither moves nor ends the first one's drag", () => {
  const { dom, root, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointerdown", 100, { pointerId: 8 });
  pointer(dom, pane, "pointermove", 999, { pointerId: 8 });
  assert.equal(shiftOf(root), "60px");
  pointer(dom, pane, "pointermove", 340);
  pointer(dom, pane, "pointerup", 340, { pointerId: 8 });
  assert.ok(pane.classList.contains("is-dragging"));
  pointer(dom, pane, "pointermove", 350);
  assert.equal(shiftOf(root), "110px");
});

test("losing the pointer capture ends the drag", () => {
  const { dom, root, host, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 340);
  pointer(dom, pane, "lostpointercapture", 340);
  assert.ok(!pane.classList.contains("is-dragging"));
  pointer(dom, pane, "pointermove", 400);
  assert.equal(shiftOf(root), "100px");
  host.advance(SNAP_BACK_MS);
  assert.equal(shiftOf(root), "60px");
});

test("a secondary button does not drag", () => {
  const { dom, root, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300, { button: 2 });
  pointer(dom, pane, "pointermove", 340, { button: 2 });
  assert.equal(shiftOf(root), "60px");
});

test("a tap does not freeze the lyrics", () => {
  const { dom, root, host, pane, redraw } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 302);
  assert.ok(!pane.classList.contains("is-dragging"));
  pointer(dom, pane, "pointerup", 302);
  assert.equal(host.pending(), 0);
  redraw(91);
  // The last line's center (180 px, item 4) comes to the anchor at once.
  assert.equal(shiftOf(root), "20px");
});

test("the lyrics pane is named for assistive technology", () => {
  const { pane } = timedPage(61.25);
  assert.equal(pane.getAttribute("aria-label"), "Lyrics");
});

test("timed lyrics with no line list draw only the end mark", () => {
  for (const lines of [undefined, null, "Lanterns low", { ms: 0 }]) {
    const { root } = makeRoot();
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: 1,
      lyrics: { kind: "timed", lines },
    });
    assert.equal(root.querySelectorAll(".line").length, 0);
    assert.ok(root.querySelector(".end-mark"));
  }
});

test("a line whose words are not a list is drawn whole", () => {
  for (const words of [null, "Lanterns low", { ms: 0, text: "x" }]) {
    const { root } = makeRoot();
    const lines = [{ ms: 0, text: "Lanterns low", words }];
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: 1,
      lyrics: { kind: "timed", lines },
    });
    assert.equal(text(root.querySelector(".line")), "Lanterns low");
    assert.equal(root.querySelector(".word"), null);
  }
});
