// The fallback step for each fixture view.
import assert from "node:assert/strict";
import test from "node:test";

import { loadAlbums, loadSongs, loadViews } from "./live_test_helpers.mjs";
import {
  fallbackStep,
  lyricsRetimed,
  recordStates,
  recordsKeeper,
  recordsWanted,
  settledWith,
} from "./steps.js";

const views = loadViews();
const albums = loadAlbums();
const songs = loadSongs();

const EXPECTED = {
  "playing-timed": "timed",
  "paused-untimed": "untimed",
  "artist-panel": "artist",
  "art-only": "art",
  idle: "idle",
  stale: "timed",
  ended: "timed",
};

test("every fixture view is covered by the table", () => {
  assert.deepEqual(Object.keys(views).sort(), Object.keys(EXPECTED).sort());
});

for (const [name, step] of Object.entries(EXPECTED)) {
  test(`${name} falls to ${step}`, () => {
    assert.equal(fallbackStep(views[name]), step);
  });
}

test("a non-idle state with no track is idle", () => {
  assert.equal(fallbackStep({ state: "playing" }), "idle");
});

test("untimed lyrics outrank the artist panel", () => {
  const view = { ...views["artist-panel"], lyrics: "untimed" };
  assert.equal(fallbackStep(view), "untimed");
});

test("a view asks for the artist record when the relay's artist flag says so", () => {
  const view = { ...views["playing-timed"], artist: true, artist_panel: false };
  assert.deepEqual(recordsWanted(view), {
    lyrics: true,
    artist: true,
    album: false,
    song: false,
  });
  // The step still follows artist_panel: lyrics, so no artist step.
  assert.equal(fallbackStep(view), "timed");
});

test("an older relay with no artist flag still asks when artist_panel is set", () => {
  // The fixture carries the relay's `artist` flag; an older relay sent none.
  const view = { ...views["artist-panel"], artist_panel: true };
  delete view.artist;
  assert.equal("artist" in view, false);
  assert.deepEqual(recordsWanted(view), {
    lyrics: false,
    artist: true,
    album: false,
    song: false,
  });
});

test("an artist flag of false asks for no record, whatever artist_panel says", () => {
  const view = { ...views["art-only"], artist: false, artist_panel: true };
  assert.deepEqual(recordsWanted(view), {
    lyrics: false,
    artist: false,
    album: false,
    song: false,
  });
  assert.deepEqual(recordsWanted(views["art-only"]), {
    lyrics: false,
    artist: false,
    album: false,
    song: false,
  });
});

test("the same key with a new lyrics offset is retimed", () => {
  const before = { ...views["playing-timed"], lyrics_offset_ms: 0 };
  const after = { ...before, lyrics_offset_ms: 250 };
  assert.equal(lyricsRetimed(before, after), true);
  assert.equal(lyricsRetimed(after, before), true);
});

test("a missing lyrics offset reads as 0", () => {
  const bare = views["playing-timed"];
  assert.equal("lyrics_offset_ms" in bare, false);
  assert.equal(lyricsRetimed(bare, { ...bare, lyrics_offset_ms: 0 }), false);
  assert.equal(lyricsRetimed(bare, { ...bare, lyrics_offset_ms: -250 }), true);
  assert.equal(lyricsRetimed({ ...bare, lyrics_offset_ms: 500 }, bare), true);
});

test("the same offset, a new key, or no key is never a retime", () => {
  const view = { ...views["playing-timed"], lyrics_offset_ms: 250 };
  assert.equal(lyricsRetimed(view, { ...view }), false);
  const other = { ...view, key: "k_other0000001", lyrics_offset_ms: 500 };
  assert.equal(lyricsRetimed(view, other), false);
  const idle = { state: "idle" };
  assert.equal(lyricsRetimed(idle, { ...idle, lyrics_offset_ms: 250 }), false);
});

test("the same key with an incremented lyrics_rev triggers a re-fetch", () => {
  const v0 = views["playing-timed"];
  assert.equal("lyrics_rev" in v0, false);
  const v1 = { ...v0, lyrics: "timed", lyrics_rev: 1 };
  const v2 = { ...v0, lyrics: "timed", lyrics_rev: 2 };
  assert.equal(lyricsRetimed(v0, v1), true);
  assert.equal(lyricsRetimed(v1, v2), true);
  assert.equal(lyricsRetimed(v1, { ...v1 }), false);
  assert.equal(lyricsRetimed(v0, { ...v0, lyrics_rev: 0 }), false);
  assert.equal(lyricsRetimed(v1, { ...v2, key: "k_other0000001" }), false);
});

const LYRICS = { lyrics: true, artist: true };

test("only the newest lyrics request is adopted, whatever order they land in", () => {
  const keeper = recordsKeeper();
  const older = keeper.ask(LYRICS); // the 250 ms nudge
  const newer = keeper.ask(LYRICS); // the 500 ms nudge, sent while 250 is pending
  let held = {};
  // The newer answer lands first, then the older one late.
  held = keeper.merge(held, { lyrics: { at: 500 } }, newer);
  held = keeper.merge(held, { lyrics: { at: 250 } }, older);
  assert.deepEqual(held, {
    lyrics: { at: 500 },
    artist: undefined,
    album: undefined,
    song: undefined,
  });
});

test("an older request's late answer still brings its artist record", () => {
  const keeper = recordsKeeper();
  const older = keeper.ask(LYRICS);
  keeper.ask(LYRICS);
  const artist = { name: "a" };
  const held = keeper.merge({}, { lyrics: { at: 0 }, artist }, older);
  assert.deepEqual(held, {
    lyrics: undefined,
    artist,
    album: undefined,
    song: undefined,
  });
});

