// Podcast-aware wording and smart Episode Notes fallback on the live page:
// empty-state notes for podcast tiles, the "Episode notes" label on the song
// panel, and rendering Episode Notes in the lyrics tile when a podcast has no
// transcript and no separate song tile is visible.
import assert from "node:assert/strict";
import test from "node:test";

import { cellNote, PODCAST_CELL_NOTES, resolveTiles } from "./layouts.js";
import {
  loadViews,
  makeRoot,
  text,
  timedLyrics,
  untimedLyrics,
  watchMutations,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { parseSong, songPanel } from "./song.js";
import { fallbackStep, recordsKeeper, recordsWanted } from "./steps.js";
import { placeNotes, placeTiles } from "./tiles.js";

const views = loadViews();
const ALL_SETTLED = { lyrics: true, artist: true, album: true, song: true };

/** A podcast `now` view based on the art-only fixture. */
function podcastView(overrides = {}) {
  return {
    ...views["art-only"],
    track: {
      artist: "Harbor Weekly",
      title: "Episode 14: Winter Tides",
      media_type: "podcast",
    },
    ...overrides,
  };
}

/** A parsed `/song/<key>` payload carrying plain-text episode notes. */
function episodeNotes(overrides = {}) {
  return parseSong({
    format: 1,
    artist: "Harbor Weekly",
    title: "Episode 14: Winter Tides",
    writers: [],
    producers: [],
    featuring: [],
    summary: "A plain-text walkthrough of winter tidal gauges and buoys.",
    page_url: null,
    ...overrides,
  });
}

/** Draw `view` on `root` with `extra`. */
function drawView(root, view, extra = {}) {
  return draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds ?? 0,
    ...extra,
  });
}

test("recordsWanted asks for /song/<key> on a podcast view with song: true", () => {
  const view = podcastView({ lyrics: "none", song: true });
  assert.deepEqual(recordsWanted(view), {
    lyrics: false,
    artist: false,
    album: false,
    song: true,
  });
});

test("PODCAST_CELL_NOTES and cellNote override lyrics, artist, and song for podcasts", () => {
  assert.ok(Object.isFrozen(PODCAST_CELL_NOTES));
  assert.equal(cellNote("lyrics", "podcast"), "No transcript for this episode");
  assert.equal(cellNote("artist", "podcast"), "No show notes");
  assert.equal(cellNote("song", "podcast"), "No episode notes");
  // Other views keep their standard wording even for podcasts.
  assert.equal(cellNote("album", "podcast"), "No notes on this album yet");
  assert.equal(cellNote("facts", "podcast"), "No play counts for this track");
  // Music and missing media_type keep their exact existing wording.
  assert.equal(cellNote("lyrics", "music"), "No lyrics for this track");
  assert.equal(cellNote("artist", "music"), "No notes on this artist yet");
  assert.equal(cellNote("song", undefined), "No notes on this song yet");
});

test("resolveTiles marks lyrics as waiting when loading.lyrics is true", () => {
  const available = {
    lyrics: false,
    artist: false,
    album: false,
    facts: true,
    song: false,
  };
  const resolved = resolveTiles(["cover", "lyrics"], available, {
    lyrics: true,
  });
  assert.deepEqual(resolved.waiting, ["lyrics"]);
  assert.deepEqual(resolved.blank, []);
});

test("songPanel renders an Episode notes label as plain text only when given", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const rawHtml = "<b>Bold</b> & <script>alert(1)</script>";
  const notes = episodeNotes({ summary: rawHtml });

  const podcastPanel = songPanel(doc, notes, "Episode notes");
  assert.equal(
    text(podcastPanel.querySelector(".song-label")),
    "Episode notes",
  );
  const summaryNode = podcastPanel.querySelector(".song-summary");
  assert.equal(summaryNode.textContent, rawHtml);
  assert.equal(summaryNode.querySelector("b"), null);
  assert.equal(summaryNode.querySelector("script"), null);

  const musicPanel = songPanel(doc, notes);
  assert.equal(musicPanel.querySelector(".song-label"), null);
});

