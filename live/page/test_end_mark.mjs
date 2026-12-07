// The end of a track on the live page: the end mark (a final barline) follows
// the view's `ended` alone, never the lyrics or the position; past the last
// sung line the outro gap mark is current until then. Untimed text draws the
// gap mark under itself until then, and a track with no lyric slot draws the
// barline in its caption once ended. Under a fake layout.
import assert from "node:assert/strict";
import test from "node:test";

import {
  artistInfo,
  BLOCK_PX,
  END_ROW_GROWTH_PX,
  fakeLayout,
  loadViews,
  makeRoot,
  PANE_PX,
  shiftOf,
  text,
  untimedLyrics,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { fallbackStep } from "./steps.js";

const views = loadViews();
const TIMED = views["playing-timed"];
const UNTIMED = views["paused-untimed"];

// An invented 4:18 song whose last sung line starts at 227 s, every line 4 s
// after the one before it: the outro gap starts at 231 s, 27 s before the end.
const OUTRO_LINES = [199, 203, 207, 211, 215, 219, 223, 227].map((s, i) => ({
  ms: s * 1000,
  text: `Invented line ${i + 1}`,
}));
const OUTRO_TRACK = { ...TIMED.track, duration_seconds: 258 };
const OUTRO_GAP_SECONDS = 231;

/**
 * A root drawing `lines` as timed lyrics; `redraw(at, ended)` draws again.
 * `ended` undefined leaves the field out of the view, as an older relay does.
 */
function timedPage(lines, track = OUTRO_TRACK) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  // One document for every redraw, as the page holds one per fetch: a new
  // document is new lyrics (a retime), which rebuilds the pane.
  const lyrics = { kind: "timed", lines };
  const redraw = (at, ended) => {
    const view = { ...TIMED, track };
    if (ended !== undefined) {
      view.ended = ended;
    }
    draw(root, "timed", "playing", {
      view,
      positionSeconds: at,
      lyrics,
    });
  };
  const current = () => root.querySelector(".is-current");
  return { root, redraw, current };
}

test("a long outro: the gap mark is current from the last line to the end", () => {
  const { root, redraw, current } = timedPage(OUTRO_LINES);
  redraw(OUTRO_GAP_SECONDS - 0.1, false);
  assert.equal(text(current()), "Invented line 8");
  for (const at of [OUTRO_GAP_SECONDS, 240, 256, 257.5, 258, 300]) {
    redraw(at, false);
    assert.ok(current().classList.contains("gap-mark"), `at ${at} s`);
    assert.equal(current().textContent, "♪ ♪ ♪");
    assert.equal(root.querySelectorAll(".is-current").length, 1);
  }
  // The gap mark is item 9, after the intro mark and the eight lines.
  assert.equal(shiftOf(root), `${200 - (9 * 40 + 20)}px`);
});

test("a long outro: the end mark is current once the view says ended", () => {
  const { root, redraw, current } = timedPage(OUTRO_LINES);
  redraw(256, false);
  redraw(257.2, true);
  assert.ok(current().classList.contains("end-mark"));
  assert.equal(root.querySelectorAll(".is-current").length, 1);
  assert.equal(root.querySelector(".is-current-word"), null);
  // The end mark is item 10, the list's last.
  assert.equal(shiftOf(root), `${200 - (10 * 40 + 20)}px`);
});

test("a missing ended reads as false", () => {
  const { redraw, current } = timedPage(OUTRO_LINES);
  redraw(258);
  assert.ok(current().classList.contains("gap-mark"));
});

test("ended wins at any position, and clears when it turns false", () => {
  const { redraw, current } = timedPage(OUTRO_LINES);
  for (const at of [0, 5, 213, 231, 258]) {
    redraw(at, true);
    assert.ok(current().classList.contains("end-mark"), `at ${at} s`);
  }
  // A scrub back before the end: the relay clears ended, the line returns.
  redraw(213, false);
  assert.equal(text(current()), "Invented line 4");
});

test("a song ending on a wordless line adds no second gap mark", () => {
  const lines = [...OUTRO_LINES, { ms: 235000, text: "" }];
  const { root, redraw, current } = timedPage(lines);
  redraw(250, false);
  assert.equal(root.querySelectorAll(".gap-mark").length, 1);
  assert.ok(current().classList.contains("gap-mark"));
  const items = root.querySelectorAll(".lyrics-timed > li");
  // The intro mark, the eight lines, the wordless one, the end mark.
  assert.equal(items.length, OUTRO_LINES.length + 3);
  redraw(250, true);
  assert.equal(current(), items[items.length - 1]);
});

