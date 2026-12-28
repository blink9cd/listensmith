// The lyrics pane under a fake layout: the anchor a third down, the end
// mark and the outro gap before it, and manual scrolling with its snap-back.
// The header line is test_lyrics_chrome.mjs's; the timer, test_cover_view.mjs's.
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

test("the end mark closes the list, dim, a drawn final barline", () => {
  const { root } = timedPage(61.25);
  const items = root.querySelectorAll(".lyrics-timed > li");
  // The intro mark (the first line starts late), the lines, the outro gap
  // mark, the end mark.
  assert.equal(items.length, timedLyrics().lines.length + 3);
  const mark = items[items.length - 1];
  assert.ok(mark.classList.contains("end-mark"));
  // Drawn, never a font character: no text at all, an SVG of two bars.
  assert.equal(mark.textContent, "");
  const svg = mark.querySelector("svg.barline");
  assert.ok(svg);
  assert.equal(svg.getAttribute("aria-hidden"), "true");
  assert.equal(svg.getAttribute("focusable"), "false");
  const bars = [...svg.querySelectorAll("rect")];
  assert.equal(bars.length, 2);
  for (const bar of bars) {
    assert.equal(bar.getAttribute("fill"), "currentColor");
  }
  // A thin bar, a gap, then a thick bar, both the box's full height.
  const [thin, thick] = bars.map((bar) => ({
    x: Number(bar.getAttribute("x")),
    width: Number(bar.getAttribute("width")),
    height: bar.getAttribute("height"),
  }));
  assert.ok(thin.width < thick.width);
  assert.ok(thin.x + thin.width < thick.x);
  assert.equal(thin.height, thick.height);
  assert.equal(mark.getAttribute("aria-hidden"), "true");
  assert.ok(!mark.classList.contains("is-current"));
});

test("past the outro gap's start the gap mark is current, not the end mark", () => {
  // The outro gap starts at 120 s: the last line (90 s) plus the 30 s median.
  const { root, redraw } = timedPage(119);
  assert.equal(text(root.querySelector(".is-current")), "Ferry bells");
  redraw(120);
  const current = root.querySelector(".is-current");
  assert.ok(current.classList.contains("gap-mark"));
  assert.equal(current.textContent, "♪ ♪ ♪");
  // The gap mark is item 5, after the intro mark and the four lines.
  assert.equal(shiftOf(root), `${200 - (5 * 40 + 20)}px`);
  // At the duration itself the page never decides the end: still the gap.
  redraw(214);
  assert.ok(root.querySelector(".is-current").classList.contains("gap-mark"));
  assert.ok(!root.querySelector(".end-mark").classList.contains("is-current"));
});

test("the anchor is a third of the pane, the header above it", () => {
  const { root, pane } = timedPage(61.25);
  // The header draws over the pane's top, outside the moving lyrics' window,
  // so the anchor is measured from the pane's own top as before.
  assert.ok(pane.firstElementChild.classList.contains("lyrics-header"));
  assert.equal(pane.querySelector(".lyrics-window .lyrics-header"), null);
  assert.equal(shiftOf(root), "60px");
  // The timer moved under the cover: the pane holds none.
  assert.equal(pane.querySelector(".time-header"), null);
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
  // Its bottom (seven 40 px items) may rise to the anchor, no further.
  assert.equal(shiftOf(root), "-80px");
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

test("pointerdown inside player controls does not capture or drag the pane", () => {
  const { dom, root, pane } = timedPage(61.25);
  const controls = dom.window.document.createElement("div");
  controls.className = "player-controls";
  const btn = dom.window.document.createElement("button");
  controls.append(btn);
  pane.append(controls);
  pointer(dom, btn, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 360);
  assert.equal(shiftOf(root), "60px");
  assert.ok(!pane.classList.contains("is-dragging"));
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
  assert.equal(shiftOf(root), "-80px");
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

test("a release that never passed the slop is reported as a tap", () => {
  const host = { ...fakeHost(), taps: 0 };
  host.tap = () => (host.taps += 1);
  const { dom, root, pane } = timedPage(61.25, host);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 302);
  pointer(dom, pane, "pointerup", 302);
  assert.equal(host.taps, 1);
  const line = pane.querySelector(".line[data-seek-ms]");
  pointer(dom, line, "pointerdown", 300);
  // Real browsers retarget pointerup to pane under setPointerCapture.
  pointer(dom, pane, "pointerup", 300);
  assert.equal(host.taps, 1);
  pane.dispatchEvent(new dom.window.WheelEvent("wheel", { deltaY: 40 }));
  pane.dispatchEvent(new dom.window.MouseEvent("dblclick", { bubbles: true }));
  assert.ok(pane.classList.contains("is-wheeling"));
  line.dispatchEvent(new dom.window.MouseEvent("dblclick", { bubbles: true }));
  assert.ok(!pane.classList.contains("is-wheeling"));
  assert.equal(shiftOf(root), "60px");
});

test("a drag past the slop, or a canceled press, is never a tap", () => {
  const host = { ...fakeHost(), taps: 0 };
  host.tap = () => {
    host.taps += 1;
  };
  const { dom, pane } = timedPage(61.25, host);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointermove", 340);
  pointer(dom, pane, "pointerup", 340);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointercancel", 300);
  assert.equal(host.taps, 0);
});

test("before the lyrics arrive, a tap is a tap and a drag is not", () => {
  for (const [moved, taps] of [
    [50, 0],
    [2, 1],
  ]) {
    const host = { ...fakeHost(), taps: 0 };
    host.tap = () => {
      host.taps += 1;
    };
    const { dom, root } = makeRoot();
    fakeLayout(dom);
    draw(root, "timed", "playing", { view: TIMED, positionSeconds: 5, host });
    const pane = root.querySelector(".lyrics-pane");
    pointer(dom, pane, "pointerdown", 100);
    pointer(dom, pane, "pointermove", 100 + moved);
    pointer(dom, pane, "pointerup", 100 + moved);
    assert.equal(host.taps, taps, `moved ${moved} px`);
    assert.equal(host.pending(), 0);
    assert.ok(!pane.classList.contains("is-dragging"));
  }
});

test("a host with no tap takes a tap quietly", () => {
  const { dom, pane } = timedPage(61.25);
  pointer(dom, pane, "pointerdown", 300);
  pointer(dom, pane, "pointerup", 300);
  assert.ok(!pane.classList.contains("is-dragging"));
});

test("the lyrics pane is named for assistive technology", () => {
  const { pane } = timedPage(61.25);
  assert.equal(pane.getAttribute("aria-label"), "Lyrics");
});

test("timed lyrics with no line list draw the gap mark, then the end mark", () => {
  for (const lines of [undefined, null, "Lanterns low", { ms: 0 }]) {
    const { root } = makeRoot();
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: 1,
      lyrics: { kind: "timed", lines },
    });
    const items = root.querySelectorAll(".lyrics-timed > li");
    assert.equal(items.length, 2);
    // No lyric timing: the gap mark is current from 0:00 until the end.
    assert.ok(items[0].classList.contains("gap-mark"));
    assert.ok(items[0].classList.contains("is-current"));
    assert.ok(items[1].classList.contains("end-mark"));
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
