// Adaptive theme controller: deduplicates per-key art sampling, guards against
// stale out-of-order loads, and clears CSS custom properties when disabled or
// when art is absent.
import assert from "node:assert/strict";
import test from "node:test";

import { createArtTheme } from "./art_theme.js";
import { makeRoot } from "./live_test_helpers.mjs";
import { PALETTE_VARS, extractPalette } from "./palette.js";

/** Build a solid RGBA pixel buffer of 16 pixels. */
function solidPixels(r, g, b) {
  const buf = new Uint8ClampedArray(16 * 4);
  for (let i = 0; i < 16; i += 1) {
    const off = i * 4;
    buf[off] = r;
    buf[off + 1] = g;
    buf[off + 2] = b;
    buf[off + 3] = 255;
  }
  return buf;
}

/** Controlled fake PixelSampler queue recording every requested URL. */
function makeSampler() {
  /** @type {Array<{ url: string, onDone: (pixels: Uint8ClampedArray | null) => void }>} */
  const calls = [];
  /** @type {(url: string, onDone: (pixels: Uint8ClampedArray | null) => void) => void} */
  const sample = (url, onDone) => {
    calls.push({ url, onDone });
  };
  return { calls, sample };
}

/** Read all 7 palette custom properties from `target`. */
function readVars(target) {
  return PALETTE_VARS.map((name) => target.style.getPropertyValue(name));
}

/** Assert all 7 palette custom properties on `target` are cleared. */
function assertVarsCleared(target) {
  for (const name of PALETTE_VARS) {
    assert.equal(
      target.style.getPropertyValue(name),
      "",
      `expected ${name} to be cleared`,
    );
  }
}

/** Assert all 7 palette custom properties on `target` match `pixels`. */
function assertVarsMatch(target, pixels) {
  const palette = extractPalette(pixels);
  assert.ok(palette !== null);
  const expected = [
    palette.ground,
    palette.tile,
    palette.accent,
    palette.artGlow,
    palette.ambient[0],
    palette.ambient[1],
    palette.ambient[2],
  ];
  assert.deepEqual(readVars(target), expected);
}

test("sync samples once per key, applies palette, and deduplicates repeated calls", () => {
  const { root } = makeRoot();
  const sampler = makeSampler();
  const theme = createArtTheme(root, sampler.sample);
  const amber = solidPixels(235, 145, 25);

  theme.sync("k1", true, true);
  assert.equal(sampler.calls.length, 1);
  assert.equal(sampler.calls[0].url, "/art/k1");

  // Repeated sync with same key while enabled does not re-sample.
  theme.sync("k1", true, true);
  assert.equal(sampler.calls.length, 1);

  sampler.calls[0].onDone(amber);
  assertVarsMatch(root, amber);

  // Repeated sync after resolution still does not re-sample.
  theme.sync("k1", true, true);
  assert.equal(sampler.calls.length, 1);
});

test("stale-load guard ignores out-of-order completion from an earlier key", () => {
  const { root } = makeRoot();
  const sampler = makeSampler();
  const theme = createArtTheme(root, sampler.sample);
  const amber = solidPixels(235, 145, 25);
  const teal = solidPixels(20, 175, 170);

  theme.sync("k1", true, true);
  theme.sync("k2", true, true);
  assert.equal(sampler.calls.length, 2);
  assert.equal(sampler.calls[0].url, "/art/k1");
  assert.equal(sampler.calls[1].url, "/art/k2");

  // k1 finishes late: must NOT overwrite target.
  sampler.calls[0].onDone(amber);
  assertVarsCleared(root);

  // k2 finishes: applies k2's palette.
  sampler.calls[1].onDone(teal);
  assertVarsMatch(root, teal);
});

test("disabling, losing art, or empty key clears vars and invalidates in-flight sample", () => {
  const amber = solidPixels(235, 145, 25);

  // Case 1: enabled toggled to false while active and while in-flight.
  {
    const { root } = makeRoot();
    const sampler = makeSampler();
    const theme = createArtTheme(root, sampler.sample);

    theme.sync("k1", true, true);
    sampler.calls[0].onDone(amber);
    assertVarsMatch(root, amber);

    theme.sync("k2", true, true);
    theme.sync("k2", true, false);
    assertVarsCleared(root);

    // Late completion of invalidated k2 load must do nothing.
    sampler.calls[1].onDone(amber);
    assertVarsCleared(root);
  }

  // Case 2: hasArt becomes false.
  {
    const { root } = makeRoot();
    const sampler = makeSampler();
    const theme = createArtTheme(root, sampler.sample);

    theme.sync("k1", true, true);
    sampler.calls[0].onDone(amber);
    assertVarsMatch(root, amber);

    theme.sync("k1", false, true);
    assertVarsCleared(root);
  }

  // Case 3: key becomes empty (e.g. idle), and repeated idle sync is a no-op.
  {
    const { root } = makeRoot();
    const sampler = makeSampler();
    const theme = createArtTheme(root, sampler.sample);

    theme.sync("", false, true);
    assertVarsCleared(root);
    assert.equal(sampler.calls.length, 0);

    theme.sync("k1", true, true);
    sampler.calls[0].onDone(amber);
    assertVarsMatch(root, amber);

    theme.sync("", true, true);
    assertVarsCleared(root);
    theme.sync("", true, true);
    assertVarsCleared(root);
  }
});

test("re-enabling on same key re-samples, null pixels clear vars, and key is URL-encoded", () => {
  const { root } = makeRoot();
  const sampler = makeSampler();
  const theme = createArtTheme(root, sampler.sample);
  const red = solidPixels(225, 35, 50);

  theme.sync("k1", true, true);
  sampler.calls[0].onDone(red);
  assertVarsMatch(root, red);

  // Disable then re-enable on the same key: must re-sample and re-apply.
  theme.sync("k1", true, false);
  assertVarsCleared(root);
  theme.sync("k1", true, true);
  assert.equal(sampler.calls.length, 2);
  sampler.calls[1].onDone(red);
  assertVarsMatch(root, red);

  // Sampler returning null clears existing palette vars.
  theme.sync("k2", true, true);
  assert.equal(sampler.calls.length, 3);
  sampler.calls[2].onDone(null);
  assertVarsCleared(root);

  // Special characters in key are URL-encoded.
  theme.sync("a/b?c#d e", true, true);
  assert.equal(sampler.calls.length, 4);
  assert.equal(sampler.calls[3].url, "/art/a%2Fb%3Fc%23d%20e");
});
