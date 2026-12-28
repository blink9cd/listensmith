// What one animation frame costs: a redraw that changes nothing visible
// touches no DOM and reads no layout, and a record arriving rebuilds only
// its own pane, never the art.
import assert from "node:assert/strict";
import test from "node:test";

import {
  artistInfo,
  fakeHost,
  fakeLayout,
  loadViews,
  makeRoot,
  timedLyrics,
  untimedLyrics,
  watchMutations,
} from "./live_test_helpers.mjs";
import { draw } from "./render.js";
import { DEFAULT_DISPLAY_PREFS } from "./setup_store.js";

const views = loadViews();
const TIMED = views["playing-timed"];
const UNTIMED = views["paused-untimed"];

/** A root with a fake layout and a mutation log, drawn once with `data`. */
function drawnOnce(step, state, data) {
  const { dom, root } = makeRoot();
  const reads = fakeLayout(dom);
  draw(root, step, state, data);
  return { dom, root, reads, changes: watchMutations(dom, root) };
}

test("a second timed draw on the same word touches nothing by default and sweeps fill only in karaoke mode", () => {
  const lyrics = timedLyrics();
  const page = drawnOnce("timed", "playing", {
    view: TIMED,
    positionSeconds: 61.25,
    lyrics,
  });
  page.reads.count = 0;
  // 61.4 s: still "light", still second 61; with karaokeFill off, zero DOM writes.
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.4,
    lyrics,
  });
  assert.deepEqual(page.changes.take(), []);
  assert.equal(page.reads.count, 0);

  // With karaokeFill enabled, only --word-fill updates on the word spans.
  const karaoke = { ...DEFAULT_DISPLAY_PREFS, karaokeFill: true };
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.25,
    lyrics,
    display: karaoke,
  });
  page.changes.take();
  page.reads.count = 0;
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.4,
    lyrics,
    display: karaoke,
  });
  const swept = page.changes.take();
  assert.ok(swept.length > 0);
  assert.ok(swept.every((record) => record.attributeName === "style"));
  assert.ok(swept.every((record) => record.target.classList.contains("word")));
  // Drawing the exact same position again touches nothing at all.
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.4,
    lyrics,
    display: karaoke,
  });
  assert.deepEqual(page.changes.take(), []);
  assert.equal(page.reads.count, 0);
});

test("a new word moves only the word marks and fills, with no layout read", () => {
  const lyrics = timedLyrics();
  const page = drawnOnce("timed", "playing", {
    view: TIMED,
    positionSeconds: 61.25,
    lyrics,
  });
  page.reads.count = 0;
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.6,
    lyrics,
  });
  const changed = page.changes.take();
  assert.ok(changed.length > 0);
  assert.ok(
    changed.every(
      (record) =>
        record.attributeName === "class" || record.attributeName === "style",
    ),
  );
  assert.ok(
    changed.every((record) => record.target.classList.contains("word")),
  );
  assert.equal(page.reads.count, 0);
});

test("a new line measures again", () => {
  const lyrics = timedLyrics();
  const page = drawnOnce("timed", "playing", {
    view: TIMED,
    positionSeconds: 61.25,
    lyrics,
  });
  page.reads.count = 0;
  draw(page.root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 91,
    lyrics,
  });
  assert.ok(page.reads.count > 0);
});

test("a second untimed draw under a pixel's move touches nothing", () => {
  const lyrics = untimedLyrics();
  const page = drawnOnce("untimed", "playing", {
    view: UNTIMED,
    positionSeconds: 95.5,
    lyrics,
  });
  page.reads.count = 0;
  // 95.6 s moves the text by under half a pixel of BLOCK_PX.
  draw(page.root, "untimed", "playing", {
    view: UNTIMED,
    positionSeconds: 95.6,
    lyrics,
  });
  assert.deepEqual(page.changes.take(), []);
  assert.equal(page.reads.count, 0);
});

test("the same step and state change no class on the root", () => {
  const page = drawnOnce("art", "playing", {
    view: views["art-only"],
    positionSeconds: 0,
  });
  // Within the same whole second, so the Cover's timer writes nothing either.
  draw(page.root, "art", "playing", {
    view: views["art-only"],
    positionSeconds: 0.5,
  });
  assert.deepEqual(page.changes.take(), []);
});

test("a resize measures again on the next draw, and asks for one", () => {
  const lyrics = timedLyrics();
  const host = fakeHost();
  const data = { view: TIMED, positionSeconds: 61.25, lyrics, host };
  const page = drawnOnce("timed", "playing", data);
  page.reads.count = 0;
  page.dom.window.dispatchEvent(new page.dom.window.Event("resize"));
  assert.equal(host.redraws, 1);
  draw(page.root, "timed", "playing", data);
  assert.ok(page.reads.count > 0);
});

test("a resize with no host still measures again on the next draw", () => {
  const lyrics = timedLyrics();
  const data = { view: TIMED, positionSeconds: 61.25, lyrics };
  const page = drawnOnce("timed", "playing", data);
  page.reads.count = 0;
  page.dom.window.dispatchEvent(new page.dom.window.Event("resize"));
  draw(page.root, "timed", "playing", data);
  assert.ok(page.reads.count > 0);
});

