// The browser's own copy of the setup: read and checked at
// start, written on each change, the retired swaps key removed, and every call
// caught, so a browser that refuses storage still draws a setup.
import assert from "node:assert/strict";
import test from "node:test";

import {
  CELLS_KEY,
  DEFAULT_DISPLAY_PREFS,
  DISPLAY_KEY,
  SWAPS_KEY,
  browserStorage,
  forgetSwaps,
  readCells,
  readDisplayPrefs,
  writeCells,
  writeDisplayPrefs,
} from "./setup_store.js";
import { memoryStorage, refusingStorage } from "./live_test_helpers.mjs";

test("the keys: the setup's, and the retired swaps key", () => {
  assert.equal(CELLS_KEY, "listensmith.live.cells");
  assert.equal(SWAPS_KEY, "listensmith.live.swaps");
});

test("readCells reads a stored setup as a JSON list", () => {
  const storage = memoryStorage({ [CELLS_KEY]: '["wall","status"]' });
  assert.deepEqual(readCells(storage), ["wall", "status"]);
});

test("readCells refuses what is not a setup, or cannot be read", () => {
  for (const stored of [
    "[]",
    '["cover","cover"]',
    '["kitchen"]',
    '{"cover":1}',
    "null",
    "not json",
  ]) {
    assert.equal(readCells(memoryStorage({ [CELLS_KEY]: stored })), null);
  }
  assert.equal(readCells(memoryStorage()), null);
  assert.equal(readCells(refusingStorage()), null);
  assert.equal(readCells(null), null);
});

test("writeCells stores the JSON list, and says whether it took", () => {
  const storage = memoryStorage();
  assert.equal(writeCells(storage, ["album", "song"]), true);
  assert.equal(storage.items.get(CELLS_KEY), '["album","song"]');
  assert.equal(writeCells(refusingStorage(), ["album"]), false);
  assert.equal(writeCells(null, ["album"]), false);
});

test("forgetSwaps removes the swaps key, and nothing else", () => {
  const storage = memoryStorage({ [SWAPS_KEY]: "{}", [CELLS_KEY]: "[]" });
  forgetSwaps(storage);
  assert.deepEqual([...storage.items.keys()], [CELLS_KEY]);
  // Refused, or no storage at all, it does nothing and throws nothing.
  forgetSwaps(refusingStorage());
  forgetSwaps(null);
});

test("browserStorage is the window's, or null when the browser refuses it", () => {
  const storage = memoryStorage();
  assert.equal(browserStorage({ localStorage: storage }), storage);
  const locked = {
    get localStorage() {
      throw new Error("SecurityError");
    },
  };
  assert.equal(browserStorage(locked), null);
});

test("display prefs key and frozen defaults", () => {
  assert.equal(DISPLAY_KEY, "listensmith.live.display");
  assert.deepEqual(DEFAULT_DISPLAY_PREFS, {
    adaptiveColor: true,
    ambientBackdrop: true,
    vinylSleeve: false,
    karaokeFill: false,
    focusLyrics: false,
    visualStats: true,
    mediaFilter: "both",
  });
  assert.equal(Object.isFrozen(DEFAULT_DISPLAY_PREFS), true);
});

test("readDisplayPrefs returns defaults when storage is null or empty", () => {
  assert.deepEqual(readDisplayPrefs(null), DEFAULT_DISPLAY_PREFS);
  assert.deepEqual(readDisplayPrefs(memoryStorage()), DEFAULT_DISPLAY_PREFS);
});

test("writeDisplayPrefs round-trips display preferences", () => {
  const storage = memoryStorage();
  const prefs = {
    adaptiveColor: false,
    ambientBackdrop: true,
    vinylSleeve: true,
    karaokeFill: true,
    focusLyrics: true,
    visualStats: true,
    mediaFilter: "podcasts",
  };
  assert.equal(writeDisplayPrefs(storage, prefs), true);
  assert.deepEqual(readDisplayPrefs(storage), prefs);

  const allOff = {
    adaptiveColor: false,
    ambientBackdrop: false,
    vinylSleeve: false,
    karaokeFill: false,
    focusLyrics: false,
    visualStats: false,
    mediaFilter: "music",
  };
  assert.equal(writeDisplayPrefs(storage, allOff), true);
  assert.deepEqual(readDisplayPrefs(storage), allOff);
});

test("readDisplayPrefs falls back per-field on corrupt, non-object, wrong-type, or unknown-key data", () => {
  for (const stored of ["{", "[]", "null", "42"]) {
    assert.deepEqual(
      readDisplayPrefs(memoryStorage({ [DISPLAY_KEY]: stored })),
      DEFAULT_DISPLAY_PREFS,
    );
  }
  assert.deepEqual(
    readDisplayPrefs(
      memoryStorage({
        [DISPLAY_KEY]:
          '{"adaptiveColor":"yes","vinylSleeve":1,"karaokeFill":"on","focusLyrics":0,"visualStats":"yes","mediaFilter":"radio"}',
      }),
    ),
    DEFAULT_DISPLAY_PREFS,
  );
  assert.deepEqual(
    readDisplayPrefs(
      memoryStorage({
        [DISPLAY_KEY]:
          '{"extra":true,"vinylSleeve":true,"karaokeFill":true,"focusLyrics":true,"mediaFilter":"both"}',
      }),
    ),
    {
      adaptiveColor: true,
      ambientBackdrop: true,
      vinylSleeve: true,
      karaokeFill: true,
      focusLyrics: true,
      visualStats: true,
      mediaFilter: "both",
    },
  );
});

test("display prefs storage calls catch refusals and null storage", () => {
  assert.deepEqual(readDisplayPrefs(refusingStorage()), DEFAULT_DISPLAY_PREFS);
  assert.equal(
    writeDisplayPrefs(refusingStorage(), DEFAULT_DISPLAY_PREFS),
    false,
  );
  assert.equal(writeDisplayPrefs(null, DEFAULT_DISPLAY_PREFS), false);
});
