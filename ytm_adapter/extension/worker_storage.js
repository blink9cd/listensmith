// Chrome storage accessors, runtime normalization helpers, and browser
// metadata detection shared by extension/worker.js.

import { normalizeConfig } from "./src/config.js";
import { initialState } from "./src/engine.js";
import { initialQueue } from "./src/queue.js";

/**
 * @typedef {import("./src/config.js").AdapterConfig} AdapterConfig
 * @typedef {import("./src/engine.js").EngineState} EngineState
 * @typedef {import("./src/queue.js").QueueState} QueueState
 * @typedef {import("./src/records.js").ClientMeta} ClientMeta
 * @typedef {import("./src/snapshot.js").PlaybackState} PlaybackState
 *
 * @typedef {object} EndpointStatus
 * @property {boolean | null} ok
 * @property {number} status
 * @property {string} message
 * @property {number | null} updatedAt
 *
 * @typedef {object} SessionSnapshot
 * @property {EngineState} engineState
 * @property {EndpointStatus} storeStatus
 * @property {EndpointStatus} relayStatus
 * @property {PlaybackState | null} lastTrackState
 *
 * @typedef {object} ChromeStorageArea
 * @property {(keys: string | string[]) => Promise<Record<string, unknown>>} get
 * @property {(items: Record<string, unknown>) => Promise<void>} set
 * @property {(options: { accessLevel: string }) => Promise<void>} [setAccessLevel]
 *
 * @typedef {object} ChromeMessageSender
 * @property {string} [id]
 * @property {string} [url]
 * @property {string} [origin]
 * @property {{ id?: number }} [tab]
 *
 * @typedef {object} ChromeApi
 * @property {{ local: ChromeStorageArea, session: ChromeStorageArea }} storage
 * @property {{
 *   id: string,
 *   getManifest: () => { version: string },
 *   getURL: (path: string) => string,
 *   onInstalled: { addListener: (fn: () => void) => void },
 *   onStartup: { addListener: (fn: () => void) => void },
 *   onMessage: {
 *     addListener: (
 *       fn: (
 *         message: unknown,
 *         sender: ChromeMessageSender,
 *         sendResponse: (response: unknown) => void,
 *       ) => boolean,
 *     ) => void,
 *   },
 * }} runtime
 * @property {{
 *   get: (name: string) => Promise<{ name: string } | undefined>,
 *   create: (name: string, info: { periodInMinutes: number }) => void,
 *   onAlarm: { addListener: (fn: (alarm: { name: string }) => void) => void },
 * }} alarms
 * @property {{
 *   onRemoved: { addListener: (fn: (tabId: number) => void) => void },
 * }} tabs
 */

export const STORAGE_KEY_CONFIG = "config";
export const STORAGE_KEY_QUEUE = "queue";
export const SESSION_KEY_ENGINE = "engineState";
export const SESSION_KEY_STORE_STATUS = "storeStatus";
export const SESSION_KEY_RELAY_STATUS = "relayStatus";
export const SESSION_KEY_TRACK_STATE = "lastTrackState";
const YTM_ORIGIN_PREFIX = "https://music.youtube.com";

/** @type {ReadonlyArray<[string, string]>} */
const KNOWN_BRAND_MAP = [
  ["Google Chrome", "Chrome"],
  ["Microsoft Edge", "Edge"],
  ["Brave", "Brave"],
  ["Opera", "Opera"],
  ["Vivaldi", "Vivaldi"],
  ["Chromium", "Chromium"],
];

/**
 * Return the MV3 chrome global with typed storage, runtime, alarms, and tabs.
 * @returns {ChromeApi}
 */
export function getChrome() {
  const scope = /** @type {{ chrome: ChromeApi }} */ (
    /** @type {unknown} */ (globalThis)
  );
  return scope.chrome;
}

/**
 * Return the current Unix timestamp in seconds.
 * @returns {number}
 */
