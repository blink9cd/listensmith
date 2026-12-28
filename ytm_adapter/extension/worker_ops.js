// Network-facing worker operations (queue draining, relay status tracking,
// and Test Connection probing) extracted from extension/worker.js so each
// module stays well within the 500-line cap.

import {
  isValidPort,
  isValidToken,
  relayBaseUrl,
  storeBaseUrl,
} from "./src/config.js";
import { drain } from "./src/queue.js";
import {
  createNowPlayingSender,
  postListen,
  probeRelay,
  validateToken,
} from "./src/transport.js";
import {
  SESSION_KEY_RELAY_STATUS,
  SESSION_KEY_STORE_STATUS,
  loadConfig,
  loadQueue,
  nowSeconds,
  saveQueue,
  saveSession,
} from "./worker_storage.js";

/**
 * @typedef {import("./src/config.js").AdapterConfig} AdapterConfig
 * @typedef {import("./src/queue.js").DrainResult} DrainResult
 * @typedef {import("./src/queue.js").QueueState} QueueState
 * @typedef {<T>(task: () => Promise<T>) => Promise<T>} LockRunner
 */

/**
 * Wrap fetch for relay playing_now calls so passive relay status updates
 * whenever a delivery succeeds or fails.
 * @type {typeof fetch}
 */
async function trackedRelayFetch(input, init) {
  try {
    const response = await fetch(input, init);
    const ok = response.status === 200;
    void saveSession({
      [SESSION_KEY_RELAY_STATUS]: {
        ok,
        status: response.status,
        message: ok ? "ok" : `HTTP ${response.status}`,
        updatedAt: nowSeconds(),
      },
    }).catch(() => {});
    return response;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    void saveSession({
      [SESSION_KEY_RELAY_STATUS]: {
        ok: false,
        status: 0,
        message,
        updatedAt: nowSeconds(),
      },
    }).catch(() => {});
    throw error;
  }
}

export const nowPlayingSender = createNowPlayingSender({
  fetchImpl: trackedRelayFetch,
});

/**
 * Merge a completed drain result into the latest persisted queue, removing the
 * processed prefix while preserving any records appended concurrently during
 * network I/O.
 * @param {QueueState} current
 * @param {object[]} snapshotPending
 * @param {DrainResult} drained
 * @returns {QueueState}
 */
function mergeDrainedQueue(current, snapshotPending, drained) {
  const processedCount = snapshotPending.length - drained.queue.pending.length;
  const processedKeys = snapshotPending
    .slice(0, processedCount)
    .map((item) => JSON.stringify(item));
  const remaining = [...current.pending];
  for (const key of processedKeys) {
    if (remaining.length > 0 && JSON.stringify(remaining[0]) === key) {
      remaining.shift();
    }
  }
  return {
    pending: remaining,
    refused: drained.queue.refused,
    backoffIndex: drained.queue.backoffIndex,
    nextRetryAt: drained.queue.nextRetryAt,
  };
}

/**
 * Create a non-reentrant queue drainer that snapshots state under `withLock`,
 * performs store HTTP I/O outside the lock, and merges outcomes back under
 * `withLock`.
 * @param {LockRunner} withLock
 * @returns {(initialNow: number) => Promise<void>}
 */
export function createDrainQueue(withLock) {
  let draining = false;
  return async function drainQueue(initialNow) {
    if (draining) {
      return;
    }
    draining = true;
    let now = initialNow;
    try {
      while (true) {
        const snapshot = await withLock(async () => {
          const config = await loadConfig();
          if (!config.enabled || config.token === "") {
            return null;
          }
          const queue = await loadQueue();
          if (
            queue.pending.length === 0 ||
            (queue.nextRetryAt !== null && now < queue.nextRetryAt)
          ) {
            return null;
          }
          return { config, queue };
        });
        if (snapshot === null) {
          return;
        }

        const baseUrl = storeBaseUrl(snapshot.config);
        const result = await drain(snapshot.queue, now, (record) =>
          postListen(baseUrl, snapshot.config.token, record),
        );

        const shouldContinue = await withLock(async () => {
          const current = await loadQueue();
          const merged = mergeDrainedQueue(
            current,
            snapshot.queue.pending,
            result,
          );
          await saveQueue(merged);
          if (result.lastStatus !== null) {
            await saveSession({
              [SESSION_KEY_STORE_STATUS]: {
                ok: result.lastStatus.ok,
                status: result.lastStatus.status,
                message: result.lastStatus.message,
                updatedAt: nowSeconds(),
              },
            });
          }
          return merged.pending.length > 0 && merged.nextRetryAt === null;
        });
        if (!shouldContinue) {
          return;
        }
        now = nowSeconds();
      }
    } finally {
      draining = false;
    }
  };
}

