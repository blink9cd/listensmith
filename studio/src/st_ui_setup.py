"""HTML and JS fragment for the Studio Setup & Doctor tab.

Entry point assumptions: imported by `st_ui.py` with `src/` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

SETUP_TAB_BUTTON: Final = '<button id="tab-btn-setup" class="btn" data-tab="setup" role="tab" aria-controls="tab-setup" aria-selected="false" tabindex="-1">Setup &amp; Doctor</button>'

SETUP_TAB_SECTION: Final = """  <section id="tab-setup" class="tab" role="tabpanel" aria-labelledby="tab-btn-setup">
    <div class="panel">
      <h2>Guided Setup &amp; Environment Check</h2>
      <div class="actions-bar">
        <button class="btn primary" id="stp-init-btn">Initialize Store &amp; Token</button>
        <button class="btn" id="stp-refresh-btn">Re-check Environment</button>
      </div>
      <div id="stp-status" class="status" role="status" aria-live="polite">Click Re-check Environment to inspect your local setup.</div>
      <div id="stp-players" class="kpis"></div>
    </div>
  </section>"""

SETUP_TAB_SCRIPT: Final = """
function renderSetup(status) {
  const st = $("stp-status");
  if (status.store_error) {
    st.className = "status err";
    st.textContent = `Store error: ${status.store_error} · Write token: ${status.token_exists ? "ready" : "missing"}`;
  } else {
    st.className = status.ready ? "status ok" : "status";
    st.textContent = `Store: ${status.store_exists ? status.play_count + " plays" : "not initialized"} · Write token: ${status.token_exists ? "ready" : "missing"}`;
  }
  $("stp-players").innerHTML = (status.players || []).map((p) => `
    <div class="kpi">
      <div class="val" style="font-size:1rem">${esc(p.name)}</div>
      <div class="lbl">${p.installed ? "Detected" : "Not detected"}</div>
    </div>`).join("");
}

async function refreshSetup() {
  const r = await apiJson("/api/setup/status");
  const st = $("stp-status");
  if (!r.ok || !r.data) {
    st.className = "status err";
    st.textContent = r.error || "Failed to inspect setup.";
    return;
  }
  renderSetup(r.data);
}

$("stp-refresh-btn").addEventListener("click", () => withBusy($("stp-refresh-btn"), refreshSetup));
$("stp-init-btn").addEventListener("click", () => withBusy($("stp-init-btn"), async () => {
  const st = $("stp-status");
  st.className = "status"; st.textContent = "Initializing store and write token…";
  const r = await apiJson("/api/setup/init", { method: "POST", body: "{}" });
  if (!r.ok || !r.data) { st.className = "status err"; st.textContent = r.error || "Init failed."; return; }
  renderSetup(r.data.status);
  refreshHealth();
}));
refreshSetup();
"""
