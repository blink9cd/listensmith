// Status: the relay's `/status` answer, each listensmith piece's own
// `status --json` as the Monitor reads it, checked, and drawn as each
// piece's name, its verdict, and its rows exactly as given (the plan's
// approved default), in the answer's order.
import { isRecord } from "./checks.js";
import { element } from "./panes.js";

/**
 * One piece as drawn.
 * @typedef {object} StatusPiece
 * @property {string} name  the Monitor's display name
 * @property {string} verdict  `healthy`, `needs attention`, or `cannot judge`
 * @property {[string, string][]} rows  each label and value, as given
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
 * One piece: its name, its verdict, and its rows when it has any.
 * @param {Document} doc
 * @param {StatusPiece} piece
 * @returns {HTMLElement}
 */
function pieceBlock(doc, piece) {
  const block = element(doc, "li", "status-piece");
  const known = /** @type {Record<string, string>} */ (VERDICT_CLASS);
  const marked = known[piece.verdict] ?? UNKNOWN_CLASS;
  block.append(
    element(doc, "h2", "status-name", piece.name),
    element(doc, "p", `status-verdict ${marked}`, piece.verdict),
  );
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
 * @returns {HTMLElement}
 */
export function statusPanel(doc, status) {
  const panel = element(doc, "section", "status-panel");
  panel.setAttribute("aria-label", "Status");
  const pieces = status?.pieces ?? [];
  if (pieces.length === 0) {
    panel.append(element(doc, "p", "status-empty", EMPTY_TEXT));
    return panel;
  }
  const list = element(doc, "ul", "status-pieces");
  list.append(...pieces.map((piece) => pieceBlock(doc, piece)));
  panel.append(list);
  return panel;
}
