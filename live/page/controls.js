// Player controls on the live page (item 47): Prev / Play-Pause / Next buttons
// under any song progress bar (.time-header), click/drag-to-seek on .time-bar, and
// double-click on a timed lyric line (.line[data-seek-ms]) to seek Music.app.
import { element } from "./panes.js";
import { attachScrub, scrubFraction } from "./scrub.js";

/** @typedef {{ state?: string, track?: { duration_seconds?: number } }} ControlView */
/** @typedef {{ ok: boolean, state?: "playing" | "paused" }} ControlReply */
/**
 * Per-root control state: monotonic SSE state revision, per-action
 * generation counters, and currently in-flight actions.
 * @typedef {{
 *   lastPlaying: boolean | undefined,
 *   stateRev: number,
 *   gen: Record<string, number>,
 *   busy: Set<string>,
 * }} ControlState
 */

export const PLAYER_CONTROL_PATH = "/1/player-control";

/** @type {WeakMap<HTMLElement, ControlState>} */
const controlStates = new WeakMap();

/**
 * Return (or initialize) the per-root control state.
 * @param {HTMLElement} root
 * @returns {ControlState}
 */
function controlStateFor(root) {
  let state = controlStates.get(root);
  if (!state) {
    state = {
      lastPlaying: undefined,
      stateRev: 0,
      gen: Object.create(null),
      busy: new Set(),
    };
    controlStates.set(root, state);
  }
  return state;
}

/**
 * Send one player-control command to the relay; returns `{ ok, state? }`.
 * @param {"playpause" | "next" | "previous" | "seek"} action
 * @param {number | undefined} positionSeconds
 * @param {typeof fetch} [fetchFn]
 * @returns {Promise<ControlReply>}
 */
export async function sendPlayerControl(
  action,
  positionSeconds = undefined,
  fetchFn = globalThis.fetch,
) {
  /** @type {{ action: string, position_seconds?: number }} */
  const payload =
    action === "seek" && typeof positionSeconds === "number"
      ? { action, position_seconds: Math.max(0, positionSeconds) }
      : { action };
  try {
    const response = await fetchFn(PLAYER_CONTROL_PATH, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      return { ok: false };
    }
    try {
      const data = await response.json();
      if (data?.state === "playing" || data?.state === "paused") {
        return { ok: true, state: data.state };
      }
    } catch {
      // Non-JSON or empty 200 body still counts as success.
    }
    return { ok: true };
  } catch {
    return { ok: false };
  }
}

/**
 * Build one transport button, applying busy state if `action` is in flight.
 * @param {Document} doc
 * @param {string} action
 * @param {string} label
 * @param {string} glyph
 * @param {Set<string>} busy
 * @returns {HTMLButtonElement}
 */
function controlButton(doc, action, label, glyph, busy) {
  const btn = /** @type {HTMLButtonElement} */ (
    element(doc, "button", "control-btn", glyph)
  );
  btn.type = "button";
  btn.dataset.action = action;
  btn.setAttribute("aria-label", label);
  if (busy.has(action)) {
    btn.setAttribute("aria-disabled", "true");
    btn.classList.add("is-busy");
  }
  return btn;
}

/**
 * Ensure a compact transport bar sits at the foot of `.art-pane` (below `.caption`)
 * when a cover is present, or directly after `.time-header` in a lyrics-only footer,
 * updating Play/Pause only when `playing` changes so steady frames do zero DOM writes.
 * @param {HTMLElement} root
 * @param {boolean} playing
 */
export function syncControls(root, playing) {
  const state = controlStateFor(root);
  if (state.lastPlaying !== playing) {
    state.lastPlaying = playing;
    state.stateRev += 1;
  }
  const doc = root.ownerDocument;
  const headers = root.querySelectorAll(".time-header");
  for (const header of headers) {
    const artPane = header.closest(".art-pane");
    let bar = artPane
      ? artPane.querySelector(":scope > .player-controls")
      : header.nextElementSibling;
    if (!bar || !bar.classList.contains("player-controls")) {
      bar = element(doc, "div", "player-controls");
      bar.setAttribute("role", "group");
      bar.setAttribute("aria-label", "Playback controls");
      bar.append(
        controlButton(doc, "previous", "Previous track", "⏮", state.busy),
        controlButton(
          doc,
          "playpause",
          playing ? "Pause" : "Play",
          playing ? "❚❚" : "▶",
          state.busy,
        ),
        controlButton(doc, "next", "Next track", "⏭", state.busy),
      );
      if (artPane) {
        artPane.append(bar);
      } else {
        header.after(bar);
        header.closest(".lyrics-pane")?.classList.add("has-controls");
      }
    }
    const toggle = /** @type {HTMLButtonElement} */ (
      bar.querySelector('button[data-action="playpause"]')
    );
    const pending = toggle.dataset.pendingPlaying;
    if (pending !== undefined) {
      if (pending === String(playing)) {
        delete toggle.dataset.pendingPlaying;
      } else {
        continue;
      }
    }
    const wantLabel = playing ? "Pause" : "Play";
    if (toggle.getAttribute("aria-label") !== wantLabel) {
      toggle.setAttribute("aria-label", wantLabel);
      toggle.textContent = playing ? "❚❚" : "▶";
    }
  }
}

/**
 * Compute clamped seek position (seconds) from a click X inside `rect`.
 * @param {number} clientX
 * @param {{ left: number, width: number }} rect
 * @param {number} durationSeconds
 * @returns {number | null}
 */
