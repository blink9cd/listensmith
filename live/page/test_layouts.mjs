// Setups: a list of one to four distinct views, its length naming
// the layout; which one the page shows (the address, else the stored one,
// else Cover and Lyrics); the address rewritten to carry it; a layout
// changed keeping the first cells; and each cell's view with nothing to
// show named, never replaced.
import assert from "node:assert/strict";
import test from "node:test";

import {
  CELL_NOTES,
  DEFAULT_CELLS,
  SHAPES,
  VIEWS,
  cellsInSearch,
  chooseCells,
  isSetup,
  resolveTiles,
  searchWithCells,
  shapeOf,
  withCount,
} from "./layouts.js";

/** Everything a track can have, each flag set to `value`. */
function all(value) {
  return {
    lyrics: value,
    artist: value,
    album: value,
    facts: value,
    song: value,
  };
}

test("four layouts, named by their cell counts, and the eleven views", () => {
  assert.deepEqual(SHAPES, ["one", "two", "three", "four"]);
  assert.deepEqual(
    [1, 2, 3, 4].map((n) => shapeOf(VIEWS.slice(0, n))),
    ["one", "two", "three", "four"],
  );
  assert.deepEqual(VIEWS, [
    "lyrics",
    "cover",
    "artist",
    "facts",
    "album",
    "artist-album",
    "lyrics-over",
    "wall",
    "status",
    "song",
    "history",
  ]);
  assert.ok(Object.isFrozen(SHAPES));
  assert.ok(Object.isFrozen(VIEWS));
});

test("the default is Two: Cover, then Lyrics", () => {
  assert.deepEqual(DEFAULT_CELLS, ["cover", "lyrics"]);
  assert.ok(Object.isFrozen(DEFAULT_CELLS));
});

test("a setup is one to four distinct known views", () => {
  assert.equal(isSetup(["cover"]), true);
  assert.equal(isSetup(["cover", "lyrics", "album", "song"]), true);
  assert.equal(isSetup([]), false);
  assert.equal(isSetup(["cover", "lyrics", "album", "song", "wall"]), false);
  assert.equal(isSetup(["cover", "cover"]), false);
  assert.equal(isSetup(["cover", "kitchen"]), false);
  assert.equal(isSetup(["cover", 3]), false);
  assert.equal(isSetup("cover"), false);
  assert.equal(isSetup(null), false);
});

test("cellsInSearch reads ?cells= in cell order, or null", () => {
  assert.deepEqual(cellsInSearch("?cells=cover,lyrics,album,song"), [
    "cover",
    "lyrics",
    "album",
    "song",
  ]);
  // An encoded comma reads the same.
  assert.deepEqual(cellsInSearch("?cells=wall%2Cstatus"), ["wall", "status"]);
  assert.equal(cellsInSearch(""), null);
  assert.equal(cellsInSearch("?awake=always"), null);
  assert.equal(cellsInSearch("?cells="), null);
  // Anything invalid is ignored as a whole.
  assert.equal(cellsInSearch("?cells=cover,kitchen"), null);
  assert.equal(cellsInSearch("?cells=cover,cover"), null);
  assert.equal(cellsInSearch("?cells=a,b,c,d,e"), null);
});

test("chooseCells: the address first, which is then to be stored", () => {
  assert.deepEqual(chooseCells("?cells=album,song", ["wall"]), {
    cells: ["album", "song"],
    fromAddress: true,
  });
});

test("chooseCells: else the stored setup, else the default", () => {
  assert.deepEqual(chooseCells("", ["wall", "status", "cover"]), {
    cells: ["wall", "status", "cover"],
    fromAddress: false,
  });
  assert.deepEqual(chooseCells("?cells=nope", ["wall"]), {
    cells: ["wall"],
    fromAddress: false,
  });
  const fallback = chooseCells("", null);
  assert.deepEqual(fallback, {
    cells: ["cover", "lyrics"],
    fromAddress: false,
  });
  // A copy, so a later change never edits the default.
  fallback.cells.push("wall");
  assert.deepEqual(DEFAULT_CELLS, ["cover", "lyrics"]);
});

test("chooseCells ignores an old ?layout= link", () => {
  assert.deepEqual(chooseCells("?layout=Kitchen", null).cells, [
    "cover",
    "lyrics",
  ]);
});

test("searchWithCells sets cells with plain commas, keeping the rest as is", () => {
  assert.equal(searchWithCells("", ["cover", "lyrics"]), "?cells=cover,lyrics");
  assert.equal(
    searchWithCells("?awake=always&cells=wall&x=a+b%20c", ["album", "song"]),
    "?awake=always&cells=album,song&x=a+b%20c",
  );
  assert.equal(
    searchWithCells("?awake=always", ["wall"]),
    "?awake=always&cells=wall",
  );
});

