// When the page wants the screen Wake Lock. By default only while a track is
// shown playing or paused, so an idle or stale page lets the screen sleep;
// `?awake=always` in the page's URL holds it always, for a dedicated display.
// Pure: stream.js makes the browser calls.

/** @typedef {"always" | "shown"} WakeMode */

/**
 * The mode the page's query string asks for.
 * @param {string} search  `location.search`, with or without its "?"
 * @returns {WakeMode}
 */
export function wakeMode(search) {
  const asked = new URLSearchParams(search).get("awake");
  return asked === "always" ? "always" : "shown";
}

/**
 * Whether the page wants the lock while it shows `state`.
 * @param {WakeMode} mode
 * @param {string} state  the shown view's state
 * @returns {boolean}
 */
export function wantsWakeLock(mode, state) {
  return mode === "always" || state === "playing" || state === "paused";
}
