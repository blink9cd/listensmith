// draw() under jsdom: each step's classes and text, every view value taken
// from the fixtures; the lyrics and the artist record from the helpers.
import assert from "node:assert/strict";
import test from "node:test";

import {
  artistInfo,
  fakeHost,
  loadRecent,
  loadViews,
  makeRoot,
  text,
  timedLyrics,
  untimedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { fallbackStep } from "./steps.js";
import { SWAP_INTERVAL_MS, WALL_SHOWN_MAX } from "./wall.js";
import { COVER_RETRY_MS } from "./wall_pane.js";

const views = loadViews();
const recent = loadRecent();
// The artist step drawn beside the cover: the default Lyrics cell has no
// lyrics to show here, and never shows Artist in their place.
const ARTIST = ["cover", "artist"];

/** Draw fixture `name` on a fresh root; return the root. */
function drawView(name, extra) {
  const { root } = makeRoot();
  const view = views[name];
  const data = { view, positionSeconds: view.position_seconds ?? 0, ...extra };
  draw(root, fallbackStep(view), view.state, data);
  return root;
}

/** The root's classes, sorted. */
function classes(root) {
  return [...root.classList].sort();
}

/** Expected root classes with the default display preferences included. */
function defaultClasses(...rest) {
  return [
    "layout-split",
    "pref-adaptive",
    "pref-ambient",
    "pref-stats",
    ...rest,
  ].sort();
}

/** Count of direct children of `root` other than `.ambient-backdrop`. */
function contentCount(root) {
  return root.querySelectorAll(":scope > :not(.ambient-backdrop)").length;
}

test("timed: art left, lyrics right, and the current line and word marked", () => {
  const view = views["playing-timed"];
  const root = drawView("playing-timed", { lyrics: timedLyrics() });
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-playing", "step-timed"),
  );
  const img = root.querySelector(".art-pane img.art");
  assert.equal(img.getAttribute("src"), `/art/${view.key}`);
  // The sung lines, after the intro mark the late first line brings and
  // before the outro gap mark.
  const lines = root.querySelectorAll(
    ".lyrics-pane .lyrics-timed .line:not(.intro-mark, .gap-mark)",
  );
  assert.equal(lines.length, 4);
  assert.equal(
    text(root.querySelector(".line.is-current")),
    "Noon light on the water",
  );
  // 61.25 s sits after "light" (60.8 s) and before "on" (61.5 s).
  assert.equal(text(root.querySelector(".word.is-current-word")), "light");
  // Every line's text reaches the page, in order.
  assert.deepEqual(
    [...lines].map(text),
    timedLyrics().lines.map((line) => line.text),
  );
  // The art's alt is the record's own words: the album, when it has one.
  assert.equal(img.getAttribute("alt"), view.track.album);
  // The art's own frame holds the vinyl sleeve and image; the caption sits below it.
  assert.deepEqual(
    [...root.querySelector(".art-frame").children].map((n) => n.className),
    ["art-vinyl", "art"],
  );
});

test("timed: a wordless line is marked whole, with no word emphasized", () => {
  const root = drawView("playing-timed", {
    lyrics: timedLyrics(),
    positionSeconds: 31,
  });
  assert.equal(
    text(root.querySelector(".line.is-current")),
    "Over the harbor wall",
  );
  assert.equal(root.querySelector(".is-current-word"), null);
});

test("timed: before the first line only the intro mark is marked", () => {
  const root = drawView("playing-timed", {
    lyrics: timedLyrics(),
    positionSeconds: 1,
  });
  assert.ok(root.querySelector(".is-current").classList.contains("intro-mark"));
  assert.equal(root.querySelectorAll(".is-current").length, 1);
  assert.equal(root.querySelector(".is-current-word"), null);
});

test("timed: a redraw moves the mark without rebuilding the page", () => {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  const lyrics = timedLyrics();
  draw(root, "timed", "playing", { view, positionSeconds: 12.7, lyrics });
  const img = root.querySelector("img.art");
  assert.equal(text(root.querySelector(".is-current-word")), "low");
  draw(root, "timed", "playing", { view, positionSeconds: 62.5, lyrics });
  assert.equal(root.querySelector("img.art"), img);
  assert.equal(root.querySelectorAll(".is-current").length, 1);
  assert.equal(text(root.querySelector(".is-current-word")), "water");
  const shift = root
    .querySelector(".lyrics-timed")
    .style.getPropertyValue("--lyrics-shift");
  assert.match(shift, /px$/);
});

