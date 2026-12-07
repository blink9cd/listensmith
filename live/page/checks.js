// Field checks for the relay's JSON answers, which arrive from the network:
// round two's parsers (album.js, song.js, facts.js, status.js) read every
// field through these, so a malformed one reads as missing, never as a
// value of the wrong type.

/**
 * Whether `value` is a plain object, not null and not a list.
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
export function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Whether `value` is a whole number, zero or more: a count, or epoch seconds.
 * @param {unknown} value
 * @returns {value is number}
 */
export function isCount(value) {
  return Number.isInteger(value) && /** @type {number} */ (value) >= 0;
}

/**
 * `value` when it is a non-empty string, else null.
 * @param {unknown} value
 * @returns {string | null}
 */
export function textOrNull(value) {
  return typeof value === "string" && value !== "" ? value : null;
}

/**
 * The non-empty strings in `value`, in order, or none when it is no list.
 * @param {unknown} value
 * @returns {string[]}
 */
export function textList(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item) => typeof item === "string" && item !== "");
}
