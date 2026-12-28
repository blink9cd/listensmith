// index.html and its stylesheets: the static file:// line, the served
// paths the relay answers, no inline script or style (the relay's CSP
// forbids both), and clamp() sizes so a smaller screen keeps the layout.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { JSDOM } from "jsdom";

import { LIVE_DIR } from "./live_test_helpers.mjs";

const HTML = readFileSync(join(LIVE_DIR, "index.html"), "utf8");
// The stylesheets in the order index.html links them, read as one.
const SHEETS = [
  "live.css",
  "views.css",
  "tile_views.css",
  "picker.css",
  "controls.css",
  "lyrics_polish.css",
  "history_views.css",
];
const CSS = SHEETS.map((name) =>
  readFileSync(join(LIVE_DIR, name), "utf8"),
).join("\n");
const doc = new JSDOM(HTML).window.document;

/** The body of the stylesheet's rule whose selector list holds `selector`. */
function ruleBody(selector) {
  for (const [, selectors, body] of CSS.matchAll(/([^{}]+)\{([^}]*)\}/g)) {
    const names = selectors.replace(/\/\*[\s\S]*?\*\//g, "").split(",");
    if (names.some((name) => name.trim() === selector)) {
      return body;
    }
  }
  return null;
}

const LANDSCAPE = "(orientation: landscape)";
const PORTRAIT = "(orientation: portrait)";
const HALVES_ROWS = /grid-template-rows:\s*minmax\(0, 1fr\) minmax\(0, 1fr\);/;
const HALVES_COLUMNS =
  /grid-template-columns:\s*minmax\(0, 1fr\) minmax\(0, 1fr\);/;

/**
 * The body of the rule for `selector` inside the stylesheets' `@media
 * <query>` blocks (ruleBody skips them: its pattern reads one level), or
 * null when none holds it.
 */
function mediaRule(query, selector) {
  const opening = `@media ${query} {`;
  for (
    let at = CSS.indexOf(opening);
    at >= 0;
    at = CSS.indexOf(opening, at + 1)
  ) {
    const start = at + opening.length;
    let depth = 1;
    let end = start;
    while (depth > 0) {
      depth += { "{": 1, "}": -1 }[CSS[end]] ?? 0;
      end += 1;
    }
    for (const [, names, body] of CSS.slice(start, end - 1).matchAll(
      /([^{}]+)\{([^}]*)\}/g,
    )) {
      if (names.split(",").some((name) => name.trim() === selector)) {
        return body;
      }
    }
  }
  return null;
}

test("opened from a file, the page says exactly where it works", () => {
  const note = doc.getElementById("served-note");
  assert.equal(
    note.textContent.trim(),
    "This page only works when served by listensmith relay",
  );
  assert.equal(note.hidden, false);
});

test("the tab's title is the page's display name, capitalized", () => {
  assert.equal(doc.title, "Listensmith Live");
});

test("the root is the split layout's main element", () => {
  const main = doc.querySelector("main#live");
  assert.ok(main.classList.contains("layout-split"));
});

test("the tab's icons are the relay's", () => {
  const icon = doc.querySelector('link[rel="icon"]');
  assert.equal(icon.getAttribute("href"), "/live/icon.svg");
  assert.equal(icon.getAttribute("type"), "image/svg+xml");
  const home = doc.querySelector('link[rel="apple-touch-icon"]');
  assert.equal(home.getAttribute("href"), "/live/apple-touch-icon.png");
});

test("the page loads its files from the relay's /live/ routes", () => {
  // The views' sheet after the page's, so it may use the page's properties.
  const links = [...doc.querySelectorAll('link[rel="stylesheet"]')];
  assert.deepEqual(
    links.map((link) => link.getAttribute("href")),
    SHEETS.map((name) => `/live/${name}`),
  );
  const scripts = doc.querySelectorAll("script");
  assert.equal(scripts.length, 1);
  assert.equal(scripts[0].getAttribute("type"), "module");
  assert.equal(scripts[0].getAttribute("src"), "/live/page/main.js");
});

test("nothing inline: no script body, no style element or attribute", () => {
  assert.equal(doc.querySelector("script").textContent, "");
  assert.equal(doc.querySelector("style"), null);
  assert.equal(doc.querySelector("[style]"), null);
});

test("the stylesheet sizes text with clamp()", () => {
  assert.match(CSS, /font-size:\s*clamp\(/);
  assert.match(CSS, /\.layout-split\b/);
});

test("the end mark sits left, like the lines, not centered", () => {
  const rule = CSS.match(/\.end-mark\s*\{([^}]*)\}/);
  assert.ok(rule);
  assert.doesNotMatch(rule[1], /text-align/);
});

