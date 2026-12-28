// wall_pane.js under jsdom: the cover wall's tiles, one per album up to
// twelve, its caption, a missing cover, and a swap changing one tile only. Every answer is a fixture.
import assert from "node:assert/strict";
import test from "node:test";

import { fakeHost, loadRecent, makeRoot, text } from "./live_test_helpers.mjs";
import {
  DRIFT_PERIOD_MS,
  SWAP_INTERVAL_MS,
  WALL_DRIFT_PX,
  WALL_GAP_PX,
  WALL_SHOWN_MAX,
  driftAt,
  recentKeys,
  rowWidth,
} from "./wall.js";
import { COVER_RETRY_MS, updateWall, wallPane } from "./wall_pane.js";

const recent = loadRecent();
const GRID = Object.freeze({ cols: 4, rows: 3, size: 267 });
const LOOK = Object.freeze({ nowMs: 1500, sinceMs: 0 });

/** A wall for fixture `name`, built in a fresh document and shown in its root. */
function build(name, look = LOOK, grid = GRID, after = undefined) {
  const { dom, root } = makeRoot();
  const pane = wallPane(dom.window.document, recent[name], grid, look, after);
  root.append(pane);
  return { dom, pane };
}

/** Each tile's cover path, or null for a dark tile. */
function covers(pane) {
  return [...pane.querySelectorAll(".wall-tile")].map(
    (tile) => tile.querySelector("img.wall-cover")?.getAttribute("src") ?? null,
  );
}

test("one cover per key, newest first, at most twelve", () => {
  const { pane } = build("many");
  const keys = recentKeys(recent.many);
  assert.deepEqual(
    covers(pane),
    keys.slice(0, WALL_SHOWN_MAX).map((key) => `/cover/${key}`),
  );
});

test("three albums draw exactly three tiles, none of them dark", () => {
  const { pane } = build("few");
  assert.deepEqual(
    covers(pane),
    recentKeys(recent.few).map((key) => `/cover/${key}`),
  );
});

test("an empty answer draws no tiles and no caption", () => {
  const { pane } = build("empty");
  assert.equal(pane.querySelectorAll(".wall-tile").length, 0);
  assert.equal(pane.querySelector(".wall-caption"), null);
});

test("no albums but a last listen still draws the caption", () => {
  const { dom } = makeRoot();
  const answer = { albums: [], last: recent.few.last };
  const pane = wallPane(dom.window.document, answer, GRID, LOOK);
  assert.equal(pane.querySelectorAll(".wall-tile").length, 0);
  assert.equal(text(pane.querySelector(".wall-ago")), "Last played 12 min ago");
});

test("the caption names the last listen and how long ago it was", () => {
  const { pane } = build("few");
  assert.equal(text(pane.querySelector(".wall-ago")), "Last played 12 min ago");
  assert.equal(text(pane.querySelector(".wall-title")), "Glass Harbor");
  assert.equal(text(pane.querySelector(".wall-artist")), "Mara Vell");
});

test("an answer with no last listen draws no caption", () => {
  const { pane } = build("no-last");
  assert.equal(pane.querySelector(".wall-caption"), null);
  assert.equal(pane.querySelectorAll("img.wall-cover").length, 2);
});

test("with no timers, a cover that fails to load becomes a dark tile", () => {
  const { dom, pane } = build("few");
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(first.querySelector("img"), null);
  assert.equal(pane.querySelectorAll("img.wall-cover").length, 2);
});

