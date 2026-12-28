import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { JSDOM } from "jsdom";

import {
  PLAYER_CONTROL_PATH,
  attachControls,
  seekSecondsForClick,
  sendPlayerControl,
  syncControls,
} from "./controls.js";

test("sendPlayerControl posts action or seek payload and handles errors", async () => {
  /** @type {Array<{ url: string, body: string }>} */
  const calls = [];
  const fakeFetch = /** @type {typeof fetch} */ (
    async (url, init) => {
      calls.push({ url: String(url), body: String(init?.body ?? "") });
      return /** @type {Response} */ ({
        ok: true,
        json: async () => ({ status: "ok", state: "paused" }),
      });
    }
  );

  assert.deepEqual(await sendPlayerControl("playpause", undefined, fakeFetch), {
    ok: true,
    state: "paused",
  });
  assert.deepEqual(await sendPlayerControl("seek", 42.5, fakeFetch), {
    ok: true,
    state: "paused",
  });
  assert.deepEqual(await sendPlayerControl("seek", -5, fakeFetch), {
    ok: true,
    state: "paused",
  });
  assert.deepEqual(calls, [
    { url: PLAYER_CONTROL_PATH, body: '{"action":"playpause"}' },
    {
      url: PLAYER_CONTROL_PATH,
      body: '{"action":"seek","position_seconds":42.5}',
    },
    {
      url: PLAYER_CONTROL_PATH,
      body: '{"action":"seek","position_seconds":0}',
    },
  ]);

  const plainOk = /** @type {typeof fetch} */ (
    async () =>
      /** @type {Response} */ ({
        ok: true,
        json: async () => ({ status: "ok" }),
      })
  );
  assert.deepEqual(await sendPlayerControl("next", undefined, plainOk), {
    ok: true,
  });

  const nonJsonOk = /** @type {typeof fetch} */ (
    async () =>
      /** @type {Response} */ ({
        ok: true,
        json: async () => {
          throw new SyntaxError("bad json");
        },
      })
  );
  assert.deepEqual(await sendPlayerControl("next", undefined, nonJsonOk), {
    ok: true,
  });

  const badStatus = /** @type {typeof fetch} */ (
    async () => /** @type {Response} */ ({ ok: false })
  );
  assert.deepEqual(await sendPlayerControl("next", undefined, badStatus), {
    ok: false,
  });

  const throwing = /** @type {typeof fetch} */ (
    async () => {
      throw new Error("offline");
    }
  );
  assert.deepEqual(await sendPlayerControl("next", undefined, throwing), {
    ok: false,
  });
});

test("seekSecondsForClick clamps to track duration and rejects invalid boxes", () => {
  assert.equal(seekSecondsForClick(150, { left: 100, width: 200 }, 100), 25);
  assert.equal(seekSecondsForClick(50, { left: 100, width: 200 }, 100), 0);
  assert.equal(seekSecondsForClick(400, { left: 100, width: 200 }, 100), 100);
  assert.equal(seekSecondsForClick(150, { left: 100, width: 0 }, 100), null);
  assert.equal(seekSecondsForClick(150, { left: 100, width: 200 }, 0), null);
});

test("syncControls inserts once and updates Play/Pause only on state change", () => {
  const dom = new JSDOM('<main><div class="time-header"></div></main>');
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );

  syncControls(root, false);
  const bar = root.querySelector(".player-controls");
  assert.ok(bar);
  const toggle = bar.querySelector('button[data-action="playpause"]');
  assert.equal(toggle?.getAttribute("aria-label"), "Play");
  assert.equal(toggle?.textContent, "▶");

  // Re-syncing with the same state keeps the exact same DOM node.
  syncControls(root, false);
  assert.equal(root.querySelectorAll(".player-controls").length, 1);

  syncControls(root, true);
  assert.equal(toggle?.getAttribute("aria-label"), "Pause");
  assert.equal(toggle?.textContent, "❚❚");

  syncControls(root, false);
  assert.equal(toggle?.getAttribute("aria-label"), "Play");
});

