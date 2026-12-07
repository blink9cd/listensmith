// Album notes: the relay's `/album/<key>` answer, from linernotes' album
// notes (MusicBrainz's release group for the year and track list, English
// Wikipedia for the summary), checked field by field, and
// the playing track found in its list by title. Pure; album_view.js draws.
import { isCount, isRecord, textList, textOrNull } from "./checks.js";

/**
 * A checked answer. Every field is present; the optional ones are null when
 * the answer holds none.
 * @typedef {object} AlbumInfo
 * @property {string} artist
 * @property {string} album
 * @property {number | null} year
 * @property {string | null} summary
 * @property {string | null} page_url  the Wikipedia page, the summary's credit
 * @property {string[]} tracks  the release's track titles, in order
 */

/** The only `/album` answer format this page reads. */
const ALBUM_FORMAT = 1;

/**
 * The answer as AlbumInfo, or null when it is not one: another format, or
 * no artist or album name. An optional field of the wrong type reads as
 * none, and a track that is not a title is skipped.
 * @param {unknown} json
 * @returns {AlbumInfo | null}
 */
export function parseAlbum(json) {
  if (!isRecord(json) || json.format !== ALBUM_FORMAT) {
    return null;
  }
  const artist = textOrNull(json.artist);
  const album = textOrNull(json.album);
  if (artist === null || album === null) {
    return null;
  }
  return {
    artist,
    album,
    year: isCount(json.year) ? json.year : null,
    summary: textOrNull(json.summary),
    page_url: textOrNull(json.page_url),
    tracks: textList(json.tracks),
  };
}

/**
 * A title as compared: trimmed and in lower case, since the player's tags
 * and MusicBrainz's list may differ in either.
 * @param {string} title
 * @returns {string}
 */
function comparable(title) {
  return title.trim().toLowerCase();
}

/**
 * The index of the playing track in `tracks`, found by its title (the
 * plan's approved default); its first listing when listed twice, -1 when
 * not listed.
 * @param {string[]} tracks
 * @param {string} title
 * @returns {number}
 */
export function playingIndex(tracks, title) {
  const wanted = comparable(title);
  return tracks.findIndex((track) => comparable(track) === wanted);
}
