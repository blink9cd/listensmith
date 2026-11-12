// Draws one step of the live page into its root. DOM work only: no timers, no
// fetches. main.js calls draw() on every event and, while playing, on every
// animation frame, so the page is rebuilt only when what it shows changes (a
// new key, step, or fetched record) and each later call just moves the marks.
//
// The root keeps its layout class (`layout-split`); draw() owns only the
// `step-*` and `state-*` classes beside it, so a second layout later is a
// stylesheet and a class toggle, not a rewrite.
import { currentLine } from "./lyrics.js";
import { untimedFraction } from "./scroll.js";

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */
/** @typedef {import("./steps.js").Step} Step */
/** @typedef {import("./lyrics.js").LyricsDoc} LyricsDoc */
/** @typedef {import("./lyrics.js").Line} Line */

/**
 * A photo's credit, as /artist/<key> answers it.
 * @typedef {object} ArtistCredit
 * @property {string} author
 * @property {string} license  "" when none is held
 * @property {string} source_url  the photo's description page; "" when none
 */

/**
 * The record /artist/<key> answers with (live.md documents its shape).
 * @typedef {object} ArtistInfo
 * @property {string} name
 * @property {string | null} summary
 * @property {string | null} page_url  the artist's page, linked as "Read more"
 * @property {boolean} photo  whether /artist-photo/<key> will answer
 * @property {ArtistCredit | null} credit
 */

/**
 * What one draw needs: the event's view, the live position, and the records
 * fetched for its key so far.
 * @typedef {object} DrawData
 * @property {View} view
 * @property {number} positionSeconds
 * @property {LyricsDoc} [lyrics]
 * @property {ArtistInfo} [artist]
 */

const MS_PER_SECOND = 1000;
const LINK_PROTOCOLS = new Set(["https:", "http:"]);

// The relay's key table holds this many tracks, so remembering more failed
// keys than that would only keep ones the relay has already forgotten.
const MISSING_ART_CAP = 64;

// Keys whose art failed to load, oldest first, so a rebuild for the same key
// draws the placeholder rather than asking for the missing art again.
/** @type {Set<string>} */
const missingArt = new Set();

/**
 * Remember that `key`'s art failed, dropping the oldest key past the cap.
 * @param {string} key
 */
function rememberMissingArt(key) {
  missingArt.add(key);
  if (missingArt.size > MISSING_ART_CAP) {
    missingArt.delete(/** @type {string} */ (missingArt.values().next().value));
  }
}

/**
 * Draw `step` for `state` into `root`.
 * @param {HTMLElement} root
 * @param {Step} step
 * @param {string} state
 * @param {DrawData} data
 */
export function draw(root, step, state, data) {
  // An artist step whose record has not arrived (or was refused) is large art.
  const shown = step === "artist" && !data.artist ? "art" : step;
  setModifier(root, "step-", shown);
  setModifier(root, "state-", state);
  const signature = [
    data.view.key,
    shown,
    data.lyrics?.kind,
    !!data.artist,
    !!data.view.art,
  ].join("|");
  if (root.dataset.signature !== signature) {
    root.dataset.signature = signature;
    build(root, shown, data);
  }
  if (shown === "timed") {
    markTimed(root, data.lyrics, data.positionSeconds);
  } else if (shown === "untimed") {
    scrollUntimed(root, data);
  }
}

/**
 * Replace `root`'s classes starting with `prefix` by `prefix + value`.
 * @param {HTMLElement} root
 * @param {string} prefix
 * @param {string} value
 */
function setModifier(root, prefix, value) {
  for (const name of [...root.classList]) {
    if (name.startsWith(prefix)) {
      root.classList.remove(name);
    }
  }
  root.classList.add(prefix + value);
}

/**
 * Rebuild the panes for `step`. Idle is a plain dark screen: nothing at all.
 * @param {HTMLElement} root
 * @param {Step} step
 * @param {DrawData} data
 */
function build(root, step, data) {
  const doc = root.ownerDocument;
  root.replaceChildren();
  if (step === "idle") {
    return;
  }
  // A view with a track always carries its key (steps.js makes no-track idle).
  const key = /** @type {string} */ (data.view.key);
  root.append(artPane(doc, data.view, key));
  if (step === "timed" || step === "untimed") {
    root.append(lyricsPane(doc, step, data.lyrics));
  } else if (step === "artist") {
    root.append(artistPanel(doc, key, /** @type {ArtistInfo} */ (data.artist)));
  }
}

/**
 * An element of `tag` with `className` and, when given, its text.
 * @param {Document} doc
 * @param {string} tag
 * @param {string} className
 * @param {string} [text]
 * @returns {HTMLElement}
 */
