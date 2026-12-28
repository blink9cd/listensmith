/**
 * Shared PageAppWindow WebView2 bridge, DOM helpers, banners, and busy state.
 * Keeps Now Playing polling paused whenever any tab runs a user action.
 */

export class BridgeError extends Error {
  /** @param {string} kind @param {string} detail */
  constructor(kind, detail) {
    super(detail);
    this.kind = kind;
  }
}

/** @type {Map<string, { resolve: (v: any) => void, reject: (e: Error) => void }>} */
const pending = new Map();
let reqCounter = 0;
let userActionCount = 0;
/** @type {Set<(busy: boolean) => void>} */
const busyListeners = new Set();
/** @type {ReturnType<typeof setTimeout> | null} */
let statusTimer = null;

/**
 * Send one bridge request to TrayKit.Shell and await its reply payload.
 * @param {string} action
 * @param {Record<string, unknown>} [request]
 * @returns {Promise<any>}
 */
export function postToHost(action, request = {}) {
  const id = `req-${++reqCounter}`;
  const handler = /** @type {any} */ (window).webkit?.messageHandlers?.pageApp;
  if (!handler || typeof handler.postMessage !== "function") {
    return Promise.reject(new BridgeError("native", "PageApp bridge is unavailable."));
  }
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    handler.postMessage({ id, action, request });
  });
}

/**
 * Invoke a built-in TrayKit native action (`choose-file`, `choose-folder`, `confirm`, `open-url`, `open-file`, `reveal`).
 * @param {string} action
 * @param {Record<string, unknown>} [request]
 * @returns {Promise<any>}
 */
export function callNative(action, request = {}) {
  return postToHost(action, request);
}

/** @param {string} jsonText */
function receiveFromHost(jsonText) {
  let msg;
  try {
    msg = JSON.parse(jsonText);
  } catch {
    return;
  }
  if (!msg || typeof msg.id !== "string") return;
  const slot = pending.get(msg.id);
  if (!slot) return;
  pending.delete(msg.id);
  if (msg.ok) {
    slot.resolve(msg.reply);
    return;
  }
  const kind = typeof msg.error?.kind === "string" ? msg.error.kind : "backend";
  const detail = typeof msg.error?.detail === "string" ? msg.error.detail : "Bridge request failed.";
  slot.reject(new BridgeError(kind, detail));
}

/** @type {any} */ (window).pageApp = { receive: receiveFromHost };

/** @param {string} id */
export function byId(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing element: #${id}`);
  return node;
}

/**
 * Create a DOM element without using innerHTML.
 * @param {string} tag
 * @param {{ className?: string, text?: string, attrs?: Record<string, string>, props?: Record<string, unknown>, on?: Record<string, (ev: Event) => void> }} [opts]
 * @param {...(Node | string | null | undefined)} children
 */
export function el(tag, opts = {}, ...children) {
  const node = document.createElement(tag);
  if (opts.className) node.className = opts.className;
  if (opts.text !== undefined) node.textContent = opts.text;
  if (opts.attrs) {
    for (const [k, v] of Object.entries(opts.attrs)) node.setAttribute(k, v);
  }
  if (opts.props) {
    for (const [k, v] of Object.entries(opts.props)) /** @type {any} */ (node)[k] = v;
  }
  if (opts.on) {
    for (const [ev, fn] of Object.entries(opts.on)) node.addEventListener(ev, fn);
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

/** @param {string} label @param {string} cls @param {() => void} onClick */
export function makeBtn(label, cls, onClick) {
  return /** @type {HTMLButtonElement} */ (
    el("button", { className: cls, text: label, props: { type: "button" }, on: { click: onClick } })
  );
}

/** @param {string} text */
export function showStatus(text) {
  byId("error-banner").hidden = true;
  const banner = byId("status-banner");
  banner.textContent = text;
  banner.hidden = false;
  if (statusTimer !== null) clearTimeout(statusTimer);
  statusTimer = setTimeout(() => {
    banner.hidden = true;
  }, 4500);
}

/** @param {string} text */
export function showError(text) {
  const banner = byId("error-banner");
  banner.textContent = text;
  banner.hidden = false;
}

export function clearError() {
  byId("error-banner").hidden = true;
}

/** @param {unknown} err */
export function errorMessage(err) {
  return err instanceof Error ? err.message : "An unexpected error occurred.";
}

/** @returns {boolean} */
export function isBusy() {
  return userActionCount > 0;
}

/** @param {(busy: boolean) => void} listener */
export function onBusyChange(listener) {
  busyListeners.add(listener);
  return () => busyListeners.delete(listener);
}

function notifyBusy() {
  const busy = userActionCount > 0;
  for (const listener of busyListeners) listener(busy);
}

/**
 * Wrap any user-initiated async action so polling pauses and busy controls disable.
 * @template T
 * @param {() => Promise<T>} fn
 * @returns {Promise<T>}
 */
export async function withUserAction(fn) {
  userActionCount += 1;
  notifyBusy();
  clearError();
  try {
    return await fn();
  } finally {
    userActionCount = Math.max(0, userActionCount - 1);
    notifyBusy();
  }
}

/** @param {() => Promise<void>} fn */
export function guardError(fn) {
  return fn().catch((err) => showError(errorMessage(err)));
}

/**
 * Format a Unix epoch timestamp (seconds) into a readable local date/time string.
 * @param {unknown} epochSeconds
 */
export function formatTimestamp(epochSeconds) {
  const num = Number(epochSeconds);
  if (!Number.isFinite(num) || num <= 0) return "";
  return new Date(num * 1000).toLocaleString();
}
