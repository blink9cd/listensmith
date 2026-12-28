/**
 * Fetch & Bulk and Browse Cache sub-views for the Liner Notes tab.
 */

import {
  callNative,
  el,
  guardError,
  isBusy,
  makeBtn,
  onBusyChange,
  postToHost,
  showError,
  showStatus,
  withUserAction,
} from "./bridge.js";

/** @param {string | null | undefined} raw */
function isSafeHttpUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return false;
  try {
    const parsed = new URL(raw);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.host);
  } catch {
    return false;
  }
}

/**
 * Mount the Fetch & Bulk sub-view into *container*.
 * @param {HTMLElement} container
 */
export function initFetchBulkView(container) {
  const bulkFolder = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Optional albums folder" } }));
  const bulkRetry = /** @type {HTMLInputElement} */ (el("input", { props: { type: "checkbox" } }));
  const fetchArtistInput = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Artist name" } }));
  const fetchAlbumsInput = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Optional comma-separated albums" } }));
  const fetchMbidInput = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Optional MusicBrainz UUID" } }));
  const fetchOutput = el("pre", { className: "output-log", text: "No output yet." });

  /** @param {string} action @param {Record<string, unknown>} req @param {string} label */
  async function runFetchOp(action, req, label) {
    await guardError(async () => {
      const reply = await withUserAction(() => postToHost(action, req));
      const text = reply?.message || reply?.output || reply?.summary || reply?.stdout || `${label} completed.`;
      fetchOutput.textContent = String(text);
      showStatus(`${label} completed.`);
    });
  }

  const bulkBtn = makeBtn("Run Bulk", "btn btn-primary btn-small", () => {
    const folder = bulkFolder.value.trim();
    const req = folder ? { albums_dir: folder, retry_failed: bulkRetry.checked } : { retry_failed: bulkRetry.checked };
    void runFetchOp("ln-bulk", req, "Bulk fetch");
  });
  const watchOnceBtn = makeBtn("Watch Once", "btn btn-small", () => void runFetchOp("ln-watch-once", {}, "Store catch-up"));
  const fetchArtistBtn = makeBtn("Fetch Artist", "btn btn-primary btn-small", () => {
    const artist = fetchArtistInput.value.trim();
    if (!artist) { showError("Artist is required."); return; }
    const albums = fetchAlbumsInput.value.split(",").map((s) => s.trim()).filter(Boolean);
    const mbid = fetchMbidInput.value.trim();
    /** @type {Record<string, unknown>} */
    const req = { artist };
    if (albums.length > 0) req.albums = albums;
    if (mbid) req.mbid = mbid;
    void runFetchOp("ln-fetch", req, `Fetch ${artist}`);
  });

  onBusyChange((busy) => {
    bulkBtn.disabled = busy;
    watchOnceBtn.disabled = busy;
    fetchArtistBtn.disabled = busy;
  });

  container.append(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-header" }, el("h2", { text: "Bulk Library Fetch & Catch-Up" })),
      el(
        "div",
        { className: "picker-row" },
        bulkFolder,
        makeBtn("Browse...", "btn btn-small", () =>
          void guardError(async () => {
            const picked = await callNative("choose-folder", { title: "Choose albums folder (optional)" });
            if (picked?.path) bulkFolder.value = String(picked.path);
          }),
        ),
      ),
      el("label", { className: "checkbox-row" }, bulkRetry, "Retry failed artists"),
      el("div", { className: "action-row" }, bulkBtn, watchOnceBtn),
    ),
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-header" }, el("h2", { text: "Fetch Single Artist" })),
      el(
        "div",
        { className: "form-grid" },
        el("div", { className: "field" }, el("label", { text: "Artist" }), fetchArtistInput),
        el("div", { className: "field" }, el("label", { text: "MBID (optional)" }), fetchMbidInput),
        el("div", { className: "field form-grid-full" }, el("label", { text: "Albums (optional, comma-separated)" }), fetchAlbumsInput),
      ),
      el("div", { className: "action-row" }, fetchArtistBtn),
    ),
    el("section", { className: "card" }, el("div", { className: "card-header" }, el("h3", { text: "Last Run Output" })), fetchOutput),
  );
}

