// Pure builders that turn engine OpenPlay and PlayingNowAction values into
// ListenSmith contract-compliant `single` and `playing_now` JSON records.

import { isValidDevice, isValidDeviceType } from "./config.js";

/**
 * @typedef {import("./engine.js").OpenPlay} OpenPlay
 * @typedef {import("./engine.js").PlayingNowAction} PlayingNowAction
 *
 * @typedef {object} ClientMeta
 * @property {string} version  extension manifest.version
 * @property {string} mediaPlayer  browser name such as "Chrome" or "Chromium"
 * @property {string} [device]  optional human-readable device label
 * @property {string} [deviceType]  optional controlled device form factor
 *
 * @typedef {object} TrackMetadata
 * @property {string} artist_name
 * @property {string} track_name
 * @property {string} [release_name]
 * @property {Record<string, unknown>} additional_info
 *
 * @typedef {object} SingleRecord
 * @property {"single"} listen_type
 * @property {Array<{ listened_at: number, track_metadata: TrackMetadata }>} payload
 *
 * @typedef {object} PlayingNowRecord
 * @property {"playing_now"} listen_type
 * @property {Array<{ track_metadata: TrackMetadata }>} payload
 */

export const SUBMISSION_CLIENT = "listensmith-ytm-chrome";
export const MUSIC_SERVICE = "music.youtube.com";
export const MUSIC_SERVICE_NAME = "YouTube Music";

/** Maximum duration, duration_played, and position in seconds (24 days, per contract). */
export const MAX_DURATION_SECONDS = 2073600;

/** Maximum UTF-8 byte length of a single serialized listen entry (per contract defaults.json). */
export const MAX_LISTEN_BYTES = 10240;

const MAX_PLAYBACK_RATE = 16;
const UTF8_ENCODER = new TextEncoder();

const CATALOG_SOURCE = "catalog";
const CATALOG_PROVIDER = "youtube_music";
const MEDIA_TYPE = "music";
const WATCH_URL_PREFIX = "https://music.youtube.com/watch?v=";
const MIN_ARTWORK_URL_LENGTH = 10;
const MAX_ARTWORK_URL_LENGTH = 2048;
const ARTWORK_URL_PATTERN = /^https:\/\/\S+$/;

/**
 * Build the shared `additional_info` fields common to `single` and `playing_now`.
 * Omits catalog and origin fields when `videoId` is absent so the record stays
 * schema-valid.
 * @param {OpenPlay} play
 * @param {ClientMeta} meta
 * @returns {Record<string, unknown>}
 */
function buildBaseAdditionalInfo(play, meta) {
  /** @type {Record<string, unknown>} */
  const info = {
    submission_client: SUBMISSION_CLIENT,
    submission_client_version: meta.version,
    media_player: meta.mediaPlayer,
    music_service: MUSIC_SERVICE,
    music_service_name: MUSIC_SERVICE_NAME,
    ls_media_type: MEDIA_TYPE,
    ls_play_id: play.ls_play_id.toLowerCase(),
  };

  if (play.duration !== null) {
    info.duration = Math.min(
      MAX_DURATION_SECONDS,
      Math.max(0, Math.floor(play.duration)),
    );
  }
  if (play.videoId) {
    info.origin_url = `${WATCH_URL_PREFIX}${play.videoId}`;
    info.ls_source = CATALOG_SOURCE;
    info.ls_catalog_provider = CATALOG_PROVIDER;
    info.ls_catalog_id = play.videoId;
  }
  if (
    play.artworkUrl &&
    play.artworkUrl.length >= MIN_ARTWORK_URL_LENGTH &&
    play.artworkUrl.length <= MAX_ARTWORK_URL_LENGTH &&
    ARTWORK_URL_PATTERN.test(play.artworkUrl)
  ) {
    info.ls_artwork_url = play.artworkUrl;
  }
  const trimmedDevice =
    typeof meta.device === "string" ? meta.device.trim() : "";
  if (isValidDevice(trimmedDevice)) {
    info.ls_device = trimmedDevice;
  }
  const trimmedDeviceType =
    typeof meta.deviceType === "string" ? meta.deviceType.trim() : "";
  if (isValidDeviceType(trimmedDeviceType)) {
    info.ls_device_type = trimmedDeviceType;
  }
  return info;
}

/**
 * Build a contract `track_metadata` object, omitting `release_name` when album
 * is null or empty.
 * @param {OpenPlay} play
 * @param {Record<string, unknown>} additionalInfo
 * @returns {TrackMetadata}
 */
