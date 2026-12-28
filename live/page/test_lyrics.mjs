// The current line and word of timed lyrics for a position in milliseconds,
// and when the outro gap mark after the last sung line starts.
import assert from "node:assert/strict";
import test from "node:test";

import { timedLyrics } from "./live_test_helpers.mjs";
import {
  LINE_LEAD_MS,
  OUTRO_GAP_FALLBACK_MS,
  WORD_FALLBACK_DURATION_MS,
  bgActive,
  currentLine,
  gapProgress,
  isWordless,
  lastStarted,
  lineStartMs,
  outroGapMs,
  validWords,
  wordFill,
} from "./lyrics.js";

const { lines } = timedLyrics();

test("before the first line's early lead there is no current line", () => {
  assert.equal(LINE_LEAD_MS, 500);
  assert.deepEqual(currentLine(lines, 11499), { line: -1, word: -1 });
});

test("a sung line activates early while its words keep their true stamps", () => {
  assert.deepEqual(currentLine(lines, 11500), { line: 0, word: -1 });
  assert.deepEqual(currentLine(lines, 11999), { line: 0, word: -1 });
  assert.deepEqual(currentLine(lines, 12000), { line: 0, word: 0 });
});

test("a tight gap clamps the lead to half the gap so lines do not overlap", () => {
  const tight = [
    { ms: 1000, text: "first" },
    { ms: 1300, text: "second" },
    { ms: 1300, text: "same" },
  ];
  assert.equal(lineStartMs(tight, 0), 500);
  assert.equal(lineStartMs(tight, 1), 1150);
  assert.equal(lineStartMs(tight, 2), 1300);
  assert.deepEqual(currentLine(tight, 1149), { line: 0, word: -1 });
  assert.deepEqual(currentLine(tight, 1150), { line: 1, word: -1 });
});

test("a first line near zero clamps its lead at zero and wordless marks do not lead", () => {
  const withMarks = [
    { ms: 0, text: "" },
    { ms: 300, text: "early" },
    { ms: 2000, text: "   " },
    { ms: 5000, text: "after" },
  ];
  assert.equal(lineStartMs(withMarks, 0), 0);
  assert.equal(lineStartMs(withMarks, 1), 150);
  assert.equal(lineStartMs(withMarks, 2), 2000);
  assert.equal(lineStartMs(withMarks, 3), 4500);
  assert.equal(lineStartMs([{ ms: 300, text: "solo" }], 0), 0);
  assert.equal(lineStartMs([{ ms: 0, text: "at zero" }], 0), 0);
});

test("lineStartMs handles word-only lines and non-string text without throwing", () => {
  const wordOnly = [
    { ms: 0, text: "" },
    { ms: 3000, text: "", words: [{ ms: 3000, text: "Harbor" }] },
  ];
  assert.equal(lineStartMs(wordOnly, 1), 2500);
  const nonString = [
    /** @type {any} */ ({ ms: 2000, text: undefined }),
    /** @type {any} */ ({ ms: 4000, text: null }),
  ];
  assert.equal(lineStartMs(nonString, 0), 2000);
  assert.equal(lineStartMs(nonString, 1), 4000);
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

test("wordFill sweeps from 0 to 1 using explicit end or next word start", () => {
  const words = [
    { ms: 1000, end: 1400, text: "one" },
    { ms: 1500, text: "two" },
    { ms: 2000, text: "three" },
  ];
  assert.equal(WORD_FALLBACK_DURATION_MS, 4000);
  assert.equal(wordFill(words, 0, 999, 10000), 0);
  assert.equal(wordFill(words, 0, 1200, 10000), 0.5);
  assert.equal(wordFill(words, 0, 1400, 10000), 1);
  // No end: infers end from next word's ms (2000).
  assert.equal(wordFill(words, 1, 1750, 10000), 0.5);
  // Last word with no end: caps fallback at WORD_FALLBACK_DURATION_MS (2000 + 4000 = 6000).
  assert.equal(wordFill(words, 2, 4000, 30000), 0.5);
  // Zero-duration word jumps straight to 1 at its start + 1.
  assert.equal(
    wordFill([{ ms: 1000, end: 1000, text: "x" }], 0, 1001, 2000),
    1,
  );
});

test("bgActive is true only while the backing vocal window is active", () => {
  const bg = { ms: 2000, end: 3500, text: "ooh" };
  assert.equal(bgActive(undefined, 2500, 4000), false);
  assert.equal(bgActive(bg, 1999, 4000), false);
  assert.equal(bgActive(bg, 2000, 4000), true);
  assert.equal(bgActive(bg, 3500, 4000), true);
  assert.equal(bgActive(bg, 3501, 4000), false);
});

test("gapProgress returns 0 before or without next line, 1 past end, and linear between", () => {
  assert.equal(gapProgress(1000, undefined, 2000), 0);
  assert.equal(gapProgress(1000, 1000, 1000), 0);
  assert.equal(gapProgress(1000, 4000, 1000), 0);
  assert.equal(gapProgress(1000, 4000, 2500), 0.5);
  assert.equal(gapProgress(1000, 4000, 5000), 1);
});

test("isWordless guards null entries in words without throwing", () => {
  assert.equal(
    isWordless(/** @type {any} */ ({ ms: 1000, text: "", words: [null] })),
    true,
  );
  assert.equal(
    isWordless(
      /** @type {any} */ ({
        ms: 1000,
        text: "",
        words: [null, { ms: 1000, text: "Hi" }],
      }),
    ),
    false,
  );
});

test("validWords, currentLine, lastStarted, and wordFill guard null word entries", () => {
  const leadingNull = /** @type {any} */ ([null, { ms: 1000, text: "Hi" }]);
  const trailingNull = /** @type {any} */ ([{ ms: 1000, text: "Hi" }, null]);
  assert.deepEqual(validWords(leadingNull), [{ ms: 1000, text: "Hi" }]);
  assert.deepEqual(validWords(trailingNull), [{ ms: 1000, text: "Hi" }]);
  assert.deepEqual(validWords(undefined), []);

  // currentLine aligns word indices to filtered validWords (index 0 for "Hi").
  assert.deepEqual(
    currentLine([{ ms: 1000, text: "Hi", words: leadingNull }], 1200),
    { line: 0, word: 0 },
  );
  assert.deepEqual(
    currentLine([{ ms: 1000, text: "Hi", words: trailingNull }], 1200),
    { line: 0, word: 0 },
  );

  // Direct callers passing arrays containing null into lastStarted and wordFill.
  assert.equal(lastStarted(leadingNull, 1200), 1);
  assert.equal(lastStarted(trailingNull, 1200), 0);
  assert.equal(wordFill(leadingNull, 0, 1200, 3000), 0);
  assert.equal(wordFill(leadingNull, 1, 2000, 3000), 0.5);
  assert.equal(wordFill(trailingNull, 0, 2000, 3000), 0.5);
});
