// Extension configuration defaults, validation, normalization, and loopback URL
// builders for ListenSmith's local store and relay servers.

/**
 * Normalized adapter configuration stored in chrome.storage.local.
 * @typedef {object} AdapterConfig
 * @property {string} token  64-character lowercase hex token, or empty string when unset
 * @property {number} storePort  loopback TCP port for ListenSmith store
 * @property {number} relayPort  loopback TCP port for ListenSmith relay
 * @property {boolean} enabled  whether playback reporting and queue draining are active
 * @property {string} device  optional human-readable device label (1..64 chars), or empty string
 * @property {string} deviceType  optional device form factor, or empty string
 */

const TOKEN_PATTERN = /^[0-9a-f]{64}$/;
const DEVICE_PATTERN = /^\S(?:.*\S)?$/;
const MAX_DEVICE_LENGTH = 64;
const MIN_PORT = 1;
const MAX_PORT = 65535;
const LOOPBACK_HOST = "127.0.0.1";

/** Controlled `ls_device_type` values accepted by the ListenSmith contract. */
export const VALID_DEVICE_TYPES = Object.freeze([
  "desktop",
  "laptop",
  "phone",
  "tablet",
  "other",
]);
const DEVICE_TYPE_SET = new Set(VALID_DEVICE_TYPES);

/** Default configuration for a fresh install. @type {Readonly<AdapterConfig>} */
export const DEFAULT_CONFIG = Object.freeze({
  storePort: 47831,
  relayPort: 47832,
  enabled: true,
  token: "",
  device: "",
  deviceType: "",
});

/**
 * Return whether a value is a valid 64-character lowercase hex ListenSmith token.
 * @param {unknown} token
 * @returns {boolean}
 */
export function isValidToken(token) {
  return typeof token === "string" && TOKEN_PATTERN.test(token);
}

/**
 * Return whether a value is an integer TCP port in 1..65535.
 * @param {unknown} port
 * @returns {boolean}
 */
export function isValidPort(port) {
  return (
    typeof port === "number" &&
    Number.isInteger(port) &&
    port >= MIN_PORT &&
    port <= MAX_PORT
  );
}

/**
 * Return whether a value is a valid trimmed 1..64-character single-line device label.
 * @param {unknown} device
 * @returns {boolean}
 */
export function isValidDevice(device) {
  return (
    typeof device === "string" &&
    device.length >= 1 &&
    device.length <= MAX_DEVICE_LENGTH &&
    DEVICE_PATTERN.test(device)
  );
}

/**
 * Return whether a value is one of the controlled ListenSmith device types.
 * @param {unknown} deviceType
 * @returns {boolean}
 */
export function isValidDeviceType(deviceType) {
  return typeof deviceType === "string" && DEVICE_TYPE_SET.has(deviceType);
}

/**
 * Normalize an untrusted config object (e.g. from storage) into an AdapterConfig,
 * falling back to DEFAULT_CONFIG for any missing or invalid field.
 * @param {unknown} raw
 * @returns {AdapterConfig}
 */
export function normalizeConfig(raw) {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return { ...DEFAULT_CONFIG };
  }
  const obj = /** @type {Record<string, unknown>} */ (raw);
  const rawToken = typeof obj.token === "string" ? obj.token.trim() : "";
  const token = isValidToken(rawToken) ? rawToken : DEFAULT_CONFIG.token;
  const storePort = isValidPort(obj.storePort)
    ? /** @type {number} */ (obj.storePort)
    : DEFAULT_CONFIG.storePort;
  const relayPort = isValidPort(obj.relayPort)
    ? /** @type {number} */ (obj.relayPort)
    : DEFAULT_CONFIG.relayPort;
  const enabled =
    typeof obj.enabled === "boolean" ? obj.enabled : DEFAULT_CONFIG.enabled;
  const rawDevice = typeof obj.device === "string" ? obj.device.trim() : "";
  const device = isValidDevice(rawDevice) ? rawDevice : DEFAULT_CONFIG.device;
  const rawDeviceType =
    typeof obj.deviceType === "string" ? obj.deviceType.trim() : "";
  const deviceType = isValidDeviceType(rawDeviceType)
    ? rawDeviceType
    : DEFAULT_CONFIG.deviceType;

  return { token, storePort, relayPort, enabled, device, deviceType };
}

/**
 * Build the loopback base URL for ListenSmith store.
 * @param {AdapterConfig} cfg
 * @returns {string}
 */
export function storeBaseUrl(cfg) {
  return `http://${LOOPBACK_HOST}:${cfg.storePort}`;
}

/**
 * Build the loopback base URL for ListenSmith relay.
 * @param {AdapterConfig} cfg
 * @returns {string}
 */
export function relayBaseUrl(cfg) {
  return `http://${LOOPBACK_HOST}:${cfg.relayPort}`;
}
