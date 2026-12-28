// draw() with a Recent wall tile: the covers sized to the tile and
// re-measured only after it resizes, the now-playing card, and idle taking
// every round-two view down. Split from test_render_round_two.mjs.
import assert from "node:assert/strict";
import test from "node:test";

import { parseFacts } from "./facts.js";
import {
  fakeHost,
  loadFacts,
  loadRecent,
  loadStatus,
  loadViews,
  makeRoot,
  text,
  timedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { parseStatus } from "./status.js";
import { fallbackStep } from "./steps.js";
import { WALL_DRIFT_PX, gridFor, recentKeys } from "./wall.js";

const views = loadViews();
const facts = loadFacts();
const statuses = loadStatus();
const recent = loadRecent();

/** Draw fixture view `name` on `root` with `extra`. */
function drawOn(root, name, extra) {
  const view = typeof name === "string" ? views[name] : name;
  const data = { view, positionSeconds: view.position_seconds ?? 0, ...extra };
  return draw(root, fallbackStep(view), view.state, data);
}

/** Every element under `root` whose style holds anything but a custom property. */
function inlineStyled(root) {
  return [...root.querySelectorAll("[style]")].filter((node) =>
    [...node.style].some((name) => !name.startsWith("--")),
  );
}

/** Give every `.wall-view` a `width` by `height` box; count the reads. */
function fakeTileBox(dom, width, height) {
  const proto = dom.window.HTMLElement.prototype;
  const reads = { count: 0, width, height };
  for (const [name, side] of [
    ["clientWidth", "width"],
    ["clientHeight", "height"],
  ]) {
    Object.defineProperty(proto, name, {
      configurable: true,
      get() {
        if (!this.classList.contains("wall-view")) {
          return 0;
        }
        reads.count += 1;
        return reads[side];
      },
    });
  }
  return reads;
}

/** The held `/recent` answer a wall tile reads. */
function heldRecent(answer, sinceMs = 0) {
  return { recent: answer, nowMs: 1000, sinceMs, lost: () => {} };
}

test("Recent wall: the covers sized to the tile, and the now-playing card", () => {
  const { dom, root } = makeRoot();
  const box = fakeTileBox(dom, 600, 400);
  const pair = ["cover", "wall"];
  const host = fakeHost();
  drawOn(root, "playing-timed", {
    cells: pair,
    recent: heldRecent(recent.few),
    host,
  });
  const tile = root.querySelector(".tile-wall > .wall-view");
  const grid = tile.querySelector(".wall-grid");
  const room = 2 * WALL_DRIFT_PX;
  const expected = gridFor(
    recentKeys(recent.few).length,
    600 - room,
    400 - room,
  );
  assert.equal(
    grid.style.getPropertyValue("--wall-tile"),
    `${expected.size}px`,
  );
  assert.equal(tile.querySelectorAll(".wall-tile").length, 3);
  // The card names the track playing, not the last listen.
  assert.equal(tile.querySelector(".wall-caption"), null);
  const card = tile.querySelector(".wall-card");
  assert.equal(
    text(card.querySelector(".wall-card-title")),
    "Harbor Lights at Noon",
  );
  assert.equal(
    text(card.querySelector(".wall-card-artist")),
    "The Paper Lanterns",
  );
  const cover = card.querySelector("img.wall-card-cover");
  assert.equal(cover.getAttribute("src"), `/art/${views["playing-timed"].key}`);
  // A frame later nothing is measured or rebuilt.
  const reads = box.count;
  drawOn(root, "playing-timed", {
    cells: pair,
    recent: heldRecent(recent.few),
    host,
  });
  assert.equal(box.count, reads);
  assert.equal(root.querySelector(".wall-grid"), grid);
  assert.deepEqual(inlineStyled(root), []);
});

test("Recent wall before its answer draws the card alone", () => {
  const { dom, root } = makeRoot();
  fakeTileBox(dom, 600, 400);
  const one = ["wall"];
  const noArt = { ...views["playing-timed"], art: false };
  drawOn(root, noArt, { cells: one });
  assert.equal(root.querySelector(".wall-grid"), null);
  assert.ok(root.querySelector(".wall-card"));
  assert.equal(root.querySelector(".wall-card img"), null);
});

test("a card's cover that fails to load is taken out", () => {
  const { dom, root } = makeRoot();
  fakeTileBox(dom, 600, 400);
  drawOn(root, "playing-timed", { cells: ["wall"] });
  root
    .querySelector(".wall-card img")
    .dispatchEvent(new dom.window.Event("error"));
  assert.equal(root.querySelector(".wall-card img"), null);
});

test("Recent wall swaps covers as the answer ages, and keeps the grid", () => {
  const { dom, root } = makeRoot();
  fakeTileBox(dom, 1200, 800);
  const one = ["wall"];
  drawOn(root, "playing-timed", {
    cells: one,
    recent: heldRecent(recent.many),
  });
  const grid = root.querySelector(".wall-grid");
  const keys = () =>
    [...root.querySelectorAll(".wall-tile")].map((t) => t.dataset.key);
  const first = keys();
  drawOn(root, "playing-timed", {
    cells: one,
    recent: heldRecent(recent.many, 10000),
  });
  assert.equal(root.querySelector(".wall-grid"), grid);
  assert.notDeepEqual(keys(), first);
  // A new answer builds a new wall.
  drawOn(root, "playing-timed", {
    cells: one,
    recent: heldRecent(recent.few),
  });
  assert.notEqual(root.querySelector(".wall-grid"), grid);
  // An answer dropped (the keeper reset) takes the covers down, card kept.
  drawOn(root, "playing-timed", { cells: one, recent: heldRecent(undefined) });
  assert.equal(root.querySelector(".wall-grid"), null);
  assert.ok(root.querySelector(".wall-card"));
});

test("a resized wall tile is measured again and redrawn", () => {
  const { dom, root } = makeRoot();
  const box = fakeTileBox(dom, 600, 400);
  const observers = [];
  dom.window.ResizeObserver = class {
    constructor(run) {
      this.run = run;
      this.watched = [];
      observers.push(this);
    }
    observe(node) {
      this.watched.push(node);
    }
    disconnect() {
      this.watched = [];
    }
  };
  const host = fakeHost();
  const one = ["wall"];
  const data = { cells: one, recent: heldRecent(recent.few), host };
  drawOn(root, "playing-timed", data);
  const size = () =>
    root.querySelector(".wall-grid").style.getPropertyValue("--wall-tile");
  const before = size();
  box.width = 300;
  box.height = 200;
  observers[0].run();
  assert.equal(host.redraws, 1);
  drawOn(root, "playing-timed", data);
  assert.notEqual(size(), before);
  // Taken down, it stops watching.
  drawOn(root, "playing-timed", { ...data, cells: ["status"] });
  assert.deepEqual(observers[0].watched, []);
});

test("without a ResizeObserver, the window's resize re-measures the tile", () => {
  const { dom, root } = makeRoot();
  const box = fakeTileBox(dom, 600, 400);
  const one = ["wall"];
  const data = { cells: one, recent: heldRecent(recent.few) };
  drawOn(root, "playing-timed", data);
  const reads = box.count;
  dom.window.dispatchEvent(new dom.window.Event("resize"));
  drawOn(root, "playing-timed", data);
  assert.ok(box.count > reads);
  // Gone to idle, it stops listening: a resize measures nothing more.
  drawOn(root, "idle", {});
  const after = box.count;
  dom.window.dispatchEvent(new dom.window.Event("resize"));
  assert.equal(box.count, after);
  assert.equal(root.querySelector(".wall-view"), null);
});

test("idle takes every round-two view down", () => {
  const { dom, root } = makeRoot();
  fakeTileBox(dom, 600, 400);
  const grid = ["facts", "lyrics-over", "status", "wall"];
  drawOn(root, "playing-timed", {
    cells: grid,
    lyrics: timedLyrics(),
    facts: parseFacts(facts.counted),
    status: parseStatus(statuses.four),
  });
  assert.equal(root.querySelectorAll(":scope > .tile").length, 4);
  drawOn(root, "idle", {});
  assert.equal(root.querySelectorAll(":scope > .tile").length, 0);
  // Back again, each is built afresh.
  drawOn(root, "playing-timed", { cells: grid, lyrics: timedLyrics() });
  assert.equal(root.querySelectorAll(":scope > .tile").length, 4);
  assert.ok(root.querySelector(".facts-panel"));
});