export function nowSeconds() {
  return Date.now() / 1000;
}

/**
 * Return whether a value is a plain non-array object.
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
export function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Normalize an untrusted EndpointStatus read from session storage.
 * @param {unknown} raw
 * @returns {EndpointStatus}
 */
function normalizeEndpointStatus(raw) {
  if (!isRecord(raw)) {
    return { ok: null, status: 0, message: "Idle", updatedAt: null };
  }
  return {
    ok: typeof raw.ok === "boolean" ? raw.ok : null,
    status: typeof raw.status === "number" ? raw.status : 0,
    message: typeof raw.message === "string" ? raw.message : "Idle",
    updatedAt: typeof raw.updatedAt === "number" ? raw.updatedAt : null,
  };
}

/**
 * Normalize an untrusted QueueState read from local storage.
 * @param {unknown} raw
 * @returns {QueueState}
 */
function normalizeQueue(raw) {
  if (!isRecord(raw)) {
    return initialQueue();
  }
  return {
    pending: Array.isArray(raw.pending) ? raw.pending : [],
    refused: Array.isArray(raw.refused) ? raw.refused : [],
    backoffIndex: typeof raw.backoffIndex === "number" ? raw.backoffIndex : 0,
    nextRetryAt: typeof raw.nextRetryAt === "number" ? raw.nextRetryAt : null,
  };
}

/**
 * Normalize an untrusted EngineState read from session storage.
 * @param {unknown} raw
 * @returns {EngineState}
 */
function normalizeEngineState(raw) {
  if (!isRecord(raw)) {
    return initialState();
  }
  return /** @type {EngineState} */ ({
    activeTabId: typeof raw.activeTabId === "number" ? raw.activeTabId : null,
    openPlay: isRecord(raw.openPlay) ? raw.openPlay : null,
    lastEventAt: typeof raw.lastEventAt === "number" ? raw.lastEventAt : null,
    lastHeartbeatAt:
      typeof raw.lastHeartbeatAt === "number" ? raw.lastHeartbeatAt : null,
  });
}

/**
 * Detect the browser media player label from navigator.userAgentData, falling
 * back to "Chromium".
 * @returns {string}
 */
function detectMediaPlayer() {
  const nav =
    /** @type {{ userAgentData?: { brands?: Array<{ brand: string }> } }} */ (
      /** @type {unknown} */ (navigator)
    );
  const brands = nav.userAgentData?.brands;
  if (Array.isArray(brands)) {
    for (const [brandKey, label] of KNOWN_BRAND_MAP) {
      if (brands.some((entry) => entry.brand === brandKey)) {
        return label;
      }
    }
  }
  return "Chromium";
}

/**
 * Build ClientMeta from the extension manifest and browser brand.
 * @returns {ClientMeta}
 */
export function getClientMeta() {
  return {
    version: getChrome().runtime.getManifest().version,
    mediaPlayer: detectMediaPlayer(),
  };
}

/**
 * Load normalized adapter config from chrome.storage.local.
 * @returns {Promise<AdapterConfig>}
 */
export async function loadConfig() {
  const stored = await getChrome().storage.local.get(STORAGE_KEY_CONFIG);
  return normalizeConfig(stored[STORAGE_KEY_CONFIG]);
}

/**
 * Save adapter config to chrome.storage.local.
 * @param {AdapterConfig} config
 * @returns {Promise<void>}
 */
export async function saveConfigToStorage(config) {
  await getChrome().storage.local.set({ [STORAGE_KEY_CONFIG]: config });
}

/**
 * Load the offline listen queue from chrome.storage.local.
 * @returns {Promise<QueueState>}
 */
export async function loadQueue() {
  const stored = await getChrome().storage.local.get(STORAGE_KEY_QUEUE);
  return normalizeQueue(stored[STORAGE_KEY_QUEUE]);
}

/**
 * Persist the offline listen queue to chrome.storage.local.
 * @param {QueueState} queue
 * @returns {Promise<void>}
 */
