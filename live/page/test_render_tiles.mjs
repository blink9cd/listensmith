// draw() as tiles: the setup's cells for each fixture view, never changed
// by what the track has, a cell with nothing to show
// holding its note; the timer under the cover, the lyrics header, the footer
// a Lyrics tile shows with no Cover beside it (the plan's E1), and the wall
// over every tile.
import assert from "node:assert/strict";
import test from "node:test";

import { ART_HOLD_MS } from "./art_hold.js";
import { DEFAULT_CELLS } from "./layouts.js";
import {
  artistInfo,
  fakeHost,
  loadRecent,
  loadViews,
  makeRoot,
  text,
  timedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { fallbackStep, recordsWanted } from "./steps.js";

const views = loadViews();
const recent = loadRecent();
const THREE = ["cover", "lyrics", "artist"];
const LYRICS_ONLY = ["lyrics"];

/** Draw fixture `name` on `root` as its fallback step, with `extra`. */
function drawOn(root, name, extra) {
  const view = views[name];
  const data = { view, positionSeconds: view.position_seconds ?? 0, ...extra };
  draw(root, fallbackStep(view), view.state, data);
  return root;
}

/** Draw fixture `name` on a fresh root; return the root. */
function drawView(name, extra) {
  return drawOn(makeRoot().root, name, extra);
}

/** The root's tiles, each as its view's class. */
function tileViews(root) {
  return [...root.querySelectorAll(":scope > .tile")].map(
    (tile) => tile.className,
  );
}

/** Each note drawn, as its tile's class and its words. */
function notes(root) {
  return [...root.querySelectorAll(".cell-note")].map((note) => [
    note.parentElement.className,
    note.textContent,
  ]);
}

/** The root's classes, sorted. */
function classes(root) {
  return [...root.classList].sort();
}

/** Every element under `root` whose style holds anything but a custom property. */
function inlineStyled(root) {
  return [...root.querySelectorAll("[style]")].filter((node) =>
    [...node.style].some((name) => !name.startsWith("--")),
  );
}

test("the default on timed lyrics: Cover, then Lyrics, side by side", () => {
  const root = drawView("playing-timed", { lyrics: timedLyrics() });
  assert.deepEqual(classes(root), [
    "layout-split",
    "pref-adaptive",
    "pref-ambient",
    "pref-stats",
    "shape-two",
    "state-playing",
    "step-timed",
  ]);
  assert.deepEqual(tileViews(root), ["tile tile-cover", "tile tile-lyrics"]);
  const [coverTile, lyricsTile] = root.querySelectorAll(":scope > .tile");
  // The timer sits under the cover and before the caption.
  const pane = coverTile.querySelector(".art-pane");
  assert.deepEqual(
    [...pane.children].map((node) => node.className),
    ["art-stack", "caption"],
  );
  assert.ok(pane.querySelector(".art-stack > .art-frame + .time-header"));
  assert.equal(
    pane.querySelector(".time-header").getAttribute("aria-label"),
    "1:01 / 3:34",
  );
  // The Lyrics tile has the header and no timer, nor any footer.
  assert.equal(
    text(lyricsTile.querySelector(".lyrics-pane > .lyrics-header")),
    "Word-synced lyrics · line 3 of 4",
  );
  assert.equal(lyricsTile.querySelector(".time-header"), null);
  assert.equal(root.querySelector(".lyrics-footer"), null);
});

test("absent cells draw as the default", () => {
  const named = drawView("playing-timed", { cells: [...DEFAULT_CELLS] });
  const absent = drawView("playing-timed");
  assert.equal(named.innerHTML, absent.innerHTML);
});

test("art-only keeps the default's Two: Cover, and the lyrics' note", () => {
  const root = drawView("art-only");
  assert.deepEqual(classes(root), [
    "layout-split",
    "pref-adaptive",
    "pref-ambient",
    "pref-stats",
    "shape-two",
    "state-playing",
    "step-art",
  ]);
  assert.deepEqual(tileViews(root), ["tile tile-cover", "tile tile-lyrics"]);
  assert.ok(root.querySelector(".tile-cover .art-pane .time-header"));
  assert.deepEqual(notes(root), [
    ["tile tile-lyrics", "No transcript for this episode"],
  ]);
  assert.equal(root.querySelector(".lyrics-pane"), null);
});

test("artist-panel on the default shows the lyrics' note, never Artist", () => {
  const root = drawView("artist-panel", { artist: artistInfo() });
  assert.ok(root.classList.contains("shape-two"));
  assert.ok(root.classList.contains("step-artist"));
  assert.deepEqual(tileViews(root), ["tile tile-cover", "tile tile-lyrics"]);
  assert.equal(root.querySelector(".artist-panel"), null);
  assert.deepEqual(notes(root), [
    ["tile tile-lyrics", "No lyrics for this track"],
  ]);
});

test("Cover and Artist draw the artist panel beside the cover", () => {
  const root = drawView("artist-panel", {
    artist: artistInfo(),
    cells: ["cover", "artist"],
  });
  assert.deepEqual(tileViews(root), ["tile tile-cover", "tile tile-artist"]);
  assert.ok(root.querySelector(".tile-artist > .artist-panel"));
  assert.deepEqual(notes(root), []);
});

test("Three draws three tiles", () => {
  const root = drawView("playing-timed", {
    lyrics: timedLyrics(),
    artist: artistInfo(),
    cells: THREE,
  });
  assert.ok(root.classList.contains("shape-three"));
  assert.deepEqual(tileViews(root), [
    "tile tile-cover",
    "tile tile-lyrics",
    "tile tile-artist",
  ]);
  assert.ok(root.querySelector(".tile-lyrics > .lyrics-pane"));
  assert.ok(root.querySelector(".tile-artist > .artist-panel"));
});

test("a lyrics view flagged artist fetches the record, and Three draws it", () => {
  const view = { ...views["playing-timed"], artist: true, artist_panel: false };
  assert.equal(recordsWanted(view).artist, true);
  const { root } = makeRoot();
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds,
    lyrics: timedLyrics(),
    artist: artistInfo(),
    cells: THREE,
  });
  assert.deepEqual(tileViews(root), [
    "tile tile-cover",
    "tile tile-lyrics",
    "tile tile-artist",
  ]);
});

