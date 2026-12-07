// Shared scaffolding for the live page suites.
//
// The `now` views come from the fixtures under fixtures/views/, which the
// relay's suites read too, so both sides test the one shape; the `/recent`
// answers come from fixtures/recent/, invented to the relay's `/recent` shape.
// The album and song notes, track facts, and status answers
// come from fixtures/album/, fixtures/song/, fixtures/track-facts/, and fixtures/status/,
// invented to round two's contract. The lyrics and the artist record below are
// invented, reusing the contract samples' names.
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { JSDOM } from "jsdom";

const PAGE_DIR = dirname(fileURLToPath(import.meta.url));
export const LIVE_DIR = dirname(PAGE_DIR);

/** Every JSON fixture under `fixtures/<folder>/`, by its file stem. */
function loadFixtures(folder) {
  const dir = join(LIVE_DIR, "fixtures", folder);
  /** @type {Record<string, any>} */
  const found = {};
  for (const name of readdirSync(dir)) {
    if (name.endsWith(".json")) {
      const text = readFileSync(join(dir, name), "utf8");
      found[name.slice(0, -".json".length)] = JSON.parse(text);
    }
  }
  return found;
}

/** Every fixture view, by its file stem (`playing-timed`, `idle`, ...). */
export function loadViews() {
  return loadFixtures("views");
}

/** Every fixture `/recent` answer, by its file stem (`many`, `few`, ...). */
export function loadRecent() {
  return loadFixtures("recent");
}

/** A storage seam over a plain map, as localStorage behaves. */
export function memoryStorage(initial = {}) {
  const items = new Map(Object.entries(initial));
  return {
    items,
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => {
      items.set(key, String(value));
    },
    removeItem: (key) => {
      items.delete(key);
    },
  };
}

/** A storage that refuses every call, as a locked-down browser does. */
export function refusingStorage() {
  const refuse = () => {
    throw new Error("storage refused");
  };
  return { getItem: refuse, setItem: refuse, removeItem: refuse };
}

/** Every fixture `/album/<key>` answer, by its file stem (`full`, `bare`). */
export function loadAlbums() {
  return loadFixtures("album");
}

/** Every fixture `/song/<key>` answer, by its file stem (`full`, `bare`). */
export function loadSongs() {
  return loadFixtures("song");
}

/** Every fixture `/track-facts/<key>` answer, by its file stem. */
export function loadFacts() {
  return loadFixtures("track-facts");
}

/** Every fixture `/status` answer, by its file stem (`four`, `empty`). */
export function loadStatus() {
  return loadFixtures("status");
}

/** A fresh jsdom document holding an empty `<main>`, as index.html does. */
export function makeRoot() {
  const dom = new JSDOM(
    '<!doctype html><main class="layout-split" id="live"></main>',
    { url: "http://127.0.0.1/" },
  );
  const root = dom.window.document.getElementById("live");
  return { dom, root };
}

/** Invented timed lyrics: a stamped line, an unstamped one, a stamped one. */
export function timedLyrics() {
  return {
    kind: "timed",
    lines: [
      {
        ms: 12000,
        text: "Lanterns low",
        words: [
          { ms: 12000, text: "Lanterns" },
          { ms: 12600, text: "low" },
        ],
      },
      { ms: 30000, text: "Over the harbor wall", words: [] },
      {
        ms: 60000,
        text: "Noon light on the water",
        words: [
          { ms: 60000, text: "Noon" },
          { ms: 60800, text: "light" },
          { ms: 61500, text: "on" },
          { ms: 61900, text: "the" },
          { ms: 62300, text: "water" },
        ],
      },
      { ms: 90000, text: "Ferry bells" },
    ],
  };
}

/** Invented untimed lyrics. */
export function untimedLyrics() {
  return {
    kind: "untimed",
    text: "Night ferry turning\nSlow across the sound\nWaltz until morning",
  };
}

/** An invented artist record, the shape /artist/<key> answers with. */
export function artistInfo(overrides) {
  return {
    name: "The Paper Lanterns",
    summary: "An invented harbor-town band that plays slow waltzes.",
    page_url: "https://en.wikipedia.org/wiki/Invented_Band_Page",
    photo: true,
    credit: {
      author: "Invented Photographer",
      license: "CC BY-SA 4.0",
      source_url: "https://commons.wikimedia.org/wiki/File:Invented_band.jpg",
    },
    ...overrides,
  };
}