test("timed lyrics with no sung line: the gap marks, then the end once ended", () => {
  const { root, redraw, current } = timedPage([{ ms: 0, text: "" }]);
  redraw(100, false);
  assert.equal(root.querySelectorAll(".gap-mark").length, 1);
  assert.ok(current().classList.contains("gap-mark"));
  redraw(100, true);
  assert.ok(current().classList.contains("end-mark"));
});

test("an empty line list: the gap mark until ended, then the end mark", () => {
  const { redraw, current } = timedPage([]);
  redraw(0, false);
  assert.ok(current().classList.contains("gap-mark"));
  redraw(0, true);
  assert.ok(current().classList.contains("end-mark"));
});

/** A root drawing the untimed fixture; `redraw(ended)` draws it again. */
function untimedPage() {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lyrics = untimedLyrics(); // one document, as the page holds
  const redraw = (ended) => {
    const view = { ...UNTIMED };
    if (ended !== undefined) {
      view.ended = ended;
    }
    draw(root, "untimed", "paused", {
      view,
      positionSeconds: UNTIMED.position_seconds,
      lyrics,
    });
  };
  const mark = () => root.querySelector(".lyrics-untimed .untimed-mark");
  return { root, redraw, mark };
}

test("untimed lyrics: the gap mark under the text until ended", () => {
  const { root, redraw, mark } = untimedPage();
  redraw(false);
  const body = root.querySelector(".lyrics-untimed");
  const words = body.querySelector(".untimed-text");
  assert.equal(words.textContent, untimedLyrics().text);
  // The mark is the moving body's last row, so it climbs with the text.
  assert.equal(body.lastElementChild, mark());
  assert.ok(mark().classList.contains("gap-mark"));
  assert.equal(mark().textContent, "♪ ♪ ♪");
  assert.equal(mark().getAttribute("aria-hidden"), "true");
  assert.equal(mark().querySelector("svg"), null);
  assert.equal(root.querySelector(".is-current"), null);
});

test("untimed lyrics: the barline, current, once ended, and back", () => {
  const { root, redraw, mark } = untimedPage();
  redraw(false);
  const first = mark();
  redraw(true);
  assert.equal(mark(), first, "the one row is toggled, not rebuilt");
  assert.ok(mark().classList.contains("end-mark"));
  assert.ok(!mark().classList.contains("gap-mark"));
  assert.ok(mark().classList.contains("is-current"));
  assert.equal(mark().textContent, "");
  assert.ok(mark().querySelector("svg.barline"));
  assert.equal(root.querySelectorAll(".is-current").length, 1);
  redraw(false);
  assert.ok(mark().classList.contains("gap-mark"));
  assert.equal(mark().querySelector("svg"), null);
  assert.equal(root.querySelector(".is-current"), null);
});

/** The untimed shift at the fixture's position, for text `height` tall. */
function untimedShift(height) {
  const anchor = PANE_PX / 3;
  const fraction = UNTIMED.position_seconds / UNTIMED.track.duration_seconds;
  return `${Math.round(anchor - fraction * height)}px`;
}

test("untimed lyrics: the climb is measured again when ended flips", () => {
  // The fake layout makes the text END_ROW_GROWTH_PX taller with the
  // barline in its mark row, so a climb kept from the gap mark's height
  // shows as the wrong offset.
  const { root, redraw } = untimedPage();
  redraw(false);
  assert.equal(shiftOf(root), untimedShift(BLOCK_PX));
  redraw(true);
  assert.equal(shiftOf(root), untimedShift(BLOCK_PX + END_ROW_GROWTH_PX));
  redraw(false);
  assert.equal(shiftOf(root), untimedShift(BLOCK_PX));
});

test("untimed lyrics: a missing ended reads as false", () => {
  const { redraw, mark } = untimedPage();
  redraw(undefined);
  assert.ok(mark().classList.contains("gap-mark"));
});

/**
 * Draw the no-lyrics fixture `name` as its fallback step with `ended`
 * (undefined leaves the field out), the artist record held; the caption.
 */
