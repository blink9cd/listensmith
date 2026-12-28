// Song notes: the relay's `/song/<key>` answer, from linernotes' song notes
// (MusicBrainz's recording and its work for the credits, English Wikipedia
// for the summary), checked field by field, its credit lines
// formatted, and the Song view: the title, the credits, then
// the summary with its Wikipedia link, as the Album view draws its own.
import { summaryWithCredit } from "./album_view.js";
import { isRecord, textList, textOrNull } from "./checks.js";
import { element } from "./panes.js";

/**
 * A checked answer. Every field is present: a list is empty, and an
 * optional field null, when the answer holds none.
 * @typedef {object} SongInfo
 * @property {string} artist
 * @property {string} title
 * @property {string[]} writers
 * @property {string[]} producers
 * @property {string[]} featuring
 * @property {string | null} summary
 * @property {string | null} page_url  the Wikipedia page, the summary's credit
 */

/** The only `/song` answer format this page reads. */
const SONG_FORMAT = 1;

/**
 * The answer as SongInfo, or null when it is not one: another format, or no
 * artist or title. A list or field of the wrong type reads as none, and a
 * name that is not text is skipped.
 * @param {unknown} json
 * @returns {SongInfo | null}
 */
export function parseSong(json) {
  if (!isRecord(json) || json.format !== SONG_FORMAT) {
    return null;
  }
  const artist = textOrNull(json.artist);
  const title = textOrNull(json.title);
  if (artist === null || title === null) {
    return null;
  }
  return {
    artist,
    title,
    writers: textList(json.writers),
    producers: textList(json.producers),
    featuring: textList(json.featuring),
    summary: textOrNull(json.summary),
    page_url: textOrNull(json.page_url),
  };
}

/**
 * Names joined as prose: `A`, `A and B`, `A, B, and C` (the Oxford comma).
 * @param {string[]} names  at least one
 * @returns {string}
 */
export function joinNames(names) {
  if (names.length < 3) {
    return names.join(" and ");
  }
  return `${names.slice(0, -1).join(", ")}, and ${names.at(-1)}`;
}

/** Each credit line's opening words and the list it names, in order. */
const CREDITS = Object.freeze([
  ["Written by", "writers"],
  ["Produced by", "producers"],
  ["Featuring", "featuring"],
]);

/**
 * The credit lines, each only when its list has names: `Written by Ana Vale
 * and Theo Marsh`, `Produced by Jun Okafor`, `Featuring Lise Brandt`.
 * @param {SongInfo} song
 * @returns {string[]}
 */
export function songLines(song) {
  return CREDITS.flatMap(([words, field]) => {
    const names =
      song[/** @type {"writers" | "producers" | "featuring"} */ (field)];
    return names.length > 0 ? [`${words} ${joinNames(names)}`] : [];
  });
}

/**
 * The Song view: an optional heading label (such as "Episode notes" for
 * podcasts), the title and artist, the credit lines when there are any,
 * then the summary and its Read more link when held.
 * @param {Document} doc
 * @param {SongInfo} song
 * @param {string | null} [label]
 * @returns {HTMLElement}
 */
export function songPanel(doc, song, label = null) {
  const panel = element(doc, "section", "song-panel");
  if (label) {
    panel.append(element(doc, "p", "song-label", label));
  }
  panel.append(
    element(doc, "h2", "song-title", song.title),
    element(doc, "p", "song-artist", song.artist),
  );
  const lines = songLines(song);
  if (lines.length > 0) {
    const credits = element(doc, "ul", "song-credits");
    for (const line of lines) {
      credits.append(element(doc, "li", "song-credit", line));
    }
    panel.append(credits);
  }
  panel.append(...summaryWithCredit(doc, song.summary, song.page_url, "song"));
  return panel;
}
