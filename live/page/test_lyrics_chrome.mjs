// The lyrics pane's header line under a fake layout: its text from
// lyricsHeader, written only when it changes, following the song and never a
// hand scroll; and the anchor still a third down the pane beneath it.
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
import { draw } from "./render.js";

const views = loadViews();
const TIMED = views["playing-timed"];
const UNTIMED = views["paused-untimed"];

/** A root with a fake layout and host, drawn as `step` at `seconds`. */
function page(
  seconds,
  { step = "timed", lyrics = timedLyrics(), view = TIMED } = {},
) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const host = fakeHost();
  const redraw = (at, ended = false) =>
    draw(root, step, "playing", {
      view: { ...view, ended },
      positionSeconds: at,
      lyrics,
      host,
    });
  redraw(seconds);
  const header = () => text(root.querySelector(".lyrics-header"));
  const pane = root.querySelector(".lyrics-pane");
  return { dom, root, host, pane, redraw, header };
}

test("the header names the line being sung among the sung lines", () => {
  // The intro mark and the outro gap mark count for nothing: four sung lines.
  const { header, redraw } = page(61.25);
  assert.equal(header(), "Word-synced lyrics · line 3 of 4");
  redraw(12.5);
  assert.equal(header(), "Word-synced lyrics · line 1 of 4");
});

test("before the first line, the header counts down to it", () => {
  const { header, redraw } = page(1);
  // The first line is at 12 s: 11 s away.
  assert.equal(header(), "Word-synced lyrics · starts in 0:11");
  redraw(2);
  assert.equal(header(), "Word-synced lyrics · starts in 0:10");
  // Nearer than the countdown's least wait, the count instead.
  redraw(3);
  assert.equal(header(), "Word-synced lyrics · 4 lines");
});

test("the header changes at a line boundary, and not between", () => {
  const { dom, root, redraw, header } = page(61.25);
  const changes = watchMutations(dom, root.querySelector(".lyrics-header"));
  // Seconds later, still on the same line (before line 4's 500 ms lead at 89.5 s): nothing written.
  redraw(75.4);
  redraw(89.4);
  assert.deepEqual(changes.take(), []);
  redraw(89.5);
  assert.ok(changes.take().length > 0);
  assert.equal(header(), "Word-synced lyrics · line 4 of 4");
});

test("a drag moves the lyrics but leaves the header alone", () => {
  const { dom, root, pane, redraw, header } = page(61.25);
  const changes = watchMutations(dom, root.querySelector(".lyrics-header"));
  const at = (type, clientY) =>
    pane.dispatchEvent(
      new dom.window.PointerEvent(type, {
        clientY,
        pointerId: 3,
        bubbles: true,
      }),
    );
  at("pointerdown", 300);
  at("pointermove", 400);
  redraw(62);
  assert.equal(shiftOf(root), "160px");
  assert.deepEqual(changes.take(), []);
  assert.equal(header(), "Word-synced lyrics · line 3 of 4");
});

test("once ended, the header gives the count", () => {
  const { header, redraw } = page(61.25);
  redraw(61.25, true);
  assert.equal(header(), "Word-synced lyrics · 4 lines");
  redraw(61.25, false);
  assert.equal(header(), "Word-synced lyrics · line 3 of 4");
});

test("untimed lyrics: the header gives the kind and the lines", () => {
  const { header, redraw } = page(95.5, {
    step: "untimed",
    lyrics: untimedLyrics(),
    view: UNTIMED,
  });
  assert.equal(header(), "Untimed lyrics · 3 lines");
  redraw(150, true);
  assert.equal(header(), "Untimed lyrics · 3 lines");
});

test("before the lyrics arrive, the header is drawn empty", () => {
  const { root } = makeRoot();
  draw(root, "timed", "playing", { view: TIMED, positionSeconds: 5 });
  const header = root.querySelector(".lyrics-pane > .lyrics-header");
  assert.ok(header);
  assert.equal(header.textContent, "");
});

test("the header and the moving lyrics: the header outside the still window", () => {
  for (const [step, lyrics] of [
    ["timed", timedLyrics()],
    ["untimed", untimedLyrics()],
  ]) {
    const { root } = makeRoot();
    draw(root, step, "playing", { view: TIMED, positionSeconds: 5, lyrics });
    const pane = root.querySelector(".lyrics-pane");
    assert.deepEqual(
      [...pane.children].map((node) => node.className),
      ["lyrics-header", "lyrics-window"],
    );
    const window = pane.querySelector(".lyrics-window");
    assert.equal(window.children.length, 1);
    assert.ok(window.firstElementChild.classList.contains(`lyrics-${step}`));
  }
});
