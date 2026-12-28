// The Cover view: the art, then the timer the lyrics pane used to carry,
// then the caption; each part rebuilt only for its own inputs, and the
// timer written only when its whole second changes.
import assert from "node:assert/strict";
import test from "node:test";

import { coverView, updateCover } from "./cover_view.js";
import {
  loadViews,
  makeRoot,
  text,
  watchMutations,
} from "./live_test_helpers.mjs";

const views = loadViews();
const TIMED = views["playing-timed"];

/** A cover view in a fresh document, brought to `seconds` of `view`. */
function cover(view = TIMED, seconds = 61.25, endMark = false) {
  const { dom, root } = makeRoot();
  const built = coverView(root.ownerDocument);
  root.append(built.node);
  updateCover(built, view, seconds, endMark);
  return { dom, root, built };
}

test("the art, then the timer, then the caption", () => {
  const { built } = cover();
  const node = built.node;
  assert.equal(node.tagName, "SECTION");
  assert.ok(node.classList.contains("art-pane"));
  assert.deepEqual(
    [...node.children].map((child) => child.className),
    ["art-stack", "caption"],
  );
  // The art and its timer share a stack, which sizes both from one side.
  assert.deepEqual(
    [...node.querySelector(".art-stack").children].map(
      (child) => child.className,
    ),
    ["art-frame has-art", "time-header"],
  );
  assert.equal(
    node.querySelector("img.art").getAttribute("src"),
    `/art/${TIMED.key}`,
  );
});

test("the timer reads elapsed, then the bar, then the total", () => {
  const { built } = cover();
  const header = built.node.querySelector(".time-header");
  assert.deepEqual(
    [...header.children].map((child) => child.className),
    ["time-elapsed", "time-bar", "time-total"],
  );
  assert.equal(text(header.querySelector(".time-elapsed")), "1:01");
  assert.equal(text(header.querySelector(".time-total")), "3:34");
});

test("the timer's accessible text still says elapsed and total", () => {
  const { built } = cover();
  const header = built.node.querySelector(".time-header");
  assert.equal(header.getAttribute("role"), "timer");
  assert.equal(header.getAttribute("aria-label"), "1:01 / 3:34");
  // The parts drawn are hidden from assistive tech, so it is read once.
  for (const child of header.children) {
    assert.equal(child.getAttribute("aria-hidden"), "true", child.className);
  }
});

test("the timer's bar fills with the share played", () => {
  const { built } = cover();
  const header = built.node.querySelector(".time-header");
  const fill = header.querySelector(".time-bar > .time-fill");
  assert.equal(Number(fill.style.getPropertyValue("--progress")), 61.25 / 214);
});

test("the timer is written only when the whole second changes", () => {
  const { dom, built } = cover();
  const changes = watchMutations(dom, built.node);
  updateCover(built, TIMED, 61.9, false);
  assert.deepEqual(changes.take(), []);
  updateCover(built, TIMED, 62.05, false);
  const changed = changes.take();
  assert.ok(changed.length > 0);
  // Only the timer changed: the art and the caption stayed put.
  const timer = built.node.querySelector(".time-header");
  assert.ok(changed.every((record) => timer.contains(record.target)));
  assert.equal(text(built.node.querySelector(".time-elapsed")), "1:02");
  assert.equal(
    built.node.querySelector(".time-header").getAttribute("aria-label"),
    "1:02 / 3:34",
  );
});

test("a tick within the same track leaves the total untouched", () => {
  const { dom, built } = cover();
  const total = built.node.querySelector(".time-total");
  const changes = watchMutations(dom, built.node);
  updateCover(built, TIMED, 62.05, false);
  const changed = changes.take();
  assert.ok(changed.length > 0);
  assert.ok(changed.every((record) => !total.contains(record.target)));
  assert.equal(text(total), "3:34");
});

test("a new track of the same knownness rewrites the total", () => {
  const { built } = cover();
  const track = { ...TIMED.track, duration_seconds: 125 };
  updateCover(built, { ...TIMED, track }, 70, false);
  assert.equal(text(built.node.querySelector(".time-total")), "2:05");
  assert.equal(
    built.node.querySelector(".time-header").getAttribute("aria-label"),
    "1:10 / 2:05",
  );
});

