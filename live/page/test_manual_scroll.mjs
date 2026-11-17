// The manual scroll state machine: a drag or wheel adds an offset to a frozen
// automatic shift, clamped, and SNAP_BACK_MS after the last input it clears.
import assert from "node:assert/strict";
import test from "node:test";

import {
  DRAG_SLOP_PX,
  NOT_MANUAL,
  SNAP_BACK_MS,
  dragTo,
  pressAt,
  release,
  settle,
  shiftBounds,
  snapBackIn,
  shiftFor,
  wheel,
  wheelPixels,
} from "./manual_scroll.js";

const BOUNDS = shiftBounds(200, 1000); // anchor at 200 px, content 1000 px

test("the snap-back wait is four seconds", () => {
  assert.equal(SNAP_BACK_MS, 4000);
});

test("the bounds keep the content crossing the anchor", () => {
  assert.deepEqual(BOUNDS, { min: -800, max: 200 });
});

test("not manual, the shift is the automatic one", () => {
  assert.equal(shiftFor(NOT_MANUAL, -120), -120);
});

test("a drag freezes the automatic shift and follows the pointer", () => {
  let manual = pressAt(NOT_MANUAL, 300);
  manual = dragTo(manual, -100, 340, BOUNDS, 10);
  // The later automatic shift is ignored while manual.
  assert.equal(shiftFor(manual, -500), -60);
  manual = dragTo(manual, -500, 320, BOUNDS, 20);
  assert.equal(shiftFor(manual, -500), -80);
});

test("a press, or a move within the slop, freezes nothing", () => {
  const pressed = pressAt(NOT_MANUAL, 300);
  assert.equal(shiftFor(pressed, -100), -100);
  const nudged = dragTo(pressed, -100, 300 + DRAG_SLOP_PX - 1, BOUNDS, 5);
  assert.equal(nudged, pressed);
  const dragged = dragTo(nudged, -100, 300 + DRAG_SLOP_PX, BOUNDS, 6);
  assert.equal(shiftFor(dragged, -500), -100 + DRAG_SLOP_PX);
  // Once dragging, a move of a pixel follows at once.
  assert.equal(shiftFor(dragTo(dragged, 0, 307, BOUNDS, 7), 0), -93);
});

test("a second press keeps the shift frozen where the first left it", () => {
  let manual = dragTo(pressAt(NOT_MANUAL, 0), -100, 40, BOUNDS, 1);
  manual = release(manual, 2);
  manual = pressAt(manual, 10);
  assert.equal(shiftFor(manual, -400), -60);
});

test("a move with no pointer pressed changes nothing", () => {
  assert.equal(dragTo(NOT_MANUAL, 0, 50, BOUNDS, 0), NOT_MANUAL);
});

test("the shift is clamped at both ends", () => {
  let manual = pressAt(NOT_MANUAL, 0);
  manual = dragTo(manual, 0, 5000, BOUNDS, 1);
  assert.equal(shiftFor(manual, 0), 200);
  manual = dragTo(manual, 0, -5000, BOUNDS, 2);
  assert.equal(shiftFor(manual, 0), -800);
});

test("no snap-back while the pointer is still down", () => {
  const manual = dragTo(pressAt(NOT_MANUAL, 0), 0, 30, BOUNDS, 0);
  assert.equal(settle(manual, SNAP_BACK_MS * 10), manual);
  assert.equal(snapBackIn(manual, SNAP_BACK_MS * 10), null);
});

test("the snap-back clears the offset four seconds after the last input", () => {
  let manual = dragTo(pressAt(NOT_MANUAL, 0), 0, 30, BOUNDS, 0);
  manual = release(manual, 1000);
  assert.equal(settle(manual, 1000 + SNAP_BACK_MS - 1), manual);
  assert.equal(settle(manual, 1000 + SNAP_BACK_MS), NOT_MANUAL);
});

test("the snap-back is due in what is left of the wait, never below zero", () => {
  const manual = release(dragTo(pressAt(NOT_MANUAL, 0), 0, 30, BOUNDS, 0), 0);
  assert.equal(snapBackIn(manual, 0), SNAP_BACK_MS);
  assert.equal(snapBackIn(manual, SNAP_BACK_MS - 1), 1);
  assert.equal(snapBackIn(manual, SNAP_BACK_MS * 2), 0);
  assert.equal(snapBackIn(NOT_MANUAL, 0), null);
});

test("settling when not manual changes nothing", () => {
  assert.equal(settle(NOT_MANUAL, 99999), NOT_MANUAL);
});

test("a wheel adds to the offset, the wheel's down moving the text up", () => {
  let manual = wheel(NOT_MANUAL, -100, 40, BOUNDS, 0);
  assert.equal(shiftFor(manual, 0), -140);
  manual = wheel(manual, 0, -15, BOUNDS, 500);
  assert.equal(shiftFor(manual, 0), -125);
  // Each input restarts the wait.
  assert.equal(settle(manual, SNAP_BACK_MS), manual);
  assert.equal(settle(manual, 500 + SNAP_BACK_MS), NOT_MANUAL);
});

test("a wheel's delta is pixels, lines, or pages by its mode", () => {
  assert.equal(wheelPixels(12, 0, 600), 12);
  assert.equal(wheelPixels(3, 1, 600), 120);
  assert.equal(wheelPixels(-1, 2, 600), -600);
});
