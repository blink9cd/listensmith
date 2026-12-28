// draw() with round two's views in the tiles: Track facts, Album, Artist and
// album, Song, Status, Lyrics over cover, and Recent wall; each drawing its
// note when it has nothing to show, rebuilt only for its
// own inputs, taken down with its tile, and drawn with no inline style. Recent wall is test_render_wall_tile.mjs.
import assert from "node:assert/strict";
import test from "node:test";

import { parseAlbum } from "./album.js";
import { factsLines, parseFacts } from "./facts.js";
import {
  artistInfo,
  fakeHost,
  loadAlbums,
  loadFacts,
  loadSongs,
  loadStatus,
  loadViews,
  makeRoot,
  text,
  timedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { parseSong } from "./song.js";
import { parseStatus } from "./status.js";
import { fallbackStep, recordsKeeper } from "./steps.js";

const views = loadViews();
const albums = loadAlbums();
const facts = loadFacts();
const statuses = loadStatus();
const songs = loadSongs();
const NOW = new Date(2026, 10, 23, 9, 30).getTime();
const ALBUM = parseAlbum(albums.full);

/** Draw fixture view `name` (or a view object) on `root` with `extra`. */
function drawOn(root, name, extra) {
  const view = typeof name === "string" ? views[name] : name;
  const data = {
    view,
    positionSeconds: view.position_seconds ?? 0,
    epochMs: NOW,
    ...extra,
  };
  return draw(root, fallbackStep(view), view.state, data);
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

/** Every element under `root` whose style holds anything but a custom property. */
function inlineStyled(root) {
  return [...root.querySelectorAll("[style]")].filter((node) =>
    [...node.style].some((name) => !name.startsWith("--")),
  );
}

test("draw answers the tiles it drew, none for idle", () => {
  const { root } = makeRoot();
  const tiles = drawOn(root, "playing-timed", { lyrics: timedLyrics() });
  assert.deepEqual(tiles, ["cover", "lyrics"]);
  assert.deepEqual(drawOn(root, "idle", {}), []);
});

test("Four draws four tiles under its shape class", () => {
  const { root } = makeRoot();
  const grid = ["cover", "facts", "status", "wall"];
  drawOn(root, "playing-timed", { cells: grid });
  assert.ok(root.classList.contains("shape-four"));
  assert.deepEqual(tileViews(root), [
    "tile tile-cover",
    "tile tile-facts",
    "tile tile-status",
    "tile tile-wall",
  ]);
  assert.deepEqual(inlineStyled(root), []);
});

test("Track facts: the cover and the play-count lines, once the answer is held", () => {
  const { root } = makeRoot();
  const one = ["facts"];
  drawOn(root, "playing-timed", { cells: one });
  const before = root.querySelector(".facts-panel");
  assert.equal(before.querySelectorAll(".facts-line").length, 0);
  // The same inputs again keep the very same panel.
  drawOn(root, "playing-timed", { cells: one });
  assert.equal(root.querySelector(".facts-panel"), before);
  const counted = parseFacts(facts.counted);
  drawOn(root, "playing-timed", { cells: one, facts: counted });
  const after = root.querySelector(".facts-panel");
  assert.notEqual(after, before);
  assert.deepEqual(
    [...after.querySelectorAll(".facts-line")].map(text),
    factsLines(counted, NOW),
  );
});

test("Track facts redraws when the day turns, for First play today", () => {
  const { root } = makeRoot();
  const one = ["facts"];
  const today = new Date(2026, 10, 23, 8).getTime() / 1000;
  const held = { ...parseFacts(facts.single), firstPlayed: today };
  drawOn(root, "playing-timed", { cells: one, facts: held });
  assert.equal(
    text(root.querySelector(".facts-line:last-child")),
    "First play today",
  );
  const tomorrow = new Date(2026, 10, 24, 0, 1).getTime();
  drawOn(root, "playing-timed", {
    cells: one,
    facts: held,
    epochMs: tomorrow,
  });
  assert.equal(
    text(root.querySelector(".facts-line:last-child")),
    "First played Nov 23, 2026",
  );
});

test("Track facts reads the page's clock when no epoch is given", () => {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  const data = {
    view,
    positionSeconds: 0,
    cells: ["facts"],
    facts: parseFacts(facts.counted),
  };
  draw(root, fallbackStep(view), view.state, data);
  assert.equal(root.querySelectorAll(".facts-line").length, 4);
});

test("no facts (a 503 or any failed fetch) draws no counts and no first play", () => {
  const { root } = makeRoot();
  const one = ["facts"];
  // A failed fetch leaves the keeper holding nothing for the key.
  drawOn(root, "playing-timed", { cells: one, facts: undefined });
  const panel = root.querySelector(".facts-panel");
  assert.equal(panel.querySelectorAll(".facts-line").length, 0);
  assert.doesNotMatch(text(panel), /play|\b0\b/);
});

test("Track facts asked and given no good answer says so; a later answer replaces it", () => {
  const { root } = makeRoot();
  const one = ["facts"];
  // Still asking: the lines' place is empty.
  drawOn(root, "playing-timed", { cells: one });
  assert.equal(root.querySelector(".facts-none"), null);
  drawOn(root, "playing-timed", { cells: one, factsFailed: true });
  const panel = root.querySelector(".facts-panel");
  assert.ok(panel.querySelector(".facts-cover"));
  assert.equal(
    text(panel.querySelector(".facts-none")),
    "No play counts for this track",
  );
  // The tile is not empty: it draws no cell note.
  assert.deepEqual(notes(root), []);
  const counted = parseFacts(facts.counted);
  drawOn(root, "playing-timed", { cells: one, facts: counted });
  assert.equal(root.querySelector(".facts-none"), null);
  assert.equal(root.querySelectorAll(".facts-line").length, 4);
});

test("no album, song, or status answer draws none of their content", () => {
  const { root } = makeRoot();
  const grid = ["album", "song", "status", "cover"];
  drawOn(root, "playing-timed", { cells: grid });
  assert.equal(root.querySelector(".album-panel"), null);
  assert.equal(root.querySelector(".song-panel"), null);
  assert.deepEqual(notes(root), [
    ["tile tile-album", "No notes on this album yet"],
    ["tile tile-song", "No notes on this song yet"],
  ]);
  assert.equal(root.querySelector(".status-piece"), null);
  assert.equal(text(root.querySelector(".status-empty")), "No status yet");
});

test("a view with no key has no Track facts", () => {
  const { root } = makeRoot();
  const view = { ...views["playing-timed"] };
  delete view.key;
  const tiles = drawOn(root, view, {
    cells: ["facts", "status"],
  });
  // The cell stays, with its note; only Status is drawn.
  assert.deepEqual(tiles, ["status"]);
  assert.equal(root.querySelectorAll(":scope > .tile").length, 2);
  assert.deepEqual(notes(root), [
    ["tile tile-facts", "No play counts for this track"],
  ]);
});

test("Album: its notes, the playing track lit; none held, its note", () => {
  const { root } = makeRoot();
  const one = ["album", "status"];
  assert.deepEqual(drawOn(root, "playing-timed", { cells: one }), ["status"]);
  assert.ok(root.classList.contains("shape-two"));
  assert.deepEqual(notes(root), [
    ["tile tile-album", "No notes on this album yet"],
  ]);
  drawOn(root, "playing-timed", { cells: one, album: ALBUM });
  const panel = root.querySelector(".tile-album .album-panel");
  assert.ok(panel);
  assert.deepEqual(notes(root), []);
  assert.equal(
    text(panel.querySelector(".is-playing")),
    views["playing-timed"].track.title,
  );
  drawOn(root, "playing-timed", { cells: one, album: ALBUM });
  assert.equal(root.querySelector(".album-panel"), panel);
});

test("the same album answer merged again keeps the Album view", () => {
  const { root } = makeRoot();
  const keeper = recordsKeeper();
  const ticket = keeper.ask({ lyrics: false });
  const fetched = { album: albums.full };
  const one = ["album"];
  let records = keeper.merge({}, fetched, ticket);
  drawOn(root, "playing-timed", { cells: one, ...records });
  const panel = root.querySelector(".album-panel");
  // A heartbeat, a pause or a seek merges the same answer again.
  records = keeper.merge(records, fetched, ticket);
  drawOn(root, "playing-timed", { cells: one, ...records });
  assert.equal(root.querySelector(".album-panel"), panel);
});

/**
 * A root whose track lists scroll: each element keeps the scrollTop set on
 * it (jsdom's is always 0), the list sits 100 px down and 200 px tall, and
 * the lit track 500 px down and 20 px tall. A scrollIntoView call, which
 * would scroll every ancestor, is recorded.
 */
function scrollingRoot() {
  const { dom, root } = makeRoot();
  const proto = dom.window.HTMLElement.prototype;
  const tops = new WeakMap();
  Object.defineProperty(proto, "scrollTop", {
    configurable: true,
    get() {
      return tops.get(this) ?? 0;
    },
    set(value) {
      tops.set(this, value);
    },
  });
  proto.getBoundingClientRect = function () {
    if (this.classList.contains("album-tracks")) {
      return { top: 100, height: 200 };
    }
    return this.classList.contains("is-playing")
      ? { top: 500, height: 20 }
      : { top: 0, height: 0 };
  };
  const intoView = [];
  proto.scrollIntoView = function () {
    intoView.push(this);
  };
  return { root, intoView };
}

// The lit track's middle (510) less the list's middle (200), from the top.
const CENTERED = 310;

test("the lit track is centered in its list once, scrolling nothing else", () => {
  const { root, intoView } = scrollingRoot();
  const one = ["album"];
  drawOn(root, "playing-timed", { cells: one, album: ALBUM });
  const list = root.querySelector(".album-tracks");
  assert.equal(list.scrollTop, CENTERED);
  assert.deepEqual(intoView, []);
  // A scroll position set after the build stays: the next draw rebuilds nothing and scrolls nothing.
  list.scrollTop = 42;
  drawOn(root, "playing-timed", { cells: one, album: ALBUM });
  assert.equal(root.querySelector(".album-tracks").scrollTop, 42);
  // A title the list lacks lights nothing and scrolls nothing.
  const other = {
    ...views["playing-timed"],
    track: { ...views["playing-timed"].track, title: "Not Listed" },
  };
  drawOn(root, other, { cells: one, album: ALBUM });
  assert.equal(root.querySelector(".is-playing"), null);
  assert.equal(root.querySelector(".album-tracks").scrollTop, 0);
});

test("Artist and album centers its album half's lit track too", () => {
  const { root, intoView } = scrollingRoot();
  const one = ["artist-album"];
  const data = { cells: one, artist: artistInfo(), album: ALBUM };
  drawOn(root, "playing-timed", data);
  const list = root.querySelector(".artist-album .album-tracks");
  assert.equal(list.scrollTop, CENTERED);
  list.scrollTop = 42;
  drawOn(root, "playing-timed", data);
  assert.equal(list.scrollTop, 42);
  assert.deepEqual(intoView, []);
});

test("Artist and album: the halves held, side by side in one view", () => {
  const { root } = makeRoot();
  const one = ["artist-album"];
  // Neither held: nothing to show, so its note.
  assert.deepEqual(drawOn(root, "playing-timed", { cells: one }), []);
  assert.deepEqual(notes(root), [
    ["tile tile-artist-album", "No notes on this artist or album yet"],
  ]);
  drawOn(root, "playing-timed", { cells: one, artist: artistInfo() });
  const halves = () =>
    [...root.querySelector(".artist-album").children].map((n) => n.className);
  assert.deepEqual(halves(), ["artist-panel"]);
  drawOn(root, "playing-timed", {
    cells: one,
    artist: artistInfo(),
    album: ALBUM,
  });
  assert.deepEqual(halves(), ["artist-panel", "album-panel"]);
});

test("Song: its notes once held; none held, its note", () => {
  const { root } = makeRoot();
  const pair = ["song", "status"];
  assert.deepEqual(drawOn(root, "playing-timed", { cells: pair }), ["status"]);
  const song = parseSong(songs.full);
  drawOn(root, "playing-timed", { cells: pair, song });
  const panel = root.querySelector(".tile-song > .song-panel");
  assert.ok(panel);
  assert.equal(root.querySelectorAll(".song-credit").length, 3);
  drawOn(root, "playing-timed", { cells: pair, song });
  assert.equal(root.querySelector(".song-panel"), panel);
});

test("Status: each piece as given; before an answer, says so", () => {
  const { root } = makeRoot();
  const one = ["status"];
  drawOn(root, "playing-timed", { cells: one });
  assert.equal(text(root.querySelector(".status-empty")), "No status yet");
  drawOn(root, "playing-timed", {
    cells: one,
    status: parseStatus(statuses.four),
  });
  assert.equal(root.querySelectorAll(".status-piece").length, 4);
});

test("Status: a slow piece's time gains its day once midnight passes", () => {
  const { root } = makeRoot();
  const answered = new Date(2026, 2, 1, 23, 50).getTime();
  const slow = { as_of: answered / 1000, verdict: "healthy" };
  const status = parseStatus({
    format: 1,
    pieces: [{ name: "Store", verdict: "healthy", rows: [], slow }],
  });
  const noteAt = (minutes) => {
    const epochMs = answered + minutes * 60000;
    drawOn(root, "playing-timed", { cells: ["status"], status, epochMs });
    return text(root.querySelector(".status-slow"));
  };
  assert.ok(noteAt(5).endsWith("as of 11:50 PM"));
  assert.ok(noteAt(15).endsWith("as of yesterday at 11:50 PM"));
});

test("Lyrics over cover: the cover full-bleed, the lyrics over it", () => {
  const { root } = makeRoot();
  const host = fakeHost();
  const one = ["lyrics-over"];
  drawOn(root, "playing-timed", { cells: one, lyrics: timedLyrics(), host });
  const over = root.querySelector(".tile-lyrics-over > .lyrics-over");
  assert.ok(over);
  const backdrop = over.querySelector(".lyrics-over-backdrop > img");
  assert.equal(
    backdrop.getAttribute("src"),
    `/art/${views["playing-timed"].key}`,
  );
  assert.equal(backdrop.alt, "");
  const pane = over.querySelector(".lyrics-pane");
  assert.ok(pane);
  // No Cover tile beside it: it shows the title and the timer (E1).
  assert.ok(pane.classList.contains("has-footer"));
  assert.ok(pane.querySelector(".is-current"));
  // Drawn again, nothing is rebuilt.
  drawOn(root, "playing-timed", { cells: one, lyrics: timedLyrics(), host });
  assert.equal(root.querySelector(".lyrics-over-backdrop > img"), backdrop);
  assert.deepEqual(inlineStyled(root), []);
});

test("Lyrics over cover beside a Cover tile has no footer, and holds the end", () => {
  const { root } = makeRoot();
  const pair = ["cover", "lyrics-over"];
  const ended = { ...views["playing-timed"], ended: true };
  drawOn(root, ended, { cells: pair, lyrics: timedLyrics() });
  const pane = root.querySelector(".lyrics-over .lyrics-pane");
  assert.equal(pane.classList.contains("has-footer"), false);
  // Its pane shows the end, so the caption does not.
  assert.equal(root.querySelector(".caption-end"), null);
});

test("Lyrics over cover without lyrics draws its cover alone, no note", () => {
  const { root } = makeRoot();
  const cells = ["lyrics-over", "status"];
  const tiles = drawOn(root, "art-only", { cells });
  assert.deepEqual(tiles, ["lyrics-over", "status"]);
  const over = root.querySelector(".tile-lyrics-over > .lyrics-over");
  assert.ok(over.classList.contains("is-bare"));
  assert.equal(
    over.querySelector(".lyrics-over-backdrop > img").getAttribute("src"),
    `/art/${views["art-only"].key}`,
  );
  assert.equal(over.querySelector(".lyrics-pane"), null);
  assert.deepEqual(notes(root), []);
  // Lyrics arriving draw over the same cover, sharp no longer.
  const view = { ...views["playing-timed"], key: views["art-only"].key };
  drawOn(root, view, { cells, lyrics: timedLyrics() });
  assert.equal(root.querySelector(".lyrics-over"), over);
  assert.equal(over.classList.contains("is-bare"), false);
  assert.ok(over.querySelector(".lyrics-pane"));
  // And gone again, the pane goes with them.
  drawOn(root, "art-only", { cells });
  assert.ok(over.classList.contains("is-bare"));
  assert.equal(over.querySelector(".lyrics-pane"), null);
});

test("a bare Lyrics over cover leaves the end to the caption", () => {
  const { root } = makeRoot();
  const ended = { ...views["art-only"], ended: true };
  drawOn(root, ended, { cells: ["cover", "lyrics-over"] });
  assert.ok(root.querySelector(".caption .caption-end"));
});

test("Lyrics over cover with no art, or art that fails, is plain dark", () => {
  const { dom, root } = makeRoot();
  const one = ["lyrics-over"];
  const noArt = { ...views["playing-timed"], art: false };
  drawOn(root, noArt, { cells: one, lyrics: timedLyrics() });
  assert.equal(root.querySelector(".lyrics-over-backdrop img"), null);
  drawOn(root, "playing-timed", { cells: one, lyrics: timedLyrics() });
  const img = root.querySelector(".lyrics-over-backdrop img");
  img.dispatchEvent(new dom.window.Event("error"));
  assert.equal(root.querySelector(".lyrics-over-backdrop img"), null);
});

test("Lyrics and Lyrics over cover may share a setup, each its own pane", () => {
  const { root } = makeRoot();
  const pair = ["lyrics", "lyrics-over"];
  drawOn(root, "playing-timed", { cells: pair, lyrics: timedLyrics() });
  assert.equal(root.querySelectorAll(".lyrics-pane").length, 2);
  // Swapped away, the second pane goes with its tile.
  drawOn(root, "playing-timed", {
    cells: ["lyrics", "cover"],
    lyrics: timedLyrics(),
  });
  assert.equal(root.querySelectorAll(".lyrics-pane").length, 1);
  assert.equal(root.querySelector(".lyrics-over"), null);
});
