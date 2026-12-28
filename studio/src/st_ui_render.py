"""Human-readable JS visual renderers for Discover, Last.fm Stats, and Compare Blend.

Replaces raw JSON `<pre>` blocks with Recap-styled KPI cards, `.era-chip` grids,
`.track-num` ranked lists, and `.bar-row` meters.

Entry point assumptions: imported by `st_ui.py` with `src/` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

HUMAN_RENDERERS_SCRIPT: Final = """
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function apiJson(url, opts) {
  let res;
  try {
    res = await fetch(url, opts);
  } catch (err) {
    return { ok: false, status: 0, data: null, error: (err && err.message) ? err.message : "Network error." };
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    return { ok: false, status: res.status, data: null, error: `HTTP ${res.status}: non-JSON response.` };
  }
  if (!res.ok) {
    const msg = (data && data.error) ? data.error : `Request failed (HTTP ${res.status}).`;
    return { ok: false, status: res.status, data, error: msg };
  }
  return { ok: true, status: res.status, data, error: null };
}

async function withBusy(btn, fn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } finally { if (btn) btn.disabled = false; }
}

function formatAmend(amend) {
  if (!amend || typeof amend !== "object") return "ignore";
  return Object.entries(amend).map(([k, v]) => {
    const val = v === null ? "(removed)" : (typeof v === "object" ? JSON.stringify(v) : String(v));
    return `${k} → ${val}`;
  }).join(", ");
}

function showImportSummary(el, data) {
  const skipped = Object.entries(data.skipped || {}).filter(([, v]) => v > 0).map(([k, v]) => `${k}: ${v}`);
  const parts = [
    `${data.source}${data.dry_run ? " (dry-run)" : ""}: ${data.parsed} parsed`,
    `${data.accepted} accepted`,
    `${data.repeats} repeats`,
  ];
  if (data.conflicts) parts.push(`${data.conflicts} conflicts`);
  if (data.refused) parts.push(`${data.refused} refused`);
  if (skipped.length) parts.push(`skipped (${skipped.join(", ")})`);
  const errs = data.errors || [];
  if (errs.length) parts.push(`errors (${errs.length}): ${errs.slice(0, 3).join("; ")}`);
  const hasIssues = (data.refused || 0) > 0 || (data.conflicts || 0) > 0 || errs.length > 0;
  el.className = hasIssues ? "status err" : "status ok";
  el.textContent = parts.join(", ") + ".";
}

function renderBars(rows, fillGrad) {
  if (!rows.length) return `<p class="meta">No data matched the current filters.</p>`;
  return rows.map((r) => `
    <div class="bar-row">
      <div class="bar-label" title="${esc(r.label)}">${esc(r.label)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, Math.max(2, r.pct))}%;background:${fillGrad}"></div></div>
      <div class="bar-val">${esc(r.value)}</div>
    </div>`).join("");
}

