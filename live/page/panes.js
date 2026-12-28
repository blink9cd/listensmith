// The page's static panes, built once each and replaced only when their own
// inputs change: the art, the caption under it, and the artist panel. DOM
// construction only, and `rebuilt`, the signature check every caller uses to
// decide when a pane is built again; lyrics_pane.js owns the lyrics pane,
// which changes every frame.

/** @typedef {import("./steps.js").View} View */
/** @typedef {import("./steps.js").Track} Track */

/**
 * One pane and the signature of the inputs it was built from, compared
 * field by field.
 * @typedef {object} Built
 * @property {HTMLElement} node
 * @property {unknown[]} signature
 */

/**
 * Whether two signatures hold the same fields, in order.
 * @param {unknown[]} a
 * @param {unknown[]} b
 * @returns {boolean}
 */
export function sameSignature(a, b) {
  return a.length === b.length && a.every((field, i) => field === b[i]);
}

/**
 * `built` when its signature matches `signature`, else a new pane from
 * `make` put in its place (or appended to `parent` when there was none).
 * Raw fields, so a frame neither formats nor serializes anything to compare.
 * @param {HTMLElement} parent
 * @param {Built | null} built
 * @param {unknown[]} signature
 * @param {() => HTMLElement} make
 * @returns {Built}
 */
export function rebuilt(parent, built, signature, make) {
  if (built && sameSignature(built.signature, signature)) {
    return built;
  }
  const node = make();
  if (built) {
    built.node.replaceWith(node);
  } else {
    parent.append(node);
  }
  return { node, signature };
}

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

const SVG_NS = "http://www.w3.org/2000/svg";
/**
 * The end mark's final barline (the shape of U+1D102, drawn because many
 * fonts lack the character): a thin bar, a gap, a thick bar, in a box this
 * wide and tall. views.css sizes the box with the text around it.
 */
const BARLINE_BOX = { width: 8, height: 16 };
const BARLINE_BARS = [
  { x: 0, width: 1.5 },
  { x: 4, width: 4 },
];

/**
 * The end mark's final barline: an inline SVG of two bars in currentColor,
 * so it takes the color of the text around it, hidden from assistive
 * technology. The timed list, untimed text, and the caption all draw this one.
 * @param {Document} doc
 * @returns {SVGElement}
 */
export function barline(doc) {
  const svg = doc.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "barline");
  svg.setAttribute("viewBox", `0 0 ${BARLINE_BOX.width} ${BARLINE_BOX.height}`);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const bar of BARLINE_BARS) {
    const rect = doc.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(bar.x));
    rect.setAttribute("y", "0");
    rect.setAttribute("width", String(bar.width));
    rect.setAttribute("height", String(BARLINE_BOX.height));
    rect.setAttribute("fill", "currentColor");
    svg.append(rect);
  }
  return svg;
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
 * The decorative vinyl disc behind the cover sleeve, shown only when the
 * user enables the vinyl-sleeve display preference. Hidden from assistive
 * technology; carries the same-origin art as its center label.
 * @param {Document} doc
 * @param {string} src  same-origin `/art/<key>` path
 * @returns {HTMLElement}
 */
function vinylDisc(doc, src) {
  const vinyl = element(doc, "div", "art-vinyl");
  vinyl.setAttribute("aria-hidden", "true");
  const spin = element(doc, "div", "art-vinyl-spin");
  const label = /** @type {HTMLImageElement} */ (
    element(doc, "img", "art-vinyl-label")
  );
  label.alt = "";
  label.src = src;
  spin.append(label);
  vinyl.append(spin);
  return vinyl;
}

/**
 * The art's frame: the image filling what the caption leaves (preceded by
 * the decorative vinyl sleeve when art is shown), or its placeholder.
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
    const src = `/art/${encodeURIComponent(key)}`;
    const vinyl = vinylDisc(doc, src);
    const img = /** @type {HTMLImageElement} */ (element(doc, "img", "art"));
    // The alt text is the record's own words: the album, else the title.
    const track = /** @type {Track} */ (view.track);
    img.alt = track.album || track.title;
    img.src = src;
    frame.classList.add("has-art");
    img.addEventListener("error", () => {
      frame.classList.remove("has-art");
      vinyl.remove();
      onMissing();
      img.replaceWith(placeholder(doc));
    });
    frame.append(vinyl, img);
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
 * @param {boolean} endMark  whether the caption carries the end mark
 * @returns {unknown[]}
 */
export function captionSignature(track, endMark) {
  return [
    track.title,
    track.favorited === true,
    track.artist,
    track.album,
    track.year,
    endMark,
  ];
}

/**
 * The caption under the art: the title, with a heart only when favorited;
 * the artist, followed by the end mark's barline when `endMark`; and
 * `album · year` dimmed, left out when neither is known.
 * @param {Document} doc
 * @param {Track} track
 * @param {boolean} endMark  true once a track with no lyric slot has ended
 *   (render.js decides): the caption is then where the end shows
 * @returns {HTMLElement}
 */
export function caption(doc, track, endMark) {
  const block = element(doc, "div", "caption");
  // The song's title is the page's one heading, styled as the caption.
  const title = element(doc, "h1", "caption-title", track.title);
  if (track.favorited === true) {
    const heart = element(doc, "span", "favorite", HEART);
    heart.setAttribute("role", "img");
    heart.setAttribute("aria-label", "Favorited");
    title.append(" ", heart);
  }
  // The name has its own span, ended or not, so the mark can hang off it.
  const name = element(doc, "span", "caption-artist-name", track.artist);
  if (endMark) {
    // In the name's span, which the CSS positions it off: out of flow, just
    // past the name's right edge, so the centered line neither shifts nor
    // wraps and the art keeps its size when the track ends.
    const mark = element(doc, "span", "caption-end");
    mark.setAttribute("aria-hidden", "true");
    mark.append(barline(doc));
    name.append(mark);
  }
  const artist = element(doc, "p", "caption-artist");
  artist.append(name);
  block.append(title, artist);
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
export function linkUrl(raw) {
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
export function link(doc, url, className, text) {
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
