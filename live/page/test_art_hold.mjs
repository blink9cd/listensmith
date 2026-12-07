// The cover's slot: the first cover is placed at once, and a new one waits
// off the page until its image has decoded (or the hold's time limit
// passes), so a track change never leaves the art empty for a frame.
import assert from "node:assert/strict";
import test from "node:test";

import { ART_HOLD_MS, artSlot, dropPendingArt, placeArt } from "./art_hold.js";
import { makeRoot } from "./live_test_helpers.mjs";

/**
 * A promise and the hands that settle it.
 * @returns {{ promise: Promise<void>, resolve: () => void, reject: (e: Error) => void }}
 */
function deferred() {
  let resolve = () => {};
  let reject = () => {};
  const promise = new Promise((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

/** Let settled promises run their handlers. */
const settle = () => new Promise((done) => setImmediate(done));

/**
 * A root whose images decode only when a test says so: each image's
 * decode() hands back the next promise in `decodes`, keyed by its src.
 */
function stage() {
  const { dom, root } = makeRoot();
  const doc = root.ownerDocument;
  /** @type {Map<string, ReturnType<typeof deferred>>} */
  const decodes = new Map();
  dom.window.HTMLImageElement.prototype.decode = function decode() {
    const hold = deferred();
    decodes.set(this.getAttribute("src"), hold);
    return hold.promise;
  };
  /** @type {{ ms: number, run: () => void, canceled: boolean }[]} */
  const timers = [];
  const after = (ms, run) => {
    const timer = { ms, run, canceled: false };
    timers.push(timer);
    return () => {
      timer.canceled = true;
    };
  };
  const tail = doc.createElement("div");
  tail.className = "after-art";
  root.append(tail);
  /** A frame holding one image of `src`. */
  const frame = (src) => () => {
    const node = doc.createElement("div");
    node.className = "art-frame";
    const img = doc.createElement("img");
    img.setAttribute("src", src);
    node.append(img);
    return node;
  };
  const shownSrc = () =>
    [...root.querySelectorAll("img")].map((img) => img.getAttribute("src"));
  return { dom, root, doc, decodes, timers, after, frame, shownSrc, tail };
}

test("the first cover is placed at once: there is none to hold", () => {
  const { root, after, frame, shownSrc, timers } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  assert.deepEqual(shownSrc(), ["/art/a"]);
  assert.equal(slot.pending, null);
  assert.equal(timers.length, 0);
});

test("a new cover waits off the page until its image decodes, then takes the old one's place", async () => {
  const { root, after, frame, shownSrc, decodes, tail } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  root.prepend(slot.shown.node);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  // Still the old cover: the new one is built but not on the page.
  assert.deepEqual(shownSrc(), ["/art/a"]);
  assert.ok(slot.pending);
  assert.equal(slot.pending.built.node.isConnected, false);
  decodes.get("/art/b").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/b"]);
  // In the old cover's place, ahead of what followed it.
  assert.equal(slot.shown.node.nextElementSibling, tail);
  assert.equal(slot.pending, null);
});

test("each frame while a cover waits builds nothing more", () => {
  const { root, after, frame, timers } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  const waiting = slot.pending;
  let built = 0;
  placeArt(
    root,
    slot,
    ["b", true],
    () => {
      built += 1;
      return frame("/art/b")();
    },
    after,
  );
  assert.equal(built, 0);
  assert.equal(slot.pending, waiting);
  assert.equal(timers.length, 1);
});

test("a cover slow to decode is shown once the hold's limit passes", async () => {
  const { root, after, frame, shownSrc, timers, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, ART_HOLD_MS);
  timers[0].run();
  assert.deepEqual(shownSrc(), ["/art/b"]);
  // Its decode settling later changes nothing.
  decodes.get("/art/b").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/b"]);
});

test("decoded in time, the cover cancels the hold's limit", async () => {
  const { root, after, frame, timers, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  decodes.get("/art/b").resolve();
  await settle();
  assert.equal(timers[0].canceled, true);
});

test("a third cover before the second shows drops the second", async () => {
  const { root, after, frame, shownSrc, timers, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  placeArt(root, slot, ["c", true], frame("/art/c"), after);
  assert.equal(timers[0].canceled, true);
  // The dropped cover decoding late, or its limit firing, shows nothing.
  decodes.get("/art/b").resolve();
  timers[0].run();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/a"]);
  decodes.get("/art/c").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/c"]);
});

test("back to the cover still shown, the waiting one is dropped", async () => {
  const { root, after, frame, shownSrc, timers, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  const shown = slot.shown.node;
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  assert.equal(slot.pending, null);
  assert.equal(timers[0].canceled, true);
  assert.equal(slot.shown.node, shown);
  decodes.get("/art/b").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/a"]);
});

test("a cover whose decode fails is shown anyway, as its frame now holds it", async () => {
  // artFrame swaps a failed image for the placeholder; the frame is shown
  // rather than held for the limit.
  const { root, after, frame, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  const waiting = slot.pending.built.node;
  decodes.get("/art/b").reject(new Error("EncodingError"));
  await settle();
  assert.equal(slot.shown.node, waiting);
  assert.ok(waiting.isConnected);
});

test("a frame with no image, the placeholder, is shown at once", () => {
  const { root, doc, after, frame, timers } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", false], () => doc.createElement("div"), after);
  assert.equal(slot.pending, null);
  assert.equal(root.querySelector("img"), null);
  assert.equal(timers.length, 0);
});

test("where images cannot decode() ahead, a new cover is shown at once", () => {
  const { dom, root, after, frame, shownSrc } = stage();
  delete dom.window.HTMLImageElement.prototype.decode;
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  assert.deepEqual(shownSrc(), ["/art/b"]);
});

test("with no timer to hand, a new cover waits for its decode alone", async () => {
  const { root, frame, shownSrc, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"));
  placeArt(root, slot, ["b", true], frame("/art/b"));
  assert.deepEqual(shownSrc(), ["/art/a"]);
  decodes.get("/art/b").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/b"]);
});

test("taking the view down drops a waiting cover and its limit", async () => {
  const { root, after, frame, shownSrc, timers, decodes } = stage();
  const slot = artSlot();
  placeArt(root, slot, ["a", true], frame("/art/a"), after);
  placeArt(root, slot, ["b", true], frame("/art/b"), after);
  dropPendingArt(slot);
  assert.equal(slot.pending, null);
  assert.equal(timers[0].canceled, true);
  decodes.get("/art/b").resolve();
  await settle();
  assert.deepEqual(shownSrc(), ["/art/a"]);
  // Nothing waiting: dropping again is harmless.
  dropPendingArt(slot);
});
