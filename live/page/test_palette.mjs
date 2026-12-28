// Album-art palette extraction: pure pixel-buffer analysis, WCAG contrast
// guarantee, and CSSOM custom-property application.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { makeRoot } from "./live_test_helpers.mjs";
import {
  PALETTE_VARS,
  applyPaletteVars,
  contrastRatio,
  extractPalette,
} from "./palette.js";

/** Build a solid RGBA pixel buffer of `count` pixels. */
function solidPixels(r, g, b, a = 255, count = 16) {
  const buf = new Uint8ClampedArray(count * 4);
  for (let i = 0; i < count; i += 1) {
    const off = i * 4;
    buf[off] = r;
    buf[off + 1] = g;
    buf[off + 2] = b;
    buf[off + 3] = a;
  }
  return buf;
}

/** Concatenate multiple RGBA pixel buffers into one. */
function concatPixels(...buffers) {
  const total = buffers.reduce((sum, b) => sum + b.length, 0);
  const out = new Uint8ClampedArray(total);
  let offset = 0;
  for (const buf of buffers) {
    out.set(buf, offset);
    offset += buf.length;
  }
  return out;
}

/** Parse a `#rrggbb` hex string into `[r, g, b]` in 0..255. */
function parseHex(hex) {
  assert.match(hex, /^#[0-9a-f]{6}$/u, `expected #rrggbb hex, got ${hex}`);
  return [
    Number.parseInt(hex.slice(1, 3), 16),
    Number.parseInt(hex.slice(3, 5), 16),
    Number.parseInt(hex.slice(5, 7), 16),
  ];
}

/** Compute HSL lightness (0..100) from `[r, g, b]` in 0..255. */
function hexLightnessPct(hex) {
  const [r, g, b] = parseHex(hex).map((c) => c / 255);
  return ((Math.max(r, g, b) + Math.min(r, g, b)) / 2) * 100;
}

/** Assert all Palette invariants on a non-null result. */
function assertValidPalette(palette, label) {
  assert.ok(palette !== null, `${label}: expected non-null palette`);
  const groundL = hexLightnessPct(palette.ground);
  const tileL = hexLightnessPct(palette.tile);
  assert.ok(
    groundL >= 5 && groundL <= 11,
    `${label}: ground lightness ${groundL.toFixed(1)}% not in [5, 11]`,
  );
  assert.ok(
    tileL >= 11 && tileL <= 17,
    `${label}: tile lightness ${tileL.toFixed(1)}% not in [11, 17]`,
  );
  assert.ok(
    tileL > groundL,
    `${label}: tile (${tileL.toFixed(1)}%) must be lighter than ground (${groundL.toFixed(1)}%)`,
  );

  const groundRgb = parseHex(palette.ground);
  const tileRgb = parseHex(palette.tile);
  const accentRgb = parseHex(palette.accent);
  assert.ok(
    contrastRatio(accentRgb, groundRgb) >= 4.5,
    `${label}: accent vs ground contrast below 4.5`,
  );
  assert.ok(
    contrastRatio(accentRgb, tileRgb) >= 4.5,
    `${label}: accent vs tile contrast below 4.5`,
  );

  assert.match(
    palette.artGlow,
    /^rgb\(\d{1,3} \d{1,3} \d{1,3} \/ 0?\.\d+\)$/u,
    `${label}: artGlow format invalid: ${palette.artGlow}`,
  );
  assert.equal(
    palette.ambient.length,
    3,
    `${label}: ambient must have 3 colors`,
  );
  for (const swatch of palette.ambient) {
    const l = hexLightnessPct(swatch);
    assert.ok(
      l <= 28,
      `${label}: ambient swatch ${swatch} lightness ${l.toFixed(1)}% > 28%`,
    );
  }
}

test("PALETTE_VARS is frozen and names the 7 theme custom properties", () => {
  assert.ok(Object.isFrozen(PALETTE_VARS));
  assert.deepEqual(PALETTE_VARS, [
    "--ground",
    "--tile",
    "--accent",
    "--art-glow",
    "--ambient-1",
    "--ambient-2",
    "--ambient-3",
  ]);
});

test("contrastRatio matches WCAG 2.1 bounds for black, white, and identical colors", () => {
  assert.equal(contrastRatio([0, 0, 0], [255, 255, 255]), 21);
  assert.equal(contrastRatio([255, 255, 255], [0, 0, 0]), 21);
  assert.equal(contrastRatio([120, 40, 200], [120, 40, 200]), 1);
});

test("extractPalette returns null for missing, empty, transparent, or achromatic buffers", () => {
  assert.equal(extractPalette(null), null);
  assert.equal(extractPalette(undefined), null);
  assert.equal(extractPalette(new Uint8ClampedArray(0)), null);
  assert.equal(extractPalette(solidPixels(220, 40, 40, 0)), null);
  assert.equal(extractPalette(solidPixels(0, 0, 0, 255)), null);
  assert.equal(extractPalette(solidPixels(255, 255, 255, 255)), null);
  assert.equal(extractPalette(solidPixels(128, 128, 128, 255)), null);
  // Saturated but too dark (L < 0.06) or too light (L > 0.94) are skipped.
  assert.equal(extractPalette(solidPixels(15, 5, 5, 255)), null);
  assert.equal(extractPalette(solidPixels(255, 235, 235, 255)), null);
});

test("extractPalette produces valid dark themes for vivid single-hue buffers", () => {
  const cases = [
    ["warm amber", [235, 145, 25]],
    ["deep indigo", [35, 30, 145]],
    ["emerald green", [25, 165, 95]],
    ["bright red", [225, 35, 50]],
  ];
  for (const [label, [r, g, b]] of cases) {
    assertValidPalette(extractPalette(solidPixels(r, g, b)), label);
  }
});

test("extractPalette handles two-hue and three-hue split buffers", () => {
  const twoHue = concatPixels(
    solidPixels(20, 175, 170, 255, 24),
    solidPixels(215, 45, 155, 255, 12),
  );
  const twoPalette = extractPalette(twoHue);
  assertValidPalette(twoPalette, "teal + magenta");
  assert.notEqual(twoPalette.ambient[0], twoPalette.ambient[1]);

  const threeHue = concatPixels(
    solidPixels(230, 80, 30, 255, 24),
    solidPixels(30, 170, 110, 255, 16),
    solidPixels(55, 85, 220, 255, 10),
  );
  const threePalette = extractPalette(threeHue);
  assertValidPalette(threePalette, "orange + green + blue");
  assert.equal(new Set(threePalette.ambient).size, 3);

  // Equal-weight buckets break ties deterministically by hue sector order.
  const tied = concatPixels(
    solidPixels(0, 255, 0, 255, 8),
    solidPixels(255, 0, 0, 255, 8),
  );
  assertValidPalette(extractPalette(tied), "tied green + red");
});

test("extractPalette keeps dark surfaces and readable accent for pastel over white", () => {
  const pastelOverWhite = concatPixels(
    solidPixels(255, 255, 255, 255, 40),
    solidPixels(250, 245, 170, 255, 12),
  );
  assertValidPalette(extractPalette(pastelOverWhite), "pale yellow over white");
});

test("applyPaletteVars writes all 7 CSS custom properties and clears them on null", () => {
  const { root } = makeRoot();
  const palette = extractPalette(solidPixels(235, 145, 25));
  assert.ok(palette !== null);

  applyPaletteVars(root, palette);
  const expected = [
    palette.ground,
    palette.tile,
    palette.accent,
    palette.artGlow,
    palette.ambient[0],
    palette.ambient[1],
    palette.ambient[2],
  ];
  for (let i = 0; i < PALETTE_VARS.length; i += 1) {
    assert.equal(
      root.style.getPropertyValue(PALETTE_VARS[i]),
      expected[i],
      `mismatch for ${PALETTE_VARS[i]}`,
    );
  }

  applyPaletteVars(root, null);
  for (const name of PALETTE_VARS) {
    assert.equal(
      root.style.getPropertyValue(name),
      "",
      `${name} should be removed on null`,
    );
  }
});

test("live.css attenuates adaptive ambient blobs and keeps --ink-dim >= 4.5:1 across hues", () => {
  const css = readFileSync(new URL("../live.css", import.meta.url), "utf8");
  assert.match(
    css,
    /\.pref-adaptive\s+\.ambient-blob\s*\{\s*opacity:\s*0\.1;/u,
  );
  const match = css.match(/--ink-dim:\s*(#[0-9a-f]{6})/u);
  assert.ok(match, "live.css must define --ink-dim as #rrggbb");
  const inkDim = parseHex(match[1]);

  /** Blend foreground over background at alpha in [0, 1]. */
  const blend = (fg, bg, alpha) =>
    /** @type {[number, number, number]} */ ([
      Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
      Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
      Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
    ]);

  // Representative hues including hue=60 (yellow, highest relative luminance).
  const samples = [
    ["red", [235, 30, 30]],
    ["yellow (hue 60)", [235, 235, 20]],
    ["green", [25, 210, 45]],
    ["cyan", [20, 215, 215]],
    ["blue", [35, 65, 235]],
    ["magenta", [220, 30, 200]],
  ];
  for (const [label, [r, g, b]] of samples) {
    const palette = extractPalette(solidPixels(r, g, b));
    assert.ok(palette !== null);
    const groundRgb = parseHex(palette.ground);
    const tileRgb = parseHex(palette.tile);
    const ambRgb = parseHex(palette.ambient[0]);
    const nowOverAmb = blend(
      [255, 255, 255],
      blend(ambRgb, groundRgb, 0.1),
      0.09,
    );
    const nowOverTile = blend([255, 255, 255], tileRgb, 0.09);
    assert.ok(
      contrastRatio(inkDim, tileRgb) >= 4.5,
      `${label}: --ink-dim vs --tile below 4.5`,
    );
    assert.ok(
      contrastRatio(inkDim, nowOverAmb) >= 4.5,
      `${label}: --ink-dim vs .history-row.is-now over ambient below 4.5`,
    );
    assert.ok(
      contrastRatio(inkDim, nowOverTile) >= 4.5,
      `${label}: --ink-dim vs .history-row.is-now over tile below 4.5`,
    );
  }
});

test("extractPalette keeps --accent and --ink >= 4.5:1 under float and 8-bit compositing across hues, (sat, light), and multi-hue art", () => {
  const liveCss = readFileSync(new URL("../live.css", import.meta.url), "utf8");
  const historyCss = readFileSync(
    new URL("../history_views.css", import.meta.url),
    "utf8",
  );
  const inkMatch = liveCss.match(/--ink:\s*(#[0-9a-f]{6})/u);
  assert.ok(inkMatch, "live.css must define --ink as #rrggbb");
  const inkRgb = parseHex(inkMatch[1]);
  assert.match(
    historyCss,
    /\.pref-stats\s+\.album-track\.has-plays:not\(\.is-playing\)\s*\{\s*color:\s*var\(--ink\);/u,
    "history_views.css must render non-playing .album-track.has-plays in var(--ink)",
  );

  /** Convert HSL (hue in degrees, sat/light in 0..1) to 8-bit RGB. */
  const hslToRgb = (hue, sat, light) => {
    const a = sat * Math.min(light, 1 - light);
    const ch = (n) => {
      const k = (n + hue / 30) % 12;
      return Math.round(
        (light - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))) * 255,
      );
    };
    return [ch(0), ch(8), ch(4)];
  };
  /** Unrounded float sRGB alpha-composite of fg over bg at alpha in [0, 1]. */
  const blendFloat = (fg, bg, alpha) =>
    /** @type {[number, number, number]} */ ([
      fg[0] * alpha + bg[0] * (1 - alpha),
      fg[1] * alpha + bg[1] * (1 - alpha),
      fg[2] * alpha + bg[2] * (1 - alpha),
    ]);
  /** 8-bit rounded per-layer sRGB alpha-composite of fg over bg at alpha in [0, 1]. */
  const blend8 = (fg, bg, alpha) =>
    /** @type {[number, number, number]} */ ([
      Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
      Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
      Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
    ]);

  /** Assert accent and --ink clear 4.5:1 on every translucent surface under both float and 8-bit compositing. */
  const assertCompositeContrast = (palette, label) => {
    assert.ok(palette !== null, `${label}: expected non-null palette`);
    const groundRgb = parseHex(palette.ground);
    const accentRgb = parseHex(palette.accent);
    for (const [mode, blend] of [
      ["float", blendFloat],
      ["8-bit", blend8],
    ]) {
      let ambientGround = groundRgb;
      for (const swatch of palette.ambient) {
        ambientGround = blend(parseHex(swatch), ambientGround, 0.1);
      }
      const historyNow = blend([255, 255, 255], groundRgb, 0.09);
      const historyNowOverAmb = blend([255, 255, 255], ambientGround, 0.09);
      const albumBar = blend(accentRgb, ambientGround, 0.14);
      assert.ok(
        contrastRatio(accentRgb, historyNow) >= 4.5,
        `${label} (${mode}): --accent vs .history-row.is-now below 4.5`,
      );
      assert.ok(
        contrastRatio(accentRgb, historyNowOverAmb) >= 4.5,
        `${label} (${mode}): --accent vs .history-row.is-now over 3 ambient blobs below 4.5`,
      );
      assert.ok(
        contrastRatio(accentRgb, albumBar) >= 4.5,
        `${label} (${mode}): --accent vs .album-track.is-playing bar below 4.5`,
      );
      assert.ok(
        contrastRatio(inkRgb, albumBar) >= 4.5,
        `${label} (${mode}): --ink vs .album-track.has-plays bar below 4.5`,
      );
    }
  };

  // Sweep every integer hue at default vivid (sat, light) plus additional (sat, light) pairs.
  for (let h = 0; h < 360; h += 1) {
    const [r, g, b] = hslToRgb(h, 0.85, 0.5);
    assertCompositeContrast(extractPalette(solidPixels(r, g, b)), `hue ${h}`);
  }
  const satLightPairs = [
    [0.25, 0.25],
    [0.5, 0.45],
    [0.7, 0.72],
    [0.95, 0.6],
  ];
  for (const [sat, light] of satLightPairs) {
    for (let h = 0; h < 360; h += 15) {
      const [r, g, b] = hslToRgb(h, sat, light);
      assertCompositeContrast(
        extractPalette(solidPixels(r, g, b)),
        `hue ${h} s=${sat} l=${light}`,
      );
    }
  }
  // Multi-hue artwork (yellow + green + blue, red + cyan + purple).
  const multiCases = [
    [
      "yellow+green+blue",
      concatPixels(
        solidPixels(235, 235, 25, 255, 24),
        solidPixels(35, 210, 60, 255, 16),
        solidPixels(45, 75, 230, 255, 10),
      ),
    ],
    [
      "indigo+yellow+green",
      concatPixels(
        solidPixels(40, 55, 225, 255, 24),
        solidPixels(240, 230, 30, 255, 16),
        solidPixels(30, 200, 90, 255, 10),
      ),
    ],
  ];
  for (const [label, pixels] of multiCases) {
    assertCompositeContrast(extractPalette(pixels), label);
  }
});
