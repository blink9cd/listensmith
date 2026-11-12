// How far through its text untimed lyrics have scrolled: position / duration.
import assert from "node:assert/strict";
import test from "node:test";

import { untimedFraction } from "./scroll.js";

test("at 0 seconds the text has not scrolled", () => {
  assert.equal(untimedFraction(0, 187), 0);
});

test("midway the fraction is the share of the song played", () => {
  assert.equal(untimedFraction(93.5, 187), 0.5);
});

test("past the end it holds at 1", () => {
  assert.equal(untimedFraction(400, 187), 1);
});

test("before 0 it holds at 0", () => {
  assert.equal(untimedFraction(-3, 187), 0);
});

test("no duration leaves the text at the top", () => {
  assert.equal(untimedFraction(50, undefined), 0);
});

test("a zero duration leaves the text at the top", () => {
  assert.equal(untimedFraction(50, 0), 0);
});

test("a negative duration leaves the text at the top", () => {
  assert.equal(untimedFraction(50, -5), 0);
});
