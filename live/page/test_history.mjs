// history.js: relative age formatting, the History session timeline panel,
// and integration through render.js draw() with cells: ["history"].
import assert from "node:assert/strict";
import test from "node:test";

import { formatAgo, historyPanel } from "./history.js";
import { loadViews, makeRoot, text } from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { fallbackStep } from "./steps.js";

const views = loadViews();

test("formatAgo formats seconds into compact relative labels", () => {
  assert.equal(formatAgo(0), "Just now");
  assert.equal(formatAgo(59), "Just now");
  assert.equal(formatAgo(60), "1m ago");
  assert.equal(formatAgo(240), "4m ago");
  assert.equal(formatAgo(3599), "59m ago");
  assert.equal(formatAgo(3600), "1h ago");
  assert.equal(formatAgo(7200), "2h ago");
  assert.equal(formatAgo(86399), "23h ago");
  assert.equal(formatAgo(86400), "1d ago");
  assert.equal(formatAgo(3 * 86400), "3d ago");
});

test("formatAgo clamps negative and non-finite inputs to Just now", () => {
  assert.equal(formatAgo(-10), "Just now");
  assert.equal(formatAgo(Number.NaN), "Just now");
  assert.equal(formatAgo(Number.POSITIVE_INFINITY), "Just now");
  assert.equal(formatAgo(Number.NEGATIVE_INFINITY), "Just now");
});

test("historyPanel renders Now playing row at top followed by recent tracks", () => {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const view = views["playing-timed"];
  const tracks = [
    {
      title: "Glass Harbor",
      artist: "Mara Vell",
      album: "Tide Tables",
      agoSeconds: 240,
      coverKey: "k_abc123",
    },
    {
      title: "Paper Boats",
      artist: "North Pier",
      album: null,
      agoSeconds: 7200,
      coverKey: null,
    },
  ];
  const panel = historyPanel(doc, view, tracks);
  assert.equal(panel.tagName, "SECTION");
  assert.ok(panel.classList.contains("history-panel"));
  assert.equal(text(panel.querySelector(".history-heading")), "History");

  const rows = [...panel.querySelectorAll(".history-list > .history-row")];
  assert.equal(rows.length, 3);

  // Active track row at top.
  assert.ok(rows[0].classList.contains("is-now"));
  const nowImg = rows[0].querySelector("img.history-thumb");
  assert.equal(
    nowImg.getAttribute("src"),
    `/art/${encodeURIComponent(view.key)}`,
  );
  assert.equal(text(rows[0].querySelector(".history-title")), view.track.title);
  assert.equal(
    text(rows[0].querySelector(".history-artist")),
    view.track.artist,
  );
  assert.equal(text(rows[0].querySelector(".history-age")), "Now playing");

  // First recent track with coverKey.
  assert.equal(rows[1].classList.contains("is-now"), false);
  const firstImg = rows[1].querySelector("img.history-thumb");
  assert.equal(firstImg.getAttribute("src"), "/cover/k_abc123");
  assert.equal(text(rows[1].querySelector(".history-title")), "Glass Harbor");
  assert.equal(text(rows[1].querySelector(".history-artist")), "Mara Vell");
  assert.equal(text(rows[1].querySelector(".history-age")), "4m ago");

  // Second recent track with null coverKey gets placeholder directly.
  assert.equal(rows[2].querySelector("img.history-thumb"), null);
  assert.ok(rows[2].querySelector(".history-thumb-placeholder"));
  assert.equal(text(rows[2].querySelector(".history-title")), "Paper Boats");
  assert.equal(text(rows[2].querySelector(".history-artist")), "North Pier");
  assert.equal(text(rows[2].querySelector(".history-age")), "2h ago");
});

test("historyPanel uses placeholder when art is absent or thumbnail errors", () => {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const noArt = { ...views["playing-timed"], art: false };
  const tracks = [
    {
      title: "Glass Harbor",
      artist: "Mara Vell",
      album: null,
      agoSeconds: 30,
      coverKey: "k_broken",
    },
  ];
  const panel = historyPanel(doc, noArt, tracks);
  const rows = [...panel.querySelectorAll(".history-row")];
  assert.equal(rows[0].querySelector("img.history-thumb"), null);
  assert.ok(rows[0].querySelector(".history-thumb-placeholder"));

  const img = rows[1].querySelector("img.history-thumb");
  assert.ok(img);
  img.dispatchEvent(new dom.window.Event("error"));
  assert.equal(rows[1].querySelector("img.history-thumb"), null);
  assert.ok(rows[1].querySelector(".history-thumb-placeholder"));
});

test("historyPanel renders empty message when neither active track nor tracks exist", () => {
  const { dom } = makeRoot();
  const doc = dom.window.document;
  const fromNull = historyPanel(doc, null, []);
  assert.equal(fromNull.querySelector(".history-list"), null);
  assert.equal(
    text(fromNull.querySelector(".history-empty")),
    "No recent listens yet",
  );

  const fromIdle = historyPanel(doc, views.idle, []);
  assert.equal(fromIdle.querySelector(".history-list"), null);
  assert.equal(
    text(fromIdle.querySelector(".history-empty")),
    "No recent listens yet",
  );
});

test("draw() with cells: ['history'] mounts .tile-history > .history-panel", () => {
  const { root } = makeRoot();
  const view = views["playing-timed"];
  // First draw without recent data still mounts the panel with Now playing.
  const drawn = draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds ?? 0,
    cells: ["history"],
  });
  assert.deepEqual(drawn, ["history"]);
  const before = root.querySelector(".tile-history > .history-panel");
  assert.ok(before);
  assert.equal(before.querySelectorAll(".history-row").length, 1);

  // Draw with recent tracks rebuilds and shows the full timeline.
  const recentAnswer = {
    albums: [],
    tracks: [
      {
        title: "Glass Harbor",
        artist: "Mara Vell",
        album: "Tide Tables",
        ago_seconds: 300,
        cover_key: "k_1",
      },
    ],
  };
  const recent = { recent: recentAnswer, nowMs: 1000, sinceMs: 0 };
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds ?? 0,
    cells: ["history"],
    recent,
  });
  const after = root.querySelector(".tile-history > .history-panel");
  assert.notEqual(after, before);
  assert.equal(after.querySelectorAll(".history-row").length, 2);

  // Same inputs again reuse the panel without rebuilding.
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds ?? 0,
    cells: ["history"],
    recent,
  });
  assert.equal(root.querySelector(".tile-history > .history-panel"), after);
});
