// Track facts: the `/track-facts/<key>` answer checked, its lines in the
// formatted lines, and the view drawn from them.
import assert from "node:assert/strict";
import test from "node:test";

import {
  FACTS_ASK_AGAIN_MS,
  awaitsCountedPlay,
  factsLines,
  factsPanel,
  parseFacts,
} from "./facts.js";
import { CELL_NOTES } from "./layouts.js";
import { loadFacts, loadViews, makeRoot, text } from "./live_test_helpers.mjs";

const answers = loadFacts();
const views = loadViews();
// The fixture's first play is noon UTC on Nov 14, 2026: the same calendar
// day in every time zone from UTC-11 to UTC+11.
const LATER = new Date(2026, 10, 23, 9, 30).getTime();

test("a well-formed answer is kept, its fields copied", () => {
  assert.deepEqual(parseFacts(answers.counted), {
    track: 12,
    album: 48,
    artist: 130,
    firstPlayed: 1794657600,
    monthly: [],
    albumTracks: {},
  });
  // One counted play has a first play: the relay never pairs them otherwise.
  assert.deepEqual(parseFacts(answers.single), {
    track: 1,
    album: null,
    artist: 1,
    firstPlayed: 1794657600,
    monthly: [],
    albumTracks: {},
  });
  assert.deepEqual(parseFacts(answers.zero), {
    track: 0,
    album: 47,
    artist: 129,
    firstPlayed: null,
    monthly: [],
    albumTracks: {},
  });
});

test("an absent album or first play reads as none", () => {
  const { album, first_played, ...rest } = answers.counted;
  assert.equal(album, 48);
  assert.equal(first_played, 1794657600);
  assert.deepEqual(parseFacts(rest), {
    track: 12,
    album: null,
    artist: 130,
    firstPlayed: null,
    monthly: [],
    albumTracks: {},
  });
});

test("monthly and album_tracks are parsed tolerantly and default cleanly", () => {
  const rich = parseFacts({
    ...answers.counted,
    monthly: [0, 3, -1, "bad", 2.5, null, 7],
    album_tracks: {
      "harbor lights at noon": 12,
      "tide tables": 4,
      "": 5,
      negative: -2,
      float: 1.5,
      text: "9",
    },
  });
  assert.deepEqual(rich.monthly, [0, 3, 7]);
  assert.deepEqual(rich.albumTracks, {
    "harbor lights at noon": 12,
    "tide tables": 4,
  });

  const malformed = parseFacts({
    ...answers.counted,
    monthly: "not-an-array",
    album_tracks: ["not-an-object"],
  });
  assert.deepEqual(malformed.monthly, []);
  assert.deepEqual(malformed.albumTracks, {});
});

test("a malformed answer is refused", () => {
  const bad = [
    null,
    "facts",
    [],
    { ...answers.counted, format: 2 },
    { ...answers.counted, track: "12" },
    { ...answers.counted, track: -1 },
    { ...answers.counted, artist: 1.5 },
    { ...answers.counted, album: "48" },
    { ...answers.counted, first_played: "yesterday" },
  ];
  for (const answer of bad) {
    assert.equal(parseFacts(answer), null, JSON.stringify(answer));
  }
});

test("the lines read as expected", () => {
  const facts = parseFacts(answers.counted);
  assert.deepEqual(factsLines(facts, LATER), [
    "This track · 12 plays",
    "This album · 48 plays",
    "This artist · 130 plays",
    "First played Nov 14, 2026",
  ]);
});

test("one play is singular, and no album drops its line", () => {
  const facts = parseFacts(answers.single);
  assert.deepEqual(factsLines(facts, LATER), [
    "This track · 1 play",
    "This artist · 1 play",
    "First played Nov 14, 2026",
  ]);
});

test("no counted play yet reads First play today in place of the track line", () => {
  // First play today replaces the track line.
  const facts = parseFacts(answers.zero);
  assert.deepEqual(factsLines(facts, LATER), [
    "First play today",
    "This album · 47 plays",
    "This artist · 129 plays",
  ]);
  // No First played line beside it, whatever the answer holds.
  const odd = { ...facts, firstPlayed: 1794657600 };
  assert.deepEqual(factsLines(odd, LATER), factsLines(facts, LATER));
});

test("Track facts is asked again only while it has no counted play", () => {
  assert.equal(FACTS_ASK_AGAIN_MS, 30000);
  assert.equal(awaitsCountedPlay(parseFacts(answers.zero)), true);
  assert.equal(awaitsCountedPlay(parseFacts(answers.single)), false);
  assert.equal(awaitsCountedPlay(parseFacts(answers.counted)), false);
});

/**
 * Run `body` with the device's time zone set to `zone`, then restore it.
 * Node rereads `TZ` whenever it is assigned.
 * @param {string} zone
 * @param {() => void} body
 */
function inZone(zone, body) {
  const saved = process.env.TZ;
  process.env.TZ = zone;
  try {
    body();
  } finally {
    if (saved === undefined) {
      delete process.env.TZ;
    } else {
      process.env.TZ = saved;
    }
  }
}

