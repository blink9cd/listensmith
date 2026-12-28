"""HTML and JS fragment for the Studio Compare & Share tab.

Entry point assumptions: imported by `st_ui.py` with `src/` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

COMPARE_TAB_BUTTON: Final = '<button id="tab-btn-compare" class="btn" data-tab="compare" role="tab" aria-controls="tab-compare" aria-selected="false" tabindex="-1">Compare &amp; Share</button>'

COMPARE_TAB_SECTION: Final = """  <section id="tab-compare" class="tab" role="tabpanel" aria-labelledby="tab-btn-compare">
    <div class="panel">
      <h2>Taste Card &amp; Friend Blend</h2>
      <div class="form-grid">
        <label>Your Label <input type="text" id="cmp-label" value="My Library"></label>
        <label>Friend taste-card.json <input type="file" id="cmp-file" accept=".json"></label>
        <label>Last.fm user (optional) <input type="text" id="cmp-lfm-user" placeholder="public username"></label>
        <label>Last.fm API key <input type="password" id="cmp-lfm-key" placeholder="optional if env set"></label>
        <label>ListenBrainz user (optional) <input type="text" id="cmp-lb-user" placeholder="public username"></label>
        <label>Export top <input type="number" id="cmp-export-top" value="50" min="1"></label>
        <label>Match top <input type="number" id="cmp-match-top" value="10" min="1"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="cmp-run-btn">Compare Taste</button>
        <button class="btn" id="cmp-export-btn">Download taste-card.json</button>
      </div>
      <div id="cmp-output" class="status" role="status" aria-live="polite"></div>
    </div>
    <div class="panel">
      <h2>Offline Share Cards (SVG)</h2>
      <div class="form-grid">
        <label>Collage grid
          <select id="vis-grid"><option value="3">3x3 Album Collage</option><option value="5">5x5 Album Collage</option></select>
        </label>
        <label>Receipt tracks (1–20) <input type="number" id="vis-top" value="10" min="1" max="20"></label>
        <label>Title (optional) <input type="text" id="vis-title" placeholder="Custom card heading"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="vis-collage-btn">Preview Collage</button>
        <button class="btn" id="vis-receipt-btn">Preview 9:16 Receipt</button>
        <a id="vis-download" class="btn hidden" download="listensmith-card.svg">Download SVG</a>
      </div>
      <div id="vis-preview" class="status" role="status" aria-live="polite"></div>
    </div>
  </section>"""

COMPARE_TAB_SCRIPT: Final = """
let lastVisBlobUrl = null;

function clearVisBlob(dl) {
  if (lastVisBlobUrl) {
    URL.revokeObjectURL(lastVisBlobUrl);
    lastVisBlobUrl = null;
  }
  dl.removeAttribute("href");
  dl.classList.add("hidden");
}

$("cmp-export-btn").addEventListener("click", () => withBusy($("cmp-export-btn"), async () => {
  const qs = new URLSearchParams({
    label: $("cmp-label").value || "My Library",
    top: $("cmp-export-top").value || "50",
  });
  const r = await apiJson("/api/compare/card?" + qs.toString());
  const out = $("cmp-output");
  if (!r.ok) { setStatusMode(out, "status err", r.error || "Export failed."); return; }
  const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "taste-card.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  setStatusMode(out, "status ok", `Exported taste-card.json (${r.data.total_plays} plays).`);
}));

$("cmp-run-btn").addEventListener("click", () => withBusy($("cmp-run-btn"), async () => {
  const out = $("cmp-output");
  setStatusMode(out, "status", "Comparing…");
  const body = {
    label: $("cmp-label").value || "My Library",
    top: Number($("cmp-match-top").value || 10),
  };
  const file = $("cmp-file").files[0];
  if (file) {
    body.card_json = await file.text();
  } else if ($("cmp-lfm-user").value.trim()) {
    body.lastfm_username = $("cmp-lfm-user").value.trim();
    body.api_key = $("cmp-lfm-key").value.trim();
  } else if ($("cmp-lb-user").value.trim()) {
    body.listenbrainz_username = $("cmp-lb-user").value.trim();
  }
  const r = await apiJson("/api/compare/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) { setStatusMode(out, "status err", r.error || "Compare failed."); return; }
  setReportMode(out, renderCompareMatchView(r.data));
}));

async function loadVisual(kind, btn) {
  return withBusy(btn, async () => {
    const prev = $("vis-preview");
    const dl = $("vis-download");
    const qs = new URLSearchParams({ label: $("cmp-label").value || "My Library" });
    if (kind === "collage") qs.set("grid", $("vis-grid").value || "3");
    if (kind === "receipt" && $("vis-top").value) qs.set("top", $("vis-top").value);
    const titleVal = $("vis-title").value.trim();
    if (titleVal) qs.set("title", titleVal);
    const url = `/api/compare/${kind}?` + qs.toString();
    let res;
    try {
      res = await fetch(url);
    } catch (err) {
      setStatusMode(prev, "status err", (err && err.message) ? err.message : "Network error.");
      clearVisBlob(dl);
      return;
    }
    if (!res.ok) {
      const text = await res.text();
      let msg = `Render failed (HTTP ${res.status}).`;
      try { const j = JSON.parse(text); if (j && j.error) msg = j.error; } catch {}
      setStatusMode(prev, "status err", msg);
      clearVisBlob(dl);
      return;
    }
    const svg = await res.text();
    clearVisBlob(dl);
    const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    lastVisBlobUrl = URL.createObjectURL(blob);
    const img = document.createElement("img");
    img.src = lastVisBlobUrl;
    img.alt = kind === "collage" ? "Album collage preview" : "Listening receipt preview";
    setReportMode(prev);
    prev.replaceChildren(img);
    dl.href = lastVisBlobUrl;
    dl.download = `listensmith-${kind}.svg`;
    dl.classList.remove("hidden");
  });
}
$("vis-collage-btn").addEventListener("click", () => loadVisual("collage", $("vis-collage-btn")));
$("vis-receipt-btn").addEventListener("click", () => loadVisual("receipt", $("vis-receipt-btn")));
"""
