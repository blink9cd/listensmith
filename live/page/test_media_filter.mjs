// Pure media-type filtering for live views, `/recent` payloads, and the idle
// wall's memoized filter cache.
import assert from "node:assert/strict";
import test from "node:test";

import { idleWall } from "./idle_wall.js";
import {
  filterNowView,
  filterRecent,
  matchesMediaFilter,
} from "./media_filter.js";

const MUSIC_VIEW = {
  state: "playing",
  key: "k-music",
  track: { artist: "Band", title: "Song", media_type: "music" },
};
const LEGACY_MUSIC_VIEW = {
  state: "playing",
  key: "k-legacy",
  track: { artist: "Band", title: "Old Song" },
};
const PODCAST_VIEW = {
  state: "playing",
  key: "k-pod",
  track: { artist: "Host", title: "Episode 1", media_type: "podcast" },
};
const IDLE_VIEW = { state: "idle" };

test("matchesMediaFilter handles both, music, and podcasts including missing media_type", () => {
  assert.equal(matchesMediaFilter("music", "both"), true);
  assert.equal(matchesMediaFilter("podcast", "both"), true);
  assert.equal(matchesMediaFilter(undefined, "both"), true);

  assert.equal(matchesMediaFilter("music", "music"), true);
  assert.equal(matchesMediaFilter(undefined, "music"), true);
  assert.equal(matchesMediaFilter("podcast", "music"), false);

  assert.equal(matchesMediaFilter("podcast", "podcasts"), true);
  assert.equal(matchesMediaFilter("music", "podcasts"), false);
  assert.equal(matchesMediaFilter(undefined, "podcasts"), false);
});

test("filterNowView passes matching views and turns excluded tracks idle", () => {
  assert.equal(filterNowView(MUSIC_VIEW, "both"), MUSIC_VIEW);
  assert.equal(filterNowView(PODCAST_VIEW, "both"), PODCAST_VIEW);
  assert.equal(filterNowView(IDLE_VIEW, "music"), IDLE_VIEW);
  assert.equal(filterNowView(IDLE_VIEW, "podcasts"), IDLE_VIEW);

  assert.equal(filterNowView(MUSIC_VIEW, "music"), MUSIC_VIEW);
  assert.equal(filterNowView(LEGACY_MUSIC_VIEW, "music"), LEGACY_MUSIC_VIEW);
  assert.deepEqual(filterNowView(PODCAST_VIEW, "music"), { state: "idle" });

  assert.equal(filterNowView(PODCAST_VIEW, "podcasts"), PODCAST_VIEW);
  assert.deepEqual(filterNowView(MUSIC_VIEW, "podcasts"), { state: "idle" });
  assert.deepEqual(filterNowView(LEGACY_MUSIC_VIEW, "podcasts"), {
    state: "idle",
  });
});

test("filterRecent filters albums, last, and tracks and preserves undefined/both", () => {
  assert.equal(filterRecent(undefined, "music"), undefined);
  const sample = {
    albums: [
      { key: "k1" },
      { key: "k2", media_type: "podcast" },
      { key: "k3", media_type: "music" },
      null,
    ],
    last: {
      title: "Episode 1",
      artist: "Host",
      ago_seconds: 10,
      media_type: "podcast",
    },
    tracks: [
      {
        title: "Episode 1",
        artist: "Host",
        album: "Show",
        ago_seconds: 10,
        cover_key: "k2",
        media_type: "podcast",
      },
      {
        title: "Song",
        artist: "Band",
        album: "Album",
        ago_seconds: 60,
        cover_key: "k1",
      },
      "bad-entry",
    ],
  };

  assert.equal(filterRecent(sample, "both"), sample);

  const musicOnly = filterRecent(sample, "music");
  assert.deepEqual(musicOnly, {
    albums: [{ key: "k1" }, { key: "k3", media_type: "music" }],
    tracks: [sample.tracks[1]],
  });

  const podcastsOnly = filterRecent(sample, "podcasts");
  assert.deepEqual(podcastsOnly, {
    albums: [{ key: "k2", media_type: "podcast" }],
    last: sample.last,
    tracks: [sample.tracks[0]],
  });

  // Minimal answer with no albums, last, or tracks omits absent sections.
  assert.deepEqual(filterRecent({}, "music"), {});
});

test("idleWall filters recent answers and memoizes per (recent, filter)", async () => {
  const answer = {
    albums: [{ key: "k1" }, { key: "k2", media_type: "podcast" }],
    last: {
      title: "Episode 1",
      artist: "Host",
      ago_seconds: 5,
      media_type: "podcast",
    },
  };
  const now = 0;
  const wall = idleWall(() => {}, {
    fetchRecent: async () => answer,
    now: () => now,
    every: () => () => {},
    after: () => () => {},
    screen: () => ({ width: 800, height: 600 }),
  });
  // Before any answer arrives, filtered data has 0 albums.
  assert.equal(wall.answer(0, "podcasts").recent, undefined);
  assert.equal(wall.data(0, "podcasts").grid.cols, 0);

  wall.sync(true);
  await new Promise((resolve) => setImmediate(resolve));

  const both = wall.answer(10, "both").recent;
  assert.equal(both, answer);

  const firstMusic = wall.answer(20, "music").recent;
  const secondMusic = wall.answer(30, "music").recent;
  // Memoized: identical reference across frames avoids DOM rebuilds.
  assert.equal(firstMusic, secondMusic);
  assert.deepEqual(firstMusic, { albums: [{ key: "k1" }] });

  const podData = wall.data(40, "podcasts");
  assert.deepEqual(podData.recent, {
    albums: [{ key: "k2", media_type: "podcast" }],
    last: answer.last,
  });
  assert.equal(podData.grid.cols, 1);
  assert.equal(podData.grid.rows, 1);
});
