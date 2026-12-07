// The current line and word of timed lyrics for a position in milliseconds,
// and when the outro gap mark after the last sung line starts.
import assert from "node:assert/strict";
import test from "node:test";

import { timedLyrics } from "./live_test_helpers.mjs";
import { OUTRO_GAP_FALLBACK_MS, currentLine, outroGapMs } from "./lyrics.js";

const { lines } = timedLyrics();

test("before the first line there is no current line", () => {
  assert.deepEqual(currentLine(lines, 11999), { line: -1, word: -1 });
});

test("no lines at all is no current line", () => {
  assert.deepEqual(currentLine([], 5000), { line: -1, word: -1 });
});

test("on a line's first stamp, its first word is current", () => {
  assert.deepEqual(currentLine(lines, 12000), { line: 0, word: 0 });
});

test("between two lines, the earlier stays current, on its last word", () => {
  assert.deepEqual(currentLine(lines, 20000), { line: 0, word: 1 });
});

test("on a word mid-line, that word is current", () => {
  assert.deepEqual(currentLine(lines, 61600), { line: 2, word: 2 });
});

test("a line with an empty word list highlights whole", () => {
  assert.deepEqual(currentLine(lines, 31000), { line: 1, word: -1 });
});

test("a line with no word list at all highlights whole", () => {
  assert.deepEqual(currentLine(lines, 95000), { line: 3, word: -1 });
});

test("a line whose first word starts after the line is wordless until it", () => {
  const late = [{ ms: 1000, text: "a b", words: [{ ms: 1500, text: "a" }] }];
  assert.deepEqual(currentLine(late, 1200), { line: 0, word: -1 });
});

test("the outro gap mark follows the last line by the median gap", () => {
  // Gaps of 18, 30, and 30 seconds: the median is 30.
  assert.equal(outroGapMs(lines), 90000 + 30000);
});

test("an even count of gaps takes the middle two's mean", () => {
  const even = [0, 1000, 4000, 9000, 10000].map((ms) => ({ ms, text: "x" }));
  // Gaps 1000, 3000, 5000, 1000: sorted, the middle two are 1000 and 3000.
  assert.equal(outroGapMs(even), 10000 + 2000);
});

test("fewer than two lines fall back to OUTRO_GAP_FALLBACK_MS", () => {
  assert.equal(OUTRO_GAP_FALLBACK_MS, 4000);
  assert.equal(outroGapMs([{ ms: 5000, text: "x" }]), 9000);
  assert.equal(outroGapMs([]), 4000);
});

test("a median gap of 0 or less falls back to OUTRO_GAP_FALLBACK_MS", () => {
  // Duplicate stamps: every gap is 0, so the last line would never be current.
  const same = [
    { ms: 5000, text: "x" },
    { ms: 5000, text: "y" },
  ];
  assert.equal(outroGapMs(same), 5000 + OUTRO_GAP_FALLBACK_MS);
  // Stamps out of order: a negative median.
  const back = [
    { ms: 9000, text: "x" },
    { ms: 5000, text: "y" },
  ];
  assert.equal(outroGapMs(back), 5000 + OUTRO_GAP_FALLBACK_MS);
});
