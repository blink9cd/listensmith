// 12-month play sparkline: SVG element built via createElementNS with CSS
// classes only (no inline styles) for non-zero monthly arrays, and null
// when there are fewer than two points or no positive counts.
import assert from "node:assert/strict";
import test from "node:test";

import { makeRoot } from "./live_test_helpers.mjs";
import { createSparkline } from "./sparkline.js";

const SVG_NS = "http://www.w3.org/2000/svg";

test("returns null for fewer than two points or all non-positive counts", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  assert.equal(createSparkline(doc, []), null);
  assert.equal(createSparkline(doc, [5]), null);
  assert.equal(createSparkline(doc, [0, 0, 0]), null);
});

test("builds an accessible-hidden SVG sparkline with area and line polygons", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const svg = createSparkline(doc, [0, 4, 2, 8, 4]);
  assert.ok(svg);
  assert.equal(svg.namespaceURI, SVG_NS);
  assert.equal(svg.tagName.toLowerCase(), "svg");
  assert.equal(svg.getAttribute("class"), "facts-sparkline");
  assert.equal(svg.getAttribute("viewBox"), "0 0 120 28");
  assert.equal(svg.getAttribute("aria-hidden"), "true");
  assert.equal(svg.getAttribute("style"), null);

  const area = svg.querySelector("polygon.facts-sparkline-area");
  const line = svg.querySelector("polyline.facts-sparkline-line");
  assert.ok(area);
  assert.ok(line);
  assert.equal(area.namespaceURI, SVG_NS);
  assert.equal(line.namespaceURI, SVG_NS);
  assert.equal(area.getAttribute("style"), null);
  assert.equal(line.getAttribute("style"), null);

  const linePairs = line.getAttribute("points").trim().split(/\s+/);
  assert.equal(linePairs.length, 5);
  for (const pair of linePairs) {
    assert.match(pair, /^\d+(?:\.\d+)?,\d+(?:\.\d+)?$/);
  }
  const areaPairs = area.getAttribute("points").trim().split(/\s+/);
  assert.equal(areaPairs.length, 7);
  for (const pair of areaPairs) {
    assert.match(pair, /^\d+(?:\.\d+)?,\d+(?:\.\d+)?$/);
  }
});
