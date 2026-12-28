"""Core client-side JavaScript for Listensmith Studio (served at `GET /studio.js`).

Kept separate from `st_ui.py` so every Studio UI module stays well under the 500-line bar
and `Content-Security-Policy` can enforce `script-src 'self'` without `'unsafe-inline'`.

Entry point assumptions: imported only by `st_ui.py` with `src/` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

STUDIO_CORE_SCRIPT: Final = """
const $ = (id) => document.getElementById(id);
const DISCOVER_TOP_DEFAULTS = {
  "on-this-day": "5",
  forgotten: "10",
  albums: "10",
  skips: "10",
};
let activeDiscover = "on-this-day";
let discTopEdited = false;
let lastSuggestions = [];

__HUMAN_RENDERERS__

function setStatusMode(el, className, text) {
  el.className = className;
  el.setAttribute("role", "status");
  el.setAttribute("aria-live", "polite");
  el.textContent = text;
}

function setReportMode(el, html) {
  el.className = "report-area";
  el.removeAttribute("role");
  el.removeAttribute("aria-live");
  if (html !== undefined) el.innerHTML = html;
}

async function refreshHealth() {
  const r = await apiJson("/api/health");
  if (!r.ok || !r.data) {
    $("health-pill").textContent = r.error ? `Error: ${r.error}` : "Disconnected";
    return;
  }
  const data = r.data;
  $("health-pill").textContent = data.store_exists
    ? `${data.play_count} plays · v${data.version}`
    : `New store · v${data.version}`;
}

function wireTablist(selector, onActivate) {
  const buttons = [...document.querySelectorAll(selector)];
  const activate = (btn, moveFocus) => {
    buttons.forEach((b) => {
      const selected = b === btn;
      b.classList.toggle("active", selected);
      b.setAttribute("aria-selected", selected ? "true" : "false");
      b.setAttribute("tabindex", selected ? "0" : "-1");
    });
    if (moveFocus) btn.focus();
    onActivate(btn);
  };
  buttons.forEach((btn, idx) => {
    btn.addEventListener("click", () => activate(btn, false));
    btn.addEventListener("keydown", (ev) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(ev.key)) return;
      ev.preventDefault();
      let nextIdx = idx;
      if (ev.key === "ArrowRight") nextIdx = (idx + 1) % buttons.length;
      else if (ev.key === "ArrowLeft") nextIdx = (idx - 1 + buttons.length) % buttons.length;
      else if (ev.key === "Home") nextIdx = 0;
      else if (ev.key === "End") nextIdx = buttons.length - 1;
      activate(buttons[nextIdx], true);
    });
  });
}

wireTablist('nav[role="tablist"] button[role="tab"]', (btn) => {
  document.querySelectorAll("section.tab").forEach((t) => t.classList.remove("active"));
  $("tab-" + btn.dataset.tab).classList.add("active");
});

function updateImportControls() {
  const src = $("imp-source").value;
  const isSpotify = src === "spotify";
  $("ctrl-imp-minsec").classList.toggle("hidden", !isSpotify);
  $("ctrl-imp-podcasts").classList.toggle("hidden", !isSpotify);
  const accepts = { spotify: ".zip,.json", "apple-music": ".zip,.csv", ytm: ".zip,.json", lastfm: ".json" };
  $("imp-file").accept = accepts[src] || "";
}
$("imp-source").addEventListener("change", updateImportControls);

$("imp-upload-btn").addEventListener("click", () => withBusy($("imp-upload-btn"), async () => {
  const file = $("imp-file").files[0];
  const st = $("imp-upload-status");
  if (!file) { st.className = "status err"; st.textContent = "Choose a file first."; return; }
  st.className = "status"; st.textContent = "Importing…";
  const qs = new URLSearchParams({
    source: $("imp-source").value,
    filename: file.name,
    min_seconds: $("imp-min-sec").value || "30",
    include_podcasts: $("imp-podcasts").checked ? "1" : "0",
    dry_run: $("imp-dry").checked ? "1" : "0",
  });
  const r = await apiJson("/api/import/upload?" + qs.toString(), { method: "POST", body: file });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Import failed."; return; }
  showImportSummary(st, r.data);
  refreshHealth();
}));

$("lfm-fetch-btn").addEventListener("click", () => withBusy($("lfm-fetch-btn"), async () => {
  const st = $("lfm-status");
  st.className = "status"; st.textContent = "Fetching Last.fm archive…";
  const r = await apiJson("/api/import/lastfm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: $("lfm-user").value,
      api_key: $("lfm-key").value,
      date_from: $("lfm-from").value,
      date_to: $("lfm-to").value,
      dry_run: $("lfm-dry").checked,
    }),
  });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Fetch failed."; return; }
  showImportSummary(st, r.data);
  refreshHealth();
}));