export async function saveQueue(queue) {
  await getChrome().storage.local.set({ [STORAGE_KEY_QUEUE]: queue });
}

/**
 * Load engine state and passive endpoint statuses from chrome.storage.session.
 * @returns {Promise<SessionSnapshot>}
 */
export async function loadSession() {
  const stored = await getChrome().storage.session.get([
    SESSION_KEY_ENGINE,
    SESSION_KEY_STORE_STATUS,
    SESSION_KEY_RELAY_STATUS,
    SESSION_KEY_TRACK_STATE,
  ]);
  const rawTrackState = stored[SESSION_KEY_TRACK_STATE];
  const lastTrackState =
    rawTrackState === "playing" ||
    rawTrackState === "paused" ||
    rawTrackState === "buffering" ||
    rawTrackState === "stopped"
      ? rawTrackState
      : null;
  return {
    engineState: normalizeEngineState(stored[SESSION_KEY_ENGINE]),
    storeStatus: normalizeEndpointStatus(stored[SESSION_KEY_STORE_STATUS]),
    relayStatus: normalizeEndpointStatus(stored[SESSION_KEY_RELAY_STATUS]),
    lastTrackState,
  };
}

/**
 * Persist partial session fields into chrome.storage.session.
 * @param {Record<string, unknown>} patch
 * @returns {Promise<void>}
 */
export async function saveSession(patch) {
  await getChrome().storage.session.set(patch);
}

/**
 * Restrict chrome.storage.local to trusted extension contexts so content
 * scripts cannot read the stored ListenSmith token directly.
 * @returns {Promise<void>}
 */
export async function ensureStorageAccessLevel() {
  const local = getChrome().storage.local;
  if (typeof local.setAccessLevel !== "function") {
    return;
  }
  try {
    await local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" });
  } catch {
    // Ignore environments where setAccessLevel is unsupported or rejected.
  }
}

/**
 * Return whether `value` matches the YouTube Music origin or a URL under it.
 * @param {string} value
 * @returns {boolean}
 */
function isYtmOriginOrUrl(value) {
  return (
    value === YTM_ORIGIN_PREFIX || value.startsWith(`${YTM_ORIGIN_PREFIX}/`)
  );
}

/**
 * Return whether a runtime message sender is a trusted page belonging to this
 * extension (popup.html or options.html, whether in a popup or a tab).
 * @param {ChromeMessageSender} sender
 * @returns {boolean}
 */
export function isTrustedExtensionSender(sender) {
  const runtime = getChrome().runtime;
  const baseUrl = runtime.getURL("");
  return (
    sender.id === runtime.id &&
    typeof sender.url === "string" &&
    sender.url.startsWith(baseUrl)
  );
}

/**
 * Return whether a runtime message sender is a content script running in a
 * YouTube Music tab owned by this extension.
 * @param {ChromeMessageSender} sender
 * @returns {boolean}
 */
export function isYoutubeMusicTabSender(sender) {
  const runtime = getChrome().runtime;
  if (sender.id !== runtime.id || typeof sender.tab?.id !== "number") {
    return false;
  }
  if (typeof sender.origin !== "string" && typeof sender.url !== "string") {
    return false;
  }
  if (typeof sender.origin === "string" && !isYtmOriginOrUrl(sender.origin)) {
    return false;
  }
  if (typeof sender.url === "string" && !isYtmOriginOrUrl(sender.url)) {
    return false;
  }
  return true;
}

/**
 * Ensure the periodic offline queue drain alarm is registered.
 * @param {string} alarmName
 * @param {number} periodInMinutes
 * @returns {Promise<void>}
 */
export async function ensureDrainAlarm(alarmName, periodInMinutes) {
  const alarms = getChrome().alarms;
  const existing = await alarms.get(alarmName);
  if (!existing) {
    alarms.create(alarmName, { periodInMinutes });
  }
}