test("Three with no artist record keeps three, the Artist cell's note in it", () => {
  const root = drawView("playing-timed", {
    lyrics: timedLyrics(),
    cells: THREE,
  });
  assert.ok(root.classList.contains("shape-three"));
  assert.deepEqual(tileViews(root), [
    "tile tile-cover",
    "tile tile-lyrics",
    "tile tile-artist",
  ]);
  assert.deepEqual(notes(root), [
    ["tile tile-artist", "No notes on this artist yet"],
  ]);
});

test("a note stays put frame after frame, never rebuilt", () => {
  const { root } = makeRoot();
  const data = { lyrics: timedLyrics(), cells: THREE };
  drawOn(root, "playing-timed", data);
  const tiles = [...root.children];
  const note = root.querySelector(".cell-note");
  for (const seconds of [61.5, 62, 62.5]) {
    drawOn(root, "playing-timed", { ...data, positionSeconds: seconds });
  }
  assert.deepEqual([...root.children], tiles);
  assert.equal(root.querySelector(".cell-note"), note);
  assert.equal(root.querySelectorAll(".cell-note").length, 1);
});

test("a late artist record fills the waiting cell", () => {
  const { root } = makeRoot();
  const view = { ...views["playing-timed"], artist: true };
  const data = {
    view,
    positionSeconds: 61,
    lyrics: timedLyrics(),
    cells: THREE,
  };
  draw(root, "timed", view.state, data);
  const tiles = [...root.children];
  const img = root.querySelector("img.art");
  const pane = root.querySelector(".lyrics-pane");
  // While the record is on its way the cell is empty: no note, no view.
  assert.deepEqual(notes(root), []);
  assert.equal(root.querySelector(".tile-artist").children.length, 0);
  draw(root, "timed", view.state, { ...data, artist: artistInfo() });
  assert.deepEqual([...root.children], tiles);
  assert.equal(root.querySelector(".tile-cover img.art"), img);
  assert.equal(root.querySelector(".tile-lyrics .lyrics-pane"), pane);
  assert.deepEqual(notes(root), []);
  assert.ok(root.querySelector(".tile-artist > .artist-panel"));
});