/**
 * Mount the Browse Cache sub-view into *container*.
 * @param {HTMLElement} container
 */
export function initBrowseCacheView(container) {
  let loaded = false;
  let selectedId = "";

  const brKind = /** @type {HTMLSelectElement} */ (
    el("select", { attrs: { "aria-label": "Kind" } }, ...["all", "artists", "albums", "songs"].map((v) => el("option", { text: v, props: { value: v } })))
  );
  const brState = /** @type {HTMLSelectElement} */ (
    el("select", { attrs: { "aria-label": "State" } }, ...["all", "sure", "review", "no_match", "failed", "pending"].map((v) => el("option", { text: v, props: { value: v } })))
  );
  const brQuery = /** @type {HTMLInputElement} */ (
    el("input", {
      props: { type: "text", placeholder: "Search cached liner notes..." },
      on: { keydown: (e) => { if (/** @type {KeyboardEvent} */ (e).key === "Enter") void loadBrowse(); } },
    })
  );
  const brLimit = /** @type {HTMLSelectElement} */ (
    el("select", { attrs: { "aria-label": "Limit" } }, ...[50, 100, 250, 500].map((n) => el("option", { text: String(n), props: { value: String(n), selected: n === 100 } })))
  );
  const brSearchBtn = makeBtn("Search", "btn btn-primary btn-small", () => void loadBrowse());
  const brListEl = el("div", { className: "browse-list" }, el("p", { className: "meta-text", text: "Run Search to browse cached entries." }));
  const brDetailEl = el("div", { className: "detail-box" }, el("p", { className: "meta-text", text: "Select an item to inspect details." }));

  onBusyChange((busy) => { brSearchBtn.disabled = busy; });

  container.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "browse-filter-bar" }, brKind, brState, brQuery, brLimit, brSearchBtn),
      el("div", { className: "browse-layout" }, brListEl, brDetailEl),
    ),
  );

  /** @param {string} id @param {Record<string, unknown>} req */
  async function loadDetail(id, req) {
    selectedId = id;
    for (const btn of brListEl.querySelectorAll(".browse-item")) {
      btn.classList.toggle("browse-item-active", btn.getAttribute("data-id") === id);
    }
    await guardError(async () => {
      const reply = await withUserAction(() => postToHost("ln-show", req));
      renderDetail(reply?.entry ?? reply);
    });
  }

  /** @param {any} entry */
  function renderDetail(entry) {
    brDetailEl.replaceChildren();
    if (!entry || typeof entry !== "object") {
      brDetailEl.appendChild(el("p", { className: "meta-text", text: "No details available." }));
      return;
    }
    const heading = entry.title || entry.album || entry.artist || "Entry";
    brDetailEl.appendChild(
      el("div", { className: "card-header" }, el("h3", { text: String(heading) }), el("span", { className: "badge badge-info", text: String(entry.state ?? "") })),
    );
    const dl = el("dl", { className: "metrics-list" });
    /** @param {string} k @param {unknown} v */
    const row = (k, v) => {
      if (v === null || v === undefined || v === "") return;
      dl.append(el("dt", { text: k }), el("dd", { text: Array.isArray(v) ? v.join(", ") : String(v) }));
    };
    row("Kind", entry.kind);
    row("Artist", entry.artist);
    row("Album", entry.album);
    row("Title", entry.title);
    row("Year", entry.year);
    row("MBID", entry.mbid);
    row("Writers", entry.writers);
    row("Producers", entry.producers);
    row("Featuring", entry.featuring);
    row("Tracks", entry.tracks);
    if (entry.credit) row("Photo Credit", [entry.credit.author, entry.credit.license].filter(Boolean).join(" | "));
    brDetailEl.appendChild(dl);
    if (typeof entry.summary === "string" && entry.summary.trim()) brDetailEl.appendChild(el("p", { text: entry.summary }));
    if (isSafeHttpUrl(entry.page_url)) {
      brDetailEl.appendChild(
        el("div", { className: "action-row" }, makeBtn("Open Source Page", "btn btn-small", () => void guardError(async () => { await callNative("open-url", { url: entry.page_url }); }))),
      );
    }
  }

  /** @param {any} items */
  function renderBrowseList(items) {
    brListEl.replaceChildren();
    /** @type {Array<{ heading: string, rows: Array<{ id: string, title: string, sub: string, state: string, req: Record<string, unknown> }> }>} */
    const groups = [];
    if (Array.isArray(items)) {
      groups.push({
        heading: "Entries",
        rows: items.map((it, idx) => ({
          id: `item-${idx}`,
          title: String(it.title || it.album || it.artist || "Entry"),
          sub: it.title ? [it.artist, it.album].filter(Boolean).join(" | ") : it.album ? String(it.artist ?? "") : "",
          state: String(it.state ?? ""),
          req: { artist: it.artist, ...(it.album ? { album: it.album } : {}), ...(it.title ? { title: it.title } : {}) },
        })),
      });
    } else if (items && typeof items === "object") {
      if (Array.isArray(items.artists) && items.artists.length > 0) {
        groups.push({ heading: "Artists", rows: items.artists.map((a) => ({ id: `artist:${a.artist}`, title: a.artist, sub: "", state: a.state ?? "", req: { artist: a.artist } })) });
      }
      if (Array.isArray(items.albums) && items.albums.length > 0) {
        groups.push({ heading: "Albums", rows: items.albums.map((a) => ({ id: `album:${a.artist}:${a.album}`, title: a.album, sub: a.artist, state: a.state ?? "", req: { artist: a.artist, album: a.album } })) });
      }
      if (Array.isArray(items.songs) && items.songs.length > 0) {
        groups.push({ heading: "Songs", rows: items.songs.map((s) => ({ id: `song:${s.artist}:${s.title}:${s.album ?? ""}`, title: s.title, sub: [s.artist, s.album].filter(Boolean).join(" | "), state: s.state ?? "", req: s.album ? { artist: s.artist, title: s.title, album: s.album } : { artist: s.artist, title: s.title } })) });
      }
    }

    if (groups.length === 0 || groups.every((g) => g.rows.length === 0)) {
      brListEl.appendChild(el("p", { className: "meta-text", text: "No matching cache entries." }));
      return;
    }
    for (const group of groups) {
      brListEl.appendChild(el("div", { className: "browse-section-title", text: `${group.heading} (${group.rows.length})` }));
      for (const r of group.rows) {
        const cls = r.id === selectedId ? "browse-item browse-item-active" : "browse-item";
        brListEl.appendChild(
          el(
            "button",
            { className: cls, attrs: { "data-id": r.id }, props: { type: "button" }, on: { click: () => void loadDetail(r.id, r.req) } },
            el("div", {}, el("div", { className: "item-title", text: r.title }), r.sub ? el("div", { className: "item-sub", text: r.sub }) : null),
            el("span", { className: "badge", text: r.state }),
          ),
        );
      }
    }
  }

  async function loadBrowse() {
    if (isBusy()) return;
    await guardError(async () => {
      const q = brQuery.value.trim();
      /** @type {Record<string, unknown>} */
      const req = { kind: brKind.value, state: brState.value, limit: Number(brLimit.value) || 100 };
      if (q) req.query = q;
      const reply = await withUserAction(() => postToHost("ln-list", req));
      loaded = true;
      renderBrowseList(reply?.items ?? reply);
    });
  }

  return {
    ensureLoaded: () => { if (!loaded) void loadBrowse(); },
  };
}