function renderDiscoverView(kind, data) {
  if (kind === "on-this-day") {
    const years = data.years || [];
    if (!years.length) return `<p class="meta">No plays recorded on ${esc(String(data.month).padStart(2, "0"))}-${esc(String(data.day).padStart(2, "0"))} in prior years.</p>`;
    return years.map((yr) => `
      <div class="subcard">
        <div class="subcard-head"><strong>${esc(yr.year)}</strong><span class="pill">${esc(yr.total_plays)} plays</span></div>
        <div class="era-grid">${(yr.top_artists || []).map((a) => `<div class="era-chip"><div class="era-artist">${esc(a.name)}</div><div class="era-sub">${esc(a.plays)} plays</div></div>`).join("")}</div>
        ${(yr.top_tracks || []).length ? `<ol class="ranked">${yr.top_tracks.map((t, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(t.track)}</strong><span class="sub">${esc(t.artist)}</span></div><span class="pill">${esc(t.plays)}</span></li>`).join("")}</ol>` : ""}
      </div>`).join("");
  }
  if (kind === "forgotten") {
    const arts = data.artists || [];
    const albs = data.albums || [];
    if (!arts.length && !albs.length) return `<p class="meta">No forgotten favorites matched (>= ${esc(data.min_plays)} plays, quiet >= ${esc(data.quiet_days)} days).</p>`;
    return `<div class="grid2">
      <div class="subcard"><h3>Forgotten Artists</h3>${arts.length ? `<ol class="ranked">${arts.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.artist)}</strong><span class="sub">Last played ${esc(a.last_played_date)} · ${esc(a.days_since)}d quiet</span></div><span class="pill">${esc(a.lifetime_plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">None matched.</p>`}</div>
      <div class="subcard"><h3>Forgotten Albums</h3>${albs.length ? `<ol class="ranked">${albs.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.album)}</strong><span class="sub">${esc(a.artist)} · ${esc(a.days_since)}d quiet</span></div><span class="pill">${esc(a.lifetime_plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">None matched.</p>`}</div>
    </div>`;
  }
  if (kind === "albums") {
    const pct = Math.round((data.session_share || 0) * 1000) / 10;
    const albs = data.top_albums || [];
    return `
      <div class="kpis">
        <div class="kpi"><div class="val">${esc(data.style_label)}</div><div class="lbl">Listening Style</div></div>
        <div class="kpi"><div class="val">${pct}%</div><div class="lbl">${esc(data.session_plays)} of ${esc(data.total_counted_plays)} plays</div></div>
        <div class="kpi"><div class="val">${esc(data.session_count)}</div><div class="lbl">Full-Album Sessions</div></div>
      </div>
      <div class="bar-track" style="height:12px;margin:10px 0 16px"><div class="bar-fill" style="width:${pct}%;background:linear-gradient(90deg,#f59e0b,#ec4899)"></div></div>
      ${albs.length ? `<h3>Top Full-Album Listens</h3><ol class="ranked">${albs.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.album)}</strong><span class="sub">${esc(a.artist)}</span></div><span class="pill">${esc(a.sessions)} sessions · ${esc(a.total_plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">No consecutive full-album sessions found yet.</p>`}`;
  }
  const pct = Math.round((data.overall_skip_rate || 0) * 1000) / 10;
  const tracks = (data.top_skipped_tracks || []).map((t) => ({
    label: `${t.track} — ${t.artist}`,
    pct: Math.round((t.skip_rate || 0) * 1000) / 10,
    value: `${t.skips}/${t.attempts} (${Math.round((t.skip_rate || 0) * 100)}%)`,
  }));
  const artists = (data.top_skipped_artists || []).map((a) => ({
    label: a.artist,
    pct: Math.round((a.skip_rate || 0) * 1000) / 10,
    value: `${a.skips}/${a.attempts} (${Math.round((a.skip_rate || 0) * 100)}%)`,
  }));
  return `
    <div class="kpis">
      <div class="kpi"><div class="val">${esc(data.measured_plays)}</div><div class="lbl">Measured Plays</div></div>
      <div class="kpi"><div class="val">${esc(data.skipped_plays)} (${pct}%)</div><div class="lbl">Skipped Plays</div></div>
      <div class="kpi"><div class="val">${Number(data.avg_skip_seconds || 0).toFixed(1)}s</div><div class="lbl">Avg Time Before Skip</div></div>
    </div>
    <div class="grid2">
      <div class="subcard"><h3>Most Skipped Tracks</h3>${renderBars(tracks, "linear-gradient(90deg,#f59e0b,#ef4444)")}</div>
      <div class="subcard"><h3>Most Skipped Artists</h3>${renderBars(artists, "linear-gradient(90deg,#ec4899,#ef4444)")}</div>
    </div>`;
}

function renderEnrichStatsView(data) {
  const cov = Math.round((data.coverage_ratio || 0) * 1000) / 10;
  const genres = (data.top_genres || []).map((g) => ({
    label: g.tag,
    pct: Math.round((g.share || 0) * 1000) / 10,
    value: `${Math.round((g.share || 0) * 1000) / 10}%`,
  }));
  const und = data.most_underground || [];
  const cult = data.cult_favorites || [];
  return `
    <div class="kpis">
      <div class="kpi"><div class="val">${Number(data.obscurity_score || 0).toFixed(1)}/100</div><div class="lbl">${esc(data.obscurity_label)}</div></div>
      <div class="kpi"><div class="val">${cov}%</div><div class="lbl">${esc(data.covered_artists)} / ${esc(data.total_artists)} artists cached</div></div>
    </div>
    <div class="subcard"><h3>Top Genres</h3>${renderBars(genres, "linear-gradient(90deg,#fbbf24,#7c3aed)")}</div>
    <div class="grid2">
      <div class="subcard"><h3>Most Underground</h3>${und.length ? `<ol class="ranked">${und.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.artist)}</strong><span class="sub">${Number(a.global_listeners).toLocaleString()} global listeners</span></div><span class="pill">${esc(a.your_plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">Sync enrichment cache first.</p>`}</div>
      <div class="subcard"><h3>Cult Favorites (Plays / Listener)</h3>${cult.length ? `<ol class="ranked">${cult.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.artist)}</strong><span class="sub">${Number(a.global_listeners).toLocaleString()} listeners</span></div><span class="pill">${Number(a.plays_per_listener).toFixed(1)}×</span></li>`).join("")}</ol>` : `<p class="meta">Sync enrichment cache first.</p>`}</div>
    </div>`;
}

function renderCompareMatchView(data) {
  const shared = data.shared_artists || [];
  const forLeft = data.recommended_for_left || [];
  const forRight = data.recommended_for_right || [];
  return `
    <div class="kpis">
      <div class="kpi"><div class="val">${Number(data.compatibility_pct || 0).toFixed(1)}%</div><div class="lbl">Compatibility · ${esc(data.tier)}</div></div>
      <div class="kpi"><div class="val">${esc(data.shared_count)}</div><div class="lbl">Shared Artists (${esc(data.left_label)} × ${esc(data.right_label)})</div></div>
    </div>
    <div class="subcard"><h3>Shared Obsessions</h3>${shared.length ? `<div class="table-wrap"><table><thead><tr><th>Artist</th><th>${esc(data.left_label)}</th><th>${esc(data.right_label)}</th></tr></thead><tbody>${shared.map((s) => `<tr><td><strong>${esc(s.artist)}</strong></td><td>${esc(s.left_plays)}</td><td>${esc(s.right_plays)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="meta">No shared artists in top lists.</p>`}</div>
    <div class="grid2">
      <div class="subcard"><h3>Recommended for ${esc(data.left_label)}</h3>${forLeft.length ? `<ol class="ranked">${forLeft.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.artist)}</strong></div><span class="pill">${esc(a.plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">None.</p>`}</div>
      <div class="subcard"><h3>Recommended for ${esc(data.right_label)}</h3>${forRight.length ? `<ol class="ranked">${forRight.map((a, i) => `<li><span class="track-num">${i + 1}</span><div class="name"><strong>${esc(a.artist)}</strong></div><span class="pill">${esc(a.plays)} plays</span></li>`).join("")}</ol>` : `<p class="meta">None.</p>`}</div>
    </div>`;
}
"""
