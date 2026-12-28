/**
 * ListenSmith Windows PageAppWindow main controller.
 * Manages top-level tabs, Now Playing, Players, Services, and Store & Recap,
 * and delegates Edit Plays and Liner Notes to their ES module controllers.
 */

import {
  BridgeError, byId, callNative, el, errorMessage, guardError,
  isBusy, makeBtn, onBusyChange, postToHost, showError, showStatus, withUserAction,
} from "./bridge.js";
import { initLinerNotes } from "./linernotes.js";
import { initStoreEditor } from "./store_editor.js";

const POLL_INTERVAL_MS = 2000;
const LYRICS_STEP_MS = 250;
const DEFAULT_RELAY_URL = "http://127.0.0.1:47832";
const SERVICE_ORDER = [
  { id: "store", title: "Store" },
  { id: "relay", title: "Relay" },
  { id: "windows_adapter", title: "Windows Adapter" },
  { id: "linernotes", title: "Liner Notes" },
];
const BUSY_BTN_IDS = ["refresh-all-btn", "services-refresh-btn", "device-save-btn", "export-btn", "import-btn", "recap-btn", "validate-btn"];
const LYRIC_BTN_IDS = ["np-earlier-btn", "np-later-btn", "np-reset-offset-btn", "np-never-search-btn"];
const SERVICE_OPS = [
  ["install", "Install / Update", "btn btn-primary btn-small"],
  ["start", "Start", "btn btn-small"],
  ["stop", "Stop", "btn btn-small"],
  ["uninstall", "Uninstall", "btn btn-danger btn-small"],
];

const tabButtons = /** @type {HTMLButtonElement[]} */ (Array.from(document.querySelectorAll('.tab-bar [role="tab"]')));
const state = {
  activeTab: "now-playing",
  relayUrl: DEFAULT_RELAY_URL,
  /** @type {string | null} */
  live_page_share_url: null,
  refusedDir: "",
  currentTrackKey: "",
  pollInFlight: false,
};

const storeEditor = initStoreEditor(byId("panel-edit-plays"));
const linerNotes = initLinerNotes(byId("panel-liner-notes"));

function syncButtons() {
  const busy = isBusy();
  for (const id of BUSY_BTN_IDS) /** @type {HTMLButtonElement} */ (byId(id)).disabled = busy;
  const lyricDisabled = busy || !state.currentTrackKey;
  for (const id of LYRIC_BTN_IDS) /** @type {HTMLButtonElement} */ (byId(id)).disabled = lyricDisabled;
  /** @type {HTMLButtonElement} */ (byId("np-copy-live-btn")).disabled = busy || !state.live_page_share_url;
}
onBusyChange(syncButtons);

