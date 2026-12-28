// Adaptive album-art theme controller: deduplicates per-key art sampling,
// guards against stale out-of-order loads, and clears CSS custom properties
// when disabled or when artwork is absent.
import { applyPaletteVars, extractPalette } from "./palette.js";

/**
 * Callback that fetches and samples RGBA pixels from a same-origin art URL,
 * invoking `onDone` with the pixel buffer or `null` on failure.
 * @typedef {(url: string, onDone: (pixels: Uint8ClampedArray | null) => void) => void} PixelSampler
 */

/**
 * Create an adaptive art theme controller bound to `target`.
 * @param {HTMLElement} target
 * @param {PixelSampler} samplePixels
 * @returns {{ sync: (key: string, hasArt: boolean, enabled: boolean) => void }}
 */
export function createArtTheme(target, samplePixels) {
  let lastKey = "";
  let lastEnabled = false;
  let gen = 0;

  return {
    /**
     * Synchronize the theme with the current track key, art presence, and
     * adaptive-color preference.
     * @param {string} key
     * @param {boolean} hasArt
     * @param {boolean} enabled
     */
    sync(key, hasArt, enabled) {
      if (!enabled || !hasArt || !key) {
        if (lastEnabled) {
          gen += 1;
          lastKey = "";
          lastEnabled = false;
          applyPaletteVars(target, null);
        }
        return;
      }
      if (key === lastKey) {
        return;
      }
      lastKey = key;
      lastEnabled = true;
      gen += 1;
      const myGen = gen;
      samplePixels(`/art/${encodeURIComponent(key)}`, (pixels) => {
        if (myGen !== gen) {
          return;
        }
        applyPaletteVars(target, extractPalette(pixels));
      });
    },
  };
}