test("a failed cover is asked for once more, after the retry delay", () => {
  const host = fakeHost();
  const { dom, pane } = build("few", LOOK, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  const src = first.querySelector("img").getAttribute("src");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(first.querySelector("img"), null);
  assert.equal(host.pending(), 1);
  host.advance(COVER_RETRY_MS - 1);
  assert.equal(first.querySelector("img"), null);
  host.advance(1);
  assert.equal(first.querySelector("img").getAttribute("src"), src);
  // The second failure is final: the tile stays dark, and nothing waits.
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(first.querySelector("img"), null);
  assert.equal(host.pending(), 0);
});

test("a cover that fails its retry too is told to the look's `lost`", () => {
  const host = fakeHost();
  let lost = 0;
  const look = {
    ...LOOK,
    lost: () => {
      lost += 1;
    },
  };
  const { dom, pane } = build("many", look, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  // The first failure may be load shed, so it only waits for the retry.
  assert.equal(lost, 0);
  host.advance(COVER_RETRY_MS);
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(lost, 1);
  // A tile a swap fills tells the same `lost` when its cover fails twice.
  updateWall(
    pane,
    recent.many,
    { ...look, sinceMs: SWAP_INTERVAL_MS },
    host.after,
  );
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  host.advance(COVER_RETRY_MS);
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(lost, 2);
});

test("a cover failing after its tile moved on or left the page tells `lost` nothing", () => {
  const host = fakeHost();
  let lost = 0;
  const look = {
    ...LOOK,
    lost: () => {
      lost += 1;
    },
  };
  const { dom, pane } = build("many", look, GRID, host.after);
  const [first, second] = pane.querySelectorAll(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  host.advance(COVER_RETRY_MS);
  const retried = first.querySelector("img");
  // A swap gives the tile another key while its retried cover still loads.
  updateWall(
    pane,
    recent.many,
    { ...look, sinceMs: SWAP_INTERVAL_MS },
    host.after,
  );
  retried.dispatchEvent(new dom.window.Event("error"));
  assert.equal(lost, 0);
  // With no timer the first failure is the last; the wall is gone by then.
  const { dom: bare, pane: alone } = build("few", look);
  const img = alone.querySelector("img");
  alone.remove();
  img.dispatchEvent(new bare.window.Event("error"));
  assert.equal(lost, 0);
  assert.ok(second.querySelector("img"));
});

test("a retry due after its tile took another key does nothing", () => {
  const host = fakeHost();
  const { dom, pane } = build("many", LOOK, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  const look = { ...LOOK, sinceMs: SWAP_INTERVAL_MS };
  updateWall(pane, recent.many, look, host.after);
  const swapped = first.querySelector("img");
  host.advance(COVER_RETRY_MS);
  assert.equal(first.querySelector("img"), swapped);
  const next = recentKeys(recent.many)[WALL_SHOWN_MAX];
  assert.equal(covers(pane)[0], `/cover/${next}`);
});

test("swapping a tile away and back before its retry fires never appends a duplicate img", () => {
  const host = fakeHost();
  const { dom, pane } = build("many", LOOK, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(host.pending(), 1);
  // Swap away cancels the pending retry timer.
  updateWall(
    pane,
    recent.many,
    { ...LOOK, sinceMs: SWAP_INTERVAL_MS },
    host.after,
  );
  assert.equal(host.pending(), 0);
  // Swapping back to the original key before COVER_RETRY_MS elapses keeps a single img.
  updateWall(pane, recent.many, LOOK, host.after);
  host.advance(COVER_RETRY_MS);
  assert.equal(first.querySelectorAll("img").length, 1);
});

test("a detached img firing a late error after an A-B-A swap does not schedule a duplicate retry", () => {
  const host = fakeHost();
  const { dom, pane } = build("many", LOOK, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  const original = first.querySelector("img");
  // Swap away to key B, then back to key A; `original` is now detached.
  updateWall(
    pane,
    recent.many,
    { ...LOOK, sinceMs: SWAP_INTERVAL_MS },
    host.after,
  );
  updateWall(pane, recent.many, LOOK, host.after);
  original.dispatchEvent(new dom.window.Event("error"));
  assert.equal(host.pending(), 0);
  host.advance(COVER_RETRY_MS);
  assert.equal(first.querySelectorAll("img").length, 1);
});

test("a retry due after the wall came down does nothing", () => {
  const host = fakeHost();
  const { dom, pane } = build("few", LOOK, GRID, host.after);
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  pane.remove();
  host.advance(COVER_RETRY_MS);
  assert.equal(first.querySelector("img"), null);
});

test("a key is escaped into its cover path", () => {
  const { dom } = makeRoot();
  const odd = { albums: [{ key: "k_a/b c" }] };
  const pane = wallPane(dom.window.document, odd, GRID, LOOK);
  assert.equal(covers(pane)[0], "/cover/k_a%2Fb%20c");
});

test("the wall has one look: no mode class", () => {
  const { pane } = build("many");
  assert.deepEqual([...pane.classList], ["wall"]);
});

test("the tiles' size and the drift reach the stylesheet as custom properties", () => {
  const { pane } = build("few");
  assert.equal(
    pane.style.getPropertyValue("--wall-drift-px"),
    `${WALL_DRIFT_PX}px`,
  );
  const grid = pane.querySelector(".wall-grid");
  assert.equal(grid.style.getPropertyValue("--wall-tile"), "267px");
  assert.equal(grid.style.getPropertyValue("--wall-gap"), `${WALL_GAP_PX}px`);
  assert.equal(
    grid.style.getPropertyValue("--wall-width"),
    `${rowWidth(GRID)}px`,
  );
  assert.equal(
    grid.style.getPropertyValue("--wall-drift-delay"),
    driftAt(LOOK.nowMs),
  );
  assert.equal(
    grid.style.getPropertyValue("--wall-drift-period"),
    `${DRIFT_PERIOD_MS / 1000}s`,
  );
  assert.equal(grid.getAttribute("style").includes("--wall-tile"), true);
});

test("past twelve albums one tile every interval takes the next older key", () => {
  const { pane } = build("many");
  const keys = recentKeys(recent.many);
  const before = [...pane.querySelectorAll("img.wall-cover")];
  updateWall(pane, recent.many, {
    ...LOOK,
    sinceMs: SWAP_INTERVAL_MS - 1,
  });
  assert.deepEqual([...pane.querySelectorAll("img.wall-cover")], before);
  updateWall(pane, recent.many, { ...LOOK, sinceMs: SWAP_INTERVAL_MS });
  const after = [...pane.querySelectorAll("img.wall-cover")];
  assert.equal(after[0].getAttribute("src"), `/cover/${keys[WALL_SHOWN_MAX]}`);
  // Only the one tile changed: every other image is the one already loaded.
  assert.notEqual(after[0], before[0]);
  assert.ok(after.slice(1).every((img, i) => img === before[i + 1]));
  updateWall(pane, recent.many, {
    ...LOOK,
    sinceMs: 2 * SWAP_INTERVAL_MS,
  });
  assert.equal(covers(pane)[1], `/cover/${keys[WALL_SHOWN_MAX + 1]}`);
});

test("a tile swapped in after its cover failed shows the new cover", () => {
  const { dom, pane } = build("many");
  const first = pane.querySelector(".wall-tile");
  first.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  updateWall(pane, recent.many, { ...LOOK, sinceMs: SWAP_INTERVAL_MS });
  const next = recentKeys(recent.many)[WALL_SHOWN_MAX];
  assert.equal(covers(pane)[0], `/cover/${next}`);
});

test("twelve albums or fewer never swap", () => {
  const { dom } = makeRoot();
  const twelve = { albums: recent.many.albums.slice(0, WALL_SHOWN_MAX) };
  const pane = wallPane(dom.window.document, twelve, GRID, LOOK);
  const before = [...pane.querySelectorAll("img.wall-cover")];
  updateWall(pane, twelve, { ...LOOK, sinceMs: 10 * SWAP_INTERVAL_MS });
  assert.deepEqual([...pane.querySelectorAll("img.wall-cover")], before);
});

test("the caption's age counts on, in the same caption", () => {
  const { pane } = build("few");
  const caption = pane.querySelector(".wall-caption");
  updateWall(pane, recent.few, { ...LOOK, sinceMs: 3 * 60000 });
  assert.equal(pane.querySelector(".wall-caption"), caption);
  assert.equal(text(pane.querySelector(".wall-ago")), "Last played 15 min ago");
});