test("syncControls places .player-controls at the foot of .art-pane below .caption", () => {
  const dom = new JSDOM(
    '<main><div class="art-pane">' +
      '<div class="art-stack"><div class="art-frame"></div><div class="time-header"></div></div>' +
      '<div class="caption"><p class="caption-title">Song</p></div>' +
      "</div></main>",
  );
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );

  syncControls(root, true);
  const artPane = root.querySelector(".art-pane");
  const artStack = root.querySelector(".art-stack");
  const caption = root.querySelector(".caption");
  const bar = root.querySelector(".player-controls");
  assert.ok(bar);
  assert.equal(artStack?.querySelector(".player-controls"), null);
  assert.equal(bar.parentElement, artPane);
  assert.equal(caption?.nextElementSibling, bar);

  // Re-syncing keeps the single bar in place without duplicating it.
  syncControls(root, false);
  assert.equal(root.querySelectorAll(".player-controls").length, 1);
  assert.equal(
    bar.querySelector('button[data-action="playpause"]')?.textContent,
    "▶",
  );
});

test("syncControls marks .lyrics-pane.has-controls so footer reserves 2.95rem", () => {
  const dom = new JSDOM(
    '<main><div class="lyrics-pane has-footer">' +
      '<div class="lyrics-footer"><div class="time-header"></div></div>' +
      "</div></main>",
  );
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  syncControls(root, true);
  const pane = root.querySelector(".lyrics-pane");
  assert.equal(pane?.classList.contains("has-controls"), true);
  const viewsCss = readFileSync(
    new URL("../views.css", import.meta.url),
    "utf8",
  );
  assert.match(viewsCss, /\.lyrics-pane\.has-controls\s*\{[^}]*2\.95rem/u);
});

test("attachControls handles transport clicks, bar seek, lyric dblclick, and guards", async () => {
  const dom = new JSDOM(
    '<main><div class="time-header"><div class="time-bar"></div></div>' +
      '<ul><li class="line" data-seek-ms="12500">Sung line</li>' +
      '<li class="line" data-seek-ms="bad">Bad line</li>' +
      '<li class="line gap-mark"></li></ul></main>',
  );
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  syncControls(root, true);

  /** @type {Array<[string, number | undefined]>} */
  const sent = [];
  let duration = /** @type {number | undefined} */ (200);
  const detach = attachControls(
    root,
    () => ({ state: "playing", track: { duration_seconds: duration } }),
    async (action, pos) => {
      sent.push([action, pos]);
      return { ok: true };
    },
  );

  // Transport button click
  const nextBtn = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="next"]')
  );
  nextBtn.click();

  // Time-bar click (valid, zero-width rect, and unknown duration)
  const bar = /** @type {HTMLElement} */ (root.querySelector(".time-bar"));
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 10, width: 100 });
  bar.dispatchEvent(
    new dom.window.MouseEvent("click", { bubbles: true, clientX: 60 }),
  );
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 10, width: 0 });
  bar.dispatchEvent(
    new dom.window.MouseEvent("click", { bubbles: true, clientX: 60 }),
  );
  duration = undefined;
  bar.dispatchEvent(
    new dom.window.MouseEvent("click", { bubbles: true, clientX: 60 }),
  );

  // Click on non-element text node and unrelated container
  const textNode = dom.window.document.createTextNode("plain");
  root.append(textNode);
  textNode.dispatchEvent(new dom.window.MouseEvent("click", { bubbles: true }));

  // Double-click on sung lyric line seeks to 12.5s; bad/gap lines ignored
  const sung = /** @type {HTMLElement} */ (
    root.querySelector('.line[data-seek-ms="12500"]')
  );
  sung.dispatchEvent(new dom.window.MouseEvent("dblclick", { bubbles: true }));
  const bad = /** @type {HTMLElement} */ (
    root.querySelector('.line[data-seek-ms="bad"]')
  );
  bad.dispatchEvent(new dom.window.MouseEvent("dblclick", { bubbles: true }));
  const gap = /** @type {HTMLElement} */ (root.querySelector(".gap-mark"));
  gap.dispatchEvent(new dom.window.MouseEvent("dblclick", { bubbles: true }));

  await Promise.resolve();
  assert.deepEqual(sent, [
    ["next", undefined],
    ["seek", 100],
    ["seek", 12.5],
  ]);

  // Play/Pause flips glyph optimistically, ignores re-clicks while busy, and survives frame sync.
  const pp = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="playpause"]')
  );
  assert.equal(pp.textContent, "❚❚");
  pp.click();
  pp.click(); // ignored while aria-disabled="true"
  assert.equal(pp.textContent, "▶");
  assert.equal(pp.getAttribute("aria-disabled"), "true");
  syncControls(root, true);
  assert.equal(pp.textContent, "▶");
  syncControls(root, false);
  assert.equal(pp.dataset.pendingPlaying, undefined);
  await Promise.resolve();
  assert.equal(pp.getAttribute("aria-disabled"), null);

  detach();

  // Authoritative state in HTTP reply holds pendingPlaying until SSE catches up (no rAF flicker).
  const detachAuth = attachControls(
    root,
    () => ({ state: "paused", track: { duration_seconds: 200 } }),
    async () => ({ ok: true, state: "paused" }),
  );
  pp.click();
  assert.equal(pp.textContent, "❚❚");
  await Promise.resolve();
  assert.equal(pp.textContent, "▶");
  assert.equal(pp.dataset.pendingPlaying, "false");
  syncControls(root, true);
  assert.equal(pp.textContent, "▶");
  syncControls(root, false);
  assert.equal(pp.dataset.pendingPlaying, undefined);
  detachAuth();

  // Failed playpause reverts button back to live view state.
  let liveState = "paused";
  const detachFail = attachControls(
    root,
    () => ({ state: liveState, track: { duration_seconds: 200 } }),
    async () => ({ ok: false }),
  );
  pp.click();
  assert.equal(pp.textContent, "❚❚");
  await Promise.resolve();
  assert.equal(pp.textContent, "▶");
  assert.equal(pp.getAttribute("aria-label"), "Play");
  liveState = "playing";
  syncControls(root, true);
  pp.click();
  await Promise.resolve();
  assert.equal(pp.textContent, "❚❚");
  detachFail();
});

