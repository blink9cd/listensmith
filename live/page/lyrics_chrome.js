// What the lyrics pane draws around its moving body: the header line above
// it (lyrics_header.js gives its text), and, when the setup holds no
// Cover tile, a footer with the title and the timer (the plan's E1). The
// header follows the song, never a hand scroll: its text is worked out again
// only when the marked line, the whole second, or the end changes, and
// written only when it differs, so it moves once per line, or once a second
// in a countdown.
import { lyricsHeader } from "./lyrics_header.js";
import { element } from "./panes.js";
import { createTimer, updateTimer } from "./timer.js";

/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./timer.js").Timer} Timer */

const MS_PER_SECOND = 1000;

/**
 * The footer a Lyrics tile draws when no Cover tile shows the track: its
 * title, and whether the timer has a duration for its bar.
 * @typedef {object} FooterSpec
 * @property {string} title
 * @property {boolean} durationKnown
 */

/**
 * The header and footer of one pane, and what the header last showed.
 * @typedef {object} Chrome
 * @property {HTMLElement} header
 * @property {HTMLElement | null} footer
 * @property {Timer | null} timer  the footer's timer
 * @property {string} text  the header's text as written
 * @property {number} line  the marked item the text was worked out for
 * @property {number} second  the whole second it was worked out for
 * @property {boolean} ended  whether it was worked out for the end
 */

/**
 * The pane's header line, and its footer when `footer` is given.
 * @param {Document} doc
 * @param {FooterSpec | null} footer
 * @returns {Chrome}
 */
export function lyricsChrome(doc, footer) {
  const header = element(doc, "p", "lyrics-header");
  const chrome = {
    header,
    footer: null,
    timer: null,
    text: "",
    line: Number.NaN,
    second: Number.NaN,
    ended: false,
  };
  if (!footer) {
    return chrome;
  }
  const block = element(doc, "div", "lyrics-footer");
  const timer = createTimer(doc, footer.durationKnown);
  block.append(element(doc, "p", "footer-title", footer.title), timer.block);
  return { ...chrome, footer: block, timer };
}

/**
 * Where the song is, as the pane last marked it.
 * @typedef {object} SongAt
 * @property {number} seconds
 * @property {number | undefined} duration
 * @property {number} line  the marked item, -1 for none
 * @property {boolean} ended
 */

/**
 * Bring the header and the footer's timer up to `at`. `lyrics` is the
 * pane's drawn lyrics, none until they are fetched (the header stays empty).
 * Once ended the header gives the count, as after the last line.
 * @param {Chrome} chrome
 * @param {LyricsDoc | undefined} lyrics
 * @param {SongAt} at
 */
export function updateChrome(chrome, lyrics, at) {
  if (chrome.timer) {
    updateTimer(chrome.timer, at.seconds, at.duration);
  }
  const second = Math.floor(at.seconds);
  const same =
    at.line === chrome.line &&
    second === chrome.second &&
    at.ended === chrome.ended;
  if (!lyrics || same) {
    return;
  }
  Object.assign(chrome, { line: at.line, second, ended: at.ended });
  const ms = at.ended ? Infinity : at.seconds * MS_PER_SECOND;
  const text = lyricsHeader(lyrics, ms);
  if (text !== chrome.text) {
    chrome.header.textContent = text;
    chrome.text = text;
  }
}
