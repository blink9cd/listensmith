// Pure album-art palette extractor: converts an RGBA pixel buffer into a
// dark-surface theme with a WCAG 2.1 >= 4.5:1 accent and three ambient hues,
// and applies or clears those CSS custom properties via CSSOM.

/**
 * @typedef {[number, number, number]} Rgb
 * @typedef {[number, number, number]} Hsl
 * @typedef {{ hue: number, sat: number, light: number }} Swatch
 * @typedef {{
 *   ground: string,
 *   tile: string,
 *   accent: string,
 *   artGlow: string,
 *   ambient: [string, string, string],
 * }} Palette
 */

/** CSS custom properties owned by the album-art theme. */
export const PALETTE_VARS = Object.freeze([
  "--ground",
  "--tile",
  "--accent",
  "--art-glow",
  "--ambient-1",
  "--ambient-2",
  "--ambient-3",
]);

const SECTOR_COUNT = 12;
const DEGREES_PER_SECTOR = 360 / SECTOR_COUNT;
const ANALOGOUS_OFFSET = 28;
const MIN_ALPHA = 128;
const MIN_SATURATION = 0.12;
const MIN_LIGHTNESS = 0.06;
const MAX_LIGHTNESS = 0.94;
const MIN_CONTRAST = 4.52;
const ACCENT_LIGHTNESS_STEP = 0.02;
const GLOW_ALPHA = 0.38;
const HISTORY_NOW_ALPHA = 0.09;
const AMBIENT_BLOB_ALPHA = 0.1;
const TRACK_BAR_ALPHA = 0.14;

/**
 * Clamp `value` into `[min, max]`.
 * @param {number} value
 * @param {number} min
 * @param {number} max
 * @returns {number}
 */
function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

/**
 * Convert an 8-bit RGB triple to HSL (`hue` in 0..360, `sat`/`light` in 0..1).
 * @param {number} r
 * @param {number} g
 * @param {number} b
 * @returns {Hsl}
 */
function rgbToHsl(r, g, b) {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const light = (max + min) / 2;
  const delta = max - min;
  if (delta === 0) {
    return [0, 0, light];
  }
  const sat = light > 0.5 ? delta / (2 - max - min) : delta / (max + min);
  let hue;
  if (max === rn) {
    hue = ((gn - bn) / delta + (gn < bn ? 6 : 0)) * 60;
  } else if (max === gn) {
    hue = ((bn - rn) / delta + 2) * 60;
  } else {
    hue = ((rn - gn) / delta + 4) * 60;
  }
  return [hue, sat, light];
}

/**
 * Convert HSL (`hue` in degrees, `sat`/`light` in 0..1) to 8-bit RGB using
 * the CSS Color 4 branchless channel formula.
 * @param {number} hue
 * @param {number} sat
 * @param {number} light
 * @returns {Rgb}
 */
function hslToRgb(hue, sat, light) {
  const h = ((hue % 360) + 360) % 360;
  const a = sat * Math.min(light, 1 - light);
  /** @param {number} n */
  const channel = (n) => {
    const k = (n + h / 30) % 12;
    const value = light - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(clamp(value, 0, 1) * 255);
  };
  return [channel(0), channel(8), channel(4)];
}

/**
 * Format an 8-bit RGB triple as lowercase `#rrggbb`.
 * @param {Rgb} rgb
 * @returns {string}
 */
function rgbToHex([r, g, b]) {
  return `#${[r, g, b]
    .map((c) => clamp(Math.round(c), 0, 255).toString(16).padStart(2, "0"))
    .join("")}`;
}

/**
 * Linearize one 8-bit sRGB channel per WCAG 2.1 relative luminance.
 * @param {number} channel
 * @returns {number}
 */
function linearChannel(channel) {
  const v = channel / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
}

/**
 * WCAG 2.1 relative luminance of an 8-bit RGB triple, in `[0, 1]`.
 * @param {Rgb} rgb
 * @returns {number}
 */
function relativeLuminance([r, g, b]) {
  return (
    0.2126 * linearChannel(r) +
    0.7152 * linearChannel(g) +
    0.0722 * linearChannel(b)
  );
}

/**
 * WCAG 2.1 contrast ratio between two 8-bit RGB colors, in `[1, 21]`.
 * @param {Rgb} a
 * @param {Rgb} b
 * @returns {number}
 */
