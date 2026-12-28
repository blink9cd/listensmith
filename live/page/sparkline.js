// 12-month play sparkline for Track facts: builds an accessible-hidden SVG
// area + line graph via createElementNS with CSS classes only (no inline
// styles, keeping strict CSP). Pure DOM construction.

const SVG_NS = "http://www.w3.org/2000/svg";
const WIDTH = 120;
const HEIGHT = 28;
const PAD_X = 2;
const PAD_TOP = 3;
const PAD_BOTTOM = 2;

/**
 * Build an `<svg class="facts-sparkline">` for `counts`, or `null` when
 * there are fewer than two points or no positive values to plot.
 * @param {Document} doc
 * @param {readonly number[]} counts
 * @returns {SVGSVGElement | null}
 */
export function createSparkline(doc, counts) {
  if (counts.length < 2) {
    return null;
  }
  const max = Math.max(...counts);
  if (max <= 0) {
    return null;
  }

  const usableW = WIDTH - PAD_X * 2;
  const usableH = HEIGHT - PAD_TOP - PAD_BOTTOM;
  const baselineY = HEIGHT - PAD_BOTTOM;
  const lastIndex = counts.length - 1;

  const coords = counts.map((count, index) => {
    const x = PAD_X + (index / lastIndex) * usableW;
    const clamped = Math.max(0, count);
    const y = baselineY - (clamped / max) * usableH;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const linePoints = coords.join(" ");
  const startBase = `${PAD_X.toFixed(1)},${baselineY.toFixed(1)}`;
  const endBase = `${(WIDTH - PAD_X).toFixed(1)},${baselineY.toFixed(1)}`;
  const areaPoints = `${startBase} ${linePoints} ${endBase}`;

  const svg = /** @type {SVGSVGElement} */ (doc.createElementNS(SVG_NS, "svg"));
  svg.setAttribute("class", "facts-sparkline");
  svg.setAttribute("viewBox", `0 0 ${WIDTH} ${HEIGHT}`);
  svg.setAttribute("aria-hidden", "true");

  const area = doc.createElementNS(SVG_NS, "polygon");
  area.setAttribute("class", "facts-sparkline-area");
  area.setAttribute("points", areaPoints);

  const line = doc.createElementNS(SVG_NS, "polyline");
  line.setAttribute("class", "facts-sparkline-line");
  line.setAttribute("points", linePoints);

  svg.append(area, line);
  return svg;
}