test("timed: lyrics not yet fetched draw an empty lyrics pane", () => {
  const root = drawView("playing-timed");
  assert.ok(root.querySelector(".lyrics-pane"));
  assert.equal(root.querySelector(".line"), null);
});

test("stale dims through its state class and keeps the lyrics drawn", () => {
  const root = drawView("stale", { lyrics: timedLyrics() });
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-stale", "step-timed"),
  );
  // 140 s is past the outro gap's start (120 s), so the gap mark is current;
  // the end mark waits for the view's `ended`.
  assert.ok(root.querySelector(".is-current").classList.contains("gap-mark"));
});

test("untimed: the text beside a placeholder, its shift written", () => {
  const root = drawView("paused-untimed", { lyrics: untimedLyrics() });
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-paused", "step-untimed"),
  );
  const block = root.querySelector(".lyrics-pane .lyrics-untimed");
  const words = block.querySelector(".untimed-text");
  assert.equal(words.textContent, untimedLyrics().text);
  // jsdom has no layout, so every size is 0 and the shift with it.
  assert.equal(block.style.getPropertyValue("--lyrics-shift"), "0px");
  // The view says no art, so the tile is the placeholder, with no text.
  const tile = root.querySelector(".art-pane .art-placeholder");
  assert.equal(tile.textContent, "");
  assert.equal(root.querySelector("img.art"), null);
});

test("untimed: lyrics not yet fetched draw an empty lyrics pane", () => {
  const root = drawView("paused-untimed");
  assert.ok(root.querySelector(".lyrics-pane"));
  assert.equal(root.querySelector(".lyrics-untimed"), null);
});

test("untimed: lyrics answered as another kind leave the pane empty", () => {
  const root = drawView("paused-untimed", { lyrics: timedLyrics() });
  assert.equal(root.querySelector(".lyrics-untimed"), null);
});

test("artist: photo, summary, credit line, and Read more", () => {
  const view = views["artist-panel"];
  const info = artistInfo();
  const root = drawView("artist-panel", { cells: ARTIST, artist: info });
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-playing", "step-artist"),
  );
  const panel = root.querySelector(".artist-panel");
  const photo = panel.querySelector("img.artist-photo");
  assert.equal(photo.getAttribute("src"), `/artist-photo/${view.key}`);
  assert.equal(photo.getAttribute("alt"), info.name);
  assert.equal(text(panel.querySelector(".artist-summary")), info.summary);
  const credit = panel.querySelector(".artist-credit");
  assert.equal(
    text(credit),
    "Photo by Invented Photographer (CC BY-SA 4.0), via commons.wikimedia.org.",
  );
  assert.equal(
    credit.querySelector("a").getAttribute("href"),
    info.credit.source_url,
  );
  const more = panel.querySelector("a.artist-more");
  assert.equal(text(more), "Read more");
  assert.equal(more.getAttribute("href"), info.page_url);
  assert.ok(root.querySelector(".art-pane .art-placeholder"));
});

test("artist: a credit with no license drops the parentheses", () => {
  const credit = { ...artistInfo().credit, license: "" };
  const root = drawView("artist-panel", {
    cells: ARTIST,
    artist: artistInfo({ credit }),
  });
  assert.equal(
    text(root.querySelector(".artist-credit")),
    "Photo by Invented Photographer, via commons.wikimedia.org.",
  );
});

test("artist: a credit with no usable source names none", () => {
  for (const source_url of ["", "javascript:alert(1)", "not a url"]) {
    const credit = { ...artistInfo().credit, source_url };
    const root = drawView("artist-panel", {
      cells: ARTIST,
      artist: artistInfo({ credit }),
    });
    const line = root.querySelector(".artist-credit");
    assert.equal(text(line), "Photo by Invented Photographer (CC BY-SA 4.0).");
    assert.equal(line.querySelector("a"), null);
  }
});

test("artist: nothing optional held draws only the panel's frame", () => {
  const artist = artistInfo({
    summary: null,
    page_url: null,
    photo: false,
    credit: null,
  });
  const root = drawView("artist-panel", { cells: ARTIST, artist });
  const panel = root.querySelector(".artist-panel");
  assert.ok(panel);
  for (const selector of [
    ".artist-photo",
    ".artist-summary",
    ".artist-credit",
    "a",
  ]) {
    assert.equal(panel.querySelector(selector), null, selector);
  }
});

test("artist: an unsafe page link is not drawn", () => {
  const root = drawView("artist-panel", {
    cells: ARTIST,
    artist: artistInfo({ page_url: "javascript:void 0" }),
  });
  assert.equal(root.querySelector("a.artist-more"), null);
});

