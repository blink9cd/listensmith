// Album notes: the `/album/<key>` answer checked, the playing track found by
// its title, and the Album and Artist and album views drawn from them.
import assert from "node:assert/strict";
import test from "node:test";

import { parseAlbum, playingIndex } from "./album.js";
import { albumPanel, artistAlbumView } from "./album_view.js";
import {
  artistInfo,
  loadAlbums,
  loadViews,
  makeRoot,
  text,
} from "./live_test_helpers.mjs";

const answers = loadAlbums();
const views = loadViews();
const VIEW = views["playing-timed"];

test("a full answer is kept, its fields copied", () => {
  const parsed = parseAlbum(answers.full);
  assert.deepEqual(parsed, {
    artist: "The Paper Lanterns",
    album: "Saltwater Almanac",
    year: 2019,
    summary:
      "An invented second album of slow harbor waltzes, recorded in a boathouse.",
    page_url: "https://en.wikipedia.org/wiki/Invented_Album_Page",
    tracks: answers.full.tracks,
  });
  assert.notEqual(parsed.tracks, answers.full.tracks);
});

test("a bare answer reads its missing fields as none", () => {
  assert.deepEqual(parseAlbum(answers.bare), {
    artist: "The Paper Lanterns",
    album: "Saltwater Almanac",
    year: null,
    summary: null,
    page_url: null,
    tracks: [],
  });
  const { tracks, ...noTracks } = answers.bare;
  assert.deepEqual(tracks, []);
  assert.deepEqual(parseAlbum(noTracks).tracks, []);
});

test("a malformed answer is refused, a stray field read as none", () => {
  for (const bad of [
    null,
    [],
    { ...answers.full, format: 2 },
    { ...answers.full, album: 3 },
    { ...answers.full, artist: null },
  ]) {
    assert.equal(parseAlbum(bad), null, JSON.stringify(bad));
  }
  const odd = parseAlbum({
    ...answers.full,
    year: "2019",
    summary: 4,
    page_url: false,
    tracks: ["Tide Tables", 7, null, "Lantern Song"],
  });
  assert.equal(odd.year, null);
  assert.equal(odd.summary, null);
  assert.equal(odd.page_url, null);
  assert.deepEqual(odd.tracks, ["Tide Tables", "Lantern Song"]);
  assert.deepEqual(parseAlbum({ ...answers.full, tracks: "x" }).tracks, []);
});

test("the playing track is found by its title, ignoring case and spaces", () => {
  const { tracks } = answers.full;
  assert.equal(playingIndex(tracks, "Harbor Lights at Noon"), 1);
  assert.equal(playingIndex(tracks, "  harbor lights AT noon "), 1);
  assert.equal(playingIndex(tracks, "A Song Not There"), -1);
  // A title listed twice lights its first.
  assert.equal(playingIndex(["Reprise", "Reprise"], "Reprise"), 0);
});

test("the Album view: cover, title, artist and year, summary, tracks", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const panel = albumPanel(doc, VIEW, parseAlbum(answers.full));
  assert.equal(panel.className, "album-panel");
  const cover = panel.querySelector("img.album-cover");
  assert.equal(cover.getAttribute("src"), `/art/${VIEW.key}`);
  assert.equal(cover.alt, "");
  assert.equal(text(panel.querySelector(".album-title")), "Saltwater Almanac");
  assert.equal(
    text(panel.querySelector(".album-meta")),
    "The Paper Lanterns · 2019",
  );
  assert.equal(
    text(panel.querySelector(".album-summary")),
    answers.full.summary,
  );
  const more = panel.querySelector("a.album-more");
  assert.equal(more.href, answers.full.page_url);
  assert.equal(text(more), "Read more");
  assert.equal(more.target, "_blank");
  assert.equal(more.rel, "noopener noreferrer");
  const items = [...panel.querySelectorAll(".album-tracks > li")];
  assert.deepEqual(items.map(text), answers.full.tracks);
  const lit = items.filter((item) => item.classList.contains("is-playing"));
  assert.deepEqual(lit.map(text), ["Harbor Lights at Noon"]);
  assert.equal(lit[0].getAttribute("aria-current"), "true");
});

test("a bare album draws only what it holds", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const noArt = { ...VIEW, art: false };
  const panel = albumPanel(doc, noArt, parseAlbum(answers.bare));
  assert.equal(panel.querySelector("img"), null);
  assert.equal(text(panel.querySelector(".album-meta")), "The Paper Lanterns");
  assert.equal(panel.querySelector(".album-summary"), null);
  assert.equal(panel.querySelector(".album-more"), null);
  assert.equal(panel.querySelector(".album-tracks"), null);
});

test("a page address that is not a web link draws no link", () => {
  const { root } = makeRoot();
  const notes = { ...parseAlbum(answers.full), page_url: "javascript:void 0" };
  const panel = albumPanel(root.ownerDocument, VIEW, notes);
  assert.equal(panel.querySelector("a"), null);
  assert.ok(panel.querySelector(".album-summary"));
});

test("a cover that fails to load is taken out", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const panel = albumPanel(doc, VIEW, parseAlbum(answers.full));
  panel.querySelector("img").dispatchEvent(new doc.defaultView.Event("error"));
  assert.equal(panel.querySelector("img"), null);
});

test("Artist and album holds the halves it has, in order", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const album = parseAlbum(answers.full);
  const both = artistAlbumView(doc, VIEW, artistInfo(), album);
  assert.equal(both.className, "artist-album");
  assert.deepEqual(
    [...both.children].map((half) => half.className),
    ["artist-panel", "album-panel"],
  );
  const artistOnly = artistAlbumView(doc, VIEW, artistInfo(), undefined);
  assert.deepEqual(
    [...artistOnly.children].map((half) => half.className),
    ["artist-panel"],
  );
  const albumOnly = artistAlbumView(doc, VIEW, undefined, album);
  assert.deepEqual(
    [...albumOnly.children].map((half) => half.className),
    ["album-panel"],
  );
});