function element(doc, tag, className, text) {
  const node = doc.createElement(tag);
  node.className = className;
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

/**
 * The plain dark tile drawn where art is missing: no text and no glyph.
 * @param {Document} doc
 */
function placeholder(doc) {
  const tile = element(doc, "div", "art-placeholder");
  tile.setAttribute("aria-hidden", "true");
  return tile;
}

/**
 * The left pane: the art at full height, or its placeholder.
 * @param {Document} doc
 * @param {View} view
 * @param {string} key
 */
function artPane(doc, view, key) {
  const pane = element(doc, "section", "art-pane");
  if (view.art && !missingArt.has(key)) {
    const img = /** @type {HTMLImageElement} */ (element(doc, "img", "art"));
    // The alt text is the record's own words: the album, else the title.
    const track = /** @type {Track} */ (view.track);
    img.alt = track.album || track.title;
    img.src = `/art/${encodeURIComponent(key)}`;
    img.addEventListener("error", () => {
      rememberMissingArt(key);
      img.replaceWith(placeholder(doc));
    });
    pane.append(img);
  } else {
    pane.append(placeholder(doc));
  }
  return pane;
}

/**
 * The right pane for lyrics, filled when the fetched kind matches the step.
 * @param {Document} doc
 * @param {"timed" | "untimed"} step
 * @param {LyricsDoc | undefined} lyrics
 */
function lyricsPane(doc, step, lyrics) {
  const pane = element(doc, "section", "lyrics-pane");
  if (step === "timed" && lyrics?.kind === "timed") {
    const list = element(doc, "ol", "lyrics-timed");
    for (const line of lyrics.lines) {
      list.append(lineItem(doc, line));
    }
    pane.append(list);
  } else if (step === "untimed" && lyrics?.kind === "untimed") {
    pane.append(element(doc, "div", "lyrics-untimed", lyrics.text));
  }
  return pane;
}

/**
 * One timed line, its words in their own spans when stamped.
 * @param {Document} doc
 * @param {Line} line
 */
function lineItem(doc, line) {
  const words = line.words ?? [];
  if (words.length === 0) {
    return element(doc, "li", "line", line.text);
  }
  const item = element(doc, "li", "line");
  words.forEach((word, index) => {
    if (index > 0) {
      item.append(" ");
    }
    item.append(element(doc, "span", "word", word.text));
  });
  return item;
}

/**
 * Mark the current line and word, and center the line in its pane.
 * @param {HTMLElement} root
 * @param {LyricsDoc | undefined} lyrics
 * @param {number} seconds
 */
function markTimed(root, lyrics, seconds) {
  if (lyrics?.kind !== "timed") {
    return; // not fetched yet: an empty pane, nothing to mark
  }
  const list = /** @type {HTMLElement} */ (root.querySelector(".lyrics-timed"));
  for (const old of list.querySelectorAll(".is-current, .is-current-word")) {
    old.classList.remove("is-current", "is-current-word");
  }
  const at = currentLine(lyrics.lines, seconds * MS_PER_SECOND);
  let shift = 0;
  if (at.line >= 0) {
    const item = /** @type {HTMLElement} */ (list.children[at.line]);
    item.classList.add("is-current");
    if (at.word >= 0) {
      item.querySelectorAll(".word")[at.word].classList.add("is-current-word");
    }
    // offsetTop ignores the list's own transform, so the shift is absolute.
    const pane = /** @type {HTMLElement} */ (list.parentElement);
    shift = pane.clientHeight / 2 - (item.offsetTop + item.offsetHeight / 2);
  }
  list.style.setProperty("--lyrics-shift", `${shift}px`);
}

/**
 * Scroll untimed lyrics by the song's share played; the stylesheet turns the
 * fraction into a share of the text's height.
 * @param {HTMLElement} root
 * @param {DrawData} data
 */
function scrollUntimed(root, data) {
  const block = /** @type {HTMLElement | null} */ (
    root.querySelector(".lyrics-untimed")
  );
  if (block) {
    const duration = data.view.track?.duration_seconds;
    const fraction = untimedFraction(data.positionSeconds, duration);
    block.style.setProperty("--scroll-fraction", String(fraction));
  }
}

/**
 * `raw` as a URL a link may open (http or https), else null.
 * @param {string | null} raw
 * @returns {URL | null}
 */
function linkUrl(raw) {
  try {
    const url = new URL(String(raw));
    return LINK_PROTOCOLS.has(url.protocol) ? url : null;
  } catch {
    return null; // not a URL at all: draw no link
  }
}

/**
 * A link opening `url` in a new tab, so the page itself keeps playing.
 * @param {Document} doc
 * @param {URL} url
 * @param {string} className
 * @param {string} text
 */
function link(doc, url, className, text) {
  const anchor = /** @type {HTMLAnchorElement} */ (
    element(doc, "a", className, text)
  );
  anchor.href = url.href;
  anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  return anchor;
}

/**
 * The credit line: "Photo by <author> (<license>), via <source>.",
 * the source a link named by its host. A missing license drops the
 * parentheses; a missing or unsafe source drops the "via" clause.
 * @param {Document} doc
 * @param {ArtistCredit} credit
 */
function creditLine(doc, credit) {
  const line = element(doc, "p", "artist-credit");
  const license = credit.license ? ` (${credit.license})` : "";
  line.append(`Photo by ${credit.author}${license}`);
  const source = linkUrl(credit.source_url);
  if (source) {
    line.append(", via ", link(doc, source, "artist-source", source.host));
  }
  line.append(".");
  return line;
}

/**
 * The right pane for an artist: the photo, the summary, the credit line, and a
 * separate "Read more" link to the artist's page, each only when held. The
 * credit line credits the photo, so it is drawn only with the photo and is
 * removed with it when the photo fails to load.
 * @param {Document} doc
 * @param {string} key
 * @param {ArtistInfo} artist
 */
function artistPanel(doc, key, artist) {
  const panel = element(doc, "section", "artist-panel");
  const credit =
    artist.photo && artist.credit ? creditLine(doc, artist.credit) : null;
  if (artist.photo) {
    const photo = /** @type {HTMLImageElement} */ (
      element(doc, "img", "artist-photo")
    );
    photo.alt = artist.name;
    photo.src = `/artist-photo/${encodeURIComponent(key)}`;
    photo.addEventListener("error", () => {
      photo.remove();
      credit?.remove();
    });
    panel.append(photo);
  }
  if (artist.summary) {
    panel.append(element(doc, "p", "artist-summary", artist.summary));
  }
  if (credit) {
    panel.append(credit);
  }
  const page = linkUrl(artist.page_url);
  if (page) {
    panel.append(link(doc, page, "artist-more", "Read more"));
  }
  return panel;
}
