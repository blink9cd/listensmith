// The browser's own copy of its setup: each device keeps the
// cells it shows in its own localStorage, and nothing is written to the Mac
// (P12). Item 28's swaps key is no longer read, so the page removes it once
// on start. Every storage call is caught: a browser that refuses storage
// still draws the address's setup, or the default, and keeps a change on the
// page it was made on.
import { isSetup } from "./layouts.js";

/** The storage key of the setup, a JSON list of view ids. */
export const CELLS_KEY = "listensmith.live.cells";

/** Item 28's swaps key, retired and removed on start. */
export const SWAPS_KEY = "listensmith.live.swaps";

/** The storage key of the display preferences, a JSON object of booleans. */
export const DISPLAY_KEY = "listensmith.live.display";

/**
 * The storage seam: localStorage, or a stand-in in tests.
 * @typedef {Pick<Storage, "getItem" | "setItem" | "removeItem">} SetupStore
 */

/**
 * Media filter mode for live display and recent history.
 * @typedef {"both" | "music" | "podcasts"} MediaFilter
 */

/**
 * Valid media filter values, in panel order.
 * @type {readonly MediaFilter[]}
 */
export const MEDIA_FILTERS = Object.freeze(["both", "music", "podcasts"]);

/**
 * Per-device visual display preferences.
 * @typedef {{ adaptiveColor: boolean, ambientBackdrop: boolean, vinylSleeve: boolean, karaokeFill: boolean, focusLyrics: boolean, visualStats: boolean, mediaFilter: MediaFilter }} DisplayPrefs
 */

/**
 * Default display preferences when nothing is stored or a field is invalid.
 * @type {Readonly<DisplayPrefs>}
 */
export const DEFAULT_DISPLAY_PREFS = Object.freeze({
  adaptiveColor: true,
  ambientBackdrop: true,
  vinylSleeve: false,
  karaokeFill: false,
  focusLyrics: false,
  visualStats: true,
  mediaFilter: "both",
});

/**
 * The window's localStorage, or null when the browser refuses it: reading
 * the property itself throws in some locked-down browsers.
 * @param {{localStorage: SetupStore}} win
 * @returns {SetupStore | null}
 */
export function browserStorage(win) {
  try {
    return win.localStorage;
  } catch {
    return null;
  }
}

/**
 * The stored setup, or null when none is stored, it is not a setup, or the
 * storage cannot be read.
 * @param {SetupStore | null} storage
 * @returns {string[] | null}
 */
export function readCells(storage) {
  try {
    const parsed = JSON.parse(storage?.getItem(CELLS_KEY) ?? "null");
    return isSetup(parsed) ? parsed : null;
  } catch {
    // Refused or garbled: the address's setup, or the default, stands.
    return null;
  }
}

/**
 * Store `cells` as the device's setup.
 * @param {SetupStore | null} storage
 * @param {string[]} cells
 * @returns {boolean}  whether the storage took it
 */
export function writeCells(storage, cells) {
  try {
    storage?.setItem(CELLS_KEY, JSON.stringify(cells));
    return storage !== null;
  } catch {
    return false;
  }
}

/**
 * Remove the retired swaps key, which nothing reads any more.
 * @param {SetupStore | null} storage
 */
export function forgetSwaps(storage) {
  try {
    storage?.removeItem(SWAPS_KEY);
  } catch {
    // Refused: the key stays, unread, as harmless as before.
  }
}

/**
 * Read the stored display preferences, falling back per-field to
 * `DEFAULT_DISPLAY_PREFS` when missing, malformed, or refused.
 * @param {SetupStore | null} storage
 * @returns {DisplayPrefs}
 */
export function readDisplayPrefs(storage) {
  try {
    const parsed = JSON.parse(storage?.getItem(DISPLAY_KEY) ?? "null");
    if (
      parsed === null ||
      typeof parsed !== "object" ||
      Array.isArray(parsed)
    ) {
      return { ...DEFAULT_DISPLAY_PREFS };
    }
    return {
      adaptiveColor:
        typeof parsed.adaptiveColor === "boolean"
          ? parsed.adaptiveColor
          : DEFAULT_DISPLAY_PREFS.adaptiveColor,
      ambientBackdrop:
        typeof parsed.ambientBackdrop === "boolean"
          ? parsed.ambientBackdrop
          : DEFAULT_DISPLAY_PREFS.ambientBackdrop,
      vinylSleeve:
        typeof parsed.vinylSleeve === "boolean"
          ? parsed.vinylSleeve
          : DEFAULT_DISPLAY_PREFS.vinylSleeve,
      karaokeFill:
        typeof parsed.karaokeFill === "boolean"
          ? parsed.karaokeFill
          : DEFAULT_DISPLAY_PREFS.karaokeFill,
      focusLyrics:
        typeof parsed.focusLyrics === "boolean"
          ? parsed.focusLyrics
          : DEFAULT_DISPLAY_PREFS.focusLyrics,
      visualStats:
        typeof parsed.visualStats === "boolean"
          ? parsed.visualStats
          : DEFAULT_DISPLAY_PREFS.visualStats,
      mediaFilter:
        parsed.mediaFilter === "both" ||
        parsed.mediaFilter === "music" ||
        parsed.mediaFilter === "podcasts"
          ? parsed.mediaFilter
          : DEFAULT_DISPLAY_PREFS.mediaFilter,
    };
  } catch {
    // Refused or garbled: the defaults stand.
    return { ...DEFAULT_DISPLAY_PREFS };
  }
}

/**
 * Store `prefs` as the device's display preferences.
 * @param {SetupStore | null} storage
 * @param {DisplayPrefs} prefs
 * @returns {boolean}  whether the storage took it
 */
export function writeDisplayPrefs(storage, prefs) {
  try {
    storage?.setItem(
      DISPLAY_KEY,
      JSON.stringify({
        adaptiveColor: prefs.adaptiveColor,
        ambientBackdrop: prefs.ambientBackdrop,
        vinylSleeve: prefs.vinylSleeve,
        karaokeFill: prefs.karaokeFill,
        focusLyrics: prefs.focusLyrics,
        visualStats: prefs.visualStats,
        mediaFilter: prefs.mediaFilter,
      }),
    );
    return storage !== null;
  } catch {
    return false;
  }
}