export function seekSecondsForClick(clientX, rect, durationSeconds) {
  if (!(durationSeconds > 0)) {
    return null;
  }
  const frac = scrubFraction(clientX, rect);
  if (frac === null) {
    return null;
  }
  return Math.round(frac * durationSeconds * 100) / 100;
}

/**
 * Closest matching element from an event target, or null when the target is not an element.
 * @param {EventTarget | null} target
 * @param {string} selector
 * @returns {HTMLElement | null}
 */
function closestElement(target, selector) {
  const el = /** @type {HTMLElement | null} */ (target);
  return el && typeof el.closest === "function" ? el.closest(selector) : null;
}

/**
 * Update every Play/Pause button in `root`, optionally setting or clearing `pendingPlaying`.
 * @param {HTMLElement} root
 * @param {boolean} playing
 * @param {boolean | null} pending  boolean to set pending, null to clear it
 */
function setPlayPauseButtons(root, playing, pending) {
  const buttons = root.querySelectorAll(
    '.player-controls button[data-action="playpause"]',
  );
  for (const el of buttons) {
    const toggle = /** @type {HTMLButtonElement} */ (el);
    if (pending === null) {
      delete toggle.dataset.pendingPlaying;
    } else {
      toggle.dataset.pendingPlaying = String(pending);
    }
    toggle.setAttribute("aria-label", playing ? "Pause" : "Play");
    toggle.textContent = playing ? "❚❚" : "▶";
  }
}

/**
 * Toggle `aria-disabled` and `.is-busy` across every matching action button in `root`.
 * @param {HTMLElement} root
 * @param {string} action
 * @param {boolean} busy
 */
function setActionBusy(root, action, busy) {
  const buttons = root.querySelectorAll(
    `.player-controls button[data-action="${action}"]`,
  );
  for (const el of buttons) {
    if (busy) {
      el.setAttribute("aria-disabled", "true");
      el.classList.add("is-busy");
    } else {
      el.removeAttribute("aria-disabled");
      el.classList.remove("is-busy");
    }
  }
}

/**
 * Clear `dataset.pendingPlaying` on every Play/Pause button in `root`.
 * @param {HTMLElement} root
 */
function clearPendingPlaying(root) {
  const buttons = root.querySelectorAll(
    '.player-controls button[data-action="playpause"]',
  );
  for (const el of buttons) {
    delete (/** @type {HTMLButtonElement} */ (el).dataset.pendingPlaying);
  }
}

/**
 * Wire delegated click (transport buttons + progress bar seek) and double-click
 * (timed lyric line seek) listeners onto `root`.
 * @param {HTMLElement} root
 * @param {() => ControlView} getView
 * @param {(action: "playpause" | "next" | "previous" | "seek", pos?: number) => Promise<ControlReply>} [send]
 * @returns {() => void}
 */
export function attachControls(root, getView, send = sendPlayerControl) {
  const scrub = attachScrub(root, getView, (secs) => {
    void send("seek", secs);
  });

  /** @param {MouseEvent} event */
  const onClick = (event) => {
    const btn = /** @type {HTMLButtonElement | null} */ (
      closestElement(event.target, ".control-btn[data-action]")
    );
    if (btn) {
      event.stopPropagation();
      if (btn.getAttribute("aria-disabled") === "true") {
        return;
      }
      const action = /** @type {"playpause" | "next" | "previous"} */ (
        btn.dataset.action
      );
      const state = controlStateFor(root);
      const sendRev = state.stateRev;
      const gen = (state.gen[action] ?? 0) + 1;
      state.gen[action] = gen;
      state.busy.add(action);
      if (action === "playpause") {
        const nextPlaying = btn.getAttribute("aria-label") === "Play";
        setPlayPauseButtons(root, nextPlaying, nextPlaying);
      }
      setActionBusy(root, action, true);
      void send(action).then((reply) => {
        if (state.gen[action] !== gen) {
          return;
        }
        state.busy.delete(action);
        setActionBusy(root, action, false);
        if (action === "playpause" && state.stateRev === sendRev) {
          if (reply.ok && reply.state) {
            const isPlaying = reply.state === "playing";
            setPlayPauseButtons(root, isPlaying, isPlaying);
          } else if (reply.ok) {
            clearPendingPlaying(root);
          } else {
            setPlayPauseButtons(root, getView().state === "playing", null);
          }
        }
      });
      return;
    }
    const bar = closestElement(event.target, ".time-bar");
    if (bar) {
      if (scrub.consumeClick()) {
        event.stopPropagation();
        return;
      }
      const duration = getView().track?.duration_seconds;
      if (typeof duration === "number") {
        const secs = seekSecondsForClick(
          event.clientX,
          bar.getBoundingClientRect(),
          duration,
        );
        if (secs !== null) {
          event.stopPropagation();
          void send("seek", secs);
        }
      }
    }
  };

  /** @param {MouseEvent} event */
  const onDblClick = (event) => {
    const line = closestElement(event.target, ".line[data-seek-ms]");
    if (!line) {
      return;
    }
    const ms = Number(line.dataset.seekMs);
    if (Number.isFinite(ms) && ms >= 0) {
      event.stopPropagation();
      void send("seek", ms / 1000);
    }
  };

  root.addEventListener("click", onClick);
  root.addEventListener("dblclick", onDblClick);
  return () => {
    scrub.detach();
    root.removeEventListener("click", onClick);
    root.removeEventListener("dblclick", onDblClick);
  };
}
