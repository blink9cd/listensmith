// The browser's own copy of the setup: read and checked at
// start, written on each change, the retired swaps key removed, and every call
// caught, so a browser that refuses storage still draws a setup.
import assert from "node:assert/strict";
import test from "node:test";

import {
  CELLS_KEY,
  SWAPS_KEY,
  browserStorage,
  forgetSwaps,
  readCells,
  writeCells,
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
