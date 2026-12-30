// draw() display preferences (`pref-*` classes) and the persistent
// `.ambient-backdrop` layer across repeated draws and idle transitions.
// Split from test_render.mjs to stay within the file-length cap.
import assert from "node:assert/strict";
import test from "node:test";

import {
  loadRecent,
  loadViews,
  makeRoot,
  timedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";

const views = loadViews();
const recent = loadRecent();

/** Draw the idle view on `root` with a small wall answer. */
function drawIdle(root) {
  draw(root, "idle", "idle", {
    view: views.idle,
    positionSeconds: 0,
    wall: {
      recent: recent.few,
      grid: { cols: 2, rows: 2, size: 404 },
      nowMs: 0,
      sinceMs: 0,
    },
  });
}

test("display preferences toggle pref-* classes on root, defaulting to DEFAULT_DISPLAY_PREFS", () => {
  const { root } = makeRoot();
  const view = views["art-only"];
  // Omitted display uses defaults: adaptive, ambient, stats on; vinyl, karaoke, focus off.
  draw(root, "art", "playing", { view, positionSeconds: 0 });
  assert.equal(root.classList.contains("pref-adaptive"), true);
  assert.equal(root.classList.contains("pref-ambient"), true);
  assert.equal(root.classList.contains("pref-vinyl"), false);
  assert.equal(root.classList.contains("pref-karaoke"), false);
  assert.equal(root.classList.contains("pref-focus"), false);
  assert.equal(root.classList.contains("pref-stats"), true);
  // Explicit display toggles each class independently.
  draw(root, "art", "playing", {
    view,
    positionSeconds: 0,
    display: {
      adaptiveColor: false,
      ambientBackdrop: false,
      vinylSleeve: true,
      karaokeFill: true,
      focusLyrics: true,
      visualStats: false,
      mediaFilter: "both",
    },
  });
  assert.equal(root.classList.contains("pref-adaptive"), false);
  assert.equal(root.classList.contains("pref-ambient"), false);
  assert.equal(root.classList.contains("pref-vinyl"), true);
  assert.equal(root.classList.contains("pref-karaoke"), true);
  assert.equal(root.classList.contains("pref-focus"), true);
  assert.equal(root.classList.contains("pref-stats"), false);
});

test("toggling pref-karaoke and pref-focus preserves existing .tile and .lyrics-pane nodes", () => {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  const lyrics = timedLyrics();
  draw(root, "timed", "playing", { view, positionSeconds: 0, lyrics });
  const tilesBefore = [...root.querySelectorAll(".tile")];
  const paneBefore = root.querySelector(".lyrics-pane");
  assert.ok(tilesBefore.length > 0);
  assert.ok(paneBefore);
  assert.equal(root.classList.contains("pref-karaoke"), false);
  assert.equal(root.classList.contains("pref-focus"), false);

  draw(root, "timed", "playing", {
    view,
    positionSeconds: 1,
    lyrics,
    display: {
      adaptiveColor: true,
      ambientBackdrop: true,
      vinylSleeve: false,
      karaokeFill: true,
      focusLyrics: true,
      visualStats: true,
      mediaFilter: "both",
    },
  });
  assert.equal(root.classList.contains("pref-karaoke"), true);
  assert.equal(root.classList.contains("pref-focus"), true);
  assert.deepEqual([...root.querySelectorAll(".tile")], tilesBefore);
  assert.equal(root.querySelector(".lyrics-pane"), paneBefore);
});

test("ambient backdrop mounts once as first child and persists across draws and idle transitions", () => {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  draw(root, "timed", "playing", {
    view,
    positionSeconds: 0,
    lyrics: timedLyrics(),
  });
  const backdrop = root.firstElementChild;
  assert.ok(backdrop);
  assert.ok(backdrop.classList.contains("ambient-backdrop"));
  assert.equal(backdrop.getAttribute("aria-hidden"), "true");
  assert.equal(backdrop.querySelectorAll(".ambient-blob").length, 3);
  assert.equal(root.querySelectorAll(".ambient-backdrop").length, 1);
  // Repeated draw keeps the exact same node as first child.
  draw(root, "timed", "playing", {
    view,
    positionSeconds: 10,
    lyrics: timedLyrics(),
  });
  assert.equal(root.firstElementChild, backdrop);
  assert.equal(root.querySelectorAll(".ambient-backdrop").length, 1);
  // Transition to idle and back to playing preserves the exact same backdrop.
  drawIdle(root);
  assert.equal(root.firstElementChild, backdrop);
  assert.equal(root.querySelectorAll(".ambient-backdrop").length, 1);
  assert.ok(root.querySelector(".wall"));
  draw(root, "timed", "playing", {
    view,
    positionSeconds: 12,
    lyrics: timedLyrics(),
  });
  assert.equal(root.firstElementChild, backdrop);
  assert.equal(root.querySelectorAll(".ambient-backdrop").length, 1);
});