test("attachControls does not re-stick pendingPlaying when SSE beats HTTP 200", async () => {
  const dom = new JSDOM('<main><div class="time-header"></div></main>');
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  syncControls(root, false);

  /** @type {(reply: { ok: boolean, state?: "playing" | "paused" }) => void} */
  let resolveSend = () => {};
  const detach = attachControls(
    root,
    () => ({ state: "paused", track: { duration_seconds: 200 } }),
    () =>
      new Promise((resolve) => {
        resolveSend = resolve;
      }),
  );

  const pp = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="playpause"]')
  );
  pp.click();
  assert.equal(pp.dataset.pendingPlaying, "true");

  // SSE delivers "playing" before HTTP 200 arrives, clearing pendingPlaying.
  syncControls(root, true);
  assert.equal(pp.dataset.pendingPlaying, undefined);

  // HTTP 200 then arrives with state "playing" and must NOT re-set pendingPlaying.
  resolveSend({ ok: true, state: "playing" });
  await Promise.resolve();
  assert.equal(pp.dataset.pendingPlaying, undefined);
  assert.equal(pp.getAttribute("aria-disabled"), null);

  // A subsequent external pause updates the button immediately.
  syncControls(root, false);
  assert.equal(pp.getAttribute("aria-label"), "Play");
  assert.equal(pp.textContent, "▶");

  // Plain { ok: true } without state clears pendingPlaying when SSE has not moved.
  pp.click();
  assert.equal(pp.dataset.pendingPlaying, "true");
  resolveSend({ ok: true });
  await Promise.resolve();
  assert.equal(pp.dataset.pendingPlaying, undefined);
  detach();
});

