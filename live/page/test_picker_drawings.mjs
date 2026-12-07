// The picker's drawings of the layouts: each cell a rectangle
// where live.css puts its tile, on a wide screen and an upright one, so a
// layout button shows the layout as it would draw on this screen.
import assert from "node:assert/strict";
import test from "node:test";

import { makeRoot } from "./live_test_helpers.mjs";
import { cellRects, layoutDrawings } from "./picker_drawings.js";

const HALF = 0.5;

test("wide: One whole, Two side by side, Three a half and two quarters", () => {
  assert.deepEqual(cellRects("one", false), [[0, 0, 1, 1]]);
  assert.deepEqual(cellRects("two", false), [
    [0, 0, HALF, 1],
    [HALF, 0, HALF, 1],
  ]);
  assert.deepEqual(cellRects("three", false), [
    [0, 0, HALF, 1],
    [HALF, 0, HALF, HALF],
    [HALF, HALF, HALF, HALF],
  ]);
});

test("upright: Two stacked, Three a top half over two quarters", () => {
  assert.deepEqual(cellRects("one", true), [[0, 0, 1, 1]]);
  assert.deepEqual(cellRects("two", true), [
    [0, 0, 1, HALF],
    [0, HALF, 1, HALF],
  ]);
  assert.deepEqual(cellRects("three", true), [
    [0, 0, 1, HALF],
    [0, HALF, HALF, HALF],
    [HALF, HALF, HALF, HALF],
  ]);
});

test("Four is two by two either way, in reading order", () => {
  const grid = [
    [0, 0, HALF, HALF],
    [HALF, 0, HALF, HALF],
    [0, HALF, HALF, HALF],
    [HALF, HALF, HALF, HALF],
  ];
  assert.deepEqual(cellRects("four", false), grid);
  assert.deepEqual(cellRects("four", true), grid);
});

test("each layout draws twice, wide and upright, for the eye only", () => {
  const doc = makeRoot().dom.window.document;
  const [wide, tall] = layoutDrawings(doc, "three");
  assert.equal(wide.getAttribute("class"), "layout-drawing drawing-wide");
  assert.equal(tall.getAttribute("class"), "layout-drawing drawing-tall");
  assert.equal(wide.getAttribute("viewBox"), "0 0 32 20");
  assert.equal(tall.getAttribute("viewBox"), "0 0 20 32");
  for (const svg of [wide, tall]) {
    assert.equal(svg.namespaceURI, "http://www.w3.org/2000/svg");
    assert.equal(svg.getAttribute("aria-hidden"), "true");
    assert.equal(svg.querySelectorAll("rect").length, 3);
    assert.equal(svg.getAttribute("style"), null);
  }
});

test("a cell's rectangle is inset from its neighbors", () => {
  const doc = makeRoot().dom.window.document;
  const [wide] = layoutDrawings(doc, "two");
  const rects = [...wide.querySelectorAll("rect")].map((rect) =>
    ["x", "y", "width", "height"].map((name) =>
      Number(rect.getAttribute(name)),
    ),
  );
  assert.deepEqual(rects, [
    [1, 1, 14, 18],
    [17, 1, 14, 18],
  ]);
});