test("where ResizeObserver exists it watches the pane and the text", () => {
  const { dom, root } = makeRoot();
  fakeLayout(dom);
  const observers = [];
  dom.window.ResizeObserver = class {
    constructor(callback) {
      this.callback = callback;
      this.watched = [];
      this.connected = true;
      observers.push(this);
    }
    observe(node) {
      this.watched.push(node);
    }
    disconnect() {
      this.connected = false;
    }
  };
  const host = fakeHost();
  const data = { view: TIMED, positionSeconds: 61.25, host };
  draw(root, "timed", "playing", data);
  draw(root, "timed", "playing", { ...data, lyrics: timedLyrics() });
  const [first, second] = observers;
  // The lyrics' arrival rebuilt the pane, so the first observer let go.
  assert.equal(first.connected, false);
  assert.deepEqual(
    second.watched.map((node) => node.className),
    ["lyrics-pane", "lyrics-timed"],
  );
  second.callback([]);
  assert.equal(host.redraws, 1);
  // Idle drops the pane, and its observer with it.
  draw(root, "idle", "idle", { view: views.idle, positionSeconds: 0 });
  assert.equal(second.connected, false);
});

test("the lyrics arriving leave the art image and the caption in place", () => {
  const { root } = makeRoot();
  draw(root, "timed", "playing", { view: TIMED, positionSeconds: 61.25 });
  const img = root.querySelector("img.art");
  const caption = root.querySelector(".caption");
  draw(root, "timed", "playing", {
    view: TIMED,
    positionSeconds: 61.3,
    lyrics: timedLyrics(),
  });
  assert.equal(root.querySelector("img.art"), img);
  assert.equal(root.querySelector(".caption"), caption);
  assert.ok(root.querySelector(".lyrics-timed"));
});

test("retimed lyrics for the same key redraw the pane at the position", () => {
  const { root } = makeRoot();
  const data = { view: TIMED, positionSeconds: 61.25, lyrics: timedLyrics() };
  draw(root, "timed", "playing", data);
  const pane = root.querySelector(".lyrics-pane");
  assert.equal(root.querySelector(".is-current-word").textContent, "light");
  // The relay now serves every stamp half a second sooner.
  const retimed = timedLyrics();
  for (const line of retimed.lines) {
    line.ms -= 500;
    for (const word of line.words ?? []) {
      word.ms -= 500;
    }
  }
  draw(root, "timed", "playing", { ...data, lyrics: retimed });
  assert.notEqual(root.querySelector(".lyrics-pane"), pane);
  assert.equal(root.querySelector(".is-current-word").textContent, "on");
});

test("a caption change rebuilds the caption alone", () => {
  const { root } = makeRoot();
  draw(root, "art", "playing", { view: TIMED, positionSeconds: 0 });
  const img = root.querySelector("img.art");
  const track = { ...TIMED.track, favorited: false };
  draw(root, "art", "playing", {
    view: { ...TIMED, track },
    positionSeconds: 0,
  });
  assert.equal(root.querySelector("img.art"), img);
  assert.equal(root.querySelector(".favorite"), null);
});

test("leaving a lyrics step drops the pane; its cell keeps its note", () => {
  const { root } = makeRoot();
  draw(root, "timed", "playing", { view: TIMED, positionSeconds: 0 });
  const tiles = [...root.children];
  draw(root, "art", "playing", { view: TIMED, positionSeconds: 0 });
  assert.equal(root.querySelector(".lyrics-pane"), null);
  assert.deepEqual([...root.children], tiles);
  assert.equal(
    root.querySelector(".tile-lyrics > .cell-note").textContent,
    "No lyrics for this track",
  );
});

test("a late artist record leaves a lyrics pane in place", () => {
  for (const [step, lyrics] of [
    ["timed", timedLyrics()],
    ["untimed", untimedLyrics()],
  ]) {
    const { root } = makeRoot();
    const data = { view: TIMED, positionSeconds: 61.25, lyrics };
    draw(root, step, "playing", data);
    const pane = root.querySelector(".lyrics-pane");
    draw(root, step, "playing", { ...data, artist: artistInfo() });
    assert.equal(root.querySelector(".lyrics-pane"), pane);
  }
});

test("the artist record arriving fills an Artist cell waiting for it", () => {
  const view = views["artist-panel"];
  const cells = ["cover", "artist"];
  const { root } = makeRoot();
  draw(root, "artist", "playing", { view, positionSeconds: 0, cells });
  // Flagged and on its way: the cell is empty, with no note yet.
  assert.equal(root.querySelector(".artist-panel"), null);
  assert.equal(root.querySelector(".cell-note"), null);
  assert.equal(root.querySelector(".tile-artist").children.length, 0);
  const art = root.querySelector("img.art");
  draw(root, "artist", "playing", {
    view,
    positionSeconds: 0,
    artist: artistInfo(),
    cells,
  });
  assert.ok(root.querySelector(".tile-artist > .artist-panel"));
  assert.equal(root.querySelector(".cell-note"), null);
  assert.equal(root.querySelector("img.art"), art);
});
