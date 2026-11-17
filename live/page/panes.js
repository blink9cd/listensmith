// The page's static panes, built once each and replaced only when their own
// inputs change: the art, the caption under it, and the artist panel. DOM
// construction only; render.js decides when each is rebuilt, and
// lyrics_pane.js owns the lyrics pane, which changes every frame.

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */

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

const LINK_PROTOCOLS = new Set(["https:", "http:"]);

// A filled heart, held to its text form by the variation selector so that
// iPadOS does not draw it as a red emoji instead of in the accent color.
const HEART = "\u2665\uFE0E";
const META_SEPARATOR = " · ";

/**
 * An element of `tag` with `className` and, when given, its text.
 * @param {Document} doc
 * @param {string} tag
 * @param {string} className
 * @param {string} [text]
 * @returns {HTMLElement}
 */
export function element(doc, tag, className, text) {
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
 * The art's frame: the image filling what the caption leaves, or its
 * placeholder.
 * @param {Document} doc
 * @param {View} view
 * @param {string} key
 * @param {boolean} showArt  false draws the placeholder (no art, or it failed)
 * @param {() => void} onMissing  called when the image fails to load
 * @returns {HTMLElement}
 */
export function artFrame(doc, view, key, showArt, onMissing) {
  const frame = element(doc, "div", "art-frame");
  if (showArt) {
    const img = /** @type {HTMLImageElement} */ (element(doc, "img", "art"));
    // The alt text is the record's own words: the album, else the title.
    const track = /** @type {Track} */ (view.track);
    img.alt = track.album || track.title;
    img.src = `/art/${encodeURIComponent(key)}`;
    img.addEventListener("error", () => {
      onMissing();
      img.replaceWith(placeholder(doc));
    });
    frame.append(img);
  } else {
    frame.append(placeholder(doc));
  }
  return frame;
}

/**
 * The caption's `album · year` line: both, either alone, or "" for neither.
 * @param {Track} track
 * @returns {string}
 */
function metaLine(track) {
  // A null from the relay is as unknown as an absent field.
  const parts = [track.album, track.year].filter(
    (part) => part !== null && part !== undefined && part !== "",
  );
  return parts.join(META_SEPARATOR);
}

/**
 * Everything the caption shows, field by field: the caption is rebuilt only
 * when one of these changes. Raw fields, so a frame neither formats nor
 * serializes anything to compare them.
 * @param {Track} track
 * @returns {unknown[]}
 */
export function captionSignature(track) {
  return [
    track.title,
    track.favorited === true,
    track.artist,
    track.album,
    track.year,
  ];
}

/**
 * The caption under the art: the title, with a heart only when favorited;
 * the artist; and `album · year` dimmed, left out when neither is known.
 * @param {Document} doc
 * @param {Track} track
 * @returns {HTMLElement}
 */
export function caption(doc, track) {
  const block = element(doc, "div", "caption");
  // The song's title is the page's one heading, styled as the caption.
  const title = element(doc, "h1", "caption-title", track.title);
  if (track.favorited === true) {
    const heart = element(doc, "span", "favorite", HEART);
    heart.setAttribute("role", "img");
    heart.setAttribute("aria-label", "Favorited");
    title.append(" ", heart);
  }
  block.append(title, element(doc, "p", "caption-artist", track.artist));
  const meta = metaLine(track);
  if (meta) {
    block.append(element(doc, "p", "caption-meta", meta));
  }
  return block;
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
 * @returns {HTMLElement}
 */
export function artistPanel(doc, key, artist) {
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
