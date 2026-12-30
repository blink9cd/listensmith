// MV3 module service worker that serializes YouTube Music playback snapshots,
// drives the pure playback engine, delivers playing_now updates to relay, and
// queues/drains single listens to store.

import {
  isValidDevice,
  isValidDeviceType,
  isValidPort,
  isValidToken,
  relayBaseUrl,
} from "./src/config.js";
import {
  initialState,
  stepDisable,
  stepSnapshot,
  stepTabClosed,
} from "./src/engine.js";
import { enqueue } from "./src/queue.js";
import { buildPlayingNow, buildSingle } from "./src/records.js";
import { normalizeSnapshot } from "./src/snapshot.js";
import {
  bumpBackoffEpoch,
  createDrainQueue,
  createLockedNowPlayingSender,
  handleTestConnection,
} from "./worker_ops.js";
import {
  SESSION_KEY_ENGINE,
  SESSION_KEY_TRACK_STATE,
  ensureDrainAlarm,
  ensureStorageAccessLevel,
  getChrome,
  getClientMeta,
  isRecord,
  isTrustedExtensionSender,
  isYoutubeMusicTabSender,
  loadConfig,
  loadQueue,
  loadSession,
  nowSeconds,
  saveConfigToStorage,
  saveQueue,
  saveSession,
} from "./worker_storage.js";

/**
 * @typedef {import("./src/config.js").AdapterConfig} AdapterConfig
 * @typedef {import("./src/engine.js").EngineAction} EngineAction
 * @typedef {import("./src/engine.js").EngineState} EngineState
 * @typedef {import("./src/queue.js").QueueState} QueueState
 * @typedef {import("./src/snapshot.js").PlaybackState} PlaybackState
 * @typedef {import("./worker_storage.js").ChromeMessageSender} ChromeMessageSender
 */

const DRAIN_ALARM_NAME = "listensmith-drain-queue";
const DRAIN_PERIOD_MINUTES = 1;

/** @type {Promise<void>} */
let storageAccessReady = Promise.resolve();

/** @type {Promise<void>} */
let mutexTail = Promise.resolve();

/**
 * Serialize state-mutating work through a single async mutex chain so
 * concurrent events never race chrome.storage.session or chrome.storage.local.
 * @template T
 * @param {() => Promise<T>} task
 * @returns {Promise<T>}
 */
function withLock(task) {
  const next = mutexTail.then(task, task);
  mutexTail = next.then(
    () => undefined,
    () => undefined,
  );
  return next;
}

const drainQueue = createDrainQueue(withLock);
const nowPlayingSender = createLockedNowPlayingSender(withLock);

/**
 * Execute engine output actions: enqueue `single` listens and deliver coalesced
 * `playing_now` payloads to relay. Caller must hold the worker mutex and call
 * `drainQueue` outside the lock when this returns true.
 * @param {EngineAction[]} actions
 * @param {AdapterConfig} config
 * @returns {Promise<boolean>}
 */
async function applyEngineActions(actions, config) {
  if (actions.length === 0) {
    return false;
  }
  const meta = {
    ...getClientMeta(),
    device: config.device,
    deviceType: config.deviceType,
  };
  /** @type {QueueState | null} */
  let queue = null;
  let enqueued = false;

  for (const action of actions) {
    if (action.kind === "single") {
      const record = buildSingle(action.play, meta);
      queue = enqueue(queue ?? (await loadQueue()), record);
      enqueued = true;
    } else if (action.kind === "playing_now") {
      const record = buildPlayingNow(action, meta);
      void nowPlayingSender
        .send(relayBaseUrl(config), config.token, record)
        .catch(() => {});
    }
  }

  if (enqueued && queue !== null) {
    await saveQueue(queue);
    return config.enabled && config.token !== "";
  }
  return false;
}

/**
 * Derive the current track state string after an engine step.
 * @param {EngineState} state
 * @param {EngineAction[]} actions
 * @returns {PlaybackState | null}
 */
function deriveCurrentTrackState(state, actions) {
  if (state.openPlay === null) {
    return null;
  }
  for (let i = actions.length - 1; i >= 0; i -= 1) {
    const action = actions[i];
    if (action.kind === "playing_now") {
      return action.state;
    }
  }
  return state.openPlay.pausedAt !== null ? "paused" : "playing";
}

