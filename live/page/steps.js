// The view a `now` event carries, and which fallback step it draws.
//
// The relay sends `position_seconds` already advanced to its send time, so
// the page never compares its clock with the Mac's (position.js counts on from
// there).

/**
 * @typedef {object} Track
 * @property {string} artist
 * @property {string} title
 * @property {string} [album]
 * @property {number} [duration_seconds]
 * @property {string} [media_type]
 * @property {number} [year]  the release year; absent when unknown
 * @property {boolean} [favorited]  true draws a heart; absent when unknown
 */

/**
 * One `now` event's data. An `idle` view carries the state alone.
 * @typedef {object} View
 * @property {string} state  "playing", "paused", "stale", or "idle"
 * @property {number} [position_seconds]
 * @property {number} [rate]
 * @property {Track} [track]
 * @property {string} [key]  opaque, names the track's /lyrics, /art, and /artist routes
 * @property {"timed" | "untimed" | "none"} [lyrics]
 * @property {boolean} [art]  whether /art/<key> will answer
 * @property {boolean} [artist_panel]  whether /artist/<key> will answer
 */

/** @typedef {"timed" | "untimed" | "artist" | "art" | "idle"} Step */

/**
 * The step a view falls to: timed lyrics, else untimed lyrics, else the art
 * beside the artist panel, else large art. No track is the idle screen.
 * @param {View} view
 * @returns {Step}
 */
export function fallbackStep(view) {
  if (view.state === "idle" || !view.track) {
    return "idle";
  }
  if (view.lyrics === "timed" || view.lyrics === "untimed") {
    return view.lyrics;
  }
  return view.artist_panel ? "artist" : "art";
}
