// The lyrics header: one line above the lyrics naming their kind, and where
// the song is in them, counting only the lines that have words.
import assert from "node:assert/strict";
import test from "node:test";

import { timedLyrics, untimedLyrics } from "./live_test_helpers.mjs";
import { COUNTDOWN_MIN_MS, lyricsHeader } from "./lyrics_header.js";

/**
 * Invented timed lyrics: four sung lines with a blank one between the second
 * and third, the first starting at 0:20. The median gap is five seconds, so
 * the outro gap mark becomes current at 0:55.
 */
const SONG = {
  kind: "timed",
  lines: [
    { ms: 20000, text: "Lanterns low", words: [] },
    { ms: 25000, text: "Over the harbor wall" },
    { ms: 30000, text: "" },
    { ms: 45000, text: "Noon light on the water" },
    { ms: 50000, text: "Ferry bells" },
  ],
};

/** The header for SONG at each position, by position. */
function songAt(...positions) {
  return positions.map((ms) => lyricsHeader(SONG, ms));
}

test("a countdown needs ten seconds to go", () => {
  assert.equal(COUNTDOWN_MIN_MS, 10000);
});

test("before the first line, far off, counts down to it", () => {
  assert.equal(
    lyricsHeader(timedLyrics(), 0),
    "Word-synced lyrics · starts in 0:12",
  );
  assert.deepEqual(songAt(0, 7500), [
    "Line-synced lyrics · starts in 0:20",
    "Line-synced lyrics · starts in 0:13",
  ]);
});

test("the countdown holds at exactly ten seconds to go", () => {
  assert.deepEqual(songAt(10000), ["Line-synced lyrics · starts in 0:10"]);
});

test("before the first line, nearer than ten seconds, gives the count", () => {
  assert.deepEqual(songAt(10001, 19499), [
    "Line-synced lyrics · 4 lines",
    "Line-synced lyrics · 4 lines",
  ]);
});

test("a position before 0:00 counts down too", () => {
  assert.deepEqual(songAt(-1000), ["Line-synced lyrics · starts in 0:21"]);
});

test("during a line, names it among the sung lines", () => {
  assert.deepEqual(songAt(20000, 26000, 45000, 50000, 54999), [
    "Line-synced lyrics · line 1 of 4",
    "Line-synced lyrics · line 2 of 4",
    "Line-synced lyrics · line 3 of 4",
    "Line-synced lyrics · line 4 of 4",
    "Line-synced lyrics · line 4 of 4",
  ]);
});

test("in a long gap, counts down to the next line", () => {
  assert.deepEqual(songAt(30000, 35000), [
    "Line-synced lyrics · next line in 0:15",
    "Line-synced lyrics · next line in 0:10",
  ]);
});

test("in a gap nearer than ten seconds to its end, keeps the last line", () => {
  assert.deepEqual(songAt(35001, 44499), [
    "Line-synced lyrics · line 2 of 4",
    "Line-synced lyrics · line 2 of 4",
  ]);
});

test("after the last line, once its outro mark is current, gives the count", () => {
  assert.deepEqual(songAt(55000, 600000), [
    "Line-synced lyrics · 4 lines",
    "Line-synced lyrics · 4 lines",
  ]);
});

test("a song ending on a blank line gives the count after it", () => {
  const lyrics = {
    kind: "timed",
    lines: [
      { ms: 0, text: "Lanterns low" },
      { ms: 5000, text: "Ferry bells" },
      { ms: 9000, text: " " },
    ],
  };
  assert.equal(lyricsHeader(lyrics, 0), "Line-synced lyrics · line 1 of 2");
  assert.equal(lyricsHeader(lyrics, 9000), "Line-synced lyrics · 2 lines");
});

test("a line whose stamped words are all blank is not counted", () => {
  const lyrics = {
    kind: "timed",
    lines: [
      { ms: 0, text: "Lanterns low" },
      {
        ms: 4000,
        text: "x",
        words: [
          // @ts-expect-error: malformed word entry without string text
          { ms: 4000, text: null },
          { ms: 4200, text: "" },
        ],
      },
      { ms: 8000, text: "Ferry bells" },
    ],
  };
  assert.equal(lyricsHeader(lyrics, 8000), "Line-synced lyrics · line 2 of 2");
});

test("word-timed lyrics label the header as Word-synced lyrics", () => {
  const lyrics = {
    kind: "timed",
    lines: [
      {
        ms: 0,
        text: "Lanterns low",
        words: [
          { ms: 0, text: "Lanterns" },
          { ms: 500, text: "low" },
        ],
      },
    ],
  };
  assert.equal(lyricsHeader(lyrics, 100), "Word-synced lyrics · line 1 of 1");
});

test("one sung line reads as one line, not lines", () => {
  const lyrics = { kind: "timed", lines: [{ ms: 5000, text: "Ferry bells" }] };
  assert.equal(lyricsHeader(lyrics, 0), "Line-synced lyrics · 1 line");
});

test("timed lyrics with no lines, or lines that are not a list, count none", () => {
  assert.equal(
    lyricsHeader({ kind: "timed", lines: [] }, 0),
    "Line-synced lyrics · 0 lines",
  );
  // @ts-expect-error: the relay's JSON is data, so a broken record is tested
  const broken = lyricsHeader({ kind: "timed", lines: null }, 0);
  assert.equal(broken, "Line-synced lyrics · 0 lines");
});

test("untimed lyrics count their lines with text", () => {
  assert.equal(lyricsHeader(untimedLyrics(), 0), "Untimed lyrics · 3 lines");
  const spaced = { kind: "untimed", text: "\nNight ferry\n  \r\nSlow sound\n" };
  assert.equal(lyricsHeader(spaced, 0), "Untimed lyrics · 2 lines");
  const one = { kind: "untimed", text: "Waltz until morning" };
  assert.equal(lyricsHeader(one, 0), "Untimed lyrics · 1 line");
});

test("untimed lyrics whose text is not a string count none", () => {
  // @ts-expect-error: the relay's JSON is data, so a broken record is tested
  const header = lyricsHeader({ kind: "untimed", text: null }, 0);
  assert.equal(header, "Untimed lyrics · 0 lines");
});

test("no lyrics have no header", () => {
  assert.equal(lyricsHeader({ kind: "none" }, 0), "");
});
