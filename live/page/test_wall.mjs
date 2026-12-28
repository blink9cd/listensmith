// wall.js: the cover wall's pure decisions, how many covers it shows, its
// grid, the drift's phase, the swaps, the keys each tile shows, its timer,
// and the caption's words.
import assert from "node:assert/strict";
import test from "node:test";

import { loadRecent } from "./live_test_helpers.mjs";
import * as wall from "./wall.js";
import {
  CAPTION_INTERVAL_MS,
  DRIFT_PERIOD_MS,
  SWAP_INTERVAL_MS,
  WALL_GAP_PX,
  WALL_SHOWN_MAX,
  agoText,
  driftAt,
  gridFor,
  lastPlayed,
  parseRecent,
  recentKeys,
  rowWidth,
  shownCount,
  swapAt,
  wallKeys,
  wallTickMs,
} from "./wall.js";

const recent = loadRecent();

// The screens the wall is laid out for: a wide desktop, an iPad turned
// both ways, and a phone held upright.
const SCREENS = [
  [2000, 900],
  [1180, 820],
  [820, 1180],
  [390, 844],
];

test("the wall has no modes: nothing reads a ?wall= parameter", () => {
  assert.equal("wallMode" in wall, false);
  assert.equal("MIN_TILE_PX" in wall, false);
  assert.equal("WALL_MAX_TILES" in wall, false);
});

test("the wall shows every album it has, up to twelve", () => {
  assert.equal(WALL_SHOWN_MAX, 12);
  assert.equal(shownCount(0), 0);
  assert.equal(shownCount(3), 3);
  assert.equal(shownCount(12), 12);
  assert.equal(shownCount(40), 12);
  assert.equal(shownCount(Number.NaN), 0);
  assert.equal(shownCount(-2), 0);
  assert.equal(shownCount(2.5), 2);
});

test("the grids: 6 by 2 wide, 4 by 3 on an iPad", () => {
  assert.deepEqual(gridFor(12, 2000, 900), { cols: 6, rows: 2, size: 327 });
  assert.deepEqual(gridFor(12, 1180, 820), { cols: 4, rows: 3, size: 267 });
  assert.deepEqual(gridFor(12, 820, 1180), { cols: 3, rows: 4, size: 267 });
  assert.deepEqual(gridFor(12, 390, 844), { cols: 2, rows: 6, size: 134 });
});

test("three albums are three big covers", () => {
  assert.deepEqual(gridFor(3, 2000, 900), { cols: 3, rows: 1, size: 660 });
  assert.deepEqual(gridFor(3, 1180, 820), { cols: 2, rows: 2, size: 404 });
  assert.deepEqual(gridFor(3, 820, 1180), { cols: 2, rows: 2, size: 404 });
  assert.deepEqual(gridFor(3, 390, 844), { cols: 1, rows: 3, size: 275 });
});

test("one album fills the screen's shorter side, less the gap", () => {
  assert.deepEqual(gridFor(1, 2000, 900), { cols: 1, rows: 1, size: 894 });
  assert.deepEqual(gridFor(1, 390, 844), { cols: 1, rows: 1, size: 384 });
});

test("no albums is no grid", () => {
  for (const [width, height] of SCREENS) {
    assert.deepEqual(gridFor(0, width, height), { cols: 0, rows: 0, size: 0 });
  }
});

test("past twelve albums the grid holds twelve", () => {
  for (const [width, height] of SCREENS) {
    assert.deepEqual(gridFor(40, width, height), gridFor(12, width, height));
  }
});

test("every grid holds its covers in square tiles that fit the screen", () => {
  for (const count of [0, 1, 3, 12, 40]) {
    for (const [width, height] of SCREENS) {
      const { cols, rows, size } = gridFor(count, width, height);
      const shown = shownCount(count);
      const where = `${count} on ${width} by ${height}`;
      assert.ok(shown <= WALL_SHOWN_MAX, where);
      assert.ok(cols * rows >= shown, where);
      // No empty row and no empty column.
      assert.ok(cols * (rows - 1) < shown || shown === 0, where);
      assert.ok(Number.isInteger(size) && size >= 0, where);
      assert.ok(cols * size + (cols - 1) * WALL_GAP_PX <= width, where);
      assert.ok(rows * size + (rows - 1) * WALL_GAP_PX <= height, where);
    }
  }
});

test("the largest tile wins, and a tie takes fewer rows", () => {
  // One column or two: both give 500 px cells on a square screen.
  assert.deepEqual(gridFor(2, 1000, 1000), { cols: 2, rows: 1, size: 494 });
  // Five on a wide screen: 3 by 2 and 4 by 2 tie on rows too, so the
  // first found, with fewer columns, stays.
  assert.deepEqual(gridFor(5, 2000, 900), { cols: 3, rows: 2, size: 444 });
});

