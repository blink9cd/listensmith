// Pure, JSON-serializable offline queue for `single` listen submissions with
// bounded pending/refused lists and escalating retry backoff.

/**
 * @typedef {object} RefusedEntry
 * @property {object} record
 * @property {number} status
 * @property {string} message
 *
 * @typedef {object} QueueState
 * @property {object[]} pending
 * @property {RefusedEntry[]} refused
 * @property {number} backoffIndex
 * @property {number | null} nextRetryAt
 *
 * @typedef {object} SendResult
 * @property {boolean} ok
 * @property {number} status
 * @property {boolean} terminal
 * @property {string} message
 *
 * @typedef {object} DrainResult
 * @property {QueueState} queue
 * @property {SendResult | null} lastStatus
 */

/** Maximum pending records retained (oldest dropped first). */
export const MAX_PENDING = 500;

/** Maximum refused records retained (oldest dropped first). */
export const MAX_REFUSED = 50;

/** Retry backoff schedule in seconds after consecutive transient failures. */
export const BACKOFF_SCHEDULE_S = Object.freeze([5, 15, 60, 300]);

/**
 * Return an empty QueueState with zero backoff.
 * @returns {QueueState}
 */
export function initialQueue() {
  return {
    pending: [],
    refused: [],
    backoffIndex: 0,
    nextRetryAt: null,
  };
}

/**
 * Append a listen record to the pending queue, dropping oldest entries past
 * MAX_PENDING.
 * @param {QueueState} q
 * @param {object} record
 * @returns {QueueState}
 */
export function enqueue(q, record) {
  const pending = [...q.pending, record].slice(-MAX_PENDING);
  return { ...q, pending };
}

/**
 * Drain pending records sequentially using `sendFn`.
 * - `result.ok` (200) removes the item and resets backoff.
 * - `result.terminal` (400/413) moves the item to `refused` (capped at
 *   MAX_REFUSED), resets backoff, and continues draining.
 * - Any other result (401/503/network error) stops the batch and advances the
 *   retry backoff schedule.
 * @param {QueueState} q
 * @param {number} now  current Unix timestamp in seconds
 * @param {(record: object) => Promise<SendResult>} sendFn
 * @returns {Promise<DrainResult>}
 */
export async function drain(q, now, sendFn) {
  if (q.pending.length === 0) {
    return { queue: q, lastStatus: null };
  }
  if (q.nextRetryAt !== null && now < q.nextRetryAt) {
    return { queue: q, lastStatus: null };
  }

  const pending = [...q.pending];
  let refused = [...q.refused];
  let backoffIndex = q.backoffIndex;
  /** @type {number | null} */
  let nextRetryAt = q.nextRetryAt;
  /** @type {SendResult | null} */
  let lastStatus = null;

  while (pending.length > 0) {
    const record = pending[0];
    const result = await sendFn(record);
    lastStatus = result;

    if (result.ok) {
      pending.shift();
      backoffIndex = 0;
      nextRetryAt = null;
      continue;
    }

    if (result.terminal) {
      pending.shift();
      refused = [
        ...refused,
        { record, status: result.status, message: result.message },
      ].slice(-MAX_REFUSED);
      backoffIndex = 0;
      nextRetryAt = null;
      continue;
    }

    const delay =
      BACKOFF_SCHEDULE_S[Math.min(backoffIndex, BACKOFF_SCHEDULE_S.length - 1)];
    nextRetryAt = now + delay;
    backoffIndex = Math.min(backoffIndex + 1, BACKOFF_SCHEDULE_S.length - 1);
    break;
  }

  return {
    queue: { pending, refused, backoffIndex, nextRetryAt },
    lastStatus,
  };
}
