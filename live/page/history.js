// History session timeline tile: shows an optional highlighted "Now playing"
// row at the top followed by chronological recent listens from `/recent`, or a
// quiet empty message when neither has entries. Pure DOM builder: no fetches,
// timers, or inline styles.
import { element } from "./panes.js";

/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./wall.js").RecentTrackEntry} RecentTrackEntry */

const SECONDS_PER_MINUTE = 60;
const SECONDS_PER_HOUR = 3600;
const SECONDS_PER_DAY = 86400;

/**
 * Compact relative age label for a history row: "Just now", "<m>m ago",
 * "<h>h ago", or "<d>d ago", clamping negative or non-finite values to
 * "Just now".
 * @param {number} seconds
 * @returns {string}
 */
export function formatAgo(seconds) {
  if (!Number.isFinite(seconds) || seconds < SECONDS_PER_MINUTE) {
    return "Just now";
  }
  if (seconds < SECONDS_PER_HOUR) {
    return `${Math.floor(seconds / SECONDS_PER_MINUTE)}m ago`;
  }
  if (seconds < SECONDS_PER_DAY) {
    return `${Math.floor(seconds / SECONDS_PER_HOUR)}h ago`;
  }
  return `${Math.floor(seconds / SECONDS_PER_DAY)}d ago`;
}

/**
 * Placeholder square for a history row whose artwork is absent or failed.
 * @param {Document} doc
 * @returns {HTMLElement}
 */
function thumbPlaceholder(doc) {
  const box = element(doc, "span", "history-thumb-placeholder");
  box.setAttribute("aria-hidden", "true");
  return box;
}

/**
 * Thumbnail image for a history row, swapping to a placeholder on error, or
 * the placeholder directly when no URL is available.
 * @param {Document} doc
 * @param {string | null} src
 * @returns {HTMLElement}
 */
function historyThumb(doc, src) {
  if (!src) {
    return thumbPlaceholder(doc);
  }
  const img = /** @type {HTMLImageElement} */ (
    element(doc, "img", "history-thumb")
  );
  img.alt = "";
  img.src = src;
  img.addEventListener("error", () => {
    img.replaceWith(thumbPlaceholder(doc));
  });
  return img;
}

/**
 * One row of the session history timeline.
 * @param {Document} doc
 * @param {{
 *   src: string | null,
 *   title: string,
 *   artist: string,
 *   age: string,
 *   isNow: boolean,
 * }} item
 * @returns {HTMLElement}
 */
function historyRow(doc, item) {
  const row = element(
    doc,
    "li",
    item.isNow ? "history-row is-now" : "history-row",
  );
  const meta = element(doc, "div", "history-meta");
  meta.append(
    element(doc, "p", "history-title", item.title),
    element(doc, "p", "history-artist", item.artist),
  );
  row.append(
    historyThumb(doc, item.src),
    meta,
    element(doc, "span", "history-age", item.age),
  );
  return row;
}

/**
 * The History session timeline view: an optional highlighted "Now playing" row
 * at the top followed by chronological recent tracks, or "No recent listens
 * yet" when neither has entries.
 * @param {Document} doc
 * @param {View | null} view
 * @param {readonly RecentTrackEntry[]} tracks
 * @returns {HTMLElement}
 */
export function historyPanel(doc, view, tracks) {
  const panel = element(doc, "section", "history-panel");
  panel.setAttribute("aria-label", "History");
  panel.append(element(doc, "h2", "history-heading", "History"));

  const active = view && view.track && view.state !== "idle" ? view : null;
  if (!active && tracks.length === 0) {
    panel.append(element(doc, "p", "history-empty", "No recent listens yet"));
    return panel;
  }

  const list = element(doc, "ol", "history-list");
  if (active) {
    const track = /** @type {Track} */ (active.track);
    const src = active.art
      ? `/art/${encodeURIComponent(/** @type {string} */ (active.key))}`
      : null;
    list.append(
      historyRow(doc, {
        src,
        title: track.title,
        artist: track.artist,
        age: "Now playing",
        isNow: true,
      }),
    );
  }
  for (const entry of tracks) {
    const src = entry.coverKey
      ? `/cover/${encodeURIComponent(entry.coverKey)}`
      : null;
    list.append(
      historyRow(doc, {
        src,
        title: entry.title,
        artist: entry.artist,
        age: formatAgo(entry.agoSeconds),
        isNow: false,
      }),
    );
  }
  panel.append(list);
  return panel;
}