/** @param {number} totalSeconds */
function formatSeconds(totalSeconds) {
  if (!Number.isFinite(totalSeconds) || totalSeconds < 0) return "0:00";
  const rounded = Math.floor(totalSeconds);
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, "0")}`;
}

/** @param {string} tabName */
function selectTab(tabName) {
  state.activeTab = tabName;
  for (const btn of tabButtons) {
    const selected = btn.dataset.tab === tabName;
    btn.setAttribute("aria-selected", String(selected));
    btn.tabIndex = selected ? 0 : -1;
    const panelId = btn.getAttribute("aria-controls");
    if (panelId) byId(panelId).hidden = !selected;
  }
  if (tabName === "now-playing") void pollNowPlaying();
  else if (tabName === "edit-plays") storeEditor.onTabActivated();
  else if (tabName === "liner-notes") linerNotes.onTabActivated();
}

/** @param {string} title @param {string} message */
function showNowPlayingEmpty(title, message) {
  state.currentTrackKey = "";
  byId("np-content").hidden = true;
  byId("np-empty").hidden = false;
  byId("np-empty-title").textContent = title;
  byId("np-empty-message").textContent = message;
  syncButtons();
}

/** @param {any} reply */
function renderNowPlaying(reply) {
  if (typeof reply?.relay_url === "string" && reply.relay_url) state.relayUrl = reply.relay_url;
  if (reply && "live_page_share_url" in reply) {
    state.live_page_share_url = typeof reply.live_page_share_url === "string" && reply.live_page_share_url.trim()
      ? reply.live_page_share_url.trim()
      : null;
  }
  if (!reply || !reply.relay_running) {
    showNowPlayingEmpty("Relay is not running", "Start the Relay service from the Services tab to see live playback and lyrics.");
    return;
  }
  const now = reply.now;
  const track = now?.track;
  if (!now || now.state === "idle" || !track) {
    showNowPlayingEmpty("Nothing playing right now", "Start a track in an allowed Windows media player to see artwork and lyrics here.");
    return;
  }
  byId("np-empty").hidden = true;
  byId("np-content").hidden = false;
  state.currentTrackKey = typeof now.key === "string" ? now.key : "";

  const isPlaying = now.state === "playing";
  const badge = byId("np-state-badge");
  badge.textContent = isPlaying ? "Playing" : String(now.state ?? "");
  badge.className = isPlaying ? "badge badge-ok" : "badge badge-info";
  byId("np-media-type").textContent = String(track.media_type ?? "");
  byId("np-title").textContent = String(track.title ?? "Untitled");
  byId("np-artist").textContent = String(track.artist ?? "Unknown Artist");
  byId("np-album").textContent = String(track.album ?? "");

  const pos = Number(now.position_seconds ?? 0);
  const dur = Number(track.duration_seconds ?? 0);
  byId("np-time-pos").textContent = formatSeconds(pos);
  byId("np-time-dur").textContent = formatSeconds(dur);
  const prog = /** @type {HTMLProgressElement} */ (byId("np-progress"));
  prog.max = dur > 0 ? dur : 100;
  prog.value = dur > 0 ? Math.min(pos, dur) : 0;

  const artImg = /** @type {HTMLImageElement} */ (byId("np-art"));
  const hasArt = typeof reply.art_data_url === "string" && Boolean(reply.art_data_url);
  if (hasArt) artImg.src = reply.art_data_url; else artImg.removeAttribute("src");
  artImg.hidden = !hasArt;
  byId("np-art-placeholder").hidden = hasArt;

  const offsetMs = Number(now.lyrics_offset_ms ?? 0);
  const offsetBadge = byId("np-offset-badge");
  offsetBadge.hidden = offsetMs === 0;
  if (offsetMs !== 0) offsetBadge.textContent = `${offsetMs > 0 ? "+" : ""}${offsetMs} ms`;
  renderLyrics(reply.lyrics, pos * 1000);
  syncButtons();
}

/** @param {any} lyrics @param {number} positionMs */
function renderLyrics(lyrics, positionMs) {
  const body = byId("np-lyrics-body");
  body.replaceChildren();
  if (lyrics?.kind === "timed" && Array.isArray(lyrics.lines)) {
    let active = -1;
    lyrics.lines.forEach((line, i) => { if (Number(line?.ms ?? 0) <= positionMs) active = i; });
    lyrics.lines.forEach((line, i) =>
      body.appendChild(el("p", { className: i === active ? "lyric-line lyric-line-active" : "lyric-line", text: String(line?.text ?? "") })),
    );
    return;
  }
  if (typeof lyrics?.text === "string" && lyrics.text.trim()) {
    body.appendChild(el("pre", { className: "lyrics-untimed", text: lyrics.text }));
    return;
  }
  body.appendChild(el("p", { className: "meta-text", text: "No lyrics available for this track." }));
}

async function pollNowPlaying() {
  if (state.activeTab !== "now-playing" || isBusy() || state.pollInFlight || document.hidden) return;
  state.pollInFlight = true;
  try {
    renderNowPlaying(await postToHost("now-playing", {}));
  } catch (err) {
    if (!(err instanceof BridgeError && err.kind === "busy")) showNowPlayingEmpty("Could not load Now Playing", errorMessage(err));
  } finally {
    state.pollInFlight = false;
  }
}

/** @param {any} entry */
function normalizePlayer(entry) {
  if (typeof entry === "string") return { app_id: entry, name: "", sample: "" };
  const appId = String(entry?.app_id ?? "").trim();
  const name = typeof entry?.name === "string" ? entry.name.trim() : "";
  const title = String(entry?.title ?? entry?.sample_title ?? "").trim();
  const artist = String(entry?.artist ?? entry?.sample_artist ?? "").trim();
  return { app_id: appId, name, sample: title && artist ? `"${title}" by ${artist}` : title || artist || "" };
}

/** @param {any} payload */
function renderAppState(payload) {
  if (typeof payload?.relay_url === "string" && payload.relay_url) state.relayUrl = payload.relay_url;
  state.live_page_share_url = typeof payload?.live_page_share_url === "string" && payload.live_page_share_url.trim()
    ? payload.live_page_share_url.trim()
    : null;
  state.refusedDir = typeof payload?.refused_dir === "string" ? payload.refused_dir : "";
  byId("header-meta").textContent = "Ready";
  renderPlayers(payload?.players, payload?.device);
  renderServices(payload?.services);
  syncButtons();
}

/** @param {any} players @param {any} device */
function renderPlayers(players, device) {
  const unknown = Array.isArray(players?.unknown) ? players.unknown : [];
  byId("unknown-count").textContent = String(unknown.length);
  const tabBadge = byId("unknown-tab-badge");
  tabBadge.textContent = String(unknown.length);
  tabBadge.hidden = unknown.length === 0;
  byId("unknown-empty").hidden = unknown.length > 0;
  const list = byId("unknown-list");
  list.replaceChildren();

  unknown.forEach((raw, idx) => {
    const item = normalizePlayer(raw);
    if (!item.app_id) return;
    const inputId = `unknown-name-${idx}`;
    const input = /** @type {HTMLInputElement} */ (el("input", { props: { id: inputId, type: "text", maxLength: 64, placeholder: "Optional friendly name" } }));
    const label = el("label", { text: "Custom display name (optional)", props: { htmlFor: inputId } });
    list.appendChild(
      el(
        "div",
        { className: "player-row" },
        el("div", { className: "player-row-top" }, el("span", { className: "player-id", text: item.app_id }), item.sample ? el("span", { className: "meta-text", text: item.sample }) : null),
        el(
          "div",
          { className: "player-controls" },
          el("div", { className: "field" }, label, input),
          makeBtn("Allow", "btn btn-primary btn-small", () => {
            const customName = input.value.trim();
            void mutateState("allow-player", customName ? { app_id: item.app_id, name: customName } : { app_id: item.app_id }, `Allowed ${item.app_id}.`);
          }),
          makeBtn("Ignore", "btn btn-small", () => void mutateState("ignore-player", { app_id: item.app_id }, `Ignored ${item.app_id}.`)),
        ),
      ),
    );
  });

  byId("default-players-note").textContent = players?.include_default_players === false ? "Built-in default players are disabled." : "Built-in default players are enabled.";
  renderConfiguredList("allowed", Array.isArray(players?.allowed) ? players.allowed : [], true);
  renderConfiguredList("ignored", Array.isArray(players?.ignored) ? players.ignored : [], false);
  /** @type {HTMLInputElement} */ (byId("device-name-input")).value = typeof device?.device === "string" ? device.device : "";
  /** @type {HTMLSelectElement} */ (byId("device-type-select")).value = typeof device?.device_type === "string" ? device.device_type : "";
}

/** @param {string} prefix @param {any[]} entries @param {boolean} isAllowed */
function renderConfiguredList(prefix, entries, isAllowed) {
  byId(`${prefix}-count`).textContent = String(entries.length);
  byId(`${prefix}-empty`).hidden = entries.length > 0;
  const container = byId(`${prefix}-list`);
  container.replaceChildren();
  for (const raw of entries) {
    const item = normalizePlayer(raw);
    if (!item.app_id) continue;
    const actions = el(
      "div",
      { className: "action-row" },
      makeBtn(isAllowed ? "Switch to Ignore" : "Switch to Allow", "btn btn-small", () =>
        void mutateState(isAllowed ? "ignore-player" : "allow-player", { app_id: item.app_id }, `Updated ${item.app_id}.`),
      ),
      makeBtn("Remove", "btn btn-small btn-danger", () => void mutateState("remove-player", { app_id: item.app_id }, `Removed ${item.app_id}.`)),
    );
    container.appendChild(
      el("div", { className: "player-row" }, el("div", { className: "player-row-top" }, el("span", { className: "player-id", text: item.name ? `${item.name} (${item.app_id})` : item.app_id }), actions)),
    );
  }
}

/** @param {any} svc */
function serviceTaskState(svc) {
  const row = Array.isArray(svc?.rows) ? svc.rows.find((p) => Array.isArray(p) && p.length >= 2 && p[0] === "task") : null;
  return String(svc?.task_state ?? row?.[1] ?? "unknown");
}

/** @param {any} svc @param {string} taskState */
function serviceBadge(svc, taskState) {
  if (taskState === "disabled") return { label: "Paused", cls: "badge badge-info" };
  if (taskState === "absent") return { label: "Not Installed", cls: "badge badge-warn" };
  if (svc?.exit_code === 0) return { label: "Running", cls: "badge badge-ok" };
  return { label: "Attention", cls: "badge badge-danger" };
}

/** @param {any} services */
function renderServices(services) {
  const grid = byId("services-grid");
  grid.replaceChildren();
  for (const entry of SERVICE_ORDER) {
    const svc = services?.[entry.id] ?? {};
    const taskState = serviceTaskState(svc);
    const badge = serviceBadge(svc, taskState);
    const dl = el("dl", { className: "metrics-list" });
    const addMetric = (/** @type {string} */ k, /** @type {string} */ v) => dl.append(el("dt", { text: k }), el("dd", { text: v }));
    addMetric("Task", taskState);
    if (typeof svc.summary === "string" && svc.summary) addMetric("Health", svc.summary);
    if (Array.isArray(svc.rows)) {
      for (const pair of svc.rows) {
        if (Array.isArray(pair) && pair.length >= 2 && pair[0] !== "task") addMetric(String(pair[0]), String(pair[1]));
      }
    }
    if (entry.id === "windows_adapter") {
      if (Array.isArray(svc.active_players)) addMetric("Active players", String(svc.active_players.length));
      if (svc.queue_depth !== undefined) addMetric("Queue depth", String(svc.queue_depth));
      if (svc.refused_count !== undefined) addMetric("Refused", String(svc.refused_count));
      if (typeof svc.last_error === "string" && svc.last_error) addMetric("Last error", svc.last_error);
    }

    const actions = el("div", { className: "action-row" });
    for (const [op, label, cls] of SERVICE_OPS) actions.appendChild(makeBtn(label, cls, () => void handleServiceAction(entry.id, entry.title, op)));
    if (entry.id === "windows_adapter" && Number(svc.refused_count ?? 0) > 0 && state.refusedDir) {
      actions.appendChild(makeBtn("Reveal Refused Folder", "btn btn-small", () => void guardError(async () => { await callNative("reveal", { path: state.refusedDir }); })));
    }
    grid.appendChild(
      el("section", { className: "card" }, el("div", { className: "card-header" }, el("h3", { text: entry.title }), el("span", { className: badge.cls, text: badge.label })), dl, actions),
    );
  }
}

/** @param {string} action @param {Record<string, unknown>} req @param {string} okText */
const mutateState = (action, req, okText) => guardError(async () => {
  const reply = await withUserAction(() => postToHost(action, req));
  renderAppState(reply);
  showStatus(typeof reply?.message === "string" ? reply.message : okText);
});

/** @param {string} id @param {string} title @param {string} op */
const handleServiceAction = (id, title, op) => guardError(async () => {
  if (op === "uninstall") {
    const choice = await callNative("confirm", {
      title: `Uninstall ${title}?`,
      message: `Remove the ${title} scheduled task? Local data and config files will be kept.`,
    });
    if (!choice?.confirmed) return;
  }
  await mutateState("service-action", { service: id, operation: op }, `${title}: ${op} complete.`);
});

const loadState = () => withUserAction(() => postToHost("get-state", {})).then(renderAppState, (err) => {
  byId("header-meta").textContent = "Error";
  showError(errorMessage(err));
});

/** @param {Record<string, unknown>} req */
const sendLyricsOffset = (req) => guardError(async () => {
  if (!state.currentTrackKey) return;
  const reply = await withUserAction(() => postToHost("lyrics-offset", { key: state.currentTrackKey, ...req }));
  if (reply && reply.ok === false) { showError(reply.detail || "Could not update lyrics timing."); return; }
  showStatus(reply?.detail || "Updated lyrics timing.");
  await pollNowPlaying();
});

const handleNeverSearchLyrics = () => guardError(async () => {
  if (!state.currentTrackKey) return;
  const choice = await callNative("confirm", {
    title: "Never search lyrics for this track?",
    message: "ListenSmith will stop looking up online lyrics for this track. This setting is one-way.",
  });
  if (!choice?.confirmed) return;
  const reply = await withUserAction(() => postToHost("lyrics-never-search", { key: state.currentTrackKey }));
  if (reply && reply.ok === false) { showError(reply.detail || "Could not disable lyric search."); return; }
  showStatus(reply?.detail || "Disabled lyric search for this track.");
  await pollNowPlaying();
});

const handleCopyLiveLink = () => guardError(async () => {
  if (!state.live_page_share_url) return;
  await navigator.clipboard.writeText(state.live_page_share_url);
  showStatus("Copied Live Page link to clipboard.");
});

const handleExport = () => guardError(async () => {
  const picked = await callNative("choose-folder", { title: "Choose destination folder for handoff export" });
  if (!picked?.path) return;
  const since = /** @type {HTMLInputElement} */ (byId("export-since-input")).value.trim();
  const reply = await withUserAction(() => postToHost("store-export", since ? { parent_dir: picked.path, since } : { parent_dir: picked.path }));
  byId("export-result").textContent = reply?.summary || `Exported to ${reply?.output_dir ?? picked.path}`;
  showStatus("Handoff bundle exported.");
});

const handleImport = () => guardError(async () => {
  const picked = await callNative("choose-folder", { title: "Choose handoff bundle folder to import" });
  if (!picked?.path) return;
  const reply = await withUserAction(() => postToHost("store-import", { input_dir: picked.path }));
  byId("import-result").textContent = reply?.summary || "Handoff bundle imported.";
  showStatus("Handoff bundle imported.");
  await loadState();
});

const handleRunRecap = () => guardError(async () => {
  const win = /** @type {HTMLSelectElement} */ (byId("recap-window-select")).value || "month";
  const reply = await withUserAction(() => postToHost("run-recap", { window: win }));
  if (typeof reply?.path === "string" && reply.path) {
    await callNative("open-file", { path: reply.path });
    byId("recap-result").textContent = `Opened recap: ${reply.path}`;
    showStatus("Recap generated and opened.");
  }
});

const handleValidateRecord = () => guardError(async () => {
  const picked = await callNative("choose-file", { title: "Choose a JSON listen record to validate" });
  if (!picked?.path) return;
  const reply = await withUserAction(() => postToHost("store-validate", { path: picked.path }));
  const listEl = byId("validate-findings");
  listEl.replaceChildren();
  const findings = Array.isArray(reply?.findings) ? reply.findings : [];
  if (reply?.valid) {
    listEl.hidden = true;
    byId("validate-result").textContent = `Valid record: ${picked.path}`;
    showStatus("Record passed contract validation.");
    return;
  }
  byId("validate-result").textContent = `Invalid record (${findings.length} finding(s)): ${picked.path}`;
  for (const f of findings) {
    const text = typeof f === "string" ? f : f?.path ? `${f.path}: ${f.message ?? ""}` : String(f?.message ?? JSON.stringify(f));
    listEl.appendChild(el("li", { text }));
  }
  listEl.hidden = findings.length === 0;
  showError("Record failed contract validation.");
});

const openLivePage = () => void guardError(async () => { await callNative("open-url", { url: state.relayUrl || DEFAULT_RELAY_URL }); });

for (const btn of tabButtons) {
  btn.addEventListener("click", () => { if (btn.dataset.tab) selectTab(btn.dataset.tab); });
  btn.addEventListener("keydown", (event) => {
    const cur = tabButtons.indexOf(btn);
    /** @type {Record<string, number>} */
    const map = { ArrowRight: (cur + 1) % tabButtons.length, ArrowLeft: (cur - 1 + tabButtons.length) % tabButtons.length, Home: 0, End: tabButtons.length - 1 };
    const next = map[event.key];
    if (next !== undefined) {
      event.preventDefault();
      const target = tabButtons[next];
      if (target?.dataset.tab) { selectTab(target.dataset.tab); target.focus(); }
    }
  });
}

/** @type {Array<[string, () => void]>} */
const clickBindings = [
  ["open-live-btn", openLivePage],
  ["np-open-live-btn", openLivePage],
  ["np-copy-live-btn", () => void handleCopyLiveLink()],
  ["refresh-all-btn", () => { void loadState(); void pollNowPlaying(); }],
  ["services-refresh-btn", () => void loadState()],
  ["np-earlier-btn", () => void sendLyricsOffset({ delta_ms: LYRICS_STEP_MS })],
  ["np-later-btn", () => void sendLyricsOffset({ delta_ms: -LYRICS_STEP_MS })],
  ["np-reset-offset-btn", () => void sendLyricsOffset({ reset: true })],
  ["np-never-search-btn", () => void handleNeverSearchLyrics()],
  ["export-btn", () => void handleExport()],
  ["import-btn", () => void handleImport()],
  ["recap-btn", () => void handleRunRecap()],
  ["validate-btn", () => void handleValidateRecord()],
];
for (const [id, fn] of clickBindings) byId(id).addEventListener("click", fn);

byId("device-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const device = /** @type {HTMLInputElement} */ (byId("device-name-input")).value.trim();
  const deviceType = /** @type {HTMLSelectElement} */ (byId("device-type-select")).value.trim();
  void mutateState("save-device", { device: device || null, device_type: deviceType || null }, "Saved device metadata.");
});

document.addEventListener("visibilitychange", () => { if (!document.hidden && state.activeTab === "now-playing") void pollNowPlaying(); });
setInterval(() => void pollNowPlaying(), POLL_INTERVAL_MS);
void loadState();
void pollNowPlaying();
