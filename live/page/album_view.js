// The Album view and the Artist and album view. Album draws the cover, the
// album's title, its artist and year, the summary with its Wikipedia link,
// and the track list with the playing track lit; Artist and album sets the
// artist panel (panes.js) beside it, or above it in a tile taller than wide
// (tile_views.css), drawing only the halves held. DOM construction only.
import { playingIndex } from "./album.js";
import { artistPanel, element, link, linkUrl } from "./panes.js";

/** @typedef {import("./album.js").AlbumInfo} AlbumInfo */
/** @typedef {import("./panes.js").ArtistInfo} ArtistInfo */
/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */

const SEPARATOR = " · ";

/**
 * The summary and, when its page is a web address, the Read more link to
 * it, which credits the summary's source; nothing without a summary.
 * @param {Document} doc
 * @param {string | null} summary
 * @param {string | null} pageUrl
 * @param {string} prefix  the view's class prefix, `album` or `song`
 * @returns {HTMLElement[]}
 */
export function summaryWithCredit(doc, summary, pageUrl, prefix) {
  if (!summary) {
    return [];
  }
  const parts = [element(doc, "p", `${prefix}-summary`, summary)];
  const page = linkUrl(pageUrl);
  if (page) {
    parts.push(link(doc, page, `${prefix}-more`, "Read more"));
  }
  return parts;
}

/**
 * The track list, the playing track lit and marked current; none for an
 * album whose list is unknown.
 * @param {Document} doc
 * @param {string[]} tracks
 * @param {string} title  the playing track's
 * @returns {HTMLElement | null}
 */
function trackList(doc, tracks, title) {
  if (tracks.length === 0) {
    return null;
  }
  const list = element(doc, "ol", "album-tracks");
  const lit = playingIndex(tracks, title);
  tracks.forEach((name, index) => {
    const item = element(doc, "li", "album-track", name);
    if (index === lit) {
      item.classList.add("is-playing");
      item.setAttribute("aria-current", "true");
    }
    list.append(item);
  });
  return list;
}

/**
 * The Album view for `view`'s track and its album notes.
 * @param {Document} doc
 * @param {View} view  a view with a track and a key
 * @param {AlbumInfo} album
 * @returns {HTMLElement}
 */
export function albumPanel(doc, view, album) {
  const panel = element(doc, "section", "album-panel");
  const head = element(doc, "div", "album-head");
  if (view.art) {
    const cover = /** @type {HTMLImageElement} */ (
      element(doc, "img", "album-cover")
    );
    // Decorative: the title beside it names the album.
    cover.alt = "";
    cover.src = `/art/${encodeURIComponent(/** @type {string} */ (view.key))}`;
    cover.addEventListener("error", () => cover.remove());
    head.append(cover);
  }
  const meta = [album.artist, album.year].filter((part) => part !== null);
  const titles = element(doc, "div", "album-titles");
  titles.append(
    element(doc, "h2", "album-title", album.album),
    element(doc, "p", "album-meta", meta.join(SEPARATOR)),
  );
  head.append(titles);
  panel.append(head);
  panel.append(
    ...summaryWithCredit(doc, album.summary, album.page_url, "album"),
  );
  const track = /** @type {Track} */ (view.track);
  const list = trackList(doc, album.tracks, track.title);
  if (list) {
    panel.append(list);
  }
  return panel;
}

/**
 * The Artist and album view: the artist panel and the album panel, each
 * only when its record is held (the view is shown only with one).
 * @param {Document} doc
 * @param {View} view
 * @param {ArtistInfo | undefined} artist
 * @param {AlbumInfo | undefined} album
 * @returns {HTMLElement}
 */
export function artistAlbumView(doc, view, artist, album) {
  const node = element(doc, "section", "artist-album");
  if (artist) {
    node.append(artistPanel(doc, /** @type {string} */ (view.key), artist));
  }
  if (album) {
    node.append(albumPanel(doc, view, album));
  }
  return node;
}