test("the newest answer without lyrics keeps the lyrics already held", () => {
  const keeper = recordsKeeper();
  const ticket = keeper.ask(LYRICS);
  const held = {
    lyrics: { at: 0 },
    artist: { name: "a" },
    album: undefined,
    song: undefined,
  };
  assert.deepEqual(keeper.merge(held, {}, ticket), held);
});

test("a request wanting no lyrics never outdates a pending lyrics one", () => {
  const keeper = recordsKeeper();
  const lyrics = keeper.ask(LYRICS);
  const artistOnly = keeper.ask({ lyrics: false, artist: true });
  const artist = { name: "a" };
  let held = keeper.merge({}, { artist }, artistOnly);
  held = keeper.merge(held, { lyrics: { at: 0 } }, lyrics);
  assert.deepEqual(held, {
    lyrics: { at: 0 },
    artist,
    album: undefined,
    song: undefined,
  });
});

test("a view whose album flag is true asks for the album notes", () => {
  const view = { ...views["playing-timed"], album: true };
  assert.equal(recordsWanted(view).album, true);
  // Missing, as from a relay before round two, reads as false.
  assert.equal(recordsWanted(views["playing-timed"]).album, false);
  assert.equal(recordsWanted({ ...view, album: "yes" }).album, false);
});

test("album notes are checked as they are merged, and kept from any answer", () => {
  const keeper = recordsKeeper();
  const older = keeper.ask(LYRICS);
  keeper.ask(LYRICS);
  const notes = albums.full;
  let held = keeper.merge({}, { album: notes }, older);
  assert.equal(held.album.album, "Saltwater Almanac");
  // A malformed answer brings nothing and keeps what was held.
  held = keeper.merge(held, { album: { format: 2 } }, older);
  assert.equal(held.album.album, "Saltwater Almanac");
  assert.equal(
    keeper.merge({}, { album: { format: 2 } }, older).album,
    undefined,
  );
});

test("a view whose song flag is true asks for the song notes", () => {
  const view = { ...views["playing-timed"], song: true };
  assert.equal(recordsWanted(view).song, true);
  assert.equal(recordsWanted(views["playing-timed"]).song, false);
});

test("song notes are checked as they are merged, and kept from any answer", () => {
  const keeper = recordsKeeper();
  const ticket = keeper.ask(LYRICS);
  let held = keeper.merge({}, { song: songs.full }, ticket);
  assert.equal(held.song.title, "Harbor Lights at Noon");
  held = keeper.merge(held, { song: { format: 2 } }, ticket);
  assert.equal(held.song.title, "Harbor Lights at Noon");
  // A 404, a 503, or a network error reaches the merge as undefined.
  held = keeper.merge(held, { song: undefined, album: undefined }, ticket);
  assert.equal(held.song.title, "Harbor Lights at Noon");
});

test("merging the same fetched answer again keeps the same parsed notes", () => {
  // main.js merges on every frame with a key; a fresh object each time
  // would rebuild every view whose signature holds the album or song.
  const keeper = recordsKeeper();
  const ticket = keeper.ask(LYRICS);
  const fetched = { album: albums.full, song: songs.full };
  const once = keeper.merge({}, fetched, ticket);
  const twice = keeper.merge(once, fetched, ticket);
  assert.equal(twice.album, once.album);
  assert.equal(twice.song, once.song);
  // A new answer (another object) is parsed afresh.
  const again = keeper.merge(twice, { album: { ...albums.full } }, ticket);
  assert.notEqual(again.album, once.album);
  assert.deepEqual(again.album, once.album);
});

test("a flagged record is loading until a fetch asking for it settles", () => {
  const view = { ...views["playing-timed"], artist: true, album: true };
  assert.deepEqual(recordStates(view, {}, {}), {
    lyrics: "loading",
    artist: "loading",
    album: "loading",
    song: "none",
  });
  // Settled with nothing (a 404, a refusal, a network error, a malformed
  // answer): none. Held: held, settled or not.
  const settled = { lyrics: true, artist: true, album: false, song: false };
  assert.deepEqual(recordStates(view, { lyrics: {} }, settled), {
    lyrics: "held",
    artist: "none",
    album: "loading",
    song: "none",
  });
});

test("a record the frame does not flag is none at once, a held one held", () => {
  const view = views["art-only"];
  assert.deepEqual(recordStates(view, { song: {} }, {}), {
    lyrics: "none",
    artist: "none",
    album: "none",
    song: "held",
  });
});

test("settledWith adds what a resolved fetch asked for, keeping the rest", () => {
  const wants = { lyrics: false, artist: true, album: false, song: true };
  const first = settledWith({}, wants);
  assert.deepEqual(first, {
    lyrics: false,
    artist: true,
    album: false,
    song: true,
  });
  assert.deepEqual(
    settledWith(first, {
      lyrics: true,
      artist: false,
      album: true,
      song: false,
    }),
    { lyrics: true, artist: true, album: true, song: true },
  );
});

test("recordsKeeper.settle ignores stale lyrics tickets while settling other records", () => {
  const keeper = recordsKeeper();
  const wants = { lyrics: true, artist: true, album: false, song: true };
  const older = keeper.ask(wants);
  const newer = keeper.ask(wants);

  // Older request settles late: lyrics must stay unsettled, artist/song settle.
  const afterOlder = keeper.settle({}, wants, older);
  assert.deepEqual(afterOlder, {
    lyrics: false,
    artist: true,
    album: false,
    song: true,
  });

  // Newer request settles: lyrics now becomes settled.
  const afterNewer = keeper.settle(afterOlder, wants, newer);
  assert.deepEqual(afterNewer, {
    lyrics: true,
    artist: true,
    album: false,
    song: true,
  });
});