/**
 * Handle a playback snapshot forwarded from content.js.
 * @param {Record<string, unknown>} message
 * @param {ChromeMessageSender} sender
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleSnapshot(message, sender) {
  const outcome = await withLock(async () => {
    const config = await loadConfig();
    if (!config.enabled || config.token === "") {
      return { response: { ok: true, ignored: true }, shouldDrain: false };
    }
    const tabId = sender.tab?.id;
    const normalized = normalizeSnapshot({ ...message, tabId });
    if (normalized === null) {
      return {
        response: { ok: false, error: "Invalid snapshot payload" },
        shouldDrain: false,
      };
    }
    const session = await loadSession();
    const step = stepSnapshot(session.engineState, normalized, {
      newUuid: () => crypto.randomUUID(),
    });
    const lastTrackState = deriveCurrentTrackState(step.state, step.actions);
    await saveSession({
      [SESSION_KEY_ENGINE]: step.state,
      [SESSION_KEY_TRACK_STATE]: lastTrackState,
    });
    const shouldDrain = await applyEngineActions(step.actions, config);
    return { response: { ok: true }, shouldDrain, now: normalized.now };
  });
  if (outcome.shouldDrain && outcome.now !== undefined) {
    await drainQueue(outcome.now);
  }
  return outcome.response;
}

/**
 * Handle popup status queries without exposing the raw token.
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleGetStatus() {
  return withLock(async () => {
    const [config, queue, session] = await Promise.all([
      loadConfig(),
      loadQueue(),
      loadSession(),
    ]);
    const openPlay = session.engineState.openPlay;
    const currentTrack =
      openPlay !== null
        ? {
            title: openPlay.title,
            artist: openPlay.artist,
            album: openPlay.album,
            state:
              session.lastTrackState ??
              (openPlay.pausedAt !== null ? "paused" : "playing"),
          }
        : null;
    return {
      ok: true,
      enabled: config.enabled,
      hasToken: config.token !== "",
      storePort: config.storePort,
      relayPort: config.relayPort,
      storeStatus: session.storeStatus,
      relayStatus: session.relayStatus,
      pendingCount: queue.pending.length,
      refusedCount: queue.refused.length,
      currentTrack,
    };
  });
}

/**
 * Handle options page config reads.
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleGetConfig() {
  return withLock(async () => ({ ok: true, config: await loadConfig() }));
}

/**
 * Validate and persist updated configuration from the options page.
 * @param {Record<string, unknown>} message
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleSaveConfig(message) {
  const outcome = await withLock(async () => {
    const current = await loadConfig();
    const rawToken =
      typeof message.token === "string" ? message.token.trim() : "";
    if (rawToken !== "" && !isValidToken(rawToken)) {
      return {
        response: {
          ok: false,
          error: "Token must be empty or a 64-character lowercase hex string.",
        },
        shouldDrain: false,
      };
    }
    const storePort = Number(message.storePort);
    if (!isValidPort(storePort)) {
      return {
        response: {
          ok: false,
          error: "Store port must be an integer between 1 and 65535.",
        },
        shouldDrain: false,
      };
    }
    const relayPort = Number(message.relayPort);
    if (!isValidPort(relayPort)) {
      return {
        response: {
          ok: false,
          error: "Relay port must be an integer between 1 and 65535.",
        },
        shouldDrain: false,
      };
    }
    const rawDevice =
      typeof message.device === "string" ? message.device.trim() : "";
    if (rawDevice !== "" && !isValidDevice(rawDevice)) {
      return {
        response: {
          ok: false,
          error:
            "Device label must be 64 characters or fewer without line breaks.",
        },
        shouldDrain: false,
      };
    }
    const rawDeviceType =
      typeof message.deviceType === "string" ? message.deviceType.trim() : "";
    if (rawDeviceType !== "" && !isValidDeviceType(rawDeviceType)) {
      return {
        response: {
          ok: false,
          error:
            "Device type must be empty or one of desktop, laptop, phone, tablet, other.",
        },
        shouldDrain: false,
      };
    }
    const enabled =
      typeof message.enabled === "boolean" ? message.enabled : current.enabled;
    /** @type {AdapterConfig} */
    const nextConfig = {
      token: rawToken,
      storePort,
      relayPort,
      enabled,
      device: rawDevice,
      deviceType: rawDeviceType,
    };
    await storageAccessReady;
    await saveConfigToStorage(nextConfig);
    if (current.token !== "" && nextConfig.token === "") {
      const session = await loadSession();
      const step = stepDisable(session.engineState, nowSeconds());
      await applyEngineActions(step.actions, current);
      await saveSession({
        [SESSION_KEY_ENGINE]: initialState(),
        [SESSION_KEY_TRACK_STATE]: null,
      });
    }
    if (
      nextConfig.token !== current.token ||
      nextConfig.storePort !== current.storePort
    ) {
      bumpBackoffEpoch();
      const queue = await loadQueue();
      if (queue.backoffIndex !== 0 || queue.nextRetryAt !== null) {
        await saveQueue({ ...queue, backoffIndex: 0, nextRetryAt: null });
      }
    }
    return {
      response: { ok: true, config: nextConfig },
      shouldDrain: nextConfig.enabled && nextConfig.token !== "",
    };
  });
  if (outcome.shouldDrain) {
    await drainQueue(nowSeconds());
  }
  return outcome.response;
}

