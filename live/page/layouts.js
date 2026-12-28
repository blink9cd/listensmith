// Setups: the views a device's page shows, one per cell, in cell
// order. A setup's length names its layout (One to Four); the address
// carries it as `?cells=cover,lyrics`, and the browser keeps it
// (setup_store.js). This chooses the setup the page starts on, rewrites the
// address to carry it, changes its layout, and says which cells have nothing
// to show, each of which draws its note rather than another view,
// and which wait, empty, for a record still on its way. Pure: the
// caller passes `location.search` and the stored setup.

/**
 * @typedef {"lyrics" | "cover" | "artist" | "facts" | "album" | "artist-album"
 *   | "lyrics-over" | "wall" | "status" | "song" | "history"} ViewName
 */
/** @typedef {"one" | "two" | "three" | "four"} Shape */

/**
 * What a track has to show: its lyrics, and the artist, album, and song
 * records held; `facts` is whether a track key is shown. A missing flag (a
 * round-one caller) reads as false.
 * @typedef {object} Available
 * @property {boolean} lyrics
 * @property {boolean} artist
 * @property {boolean} [album]
 * @property {boolean} [facts]
 * @property {boolean} [song]
 */

/**
 * A setup's cells for a track: its shape, every cell's view in order, and
 * those of them with nothing to show, which draw their note, and those
 * lacking only a record still on its way, which draw nothing yet.
 * @typedef {object} Resolved
 * @property {Shape} shape
 * @property {string[]} tiles
 * @property {string[]} blank
 * @property {string[]} waiting
 */

/**
 * The records the frame flags and no fetch has yet settled (steps.js
 * `recordStates`); a missing one reads as false.
 * @typedef {{lyrics?: boolean, artist?: boolean, album?: boolean, song?: boolean}} Loading
 */

/** The layouts, each at its cell count less one. */
export const SHAPES = /** @type {readonly Shape[]} */ (
  Object.freeze(["one", "two", "three", "four"])
);

/** The views a cell can show, in the order the picker lists them. */
export const VIEWS = Object.freeze([
  "lyrics",
  "cover",
  "artist",
  "facts",
  "album",
  "artist-album",
  "lyrics-over",
  "wall",
  "status",
  "song",
  "history",
]);

/** The setup of a device with none kept: Two, today's page. */
export const DEFAULT_CELLS = Object.freeze(["cover", "lyrics"]);

/** The address's key for the setup, and the retired layout key. */
const CELLS_PARAM = "cells";
const RETIRED_PARAM = "layout";

/**
 * What a view needs to have something to show; a view not listed (Cover,
 * Lyrics over cover, Recent wall, Status, History) always has. Lyrics over
 * cover with no lyrics draws its cover alone.
 * @type {Readonly<Record<string, (available: Available) => boolean>>}
 */
const NEEDS = Object.freeze({
  lyrics: (a) => a.lyrics,
  artist: (a) => a.artist,
  facts: (a) => !!a.facts,
  album: (a) => !!a.album,
  song: (a) => !!a.song,
  "artist-album": (a) => a.artist || !!a.album,
});

/**
 * The note a cell draws when its view has nothing to show,
 * one for each view NEEDS lists.
 * @type {Readonly<Record<string, string>>}
 */
export const CELL_NOTES = Object.freeze({
  lyrics: "No lyrics for this track",
  artist: "No notes on this artist yet",
  album: "No notes on this album yet",
  "artist-album": "No notes on this artist or album yet",
  song: "No notes on this song yet",
  facts: "No play counts for this track",
});

/**
 * Empty-state overrides when the playing track is a podcast episode.
 * @type {Readonly<Record<string, string>>}
 */
export const PODCAST_CELL_NOTES = Object.freeze({
  lyrics: "No transcript for this episode",
  artist: "No show notes",
  song: "No episode notes",
});

/**
 * The note a blank cell draws for `view`, honoring podcast wording when
 * `mediaType === "podcast"`.
 * @param {string} view
 * @param {string} [mediaType]
 * @returns {string}
 */
export function cellNote(view, mediaType) {
  if (mediaType === "podcast" && Object.hasOwn(PODCAST_CELL_NOTES, view)) {
    return PODCAST_CELL_NOTES[view];
  }
  return CELL_NOTES[view];
}

