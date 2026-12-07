// Status: the `/status` answer checked, and each piece drawn with its name,
// its verdict, and its rows exactly as given.
import assert from "node:assert/strict";
import test from "node:test";

import { loadStatus, makeRoot, text } from "./live_test_helpers.mjs";
import { parseStatus, statusPanel } from "./status.js";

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
      { name: "Store", verdict: "healthy", rows: [] },
      {
        name: "Relay",
        verdict: "healthy",
        rows: [
          ["port", "8765"],
          ["ok", "yes"],
        ],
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
