// The tiles under the root: one section per cell, the layout a class on the
// root, rebuilt only for a new set of cells; and a cell with nothing to show
// holding its note, placed once and taken out once its view
// has something to show.
import assert from "node:assert/strict";
import test from "node:test";

import { makeRoot, text, watchMutations } from "./live_test_helpers.mjs";
import { clearTiles, placeNotes, placeTiles } from "./tiles.js";

const THREE = { shape: "three", tiles: ["cover", "lyrics", "artist"] };
const DEFAULT = { shape: "two", tiles: ["cover", "lyrics"] };

/** The root's classes, sorted. */
function classes(root) {
  return [...root.classList].sort();
}

test("one section per tile, in order, the shape on the root", () => {
  const { root } = makeRoot();
  const tiles = placeTiles(root, THREE, root.ownerDocument);
  assert.equal(tiles.length, 3);
  assert.deepEqual([...root.children], tiles);
  assert.deepEqual(
    tiles.map((tile) => [tile.tagName, tile.className]),
    [
      ["SECTION", "tile tile-cover"],
      ["SECTION", "tile tile-lyrics"],
      ["SECTION", "tile tile-artist"],
    ],
  );
  assert.deepEqual(classes(root), ["layout-split", "shape-three"]);
});

test("the same tiles are kept; new ones replace them and the shape", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const first = placeTiles(root, DEFAULT, doc);
  // An equal set from a fresh resolve keeps the very same sections.
  const again = placeTiles(
    root,
    { shape: "two", tiles: ["cover", "lyrics"] },
    doc,
  );
  assert.equal(again, first);
  const one = placeTiles(root, { shape: "one", tiles: ["cover"] }, doc);
  assert.notEqual(one[0], first[0]);
  assert.equal(root.children.length, 1);
  assert.deepEqual(classes(root), ["layout-split", "shape-one"]);
  // Same count, another view: rebuilt too.
  const swapped = placeTiles(
    root,
    { shape: "two", tiles: ["cover", "artist"] },
    doc,
  );
  assert.equal(swapped[1].className, "tile tile-artist");
  assert.equal(root.children.length, 2);
});

test("the tiles go after anything already in the root", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const other = doc.createElement("div");
  root.append(other);
  placeTiles(root, DEFAULT, doc);
  assert.equal(root.firstElementChild, other);
});

test("clearing takes the tiles and the shape class away", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const first = placeTiles(root, DEFAULT, doc);
  clearTiles(root);
  assert.equal(root.children.length, 0);
  assert.deepEqual(classes(root), ["layout-split"]);
  // Clearing twice, or a root never tiled, is harmless.
  clearTiles(root);
  clearTiles(makeRoot().root);
  const next = placeTiles(root, DEFAULT, doc);
  assert.notEqual(next[0], first[0]);
  assert.deepEqual(classes(root), ["layout-split", "shape-two"]);
});

test("the retired shapes and the size check are gone", async () => {
  const tiles = await import("./tiles.js");
  assert.equal("fitShape" in tiles, false);
  assert.equal("TILE_MIN_PX" in tiles, false);
});

test("a blank cell holds its note, in the dim note's class", () => {
  const { root } = makeRoot();
  const nodes = placeTiles(root, THREE, root.ownerDocument);
  placeNotes(nodes, THREE.tiles, ["lyrics", "artist"]);
  assert.equal(nodes[0].querySelector(".cell-note"), null);
  const notes = [...root.querySelectorAll(".tile > p.cell-note")];
  assert.deepEqual(
    notes.map((note) => [note.parentElement.className, note.textContent]),
    [
      ["tile tile-lyrics", "No lyrics for this track"],
      ["tile tile-artist", "No notes on this artist yet"],
    ],
  );
  assert.equal(root.querySelector("[style]"), null);
});

test("a note is placed once, and goes once its view has something", () => {
  const { dom, root } = makeRoot();
  const nodes = placeTiles(root, THREE, root.ownerDocument);
  placeNotes(nodes, THREE.tiles, ["lyrics"]);
  const note = root.querySelector(".cell-note");
  const changes = watchMutations(dom, root);
  // A frame with the same blank cells touches nothing.
  placeNotes(nodes, THREE.tiles, ["lyrics"]);
  assert.deepEqual(changes.take(), []);
  assert.equal(root.querySelector(".cell-note"), note);
  placeNotes(nodes, THREE.tiles, []);
  assert.equal(root.querySelector(".cell-note"), null);
  // Blank again, a fresh note is drawn.
  placeNotes(nodes, THREE.tiles, ["lyrics"]);
  assert.equal(
    text(root.querySelector(".cell-note")),
    "No lyrics for this track",
  );
});

const SVG_NS = "http://www.w3.org/2000/svg";
const EVERY_VIEW = [
  "lyrics",
  "artist",
  "album",
  "artist-album",
  "song",
  "facts",
];

test("each note draws its view's quiet line icon above its words", () => {
  const { root } = makeRoot();
  const resolved = { shape: "four", tiles: EVERY_VIEW };
  const nodes = placeTiles(root, resolved, root.ownerDocument);
  placeNotes(nodes, EVERY_VIEW, EVERY_VIEW);
  const drawings = nodes.map((tile) => {
    const note = tile.querySelector("p.cell-note");
    const icon = note.firstElementChild;
    assert.equal(icon.namespaceURI, SVG_NS);
    assert.equal(icon.getAttribute("class"), "cell-icon");
    assert.equal(icon.getAttribute("viewBox"), "0 0 24 24");
    assert.equal(icon.getAttribute("aria-hidden"), "true");
    assert.equal(icon.getAttribute("focusable"), "false");
    assert.ok(icon.children.length > 0);
    // The stylesheet strokes it; no inline style or paint (the relay's CSP).
    for (const part of icon.querySelectorAll("*")) {
      assert.equal(part.namespaceURI, SVG_NS);
      assert.equal(part.hasAttribute("style"), false);
      assert.equal(part.hasAttribute("fill"), false);
    }
    // The note's text is its words alone.
    assert.equal(note.lastChild.nodeType, note.TEXT_NODE);
    return icon.innerHTML;
  });
  assert.deepEqual(
    nodes.map((tile) => tile.querySelector(".cell-note").textContent),
    [
      "No lyrics for this track",
      "No notes on this artist yet",
      "No notes on this album yet",
      "No notes on this artist or album yet",
      "No notes on this song yet",
      "No play counts for this track",
    ],
  );
  // A drawing per view, no two alike.
  assert.equal(new Set(drawings).size, EVERY_VIEW.length);
  assert.equal(root.querySelector("[style]"), null);
});
