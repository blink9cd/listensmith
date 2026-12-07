// The timed list's marks under a fake layout: the gap mark for a wordless
// line mid-song, the intro mark for one before the first sung line, and the
// timing both keep, current at their line's start and moved to the anchor.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeLayout,
  loadViews,
  makeRoot,
  shiftOf,
  text,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";

const TIMED = loadViews()["playing-timed"];

/** Invented timed lyrics with a wordless line at 30 s, drawn at `seconds`. */
function gapPage(seconds, gap) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lines = [
    { ms: 12000, text: "Lanterns low" },
    { ms: 30000, ...gap },
    { ms: 60000, text: "Noon light on the water" },
  ];
  // One document for every redraw, as the page holds one per fetch.
  const lyrics = { kind: "timed", lines };
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
    });
  redraw(seconds);
  const items = root.querySelectorAll(".lyrics-timed > li");
  // Item 0 is the intro mark, since the first line starts at 12 s.
  return { root, redraw, gapItem: items[2] };
}

test("a wordless line mid-song draws the gap mark, a dim row of three notes", () => {
  for (const gap of [{ text: "" }, { text: "   " }, { text: " ", words: [] }]) {
    const { gapItem } = gapPage(20, gap);
    assert.ok(gapItem.classList.contains("line"));
    assert.ok(gapItem.classList.contains("gap-mark"));
    assert.equal(gapItem.textContent, "♪ ♪ ♪");
    assert.equal(gapItem.getAttribute("aria-hidden"), "true");
    assert.equal(gapItem.querySelector(".word"), null);
    assert.ok(!gapItem.classList.contains("is-current"));
  }
});

test("a line stamped only with blank words is wordless too", () => {
  const words = [
    { ms: 30000, text: "" },
    { ms: 30500, text: "  " },
  ];
  const { gapItem } = gapPage(20, { text: "", words });
  assert.ok(gapItem.classList.contains("gap-mark"));
  assert.equal(gapItem.textContent, "♪ ♪ ♪");
  assert.equal(gapItem.querySelector(".word"), null);
});

test("the gap mark keeps its timing: current at its start, at the anchor", () => {
  const words = [{ ms: 30000, text: " " }];
  const { root, redraw, gapItem } = gapPage(29, { text: "", words });
  assert.equal(text(root.querySelector(".is-current")), "Lanterns low");
  redraw(31);
  assert.equal(root.querySelector(".is-current"), gapItem);
  assert.equal(root.querySelector(".is-current-word"), null);
  // Item 2's center is at 100 px: shifted down 100 px to the anchor.
  assert.equal(shiftOf(root), "100px");
  redraw(60);
  assert.equal(
    text(root.querySelector(".is-current")),
    "Noon light on the water",
  );
});

/** Invented timed lyrics opening with `opening` wordless lines, drawn at `seconds`. */
function introPage(seconds, opening) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lines = [
    ...opening,
    { ms: 12000, text: "Lanterns low" },
    { ms: 30000, text: "" },
  ];
  // One document for every redraw, as the page holds one per fetch.
  const lyrics = { kind: "timed", lines };
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
    });
  redraw(seconds);
  return { root, redraw, items: root.querySelectorAll(".lyrics-timed > li") };
}

test("a wordless line before the first sung line draws the intro mark, one note", () => {
  const { items } = introPage(1, [{ ms: 0, text: "" }]);
  const intro = items[0];
  assert.ok(intro.classList.contains("line"));
  assert.ok(intro.classList.contains("intro-mark"));
  assert.ok(!intro.classList.contains("gap-mark"));
  assert.equal(intro.textContent, "♪");
  assert.equal(intro.getAttribute("aria-hidden"), "true");
  // The wordless line after a sung one is a gap mark, not the intro.
  assert.ok(items[2].classList.contains("gap-mark"));
  assert.ok(!items[2].classList.contains("intro-mark"));
});

test("with no sung line at all, a wordless line is a gap mark, not the intro", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 1,
    lyrics: { kind: "timed", lines: [{ ms: 0, text: "" }] },
  });
  const first = root.querySelector(".lyrics-timed > li");
  assert.ok(first.classList.contains("gap-mark"));
  assert.ok(!first.classList.contains("intro-mark"));
});

test("the intro mark keeps its timing: current at its start, at the anchor", () => {
  const { root, redraw, items } = introPage(1, [{ ms: 0, text: "" }]);
  assert.equal(root.querySelector(".is-current"), items[0]);
  // Item 0's center is at 20 px: shifted down 180 px to the anchor.
  assert.equal(shiftOf(root), "180px");
  redraw(13);
  assert.equal(text(root.querySelector(".is-current")), "Lanterns low");
});

test("a line with words keeps them, whatever its own text", () => {
  const words = [{ ms: 30000, text: "Harbor" }];
  const { gapItem } = gapPage(20, { text: "", words });
  assert.ok(!gapItem.classList.contains("gap-mark"));
  assert.equal(text(gapItem), "Harbor");
});

test("a late first line gets the intro mark at 0:00, before it", () => {
  const { root, items } = introPage(1, []);
  assert.ok(items[0].classList.contains("intro-mark"));
  assert.equal(text(items[1]), "Lanterns low");
  assert.equal(root.querySelector(".is-current"), items[0]);
});

test("every wordless line before the first sung one folds into one intro mark", () => {
  const opening = [
    { ms: 0, text: "" },
    { ms: 5000, text: " ", words: [{ ms: 5000, text: " " }] },
  ];
  const { root, redraw, items } = introPage(1, opening);
  assert.equal(root.querySelectorAll(".intro-mark").length, 1);
  assert.equal(text(items[1]), "Lanterns low");
  redraw(6);
  assert.equal(root.querySelector(".is-current"), items[0]);
});

test("a song sung from 0:00 has no intro mark", () => {
  const { root } = introPage(1, [{ ms: 0, text: "Sung at once" }]);
  assert.equal(root.querySelector(".intro-mark"), null);
  assert.equal(text(root.querySelector(".is-current")), "Sung at once");
});
