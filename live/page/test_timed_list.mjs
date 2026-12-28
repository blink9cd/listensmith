// The timed list's marks under a fake layout: the gap mark for a wordless
// line mid-song, the intro mark for one before the first sung line, and the
// timing both keep, current at their line's start and moved to the anchor.
import assert from "node:assert/strict";
import test from "node:test";

import {
  fakeLayout,
  loadViews,
  makeRoot,
  shiftOf,
  text,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { DEFAULT_DISPLAY_PREFS } from "./setup_store.js";

const TIMED = loadViews()["playing-timed"];

/** Invented timed lyrics with a wordless line at 30 s, drawn at `seconds`. */
function gapPage(seconds, gap) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lines = [
    { ms: 12000, text: "Lanterns low" },
    { ms: 30000, ...gap },
    { ms: 60000, text: "Noon light on the water" },
  ];
  // One document for every redraw, as the page holds one per fetch.
  const lyrics = { kind: "timed", lines };
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
    });
  redraw(seconds);
  const items = root.querySelectorAll(".lyrics-timed > li");
  // Item 0 is the intro mark, since the first line starts at 12 s.
  return { root, redraw, gapItem: items[2] };
}

test("a wordless line mid-song draws the gap mark, a dim row of three notes", () => {
  for (const gap of [{ text: "" }, { text: "   " }, { text: " ", words: [] }]) {
    const { gapItem } = gapPage(20, gap);
    assert.ok(gapItem.classList.contains("line"));
    assert.ok(gapItem.classList.contains("gap-mark"));
    assert.equal(gapItem.textContent, "♪ ♪ ♪");
    assert.equal(gapItem.getAttribute("aria-hidden"), "true");
    assert.equal(gapItem.querySelector(".word"), null);
    assert.ok(!gapItem.classList.contains("is-current"));
  }
});

test("a line stamped only with blank words is wordless too", () => {
  const words = [
    { ms: 30000, text: "" },
    { ms: 30500, text: "  " },
  ];
  const { gapItem } = gapPage(20, { text: "", words });
  assert.ok(gapItem.classList.contains("gap-mark"));
  assert.equal(gapItem.textContent, "♪ ♪ ♪");
  assert.equal(gapItem.querySelector(".word"), null);
});

test("the gap mark keeps its timing: current at its start, at the anchor", () => {
  const words = [{ ms: 30000, text: " " }];
  const { root, redraw, gapItem } = gapPage(29, { text: "", words });
  assert.equal(text(root.querySelector(".is-current")), "Lanterns low");
  redraw(31);
  assert.equal(root.querySelector(".is-current"), gapItem);
  assert.equal(root.querySelector(".is-current-word"), null);
  // Item 2's center is at 100 px: shifted down 100 px to the anchor.
  assert.equal(shiftOf(root), "100px");
  redraw(60);
  assert.equal(
    text(root.querySelector(".is-current")),
    "Noon light on the water",
  );
});

/** Invented timed lyrics opening with `opening` wordless lines, drawn at `seconds`. */
function introPage(seconds, opening) {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lines = [
    ...opening,
    { ms: 12000, text: "Lanterns low" },
    { ms: 30000, text: "" },
  ];
  // One document for every redraw, as the page holds one per fetch.
  const lyrics = { kind: "timed", lines };
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
    });
  redraw(seconds);
  return { root, redraw, items: root.querySelectorAll(".lyrics-timed > li") };
}

test("a wordless line before the first sung line draws the intro mark, one note", () => {
  const { items } = introPage(1, [{ ms: 0, text: "" }]);
  const intro = items[0];
  assert.ok(intro.classList.contains("line"));
  assert.ok(intro.classList.contains("intro-mark"));
  assert.ok(!intro.classList.contains("gap-mark"));
  assert.equal(intro.textContent, "♪");
  assert.equal(intro.getAttribute("aria-hidden"), "true");
  // The wordless line after a sung one is a gap mark, not the intro.
  assert.ok(items[2].classList.contains("gap-mark"));
  assert.ok(!items[2].classList.contains("intro-mark"));
});

test("with no sung line at all, a wordless line is a gap mark, not the intro", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 1,
    lyrics: { kind: "timed", lines: [{ ms: 0, text: "" }] },
  });
  const first = root.querySelector(".lyrics-timed > li");
  assert.ok(first.classList.contains("gap-mark"));
  assert.ok(!first.classList.contains("intro-mark"));
});

