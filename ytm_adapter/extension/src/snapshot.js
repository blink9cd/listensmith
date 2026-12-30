// Normalization of raw DOM and MediaSession snapshots emitted by content.js
// into typed AdSnapshot or TrackSnapshot values for the playback engine.

/**
 * @typedef {"playing" | "paused" | "buffering" | "stopped"} PlaybackState
 *
 * @typedef {object} AdSnapshot
 * @property {true} isAd
 * @property {number} tabId
 * @property {number} now
 *
 * @typedef {object} TrackSnapshot
 * @property {false} isAd
 * @property {number} tabId
 * @property {number} now
 * @property {PlaybackState} state
 * @property {string} title
 * @property {string} artist
 * @property {string | null} album
 * @property {string | null} videoId
 * @property {string | null} artworkUrl
 * @property {number} position
 * @property {number | null} duration
 * @property {number} playbackRate
 */

const YTM_ORIGIN = "https://music.youtube.com";
const MAX_PLAYBACK_RATE = 16;
const VIDEO_ID_PATTERN = /^[A-Za-z0-9_-]{11}$/;
const SIZE_TOKEN_PATTERN = /^(\d+)x(\d+)$/i;
const MIN_ARTWORK_URL_LENGTH = 10;
const MAX_ARTWORK_URL_LENGTH = 2048;
const ARTWORK_URL_PATTERN = /^https:\/\/\S+$/;

/** @type {ReadonlySet<string>} */
const VALID_STATES = new Set(["playing", "paused", "buffering", "stopped"]);

/**
 * Return whether a value is a non-null, non-array plain object.
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Extract a valid 11-character YouTube video ID from a single URL string.
 * @param {unknown} candidate
 * @returns {string | null}
 */
function videoIdFromUrl(candidate) {
  if (typeof candidate !== "string" || candidate.length === 0) {
    return null;
  }
  let parsed;
  try {
    parsed = new URL(candidate, YTM_ORIGIN);
  } catch {
    return null;
  }
  if (parsed.origin !== YTM_ORIGIN) {
    return null;
  }
  const value = parsed.searchParams.get("v");
  if (value !== null && VIDEO_ID_PATTERN.test(value)) {
    return value;
  }
  return null;
}

/**
 * Extract a valid 11-character YouTube video ID from pageUrl first, falling back
 * to the player-bar watch linkHref when pageUrl lacks one.
 * @param {unknown} pageUrl
 * @param {unknown} linkHref
 * @returns {string | null}
 */
export function extractVideoId(pageUrl, linkHref) {
  return videoIdFromUrl(pageUrl) ?? videoIdFromUrl(linkHref);
}

/**
 * Parse the maximum pixel area from a MediaImage `sizes` string (e.g. "544x544"
 * or "64x64 512x512"). Returns 0 when missing or unparseable.
 * @param {unknown} sizes
 * @returns {number}
 */
function parseMaxArea(sizes) {
  if (typeof sizes !== "string") {
    return 0;
  }
  let maxArea = 0;
  for (const token of sizes.trim().split(/\s+/)) {
    const match = SIZE_TOKEN_PATTERN.exec(token);
    if (match !== null) {
      const area = Number(match[1]) * Number(match[2]);
      if (area > maxArea) {
        maxArea = area;
      }
    }
  }
  return maxArea;
}

/**
 * Return whether a candidate artwork URL is a valid https:// URL within the
 * length cap.
 * @param {unknown} src
 * @returns {src is string}
 */
function isValidArtworkUrl(src) {
  if (
    typeof src !== "string" ||
    src.length < MIN_ARTWORK_URL_LENGTH ||
    src.length > MAX_ARTWORK_URL_LENGTH ||
    !ARTWORK_URL_PATTERN.test(src)
  ) {
    return false;
  }
  try {
    new URL(src);
    return true;
  } catch {
    return false;
  }
}

/**
 * Pick the highest-resolution https:// artwork URL from a MediaSession artwork
 * list, ignoring non-https URLs and URLs exceeding 2048 characters.
 * @param {unknown} artworkList
 * @returns {string | null}
 */
export function pickArtworkUrl(artworkList) {
  if (!Array.isArray(artworkList)) {
    return null;
  }
  /** @type {string | null} */
  let bestUrl = null;
  let bestArea = -1;

  for (const item of artworkList) {
    if (!isRecord(item) || !isValidArtworkUrl(item.src)) {
      continue;
    }
    const area = parseMaxArea(item.sizes);
    if (area > bestArea) {
      bestArea = area;
      bestUrl = item.src;
    }
  }
  return bestUrl;
}

/**
 * Trim a string value, returning null when it is not a string or is blank.
 * @param {unknown} value
 * @returns {string | null}
 */
function trimmedOrNull(value) {
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

/**
 * Normalize a raw snapshot from content.js into an AdSnapshot, a TrackSnapshot,
 * or null when required fields are missing or invalid.
 * @param {unknown} raw
 * @returns {AdSnapshot | TrackSnapshot | null}
 */
export function normalizeSnapshot(raw) {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    typeof raw.tabId !== "number" ||
    !Number.isFinite(raw.tabId) ||
    typeof raw.now !== "number" ||
    !Number.isFinite(raw.now)
  ) {
    return null;
  }
  if (raw.isAd === true) {
    return { isAd: true, tabId: raw.tabId, now: raw.now };
  }
  if (typeof raw.state !== "string" || !VALID_STATES.has(raw.state)) {
    return null;
  }
  const title = trimmedOrNull(raw.title);
  const artist = trimmedOrNull(raw.artist);
  if (title === null || artist === null) {
    return null;
  }
  const position =
    typeof raw.position === "number" &&
    Number.isFinite(raw.position) &&
    raw.position >= 0
      ? raw.position
      : 0;
  const duration =
    typeof raw.duration === "number" &&
    Number.isFinite(raw.duration) &&
    raw.duration > 0
      ? raw.duration
      : null;
  const playbackRate =
    typeof raw.playbackRate === "number" &&
    Number.isFinite(raw.playbackRate) &&
    raw.playbackRate > 0
      ? Math.min(raw.playbackRate, MAX_PLAYBACK_RATE)
      : 1.0;

  return {
    isAd: false,
    tabId: raw.tabId,
    now: raw.now,
    state: /** @type {PlaybackState} */ (raw.state),
    title,
    artist,
    album: trimmedOrNull(raw.album),
    videoId: extractVideoId(raw.pageUrl, raw.linkHref),
    artworkUrl: pickArtworkUrl(raw.artwork),
    position,
    duration,
    playbackRate,
  };
}