test("Four stays four whatever the track has", () => {
  const root = drawView("art-only", {
    cells: ["lyrics", "artist", "album", "song"],
  });
  assert.ok(root.classList.contains("shape-four"));
  assert.equal(root.querySelectorAll(":scope > .tile").length, 4);
  assert.equal(notes(root).length, 4);
});

test("a Lyrics tile with no Cover shows the title and a timer footer", () => {
  const root = drawView("playing-timed", {
    lyrics: timedLyrics(),
    cells: LYRICS_ONLY,
  });
  assert.ok(root.classList.contains("shape-one"));
  assert.deepEqual(tileViews(root), ["tile tile-lyrics"]);
  const pane = root.querySelector(".lyrics-pane");
  assert.deepEqual(
    [...pane.children].map((node) => node.className),
    ["lyrics-header", "lyrics-window", "lyrics-footer"],
  );
  const footer = pane.querySelector(".lyrics-footer");
  assert.equal(
    text(footer.querySelector(".footer-title")),
    views["playing-timed"].track.title,
  );
  assert.equal(
    footer.querySelector(".time-header").getAttribute("aria-label"),
    "1:01 / 3:34",
  );
  assert.equal(text(footer.querySelector(".time-total")), "3:34");
  assert.ok(footer.querySelector(".time-bar > .time-fill"));
  // The end shows in the pane, so no caption is drawn anywhere.
  assert.equal(root.querySelector(".caption"), null);
});

test("the footer's timer is written each second, and a retitle rebuilds it", () => {
  const { root } = makeRoot();
  const data = { lyrics: timedLyrics(), cells: LYRICS_ONLY };
  drawOn(root, "playing-timed", data);
  drawOn(root, "playing-timed", { ...data, positionSeconds: 62.1 });
  assert.equal(
    text(root.querySelector(".lyrics-footer .time-elapsed")),
    "1:02",
  );
  const view = views["playing-timed"];
  const track = { ...view.track, title: "Invented Other Title" };
  draw(root, "timed", "playing", {
    ...data,
    view: { ...view, track },
    positionSeconds: 62.1,
  });
  assert.equal(text(root.querySelector(".footer-title")), track.title);
});

test("a Lyrics cell with no lyrics keeps its note, never another view", () => {
  const artist = drawView("artist-panel", {
    artist: artistInfo(),
    cells: LYRICS_ONLY,
  });
  assert.deepEqual(tileViews(artist), ["tile tile-lyrics"]);
  assert.deepEqual(notes(artist), [
    ["tile tile-lyrics", "No lyrics for this track"],
  ]);
  const art = drawView("art-only", { cells: LYRICS_ONLY });
  assert.deepEqual(tileViews(art), ["tile tile-lyrics"]);
  assert.equal(art.querySelector(".art-pane"), null);
});

/** The wall's draw data for fixture answer `name`. */
function wallData(name) {
  return {
    recent: recent[name],
    grid: { cols: 2, rows: 2, size: 404 },
    nowMs: 0,
    sinceMs: 0,
  };
}

