// HTTP transport for ListenSmith store and relay loopback endpoints:
// listen submission, coalesced playing_now delivery, token validation, and
// relay health probing.

/**
 * @typedef {import("./queue.js").SendResult} SendResult
 *
 * @typedef {object} TransportOptions
 * @property {typeof fetch} [fetchImpl]
 * @property {number} [timeoutMs]
 *
 * @typedef {object} ValidateTokenResult
 * @property {boolean} ok
 * @property {boolean} valid
 * @property {number} status
 * @property {string} message
 *
 * @typedef {object} ProbeRelayResult
 * @property {boolean} ok
 * @property {number} status
 * @property {string} message
 *
 * @typedef {object} NowPlayingSender
 * @property {(baseUrl: string, token: string, payload: object) => Promise<void>} send
 */

import { SUBMISSION_CLIENT } from "./records.js";

/** Default per-request timeout in milliseconds for ListenSmith store calls. */
export const DEFAULT_STORE_TIMEOUT_MS = 5000;

/** Default per-request timeout in milliseconds for ListenSmith relay calls. */
export const DEFAULT_RELAY_TIMEOUT_MS = 2000;

/** Maximum response body size read into memory (bytes/chars). */
export const MAX_RESPONSE_BODY_BYTES = 8192;

const SUBMIT_PATH = "/1/submit-listens";
const VALIDATE_TOKEN_PATH = "/1/validate-token";
const RELAY_NOW_PATH = "/now";
const CLIENT_HEADER = "X-Listensmith-Client";

/**
 * Trim trailing slashes from a base URL before appending a path.
 * @param {string} baseUrl
 * @returns {string}
 */
function stripTrailingSlashes(baseUrl) {
  return baseUrl.replace(/\/+$/, "");
}

/**
 * Format an unknown thrown value into a concise message string.
 * @param {unknown} error
 * @returns {string}
 */
function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

/**
 * Parse a JSON object from text, returning null when the text is not a plain
 * JSON object.
 * @param {string} text
 * @returns {Record<string, unknown> | null}
 */
function parseJsonObject(text) {
  try {
    const parsed = JSON.parse(text);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      !Array.isArray(parsed)
    ) {
      return /** @type {Record<string, unknown>} */ (parsed);
    }
  } catch {
    // Non-JSON bodies fall back to plain text below.
  }
  return null;
}

/**
 * Read up to MAX_RESPONSE_BODY_BYTES from an HTTP response without unbounded
 * buffering, canceling the stream early when the cap is reached.
 * @param {Response} response
 * @returns {Promise<string>}
 */
async function readBoundedText(response) {
  if (response.body && typeof response.body.getReader === "function") {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let received = 0;
    let text = "";
    let truncated = false;
    try {
      while (received < MAX_RESPONSE_BODY_BYTES) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        const remaining = MAX_RESPONSE_BODY_BYTES - received;
        if (value.byteLength > remaining) {
          text += decoder.decode(value.subarray(0, remaining), {
            stream: true,
          });
          received = MAX_RESPONSE_BODY_BYTES;
          truncated = true;
          break;
        }
        text += decoder.decode(value, { stream: true });
        received += value.byteLength;
      }
      text += decoder.decode();
    } finally {
      if (truncated) {
        await reader.cancel().catch(() => {});
      }
      reader.releaseLock();
    }
    return text;
  }
  if (typeof response.text === "function") {
    return (await response.text()).slice(0, MAX_RESPONSE_BODY_BYTES);
  }
  return "";
}

/**
 * Extract a concise human-readable message from an HTTP response body.
 * @param {Response} response
 * @returns {Promise<{ body: Record<string, unknown> | null, message: string }>}
 */
async function readResponseBody(response) {
  const text = (await readBoundedText(response)).trim();
  const body = parseJsonObject(text);
  if (body !== null) {
    if (typeof body.error === "string" && body.error.length > 0) {
      return { body, message: body.error };
    }
    if (typeof body.message === "string" && body.message.length > 0) {
      return { body, message: body.message };
    }
  }
  return { body, message: text.length > 0 ? text : `HTTP ${response.status}` };
}

/**
 * POST a `single` or `playing_now` record to `/1/submit-listens`.
 * Classifies 200 as ok, 400/413 as terminal, and everything else (including
 * network/timeout errors) as transient.
 * @param {string} baseUrl
 * @param {string} token
 * @param {object} payload
 * @param {TransportOptions} [options]
 * @returns {Promise<SendResult>}
 */