test("the intro mark keeps its timing: current at its start, at the anchor", () => {
  const { root, redraw, items } = introPage(1, [{ ms: 0, text: "" }]);
  assert.equal(root.querySelector(".is-current"), items[0]);
  // Item 0's center is at 20 px: shifted down 180 px to the anchor.
  assert.equal(shiftOf(root), "180px");
  redraw(13);
  assert.equal(text(root.querySelector(".is-current")), "Lanterns low");
});

test("a line with words keeps them, whatever its own text", () => {
  const words = [{ ms: 30000, text: "Harbor" }];
  const { gapItem } = gapPage(20, { text: "", words });
  assert.ok(!gapItem.classList.contains("gap-mark"));
  assert.equal(text(gapItem), "Harbor");
});

test("a late first line gets the intro mark at 0:00, before it", () => {
  const { root, items } = introPage(1, []);
  assert.ok(items[0].classList.contains("intro-mark"));
  assert.equal(text(items[1]), "Lanterns low");
  assert.equal(root.querySelector(".is-current"), items[0]);
});

test("every wordless line before the first sung one folds into one intro mark", () => {
  const opening = [
    { ms: 0, text: "" },
    { ms: 5000, text: " ", words: [{ ms: 5000, text: " " }] },
  ];
  const { root, redraw, items } = introPage(1, opening);
  assert.equal(root.querySelectorAll(".intro-mark").length, 1);
  assert.equal(text(items[1]), "Lanterns low");
  redraw(6);
  assert.equal(root.querySelector(".is-current"), items[0]);
});

test("a song sung from 0:00 has no intro mark", () => {
  const { root } = introPage(1, [{ ms: 0, text: "Sung at once" }]);
  assert.equal(root.querySelector(".intro-mark"), null);
  assert.equal(text(root.querySelector(".is-current")), "Sung at once");
});

test("duet right alignment, split-syllable words, word fill, and backing vocals", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lyrics = {
    kind: "timed",
    lines: [
      {
        ms: 0,
        end: 4000,
        text: "happy day",
        side: "right",
        words: [
          { ms: 0, end: 1000, text: "hap", space: false },
          { ms: 1000, end: 2000, text: "py", space: true },
          { ms: 2000, end: 3000, text: "day" },
        ],
        bg: {
          ms: 1500,
          end: 3500,
          text: "stay close",
          words: [
            { ms: 1500, end: 2500, text: "stay" },
            { ms: 2500, end: 3500, text: "close" },
          ],
        },
      },
      {
        ms: 5000,
        text: "next line",
        bg: { ms: 5500, text: "plain bg" },
      },
    ],
  };
  const karaoke = { ...DEFAULT_DISPLAY_PREFS, karaokeFill: true };
  const redraw = (at, display = karaoke) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
      display,
    });
  redraw(0.5);
  const items = root.querySelectorAll(".lyrics-timed > li");
  assert.ok(items[0].classList.contains("is-duet-right"));
  assert.ok(!items[1].classList.contains("is-duet-right"));
  const words = items[0].querySelectorAll(":scope > .word");
  assert.equal(words[0].style.getPropertyValue("--word-fill"), "50%");
  assert.equal(words[1].style.getPropertyValue("--word-fill"), "0%");
  // Split syllables ("hap" + "py") have no space text node between them.
  assert.equal(words[0].nextSibling, words[1]);
  const bg = items[0].querySelector(".line-bg");
  assert.ok(bg);
  assert.ok(!bg.classList.contains("is-active"));
  // Advance into backing vocal window.
  redraw(2.0);
  assert.ok(bg.classList.contains("is-active"));
  const bgWords = bg.querySelectorAll(".word");
  assert.equal(bgWords[0].style.getPropertyValue("--word-fill"), "50%");
  assert.ok(bgWords[0].classList.contains("is-current-word"));
  assert.ok(!bgWords[0].classList.contains("is-sung-word"));
  assert.ok(!bgWords[1].classList.contains("is-current-word"));
  // Advance to second backing vocal word: first becomes sung, second becomes current.
  redraw(3.0);
  assert.ok(bgWords[0].classList.contains("is-sung-word"));
  assert.ok(bgWords[1].classList.contains("is-current-word"));
  // Disabling karaokeFill clears --word-fill on both main and backing words.
  redraw(2.0, DEFAULT_DISPLAY_PREFS);
  assert.equal(words[0].style.getPropertyValue("--word-fill"), "");
  assert.equal(bgWords[0].style.getPropertyValue("--word-fill"), "");
  // Move to line 2: line 1's fills, word states, and bg active class clear; plain bg activates.
  redraw(5.6);
  assert.equal(words[0].style.getPropertyValue("--word-fill"), "");
  assert.ok(!bg.classList.contains("is-active"));
  assert.ok(!bgWords[0].classList.contains("is-current-word"));
  assert.ok(!bgWords[0].classList.contains("is-sung-word"));
  const bg2 = items[1].querySelector(".line-bg");
  assert.ok(bg2?.classList.contains("is-active"));
  assert.equal(bg2?.textContent, "plain bg");
});