test("idle draws the wall over every tile; leaving it restores them", () => {
  const { root } = makeRoot();
  const data = {
    lyrics: timedLyrics(),
    artist: artistInfo(),
    cells: THREE,
    host: fakeHost(),
  };
  drawOn(root, "playing-timed", data);
  draw(root, "idle", "idle", {
    view: views.idle,
    positionSeconds: 0,
    wall: wallData("few"),
    cells: THREE,
  });
  assert.deepEqual(classes(root), [
    "layout-split",
    "pref-adaptive",
    "pref-ambient",
    "pref-stats",
    "state-idle",
    "step-idle",
  ]);
  assert.equal(
    root.querySelectorAll(":scope > :not(.ambient-backdrop)").length,
    1,
  );
  assert.ok(root.querySelector(":scope > .wall"));
  drawOn(root, "playing-timed", data);
  assert.equal(root.querySelector(".wall"), null);
  assert.deepEqual(tileViews(root), [
    "tile tile-cover",
    "tile tile-lyrics",
    "tile tile-artist",
  ]);
  assert.ok(root.classList.contains("shape-three"));
  assert.ok(root.querySelector(".lyrics-timed .is-current"));
});

test("the end shows in the caption only when no Lyrics tile is drawn", () => {
  const ended = { ...views["artist-panel"], ended: true };
  const { root } = makeRoot();
  draw(root, "artist", "playing", {
    view: ended,
    positionSeconds: 0,
    artist: artistInfo(),
    cells: THREE,
  });
  assert.ok(root.querySelector(".caption .caption-end"));
  const timed = drawView("ended", { lyrics: timedLyrics(), cells: THREE });
  assert.equal(timed.querySelector(".caption .caption-end"), null);
  assert.ok(timed.querySelector(".end-mark.is-current"));
});

test("no element carries a style but the custom properties", () => {
  const drawn = [
    drawView("playing-timed", { lyrics: timedLyrics() }),
    drawView("playing-timed", { lyrics: timedLyrics(), cells: LYRICS_ONLY }),
    drawView("playing-timed", {
      lyrics: timedLyrics(),
      artist: artistInfo(),
      cells: THREE,
    }),
    drawView("art-only"),
    drawView("idle", { wall: wallData("many") }),
  ];
  for (const root of drawn) {
    assert.deepEqual(inlineStyled(root), []);
  }
});

/** A root whose images never finish decoding until the test's clock says. */
function slowCovers() {
  const { dom, root } = makeRoot();
  dom.window.HTMLImageElement.prototype.decode = () => new Promise(() => {});
  return root;
}

/** The src of each cover image under `root`. */
function coverSrcs(root) {
  return [...root.querySelectorAll("img.art")].map((img) =>
    img.getAttribute("src"),
  );
}

test("a new track's cover waits on the page's timer, the caption changing at once", () => {
  // The art never empties on a track change: the old cover stays until the
  // new image decodes, or the hold's limit passes on the page's own timer.
  const root = slowCovers();
  const host = fakeHost();
  drawOn(root, "art-only", { host });
  const first = coverSrcs(root);
  const view = views["art-only"];
  const next = {
    ...view,
    key: "k_0a1b2c3d4e5f",
    track: { ...view.track, title: "Another Invented Song" },
  };
  draw(root, fallbackStep(next), next.state, {
    view: next,
    positionSeconds: 0,
    host,
  });
  assert.deepEqual(coverSrcs(root), first);
  assert.equal(
    text(root.querySelector(".caption-title")),
    "Another Invented Song",
  );
  host.advance(ART_HOLD_MS);
  assert.deepEqual(coverSrcs(root), ["/art/k_0a1b2c3d4e5f"]);
});

test("taking the Cover view down drops a cover waiting to be shown", () => {
  const root = slowCovers();
  const host = fakeHost();
  drawOn(root, "playing-timed", { host, lyrics: timedLyrics() });
  const view = views["playing-timed"];
  const next = { ...view, key: "k_0a1b2c3d4e5f" };
  const data = { view: next, positionSeconds: 0, host, lyrics: timedLyrics() };
  draw(root, fallbackStep(next), next.state, data);
  const waiting = host.pending();
  draw(root, fallbackStep(next), next.state, { ...data, cells: LYRICS_ONLY });
  assert.equal(host.pending(), waiting - 1);
});
