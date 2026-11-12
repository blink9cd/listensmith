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