test("placeNotes updates wording when media_type switches and stays silent otherwise", () => {
  const { dom, root } = makeRoot();
  const resolved = { shape: "three", tiles: ["lyrics", "artist", "song"] };
  const nodes = placeTiles(root, resolved, root.ownerDocument);

  placeNotes(nodes, resolved.tiles, resolved.tiles, "music");
  assert.deepEqual(
    nodes.map((tile) => tile.querySelector(".cell-note").textContent),
    [
      "No lyrics for this track",
      "No notes on this artist yet",
      "No notes on this song yet",
    ],
  );

  // Switching to podcast replaces the note text in place.
  placeNotes(nodes, resolved.tiles, resolved.tiles, "podcast");
  assert.deepEqual(
    nodes.map((tile) => tile.querySelector(".cell-note").textContent),
    ["No transcript for this episode", "No show notes", "No episode notes"],
  );

  // Repeated call with the same media_type touches nothing.
  const changes = watchMutations(dom, root);
  placeNotes(nodes, resolved.tiles, resolved.tiles, "podcast");
  assert.deepEqual(changes.take(), []);
});

test("podcast empty states draw podcast-aware notes on lyrics, artist, and song tiles", () => {
  const { root } = makeRoot();
  drawView(root, podcastView({ lyrics: "none", artist: false, song: false }), {
    cells: ["lyrics", "artist", "song"],
    settled: ALL_SETTLED,
  });
  assert.equal(
    root.querySelector(".tile-lyrics .cell-note").textContent,
    "No transcript for this episode",
  );
  assert.equal(
    root.querySelector(".tile-artist .cell-note").textContent,
    "No show notes",
  );
  assert.equal(
    root.querySelector(".tile-song .cell-note").textContent,
    "No episode notes",
  );
});

test("podcast song tile shows Episode notes heading; music song tile does not", () => {
  const { root } = makeRoot();
  const notes = episodeNotes();
  drawView(root, podcastView({ song: true }), {
    cells: ["cover", "song"],
    song: notes,
    settled: ALL_SETTLED,
  });
  assert.equal(
    text(root.querySelector(".tile-song .song-label")),
    "Episode notes",
  );
  assert.equal(
    text(root.querySelector(".tile-song .song-summary")),
    notes.summary,
  );

  const music = {
    ...views["playing-timed"],
    lyrics: "none",
    song: true,
  };
  drawView(root, music, {
    cells: ["cover", "song"],
    song: notes,
    settled: ALL_SETTLED,
  });
  assert.equal(root.querySelector(".tile-song .song-label"), null);
});

test("smart fallback: waits while /song loads, then renders Episode notes in lyrics tile", () => {
  const { root } = makeRoot();
  const view = podcastView({ lyrics: "none", song: true, ended: true });

  // While /song/<key> is still loading, lyrics tile stays empty (no empty-note flash).
  const waitingDrawn = drawView(root, view, {
    cells: ["cover", "lyrics"],
  });
  assert.deepEqual(waitingDrawn, ["cover"]);
  const lyricsTile = root.querySelector(".tile-lyrics");
  assert.equal(lyricsTile.querySelector(".cell-note"), null);
  assert.equal(lyricsTile.querySelector(".song-panel"), null);

  // Once Episode Notes land, lyrics tile renders the Episode notes panel.
  const notes = episodeNotes();
  const drawn = drawView(root, view, {
    cells: ["cover", "lyrics"],
    song: notes,
    settled: ALL_SETTLED,
  });
  assert.deepEqual(drawn, ["cover", "lyrics"]);
  assert.equal(lyricsTile.querySelector(".cell-note"), null);
  assert.equal(lyricsTile.querySelector(".lyrics-pane"), null);
  assert.equal(text(lyricsTile.querySelector(".song-label")), "Episode notes");
  assert.equal(text(lyricsTile.querySelector(".song-summary")), notes.summary);
  // With no lyrics pane drawn, the Cover caption holds the end mark.
  assert.ok(root.querySelector(".tile-cover .caption-end"));
});

test("smart fallback: settled with no song shows No transcript for this episode", () => {
  const { root } = makeRoot();
  const view = podcastView({ lyrics: "none", song: true });
  drawView(root, view, {
    cells: ["cover", "lyrics"],
    settled: ALL_SETTLED,
  });
  const lyricsTile = root.querySelector(".tile-lyrics");
  assert.equal(lyricsTile.querySelector(".song-panel"), null);
  assert.equal(
    lyricsTile.querySelector(".cell-note").textContent,
    "No transcript for this episode",
  );
});

test("music tracks with song notes do not fall back into the lyrics tile", () => {
  const { root } = makeRoot();
  const music = { ...views["playing-timed"], lyrics: "none", song: true };
  drawView(root, music, {
    cells: ["cover", "lyrics"],
    song: episodeNotes(),
    settled: ALL_SETTLED,
  });
  const lyricsTile = root.querySelector(".tile-lyrics");
  assert.equal(lyricsTile.querySelector(".song-panel"), null);
  assert.equal(
    lyricsTile.querySelector(".cell-note").textContent,
    "No lyrics for this track",
  );
});

