/**
 * Edit Plays tab controller for ListenSmith's PageAppWindow.
 * Lists recent plays and corrections, and dispatches store-amend, store-ignore,
 * and store-undo actions via the PageApp bridge.
 */

import {
  callNative,
  el,
  formatTimestamp,
  guardError,
  isBusy,
  makeBtn,
  onBusyChange,
  postToHost,
  showError,
  showStatus,
  withUserAction,
} from "./bridge.js";

const LIMIT_OPTIONS = [25, 50, 100, 250];
const DEFAULT_LIMIT = 50;

/** @param {Record<string, unknown> | null | undefined} amend */
function formatAmendSummary(amend) {
  if (!amend || typeof amend !== "object") return "";
  const keys = Object.keys(amend).sort();
  if (keys.length === 0) return "";
  return keys.map((k) => `${k}: ${JSON.stringify(amend[k])}`).join(", ");
}

/**
 * Initialize the Edit Plays tab inside *panelEl*.
 * @param {HTMLElement} panelEl
 */
export function initStoreEditor(panelEl) {
  let limit = DEFAULT_LIMIT;
  let loadedOnce = false;
  /** @type {string | null} */
  let editingKey = null;
  /** @type {any[]} */
  let currentPlays = [];
  /** @type {any[]} */
  let currentCorrections = [];

  const limitSelect = /** @type {HTMLSelectElement} */ (
    el(
      "select",
      {
        className: "inline-select",
        attrs: { "aria-label": "Recent plays limit" },
        on: {
          change: () => {
            limit = Number(limitSelect.value) || DEFAULT_LIMIT;
            void refresh();
          },
        },
      },
      ...LIMIT_OPTIONS.map((n) =>
        el("option", { text: String(n), props: { value: String(n), selected: n === DEFAULT_LIMIT } }),
      ),
    )
  );
  const refreshBtn = makeBtn("Refresh", "btn btn-secondary btn-small", () => void refresh());
  const playsCountPill = el("span", { className: "count-pill", text: "0" });
  const playsEmpty = el("p", { className: "meta-text", text: "No recent plays found." });
  const playsList = el("div", { className: "stack-list" });

  const corrCountPill = el("span", { className: "count-pill", text: "0" });
  const corrEmpty = el("p", { className: "meta-text", text: "No corrections recorded." });
  const corrList = el("div", { className: "stack-list" });

  const playsCard = el(
    "section",
    { className: "card" },
    el(
      "div",
      { className: "card-header" },
      el("div", { className: "header-group" }, el("h2", { text: "Recent Plays" }), playsCountPill),
      el(
        "div",
        { className: "toolbar-controls" },
        el("span", { className: "meta-text", text: "Limit:" }),
        limitSelect,
        refreshBtn,
      ),
    ),
    playsEmpty,
    playsList,
  );

  const corrCard = el(
    "section",
    { className: "card" },
    el(
      "div",
      { className: "card-header" },
      el("div", { className: "header-group" }, el("h2", { text: "Corrections History" }), corrCountPill),
      el("span", { className: "meta-text", text: "Active corrections can be undone below." }),
    ),
    corrEmpty,
    corrList,
  );

  panelEl.replaceChildren(playsCard, corrCard);

  onBusyChange((busy) => {
    refreshBtn.disabled = busy;
    limitSelect.disabled = busy;
  });

  /** @param {any} play */
  function buildAmendForm(play) {
    const artistInput = /** @type {HTMLInputElement} */ (
      el("input", { props: { type: "text", value: String(play.artist_name ?? "") } })
    );
    const trackInput = /** @type {HTMLInputElement} */ (
      el("input", { props: { type: "text", value: String(play.track_name ?? "") } })
    );
    const releaseInput = /** @type {HTMLInputElement} */ (
      el("input", { props: { type: "text", value: String(play.release_name ?? "") } })
    );

    const saveBtn = makeBtn("Save Amend", "btn btn-primary btn-small", () => {
      void guardError(async () => {
        /** @type {Record<string, unknown>} */
        const amend = {};
        const artist = artistInput.value.trim();
        const track = trackInput.value.trim();
        const release = releaseInput.value.trim();
        if (artist && artist !== String(play.artist_name ?? "")) amend.artist_name = artist;
        if (track && track !== String(play.track_name ?? "")) amend.track_name = track;
        const origRelease = String(play.release_name ?? "");
        if (release !== origRelease) amend.release_name = release || null;
        if (Object.keys(amend).length === 0) {
          showError("Change at least one field before saving an amendment.");
          return;
        }
        await withUserAction(() =>
          postToHost("store-amend", {
            client: String(play.submission_client ?? ""),
            play_id: String(play.play_id ?? ""),
            amend,
          }),
        );
        editingKey = null;
        showStatus("Play amended.");
        await refresh();
      });
    });

    const cancelBtn = makeBtn("Cancel", "btn btn-small", () => {
      editingKey = null;
      renderPlays();
    });

    return el(
      "div",
      { className: "amend-form" },
      el("div", { className: "field" }, el("label", { text: "Artist" }), artistInput),
      el("div", { className: "field" }, el("label", { text: "Track" }), trackInput),
      el(
        "div",
        { className: "field form-grid-full" },
        el("label", { text: "Release / Album (leave blank to clear)" }),
        releaseInput,
      ),
      el("div", { className: "action-row form-grid-full" }, saveBtn, cancelBtn),
    );
  }

  function renderPlays() {
    playsCountPill.textContent = String(currentPlays.length);
    playsEmpty.hidden = currentPlays.length > 0;
    playsList.replaceChildren();

    for (const play of currentPlays) {
      const client = String(play.submission_client ?? "");
      const playId = String(play.play_id ?? "");
      const rowKey = `${client}:${playId}`;
      const isEditing = editingKey === rowKey;
      const trackLabel = `${String(play.artist_name ?? "Unknown")} - ${String(play.track_name ?? "Untitled")}`;
      const metaParts = [
        play.release_name ? String(play.release_name) : "",
        formatTimestamp(play.listened_at),
        client ? `client: ${client}` : "",
        play.piece_count !== undefined ? `${play.piece_count} piece(s)` : "",
      ].filter(Boolean);

      const badges = [];
      if (play.active_correction) {
        const kind = String(play.active_correction.kind ?? "corrected");
        badges.push(el("span", { className: kind === "ignore" ? "badge badge-warn" : "badge badge-info", text: kind }));
      }

      const editBtn = makeBtn(isEditing ? "Close" : "Edit / Amend", "btn btn-small", () => {
        editingKey = isEditing ? null : rowKey;
        renderPlays();
      });
      const ignoreBtn = makeBtn("Ignore", "btn btn-small btn-danger", () => {
        void guardError(async () => {
          const choice = await callNative("confirm", {
            title: "Ignore this play?",
            message: `Mark "${trackLabel}" as ignored in your local store? You can undo this later from Corrections History.`,
          });
          if (!choice?.confirmed) return;
          await withUserAction(() => postToHost("store-ignore", { client, play_id: playId }));
          showStatus("Play marked as ignored.");
          await refresh();
        });
      });

      const row = el(
        "div",
        { className: "play-row" },
        el(
          "div",
          { className: "item-row-top" },
          el(
            "div",
            {},
            el("div", { className: "item-title", text: trackLabel }),
            el("div", { className: "item-sub", text: metaParts.join(" | ") }),
          ),
          el("div", { className: "action-row" }, ...badges, editBtn, ignoreBtn),
        ),
        isEditing ? buildAmendForm(play) : null,
      );
      playsList.appendChild(row);
    }
  }

  function renderCorrections() {
    corrCountPill.textContent = String(currentCorrections.length);
    corrEmpty.hidden = currentCorrections.length > 0;
    corrList.replaceChildren();

    for (const corr of currentCorrections) {
      const corrId = String(corr.id ?? "");
      const kind = String(corr.kind ?? "correction");
      const active = corr.undone_at === null || corr.undone_at === undefined;
      const summary = formatAmendSummary(corr.amend);
      const subParts = [
        corr.submission_client ? `client: ${corr.submission_client}` : "",
        corr.play_id ? `play: ${corr.play_id}` : "",
        formatTimestamp(corr.made_at),
      ].filter(Boolean);

      const actions = [
        el("span", {
          className: active ? "badge badge-ok" : "badge",
          text: active ? "Active" : "Undone",
        }),
      ];
      if (active && corrId) {
        actions.push(
          makeBtn("Undo", "btn btn-small", () => {
            void guardError(async () => {
              await withUserAction(() => postToHost("store-undo", { correction_id: corrId }));
              showStatus("Correction undone.");
              await refresh();
            });
          }),
        );
      }

      corrList.appendChild(
        el(
          "div",
          { className: "correction-row" },
          el(
            "div",
            { className: "item-row-top" },
            el(
              "div",
              {},
              el("div", { className: "item-title", text: summary ? `${kind}: ${summary}` : kind }),
              el("div", { className: "item-sub", text: subParts.join(" | ") }),
            ),
            el("div", { className: "action-row" }, ...actions),
          ),
        ),
      );
    }
  }

  async function refresh() {
    if (isBusy()) return;
    await guardError(async () => {
      const reply = await withUserAction(() => postToHost("store-recent", { limit }));
      currentPlays = Array.isArray(reply?.plays) ? reply.plays : [];
      currentCorrections = Array.isArray(reply?.corrections) ? reply.corrections : [];
      loadedOnce = true;
      renderPlays();
      renderCorrections();
    });
  }

  function onTabActivated() {
    if (!loadedOnce) void refresh();
  }

  return { onTabActivated, refresh };
}