function buildTrackMetadata(play, additionalInfo) {
  /** @type {TrackMetadata} */
  const metadata = {
    artist_name: play.artist,
    track_name: play.title,
    additional_info: additionalInfo,
  };
  if (play.album) {
    metadata.release_name = play.album;
  }
  return metadata;
}

/**
 * Return the UTF-8 byte length of a JSON-serialized listen item.
 * @param {object} listen
 * @returns {number}
 */
function listenByteLength(listen) {
  return UTF8_ENCODER.encode(JSON.stringify(listen)).byteLength;
}

/**
 * Truncate a string so its JSON-encoded representation (excluding quotes) fits
 * within `maxBytes` UTF-8 bytes without splitting Unicode surrogate pairs.
 * @param {string} text
 * @param {number} maxBytes
 * @returns {string}
 */
function truncateJsonUtf8(text, maxBytes) {
  let out = "";
  let bytes = 0;
  for (const ch of text) {
    const chBytes = UTF8_ENCODER.encode(JSON.stringify(ch)).byteLength - 2;
    if (bytes + chBytes > maxBytes) {
      break;
    }
    out += ch;
    bytes += chBytes;
  }
  return out;
}

/**
 * Enforce the contract's MAX_LISTEN_BYTES cap on a payload listen entry by
 * dropping optional artwork/release_name first and then trimming artist/track
 * names on Unicode code point boundaries.
 * @template {{ track_metadata: TrackMetadata }} T
 * @param {T} listen
 * @returns {T}
 */
function fitListenToByteCap(listen) {
  if (listenByteLength(listen) <= MAX_LISTEN_BYTES) {
    return listen;
  }
  const meta = listen.track_metadata;
  const info = meta.additional_info;
  if ("ls_artwork_url" in info) {
    delete info.ls_artwork_url;
    if (listenByteLength(listen) <= MAX_LISTEN_BYTES) {
      return listen;
    }
  }
  if ("release_name" in meta) {
    delete meta.release_name;
    if (listenByteLength(listen) <= MAX_LISTEN_BYTES) {
      return listen;
    }
  }
  const baseBytes = listenByteLength({
    ...listen,
    track_metadata: { ...meta, artist_name: "", track_name: "" },
  });
  const half = Math.floor((MAX_LISTEN_BYTES - baseBytes) / 2);
  meta.artist_name = truncateJsonUtf8(meta.artist_name, half);
  const remaining =
    MAX_LISTEN_BYTES -
    listenByteLength({
      ...listen,
      track_metadata: { ...meta, track_name: "" },
    });
  meta.track_name = truncateJsonUtf8(meta.track_name, remaining);
  return listen;
}

/**
 * Build a ListenSmith `single` submission record from a closed OpenPlay.
 * @param {OpenPlay} play
 * @param {ClientMeta} meta
 * @returns {SingleRecord}
 */
export function buildSingle(play, meta) {
  const additionalInfo = {
    ...buildBaseAdditionalInfo(play, meta),
    ls_piece: play.ls_piece,
    duration_played: Math.min(
      MAX_DURATION_SECONDS,
      Math.max(0, Math.floor(play.heardSeconds)),
    ),
  };
  const listen = fitListenToByteCap({
    listened_at: Math.floor(play.startedAt),
    track_metadata: buildTrackMetadata(play, additionalInfo),
  });
  return {
    listen_type: "single",
    payload: [listen],
  };
}

/**
 * Build a ListenSmith `playing_now` submission record from a PlayingNowAction.
 * @param {PlayingNowAction} action
 * @param {ClientMeta} meta
 * @returns {PlayingNowRecord}
 */
export function buildPlayingNow(action, meta) {
  /** @type {Record<string, unknown>} */
  const additionalInfo = {
    ...buildBaseAdditionalInfo(action.play, meta),
    ls_state: action.state,
    ls_position_seconds: Math.min(
      MAX_DURATION_SECONDS,
      Math.max(0, action.position),
    ),
    ls_measured_at: action.measuredAt,
  };
  const rate = action.play.playbackRate;
  if (
    typeof rate === "number" &&
    Number.isFinite(rate) &&
    rate > 0 &&
    rate !== 1
  ) {
    additionalInfo.ls_rate = Math.min(rate, MAX_PLAYBACK_RATE);
  }
  const listen = fitListenToByteCap({
    track_metadata: buildTrackMetadata(action.play, additionalInfo),
  });
  return {
    listen_type: "playing_now",
    payload: [listen],
  };
}
