// Pure media-type filtering for Listensmith Live: lets each device show both
// music and podcasts, music only, or podcasts only across the live now-playing
// view and `/recent` data (cover wall, caption, and History timeline).
import { isRecord } from "./checks.js";

/** @typedef {import("./setup_store.js").MediaFilter} MediaFilter */
/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./wall.js").RecentAnswer} RecentAnswer */

const IDLE_VIEW = Object.freeze({ state: "idle" });

/**
 * Whether an item's `media_type` passes `filter`. Missing or non-podcast media
 * types count as music so legacy/music-only payloads work seamlessly.
 * @param {unknown} mediaType
 * @param {MediaFilter} filter
 * @returns {boolean}
 */
export function matchesMediaFilter(mediaType, filter) {
  if (filter === "both") {
    return true;
  }
  if (filter === "podcasts") {
    return mediaType === "podcast";
  }
  return mediaType !== "podcast";
}

/**
 * Filter a live `now` view by `filter`: when the active track is excluded by
 * `filter`, return an idle view so Live falls back to the idle wall.
 * @param {View} view
 * @param {MediaFilter} filter
 * @returns {View}
 */
export function filterNowView(view, filter) {
  if (filter === "both" || !view.track) {
    return view;
  }
  return matchesMediaFilter(view.track.media_type, filter) ? view : IDLE_VIEW;
}

/**
 * Filter one `/recent` JSON answer's `albums`, `last`, and `tracks` sections
 * by `filter`. Items without `media_type` count as music.
 * @param {RecentAnswer | undefined} recent
 * @param {MediaFilter} filter
 * @returns {RecentAnswer | undefined}
 */
export function filterRecent(recent, filter) {
  if (!recent || filter === "both") {
    return recent;
  }
  /** @type {RecentAnswer} */
  const out = {};
  if (Array.isArray(recent.albums)) {
    out.albums = recent.albums.filter(
      (entry) =>
        isRecord(entry) && matchesMediaFilter(entry.media_type, filter),
    );
  }
  if (
    isRecord(recent.last) &&
    matchesMediaFilter(recent.last.media_type, filter)
  ) {
    out.last = recent.last;
  }
  if (Array.isArray(recent.tracks)) {
    out.tracks = recent.tracks.filter(
      (entry) =>
        isRecord(entry) && matchesMediaFilter(entry.media_type, filter),
    );
  }
  return out;
}
