// Tests for drag-to-scrub progress bar with floating timestamp pill (scrub.js).
import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";

import { attachScrub, scrubFraction } from "./scrub.js";

/**
 * Create a pointer-like event in jsdom (which omits global PointerEvent).
 * @param {JSDOM} dom
 * @param {string} type
 * @param {{ clientX?: number, pointerId?: number, button?: number }} [opts]
 * @returns {Event}
 */
function pointerEvent(dom, type, opts = {}) {
  const event = new dom.window.MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    clientX: opts.clientX ?? 0,
    button: opts.button ?? 0,
  });
  Object.defineProperty(event, "pointerId", { value: opts.pointerId ?? 1 });
  return event;
}

/**
 * Build a minimal DOM with a `.time-bar` and `.time-fill` inside `<main>`.
 * @param {{ left?: number, width?: number }} [rect]
 */
function makeBar(rect = { left: 100, width: 200 }) {
  const dom = new JSDOM(
    '<main><div class="time-header"><div class="time-bar"><div class="time-fill"></div></div></div></main>',
  );
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  const bar = /** @type {HTMLElement} */ (root.querySelector(".time-bar"));
  bar.getBoundingClientRect = () => /** @type {DOMRect} */ (rect);
  return { dom, root, bar };
}

test("scrubFraction clamps to 0..1 and returns null for non-positive width", () => {
  assert.equal(scrubFraction(150, { left: 100, width: 200 }), 0.25);
  assert.equal(scrubFraction(100, { left: 100, width: 200 }), 0);
  assert.equal(scrubFraction(300, { left: 100, width: 200 }), 1);
  assert.equal(scrubFraction(50, { left: 100, width: 200 }), 0);
  assert.equal(scrubFraction(500, { left: 100, width: 200 }), 1);
  assert.equal(scrubFraction(150, { left: 100, width: 0 }), null);
  assert.equal(scrubFraction(150, { left: 100, width: -10 }), null);
});

test("pointerdown, pointermove, and pointerup scrub with floating pill and seek once", () => {
  const { dom, root, bar } = makeBar({ left: 100, width: 200 });
  /** @type {number[]} */
  const captured = [];
  bar.setPointerCapture = (id) => {
    captured.push(id);
  };
  /** @type {number[]} */
  const seeks = [];
  const scrub = attachScrub(
    root,
    () => ({ track: { duration_seconds: 200 } }),
    (secs) => {
      seeks.push(secs);
    },
  );

  // pointerdown enters scrubbing state, mounts pill, sets --scrub-frac only, zero seeks
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, pointerId: 7 }),
  );
  assert.deepEqual(captured, [7]);
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "0.25");
  // Strict CSP: only the custom property is written to inline style.
  assert.equal(bar.getAttribute("style"), "--scrub-frac: 0.25;");
  const pill = bar.querySelector(".time-scrub-pill");
  assert.ok(pill);
  assert.equal(pill.textContent, "0:50");
  assert.equal(pill.getAttribute("style"), null);
  assert.deepEqual(seeks, []);

  // pointermove updates --scrub-frac and pill text without seeking
  bar.dispatchEvent(
    pointerEvent(dom, "pointermove", { clientX: 250, pointerId: 7 }),
  );
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "0.75");
  assert.equal(pill.textContent, "2:30");
  assert.deepEqual(seeks, []);

  // Moves from a different pointerId are ignored
  bar.dispatchEvent(
    pointerEvent(dom, "pointermove", { clientX: 100, pointerId: 99 }),
  );
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "0.75");
  assert.equal(pill.textContent, "2:30");

  // Second pointerdown while already scrubbing is ignored
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 100, pointerId: 99 }),
  );
  assert.equal(bar.querySelectorAll(".time-scrub-pill").length, 1);

  // pointerup from another pointerId is ignored
  bar.dispatchEvent(
    pointerEvent(dom, "pointerup", { clientX: 100, pointerId: 99 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  assert.deepEqual(seeks, []);

  // Matching pointerup cleans up and seeks once with final position
  bar.dispatchEvent(
    pointerEvent(dom, "pointerup", { clientX: 280, pointerId: 7 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "");
  assert.equal(bar.querySelector(".time-scrub-pill"), null);
  assert.deepEqual(seeks, [180]);

  // consumeClick returns true once for the trailing click, then false
  assert.equal(scrub.consumeClick(), true);
  assert.equal(scrub.consumeClick(), false);

  scrub.detach();
});

test("pointercancel cleans up without seeking and does not suppress later clicks", () => {
  const { dom, root, bar } = makeBar({ left: 100, width: 200 });
  /** @type {number[]} */
  const seeks = [];
  const scrub = attachScrub(
    root,
    () => ({ track: { duration_seconds: 120 } }),
    (secs) => {
      seeks.push(secs);
    },
  );

  // pointercancel when idle is a no-op
  bar.dispatchEvent(pointerEvent(dom, "pointercancel", { pointerId: 1 }));
  assert.deepEqual(seeks, []);

  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 200, pointerId: 3 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  assert.equal(bar.querySelector(".time-scrub-pill")?.textContent, "1:00");

  // Mismatched pointerId is ignored
  bar.dispatchEvent(pointerEvent(dom, "pointercancel", { pointerId: 8 }));
  assert.equal(bar.classList.contains("is-scrubbing"), true);

  // Matching pointercancel cleans up with zero seeks
  bar.dispatchEvent(pointerEvent(dom, "pointercancel", { pointerId: 3 }));
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "");
  assert.equal(bar.querySelector(".time-scrub-pill"), null);
  assert.deepEqual(seeks, []);
  assert.equal(scrub.consumeClick(), false);

  scrub.detach();
});

test("attachScrub guards invalid targets, buttons, durations, zero-width boxes, and detach", () => {
  const { dom, root, bar } = makeBar({ left: 100, width: 200 });
  /** @type {number[]} */
  const seeks = [];
  let duration = /** @type {number | undefined} */ (100);
  const scrub = attachScrub(
    root,
    () => ({ track: { duration_seconds: duration } }),
    (secs) => {
      seeks.push(secs);
    },
  );

  // pointermove and pointerup when not scrubbing are no-ops
  bar.dispatchEvent(pointerEvent(dom, "pointermove", { clientX: 150 }));
  bar.dispatchEvent(pointerEvent(dom, "pointerup", { clientX: 150 }));
  assert.deepEqual(seeks, []);

  // Non-primary button is ignored
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, button: 2 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);

  // Non-.time-bar element and non-element text node are ignored
  root.dispatchEvent(pointerEvent(dom, "pointerdown", { clientX: 150 }));
  const textNode = dom.window.document.createTextNode("text");
  root.append(textNode);
  textNode.dispatchEvent(pointerEvent(dom, "pointerdown", { clientX: 150 }));
  assert.equal(bar.classList.contains("is-scrubbing"), false);

  // Unknown or non-positive duration is ignored
  duration = undefined;
  bar.dispatchEvent(pointerEvent(dom, "pointerdown", { clientX: 150 }));
  duration = 0;
  bar.dispatchEvent(pointerEvent(dom, "pointerdown", { clientX: 150 }));
  assert.equal(bar.classList.contains("is-scrubbing"), false);

  // Zero-width rect on pointerdown is ignored
  duration = 100;
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 100, width: 0 });
  bar.dispatchEvent(pointerEvent(dom, "pointerdown", { clientX: 150 }));
  assert.equal(bar.classList.contains("is-scrubbing"), false);

  // Zero-width rect during pointermove keeps last fraction; on pointerup falls back to lastFrac
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 100, width: 200 });
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, pointerId: 5 }),
  );
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 100, width: 0 });
  bar.dispatchEvent(
    pointerEvent(dom, "pointermove", { clientX: 250, pointerId: 5 }),
  );
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "0.25");
  bar.dispatchEvent(
    pointerEvent(dom, "pointerup", { clientX: 250, pointerId: 5 }),
  );
  assert.deepEqual(seeks, [25]);

  // detach while actively scrubbing cleans up DOM and stops future events
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 100, width: 200 });
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 200, pointerId: 6 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  scrub.detach();
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(bar.querySelector(".time-scrub-pill"), null);
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 200, pointerId: 7 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);
});