test("an unmeasured or empty screen is never a NaN or negative tile", () => {
  for (const [width, height] of [
    [0, 0],
    [Number.NaN, 820],
    [Number.POSITIVE_INFINITY, 820],
    [1180, Number.NEGATIVE_INFINITY],
    [3, 3],
  ]) {
    const { cols, rows, size } = gridFor(5, width, height);
    assert.equal(size, 0, `${width} by ${height}`);
    assert.ok(cols * rows >= 5, `${width} by ${height}`);
  }
  assert.deepEqual(gridFor(Number.NaN, 1180, 820), {
    cols: 0,
    rows: 0,
    size: 0,
  });
});

test("a row is its tiles and the gaps between them", () => {
  assert.equal(rowWidth({ cols: 4, rows: 3, size: 267 }), 4 * 267 + 3 * 6);
  assert.equal(rowWidth({ cols: 1, rows: 1, size: 100 }), 100);
  assert.equal(rowWidth({ cols: 0, rows: 0, size: 0 }), 0);
});

test("the drift's phase is the page clock's place in its cycle", () => {
  assert.equal(driftAt(0), "0s");
  assert.equal(driftAt(1500), "-1.5s");
  assert.equal(driftAt(2 * DRIFT_PERIOD_MS + 1500), "-1.5s");
  assert.equal(driftAt(2 * DRIFT_PERIOD_MS), "0s");
});

test("one swap each interval, and none with nothing waiting off the wall", () => {
  assert.equal(swapAt(0, 5), 0);
  assert.equal(swapAt(SWAP_INTERVAL_MS - 1, 5), 0);
  assert.equal(swapAt(SWAP_INTERVAL_MS, 5), 1);
  assert.equal(swapAt(3.5 * SWAP_INTERVAL_MS, 5), 3);
  assert.equal(swapAt(10 * SWAP_INTERVAL_MS, 0), 0);
  assert.equal(swapAt(10 * SWAP_INTERVAL_MS, -4), 0);
  assert.equal(swapAt(-SWAP_INTERVAL_MS, 5), 0);
});

test("the tiles show the newest keys first, never more tiles than keys", () => {
  assert.deepEqual(wallKeys(["a", "b"], 4, 0), ["a", "b"]);
  assert.deepEqual(wallKeys(["a", "b", "c", "d"], 2, 0), ["a", "b"]);
  assert.deepEqual(wallKeys([], 2, 0), []);
});

test("each swap gives one tile, in turn, the next older key", () => {
  const keys = ["a", "b", "c", "d", "e"];
  assert.deepEqual(wallKeys(keys, 3, 1), ["d", "b", "c"]);
  assert.deepEqual(wallKeys(keys, 3, 2), ["d", "e", "c"]);
  // Past the oldest key the newest comes round again.
  assert.deepEqual(wallKeys(keys, 3, 3), ["d", "e", "a"]);
  assert.deepEqual(wallKeys(keys, 3, 4), ["b", "e", "a"]);
});

test("swapping never puts one key on two tiles", () => {
  const keys = recentKeys(recent.many);
  for (let swaps = 0; swaps < 3 * keys.length; swaps += 1) {
    const shown = wallKeys(keys, WALL_SHOWN_MAX, swaps);
    assert.equal(new Set(shown).size, WALL_SHOWN_MAX, `after ${swaps} swaps`);
  }
});

test("a wall with every key on it has nothing to swap in", () => {
  assert.deepEqual(wallKeys(["a", "b"], 4, 3), ["a", "b"]);
  assert.deepEqual(wallKeys(["a", "b"], 2, 3), ["a", "b"]);
});

test("a swap comes every ten seconds", () => {
  assert.equal(SWAP_INTERVAL_MS, 10000);
});

test("the wall's timer: swaps past twelve albums, else the caption's minutes", () => {
  assert.equal(wallTickMs(recent.many), SWAP_INTERVAL_MS);
  assert.equal(wallTickMs(recent.few), CAPTION_INTERVAL_MS);
  // Nothing to swap and no caption to age: no timer at all.
  assert.equal(wallTickMs(recent["no-last"]), 0);
  assert.equal(wallTickMs(recent.empty), 0);
  const twelve = { albums: recent.many.albums.slice(0, WALL_SHOWN_MAX) };
  assert.equal(wallTickMs(twelve), 0);
  const thirteen = { albums: recent.many.albums.slice(0, WALL_SHOWN_MAX + 1) };
  assert.equal(wallTickMs(thirteen), SWAP_INTERVAL_MS);
});