/** The last line for a first play at `firstMs`, read at `nowMs`. */
function firstLine(firstMs, nowMs) {
  const facts = { ...parseFacts(answers.single), firstPlayed: firstMs / 1000 };
  return factsLines(facts, nowMs).at(-1);
}

test("First play today follows the device's calendar day, not UTC's", () => {
  // Auckland is UTC+13 in November, so its day and UTC's differ for
  // thirteen hours of each: a UTC comparison fails both cases below.
  inZone("Pacific/Auckland", () => {
    // Nov 24 08:00 and 21:00 local: the same day here, two days in UTC.
    const morning = Date.UTC(2026, 10, 23, 19, 0);
    const evening = Date.UTC(2026, 10, 24, 8, 0);
    assert.equal(firstLine(morning, evening), "First play today");
    // Nov 23 23:30 and Nov 24 00:30 local: one day in UTC, two here.
    const late = Date.UTC(2026, 10, 23, 10, 30);
    const afterMidnight = Date.UTC(2026, 10, 23, 11, 30);
    assert.equal(firstLine(late, afterMidnight), "First played Nov 23, 2026");
    // And the date line names the local day: Nov 24 here, Nov 23 in UTC.
    const later = Date.UTC(2026, 10, 27, 8, 0);
    assert.equal(firstLine(morning, later), "First played Nov 24, 2026");
  });
});

test("large counts are grouped, zero is plural", () => {
  const facts = { track: 2, album: 0, artist: 15873, firstPlayed: null };
  assert.deepEqual(factsLines(facts, LATER), [
    "This track · 2 plays",
    "This album · 0 plays",
    "This artist · 15,873 plays",
  ]);
  const many = { track: 1204, album: null, artist: 1204, firstPlayed: null };
  assert.equal(factsLines(many, LATER)[0], "This track · 1,204 plays");
});

test("every month has its short name", () => {
  const names = Array.from({ length: 12 }, (_, month) => {
    const first = new Date(2025, month, 2, 12).getTime() / 1000;
    const facts = { track: 1, album: null, artist: 1, firstPlayed: first };
    return factsLines(facts, LATER).at(-1).split(" ")[2];
  });
  assert.deepEqual(names, [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ]);
});

test("the view draws the cover, then a line per fact", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const view = views["playing-timed"];
  const facts = parseFacts(answers.counted);
  const panel = factsPanel(doc, view, factsLines(facts, LATER));
  assert.equal(panel.className, "facts-panel");
  const cover = panel.querySelector("img.facts-cover");
  assert.equal(cover.getAttribute("src"), `/art/${view.key}`);
  // Decorative: the title is in the heading beside it.
  assert.equal(cover.alt, "");
  assert.equal(text(panel.querySelector(".facts-title")), view.track.title);
  assert.equal(text(panel.querySelector(".facts-artist")), view.track.artist);
  assert.deepEqual(
    [...panel.querySelectorAll(".facts-line")].map(text),
    factsLines(facts, LATER),
  );
});

test("no answer yet draws the cover and the title alone", () => {
  const { root } = makeRoot();
  const panel = factsPanel(root.ownerDocument, views["art-only"], []);
  assert.equal(panel.querySelectorAll(".facts-line").length, 0);
  assert.ok(panel.querySelector(".facts-title"));
});

test("a track without art, or whose art fails, draws no cover", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const noArt = { ...views["playing-timed"], art: false };
  assert.equal(factsPanel(doc, noArt, []).querySelector("img"), null);
  const panel = factsPanel(doc, views["playing-timed"], []);
  const cover = panel.querySelector("img.facts-cover");
  cover.dispatchEvent(new doc.defaultView.Event("error"));
  assert.equal(panel.querySelector("img"), null);
});

test("asked and given no good answer, the lines' place says there are no counts", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const view = views["playing-timed"];
  const panel = factsPanel(doc, view, [], true);
  assert.ok(panel.querySelector("img.facts-cover"));
  assert.equal(text(panel.querySelector(".facts-title")), view.track.title);
  assert.equal(panel.querySelector(".facts-lines"), null);
  const none = panel.querySelector(".facts-body > p.facts-none");
  assert.equal(text(none), CELL_NOTES.facts);
  // Not an empty card: no icon.
  assert.equal(panel.querySelector("svg"), null);
  // Lines, when there are any, are drawn whatever came before.
  const lines = factsLines(parseFacts(answers.counted), LATER);
  const counted = factsPanel(doc, view, lines, true);
  assert.equal(counted.querySelector(".facts-none"), null);
  assert.equal(counted.querySelectorAll(".facts-line").length, lines.length);
});

test("factsPanel mounts a sparkline only when monthly has positive counts", () => {
  const { root } = makeRoot();
  const doc = root.ownerDocument;
  const view = views["playing-timed"];
  const lines = factsLines(parseFacts(answers.counted), LATER);

  const withSpark = factsPanel(doc, view, lines, false, [0, 2, 5, 1]);
  const svg = withSpark.querySelector(".facts-body > svg.facts-sparkline");
  assert.ok(svg);

  const allZero = factsPanel(doc, view, lines, false, [0, 0, 0]);
  assert.equal(allZero.querySelector("svg.facts-sparkline"), null);
});
