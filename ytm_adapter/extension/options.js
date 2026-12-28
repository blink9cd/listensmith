// Options page script for editing and validating ListenSmith token and
// loopback ports, saving settings, and probing store and relay independently.

import {
  DEFAULT_CONFIG,
  isValidDevice,
  isValidDeviceType,
  isValidPort,
  isValidToken,
} from "./src/config.js";

/**
 * @typedef {import("./src/config.js").AdapterConfig} AdapterConfig
 * @typedef {import("./src/transport.js").ValidateTokenResult} ValidateTokenResult
 * @typedef {import("./src/transport.js").ProbeRelayResult} ProbeRelayResult
 *
 * @typedef {object} WorkerResponse
 * @property {boolean} ok
 * @property {string} [error]
 * @property {AdapterConfig} [config]
 * @property {ValidateTokenResult} [store]
 * @property {ProbeRelayResult} [relay]
 *
 * @typedef {object} OptionsRuntimeApi
 * @property {(message: unknown) => Promise<WorkerResponse>} sendMessage
 */

/**
 * Return the MV3 chrome.runtime API for options messaging.
 * @returns {OptionsRuntimeApi}
 */
function getRuntime() {
  const scope = /** @type {{ chrome: { runtime: OptionsRuntimeApi } }} */ (
    /** @type {unknown} */ (globalThis)
  );
  return scope.chrome.runtime;
}

/**
 * Display a status or error message inside a message element.
 * @param {HTMLElement | null} el
 * @param {string} text
 * @param {"ok" | "error" | "neutral"} tone
 */
function setMessage(el, text, tone) {
  if (!el) {
    return;
  }
  el.classList.remove("message-ok", "message-error");
  if (tone === "ok") {
    el.classList.add("message-ok");
  } else if (tone === "error") {
    el.classList.add("message-error");
  }
  el.textContent = text;
}

/**
 * Read and validate current form field values.
 * @returns {{
 *   valid: boolean,
 *   error?: string,
 *   token: string,
 *   storePort: number,
 *   relayPort: number,
 *   device: string,
 *   deviceType: string,
 * }}
 */
function readFormValues() {
  const tokenEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("token")
  );
  const storePortEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("store-port")
  );
  const relayPortEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("relay-port")
  );
  const deviceEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("device")
  );
  const deviceTypeEl = /** @type {HTMLSelectElement | null} */ (
    document.getElementById("device-type")
  );

  const token = tokenEl ? tokenEl.value.trim() : "";
  const storePort = storePortEl ? Number(storePortEl.value) : Number.NaN;
  const relayPort = relayPortEl ? Number(relayPortEl.value) : Number.NaN;
  const device = deviceEl ? deviceEl.value.trim() : "";
  const deviceType = deviceTypeEl ? deviceTypeEl.value.trim() : "";

  if (token !== "" && !isValidToken(token)) {
    return {
      valid: false,
      error: "Token must be empty or a 64-character lowercase hex string.",
      token,
      storePort,
      relayPort,
      device,
      deviceType,
    };
  }
  if (!isValidPort(storePort)) {
    return {
      valid: false,
      error: "Store port must be an integer between 1 and 65535.",
      token,
      storePort,
      relayPort,
      device,
      deviceType,
    };
  }
  if (!isValidPort(relayPort)) {
    return {
      valid: false,
      error: "Relay port must be an integer between 1 and 65535.",
      token,
      storePort,
      relayPort,
      device,
      deviceType,
    };
  }
  if (device !== "" && !isValidDevice(device)) {
    return {
      valid: false,
      error: "Device label must be 64 characters or fewer without line breaks.",
      token,
      storePort,
      relayPort,
      device,
      deviceType,
    };
  }
  if (deviceType !== "" && !isValidDeviceType(deviceType)) {
    return {
      valid: false,
      error:
        "Device type must be empty or one of desktop, laptop, phone, tablet, other.",
      token,
      storePort,
      relayPort,
      device,
      deviceType,
    };
  }
  return { valid: true, token, storePort, relayPort, device, deviceType };
}

/**
 * Populate form inputs with saved adapter configuration.
 * @param {AdapterConfig} config
 */
