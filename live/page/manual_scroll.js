// Manual scrolling of the lyrics: a pointer drag or a wheel adds an offset to
// the lyrics' shift. While manual, the automatic shift is frozen at its value
// when the input began, and SNAP_BACK_MS after the last input the offset
// clears, so the stylesheet's transition glides the text back to the current
// line. A press alone is not input: a drag begins only once the pointer has
// moved DRAG_SLOP_PX, so a tap never freezes the lyrics. Pure: every
// function takes the clock as an argument and returns a new state;
// lyrics_pane.js wires the listeners and the snap-back timer.

/** How long after the last input the lyrics glide back to the current line. */
export const SNAP_BACK_MS = 4000;

/** How far a pressed pointer must move before it drags rather than taps. */
export const DRAG_SLOP_PX = 6;

// A wheel in line mode (Firefox's default for a mouse) reports lines, not
// pixels; this is roughly one lyric line at the page's type sizes.
const WHEEL_LINE_PX = 40;
const DOM_DELTA_LINE = 1;
const DOM_DELTA_PAGE = 2;

/**
 * @typedef {object} Manual
 * @property {number | null} frozen  the automatic shift when input began; null when not manual
 * @property {number} offset  added to `frozen`, in pixels
 * @property {number} lastInputMs
 * @property {number | null} dragY  the pointer's last y while it is down, else null
 * @property {boolean} dragging  the pressed pointer has moved past the slop
 */

/** @typedef {{min: number, max: number}} Bounds */

/** Not manual: the automatic shift applies. @type {Readonly<Manual>} */
export const NOT_MANUAL = Object.freeze({
  frozen: null,
  offset: 0,
  lastInputMs: 0,
  dragY: null,
  dragging: false,
});

/**
 * The shifts that keep the text crossing the anchor line, so it can never be
 * dragged wholly out of the pane: its top no lower than the anchor, its
 * bottom no higher. Both in the pane's own pixels.
 * @param {number} anchorY  the anchor's distance from the pane's top
 * @param {number} contentHeight  the moving text's height
 * @returns {Bounds}
 */
export function shiftBounds(anchorY, contentHeight) {
  return { min: anchorY - contentHeight, max: anchorY };
}

/**
 * The shift to draw: the automatic one, or the frozen one plus the offset.
 * @param {Manual} manual
 * @param {number} autoShift
 * @returns {number}
 */
export function shiftFor(manual, autoShift) {
  return manual.frozen === null ? autoShift : manual.frozen + manual.offset;
}

/**
 * `manual` moved by `delta` pixels from `frozen`, clamped to `bounds`.
 * @param {Manual} manual
 * @param {number} frozen
 * @param {number} delta
 * @param {Bounds} bounds
 * @param {number} nowMs
 * @returns {Manual}
 */
function moved(manual, frozen, delta, bounds, nowMs) {
  const wanted = frozen + manual.offset + delta;
  const total = Math.min(Math.max(wanted, bounds.min), bounds.max);
  return { ...manual, frozen, offset: total - frozen, lastInputMs: nowMs };
}

/**
 * A pointer pressed at `y`. Nothing freezes yet: that waits for a drag.
 * @param {Manual} manual
 * @param {number} y
 * @returns {Manual}
 */
export function pressAt(manual, y) {
  return { ...manual, dragY: y, dragging: false };
}

/**
 * The pressed pointer moved to `y`; ignored when none is pressed, and within
 * DRAG_SLOP_PX of the press. Past it the drag begins, freezing the shift,
 * and the text follows the pointer from where it was pressed.
 * @param {Manual} manual
 * @param {number} autoShift
 * @param {number} y
 * @param {Bounds} bounds
 * @param {number} nowMs
 * @returns {Manual}
 */
export function dragTo(manual, autoShift, y, bounds, nowMs) {
  if (manual.dragY === null) {
    return manual;
  }
  const delta = y - manual.dragY;
  if (!manual.dragging && Math.abs(delta) < DRAG_SLOP_PX) {
    return manual;
  }
  const frozen = manual.frozen ?? autoShift;
  const next = moved(manual, frozen, delta, bounds, nowMs);
  return { ...next, dragY: y, dragging: true };
}

/**
 * The pointer lifted (or its gesture was canceled); the snap-back wait starts.
 * @param {Manual} manual
 * @param {number} nowMs
 * @returns {Manual}
 */
export function release(manual, nowMs) {
  return { ...manual, dragY: null, dragging: false, lastInputMs: nowMs };
}

/**
 * A wheel turned by `deltaY` pixels: down moves the text up, as a page
 * scrolls.
 * @param {Manual} manual
 * @param {number} autoShift
 * @param {number} deltaY
 * @param {Bounds} bounds
 * @param {number} nowMs
 * @returns {Manual}
 */
export function wheel(manual, autoShift, deltaY, bounds, nowMs) {
  return moved(manual, manual.frozen ?? autoShift, -deltaY, bounds, nowMs);
}

/**
 * A wheel event's delta in pixels, by its `deltaMode`.
 * @param {number} deltaY
 * @param {number} deltaMode  0 pixels, 1 lines, 2 pages
 * @param {number} pageHeight  the pane's height, one page
 * @returns {number}
 */
export function wheelPixels(deltaY, deltaMode, pageHeight) {
  if (deltaMode === DOM_DELTA_LINE) {
    return deltaY * WHEEL_LINE_PX;
  }
  return deltaMode === DOM_DELTA_PAGE ? deltaY * pageHeight : deltaY;
}

/**
 * How long until the snap-back is due, never below zero; null when there is
 * nothing to wait for: not manual, or a pointer still down (its release
 * starts the wait).
 * @param {Manual} manual
 * @param {number} nowMs
 * @returns {number | null}
 */
export function snapBackIn(manual, nowMs) {
  if (manual.frozen === null || manual.dragY !== null) {
    return null;
  }
  return Math.max(0, SNAP_BACK_MS - (nowMs - manual.lastInputMs));
}

/**
 * Not manual once SNAP_BACK_MS have passed since the last input with the
 * pointer up; otherwise unchanged.
 * @param {Manual} manual
 * @param {number} nowMs
 * @returns {Manual}
 */
export function settle(manual, nowMs) {
  return snapBackIn(manual, nowMs) === 0 ? NOT_MANUAL : manual;
}
