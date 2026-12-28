// Status: the relay's `/status` answer, each listensmith piece's own
// `status --json` as the Monitor reads it, checked, and drawn as each
// piece's name, its verdict, and its rows exactly as given (the plan's
// approved default), in the answer's order. A piece that is only slow keeps
// its last answer, with a quiet note of when it came: slow is not broken.
import { isCount, isRecord, textOrNull } from "./checks.js";
import { element } from "./panes.js";
import { whenText } from "./when.js";

/**
 * What a slow piece says of its last answer. The relay has already kept that
 * answer's verdict and rows, or set the verdict to `waiting` or, once
 * overdue, `needs attention`.
 * @typedef {object} Slow
 * @property {number | null} asOf  when it came, epoch seconds; null for none
 * @property {string | null} verdict  the verdict it gave
 * @property {number | null} overdueHours  null until it is overdue
 */

/**
 * One piece as drawn.
 * @typedef {object} StatusPiece
 * @property {string} name  the Monitor's display name
 * @property {string} verdict  `healthy`, `needs attention`, `cannot judge`,
 *   or `waiting`
 * @property {[string, string][]} rows  each label and value, as given
 * @property {Slow | null} slow  null when it answered in time, and from a
 *   relay older than this field
 */

/** @typedef {{pieces: StatusPiece[]}} StatusInfo */

/** The only `/status` answer format this page reads. */
const STATUS_FORMAT = 1;

/** Each known verdict's class; any other verdict reads as unknown. */
const VERDICT_CLASS = Object.freeze({
  healthy: "verdict-healthy",
  "needs attention": "verdict-attention",
});
const UNKNOWN_CLASS = "verdict-unknown";

/** Shown before any piece has reported. */
const EMPTY_TEXT = "No status yet";

/** The furthest moment from the epoch a Date holds, in seconds. */
const MAX_DATE_SECONDS = 8.64e12;

/**
 * A row as a label and its value, or null when it is not a pair of a text
 * label and a text or number value.
 * @param {unknown} row
 * @returns {[string, string] | null}
 */
function parseRow(row) {
  if (!Array.isArray(row) || row.length !== 2 || typeof row[0] !== "string") {
    return null;
  }
  const value = row[1];
  if (typeof value !== "string" && typeof value !== "number") {
    return null;
  }
  return [row[0], String(value)];
}

/**
 * What a slow piece says of its last answer, each malformed part null, or
 * null when `value` is no such record.
 * @param {unknown} value
 * @returns {Slow | null}
 */
function parseSlow(value) {
  if (!isRecord(value)) {
    return null;
  }
  const { as_of: asOf, overdue_hours: overdueHours } = value;
  return {
    asOf: isCount(asOf) && asOf <= MAX_DATE_SECONDS ? asOf : null,
    verdict: textOrNull(value.verdict),
    overdueHours: isCount(overdueHours) ? overdueHours : null,
  };
}

/**
 * A piece as drawn, or null when it lacks a text name or verdict or a list
 * of rows; a malformed row is skipped.
 * @param {unknown} piece
 * @returns {StatusPiece | null}
 */
function parsePiece(piece) {
  if (!isRecord(piece)) {
    return null;
  }
  const { name, verdict, rows } = piece;
  if (typeof name !== "string" || typeof verdict !== "string") {
    return null;
  }
  const kept = Array.isArray(rows) ? rows.map(parseRow) : [];
  return {
    name,
    verdict,
    rows: /** @type {[string, string][]} */ (kept.filter(Boolean)),
    slow: parseSlow(piece.slow),
  };
}

/**
 * The answer as StatusInfo, or null when it is not one; a malformed piece
 * is skipped, the rest kept in order.
 * @param {unknown} json
 * @returns {StatusInfo | null}
 */
export function parseStatus(json) {
  if (!isRecord(json) || json.format !== STATUS_FORMAT) {
    return null;
  }
  if (!Array.isArray(json.pieces)) {
    return null;
  }
  const pieces = json.pieces.map(parsePiece).filter(Boolean);
  return { pieces: /** @type {StatusPiece[]} */ (pieces) };
}

/**
 * A slow piece's note, close to the Monitor's words. An overdue one also names the
 * verdict it last gave, since its own now says only that it needs attention.
 * @param {Slow} slow
 * @param {number} nowMs  the device's clock, epoch milliseconds
 * @returns {string}
 */
function slowNote(slow, nowMs) {
  const time = slow.asOf === null ? null : whenText(slow.asOf, nowMs);
  if (slow.overdueHours === null) {
    return time === null
      ? "slow to answer, and it has not answered yet"
      : `slow to answer, so this is its last answer, as of ${time}`;
  }
  const overdue = `no answer for ${slow.overdueHours} h`;
  if (time === null) {
    return `${overdue}; it has not answered since the relay started`;
  }
  const verdict = slow.verdict === null ? "" : `: ${slow.verdict}`;
  return `${overdue}; its last answer is from ${time}${verdict}`;
}

/**
 * One piece: its name, its verdict, its note when it is slow, and its rows
 * when it has any.
 * @param {Document} doc
 * @param {StatusPiece} piece
 * @param {number} nowMs
 * @returns {HTMLElement}
 */
function pieceBlock(doc, piece, nowMs) {
  const block = element(doc, "li", "status-piece");
  const known = /** @type {Record<string, string>} */ (VERDICT_CLASS);
  const marked = known[piece.verdict] ?? UNKNOWN_CLASS;
  block.append(
    element(doc, "h2", "status-name", piece.name),
    element(doc, "p", `status-verdict ${marked}`, piece.verdict),
  );
  if (piece.slow !== null) {
    const note = slowNote(piece.slow, nowMs);
    block.append(element(doc, "p", "status-slow", note));
  }
  if (piece.rows.length > 0) {
    const rows = element(doc, "dl", "status-rows");
    for (const [label, value] of piece.rows) {
      rows.append(element(doc, "dt", "", label), element(doc, "dd", "", value));
    }
    block.append(rows);
  }
  return block;
}

/**
 * The Status view: a block per piece, or a line saying none has reported
 * (no answer yet, or an answer gathered before any piece reported).
 * @param {Document} doc
 * @param {StatusInfo | undefined} status
 * @param {number} nowMs  the device's clock, epoch milliseconds
 * @returns {HTMLElement}
 */
export function statusPanel(doc, status, nowMs) {
  const panel = element(doc, "section", "status-panel");
  panel.setAttribute("aria-label", "Status");
  const pieces = status?.pieces ?? [];
  if (pieces.length === 0) {
    panel.append(element(doc, "p", "status-empty", EMPTY_TEXT));
    return panel;
  }
  const list = element(doc, "ul", "status-pieces");
  list.append(...pieces.map((piece) => pieceBlock(doc, piece, nowMs)));
  panel.append(list);
  return panel;
}