function populateForm(config) {
  const tokenEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("token")
  );
  const storePortEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("store-port")
  );
  const relayPortEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("relay-port")
  );
  const deviceEl = /** @type {HTMLInputElement | null} */ (
    document.getElementById("device")
  );
  const deviceTypeEl = /** @type {HTMLSelectElement | null} */ (
    document.getElementById("device-type")
  );

  if (tokenEl) {
    tokenEl.value = config.token;
  }
  if (storePortEl) {
    storePortEl.value = String(config.storePort);
  }
  if (relayPortEl) {
    relayPortEl.value = String(config.relayPort);
  }
  if (deviceEl) {
    deviceEl.value = config.device ?? "";
  }
  if (deviceTypeEl) {
    deviceTypeEl.value = config.deviceType ?? "";
  }
}

/** Load saved configuration from the service worker. */
async function loadSavedConfig() {
  const form = document.getElementById("options-form");
  const statusEl = document.getElementById("status");
  try {
    const response = await getRuntime().sendMessage({ type: "getConfig" });
    if (response && response.ok && response.config) {
      populateForm(response.config);
      return;
    }
    populateForm(DEFAULT_CONFIG);
  } catch (error) {
    const text = error instanceof Error ? error.message : String(error);
    setMessage(statusEl, `Failed to load settings: ${text}`, "error");
  } finally {
    if (form) {
      form.dataset.loaded = "true";
    }
  }
}

/**
 * Handle saving form settings to the service worker.
 * @param {SubmitEvent} event
 */
async function handleSave(event) {
  event.preventDefault();
  const statusEl = document.getElementById("status");
  const values = readFormValues();
  if (!values.valid) {
    setMessage(statusEl, values.error ?? "Invalid configuration.", "error");
    return;
  }
  try {
    const response = await getRuntime().sendMessage({
      type: "saveConfig",
      token: values.token,
      storePort: values.storePort,
      relayPort: values.relayPort,
      device: values.device,
      deviceType: values.deviceType,
    });
    if (response && response.ok) {
      setMessage(statusEl, "Settings saved.", "ok");
    } else {
      setMessage(
        statusEl,
        response?.error ?? "Failed to save settings.",
        "error",
      );
    }
  } catch (error) {
    const text = error instanceof Error ? error.message : String(error);
    setMessage(statusEl, `Failed to save settings: ${text}`, "error");
  }
}

/**
 * Format a store token validation result line.
 * @param {ValidateTokenResult | undefined} result
 * @returns {string}
 */
function formatStoreLine(result) {
  if (!result) {
    return "Store: no response";
  }
  if (result.ok && result.valid) {
    return "Store: OK (token valid)";
  }
  if (result.ok && !result.valid) {
    return "Store: invalid token";
  }
  return `Store: failed (${result.message || `HTTP ${result.status}`})`;
}

/**
 * Format a relay health probe result line.
 * @param {ProbeRelayResult | undefined} result
 * @returns {string}
 */
function formatRelayLine(result) {
  if (!result) {
    return "Relay: no response";
  }
  if (result.ok) {
    return "Relay: OK";
  }
  return `Relay: failed (${result.message || `HTTP ${result.status}`})`;
}

/** Probe store and relay independently using the current form values. */
async function handleTestConnection() {
  const resultEl = document.getElementById("test-result");
  const values = readFormValues();
  if (!values.valid) {
    setMessage(resultEl, values.error ?? "Invalid configuration.", "error");
    return;
  }
  setMessage(resultEl, "Testing connection...", "neutral");
  try {
    const response = await getRuntime().sendMessage({
      type: "testConnection",
      token: values.token,
      storePort: values.storePort,
      relayPort: values.relayPort,
    });
    if (!response || !response.ok) {
      setMessage(
        resultEl,
        response?.error ?? "Connection test failed.",
        "error",
      );
      return;
    }
    const storeOk = Boolean(response.store?.ok && response.store?.valid);
    const relayOk = Boolean(response.relay?.ok);
    const summary = `${formatStoreLine(response.store)}\n${formatRelayLine(response.relay)}`;
    setMessage(resultEl, summary, storeOk && relayOk ? "ok" : "error");
  } catch (error) {
    const text = error instanceof Error ? error.message : String(error);
    setMessage(resultEl, `Connection test failed: ${text}`, "error");
  }
}

/** Wire options page handlers once the DOM is ready. */
function initOptions() {
  const form = document.getElementById("options-form");
  const testBtn = document.getElementById("test-connection");

  if (form) {
    form.addEventListener("submit", (event) => {
      void handleSave(/** @type {SubmitEvent} */ (event));
    });
  }
  if (testBtn) {
    testBtn.addEventListener("click", () => {
      void handleTestConnection();
    });
  }

  void loadSavedConfig();
}

document.addEventListener("DOMContentLoaded", initOptions);