test("artist: no record fetched draws the art step, no panel", () => {
  const root = drawView("artist-panel");
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-playing", "step-art"),
  );
  assert.equal(root.querySelector(".artist-panel"), null);
});

test("art: the art drawn, its alt the title when no album", () => {
  const view = views["art-only"];
  const root = drawView("art-only");
  assert.deepEqual(
    classes(root),
    defaultClasses("shape-two", "state-playing", "step-art"),
  );
  const img = root.querySelector(".art-pane img.art");
  assert.equal(img.getAttribute("src"), `/art/${view.key}`);
  assert.equal(root.querySelector(".lyrics-pane"), null);
  assert.equal(img.getAttribute("alt"), view.track.title);
});

/**
 * Draw art for `key`, then fail its load; return the root.
 * Each caller passes a key of its own, so the page's memory of failed keys
 * never leaks into another test.
 */
function failArt(key) {
  const { root, dom } = makeRoot();
  const view = { ...views["art-only"], key };
  draw(root, "art", "playing", { view, positionSeconds: 0 });
  root.querySelector("img.art").dispatchEvent(new dom.window.Event("error"));
  return root;
}

test("art: a failed load swaps in the placeholder, and it stays", () => {
  const { root, dom } = makeRoot();
  const view = { ...views["art-only"], key: "k_failedload01" };
  draw(root, "art", "playing", { view, positionSeconds: 0 });
  const img = root.querySelector("img.art");
  img.dispatchEvent(new dom.window.Event("error"));
  assert.equal(root.querySelector("img.art"), null);
  assert.ok(root.querySelector(".art-placeholder"));
  // A rebuild for the same key (a new step) does not ask for it again.
  draw(root, "timed", "playing", { view, positionSeconds: 0 });
  assert.ok(root.querySelector(".lyrics-pane"));
  assert.equal(root.querySelector("img.art"), null);
});

test("artist: a failed photo load removes the photo", () => {
  const { root, dom } = makeRoot();
  const view = views["artist-panel"];
  draw(root, "artist", "playing", {
    view,
    positionSeconds: 0,
    artist: artistInfo(),
    cells: ARTIST,
  });
  const photo = root.querySelector("img.artist-photo");
  assert.ok(root.querySelector(".artist-credit"));
  photo.dispatchEvent(new dom.window.Event("error"));
  assert.equal(root.querySelector("img.artist-photo"), null);
  // The credit names the photo, so it goes with it.
  assert.equal(root.querySelector(".artist-credit"), null);
  assert.ok(root.querySelector(".artist-panel"));
  assert.ok(root.querySelector(".artist-summary"));
});

test("artist: a credit with no photo draws no credit line", () => {
  const root = drawView("artist-panel", {
    cells: ARTIST,
    artist: artistInfo({ photo: false }),
  });
  const panel = root.querySelector(".artist-panel");
  assert.equal(panel.querySelector(".artist-photo"), null);
  assert.equal(panel.querySelector(".artist-credit"), null);
  assert.ok(panel.querySelector(".artist-summary"));
  assert.ok(panel.querySelector("a.artist-more"));
});

test("idle before the wall's answer arrives: nothing drawn", () => {
  const root = drawView("idle");
  assert.deepEqual(classes(root), defaultClasses("state-idle", "step-idle"));
  assert.equal(contentCount(root), 0);
});

/** The wall's draw data for fixture answer `name`. */
function wallData(name, extra) {
  return {
    recent: recent[name],
    grid: { cols: 2, rows: 2, size: 404 },
    nowMs: 0,
    sinceMs: 0,
    ...extra,
  };
}

/** Draw the idle view on `root` with the wall's data. */
function drawIdle(root, wall) {
  draw(root, "idle", "idle", { view: views.idle, positionSeconds: 0, wall });
}

test("idle draws the cover wall, and only the wall", () => {
  const root = drawView("idle", { wall: wallData("few") });
  assert.deepEqual(classes(root), defaultClasses("state-idle", "step-idle"));
  assert.equal(contentCount(root), 1);
  assert.equal(root.querySelectorAll(".wall .wall-tile").length, 3);
  assert.equal(root.querySelectorAll("img.wall-cover").length, 3);
});

test("going idle from a track replaces the panes with the wall", () => {
  const { root } = makeRoot();
  draw(root, "art", "playing", { view: views["art-only"], positionSeconds: 0 });
  drawIdle(root, wallData("few"));
  assert.equal(root.querySelector(".art-pane"), null);
  assert.equal(contentCount(root), 1);
  assert.ok(root.querySelector(".wall"));
});

