// Song notes: the `/song/<key>` answer checked, its credit lines in the
// credit lines with names joined by the Oxford comma, and the Song view.
import assert from "node:assert/strict";
import test from "node:test";

import { loadSongs, makeRoot, text } from "./live_test_helpers.mjs";
import { joinNames, parseSong, songLines, songPanel } from "./song.js";

const answers = loadSongs();

test("a full answer is kept, its lists copied", () => {
  const parsed = parseSong(answers.full);
  assert.deepEqual(parsed, {
    artist: "The Paper Lanterns",
    title: "Harbor Lights at Noon",
    writers: ["Ana Vale", "Theo Marsh"],
    producers: ["Jun Okafor"],
    featuring: ["Lise Brandt"],
    summary: answers.full.summary,
    page_url: answers.full.page_url,
  });
  assert.notEqual(parsed.writers, answers.full.writers);
});

test("a bare answer reads its missing fields as none", () => {
  assert.deepEqual(parseSong(answers.bare), {
    artist: "The Paper Lanterns",
    title: "Harbor Lights at Noon",
    writers: [],
    producers: [],
    featuring: [],
    summary: null,
    page_url: null,
  });
});

test("a malformed answer is refused; stray names and fields read as none", () => {
  for (const bad of [
    null,
    [],
    { ...answers.full, format: 2 },
    { ...answers.full, title: 3 },
    { ...answers.full, artist: null },
  ]) {
    assert.equal(parseSong(bad), null, JSON.stringify(bad));
  }
  const odd = parseSong({
    ...answers.full,
    writers: ["Ana Vale", 4, ""],
    producers: "Jun Okafor",
    summary: 7,
    page_url: [],
  });
  assert.deepEqual(odd.writers, ["Ana Vale"]);
  assert.deepEqual(odd.producers, []);
  assert.equal(odd.summary, null);
  assert.equal(odd.page_url, null);
  const { featuring, ...noFeaturing } = answers.full;
  assert.deepEqual(featuring, ["Lise Brandt"]);
  assert.deepEqual(parseSong(noFeaturing).featuring, []);
});

test("names join as A, A and B, and A, B, and C", () => {
  assert.equal(joinNames(["Ana Vale"]), "Ana Vale");
  assert.equal(
    joinNames(["Ana Vale", "Theo Marsh"]),
    "Ana Vale and Theo Marsh",
  );
  assert.equal(
    joinNames(["Ana Vale", "Theo Marsh", "Jun Okafor"]),
    "Ana Vale, Theo Marsh, and Jun Okafor",
  );
  assert.equal(joinNames(["A", "B", "C", "D"]), "A, B, C, and D");
});

test("the credit lines include only roles with names", () => {
  assert.deepEqual(songLines(parseSong(answers.full)), [
    "Written by Ana Vale and Theo Marsh",
    "Produced by Jun Okafor",
    "Featuring Lise Brandt",
  ]);
  assert.deepEqual(songLines(parseSong(answers.bare)), []);
  const writersOnly = { ...parseSong(answers.bare), writers: ["Ana Vale"] };
  assert.deepEqual(songLines(writersOnly), ["Written by Ana Vale"]);
});

test("the Song view: the title, the credits, then the summary and its link", () => {
  const { root } = makeRoot();
  const panel = songPanel(root.ownerDocument, parseSong(answers.full));
  assert.equal(panel.className, "song-panel");
  assert.equal(
    text(panel.querySelector(".song-title")),
    "Harbor Lights at Noon",
  );
  assert.equal(text(panel.querySelector(".song-artist")), "The Paper Lanterns");
  assert.deepEqual(
    [...panel.querySelectorAll(".song-credit")].map(text),
    songLines(parseSong(answers.full)),
  );
  assert.equal(
    text(panel.querySelector(".song-summary")),
    answers.full.summary,
  );
  const more = panel.querySelector("a.song-more");
  assert.equal(more.href, answers.full.page_url);
  assert.equal(text(more), "Read more");
  assert.equal(more.target, "_blank");
  // The credits come before the summary.
  const order = [...panel.children].map((node) => node.className);
  assert.ok(order.indexOf("song-credits") < order.indexOf("song-summary"));
});

test("a bare song draws its title alone", () => {
  const { root } = makeRoot();
  const panel = songPanel(root.ownerDocument, parseSong(answers.bare));
  assert.equal(panel.querySelector(".song-credits"), null);
  assert.equal(panel.querySelector(".song-summary"), null);
  assert.equal(panel.querySelector("a"), null);
  assert.ok(panel.querySelector(".song-title"));
});
