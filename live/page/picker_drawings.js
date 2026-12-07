// The picker's drawings of the layouts: each cell a rectangle
// where live.css puts its tile. A layout draws twice, once for a wide screen
// and once for an upright one, and picker.css shows the one that matches the
// screen's orientation, as the page's own layout follows it; so a turned
// screen needs no redraw. Built with DOM calls alone (the relay's CSP).

/** @typedef {import("./layouts.js").Shape} Shape */

/** A cell's place as shares of the layout: x, y, width, height. */
/** @typedef {readonly [number, number, number, number]} Rect */

const SVG_NS = "http://www.w3.org/2000/svg";

/** A wide drawing's box, in SVG units; an upright one turns it. */
const LONG_SIDE = 32;
const SHORT_SIDE = 20;
/** How far each rectangle sits in from its cell's edges, so cells part. */
const INSET = 1;

/**
 * Each layout's cells on a wide screen, in cell order (live.css): Two side
 * by side; Three a left half, then the right half's top and bottom quarters.
 * @type {Readonly<Record<Shape, readonly Rect[]>>}
 */
const WIDE = Object.freeze({
  one: [[0, 0, 1, 1]],
  two: [
    [0, 0, 0.5, 1],
    [0.5, 0, 0.5, 1],
  ],
  three: [
    [0, 0, 0.5, 1],
    [0.5, 0, 0.5, 0.5],
    [0.5, 0.5, 0.5, 0.5],
  ],
  four: [
    [0, 0, 0.5, 0.5],
    [0.5, 0, 0.5, 0.5],
    [0, 0.5, 0.5, 0.5],
    [0.5, 0.5, 0.5, 0.5],
  ],
});

/**
 * The cells of `shape` as shares of the screen. Upright, One to Three are
 * the wide ones turned about the diagonal (Two stacks, Three's half goes on
 * top); Four stays two by two in reading order, as its grid fills either way.
 * @param {Shape} shape
 * @param {boolean} portrait
 * @returns {Rect[]}
 */
export function cellRects(shape, portrait) {
  const rects = WIDE[shape];
  if (!portrait || shape === "four") {
    return rects.map((rect) => [...rect]);
  }
  return rects.map(([x, y, w, h]) => [y, x, h, w]);
}

/**
 * One drawing of `shape`, for the eye only.
 * @param {Document} doc
 * @param {Shape} shape
 * @param {boolean} portrait
 * @returns {SVGSVGElement}
 */
function layoutDrawing(doc, shape, portrait) {
  const width = portrait ? SHORT_SIDE : LONG_SIDE;
  const height = portrait ? LONG_SIDE : SHORT_SIDE;
  const svg = doc.createElementNS(SVG_NS, "svg");
  const which = portrait ? "drawing-tall" : "drawing-wide";
  svg.setAttribute("class", `layout-drawing ${which}`);
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("aria-hidden", "true");
  for (const [x, y, w, h] of cellRects(shape, portrait)) {
    const rect = doc.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(x * width + INSET));
    rect.setAttribute("y", String(y * height + INSET));
    rect.setAttribute("width", String(w * width - 2 * INSET));
    rect.setAttribute("height", String(h * height - 2 * INSET));
    svg.append(rect);
  }
  return svg;
}

/**
 * `shape` drawn for a wide screen, then for an upright one.
 * @param {Document} doc
 * @param {Shape} shape
 * @returns {[SVGSVGElement, SVGSVGElement]}
 */
export function layoutDrawings(doc, shape) {
  return [layoutDrawing(doc, shape, false), layoutDrawing(doc, shape, true)];
}