test("no duplicate Episode notes when both lyrics and song tiles are visible", () => {
  const { root } = makeRoot();
  const view = podcastView({ lyrics: "none", song: true });
  const notes = episodeNotes();

  // Start in default ["cover", "lyrics"] with fallback active.
  drawView(root, view, {
    cells: ["cover", "lyrics"],
    song: notes,
    settled: ALL_SETTLED,
  });
  assert.ok(root.querySelector(".tile-lyrics .song-panel"));

  // Switch to ["cover", "lyrics", "song"]: Episode notes live only in tile-song.
  drawView(root, view, {
    cells: ["cover", "lyrics", "song"],
    song: notes,
    settled: ALL_SETTLED,
  });
  const lyricsTile = root.querySelector(".tile-lyrics");
  const songTile = root.querySelector(".tile-song");
  assert.equal(lyricsTile.querySelector(".song-panel"), null);
  assert.equal(
    lyricsTile.querySelector(".cell-note").textContent,
    "No transcript for this episode",
  );
  assert.equal(text(songTile.querySelector(".song-label")), "Episode notes");
  assert.equal(text(songTile.querySelector(".song-summary")), notes.summary);
});

test("timed or untimed transcript replaces Episode notes fallback automatically", () => {
  const { root } = makeRoot();
  const notes = episodeNotes();

  // Start with Episode notes fallback in the lyrics tile.
  drawView(root, podcastView({ lyrics: "none", song: true }), {
    cells: ["cover", "lyrics"],
    song: notes,
    settled: ALL_SETTLED,
  });
  const lyricsTile = root.querySelector(".tile-lyrics");
  assert.ok(lyricsTile.querySelector(".song-panel"));
  assert.equal(lyricsTile.querySelector(".lyrics-pane"), null);

  // Live synced transcript arrives: switches to lyrics-pane and drops song-panel.
  drawView(root, podcastView({ lyrics: "timed", song: true }), {
    cells: ["cover", "lyrics"],
    song: notes,
    lyrics: timedLyrics(),
    settled: ALL_SETTLED,
  });
  assert.equal(lyricsTile.querySelector(".song-panel"), null);
  assert.equal(
    lyricsTile.querySelector(".lyrics-pane")?.getAttribute("aria-label"),
    "Transcript",
  );

  // Untimed transcript also takes precedence over Episode notes.
  drawView(root, podcastView({ lyrics: "untimed", song: true }), {
    cells: ["cover", "lyrics"],
    song: notes,
    lyrics: untimedLyrics(),
    settled: ALL_SETTLED,
  });
  assert.equal(lyricsTile.querySelector(".song-panel"), null);
  assert.ok(lyricsTile.querySelector(".lyrics-pane"));

  // Going back to a podcast with no transcript drops lyrics-pane and restores Episode notes.
  drawView(root, podcastView({ lyrics: "none", song: true }), {
    cells: ["cover", "lyrics"],
    song: notes,
    settled: ALL_SETTLED,
  });
  assert.equal(lyricsTile.querySelector(".lyrics-pane"), null);
  assert.equal(text(lyricsTile.querySelector(".song-label")), "Episode notes");
});

test("out-of-order lyrics responses do not flip settled.lyrics or flash empty state", () => {
  const { root } = makeRoot();
  const view = podcastView({ lyrics: "timed", song: false });
  const keeper = recordsKeeper();
  const wants = recordsWanted(view);

  // Request 1 starts, then a retime/revision starts Request 2 before Request 1 resolves.
  const older = keeper.ask(wants);
  const newer = keeper.ask(wants);
  let records = {};
  let settled = {};

  // Request 1 lands late (empty/stale): must NOT mark lyrics settled or flash empty note.
  records = keeper.merge(records, { lyrics: undefined }, older);
  settled = keeper.settle(settled, wants, older);
  assert.equal(settled.lyrics, false);
  drawView(root, view, { cells: ["cover", "lyrics"], ...records, settled });
  const lyricsTile = root.querySelector(".tile-lyrics");
  assert.equal(lyricsTile.querySelector(".cell-note"), null);

  // Request 2 lands with the fresh transcript: renders without flashing empty state.
  records = keeper.merge(records, { lyrics: timedLyrics() }, newer);
  settled = keeper.settle(settled, wants, newer);
  assert.equal(settled.lyrics, true);
  drawView(root, view, { cells: ["cover", "lyrics"], ...records, settled });
  assert.ok(lyricsTile.querySelector(".lyrics-pane"));
  assert.equal(lyricsTile.querySelector(".cell-note"), null);
});
