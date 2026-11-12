// The current line and word of timed lyrics for a position in milliseconds.
import assert from "node:assert/strict";
import test from "node:test";

import { timedLyrics } from "./live_test_helpers.mjs";
import { currentLine } from "./lyrics.js";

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