test("attachControls preserves busy state across bar rebuilds and ignores stale replies", async () => {
  const dom = new JSDOM('<main><div class="time-header"></div></main>');
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  syncControls(root, true);

  /** @type {Array<(reply: { ok: boolean, state?: "playing" | "paused" }) => void>} */
  const pending = [];
  const detach = attachControls(
    root,
    () => ({ state: "playing", track: { duration_seconds: 200 } }),
    () =>
      new Promise((resolve) => {
        pending.push(resolve);
      }),
  );

  // Start a "next" request, then rebuild .player-controls mid-flight.
  const firstNext = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="next"]')
  );
  firstNext.click();
  assert.equal(pending.length, 1);

  root.innerHTML = '<div class="time-header"></div>';
  syncControls(root, true);
  const rebuiltNext = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="next"]')
  );
  assert.equal(rebuiltNext.getAttribute("aria-disabled"), "true");
  assert.equal(rebuiltNext.classList.contains("is-busy"), true);

  // Clicking the rebuilt busy button does not dispatch a second request.
  rebuiltNext.click();
  assert.equal(pending.length, 1);

  pending[0]({ ok: true });
  await Promise.resolve();
  assert.equal(rebuiltNext.getAttribute("aria-disabled"), null);
  assert.equal(rebuiltNext.classList.contains("is-busy"), false);

  // Overlapping requests for the same action ignore stale replies via generation counter.
  const pp = /** @type {HTMLButtonElement} */ (
    root.querySelector('button[data-action="playpause"]')
  );
  pp.click();
  pp.removeAttribute("aria-disabled");
  pp.click();
  assert.equal(pending.length, 3);

  // Stale first reply must not clear busy state or overwrite the newer request.
  pending[1]({ ok: true, state: "playing" });
  await Promise.resolve();
  assert.equal(pp.getAttribute("aria-disabled"), "true");
  assert.equal(pp.classList.contains("is-busy"), true);

  // Latest reply clears busy state and applies its authoritative state.
  pending[2]({ ok: true, state: "paused" });
  await Promise.resolve();
  assert.equal(pp.getAttribute("aria-disabled"), null);
  assert.equal(pp.classList.contains("is-busy"), false);
  assert.equal(pp.textContent, "▶");
  detach();
});

test("attachControls integrates drag-to-scrub without double-seeking on trailing click", async () => {
  const dom = new JSDOM(
    '<main><div class="time-header"><div class="time-bar"><div class="time-fill"></div></div></div></main>',
  );
  const root = /** @type {HTMLElement} */ (
    dom.window.document.querySelector("main")
  );
  const bar = /** @type {HTMLElement} */ (root.querySelector(".time-bar"));
  bar.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ left: 0, width: 200 });

  /** @type {Array<[string, number | undefined]>} */
  const sent = [];
  const detach = attachControls(
    root,
    () => ({ state: "playing", track: { duration_seconds: 100 } }),
    async (action, pos) => {
      sent.push([action, pos]);
      return { ok: true };
    },
  );

  const ptr = (type, clientX) => {
    const ev = new dom.window.MouseEvent(type, {
      bubbles: true,
      cancelable: true,
      clientX,
      button: 0,
    });
    Object.defineProperty(ev, "pointerId", { value: 1 });
    return ev;
  };

  // Drag scrub sends exactly one seek on pointerup; trailing click is consumed.
  bar.dispatchEvent(ptr("pointerdown", 50));
  assert.equal(bar.classList.contains("is-scrubbing"), true);
  bar.dispatchEvent(ptr("pointermove", 150));
  assert.deepEqual(sent, []);
  bar.dispatchEvent(ptr("pointerup", 150));
  assert.deepEqual(sent, [["seek", 75]]);
  bar.dispatchEvent(
    new dom.window.MouseEvent("click", { bubbles: true, clientX: 150 }),
  );
  assert.deepEqual(sent, [["seek", 75]]);
  // Plain click without prior pointerdown still seeks cleanly.
  bar.dispatchEvent(
    new dom.window.MouseEvent("click", { bubbles: true, clientX: 100 }),
  );
  await Promise.resolve();
  assert.deepEqual(sent, [
    ["seek", 75],
    ["seek", 50],
  ]);

  detach();
});
