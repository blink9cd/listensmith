// The Wake Lock policy: by default only while playing or paused, always with
// ?awake=always.
import assert from "node:assert/strict";
import test from "node:test";

import { wakeMode, wantsWakeLock } from "./awake.js";

test("the mode is always only when the URL asks for it", () => {
  assert.equal(wakeMode("?awake=always"), "always");
  assert.equal(wakeMode("?x=1&awake=always"), "always");
  assert.equal(wakeMode(""), "shown");
  assert.equal(wakeMode("?awake=never"), "shown");
});

test("by default the lock is wanted only while playing or paused", () => {
  assert.equal(wantsWakeLock("shown", "playing"), true);
  assert.equal(wantsWakeLock("shown", "paused"), true);
  assert.equal(wantsWakeLock("shown", "stale"), false);
  assert.equal(wantsWakeLock("shown", "idle"), false);
});

test("in always mode the lock is wanted whatever is shown", () => {
  for (const state of ["playing", "paused", "stale", "idle"]) {
    assert.equal(wantsWakeLock("always", state), true, state);
  }
});
