// The live position: counted forward from the event's arrival on the page's
// own monotonic clock, at the event's rate, only while playing.
import assert from "node:assert/strict";
import test from "node:test";

import { loadViews } from "./live_test_helpers.mjs";
import { livePosition } from "./position.js";

const views = loadViews();

test("playing at rate 1 adds the elapsed seconds", () => {
  const view = views["playing-timed"];
  const got = livePosition(view, 1000, 3500, view.track.duration_seconds);
  assert.equal(got, 61.25 + 2.5);
});

test("playing at rate 1.5 adds the elapsed seconds times the rate", () => {
  const view = views["art-only"];
  assert.equal(view.rate, 1.5);
  const got = livePosition(view, 0, 2000, view.track.duration_seconds);
  assert.equal(got, 600.75 + 3);
});

test("a view with no rate counts at 1", () => {
  const view = { state: "playing", position_seconds: 10 };
  assert.equal(livePosition(view, 0, 1000, undefined), 11);
});

test("paused does not advance", () => {
  const view = views["paused-untimed"];
  const got = livePosition(view, 0, 60000, view.track.duration_seconds);
  assert.equal(got, 95.5);
});

test("stale does not advance either", () => {
  const view = views.stale;
  assert.equal(livePosition(view, 0, 9000, 214), 140);
});

test("the position is capped at the duration", () => {
  const view = views["playing-timed"];
  const got = livePosition(view, 0, 1_000_000, view.track.duration_seconds);
  assert.equal(got, 214);
});

test("no duration leaves the position uncapped", () => {
  const view = views["playing-timed"];
  assert.equal(livePosition(view, 0, 1_000_000, undefined), 61.25 + 1000);
});

test("idle, with no position, is 0", () => {
  assert.equal(livePosition(views.idle, 0, 5000, undefined), 0);
});

test("a clock that steps back never yields a negative position", () => {
  const view = { state: "playing", position_seconds: 1, rate: 1 };
  assert.equal(livePosition(view, 5000, 0, 100), 0);
});
