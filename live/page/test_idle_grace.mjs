// The idle grace: an idle view arriving while a track is shown holds that
// track still for IDLE_GRACE_MS before the page goes idle.
import assert from "node:assert/strict";
import test from "node:test";

import {
  IDLE_GRACE_MS,
  expireGrace,
  initialShown,
  receiveView,
} from "./idle_grace.js";
import { loadViews } from "./live_test_helpers.mjs";

const views = loadViews();
const IDLE = views.idle;

test("the grace is five seconds", () => {
  assert.equal(IDLE_GRACE_MS, 5000);
});

test("the page starts idle with no grace pending", () => {
  assert.deepEqual(initialShown(10), {
    view: { state: "idle" },
    arrivedMs: 10,
    graceUntilMs: null,
  });
});

test("a non-idle view is shown at once", () => {
  const shown = receiveView(initialShown(0), views["playing-timed"], 100);
  assert.deepEqual(shown, {
    view: views["playing-timed"],
    arrivedMs: 100,
    graceUntilMs: null,
  });
});

test("an idle view while idle stays idle, with no grace", () => {
  const shown = receiveView(initialShown(0), IDLE, 100);
  assert.deepEqual(shown, { view: IDLE, arrivedMs: 100, graceUntilMs: null });
});

test("idle while playing holds the track still, paused where it reached", () => {
  const playing = receiveView(initialShown(0), views["playing-timed"], 1000);
  const held = receiveView(playing, IDLE, 3000);
  assert.equal(held.graceUntilMs, 3000 + IDLE_GRACE_MS);
  assert.equal(held.arrivedMs, 3000);
  assert.equal(held.view.state, "paused");
  assert.equal(held.view.key, views["playing-timed"].key);
  // 61.25 s plus the two seconds played since the event arrived.
  assert.equal(held.view.position_seconds, 63.25);
});

test("idle while paused or stale keeps that state through the grace", () => {
  for (const name of ["paused-untimed", "stale"]) {
    const shown = receiveView(initialShown(0), views[name], 0);
    const held = receiveView(shown, IDLE, 500);
    assert.equal(held.view.state, views[name].state, name);
    assert.equal(held.view.position_seconds, views[name].position_seconds);
  }
});

test("a view with no track counts as idle", () => {
  const playing = receiveView(initialShown(0), views["art-only"], 0);
  const held = receiveView(playing, { state: "playing" }, 10);
  assert.equal(held.view.key, views["art-only"].key);
  assert.notEqual(held.graceUntilMs, null);
});

test("a second idle view during the grace does not extend it", () => {
  const playing = receiveView(initialShown(0), views["playing-timed"], 0);
  const held = receiveView(playing, IDLE, 1000);
  assert.equal(receiveView(held, IDLE, 3000), held);
});

test("a non-idle view within the grace replaces the held track", () => {
  const playing = receiveView(initialShown(0), views["playing-timed"], 0);
  const held = receiveView(playing, IDLE, 1000);
  assert.deepEqual(receiveView(held, views["art-only"], 2000), {
    view: views["art-only"],
    arrivedMs: 2000,
    graceUntilMs: null,
  });
});

test("the grace expires to idle, and not a moment before", () => {
  const playing = receiveView(initialShown(0), views["playing-timed"], 0);
  const held = receiveView(playing, IDLE, 1000);
  assert.equal(expireGrace(held, 1000 + IDLE_GRACE_MS - 1), held);
  assert.deepEqual(expireGrace(held, 1000 + IDLE_GRACE_MS), {
    view: { state: "idle" },
    arrivedMs: 1000 + IDLE_GRACE_MS,
    graceUntilMs: null,
  });
});

test("with no grace pending, expiry changes nothing", () => {
  const shown = receiveView(initialShown(0), views["playing-timed"], 0);
  assert.equal(expireGrace(shown, 99999), shown);
});
