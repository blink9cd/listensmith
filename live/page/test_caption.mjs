// The caption under the art: the title (and a heart when favorited), the
// artist, and `album · year` dimmed, in every step but idle.
import assert from "node:assert/strict";
import test from "node:test";

import {
  artistInfo,
  loadViews,
  makeRoot,
  text,
  timedLyrics,
  untimedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";

const views = loadViews();

/** Draw `view` as `step` with `track` overriding its track; return the caption. */
function captionFor(step, view, track, extra) {
  const { root } = makeRoot();
  const shown = { ...view, track: { ...view.track, ...track } };
  draw(root, step, view.state, { view: shown, positionSeconds: 0, ...extra });
  return root.querySelector(".art-pane .caption");
}

test("title, heart, artist, and album · year when all are known", () => {
  const view = views["playing-timed"];
  const caption = captionFor("timed", view, {});
  const title = caption.querySelector(".caption-title");
  assert.equal(title.firstChild.textContent, view.track.title);
  const heart = title.querySelector(".favorite");
  assert.equal(heart.getAttribute("role"), "img");
  assert.equal(heart.getAttribute("aria-label"), "Favorited");
  assert.equal(
    text(caption.querySelector(".caption-artist")),
    view.track.artist,
  );
  assert.equal(
    text(caption.querySelector(".caption-meta")),
    `${view.track.album} · ${view.track.year}`,
  );
});

test("the caption sits under the art and its timer, last in the pane", () => {
  const { root } = makeRoot();
  draw(root, "timed", "playing", {
    view: views["playing-timed"],
    positionSeconds: 0,
  });
  const pane = root.querySelector(".art-pane");
  assert.deepEqual(
    [...pane.children].map((node) => node.className),
    ["art-stack", "caption"],
  );
});

test("no heart unless favorited is exactly true", () => {
  for (const favorited of [false, undefined]) {
    const caption = captionFor("art", views["playing-timed"], { favorited });
    assert.equal(caption.querySelector(".favorite"), null, String(favorited));
  }
});

test("only the album known: the album alone", () => {
  const caption = captionFor(
    "untimed",
    views["paused-untimed"],
    {},
    {
      lyrics: untimedLyrics(),
    },
  );
  assert.equal(
    text(caption.querySelector(".caption-meta")),
    "Saltwater Almanac",
  );
});

test("only the year known: the year alone", () => {
  const caption = captionFor("art", views["art-only"], { year: 2024 });
  assert.equal(text(caption.querySelector(".caption-meta")), "2024");
});

test("neither known: no album line at all", () => {
  const caption = captionFor("art", views["art-only"], {});
  assert.equal(caption.querySelector(".caption-meta"), null);
  assert.equal(caption.children.length, 2);
});

test("the artist step draws the caption too", () => {
  const caption = captionFor(
    "artist",
    views["artist-panel"],
    {},
    {
      artist: artistInfo(),
    },
  );
  assert.equal(
    text(caption.querySelector(".caption-title")),
    views["artist-panel"].track.title,
  );
});

test("the timed step with its lyrics keeps the caption", () => {
  const caption = captionFor(
    "timed",
    views["playing-timed"],
    {},
    {
      lyrics: timedLyrics(),
    },
  );
  assert.ok(caption);
});

test("idle draws no caption", () => {
  const { root } = makeRoot();
  draw(root, "idle", "idle", { view: views.idle, positionSeconds: 0 });
  assert.equal(root.querySelector(".caption"), null);
});

test("a null album or year is left out, not joined", () => {
  const year = captionFor("art", views["art-only"], {
    album: null,
    year: 2019,
  });
  assert.equal(text(year.querySelector(".caption-meta")), "2019");
  const album = captionFor("art", views["art-only"], {
    album: "Saltwater Almanac",
    year: null,
  });
  assert.equal(text(album.querySelector(".caption-meta")), "Saltwater Almanac");
});

test("the title is the page's heading", () => {
  const caption = captionFor("art", views["playing-timed"], {});
  const title = caption.querySelector(".caption-title");
  assert.equal(title.tagName, "H1");
});