test("depth cues tag lines by distance and gap-mark notes light at thirds", () => {
  const { root, redraw, gapItem } = gapPage(12, { text: "" });
  const items = root.querySelectorAll(".lyrics-timed > li");
  // Item 1 is current; item 0 and 2 are depth 1, item 3 is depth 2, item 4 is depth 3.
  assert.equal(items[1].getAttribute("data-depth"), null);
  assert.equal(items[0].getAttribute("data-depth"), "1");
  assert.equal(items[2].getAttribute("data-depth"), "1");
  assert.equal(items[3].getAttribute("data-depth"), "2");
  // Gap runs 30s..60s: at 40s (1/3) 1 note lit, at 50s (2/3) 2 lit, at 59s (97%) 3 lit.
  redraw(40);
  assert.equal(gapItem.querySelectorAll(".gap-note.is-lit").length, 1);
  redraw(50);
  assert.equal(gapItem.querySelectorAll(".gap-note.is-lit").length, 2);
  redraw(59);
  assert.equal(gapItem.querySelectorAll(".gap-note.is-lit").length, 3);
  // Leaving the gap clears its lit notes.
  redraw(60);
  assert.equal(gapItem.querySelectorAll(".gap-note.is-lit").length, 0);
});

test("word-only backing vocal rows render while blank backing rows are omitted", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lyrics = {
    kind: "timed",
    lines: [
      {
        ms: 0,
        text: "main line",
        bg: { ms: 500, text: "", words: [{ ms: 500, text: "Ooh" }] },
      },
      {
        ms: 3000,
        text: "second line",
        bg: { ms: 3500, text: "   " },
      },
    ],
  };
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 0.6,
    lyrics,
  });
  const items = root.querySelectorAll(".lyrics-timed > li");
  const bg = items[0].querySelector(".line-bg");
  assert.ok(bg);
  assert.equal(bg.textContent, "Ooh");
  assert.equal(bg.querySelectorAll(".word").length, 1);
  assert.equal(items[1].querySelector(".line-bg"), null);
});

test("null entries in main and backing words keep DOM spans and karaoke progress aligned", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const lyrics = /** @type {any} */ ({
    kind: "timed",
    lines: [
      {
        ms: 0,
        end: 3000,
        text: "Hi",
        words: [null, { ms: 1000, end: 2000, text: "Hi" }],
        bg: {
          ms: 1000,
          end: 2000,
          text: "Hi",
          words: [null, { ms: 1000, end: 2000, text: "Hi" }],
        },
      },
      {
        ms: 3000,
        end: 5000,
        text: "Hi",
        words: [{ ms: 3000, end: 4000, text: "Hi" }, null],
        bg: {
          ms: 3000,
          end: 4000,
          text: "Hi",
          words: [{ ms: 3000, end: 4000, text: "Hi" }, null],
        },
      },
    ],
  });
  const karaoke = { ...DEFAULT_DISPLAY_PREFS, karaokeFill: true };
  const redraw = (at) =>
    draw(root, "timed", "playing", {
      view: TIMED,
      positionSeconds: at,
      lyrics,
      display: karaoke,
    });

  redraw(1.5);
  const items = root.querySelectorAll(".lyrics-timed > li");
  const main0 = items[0].querySelectorAll(":scope > .word");
  assert.equal(main0.length, 1);
  assert.equal(main0[0].textContent, "Hi");
  assert.ok(main0[0].classList.contains("is-current-word"));
  assert.equal(main0[0].style.getPropertyValue("--word-fill"), "50%");
  const bg0 = items[0].querySelectorAll(".line-bg > .word");
  assert.equal(bg0.length, 1);
  assert.ok(bg0[0].classList.contains("is-current-word"));
  assert.equal(bg0[0].style.getPropertyValue("--word-fill"), "50%");

  redraw(3.5);
  const main1 = items[1].querySelectorAll(":scope > .word");
  assert.equal(main1.length, 1);
  assert.equal(main1[0].textContent, "Hi");
  assert.ok(main1[0].classList.contains("is-current-word"));
  assert.equal(main1[0].style.getPropertyValue("--word-fill"), "50%");
  const bg1 = items[1].querySelectorAll(".line-bg > .word");
  assert.equal(bg1.length, 1);
  assert.ok(bg1[0].classList.contains("is-current-word"));
  assert.equal(bg1[0].style.getPropertyValue("--word-fill"), "50%");
});