test("the keys are the answer's, newest first, skipping malformed entries", () => {
  assert.equal(recentKeys(recent.many).length, 40);
  assert.equal(recentKeys(recent.many)[0], recent.many.albums[0].key);
  assert.deepEqual(recentKeys(recent.empty), []);
  const odd = { albums: [{ key: "k_1" }, { key: 7 }, null, {}, { key: "" }] };
  assert.deepEqual(recentKeys(odd), ["k_1"]);
  assert.deepEqual(recentKeys({ albums: "none" }), []);
  assert.deepEqual(recentKeys({}), []);
});

test("how long ago, in words", () => {
  assert.equal(agoText(0), "Last played just now");
  assert.equal(agoText(59), "Last played just now");
  assert.equal(agoText(60), "Last played 1 min ago");
  assert.equal(agoText(720), "Last played 12 min ago");
  assert.equal(agoText(3600), "Last played 1 hr ago");
  assert.equal(agoText(86399), "Last played 23 hr ago");
  assert.equal(agoText(86400), "Last played 1 day ago");
  assert.equal(agoText(3 * 86400), "Last played 3 days ago");
});

test("the last listen counts on from when the answer arrived", () => {
  assert.deepEqual(lastPlayed(recent.few, 0), {
    ago: "Last played 12 min ago",
    title: "Glass Harbor",
    artist: "Mara Vell",
  });
  assert.equal(lastPlayed(recent.few, 60000).ago, "Last played 13 min ago");
});

test("no last listen, or a malformed one, draws no caption", () => {
  assert.equal(lastPlayed(recent["no-last"], 0), null);
  assert.equal(lastPlayed(recent.empty, 0), null);
  const last = { title: "T", artist: "A", ago_seconds: 1 };
  assert.equal(lastPlayed({ last: { ...last, title: 3 } }, 0), null);
  assert.equal(lastPlayed({ last: { ...last, artist: null } }, 0), null);
  assert.equal(lastPlayed({ last: { ...last, ago_seconds: "1" } }, 0), null);
  assert.equal(lastPlayed({ last: { ...last, ago_seconds: -1 } }, 0), null);
  assert.equal(lastPlayed({ last: null }, 0), null);
});

test("parseRecent parses albums, last, and optional tracks cleanly", () => {
  const parsed = parseRecent({
    albums: [{ key: "k_1" }, { key: "" }],
    last: { title: "Glass Harbor", artist: "Mara Vell", ago_seconds: 120 },
    tracks: [
      {
        title: "Glass Harbor",
        artist: "Mara Vell",
        album: "Tide Tables",
        ago_seconds: 120,
        cover_key: "k_1",
      },
      {
        title: "Paper Boats",
        artist: "North Pier",
        album: null,
        ago_seconds: 0,
        cover_key: null,
      },
    ],
  });
  assert.deepEqual(parsed.albums, ["k_1"]);
  assert.deepEqual(parsed.last, {
    ago: "Last played 2 min ago",
    title: "Glass Harbor",
    artist: "Mara Vell",
  });
  assert.deepEqual(parsed.tracks, [
    {
      title: "Glass Harbor",
      artist: "Mara Vell",
      album: "Tide Tables",
      agoSeconds: 120,
      coverKey: "k_1",
    },
    {
      title: "Paper Boats",
      artist: "North Pier",
      album: null,
      agoSeconds: 0,
      coverKey: null,
    },
  ]);
});

test("parseRecent skips malformed track entries and defaults tracks to []", () => {
  assert.deepEqual(parseRecent(recent.few).tracks, []);
  assert.deepEqual(parseRecent({ tracks: "not-an-array" }).tracks, []);
  assert.deepEqual(parseRecent(null), { albums: [], last: null, tracks: [] });
  const mixed = parseRecent({
    tracks: [
      null,
      "bad",
      { title: "", artist: "A", ago_seconds: 10 },
      { title: "T", artist: "", ago_seconds: 10 },
      { title: "T", artist: "A", ago_seconds: -5 },
      { title: "T", artist: "A", ago_seconds: Number.NaN },
      { title: "T", artist: "A", ago_seconds: Number.POSITIVE_INFINITY },
      { title: "T", artist: "A", ago_seconds: "10" },
      { title: "Good", artist: "Artist", ago_seconds: 45 },
    ],
  });
  assert.deepEqual(mixed.tracks, [
    {
      title: "Good",
      artist: "Artist",
      album: null,
      agoSeconds: 45,
      coverKey: null,
    },
  ]);
});