test("the end mark's barline is sized with the text, in em", () => {
  const rule = ruleBody(".end-mark .barline");
  assert.ok(rule);
  assert.match(rule, /height:\s*[\d.]+em/);
  assert.match(rule, /width:\s*[\d.]+em/);
});

test("the lyrics header is see-through: no band hides a passing line", () => {
  const rule = ruleBody(".lyrics-header");
  assert.ok(rule);
  assert.doesNotMatch(rule, /background/);
});

test("the lyrics header is in the accent color, sized from its pane", () => {
  const rule = ruleBody(".lyrics-header");
  assert.match(rule, /color:\s*var\(--accent\)/);
  assert.match(rule, /font-size:\s*var\(--head-font\)/);
  assert.match(ruleBody(".lyrics-pane"), /--head-font:\s*clamp\(/);
});

test("the timer is one row: elapsed, the bar taking the rest, then the total", () => {
  const row = ruleBody(".time-header");
  assert.match(row, /display:\s*flex/);
  assert.doesNotMatch(row, /position:\s*absolute/);
  assert.match(ruleBody(".time-bar"), /flex:\s*1/);
});

test("the timer is exactly as wide as the art, from one --art-side", () => {
  // The stack is the size container, so its children size from it: the
  // art's side is the smaller of its width and its height less the timer.
  const stack = ruleBody(".art-stack");
  assert.match(stack, /container-type:\s*size/);
  assert.match(
    stack,
    /--art-side:\s*min\(\s*100cqw,\s*100cqh - var\(--time-font\) \* var\(--time-line\) - var\(--stack-gap\)\s*\)/,
  );
  assert.match(stack, /gap:\s*var\(--stack-gap\)/);
  const frame = ruleBody(".art-frame");
  assert.match(frame, /width:\s*var\(--art-side\)/);
  assert.match(frame, /height:\s*var\(--art-side\)/);
  assert.match(
    ruleBody(".art-stack > .time-header"),
    /width:\s*var\(--art-side\)/,
  );
});

test("the layouts: One whole, Four two by two always", () => {
  const one = /grid-template-columns:\s*minmax\(0, 1fr\);/;
  assert.match(ruleBody(".shape-one"), one);
  assert.match(
    ruleBody(".shape-one"),
    /grid-template-rows:\s*minmax\(0, 1fr\);/,
  );
  // Two, Three, and Four share two even rows and two even columns; the
  // orientation then turns Two and Three.
  for (const shape of [".shape-two", ".shape-three", ".shape-four"]) {
    assert.match(ruleBody(shape), HALVES_ROWS, shape);
    assert.match(ruleBody(shape), HALVES_COLUMNS, shape);
  }
  for (const query of [LANDSCAPE, PORTRAIT]) {
    assert.equal(mediaRule(query, ".shape-four"), null, query);
  }
  assert.doesNotMatch(CSS, /large-two|two-by-two/);
});

test("the lyric window fades its top band out under the header", () => {
  const rule = CSS.match(/\.lyrics-window\s*\{([^}]*)\}/);
  assert.ok(rule);
  const mask = rule[1].match(/mask-image:\s*linear-gradient\(([^;]*)\);/);
  assert.ok(mask, "a gradient mask");
  // Transparent through the header, opaque a short fade under it.
  assert.match(mask[1], /^\s*to bottom,\s*transparent var\(--fade-start\),/);
  assert.match(
    mask[1],
    /#000 calc\(var\(--fade-start\) \+ var\(--fade-length\)\)/,
  );
  // The mask is the lyrics' alone: the header and the timer draw whole.
  for (const name of [
    ".lyrics-pane",
    ".lyrics-header",
    ".time-header",
    ".time-elapsed",
    ".time-total",
    ".time-bar",
  ]) {
    assert.doesNotMatch(ruleBody(name), /mask/, name);
  }
});

