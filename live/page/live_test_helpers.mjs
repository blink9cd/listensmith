// Shared scaffolding for the live page suites.
//
// The `now` views come from the fixtures under fixtures/views/, which the
// relay's suites read too, so both sides test the one shape. The lyrics and
// the artist record below are invented, reusing the contract samples' names.
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { JSDOM } from "jsdom";

const PAGE_DIR = dirname(fileURLToPath(import.meta.url));
export const LIVE_DIR = dirname(PAGE_DIR);
const VIEWS_DIR = join(LIVE_DIR, "fixtures", "views");

/** Every fixture view, by its file stem (`playing-timed`, `idle`, ...). */
export function loadViews() {
  /** @type {Record<string, any>} */
  const views = {};
  for (const name of readdirSync(VIEWS_DIR)) {
    if (name.endsWith(".json")) {
      const text = readFileSync(join(VIEWS_DIR, name), "utf8");
      views[name.slice(0, -".json".length)] = JSON.parse(text);
    }
  }
  return views;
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

/** Normalized visible text of `node`. */
export function text(node) {
  return node.textContent.replace(/\s+/g, " ").trim();
}