export function contrastRatio(a, b) {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  const lighter = Math.max(la, lb);
  const darker = Math.min(la, lb);
  return (lighter + 0.05) / (darker + 0.05);
}

/**
 * Bucket chromatic opaque pixels into 12 hue sectors and rank them by weight.
 * @param {Uint8ClampedArray} pixels
 * @returns {Swatch[]}
 */
function rankHueBuckets(pixels) {
  const buckets = Array.from({ length: SECTOR_COUNT }, (_, index) => ({
    index,
    weight: 0,
    hueSum: 0,
    satSum: 0,
    lightSum: 0,
  }));

  for (let i = 0; i + 3 < pixels.length; i += 4) {
    if (pixels[i + 3] < MIN_ALPHA) {
      continue;
    }
    const [hue, sat, light] = rgbToHsl(pixels[i], pixels[i + 1], pixels[i + 2]);
    if (
      sat < MIN_SATURATION ||
      light < MIN_LIGHTNESS ||
      light > MAX_LIGHTNESS
    ) {
      continue;
    }
    const bucket = buckets[Math.floor(hue / DEGREES_PER_SECTOR) % SECTOR_COUNT];
    const weight = 0.5 + sat;
    bucket.weight += weight;
    bucket.hueSum += hue * weight;
    bucket.satSum += sat * weight;
    bucket.lightSum += light * weight;
  }

  return buckets
    .filter((b) => b.weight > 0)
    .sort((a, b) => b.weight - a.weight || a.index - b.index)
    .map((b) => ({
      hue: b.hueSum / b.weight,
      sat: b.satSum / b.weight,
      light: b.lightSum / b.weight,
    }));
}

/**
 * Alpha-composite `fg` over `bg` at `alpha` in `[0, 1]` using unrounded
 * floating-point sRGB intermediates so stacked blends do not drift.
 * @param {Rgb} fg
 * @param {Rgb} bg
 * @param {number} alpha
 * @returns {Rgb}
 */
function blendRgb(fg, bg, alpha) {
  return [
    fg[0] * alpha + bg[0] * (1 - alpha),
    fg[1] * alpha + bg[1] * (1 - alpha),
    fg[2] * alpha + bg[2] * (1 - alpha),
  ];
}

/**
 * Alpha-composite `fg` over `bg` at `alpha` in `[0, 1]` using 8-bit rounded
 * sRGB channels per layer to match quantized compositor surfaces.
 * @param {Rgb} fg
 * @param {Rgb} bg
 * @param {number} alpha
 * @returns {Rgb}
 */
function blendRgb8(fg, bg, alpha) {
  return [
    Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
    Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
    Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
  ];
}

/**
 * Raise accent lightness until it clears WCAG AA (4.5:1) against `--ground`,
 * `--tile`, and the worst-case translucent surfaces (`.history-row.is-now` and
 * `.album-track.has-plays::before`) over 3 overlapping adaptive ambient blobs,
 * under both unrounded float and 8-bit rounded per-layer compositing.
 * @param {Swatch} primary
 * @param {Rgb} groundRgb
 * @param {Rgb} tileRgb
 * @param {readonly [Rgb, Rgb, Rgb]} ambientRgbs
 * @returns {Rgb}
 */
function pickAccentRgb(primary, groundRgb, tileRgb, ambientRgbs) {
  const sat = clamp(primary.sat, 0.45, 0.85);
  let light = clamp(primary.light, 0.58, 0.78);
  let ambientGroundRgb = groundRgb;
  let ambientGroundRgb8 = groundRgb;
  for (const blobRgb of ambientRgbs) {
    ambientGroundRgb = blendRgb(blobRgb, ambientGroundRgb, AMBIENT_BLOB_ALPHA);
    ambientGroundRgb8 = blendRgb8(
      blobRgb,
      ambientGroundRgb8,
      AMBIENT_BLOB_ALPHA,
    );
  }
  const fixedSurfaces = [
    groundRgb,
    tileRgb,
    ambientGroundRgb,
    ambientGroundRgb8,
    blendRgb([255, 255, 255], groundRgb, HISTORY_NOW_ALPHA),
    blendRgb8([255, 255, 255], groundRgb, HISTORY_NOW_ALPHA),
    blendRgb([255, 255, 255], ambientGroundRgb, HISTORY_NOW_ALPHA),
    blendRgb8([255, 255, 255], ambientGroundRgb8, HISTORY_NOW_ALPHA),
  ];
  let rgb = hslToRgb(primary.hue, sat, light);
  while (
    Math.min(
      ...fixedSurfaces.map((surface) => contrastRatio(rgb, surface)),
      contrastRatio(rgb, blendRgb(rgb, ambientGroundRgb, TRACK_BAR_ALPHA)),
      contrastRatio(rgb, blendRgb8(rgb, ambientGroundRgb8, TRACK_BAR_ALPHA)),
    ) < MIN_CONTRAST
  ) {
    light = Math.min(1, light + ACCENT_LIGHTNESS_STEP);
    rgb = hslToRgb(primary.hue, sat, light);
  }
  return rgb;
}

