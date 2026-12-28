// Status: the `/status` answer checked, and each piece drawn with its name,
// its verdict, and its rows exactly as given.
import assert from "node:assert/strict";
import test from "node:test";

import { loadStatus, makeRoot, text } from "./live_test_helpers.mjs";
import { parseStatus, statusPanel } from "./status.js";
import { whenText } from "./when.js";

const answers = loadStatus();

test("each piece keeps its name, verdict, and rows, in the answer's order", () => {
  const parsed = parseStatus(answers.four);
  assert.deepEqual(
    parsed.pieces.map((piece) => [piece.name, piece.verdict]),
    [
      ["Scrobbler", "healthy"],
      ["Relay", "healthy"],
      ["Store", "needs attention"],
      ["Liner notes", "cannot judge"],
    ],
  );
  assert.deepEqual(parsed.pieces[2].rows, [
    ["listens", "4812"],
    ["tracks", "1206"],
  ]);
  assert.deepEqual(parseStatus(answers.empty), { pieces: [] });
});

test("a malformed answer is refused; a malformed piece or row is skipped", () => {
  for (const bad of [null, [], { format: 2, pieces: [] }, { format: 1 }]) {
    assert.equal(parseStatus(bad), null, JSON.stringify(bad));
  }
  const parsed = parseStatus({
    format: 1,
    pieces: [
      null,
      { name: "Relay", verdict: 3, rows: [] },
      { name: "Store", verdict: "healthy" },
      {
        name: "Relay",
        verdict: "healthy",
        rows: [
          ["port", 8765],
          ["page"],
          "x",
          [1, "a"],
          ["none", null],
          ["ok", "yes"],
        ],
      },
    ],
  });
  assert.deepEqual(parsed, {
    pieces: [
      { name: "Store", verdict: "healthy", rows: [], slow: null },
      {
        name: "Relay",
        verdict: "healthy",
        rows: [
          ["port", "8765"],
          ["ok", "yes"],
        ],
        slow: null,
      },
    ],
  });
});

test("the panel: a section per piece, its verdict marked, its rows listed", () => {
  const { root } = makeRoot();
  const panel = statusPanel(root.ownerDocument, parseStatus(answers.four));
  assert.equal(panel.className, "status-panel");
  assert.equal(panel.getAttribute("aria-label"), "Status");
  const pieces = [...panel.querySelectorAll(".status-piece")];
  assert.deepEqual(
    pieces.map((piece) => text(piece.querySelector(".status-name"))),
    ["Scrobbler", "Relay", "Store", "Liner notes"],
  );
  assert.deepEqual(
    pieces.map((piece) => piece.querySelector(".status-verdict").className),
    [
      "status-verdict verdict-healthy",
      "status-verdict verdict-healthy",
      "status-verdict verdict-attention",
      "status-verdict verdict-unknown",
    ],
  );
  assert.deepEqual(
    pieces.map((piece) => text(piece.querySelector(".status-verdict"))),
    ["healthy", "healthy", "needs attention", "cannot judge"],
  );
  const store = pieces[2];
  assert.deepEqual([...store.querySelectorAll(".status-rows dt")].map(text), [
    "listens",
    "tracks",
  ]);
  assert.deepEqual([...store.querySelectorAll(".status-rows dd")].map(text), [
    "4812",
    "1206",
  ]);
  // A piece with no rows draws no list.
  assert.equal(pieces[3].querySelector(".status-rows"), null);
});

test("no pieces yet, or no answer yet, says so", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  for (const status of [parseStatus(answers.empty), undefined]) {
    const panel = statusPanel(doc, status);
    assert.equal(panel.querySelectorAll(".status-piece").length, 0);
    assert.equal(text(panel.querySelector(".status-empty")), "No status yet");
  }
});

/** The device's time of day for the slow fixture's answers, two hours on. */
const LATER_MS = (1800000000 + 7200) * 1000;

/** `whenText` as the `text` helper reads it back, its no-break space plain. */
const drawnTime = (seconds, nowMs) =>
  whenText(seconds, nowMs).replace(/\s+/gu, " ");

