// The fallback step for each fixture view.
import assert from "node:assert/strict";
import test from "node:test";

import { loadViews } from "./live_test_helpers.mjs";
import { fallbackStep } from "./steps.js";

const views = loadViews();

const EXPECTED = {
  "playing-timed": "timed",
  "paused-untimed": "untimed",
  "artist-panel": "artist",
  "art-only": "art",
  idle: "idle",
  stale: "timed",
};

test("every fixture view is covered by the table", () => {
  assert.deepEqual(Object.keys(views).sort(), Object.keys(EXPECTED).sort());
});

for (const [name, step] of Object.entries(EXPECTED)) {
  test(`${name} falls to ${step}`, () => {
    assert.equal(fallbackStep(views[name]), step);
  });
}

test("a non-idle state with no track is idle", () => {
  assert.equal(fallbackStep({ state: "playing" }), "idle");
});

test("untimed lyrics outrank the artist panel", () => {
  const view = { ...views["artist-panel"], lyrics: "untimed" };
  assert.equal(fallbackStep(view), "untimed");
});