/** The fake layout's sizes, in pixels: the anchor is a third of PANE_PX. */
export const PANE_PX = 600;
export const LINE_PX = 40;
export const BLOCK_PX = 900;
/** How much taller untimed text is with the end mark in its mark row. */
export const END_ROW_GROWTH_PX = 100;

/**
 * The fake height of untimed text `body`: BLOCK_PX, and END_ROW_GROWTH_PX
 * more while its mark row is the end mark, so a climb measured before
 * `ended` flipped reads differently from one measured after.
 * @param {Element} body
 * @returns {number}
 */
function untimedHeight(body) {
  const ended = body.querySelector(".untimed-mark.end-mark") !== null;
  return ended ? BLOCK_PX + END_ROW_GROWTH_PX : BLOCK_PX;
}

/**
 * Give `dom` a layout, since jsdom has none: the lyrics pane PANE_PX tall,
 * each timed line LINE_PX tall at its index, untimed text BLOCK_PX tall
 * (END_ROW_GROWTH_PX more once its mark row is the end mark).
 * Every read is counted, so a suite can prove a frame read nothing.
 * @returns {{count: number}}
 */
export function fakeLayout(dom) {
  const reads = { count: 0 };
  const proto = dom.window.HTMLElement.prototype;
  const has = (node, name) => node.classList.contains(name);
  // Every item of the timed list, its lines and the end mark alike.
  const isItem = (node) => node.tagName === "LI";
  const sizes = {
    clientHeight: (node) => (has(node, "lyrics-pane") ? PANE_PX : 0),
    offsetTop: (node) =>
      isItem(node)
        ? [...node.parentElement.children].indexOf(node) * LINE_PX
        : 0,
    offsetHeight: (node) => {
      if (isItem(node)) {
        return LINE_PX;
      }
      if (has(node, "lyrics-timed")) {
        return node.children.length * LINE_PX;
      }
      return has(node, "lyrics-untimed") ? untimedHeight(node) : 0;
    },
  };
  for (const [name, size] of Object.entries(sizes)) {
    Object.defineProperty(proto, name, {
      configurable: true,
      get() {
        reads.count += 1;
        return size(this);
      },
    });
  }
  return reads;
}

/**
 * A stand-in for the page's host: a clock the test moves, timers that run
 * when it passes them, and a count of redraws asked for. With `earlyMs`, a
 * timer longer than that fires that much early, as one can by a coarsened
 * browser clock; a shorter one fires on time, so a re-armed wait ends.
 * @param {{earlyMs?: number}} [options]
 */
export function fakeHost({ earlyMs = 0 } = {}) {
  const timers = [];
  const host = {
    nowMs: 0,
    redraws: 0,
    now: () => host.nowMs,
    after: (ms, run) => {
      const wait = ms > earlyMs ? ms - earlyMs : ms;
      const timer = { at: host.nowMs + wait, run };
      timers.push(timer);
      return () => {
        if (timers.includes(timer)) {
          timers.splice(timers.indexOf(timer), 1);
        }
      };
    },
    redraw: () => {
      host.redraws += 1;
    },
    /** How many timers are waiting to run. */
    pending: () => timers.length,
    /** Move the clock on by `ms`, running every timer it passes, in turn. */
    advance(ms) {
      const until = host.nowMs + ms;
      for (;;) {
        const due = timers
          .filter((t) => t.at <= until)
          .sort((a, b) => a.at - b.at)[0];
        if (!due) {
          break;
        }
        timers.splice(timers.indexOf(due), 1);
        host.nowMs = Math.max(host.nowMs, due.at);
        due.run();
      }
      host.nowMs = until;
    },
  };
  return host;
}

/**
 * Record every DOM change under `root`; `take()` returns those since the last.
 */
export function watchMutations(dom, root) {
  const observer = new dom.window.MutationObserver(() => {});
  observer.observe(root, {
    attributes: true,
    childList: true,
    characterData: true,
    subtree: true,
  });
  return { take: () => observer.takeRecords() };
}

/** The lyrics' written shift in pixels, read back from the moving element. */
export function shiftOf(root) {
  const body = root.querySelector(".lyrics-timed, .lyrics-untimed");
  return body.style.getPropertyValue("--lyrics-shift");
}

/** Normalized visible text of `node`. */
export function text(node) {
  return node.textContent.replace(/\s+/g, " ").trim();
}