/**
 * Build a session storage patch for passive store/relay status updates from a
 * Test Connection probe, skipping endpoints whose target differs from saved
 * configuration.
 * @param {{ ok: boolean, valid: boolean, status: number, message: string }} storeResult
 * @param {{ ok: boolean, status: number, message: string }} relayResult
 * @param {boolean} storeMatchesSaved
 * @param {boolean} relayMatchesSaved
 * @param {number} updatedAt
 * @returns {Record<string, unknown> | null}
 */
function buildProbeStatusPatch(
  storeResult,
  relayResult,
  storeMatchesSaved,
  relayMatchesSaved,
  updatedAt,
) {
  if (!storeMatchesSaved && !relayMatchesSaved) {
    return null;
  }
  /** @type {Record<string, unknown>} */
  const patch = {};
  if (storeMatchesSaved) {
    patch[SESSION_KEY_STORE_STATUS] = {
      ok: storeResult.ok && storeResult.valid,
      status: storeResult.status,
      message: storeResult.ok
        ? storeResult.valid
          ? "Token valid"
          : "Token invalid"
        : storeResult.message,
      updatedAt,
    };
  }
  if (relayMatchesSaved) {
    patch[SESSION_KEY_RELAY_STATUS] = {
      ok: relayResult.ok,
      status: relayResult.status,
      message: relayResult.message,
      updatedAt,
    };
  }
  return patch;
}

/**
 * Probe store (/1/validate-token) and relay (/now) independently for the
 * options page "Test connection" button.
 * @param {Record<string, unknown>} message
 * @param {LockRunner} withLock
 * @returns {Promise<Record<string, unknown>>}
 */
export async function handleTestConnection(message, withLock) {
  const saved = await withLock(() => loadConfig());
  const rawToken =
    typeof message.token === "string" ? message.token.trim() : saved.token;
  if (rawToken !== "" && !isValidToken(rawToken)) {
    return {
      ok: false,
      error: "Token must be empty or a 64-character lowercase hex string.",
    };
  }
  const storePort =
    message.storePort !== undefined
      ? Number(message.storePort)
      : saved.storePort;
  const relayPort =
    message.relayPort !== undefined
      ? Number(message.relayPort)
      : saved.relayPort;
  if (!isValidPort(storePort) || !isValidPort(relayPort)) {
    return {
      ok: false,
      error: "Store and relay ports must be integers between 1 and 65535.",
    };
  }
  /** @type {AdapterConfig} */
  const target = {
    ...saved,
    token: rawToken,
    storePort,
    relayPort,
  };
  const storeProbe =
    rawToken === ""
      ? Promise.resolve({
          ok: false,
          valid: false,
          status: 0,
          message: "Token is empty.",
        })
      : validateToken(storeBaseUrl(target), rawToken);
  const [storeResult, relayResult] = await Promise.all([
    storeProbe,
    probeRelay(relayBaseUrl(target)),
  ]);
  const patch = buildProbeStatusPatch(
    storeResult,
    relayResult,
    rawToken === saved.token && storePort === saved.storePort,
    relayPort === saved.relayPort,
    nowSeconds(),
  );
  if (patch !== null) {
    await withLock(() => saveSession(patch));
  }
  return { ok: true, store: storeResult, relay: relayResult };
}