/**
 * Whether `value` is a setup: one to four known views, none twice.
 * @param {unknown} value
 * @returns {value is string[]}
 */
export function isSetup(value) {
  return (
    Array.isArray(value) &&
    value.length >= 1 &&
    value.length <= SHAPES.length &&
    value.every((view) => VIEWS.includes(view)) &&
    new Set(value).size === value.length
  );
}

/**
 * The layout a setup draws, named by its count.
 * @param {string[]} cells  a setup
 * @returns {Shape}
 */
export function shapeOf(cells) {
  return SHAPES[cells.length - 1];
}

/**
 * The setup `?cells=` names, or null when it is absent or invalid (ignored
 * as a whole).
 * @param {string} search  `location.search`
 * @returns {string[] | null}
 */
export function cellsInSearch(search) {
  const value = new URLSearchParams(search).get(CELLS_PARAM);
  const cells = value === null ? null : value.split(",");
  return isSetup(cells) ? cells : null;
}

/**
 * The setup the page starts on: the address's, which the caller then
 * stores; else the stored one; else the default. Always a fresh list.
 * @param {string} search  `location.search`
 * @param {string[] | null} stored  as setup_store.js read it, checked
 * @returns {{cells: string[], fromAddress: boolean}}
 */
export function chooseCells(search, stored) {
  const named = cellsInSearch(search);
  if (named) {
    return { cells: named, fromAddress: true };
  }
  return { cells: [...(stored ?? DEFAULT_CELLS)], fromAddress: false };
}

/**
 * A query segment's key, decoded; a malformed one is its raw text.
 * @param {string} segment  such as `cells=cover,lyrics`
 * @returns {string}
 */
function keyOf(segment) {
  const raw = segment.split("=", 1)[0].replaceAll("+", " ");
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

/**
 * The address's query carrying `cells`, with plain commas, in the first
 * `cells` key's place (else last); `?layout=` and any repeated `cells` key
 * go, and every other segment is kept exactly as written.
 * @param {string} search  `location.search`
 * @param {string[]} cells
 * @returns {string}
 */
export function searchWithCells(search, cells) {
  const value = `${CELLS_PARAM}=${cells.join(",")}`;
  /** @type {string[]} */
  const parts = [];
  for (const segment of search.replace(/^\?/, "").split("&")) {
    const key = keyOf(segment);
    if (!segment || key === RETIRED_PARAM) {
      continue;
    }
    if (key !== CELLS_PARAM) {
      parts.push(segment);
    } else if (!parts.includes(value)) {
      parts.push(value);
    }
  }
  if (!parts.includes(value)) {
    parts.push(value);
  }
  return `?${parts.join("&")}`;
}

/**
 * `cells` changed to `count` cells: the first kept in order, any removed
 * dropped from the end, and each added the first view in VIEWS not shown.
 * @param {string[]} cells
 * @param {number} count  1 to 4
 * @returns {string[]}
 */
export function withCount(cells, count) {
  const next = cells.slice(0, count);
  const unshown = VIEWS.filter((view) => !next.includes(view));
  return [...next, ...unshown.slice(0, count - next.length)];
}

/**
 * The cells `cells` draws for a track: every one, in order, never dropped or
 * replaced. Those whose view has nothing to show are listed as blank, except
 * one that would have something once a loading record lands, which waits:
 * Artist and album waits while neither half is held and either is loading.
 * @param {string[]} cells  a setup
 * @param {Available} available
 * @param {Loading} [loading]
 * @returns {Resolved}
 */
export function resolveTiles(cells, available, loading = {}) {
  const landed = {
    ...available,
    lyrics: available.lyrics || !!loading.lyrics,
    artist: available.artist || !!loading.artist,
    album: !!available.album || !!loading.album,
    song: !!available.song || !!loading.song,
  };
  /** @type {string[]} */
  const blank = [];
  /** @type {string[]} */
  const waiting = [];
  for (const view of cells) {
    const needs = NEEDS[view];
    if (needs === undefined || needs(available)) {
      continue;
    }
    (needs(landed) ? waiting : blank).push(view);
  }
  return { shape: shapeOf(cells), tiles: [...cells], blank, waiting };
}
