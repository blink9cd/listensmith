// Popup UI script for toggling playback reporting, displaying passive store
// and relay status, current track details, queue counts, and opening Options.

/**
 * @typedef {object} EndpointStatus
 * @property {boolean | null} ok
 * @property {number} status
 * @property {string} message
 *
 * @typedef {object} CurrentTrack
 * @property {string} title
 * @property {string} artist
 * @property {string | null} album
 * @property {string} state
 *
 * @typedef {object} StatusResponse
 * @property {boolean} ok
 * @property {boolean} [enabled]
 * @property {boolean} [hasToken]
 * @property {EndpointStatus} [storeStatus]
 * @property {EndpointStatus} [relayStatus]
 * @property {number} [pendingCount]
 * @property {number} [refusedCount]
 * @property {CurrentTrack | null} [currentTrack]
 *
 * @typedef {object} PopupRuntimeApi
 * @property {(message: unknown) => Promise<StatusResponse>} sendMessage
 * @property {() => void} openOptionsPage
 */

/**
 * Return the MV3 chrome.runtime API for popup messaging.
 * @returns {PopupRuntimeApi}
 */
function getRuntime() {
  const scope = /** @type {{ chrome: { runtime: PopupRuntimeApi } }} */ (
    /** @type {unknown} */ (globalThis)
  );
  return scope.chrome.runtime;
}

/**
 * Render an endpoint status badge element.
 * @param {HTMLElement} el
 * @param {EndpointStatus | undefined} status
 */
function renderBadge(el, status) {
  el.classList.remove("badge-idle", "badge-ok", "badge-error");
  if (!status || status.ok === null) {
    el.classList.add("badge-idle");
    el.textContent = "Idle";
    return;
  }
  if (status.ok) {
    el.classList.add("badge-ok");
    el.textContent = "OK";
    return;
  }
  el.classList.add("badge-error");
  el.textContent = status.message || `Error ${status.status}`;
}

/**
 * Apply a worker StatusResponse to the popup DOM.
 * @param {StatusResponse} data
 */
function renderStatus(data) {
  const enabledInput = /** @type {HTMLInputElement | null} */ (
    document.getElementById("enabled")
  );
  const tokenNotice = document.getElementById("token-notice");
  const storeBadge = document.getElementById("store-status");
  const relayBadge = document.getElementById("relay-status");
  const trackTitle = document.getElementById("track-title");
  const trackArtist = document.getElementById("track-artist");
  const trackState = document.getElementById("track-state");
  const pendingCount = document.getElementById("pending-count");
  const refusedCount = document.getElementById("refused-count");

  if (enabledInput) {
    enabledInput.checked = Boolean(data.enabled);
  }
  if (tokenNotice) {
    tokenNotice.hidden = Boolean(data.hasToken);
  }
  if (storeBadge) {
    renderBadge(storeBadge, data.storeStatus);
  }
  if (relayBadge) {
    renderBadge(relayBadge, data.relayStatus);
  }
  if (trackTitle && trackArtist && trackState) {
    if (data.currentTrack) {
      trackTitle.textContent = data.currentTrack.title;
      trackArtist.textContent = data.currentTrack.artist;
      trackState.textContent = data.currentTrack.state;
    } else {
      trackTitle.textContent = "Nothing playing";
      trackArtist.textContent = "";
      trackState.textContent = "idle";
    }
  }
  if (pendingCount) {
    pendingCount.textContent = String(data.pendingCount ?? 0);
  }
  if (refusedCount) {
    refusedCount.textContent = String(data.refusedCount ?? 0);
  }
}

/** Query the service worker for the latest adapter status and render it. */
async function refreshStatus() {
  try {
    const response = await getRuntime().sendMessage({ type: "getStatus" });
    if (response && response.ok) {
      renderStatus(response);
    }
  } catch {
    // Keep default UI when background worker is temporarily unavailable.
  }
}

/** Wire popup controls once the DOM is ready. */
function initPopup() {
  const enabledInput = /** @type {HTMLInputElement | null} */ (
    document.getElementById("enabled")
  );
  const openOptionsBtn = document.getElementById("open-options");

  if (enabledInput) {
    enabledInput.addEventListener("change", async () => {
      try {
        await getRuntime().sendMessage({
          type: "setEnabled",
          enabled: enabledInput.checked,
        });
      } finally {
        await refreshStatus();
      }
    });
  }

  if (openOptionsBtn) {
    openOptionsBtn.addEventListener("click", () => {
      getRuntime().openOptionsPage();
    });
  }

  void refreshStatus();
}

document.addEventListener("DOMContentLoaded", initPopup);