/** Each drawn piece's verdict, its mark, and its slow note, null when none. */
function drawnPieces(json, epochMs = LATER_MS) {
  const { root } = makeRoot();
  const panel = statusPanel(root.ownerDocument, parseStatus(json), epochMs);
  return [...panel.querySelectorAll(".status-piece")].map((piece) => {
    const verdict = piece.querySelector(".status-verdict");
    const note = piece.querySelector(".status-slow");
    return [text(verdict), verdict.className, note && text(note)];
  });
}

test("a slow piece keeps its verdict and says quietly when it answered", () => {
  const time = drawnTime(1800000000, LATER_MS);
  assert.deepEqual(drawnPieces(answers.slow), [
    [
      "waiting",
      "status-verdict verdict-unknown",
      "slow to answer, and it has not answered yet",
    ],
    [
      "healthy",
      "status-verdict verdict-healthy",
      `slow to answer, so this is its last answer, as of ${time}`,
    ],
    [
      "needs attention",
      "status-verdict verdict-attention",
      `no answer for 1 h; its last answer is from ${time}: cannot judge`,
    ],
    [
      "needs attention",
      "status-verdict verdict-attention",
      "no answer for 1 h; it has not answered since the relay started",
    ],
  ]);
});

test("a slow piece keeps its rows", () => {
  const { root } = makeRoot();
  const panel = statusPanel(root.ownerDocument, parseStatus(answers.slow), 0);
  const cells = [...panel.querySelectorAll(".status-rows dd")];
  assert.deepEqual(cells.map(text), ["loaded", "4812"]);
});

test("a day in a slow note reads as a sentence", () => {
  const nextDay = (1800000000 + 86400) * 1000;
  const time = drawnTime(1800000000, nextDay);
  assert.match(time, /^yesterday at \d+:\d\d [AP]M$/u);
  const notes = drawnPieces(answers.slow, nextDay).map(([, , note]) => note);
  assert.ok(notes[1].endsWith(`its last answer, as of ${time}`));
  assert.ok(notes[2].endsWith(`its last answer is from ${time}: cannot judge`));
});

test("an older relay's answer draws no slow note", () => {
  const notes = drawnPieces(answers.four).map(([, , note]) => note);
  assert.deepEqual(notes, [null, null, null, null]);
});

test("a malformed slow field or part of one reads as absent", () => {
  const slowOf = (slow) =>
    parseStatus({
      format: 1,
      pieces: [{ name: "Store", verdict: "healthy", rows: [], slow }],
    }).pieces[0].slow;
  for (const bad of [null, "yes", 3, [1]]) {
    assert.equal(slowOf(bad), null, JSON.stringify(bad));
  }
  const none = { asOf: null, verdict: null, overdueHours: null };
  assert.deepEqual(slowOf({}), none);
  // 1e15 seconds is past the last date JavaScript can hold.
  for (const as_of of ["now", -1, 1.5, 1e15]) {
    assert.deepEqual(slowOf({ as_of, verdict: 3, overdue_hours: "1" }), none);
  }
});

test("an overdue piece with no known last verdict names only the time", () => {
  const slow = { as_of: 1800000000, overdue_hours: 2 };
  const pieces = [
    { name: "Store", verdict: "needs attention", rows: [], slow },
  ];
  const time = drawnTime(1800000000, LATER_MS);
  const [[, , note]] = drawnPieces({ format: 1, pieces });
  assert.equal(note, `no answer for 2 h; its last answer is from ${time}`);
});

test("what a slow piece says is drawn as text, never as markup", () => {
  const { root } = makeRoot();
  const verdict = "<b>x</b>";
  const slow = { as_of: 1800000000, verdict, overdue_hours: 1 };
  const json = {
    format: 1,
    pieces: [{ name: "Store", verdict, rows: [], slow }],
  };
  const panel = statusPanel(root.ownerDocument, parseStatus(json), LATER_MS);
  assert.equal(panel.querySelector("b"), null);
  assert.ok(text(panel.querySelector(".status-slow")).endsWith(verdict));
});