async function scanCleanup(prefix = "", isError = false) {
  const st = $("cln-status");
  if (!prefix) { st.className = "status"; st.textContent = "Scanning store…"; }
  const r = await apiJson("/api/insights/cleanup?window_seconds=" + encodeURIComponent($("cln-window").value || "120"));
  if (!r.ok || !r.data) {
    lastSuggestions = [];
    $("cln-table").classList.add("hidden");
    $("cln-body").innerHTML = "";
    st.className = "status err";
    const scanErr = r.error || "Scan failed.";
    st.textContent = prefix ? `${prefix} (Refresh scan failed: ${scanErr})` : scanErr;
    return;
  }
  lastSuggestions = r.data.suggestions || [];
  $("cln-all").checked = true;
  st.className = isError ? "status err" : "status ok";
  st.textContent = isError
    ? `${prefix} (${lastSuggestions.length} suggestion(s) remaining).`
    : `${prefix ? prefix + " " : ""}Scanned ${r.data.total_plays} plays — ${lastSuggestions.length} suggestion(s).`;
  const tbl = $("cln-table");
  const body = $("cln-body");
  if (!lastSuggestions.length) { tbl.classList.add("hidden"); body.innerHTML = ""; return; }
  tbl.classList.remove("hidden");
  body.innerHTML = lastSuggestions.map((s, idx) => `
    <tr>
      <td><input type="checkbox" class="cln-pick" data-idx="${idx}" aria-label="Select suggestion for ${esc(s.artist)} — ${esc(s.track)}" checked></td>
      <td><span class="pill">${esc(s.rule)}</span></td>
      <td>${esc(s.artist)}</td>
      <td>${esc(s.track)}</td>
      <td>${esc(s.kind === "amend" ? formatAmend(s.amend) : "ignore")}</td>
      <td>${esc(s.reason)}</td>
    </tr>`).join("");
}

async function loadCorrections(prefix = "") {
  const st = $("cor-status");
  if (!prefix) { st.className = "status"; st.textContent = "Loading corrections…"; }
  const r = await apiJson("/api/corrections");
  if (!r.ok || !r.data) {
    $("cor-table").classList.add("hidden");
    $("cor-body").innerHTML = "";
    st.className = "status err";
    const loadErr = r.error || "Failed to load corrections.";
    st.textContent = prefix ? `${prefix} (Refresh corrections failed: ${loadErr})` : loadErr;
    return;
  }
  const list = (r.data.corrections || []).slice().reverse();
  const activeCount = list.filter((c) => c.undone_at === null).length;
  st.className = "status ok";
  st.textContent = `${prefix ? prefix + " " : ""}${list.length} correction(s) recorded (${activeCount} active).`;
  const tbl = $("cor-table");
  const body = $("cor-body");
  if (!list.length) { tbl.classList.add("hidden"); body.innerHTML = ""; return; }
  tbl.classList.remove("hidden");
  body.innerHTML = list.map((c) => `
    <tr>
      <td><span class="pill">${c.undone_at === null ? "active" : "undone"}</span></td>
      <td>${esc(c.kind)}</td>
      <td>${esc(c.submission_client)} / ${esc(c.play_id)}</td>
      <td>${esc(c.kind === "amend" ? formatAmend(c.amend) : "ignore")}</td>
      <td>${c.undone_at === null ? `<button class="btn sm cor-undo" data-id="${esc(c.id)}">Undo</button>` : "—"}</td>
    </tr>`).join("");
  body.querySelectorAll(".cor-undo").forEach((btn) => {
    btn.addEventListener("click", () => withBusy(btn, async () => {
      const ur = await apiJson("/api/corrections/undo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: btn.dataset.id }),
      });
      if (!ur.ok) { st.className = "status err"; st.textContent = ur.error || "Undo failed."; return; }
      refreshHealth();
      await loadCorrections("Undid correction.");
      await scanCleanup();
    }));
  });
}

$("cln-scan-btn").addEventListener("click", () => withBusy($("cln-scan-btn"), () => scanCleanup()));
$("cor-load-btn").addEventListener("click", () => withBusy($("cor-load-btn"), () => loadCorrections()));
$("cln-all").addEventListener("change", (e) => {
  document.querySelectorAll(".cln-pick").forEach((c) => { c.checked = e.target.checked; });
});
$("cln-apply-btn").addEventListener("click", () => withBusy($("cln-apply-btn"), async () => {
  const picks = [];
  document.querySelectorAll(".cln-pick:checked").forEach((c) => {
    const item = lastSuggestions[Number(c.dataset.idx)];
    if (item) picks.push([item.submission_client, item.play_id]);
  });
  const st = $("cln-status");
  if (!picks.length) { st.className = "status err"; st.textContent = "Select at least one suggestion."; return; }
  const r = await apiJson("/api/insights/cleanup/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ window_seconds: Number($("cln-window").value || 120), selected: picks }),
  });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Apply failed."; return; }
  const applied = r.data.applied || {};
  const failed = applied.failed || [];
  const summary = failed.length
    ? `Applied ${applied.count || 0} rule(s); ${failed.length} failed: ${failed.slice(0, 3).join("; ")}`
    : `Applied ${applied.count || 0} undoable store_correct rule(s).`;
  refreshHealth();
  await scanCleanup(summary, failed.length > 0);
  await loadCorrections();
}));

$("disc-top").addEventListener("input", () => { discTopEdited = true; });

