// Track facts: the relay's `/track-facts/<key>` answer, counted plays of
// this track, its album, and its artist since the store began, and this
// track's first play), checked, formatted into lines,
// words, and drawn beside the cover. The relay reads the store; the page
// never does (P6).
import { isCount, isRecord } from "./checks.js";
import { CELL_NOTES } from "./layouts.js";
import { element } from "./panes.js";
import { createSparkline } from "./sparkline.js";
import { MONTHS, MS_PER_SECOND, sameDay } from "./when.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */

/**
 * A checked answer: the counts, the first play in epoch seconds, the
 * 12-month play counts, and per-track play counts for the album.
 * @typedef {object} Facts
 * @property {number} track
 * @property {number | null} album  null for a track with no album
 * @property {number} artist
 * @property {number | null} firstPlayed  null before any counted play
 * @property {number[]} monthly  non-negative monthly play counts
 * @property {Record<string, number>} albumTracks  normalized title to plays
 */

/** The only `/track-facts` answer format this page reads. */
const FACTS_FORMAT = 1;

const SEPARATOR = " · ";
const FIRST_PLAY_TODAY = "First play today";

/**
 * How often a shown Track facts tile asks again while its answer has no
 * counted play, or no good answer has come: 30 s, as Status polls.
 */
export const FACTS_ASK_AGAIN_MS = 30000;

/**
 * `value` as a count, null when absent or null; undefined when malformed.
 * @param {unknown} value
 * @returns {number | null | undefined}
 */
function countOrNull(value) {
  if (value === null || value === undefined) {
    return null;
  }
  return isCount(value) ? value : undefined;
}

/**
 * Monthly play counts, keeping only valid non-negative integers.
 * @param {unknown} value
 * @returns {number[]}
 */
function parseMonthly(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(isCount);
}

/**
 * Per-track album play counts, ignoring empty keys or invalid counts.
 * @param {unknown} value
 * @returns {Record<string, number>}
 */
function parseAlbumTracks(value) {
  if (!isRecord(value)) {
    return {};
  }
  /** @type {Record<string, number>} */
  const tracks = {};
  for (const [title, count] of Object.entries(value)) {
    if (title !== "" && isCount(count)) {
      tracks[title] = count;
    }
  }
  return tracks;
}

/**
 * The answer as Facts, or null for any malformed one: another format, or a
 * count that is not a whole number of zero or more. An absent album or
 * first play reads as none; optional monthly and album_tracks default to
 * empty collections.
 * @param {unknown} json
 * @returns {Facts | null}
 */
export function parseFacts(json) {
  if (!isRecord(json) || json.format !== FACTS_FORMAT) {
    return null;
  }
  const album = countOrNull(json.album);
  const firstPlayed = countOrNull(json.first_played);
  const { track, artist } = json;
  if (!isCount(track) || !isCount(artist)) {
    return null;
  }
  if (album === undefined || firstPlayed === undefined) {
    return null;
  }
  return {
    track,
    album,
    artist,
    firstPlayed,
    monthly: parseMonthly(json.monthly),
    albumTracks: parseAlbumTracks(json.album_tracks),
  };
}

/**
 * `count` plays, singular for one, grouped by thousands.
 * @param {number} count
 * @returns {string}
 */
function plays(count) {
  return count === 1 ? "1 play" : `${count.toLocaleString("en-US")} plays`;
}

/**
 * The first-play line: `First play today`, else `First played Nov 14, 2026`.
 * @param {number} seconds  the first play, epoch seconds
 * @param {number} nowMs  the device's clock, epoch milliseconds
 * @returns {string}
 */
function firstPlayLine(seconds, nowMs) {
  const first = new Date(seconds * MS_PER_SECOND);
  if (sameDay(first, new Date(nowMs))) {
    return FIRST_PLAY_TODAY;
  }
  const month = MONTHS[first.getMonth()];
  return `First played ${month} ${first.getDate()}, ${first.getFullYear()}`;
}

/**
 * Whether the store has not yet counted a play of this track: the one
 * playing now is its first, still short of being counted, so the answer is
 * asked for again (answer_keepers.js `keyedKeeper`) until it is.
 * @param {Facts} facts
 * @returns {boolean}
 */
export function awaitsCountedPlay(facts) {
  return facts.track === 0;
}

/**
 * The view's lines: this track's plays, its album's (none
 * for a track with no album), its artist's, and its first play when it has
 * one. A track with no counted play reads `First play today` in place of
 * its plays, with no first-play line.
 * @param {Facts} facts
 * @param {number} nowMs  the device's clock, epoch milliseconds
 * @returns {string[]}
 */
export function factsLines(facts, nowMs) {
  const first = awaitsCountedPlay(facts);
  const lines = [
    first ? FIRST_PLAY_TODAY : `This track${SEPARATOR}${plays(facts.track)}`,
  ];
  if (facts.album !== null) {
    lines.push(`This album${SEPARATOR}${plays(facts.album)}`);
  }
  lines.push(`This artist${SEPARATOR}${plays(facts.artist)}`);
  if (!first && facts.firstPlayed !== null) {
    lines.push(firstPlayLine(facts.firstPlayed, nowMs));
  }
  return lines;
}

/**
 * The Track facts view: the cover (when the track has art), the title and
 * artist naming the track, and a line per fact. With no lines, their place
 * is empty while the answer is still being asked for, and says there are
 * no counts (in the Track facts cell note's words) once asking brought no
 * good answer: the card keeps its cover and title, so it draws no icon.
 * @param {Document} doc
 * @param {View} view  a view with a track and a key
 * @param {string[]} lines  factsLines' answer, or none yet
 * @param {boolean} [unanswered]  whether asking brought no good answer
 * @param {readonly number[]} [monthly]  monthly play counts for the sparkline
 * @returns {HTMLElement}
 */
export function factsPanel(doc, view, lines, unanswered = false, monthly = []) {
  const panel = element(doc, "section", "facts-panel");
  const track = /** @type {Track} */ (view.track);
  if (view.art) {
    const cover = /** @type {HTMLImageElement} */ (
      element(doc, "img", "facts-cover")
    );
    // Decorative: the title beside it names the track.
    cover.alt = "";
    cover.src = `/art/${encodeURIComponent(/** @type {string} */ (view.key))}`;
    cover.addEventListener("error", () => cover.remove());
    panel.append(cover);
  }
  const body = element(doc, "div", "facts-body");
  body.append(
    element(doc, "h2", "facts-title", track.title),
    element(doc, "p", "facts-artist", track.artist),
  );
  body.append(
    lines.length === 0 && unanswered
      ? element(doc, "p", "facts-none", CELL_NOTES.facts)
      : factsList(doc, lines),
  );
  const sparkline = createSparkline(doc, monthly);
  if (sparkline) {
    body.append(sparkline);
  }
  panel.append(body);
  return panel;
}

/**
 * The facts' list: an item per line.
 * @param {Document} doc
 * @param {string[]} lines
 * @returns {HTMLElement}
 */
function factsList(doc, lines) {
  const list = element(doc, "ul", "facts-lines");
  for (const line of lines) {
    list.append(element(doc, "li", "facts-line", line));
  }
  return list;
}