test("with no duration the timer shows elapsed alone, and no bar", () => {
  const track = { ...TIMED.track, duration_seconds: undefined };
  const { built } = cover({ ...TIMED, track }, 95.5);
  const header = built.node.querySelector(".time-header");
  assert.deepEqual(
    [...header.children].map((child) => child.className),
    ["time-elapsed"],
  );
  assert.equal(text(header.querySelector(".time-elapsed")), "1:35");
  assert.equal(header.getAttribute("aria-label"), "1:35");
});

test("a duration becoming known rebuilds the timer alone, in its place", () => {
  const track = { ...TIMED.track, duration_seconds: undefined };
  const { built } = cover({ ...TIMED, track }, 5);
  const img = built.node.querySelector("img.art");
  const caption = built.node.querySelector(".caption");
  updateCover(built, TIMED, 5, false);
  assert.equal(built.node.querySelector("img.art"), img);
  assert.equal(built.node.querySelector(".caption"), caption);
  assert.equal(
    built.node.querySelector(".art-stack").children[1].className,
    "time-header",
  );
  assert.equal(text(built.node.querySelector(".time-elapsed")), "0:05");
  assert.equal(text(built.node.querySelector(".time-total")), "3:34");
  assert.ok(built.node.querySelector(".time-fill"));
});

test("the caption carries the end mark when asked, and is rebuilt for it", () => {
  const { built } = cover(TIMED, 10, false);
  const img = built.node.querySelector("img.art");
  assert.equal(built.node.querySelector(".caption-end"), null);
  updateCover(built, TIMED, 10, true);
  assert.ok(built.node.querySelector(".caption .caption-end svg.barline"));
  assert.equal(built.node.querySelector("img.art"), img);
});

test("a failed image leaves the placeholder, and a new cover for its key asks no more", () => {
  const view = { ...TIMED, key: "k_coverfail01" };
  const { dom, built } = cover(view);
  built.node
    .querySelector("img.art")
    .dispatchEvent(new dom.window.Event("error"));
  assert.ok(built.node.querySelector(".art-placeholder"));
  const again = cover(view).built;
  assert.equal(again.node.querySelector("img.art"), null);
  assert.ok(again.node.querySelector(".art-placeholder"));
});

test("art-frame marks has-art and mounts a vinyl sleeve before the cover image", () => {
  const { built } = cover(TIMED);
  const frame = built.node.querySelector(".art-frame");
  assert.ok(frame.classList.contains("has-art"));
  const vinyl = frame.querySelector(".art-vinyl");
  assert.ok(vinyl);
  assert.equal(vinyl.getAttribute("aria-hidden"), "true");
  assert.ok(vinyl.querySelector(".art-vinyl-spin"));
  const label = vinyl.querySelector("img.art-vinyl-label");
  assert.ok(label);
  assert.equal(label.getAttribute("alt"), "");
  assert.equal(label.getAttribute("src"), `/art/${TIMED.key}`);
  assert.equal(frame.firstElementChild, vinyl);
  assert.equal(frame.lastElementChild, frame.querySelector("img.art"));
});

test("cover image error removes has-art and vinyl along with swapping to placeholder", () => {
  const view = { ...TIMED, key: "k_vinylfail01" };
  const { dom, built } = cover(view);
  const frame = built.node.querySelector(".art-frame");
  assert.ok(frame.classList.contains("has-art"));
  assert.ok(frame.querySelector(".art-vinyl"));
  frame.querySelector("img.art").dispatchEvent(new dom.window.Event("error"));
  assert.equal(frame.classList.contains("has-art"), false);
  assert.equal(frame.querySelector(".art-vinyl"), null);
  assert.equal(frame.querySelector("img.art"), null);
  assert.ok(frame.querySelector(".art-placeholder"));
});

test("when view.art is false, art-frame has neither has-art nor art-vinyl", () => {
  const view = { ...TIMED, art: false };
  const { built } = cover(view);
  const frame = built.node.querySelector(".art-frame");
  assert.equal(frame.classList.contains("has-art"), false);
  assert.equal(frame.querySelector(".art-vinyl"), null);
  assert.ok(frame.querySelector(".art-placeholder"));
});
