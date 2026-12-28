// Drag-to-scrub progress bar with a floating timestamp pill.
// Pointer drags on `.time-bar` preview the target position via `--scrub-frac`
// and `.time-scrub-pill` without sending network commands until `pointerup`.
import { formatClock } from "./clock.js";
import { element } from "./panes.js";

/** @typedef {{ track?: { duration_seconds?: number } }} ScrubView */
/**
 * Active pointer scrub state for one `.time-bar` drag gesture.
 * @typedef {{
 *   bar: HTMLElement,
 *   pill: HTMLElement,
 *   pointerId: number,
 *   duration: number,
 *   lastFrac: number,
 * }} ActiveScrub
 */

/**
 * Compute a clamped 0..1 fraction from `clientX` inside `rect`,
 * or `null` when `rect.width` is not positive.
 * @param {number} clientX
 * @param {{ left: number, width: number }} rect
 * @returns {number | null}
 */
export function scrubFraction(clientX, rect) {
  if (!(rect.width > 0)) {
    return null;
  }
  return Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
}

/**
 * Closest `.time-bar` ancestor of `target`, or `null` for non-element targets.
 * @param {EventTarget | null} target
 * @returns {HTMLElement | null}
 */
function closestBar(target) {
  const el = /** @type {HTMLElement | null} */ (target);
  return el && typeof el.closest === "function"
    ? el.closest(".time-bar")
    : null;
}

/**
 * Write `--scrub-frac` via CSSOM and update the floating pill's clock text.
 * @param {HTMLElement} bar
 * @param {HTMLElement} pill
 * @param {number} frac
 * @param {number} duration
 */
function applyScrub(bar, pill, frac, duration) {
  bar.style.setProperty("--scrub-frac", String(frac));
  pill.textContent = formatClock(frac * duration);
}

/**
 * Wire delegated pointer-drag scrubbing on `.time-bar` under `root`.
 * Calls `onSeek` once on `pointerup` with the final clamped position in seconds,
 * cleans up without seeking on `pointercancel`, `lostpointercapture`, or `Escape`,
 * and tracks a trailing `click` via `consumeClick()` so click-to-seek does not
 * double-seek.
 * @param {HTMLElement} root
 * @param {() => ScrubView} getView
 * @param {(seconds: number) => void} onSeek
 * @returns {{ detach: () => void, consumeClick: () => boolean }}
 */
export function attachScrub(root, getView, onSeek) {
  const doc = root.ownerDocument;
  /** @type {ActiveScrub | null} */
  let active = null;
  let suppressClick = false;

  const clearActive = () => {
    if (!active) {
      return;
    }
    active.bar.classList.remove("is-scrubbing");
    active.bar.style.removeProperty("--scrub-frac");
    active.pill.remove();
    active = null;
  };

  /** @param {PointerEvent} event */
  const onPointerDown = (event) => {
    if (active && !active.bar.isConnected) {
      clearActive();
    }
    if (active !== null || event.button !== 0) {
      return;
    }
    const bar = closestBar(event.target);
    if (!bar) {
      return;
    }
    const duration = getView().track?.duration_seconds;
    if (typeof duration !== "number" || !(duration > 0)) {
      return;
    }
    const frac = scrubFraction(event.clientX, bar.getBoundingClientRect());
    if (frac === null) {
      return;
    }
    event.preventDefault();
    suppressClick = false;
    const pill = element(bar.ownerDocument, "span", "time-scrub-pill");
    bar.append(pill);
    bar.classList.add("is-scrubbing");
    applyScrub(bar, pill, frac, duration);
    bar.setPointerCapture?.(event.pointerId);
    active = {
      bar,
      pill,
      pointerId: event.pointerId,
      duration,
      lastFrac: frac,
    };
  };

  /** @param {PointerEvent} event */
  const onPointerMove = (event) => {
    if (!active || event.pointerId !== active.pointerId) {
      return;
    }
    const frac = scrubFraction(
      event.clientX,
      active.bar.getBoundingClientRect(),
    );
    if (frac === null) {
      return;
    }
    active.lastFrac = frac;
    applyScrub(active.bar, active.pill, frac, active.duration);
  };

  /** @param {PointerEvent} event */
  const onPointerUp = (event) => {
    if (!active || event.pointerId !== active.pointerId) {
      return;
    }
    const frac =
      scrubFraction(event.clientX, active.bar.getBoundingClientRect()) ??
      active.lastFrac;
    const secs = Math.round(frac * active.duration * 100) / 100;
    clearActive();
    suppressClick = true;
    onSeek(secs);
  };

  /** @param {PointerEvent} event */
  const onPointerCancel = (event) => {
    if (!active || event.pointerId !== active.pointerId) {
      return;
    }
    clearActive();
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    if (!active || event.key !== "Escape") {
      return;
    }
    const { bar, pointerId } = active;
    clearActive();
    suppressClick = false;
    bar.releasePointerCapture?.(pointerId);
  };

  root.addEventListener("pointerdown", onPointerDown);
  root.addEventListener("pointermove", onPointerMove);
  root.addEventListener("pointerup", onPointerUp);
  root.addEventListener("pointercancel", onPointerCancel);
  root.addEventListener("lostpointercapture", onPointerCancel);
  doc.addEventListener("keydown", onKeyDown);

  return {
    detach: () => {
      clearActive();
      root.removeEventListener("pointerdown", onPointerDown);
      root.removeEventListener("pointermove", onPointerMove);
      root.removeEventListener("pointerup", onPointerUp);
      root.removeEventListener("pointercancel", onPointerCancel);
      root.removeEventListener("lostpointercapture", onPointerCancel);
      doc.removeEventListener("keydown", onKeyDown);
    },
    consumeClick: () => {
      if (!suppressClick) {
        return false;
      }
      suppressClick = false;
      return true;
    },
  };
}