export async function postListen(baseUrl, token, payload, options = {}) {
  const fetchImpl = options.fetchImpl ?? fetch;
  const timeoutMs = options.timeoutMs ?? DEFAULT_STORE_TIMEOUT_MS;
  const url = `${stripTrailingSlashes(baseUrl)}${SUBMIT_PATH}`;

  try {
    const response = await fetchImpl(url, {
      method: "POST",
      headers: {
        Authorization: `Token ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      redirect: "error",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status === 200) {
      return { ok: true, status: 200, terminal: false, message: "ok" };
    }
    const { message } = await readResponseBody(response);
    const terminal = response.status === 400 || response.status === 413;
    return { ok: false, status: response.status, terminal, message };
  } catch (error) {
    return {
      ok: false,
      status: 0,
      terminal: false,
      message: errorMessage(error),
    };
  }
}

/**
 * Create a coalescing `playing_now` sender with at most 1 in-flight POST and
 * 1 waiting slot. Newer payloads overwrite the waiting slot; transport errors
 * are dropped and never queued.
 * @param {TransportOptions} [options]
 * @returns {NowPlayingSender}
 */
export function createNowPlayingSender(options = {}) {
  const fetchImpl = options.fetchImpl ?? fetch;
  const timeoutMs = options.timeoutMs ?? DEFAULT_RELAY_TIMEOUT_MS;
  let inFlight = false;
  /** @type {{ baseUrl: string, token: string, payload: object } | null} */
  let waiting = null;
  /** @type {Promise<void> | null} */
  let drainPromise = null;

  async function pump() {
    inFlight = true;
    try {
      while (waiting !== null) {
        const next = waiting;
        waiting = null;
        await postListen(next.baseUrl, next.token, next.payload, {
          fetchImpl,
          timeoutMs,
        });
      }
    } finally {
      inFlight = false;
      drainPromise = null;
    }
  }

  /**
   * Schedule a `playing_now` payload for immediate or coalesced delivery.
   * @param {string} baseUrl
   * @param {string} token
   * @param {object} payload
   * @returns {Promise<void>}
   */
  function send(baseUrl, token, payload) {
    waiting = { baseUrl, token, payload };
    if (!inFlight) {
      drainPromise = pump();
    }
    return /** @type {Promise<void>} */ (drainPromise);
  }

  return { send };
}

/**
 * Validate a ListenSmith token via `GET /1/validate-token`.
 * @param {string} baseUrl
 * @param {string} token
 * @param {TransportOptions} [options]
 * @returns {Promise<ValidateTokenResult>}
 */
export async function validateToken(baseUrl, token, options = {}) {
  const fetchImpl = options.fetchImpl ?? fetch;
  const timeoutMs = options.timeoutMs ?? DEFAULT_STORE_TIMEOUT_MS;
  const url = `${stripTrailingSlashes(baseUrl)}${VALIDATE_TOKEN_PATH}`;

  try {
    const response = await fetchImpl(url, {
      method: "GET",
      headers: {
        Authorization: `Token ${token}`,
      },
      redirect: "error",
      signal: AbortSignal.timeout(timeoutMs),
    });
    const { body, message } = await readResponseBody(response);
    if (response.status === 200) {
      const valid = body !== null && body.valid === true;
      return { ok: true, valid, status: 200, message };
    }
    return { ok: false, valid: false, status: response.status, message };
  } catch (error) {
    return {
      ok: false,
      valid: false,
      status: 0,
      message: errorMessage(error),
    };
  }
}

/**
 * Probe ListenSmith relay reachability via `GET /now`.
 * @param {string} baseUrl
 * @param {TransportOptions} [options]
 * @returns {Promise<ProbeRelayResult>}
 */
export async function probeRelay(baseUrl, options = {}) {
  const fetchImpl = options.fetchImpl ?? fetch;
  const timeoutMs = options.timeoutMs ?? DEFAULT_RELAY_TIMEOUT_MS;
  const url = `${stripTrailingSlashes(baseUrl)}${RELAY_NOW_PATH}`;

  try {
    const response = await fetchImpl(url, {
      method: "GET",
      headers: {
        [CLIENT_HEADER]: SUBMISSION_CLIENT,
      },
      redirect: "error",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status === 200) {
      return { ok: true, status: 200, message: "ok" };
    }
    const { message } = await readResponseBody(response);
    return { ok: false, status: response.status, message };
  } catch (error) {
    return { ok: false, status: 0, message: errorMessage(error) };
  }
}