function noLyricsCaption(name, ended, root = makeRoot().root) {
  const view = { ...views[name] };
  if (ended !== undefined) {
    view.ended = ended;
  }
  draw(root, fallbackStep(view), view.state, {
    view,
    positionSeconds: view.position_seconds ?? 0,
    artist: artistInfo(),
  });
  return { root, caption: root.querySelector(".art-pane .caption") };
}

for (const [name, step] of [
  ["art-only", "art"],
  ["artist-panel", "artist"],
]) {
  test(`no lyrics, ${step} step: a barline in the caption once ended`, () => {
    const { root, caption } = noLyricsCaption(name, true);
    assert.ok(root.classList.contains(`step-${step}`));
    assert.equal(root.querySelector(".lyrics-pane"), null);
    const mark = caption.querySelector(".caption-artist .caption-end");
    assert.ok(mark);
    assert.equal(mark.getAttribute("aria-hidden"), "true");
    const svg = mark.querySelector("svg.barline");
    assert.equal(svg.getAttribute("aria-hidden"), "true");
    for (const rect of svg.querySelectorAll("rect")) {
      assert.equal(rect.getAttribute("fill"), "currentColor");
    }
    // The barline adds no text: the artist line still reads the artist.
    assert.equal(
      text(caption.querySelector(".caption-artist")),
      views[name].track.artist,
    );
    // The Lyrics cell's note draws its own icon; one barline is the end.
    assert.equal(root.querySelectorAll("svg.barline").length, 1);
  });

  test(`no lyrics, ${step} step: the barline hangs off the artist's name`, () => {
    // The mark sits inside the name's own span, after its text, so the CSS
    // can place it past the name's right edge, out of the centered line.
    for (const ended of [false, true]) {
      const { caption } = noLyricsCaption(name, ended);
      const artist = caption.querySelector(".caption-artist");
      assert.equal(artist.children.length, 1, String(ended));
      const named = artist.firstElementChild;
      assert.ok(named.classList.contains("caption-artist-name"));
      assert.equal(named.firstChild.textContent, views[name].track.artist);
      const mark = named.querySelector(":scope > .caption-end");
      assert.equal(mark !== null, ended);
      if (ended) {
        assert.equal(named.lastElementChild, mark);
      }
    }
  });

  test(`no lyrics, ${step} step: no barline while not ended`, () => {
    for (const ended of [false, undefined]) {
      const { root } = noLyricsCaption(name, ended);
      assert.equal(root.querySelector(".caption-end, svg.barline"), null);
    }
  });

  test(`no lyrics, ${step} step: the barline goes when ended clears`, () => {
    const { root } = noLyricsCaption(name, true);
    noLyricsCaption(name, true, root);
    assert.equal(root.querySelectorAll(".caption-end").length, 1);
    noLyricsCaption(name, false, root);
    assert.equal(root.querySelector(".caption-end, svg.barline"), null);
  });
}

test("a rebuilt caption keeps the barline while ended", () => {
  const { root } = makeRoot();
  const view = { ...views["art-only"], ended: true };
  draw(root, "art", "playing", { view, positionSeconds: 0 });
  const track = { ...view.track, title: "Invented Other Title" };
  const retitled = { ...view, track };
  draw(root, "art", "playing", { view: retitled, positionSeconds: 0 });
  assert.equal(text(root.querySelector(".caption-title")), track.title);
  assert.ok(root.querySelector(".caption-artist .caption-end svg.barline"));
});

test("a lyrics step keeps the caption plain: the pane holds the end mark", () => {
  const { root, redraw } = timedPage(OUTRO_LINES);
  redraw(258, true);
  assert.equal(root.querySelector(".caption .caption-end"), null);
  const untimed = untimedPage();
  untimed.redraw(true);
  assert.equal(untimed.root.querySelector(".caption .caption-end"), null);
});

test("duplicate last stamps: the last line is current before the gap mark", () => {
  const lines = [
    { ms: 10000, text: "Invented first" },
    { ms: 10000, text: "Invented second" },
  ];
  const { redraw, current } = timedPage(lines);
  redraw(12, false);
  assert.equal(text(current()), "Invented second");
  redraw(14, false);
  assert.ok(current().classList.contains("gap-mark"));
});