/**
 * Build the 3 dark ambient RGB swatches from the top ranked buckets, filling
 * missing slots with +/-28 deg analogous shifts of the primary hue.
 * @param {Swatch[]} ranked
 * @returns {[Rgb, Rgb, Rgb]}
 */
function buildAmbientRgbs(ranked) {
  const primary = ranked[0];
  /** @type {[Swatch, Swatch, Swatch]} */
  const sources = [
    primary,
    ranked[1] ?? {
      hue: (primary.hue + ANALOGOUS_OFFSET) % 360,
      sat: primary.sat,
      light: primary.light,
    },
    ranked[2] ?? {
      hue: (primary.hue + 360 - ANALOGOUS_OFFSET) % 360,
      sat: primary.sat,
      light: primary.light,
    },
  ];
  const rgbs = sources.map((swatch) =>
    hslToRgb(
      swatch.hue,
      clamp(swatch.sat, 0.35, 0.72),
      clamp(swatch.light, 0.18, 0.26),
    ),
  );
  return [rgbs[0], rgbs[1], rgbs[2]];
}

/**
 * Extract a dark-surface theme palette from an RGBA pixel buffer, or `null`
 * when the buffer is missing, empty, transparent, or achromatic.
 * @param {Uint8ClampedArray | null | undefined} pixels
 * @returns {Palette | null}
 */
export function extractPalette(pixels) {
  if (!pixels || pixels.length < 4) {
    return null;
  }
  const ranked = rankHueBuckets(pixels);
  if (ranked.length === 0) {
    return null;
  }

  const primary = ranked[0];
  const groundRgb = hslToRgb(
    primary.hue,
    clamp(primary.sat * 0.45, 0.14, 0.32),
    0.07,
  );
  const tileRgb = hslToRgb(
    primary.hue,
    clamp(primary.sat * 0.4, 0.14, 0.3),
    0.14,
  );
  const ambientRgbs = buildAmbientRgbs(ranked);
  const accentRgb = pickAccentRgb(primary, groundRgb, tileRgb, ambientRgbs);
  const glowRgb = hslToRgb(primary.hue, clamp(primary.sat, 0.5, 0.85), 0.48);

  return {
    ground: rgbToHex(groundRgb),
    tile: rgbToHex(tileRgb),
    accent: rgbToHex(accentRgb),
    artGlow: `rgb(${glowRgb[0]} ${glowRgb[1]} ${glowRgb[2]} / ${GLOW_ALPHA})`,
    ambient: [
      rgbToHex(ambientRgbs[0]),
      rgbToHex(ambientRgbs[1]),
      rgbToHex(ambientRgbs[2]),
    ],
  };
}

/**
 * Apply a `Palette` to `target`'s CSS custom properties via CSSOM, or remove
 * all 7 properties when `palette` is `null`.
 * @param {HTMLElement} target
 * @param {Palette | null} palette
 * @returns {void}
 */
export function applyPaletteVars(target, palette) {
  if (palette === null) {
    for (const name of PALETTE_VARS) {
      target.style.removeProperty(name);
    }
    return;
  }
  const values = [
    palette.ground,
    palette.tile,
    palette.accent,
    palette.artGlow,
    palette.ambient[0],
    palette.ambient[1],
    palette.ambient[2],
  ];
  for (let i = 0; i < PALETTE_VARS.length; i += 1) {
    target.style.setProperty(PALETTE_VARS[i], values[i]);
  }
}