function updateDiscoverControls() {
  if (!discTopEdited) {
    $("disc-top").value = DISCOVER_TOP_DEFAULTS[activeDiscover] || "10";
  }
  $("ctrl-date").classList.toggle("hidden", !["on-this-day", "forgotten"].includes(activeDiscover));
  $("ctrl-incyear").classList.toggle("hidden", activeDiscover !== "on-this-day");
  $("ctrl-quiet").classList.toggle("hidden", activeDiscover !== "forgotten");
  $("ctrl-minplays").classList.toggle("hidden", activeDiscover !== "forgotten");
  $("ctrl-mintracks").classList.toggle("hidden", activeDiscover !== "albums");
  $("ctrl-maxgap").classList.toggle("hidden", activeDiscover !== "albums");
  $("ctrl-minatt").classList.toggle("hidden", activeDiscover !== "skips");
}

wireTablist('.subtabs[role="tablist"] button[role="tab"]', (btn) => {
  activeDiscover = btn.dataset.sub;
  updateDiscoverControls();
  setStatusMode($("disc-output"), "status", "Click Load View to run this report.");
});

$("disc-run-btn").addEventListener("click", () => withBusy($("disc-run-btn"), async () => {
  const out = $("disc-output");
  const qs = new URLSearchParams();
  if ($("disc-top").value) qs.set("top", $("disc-top").value);
  if ($("disc-date").value) qs.set("date", $("disc-date").value);
  if (activeDiscover === "on-this-day") {
    qs.set("include_target_year", $("disc-incyear").checked ? "1" : "0");
  } else if (activeDiscover === "forgotten") {
    qs.set("quiet_days", $("disc-quiet").value || "365");
    qs.set("min_plays", $("disc-minplays").value || "10");
  } else if (activeDiscover === "albums") {
    qs.set("min_tracks", $("disc-mintracks").value || "4");
    qs.set("max_gap_minutes", $("disc-maxgap").value || "15");
  } else if (activeDiscover === "skips") {
    qs.set("min_attempts", $("disc-minatt").value || "3");
  }
  const r = await apiJson(`/api/insights/${activeDiscover}?` + qs.toString());
  if (!r.ok || !r.data) { setStatusMode(out, "status err", r.error || "Failed to load."); return; }
  setReportMode(out, renderDiscoverView(activeDiscover, r.data));
}));

$("enr-run-btn").addEventListener("click", () => withBusy($("enr-run-btn"), async () => {
  const st = $("enr-status");
  st.className = "status"; st.textContent = "Refreshing local enrichment cache…";
  const r = await apiJson("/api/lastfm/enrich", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      api_key: $("enr-key").value,
      max_artists: Number($("enr-max").value || 100),
      ttl_days: Number($("enr-ttl").value || 30),
    }),
  });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Sync failed."; return; }
  const errs = r.data.errors || [];
  const hasIssues = (r.data.failed || 0) > 0 || errs.length > 0;
  st.className = hasIssues ? "status err" : "status ok";
  const errNote = errs.length ? ` — errors (${errs.length}): ${errs.slice(0, 3).join("; ")}` : "";
  st.textContent = `Checked ${r.data.checked}: ${r.data.fetched} fetched, ${r.data.cached} cached, ${r.data.failed} failed.${errNote}`;
}));

$("enr-stats-btn").addEventListener("click", () => withBusy($("enr-stats-btn"), async () => {
  const out = $("enr-output");
  const qs = new URLSearchParams({ top: $("enr-top").value || "10" });
  const r = await apiJson("/api/lastfm/stats?" + qs.toString());
  if (!r.ok || !r.data) { setStatusMode(out, "status err", r.error || "Failed to load stats."); return; }
  setReportMode(out, renderEnrichStatsView(r.data));
}));

$("brg-run-btn").addEventListener("click", () => withBusy($("brg-run-btn"), async () => {
  const st = $("brg-status");
  st.className = "status"; st.textContent = "Running bridge sync…";
  const r = await apiJson("/api/lastfm/bridge", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      api_key: $("brg-key").value,
      api_secret: $("brg-sec").value,
      session_key: $("brg-sk").value,
      lb_token: $("brg-lb").value,
      since: $("brg-since").value,
      dry_run: $("brg-dry").checked,
    }),
  });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Bridge failed."; return; }
  const targets = r.data.targets || [];
  const hasIssues = targets.some((t) => (t.queued_retry || 0) > 0 || (t.errors && t.errors.length > 0));
  st.className = hasIssues ? "status err" : "status ok";
  const prefix = r.data.dry_run ? "(dry-run) " : "";
  st.textContent = prefix + targets.map((t) => {
    const errs = t.errors || [];
    const errNote = errs.length ? `; errors (${errs.length}): ${errs.slice(0, 3).join("; ")}` : "";
    return `${t.target}: ${t.pending} pending, ${t.sent} sent, ${t.queued_retry || 0} queued retry${errNote}`;
  }).join(" · ");
}));

updateImportControls();
updateDiscoverControls();
refreshHealth();
__COMPARE_SCRIPT__
__SETUP_SCRIPT__
"""