test("Escape cancels an active scrub with zero seeks and releases capture", () => {
  const { dom, root, bar } = makeBar({ left: 100, width: 200 });
  const doc = dom.window.document;
  /** @type {number[]} */
  const released = [];
  bar.releasePointerCapture = (id) => {
    released.push(id);
  };
  /** @type {number[]} */
  const seeks = [];
  const scrub = attachScrub(
    root,
    () => ({ track: { duration_seconds: 120 } }),
    (secs) => {
      seeks.push(secs);
    },
  );

  // Escape when idle is a no-op
  doc.dispatchEvent(
    new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
  );
  assert.deepEqual(seeks, []);

  // Start a scrub, ignore non-Escape keys
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 200, pointerId: 4 }),
  );
  doc.dispatchEvent(
    new dom.window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);

  // Escape cancels cleanly, releases capture, emits zero seeks, does not suppress clicks
  doc.dispatchEvent(
    new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "");
  assert.equal(bar.querySelector(".time-scrub-pill"), null);
  assert.deepEqual(released, [4]);
  assert.deepEqual(seeks, []);
  assert.equal(scrub.consumeClick(), false);

  // Escape also works when releasePointerCapture is absent (jsdom default)
  delete (
    /** @type {{ releasePointerCapture?: unknown }} */ (bar)
      .releasePointerCapture
  );
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, pointerId: 5 }),
  );
  doc.dispatchEvent(
    new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.deepEqual(seeks, []);

  scrub.detach();
});

test("lostpointercapture and detached bar mid-drag recover cleanly with zero seeks", () => {
  const { dom, root, bar } = makeBar({ left: 100, width: 200 });
  /** @type {number[]} */
  const seeks = [];
  const scrub = attachScrub(
    root,
    () => ({ track: { duration_seconds: 200 } }),
    (secs) => {
      seeks.push(secs);
    },
  );

  // lostpointercapture cancels active scrub with zero seeks
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, pointerId: 11 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  bar.dispatchEvent(pointerEvent(dom, "lostpointercapture", { pointerId: 11 }));
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(bar.style.getPropertyValue("--scrub-frac"), "");
  assert.equal(bar.querySelector(".time-scrub-pill"), null);
  assert.deepEqual(seeks, []);

  // If the bar detaches mid-drag (e.g. track goes idle), a new bar can scrub immediately
  bar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 150, pointerId: 12 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  bar.remove();
  assert.equal(bar.isConnected, false);

  const nextBar = dom.window.document.createElement("div");
  nextBar.className = "time-bar";
  nextBar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 100, width: 200 });
  root.querySelector(".time-header")?.append(nextBar);

  nextBar.dispatchEvent(
    pointerEvent(dom, "pointerdown", { clientX: 250, pointerId: 13 }),
  );
  assert.equal(bar.classList.contains("is-scrubbing"), false);
  assert.equal(nextBar.classList.contains("is-scrubbing"), true);
  assert.equal(nextBar.querySelector(".time-scrub-pill")?.textContent, "2:30");
  nextBar.dispatchEvent(
    pointerEvent(dom, "pointerup", { clientX: 250, pointerId: 13 }),
  );
  assert.deepEqual(seeks, [150]);

  scrub.detach();
});
