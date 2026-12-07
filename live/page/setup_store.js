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

/**
 * The storage seam: localStorage, or a stand-in in tests.
 * @typedef {Pick<Storage, "getItem" | "setItem" | "removeItem">} SetupStore
 */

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
