// The time header's text and progress: elapsed / total, m:ss or h:mm:ss.
import assert from "node:assert/strict";
import test from "node:test";

import { formatClock, timeHeader } from "./clock.js";

test("under an hour reads m:ss, the seconds padded", () => {
  assert.equal(formatClock(0), "0:00");
  assert.equal(formatClock(61.9), "1:01");
  assert.equal(formatClock(3599), "59:59");
});

test("from one hour it reads h:mm:ss", () => {
  assert.equal(formatClock(3600), "1:00:00");
  assert.equal(formatClock(3725.5), "1:02:05");
});

test("a negative time reads as zero", () => {
  assert.equal(formatClock(-4), "0:00");
});

test("with a duration: elapsed / total and the share played", () => {
  assert.deepEqual(timeHeader(61.25, 214), {
    second: 61,
    text: "1:01 / 3:34",
    elapsed: "1:01",
    total: "3:34",
    progress: 61.25 / 214,
  });
});

test("with no duration: the elapsed time alone and no bar", () => {
  assert.deepEqual(timeHeader(75, undefined), {
    second: 75,
    text: "1:15",
    elapsed: "1:15",
    total: "",
    progress: null,
  });
  assert.equal(timeHeader(75, 0).progress, null);
});

test("each side is formatted on its own", () => {
  assert.equal(timeHeader(600, 3720).text, "10:00 / 1:02:00");
});
