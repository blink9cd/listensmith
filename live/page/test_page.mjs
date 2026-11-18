// index.html and live.css: the static file:// line, the served paths the
// relay answers, no inline script or style (the relay's CSP forbids both),
// and clamp() sizes so a smaller screen keeps the layout.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { JSDOM } from "jsdom";

import { LIVE_DIR } from "./live_test_helpers.mjs";

const HTML = readFileSync(join(LIVE_DIR, "index.html"), "utf8");
const CSS = readFileSync(join(LIVE_DIR, "live.css"), "utf8");
const doc = new JSDOM(HTML).window.document;

test("opened from a file, the page says exactly where it works", () => {
  const note = doc.getElementById("served-note");
  assert.equal(
    note.textContent.trim(),
    "This page only works when served by listensmith relay",
  );
  assert.equal(note.hidden, false);
});

test("the root is the split layout's main element", () => {
  const main = doc.querySelector("main#live");
  assert.ok(main.classList.contains("layout-split"));
});

test("the page loads its two files from the relay's /live/ routes", () => {
  const link = doc.querySelector('link[rel="stylesheet"]');
  assert.equal(link.getAttribute("href"), "/live/live.css");
  const scripts = doc.querySelectorAll("script");
  assert.equal(scripts.length, 1);
  assert.equal(scripts[0].getAttribute("type"), "module");
  assert.equal(scripts[0].getAttribute("src"), "/live/page/main.js");
});

test("nothing inline: no script body, no style element or attribute", () => {
  assert.equal(doc.querySelector("script").textContent, "");
  assert.equal(doc.querySelector("style"), null);
  assert.equal(doc.querySelector("[style]"), null);
});

test("the stylesheet sizes text with clamp()", () => {
  assert.match(CSS, /font-size:\s*clamp\(/);
  assert.match(CSS, /\.layout-split\b/);
});

test("the end mark sits left, like the lines, not centered", () => {
  const rule = CSS.match(/\.end-mark\s*\{([^}]*)\}/);
  assert.ok(rule);
  assert.doesNotMatch(rule[1], /text-align/);
});

test("the wall has one look: no ?wall= parameter is read", () => {
  // A URL with ?wall=drift or ?wall=swap draws the page as no parameter
  // does: main.js asks the query only for ?awake=, and the stylesheet has
  // no per-mode wall rule.
  const main = readFileSync(join(LIVE_DIR, "page", "main.js"), "utf8");
  assert.doesNotMatch(main, /wallMode|["']wall["']/);
  assert.doesNotMatch(CSS, /\.wall-(drift|swap)\b/);
  const drift = CSS.match(/\.wall-grid\s*\{([^}]*)\}/);
  assert.match(drift[1], /animation:\s*wall-drift/);
});

test("the wall's tiles are fixed squares in centered, wrapping rows", () => {
  const grid = CSS.match(/\.wall-grid\s*\{([^}]*)\}/)[1];
  assert.match(grid, /flex-wrap:\s*wrap/);
  assert.match(grid, /justify-content:\s*center/);
  assert.match(grid, /align-content:\s*center/);
  assert.doesNotMatch(grid, /grid-template/);
  const tile = CSS.match(/\.wall-tile\s*\{([^}]*)\}/)[1];
  assert.match(tile, /width:\s*var\(--wall-tile\)/);
  assert.match(tile, /height:\s*var\(--wall-tile\)/);
});