/**
 * Toggle playback reporting on or off. Disabling closes any open play, posts
 * "stopped" to relay immediately, queues any play > 2.0s, and pauses draining.
 * Re-enabling triggers an immediate queue drain.
 * @param {Record<string, unknown>} message
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleSetEnabled(message) {
  const outcome = await withLock(async () => {
    const enabled = Boolean(message.enabled);
    const current = await loadConfig();
    /** @type {AdapterConfig} */
    const nextConfig = { ...current, enabled };
    await saveConfigToStorage(nextConfig);

    if (!enabled) {
      const session = await loadSession();
      const now = nowSeconds();
      const step = stepDisable(session.engineState, now);
      await saveSession({
        [SESSION_KEY_ENGINE]: step.state,
        [SESSION_KEY_TRACK_STATE]: null,
      });
      if (current.token !== "") {
        await applyEngineActions(step.actions, nextConfig);
      }
      return { response: { ok: true, enabled }, shouldDrain: false };
    }
    return {
      response: { ok: true, enabled },
      shouldDrain: nextConfig.token !== "",
    };
  });
  if (outcome.shouldDrain) {
    await drainQueue(nowSeconds());
  }
  return outcome.response;
}

/**
 * Route an incoming runtime message after enforcing MV3 sender boundaries.
 * @param {unknown} message
 * @param {ChromeMessageSender} sender
 * @returns {Promise<Record<string, unknown>>}
 */
async function handleMessage(message, sender) {
  if (!isRecord(message) || typeof message.type !== "string") {
    return { ok: false, error: "Malformed message" };
  }
  if (message.type === "snapshot") {
    if (!isYoutubeMusicTabSender(sender)) {
      return { ok: false, error: "Unauthorized sender" };
    }
    return handleSnapshot(message, sender);
  }
  if (!isTrustedExtensionSender(sender)) {
    return { ok: false, error: "Unauthorized sender" };
  }
  switch (message.type) {
    case "getStatus":
      return handleGetStatus();
    case "getConfig":
      return handleGetConfig();
    case "saveConfig":
      return handleSaveConfig(message);
    case "setEnabled":
      return handleSetEnabled(message);
    case "testConnection":
      return handleTestConnection(message, withLock);
    default:
      return { ok: false, error: `Unknown message type: ${message.type}` };
  }
}

/**
 * Close any open play associated with a closed YouTube Music tab and drain if
 * a single listen was enqueued.
 * @param {number} tabId
 * @returns {Promise<void>}
 */
async function handleTabRemoved(tabId) {
  const outcome = await withLock(async () => {
    const config = await loadConfig();
    const session = await loadSession();
    const now = nowSeconds();
    const step = stepTabClosed(session.engineState, tabId, now);
    if (step.actions.length === 0 && step.state === session.engineState) {
      return { shouldDrain: false, now };
    }
    await saveSession({
      [SESSION_KEY_ENGINE]: step.state,
      [SESSION_KEY_TRACK_STATE]: null,
    });
    const shouldDrain =
      config.token !== ""
        ? await applyEngineActions(step.actions, config)
        : false;
    return { shouldDrain, now };
  });
  if (outcome.shouldDrain) {
    await drainQueue(outcome.now);
  }
}

/** Initialize MV3 storage access restrictions and the periodic drain alarm. */
async function initWorker() {
  storageAccessReady = ensureStorageAccessLevel();
  await storageAccessReady;
  try {
    await ensureDrainAlarm(DRAIN_ALARM_NAME, DRAIN_PERIOD_MINUTES);
  } catch {
    // Ignore transient alarm registration errors during worker startup.
  }
}

const chromeApi = getChrome();

chromeApi.runtime.onInstalled.addListener(() => {
  void initWorker();
});

chromeApi.runtime.onStartup.addListener(() => {
  void initWorker();
});

chromeApi.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== DRAIN_ALARM_NAME) {
    return;
  }
  void drainQueue(nowSeconds()).catch(() => {});
});

chromeApi.tabs.onRemoved.addListener((tabId) => {
  void handleTabRemoved(tabId).catch(() => {});
});

chromeApi.runtime.onMessage.addListener((message, sender, sendResponse) => {
  handleMessage(message, sender).then(
    (response) => sendResponse(response),
    (error) => {
      const text = error instanceof Error ? error.message : String(error);
      sendResponse({ ok: false, error: text });
    },
  );
  return true;
});

void initWorker();