test("searchWithCells drops ?layout= and a repeated cells key", () => {
  assert.equal(
    searchWithCells("?layout=Kitchen&cells=wall&cells=song&layout", ["cover"]),
    "?cells=cover",
  );
  // An encoded key is still the key; a malformed one is kept as it is.
  assert.equal(
    searchWithCells("?%6Cayout=Den&%E0=1&&b", ["cover"]),
    "?%E0=1&b&cells=cover",
  );
});

test("withCount keeps the first cells, in order, dropping from the end", () => {
  assert.deepEqual(withCount(["album", "song", "wall", "cover"], 2), [
    "album",
    "song",
  ]);
  assert.deepEqual(withCount(["album", "song"], 2), ["album", "song"]);
});

test("withCount fills an added cell with the first view not shown", () => {
  assert.deepEqual(withCount(["cover", "lyrics"], 4), [
    "cover",
    "lyrics",
    "artist",
    "facts",
  ]);
  assert.deepEqual(withCount(["lyrics"], 2), ["lyrics", "cover"]);
});

test("resolveTiles draws every cell, its shape from its count", () => {
  const cells = ["cover", "lyrics", "artist", "song"];
  assert.deepEqual(resolveTiles(cells, all(true)), {
    shape: "four",
    tiles: cells,
    blank: [],
    waiting: [],
  });
});

test("a view with nothing to show stays, named blank", () => {
  const cells = ["lyrics", "artist", "album"];
  assert.deepEqual(resolveTiles(cells, all(false)), {
    shape: "three",
    tiles: cells,
    blank: ["lyrics", "artist", "album"],
    waiting: [],
  });
});

test("each view's need: what makes it blank", () => {
  const none = all(false);
  const blank = (view, available) =>
    resolveTiles([view], available).blank.length === 1;
  assert.equal(blank("lyrics", none), true);
  assert.equal(blank("lyrics", { ...none, lyrics: true }), false);
  assert.equal(blank("artist", { ...none, artist: true }), false);
  assert.equal(blank("album", { ...none, album: true }), false);
  assert.equal(blank("song", { ...none, song: true }), false);
  assert.equal(blank("facts", none), true);
  assert.equal(blank("facts", { ...none, facts: true }), false);
  // Either half is enough for Artist and album.
  assert.equal(blank("artist-album", none), true);
  assert.equal(blank("artist-album", { ...none, artist: true }), false);
  assert.equal(blank("artist-album", { ...none, album: true }), false);
});

test("a view lacking only a loading record waits, neither drawn nor blank", () => {
  const none = all(false);
  const loading = { artist: true, album: true, song: true };
  const cells = ["artist", "album", "song", "facts"];
  assert.deepEqual(resolveTiles(cells, none, loading), {
    shape: "four",
    tiles: cells,
    blank: ["facts"],
    waiting: ["artist", "album", "song"],
  });
  // Nothing loading: blank, as before.
  assert.deepEqual(resolveTiles(["artist"], none, {}).waiting, []);
});

test("Artist and album waits only while neither half is held", () => {
  const none = all(false);
  const waits = (available, loading) =>
    resolveTiles(["artist-album"], available, loading).waiting.length === 1;
  assert.equal(waits(none, { artist: true }), true);
  assert.equal(waits(none, { album: true }), true);
  // One half held draws that half while the other loads.
  assert.equal(waits({ ...none, artist: true }, { album: true }), false);
  assert.equal(waits({ ...none, album: true }, { artist: true }), false);
});

test("Cover, Lyrics over cover, Recent wall, Status, and History are never blank", () => {
  const cells = ["cover", "lyrics-over", "wall", "status"];
  assert.deepEqual(resolveTiles(cells, all(false)).blank, []);
  assert.deepEqual(resolveTiles(["history"], all(false)).blank, []);
});

test("a missing album, facts, or song flag reads as false", () => {
  const roundOne = { lyrics: true, artist: true };
  assert.deepEqual(resolveTiles(["album", "facts", "song"], roundOne).blank, [
    "album",
    "facts",
    "song",
  ]);
});

test("resolveTiles copies its cells", () => {
  const cells = ["cover", "lyrics"];
  const resolved = resolveTiles(cells, all(true));
  assert.notEqual(resolved.tiles, cells);
});

test("each view that can be blank has its note", () => {
  assert.deepEqual(CELL_NOTES, {
    lyrics: "No lyrics for this track",
    artist: "No notes on this artist yet",
    album: "No notes on this album yet",
    "artist-album": "No notes on this artist or album yet",
    song: "No notes on this song yet",
    facts: "No play counts for this track",
  });
  assert.ok(Object.isFrozen(CELL_NOTES));
});
