// The time an answer came, worded to be read inside a sentence. Its AM or PM
// follows a no-break space, so a narrow line never splits the two.
import assert from "node:assert/strict";
import test from "node:test";

import { whenText } from "./when.js";

/** Epoch seconds of a local date and time, so no test names a time zone. */
const at = (...parts) => new Date(...parts).getTime() / 1000;

test("today is the clock alone, on a 12-hour face", () => {
  const now = at(2026, 2, 1, 23, 59) * 1000;
  assert.equal(whenText(at(2026, 2, 1, 0, 5), now), "12:05\u00a0AM");
  assert.equal(whenText(at(2026, 2, 1, 9, 30), now), "9:30\u00a0AM");
  assert.equal(whenText(at(2026, 2, 1, 12, 0), now), "12:00\u00a0PM");
  assert.equal(whenText(at(2026, 2, 1, 15, 7), now), "3:07\u00a0PM");
});

test("an earlier day is named, across a month's end", () => {
  const now = at(2026, 2, 1, 8, 0) * 1000;
  assert.equal(
    whenText(at(2026, 1, 28, 23, 50), now),
    "yesterday at 11:50\u00a0PM",
  );
  assert.equal(
    whenText(at(2026, 1, 27, 23, 50), now),
    "Feb 27 at 11:50\u00a0PM",
  );
});

test("a time ahead of the device's clock is the clock alone", () => {
  const now = at(2026, 2, 1, 8, 0) * 1000;
  assert.equal(whenText(at(2026, 2, 2, 8, 5), now), "8:05\u00a0AM");
});