test("the fade starts under the line the header's own sizes place", () => {
  const pane = ruleBody(".lyrics-pane");
  assert.match(pane, /--fade-start:\s*calc\(/);
  assert.match(pane, /var\(--head-font\) \* var\(--head-line\)/);
  // The header's sizes are the custom properties the fade adds up.
  const head = ruleBody(".lyrics-header");
  assert.match(head, /line-height:\s*var\(--head-line\)/);
  assert.match(head, /margin:\s*0;/);
});

test("the caption's barline is sized in em with its text", () => {
  const rule = ruleBody(".caption-end .barline");
  assert.ok(rule);
  assert.match(rule, /height:\s*[\d.]+em/);
  assert.match(rule, /width:\s*[\d.]+em/);
});

/** The `name` declaration in `rule` as a number of em, else NaN. */
function emOf(rule, name) {
  const found = rule.match(new RegExp(`(?:^|[;\\s])${name}:\\s*([\\d.]+)em`));
  return found ? Number(found[1]) : Number.NaN;
}

test("the caption's barline is out of flow, past the artist's name", () => {
  // Positioned off the name's own box, the mark neither shifts the centered
  // artist line nor wraps it when the track ends.
  const name = ruleBody(".caption-artist-name");
  assert.ok(name);
  assert.match(name, /position:\s*relative/);
  const mark = ruleBody(".caption-end");
  assert.match(mark, /position:\s*absolute/);
  assert.match(mark, /left:\s*100%/);
  // The artist line keeps room for the mark on both sides, so a name that
  // fills the line still holds the mark inside the caption.
  const reach =
    emOf(mark, "margin-inline-start") +
    emOf(ruleBody(".caption-end .barline"), "width");
  const artist = ruleBody(".caption-artist");
  assert.equal(emOf(artist, "padding-inline"), reach);
});

test("the wall has one look: no ?wall= parameter is read", () => {
  // A URL with ?wall=drift or ?wall=swap draws the page as no parameter
  // does: main.js asks the query only for ?awake=, and the stylesheet has
  // no per-mode wall rule.
  const main = readFileSync(join(LIVE_DIR, "page", "main.js"), "utf8");
  assert.doesNotMatch(main, /wallMode|["']wall["']/);
  assert.doesNotMatch(CSS, /\.wall-(drift|swap)\b/);
  const drift = CSS.match(/\.wall-grid\s*\{([^}]*)\}/);
  assert.match(drift[1], /animation:\s*wall-drift/);
});

test("the wall's tiles are fixed squares in centered, wrapping rows", () => {
  const grid = CSS.match(/\.wall-grid\s*\{([^}]*)\}/)[1];
  assert.match(grid, /flex-wrap:\s*wrap/);
  assert.match(grid, /justify-content:\s*center/);
  assert.match(grid, /align-content:\s*center/);
  assert.doesNotMatch(grid, /grid-template/);
  const tile = CSS.match(/\.wall-tile\s*\{([^}]*)\}/)[1];
  assert.match(tile, /width:\s*var\(--wall-tile\)/);
  assert.match(tile, /height:\s*var\(--wall-tile\)/);
});

test("the picker's button sits in a corner over the tiles, the panel beside it", () => {
  const button = ruleBody(".picker-button");
  assert.match(button, /position:\s*fixed/);
  assert.match(button, /inset-block-start:/);
  assert.match(button, /inset-inline-end:/);
  assert.match(ruleBody(".picker"), /position:\s*fixed/);
  // A hidden button stays hidden whatever its display rule says.
  assert.match(ruleBody(".picker-button[hidden]"), /display:\s*none/);
});

test("a long artist summary shrinks to fit; the photo and links keep their size", () => {
  // Regression: a summary taller than its tile overflowed the centered
  // panel both ways, so overflow: hidden cut off the photo's top and the
  // text's foot. The summary is now the one part that gives up room.
  const panel = ruleBody(".artist-panel");
  assert.match(panel, /justify-content:\s*safe center/);
  const summary = ruleBody(".artist-summary");
  assert.match(summary, /overflow:\s*hidden/);
  assert.match(summary, /min-height:\s*0/);
  assert.match(summary, /flex:\s*0 1 auto/);
  assert.match(ruleBody(".artist-photo"), /flex:\s*none/);
  for (const name of [".artist-credit", ".artist-more"]) {
    assert.match(ruleBody(name), /flex:\s*none/, name);
  }
});