test("leaving idle removes the wall", () => {
  const { root } = makeRoot();
  drawIdle(root, wallData("many"));
  draw(root, "timed", "playing", {
    view: views["playing-timed"],
    positionSeconds: 0,
    lyrics: timedLyrics(),
  });
  assert.equal(root.querySelector(".wall"), null);
  assert.ok(root.querySelector(".art-pane"));
  assert.ok(root.querySelector(".lyrics-pane"));
});

test("an idle redraw keeps the wall; a new answer or grid rebuilds it", () => {
  const { root } = makeRoot();
  drawIdle(root, wallData("many"));
  const wall = root.querySelector(".wall");
  drawIdle(root, wallData("many", { sinceMs: 60000 }));
  assert.equal(root.querySelector(".wall"), wall);
  drawIdle(root, wallData("few"));
  const rebuilt = root.querySelector(".wall");
  assert.notEqual(rebuilt, wall);
  // A turned screen keeps the shape but grows or shrinks the tiles.
  drawIdle(root, wallData("few", { grid: { cols: 2, rows: 2, size: 390 } }));
  const resized = root.querySelector(".wall");
  assert.notEqual(resized, rebuilt);
  drawIdle(root, wallData("few", { grid: { cols: 1, rows: 3, size: 390 } }));
  assert.notEqual(root.querySelector(".wall"), resized);
  assert.equal(root.querySelectorAll(".wall").length, 1);
});

test("past twelve albums an idle redraw swaps one tile", () => {
  const { root } = makeRoot();
  const keys = recent.many.albums.map((album) => album.key);
  drawIdle(root, wallData("many"));
  drawIdle(root, wallData("many", { sinceMs: SWAP_INTERVAL_MS }));
  const first = root.querySelector("img.wall-cover");
  assert.equal(first.getAttribute("src"), `/cover/${keys[WALL_SHOWN_MAX]}`);
});

test("the page's timer reaches the wall: a failed cover is asked for again", () => {
  const { dom, root } = makeRoot();
  const host = fakeHost();
  const data = { view: views.idle, positionSeconds: 0, host };
  draw(root, "idle", "idle", { ...data, wall: wallData("few") });
  const tile = root.querySelector(".wall-tile");
  const src = tile.querySelector("img").getAttribute("src");
  tile.querySelector("img").dispatchEvent(new dom.window.Event("error"));
  assert.equal(tile.querySelector("img"), null);
  host.advance(COVER_RETRY_MS);
  assert.equal(tile.querySelector("img").getAttribute("src"), src);
});

test("an idle draw with no answer held takes the wall down", () => {
  const { root } = makeRoot();
  drawIdle(root, wallData("few"));
  drawIdle(root, { ...wallData("few"), recent: undefined });
  assert.equal(contentCount(root), 0);
});

test("a new key rebuilds the page", () => {
  const { root } = makeRoot();
  draw(root, "art", "playing", { view: views["art-only"], positionSeconds: 0 });
  draw(root, "timed", "playing", {
    view: views["playing-timed"],
    positionSeconds: 0,
    lyrics: timedLyrics(),
  });
  assert.equal(
    root.querySelector("img.art").getAttribute("src"),
    `/art/${views["playing-timed"].key}`,
  );
  assert.equal(root.querySelectorAll(".art-pane").length, 1);
});

test("an event turning art on for the same key rebuilds the pane", () => {
  const { root } = makeRoot();
  const view = { ...views["art-only"], key: "k_arton000001", art: false };
  draw(root, "art", "playing", { view, positionSeconds: 0 });
  assert.equal(root.querySelector("img.art"), null);
  draw(root, "art", "playing", {
    view: { ...view, art: true },
    positionSeconds: 0,
  });
  assert.equal(
    root.querySelector("img.art").getAttribute("src"),
    "/art/k_arton000001",
  );
});

test("past 64 failed keys the oldest is forgotten and asked for again", () => {
  const keys = Array.from({ length: 65 }, (_, i) => `k_evict${i}`);
  for (const key of keys) {
    failArt(key);
  }
  const redraw = (key) => {
    const { root } = makeRoot();
    const view = { ...views["art-only"], key };
    draw(root, "art", "playing", { view, positionSeconds: 0 });
    return root.querySelector("img.art");
  };
  assert.equal(redraw(keys[64]), null);
  assert.equal(redraw(keys[1]), null);
  assert.equal(redraw(keys[0]).getAttribute("src"), "/art/k_evict0");
});
