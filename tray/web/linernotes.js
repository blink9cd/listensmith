/**
 * Liner Notes tab controller for ListenSmith's PageAppWindow.
 * Manages four sub-views matching macOS monitor: Review Queue, Manual Override,
 * Fetch & Bulk, and Browse Cache.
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
import { initBrowseCacheView, initFetchBulkView } from "./linernotes_browse.js";

const SUBVIEWS = [
  { id: "review", label: "Review Queue" },
  { id: "override", label: "Manual Override" },
  { id: "fetch", label: "Fetch & Bulk" },
  { id: "browse", label: "Browse Cache" },
];

/**
 * Initialize the Liner Notes tab inside *panelEl*.
 * @param {HTMLElement} panelEl
 */
export function initLinerNotes(panelEl) {
  let activeSub = "review";
  let reviewLoaded = false;

  /** @type {Record<string, HTMLElement>} */
  const subPanels = {};
  /** @type {HTMLButtonElement[]} */
  const subButtons = [];

  const subBar = el("div", { className: "subtab-bar", attrs: { role: "tablist", "aria-label": "Liner Notes views" } });
  for (const entry of SUBVIEWS) {
    const btn = /** @type {HTMLButtonElement} */ (
      el("button", {
        className: "subtab-btn",
        text: entry.label,
        attrs: { role: "tab", "aria-selected": String(entry.id === activeSub) },
        props: { type: "button" },
        on: { click: () => selectSub(entry.id) },
      })
    );
    btn.dataset.sub = entry.id;
    subButtons.push(btn);
    subBar.appendChild(btn);
    subPanels[entry.id] = el("div", { className: "stack-list", props: { hidden: entry.id !== activeSub } });
  }

  panelEl.replaceChildren(subBar, subPanels.review, subPanels.override, subPanels.fetch, subPanels.browse);

  // ---- 1. Review Queue ----
  const reviewCountPill = el("span", { className: "count-pill", text: "0" });
  const reviewRefreshBtn = makeBtn("Refresh Queue", "btn btn-secondary btn-small", () => void loadReview());
  const reviewEmpty = el("p", { className: "meta-text", text: "No pending items in the review queue." });
  const reviewBody = el("div", { className: "stack-list" });
  subPanels.review.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "header-group" }, el("h2", { text: "Review Queue" }), reviewCountPill), reviewRefreshBtn),
      reviewEmpty,
      reviewBody,
    ),
  );

  /** @param {Record<string, unknown>} payload @param {string} msg */
  async function submitOverride(payload, msg) {
    await guardError(async () => {
      await withUserAction(() => postToHost("ln-override", payload));
      showStatus(msg);
      if (activeSub === "review") await loadReview();
    });
  }

  /**
   * @param {string} title
   * @param {string} reason
   * @param {any[]} candidates
   * @param {(c: any) => Record<string, unknown>} makeApprove
   * @param {() => Record<string, unknown>} makeNoMatch
   */
  function buildCandidateItem(title, reason, candidates, makeApprove, makeNoMatch) {
    const noMatchBtn = makeBtn("No Match", "btn btn-small btn-danger", () =>
      void submitOverride(makeNoMatch(), `Marked "${title}" as no match.`),
    );
    const candList = el("div", { className: "candidate-list" });
    for (const c of Array.isArray(candidates) ? candidates : []) {
      const desc = c.label || [c.name, c.disambiguation].filter(Boolean).join(" - ") || c.mbid;
      const matched = Array.isArray(c.matched_albums) && c.matched_albums.length > 0 ? `Matched: ${c.matched_albums.join(", ")}` : "";
      candList.appendChild(
        el(
          "div",
          { className: "candidate-row" },
          el("div", {}, el("div", { text: desc }), el("div", { className: "item-sub", text: [c.mbid, matched].filter(Boolean).join(" | ") })),
          makeBtn("Approve MBID", "btn btn-primary btn-small", () => void submitOverride(makeApprove(c), `Approved MBID for "${title}".`)),
        ),
      );
    }
    return el(
      "div",
      { className: "review-item" },
      el("div", { className: "item-row-top" }, el("div", {}, el("div", { className: "item-title", text: title }), el("div", { className: "item-sub", text: reason || "" })), noMatchBtn),
      candList.childElementCount > 0 ? candList : null,
    );
  }

  /** @param {any} review */
  function renderReview(review) {
    const artists = Array.isArray(review?.artists) ? review.artists : [];
    const albums = Array.isArray(review?.albums) ? review.albums : [];
    const songs = Array.isArray(review?.songs) ? review.songs : [];
    const covers = Array.isArray(review?.covers) ? review.covers : [];
    const total = artists.length + albums.length + songs.length + covers.length;
    reviewCountPill.textContent = String(total);
    reviewEmpty.hidden = total > 0;
    reviewBody.replaceChildren();

    /** @param {string} heading @param {HTMLElement[]} rows */
    const addGroup = (heading, rows) => {
      if (rows.length === 0) return;
      reviewBody.appendChild(el("h3", { className: "browse-section-title", text: `${heading} (${rows.length})` }));
      for (const r of rows) reviewBody.appendChild(r);
    };

    addGroup("Artists", artists.map((a) => buildCandidateItem(a.name, a.reason, a.candidates, (c) => ({ artist: a.name, mbid: c.mbid }), () => ({ artist: a.name, no_match: true }))));
    addGroup("Albums", albums.map((a) => buildCandidateItem(`${a.artist} - ${a.album}`, a.reason, a.candidates, (c) => ({ artist: a.artist, album: a.album, mbid: c.mbid }), () => ({ artist: a.artist, album: a.album, no_match: true }))));
    addGroup(
      "Songs",
      songs.map((s) => {
        const base = s.album ? { artist: s.artist, title: s.title, album: s.album } : { artist: s.artist, title: s.title };
        const label = s.album ? `${s.artist} - ${s.title} (${s.album})` : `${s.artist} - ${s.title}`;
        return buildCandidateItem(label, s.reason, s.candidates, (c) => ({ ...base, mbid: c.mbid }), () => ({ ...base, no_match: true }));
      }),
    );
    addGroup(
      "Covers",
      covers.map((c) => {
        const label = [c.artist, c.album].filter(Boolean).join(" - ") || c.key;
        const pickBtn = makeBtn("Pick Cover Image...", "btn btn-primary btn-small", () => {
          void guardError(async () => {
            const picked = await callNative("choose-file", { title: `Choose cover image for ${label}` });
            if (!picked?.path) return;
            await submitOverride({ cover_key: c.key, image: picked.path }, `Saved cover image for ${c.key}.`);
          });
        });
        return el(
          "div",
          { className: "review-item" },
          el("div", { className: "item-row-top" }, el("div", {}, el("div", { className: "item-title", text: label }), el("div", { className: "item-sub", text: `${c.key}${c.reason ? ` | ${c.reason}` : ""}` })), pickBtn),
        );
      }),
    );
  }

  async function loadReview() {
    if (isBusy()) return;
    await guardError(async () => {
      const reply = await withUserAction(() => postToHost("ln-review", {}));
      reviewLoaded = true;
      renderReview(reply?.review ?? reply);
    });
  }

  // ---- 2. Manual Override ----
  const targetSel = /** @type {HTMLSelectElement} */ (
    el(
      "select",
      { className: "inline-select", on: { change: syncOverrideFields } },
      el("option", { text: "Artist", props: { value: "artist" } }),
      el("option", { text: "Album", props: { value: "album" } }),
      el("option", { text: "Song", props: { value: "song" } }),
      el("option", { text: "Cover", props: { value: "cover" } }),
    )
  );
  const ovArtist = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Artist name" } }));
  const ovAlbum = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Album title" } }));
  const ovAlbumLabel = el("label", { text: "Album" });
  const ovTitle = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Song title" } }));
  const ovMbid = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "MusicBrainz UUID" } }));
  const ovSummary = /** @type {HTMLTextAreaElement} */ (el("textarea", { props: { placeholder: "Custom liner notes summary..." } }));
  const ovPhoto = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Path to artist photo" } }));
  const ovCredit = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Optional photo credit" } }));
  const ovCoverKey = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "catalog-12345 or album-..." } }));
  const ovCoverImg = /** @type {HTMLInputElement} */ (el("input", { props: { type: "text", placeholder: "Path to cover image" } }));

  /** @param {HTMLInputElement} input @param {string} title */
  async function pickFileInto(input, title) {
    await guardError(async () => {
      const picked = await callNative("choose-file", { title });
      if (picked?.path) input.value = String(picked.path);
    });
  }

  const ovArtistWrap = el("div", { className: "field" }, el("label", { text: "Artist" }), ovArtist);
  const ovAlbumWrap = el("div", { className: "field" }, ovAlbumLabel, ovAlbum);
  const ovTitleWrap = el("div", { className: "field" }, el("label", { text: "Song Title" }), ovTitle);
  const ovMbidWrap = el(
    "div",
    { className: "field form-grid-full" },
    el("label", { text: "MusicBrainz ID (UUID)" }),
    el("div", { className: "picker-row" }, ovMbid, makeBtn("Save MBID", "btn btn-primary btn-small", () => void saveManual("mbid")), makeBtn("No Match", "btn btn-small btn-danger", () => void saveManual("no_match"))),
  );
  const ovSummaryWrap = el(
    "div",
    { className: "field form-grid-full" },
    el("label", { text: "Custom Summary" }),
    ovSummary,
    el("div", { className: "action-row" }, makeBtn("Save Summary", "btn btn-small", () => void saveManual("summary"))),
  );
  const ovPhotoWrap = el(
    "div",
    { className: "field form-grid-full" },
    el("label", { text: "Artist Photo" }),
    el("div", { className: "picker-row" }, ovPhoto, makeBtn("Browse...", "btn btn-small", () => void pickFileInto(ovPhoto, "Choose artist photo"))),
    el("label", { text: "Photo Credit (optional)" }),
    ovCredit,
    el("div", { className: "action-row" }, makeBtn("Save Photo", "btn btn-small", () => void saveManual("photo"))),
  );
  const ovCoverWrap = el(
    "div",
    { className: "form-grid form-grid-full" },
    el("div", { className: "field" }, el("label", { text: "Cover Key" }), ovCoverKey),
    el("div", { className: "field" }, el("label", { text: "Cover Image" }), el("div", { className: "picker-row" }, ovCoverImg, makeBtn("Browse...", "btn btn-small", () => void pickFileInto(ovCoverImg, "Choose cover image")))),
    el("div", { className: "action-row form-grid-full" }, makeBtn("Save Cover Override", "btn btn-primary btn-small", () => void saveManual("cover"))),
  );

  subPanels.override.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-header" }, el("h2", { text: "Manual Override" }), el("div", { className: "toolbar-controls" }, el("span", { className: "meta-text", text: "Target:" }), targetSel)),
      el("div", { className: "form-grid" }, ovArtistWrap, ovAlbumWrap, ovTitleWrap, ovMbidWrap, ovSummaryWrap, ovPhotoWrap, ovCoverWrap),
    ),
  );

  function syncOverrideFields() {
    const t = targetSel.value;
    const isCover = t === "cover";
    ovCoverWrap.hidden = !isCover;
    ovArtistWrap.hidden = isCover;
    ovAlbumWrap.hidden = !(t === "album" || t === "song");
    ovAlbumLabel.textContent = t === "song" ? "Album (optional)" : "Album";
    ovTitleWrap.hidden = t !== "song";
    ovMbidWrap.hidden = isCover;
    ovSummaryWrap.hidden = isCover;
    ovPhotoWrap.hidden = t !== "artist";
  }
  syncOverrideFields();

  /** @param {"mbid" | "no_match" | "summary" | "photo" | "cover"} mode */
  async function saveManual(mode) {
    if (mode === "cover") {
      const coverKey = ovCoverKey.value.trim();
      const image = ovCoverImg.value.trim();
      if (!coverKey || !image) { showError("Enter a cover key and choose a cover image."); return; }
      await submitOverride({ cover_key: coverKey, image }, `Saved cover override for ${coverKey}.`);
      return;
    }
    const t = targetSel.value;
    const artist = ovArtist.value.trim();
    const album = ovAlbum.value.trim();
    const title = ovTitle.value.trim();
    if (!artist) { showError("Artist is required."); return; }
    if (t === "album" && !album) { showError("Album is required."); return; }
    if (t === "song" && !title) { showError("Song title is required."); return; }
    /** @type {Record<string, unknown>} */
    const base = { artist };
    if (t === "album" || (t === "song" && album)) base.album = album;
    if (t === "song") base.title = title;

    if (mode === "mbid") {
      const mbid = ovMbid.value.trim();
      if (!mbid) { showError("MBID is required."); return; }
      await submitOverride({ ...base, mbid }, "Saved MBID override.");
    } else if (mode === "no_match") {
      await submitOverride({ ...base, no_match: true }, "Saved no-match override.");
    } else if (mode === "summary") {
      const summary = ovSummary.value.trim();
      if (!summary) { showError("Summary cannot be empty."); return; }
      await submitOverride({ ...base, summary }, "Saved summary override.");
    } else if (mode === "photo") {
      const photo = ovPhoto.value.trim();
      if (!photo) { showError("Choose an artist photo first."); return; }
      const credit = ovCredit.value.trim();
      await submitOverride(credit ? { ...base, photo, photo_credit: credit } : { ...base, photo }, "Saved artist photo override.");
    }
  }

  // ---- 3 & 4. Fetch & Bulk and Browse Cache ----
  initFetchBulkView(subPanels.fetch);
  const browseView = initBrowseCacheView(subPanels.browse);

  onBusyChange((busy) => { reviewRefreshBtn.disabled = busy; });

  /** @param {string} id */
  function selectSub(id) {
    activeSub = id;
    for (const btn of subButtons) btn.setAttribute("aria-selected", String(btn.dataset.sub === id));
    for (const [k, section] of Object.entries(subPanels)) section.hidden = k !== id;
    if (id === "review" && !reviewLoaded) void loadReview();
    if (id === "browse") browseView.ensureLoaded();
  }

  function onTabActivated() {
    if (activeSub === "review" && !reviewLoaded) void loadReview();
    if (activeSub === "browse") browseView.ensureLoaded();
  }

  return { onTabActivated, refreshReview: loadReview };
}