test("a cut-off artist summary fades out at its foot via a transparent mask", () => {
  // Linear mask fade lets the ambient backdrop wash flow seamlessly behind it.
  const summary = ruleBody(".artist-summary");
  assert.ok(summary);
  assert.match(
    summary,
    /mask-image:\s*linear-gradient\(\s*to bottom,\s*#000 calc\(100% - [\d.]+em\),\s*transparent\s*\)/,
  );
  assert.equal(ruleBody(".artist-summary::after"), null);
});

test("wide, Two is side by side and Three's first cell the left half", () => {
  assert.match(
    mediaRule(LANDSCAPE, ".shape-two"),
    /grid-template-rows:\s*minmax\(0, 1fr\);/,
  );
  // Its two even columns are the shared rule's.
  // The tile (:first-of-type so .ambient-backdrop does not shift it) and the
  // picker's cell button by name, never any first child.
  for (const first of [".tile:first-of-type", ".picker-cell:first-child"]) {
    assert.match(
      mediaRule(LANDSCAPE, `.shape-three > ${first}`),
      /grid-row:\s*span 2/,
      first,
    );
  }
});

test("upright, Two is one above the other and Three's first cell the top half", () => {
  // Its two even rows are the shared rule's.
  assert.match(
    mediaRule(PORTRAIT, ".shape-two"),
    /grid-template-columns:\s*minmax\(0, 1fr\);/,
  );
  // The tile (:first-of-type so .ambient-backdrop does not shift it) and the
  // picker's cell button by name, never any first child.
  for (const first of [".tile:first-of-type", ".picker-cell:first-child"]) {
    assert.match(
      mediaRule(PORTRAIT, `.shape-three > ${first}`),
      /grid-column:\s*span 2/,
      first,
    );
  }
});

test("a cell's note is quiet: centered, in the dim text color", () => {
  const note = ruleBody(".cell-note");
  assert.match(note, /color:\s*var\(--ink-dim\)/);
  assert.match(note, /text-align:\s*center/);
  assert.match(note, /align-items:\s*center/);
  assert.match(note, /justify-content:\s*center/);
  assert.match(note, /font-size:\s*clamp\([^)]*cqmin/);
});

test("a cell's note stacks its icon over its words, the icon stroked dim", () => {
  const note = ruleBody(".cell-note");
  assert.match(note, /flex-direction:\s*column/);
  assert.match(note, /gap:/);
  const icon = ruleBody(".cell-icon");
  assert.match(icon, /fill:\s*none/);
  assert.match(icon, /stroke:\s*currentcolor/i);
  assert.match(icon, /stroke-width:\s*1\.6/);
  assert.match(icon, /stroke-linecap:\s*round/);
  assert.match(icon, /stroke-linejoin:\s*round/);
  // Sized from the tile, as the note's words are.
  assert.match(icon, /width:\s*clamp\([^)]*cqmin/);
  assert.match(icon, /height:\s*clamp\([^)]*cqmin/);
});

test("Track facts with no counts says so in the dim text color", () => {
  assert.match(ruleBody(".facts-none"), /color:\s*var\(--ink-dim\)/);
});

test("a bare Lyrics over cover draws its cover sharp, as the Cover view would", () => {
  const art = ruleBody(".lyrics-over.is-bare .lyrics-over-backdrop > img");
  assert.match(art, /filter:\s*none/);
  assert.match(art, /transform:\s*none/);
});

test("the picker shows each layout's drawing for this screen's orientation", () => {
  assert.match(mediaRule(LANDSCAPE, ".drawing-tall"), /display:\s*none/);
  assert.match(mediaRule(PORTRAIT, ".drawing-wide"), /display:\s*none/);
  // Its cells grid lays out by the page's own shape-* rules.
  assert.match(ruleBody(".picker-cells"), /display:\s*grid/);
  for (const gone of [".picker-tile", ".picker-reset"]) {
    assert.equal(ruleBody(gone), null, gone);
  }
});

test("Lyrics over cover blurs and dims its cover, full-bleed, behind the lines", () => {
  const backdrop = ruleBody(".lyrics-over-backdrop");
  assert.match(backdrop, /position:\s*absolute/);
  assert.match(backdrop, /inset:\s*0/);
  const art = ruleBody(".lyrics-over-backdrop > img");
  assert.match(art, /object-fit:\s*cover/);
  assert.match(art, /filter:\s*blur\([\d.]+px\) brightness\(0?\.\d+\)/);
  // The lyrics draw over it.
  assert.match(ruleBody(".lyrics-over > .lyrics-pane"), /position:\s*relative/);
});

test("Artist and album stacks its halves in a tile taller than wide", () => {
  assert.match(ruleBody(".artist-album"), /flex-direction:\s*row/);
  assert.match(
    CSS,
    /@container \(aspect-ratio < 1\)\s*\{\s*\.artist-album\s*\{\s*flex-direction:\s*column;/,
  );
});

test("each round-two view fills its tile and sizes from it", () => {
  for (const name of [
    ".facts-panel",
    ".album-panel",
    ".song-panel",
    ".status-panel",
    ".wall-view",
    ".lyrics-over",
  ]) {
    assert.match(ruleBody(name), /min-height:\s*0/, name);
  }
  // Their text sizes from the tile (cqmin), so a small tile is not crowded.
  for (const name of [".facts-line", ".album-title", ".status-name"]) {
    assert.match(ruleBody(name), /font-size:\s*clamp\([^)]*cqmin/, name);
  }
});
