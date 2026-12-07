// draw() while a record is on its way: a cell whose view lacks only a
// record the `now` frame flags, and no fetch asking for it has settled,
// stays empty (no view, no note); it shows its note once the frame flags
// none or the fetch brought none, and fills in place when the record lands.
import assert from "node:assert/strict";
import test from "node:test";

import { parseAlbum } from "./album.js";
import {
  artistInfo,
  loadAlbums,
  loadSongs,
  loadViews,
  makeRoot,
  timedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { parseSong } from "./song.js";
import { fallbackStep } from "./steps.js";

const views = loadViews();
const ALL_SETTLED = { lyrics: true, artist: true, album: true, song: true };

/** Each record-backed view: the frame flags it reads, and its records. */
const CASES = {
  artist: {
    flags: { artist: true },
    records: () => ({ artist: artistInfo() }),
  },
  album: {
    flags: { album: true },
    records: () => ({ album: parseAlbum(loadAlbums().full) }),
  },
  song: {
    flags: { song: true },
    records: () => ({ song: parseSong(loadSongs().full) }),
  },
  "artist-album": {
    flags: { artist: true, album: true },
    records: () => ({ artist: artistInfo() }),
  },
};

/** Draw art-only, its flags as given, the setup Cover and `cell`, on `root`. */
function drawCell(root, cell, flags, extra) {
  const view = { ...views["art-only"], ...flags };
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds,
    cells: ["cover", cell],
    ...extra,
  });
  return root.querySelector(`.tile-${cell}`);
}

for (const [cell, { flags, records }] of Object.entries(CASES)) {
  test(`${cell}: a flagged record not yet settled leaves the cell empty`, () => {
    const tile = drawCell(makeRoot().root, cell, flags, {});
    assert.ok(tile);
    assert.equal(tile.querySelector(".cell-note"), null);
    assert.equal(tile.children.length, 0);
  });

  test(`${cell}: a flagged record whose fetch settled with none shows the note`, () => {
    const tile = drawCell(makeRoot().root, cell, flags, {
      settled: ALL_SETTLED,
    });
    assert.ok(tile.querySelector(".cell-note"));
    assert.equal(tile.children.length, 1);
  });

  test(`${cell}: a record the frame does not flag shows the note at once`, () => {
    const tile = drawCell(makeRoot().root, cell, {}, {});
    assert.ok(tile.querySelector(".cell-note"));
  });

  test(`${cell}: a record arriving fills the waiting cell in place`, () => {
    const { root } = makeRoot();
    const tile = drawCell(root, cell, flags, {});
    const tiles = [...root.children];
    drawCell(root, cell, flags, { ...records(), settled: ALL_SETTLED });
    assert.deepEqual([...root.children], tiles);
    assert.equal(root.querySelector(`.tile-${cell}`), tile);
    assert.equal(tile.querySelector(".cell-note"), null);
    assert.equal(tile.children.length, 1);
  });
}

/** Draw playing-timed in the default setup with `extra`; its Lyrics tile. */
function drawLyrics(extra) {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds,
    ...extra,
  });
  return root.querySelector(".tile-lyrics");
}

test("flagged lyrics on their way draw the pane, with no note", () => {
  const tile = drawLyrics({});
  assert.ok(tile.querySelector(".lyrics-pane"));
  assert.equal(tile.querySelector(".cell-note"), null);
});

test("flagged lyrics whose fetch brought none show the Lyrics cell's note", () => {
  const tile = drawLyrics({ settled: ALL_SETTLED });
  assert.equal(tile.querySelector(".lyrics-pane"), null);
  assert.equal(
    tile.querySelector(".cell-note").textContent,
    "No lyrics for this track",
  );
});

test("lyrics held stay drawn once their fetch has settled", () => {
  const tile = drawLyrics({ lyrics: timedLyrics(), settled: ALL_SETTLED });
  assert.ok(tile.querySelector(".lyrics-pane"));
  assert.equal(tile.querySelector(".cell-note"), null);
});

/** Draw `view` with Cover and Lyrics over cover and `extra`; the root. */
function drawOver(view, extra) {
  const { root } = makeRoot();
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds,
    cells: ["cover", "lyrics-over"],
    ...extra,
  });
  return root;
}

test("Lyrics over cover with lyrics on their way draws its pane over the blur", () => {
  const over = drawOver(views["playing-timed"], {}).querySelector(
    ".lyrics-over",
  );
  assert.equal(over.classList.contains("is-bare"), false);
  assert.ok(over.querySelector(".lyrics-pane"));
});

test("Lyrics over cover whose lyrics fetch brought none draws its cover alone", () => {
  const ended = { ...views["playing-timed"], ended: true };
  const root = drawOver(ended, { settled: ALL_SETTLED });
  const over = root.querySelector(".tile-lyrics-over > .lyrics-over");
  assert.ok(over.classList.contains("is-bare"));
  assert.ok(over.querySelector(".lyrics-over-backdrop > img"));
  assert.equal(over.querySelector(".lyrics-pane"), null);
  assert.equal(root.querySelector(".cell-note"), null);
  // With no pane to hold it, the caption shows the end.
  assert.ok(root.querySelector(".caption .caption-end"));
});

test("Lyrics over cover left bare takes its pane back when lyrics arrive late", () => {
  const view = views["playing-timed"];
  const { root } = makeRoot();
  const drawWith = (/** @type {object} */ extra) =>
    draw(root, fallbackStep(view), view.state, {
      view,
      positionSeconds: view.position_seconds,
      cells: ["cover", "lyrics-over"],
      settled: ALL_SETTLED,
      ...extra,
    });
  drawWith({});
  const over = root.querySelector(".tile-lyrics-over > .lyrics-over");
  assert.ok(over.classList.contains("is-bare"));
  drawWith({ lyrics: timedLyrics() });
  assert.equal(over.classList.contains("is-bare"), false);
  assert.ok(over.querySelector(".lyrics-pane"));
});
