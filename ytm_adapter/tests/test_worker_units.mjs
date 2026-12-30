// Unit tests for worker_storage.js (L12), worker_ops.js (M14, L16), and
// worker.js (M15, N8).
import assert from "node:assert/strict";
import test from "node:test";

import {
  bumpBackoffEpoch,
  createTrackedRelayFetch,
  getBackoffEpoch,
  handleTestConnection,
  mergeDrainedQueue,
  nextRelayStatusSeq,
  recordRelayStatusIfLatest,
} from "../extension/worker_ops.js";
import {
  SESSION_KEY_RELAY_STATUS,
  SESSION_KEY_STORE_STATUS,
  STORAGE_KEY_CONFIG,
  STORAGE_KEY_QUEUE,
  isYoutubeMusicTabSender,
} from "../extension/worker_storage.js";

const EXT_ID = "test-extension-id";
const TOKEN = "a".repeat(64);

function createMockChrome() {
  /** @type {Record<string, unknown>} */
  const localData = {};
  /** @type {Record<string, unknown>} */
  const sessionData = {};
  /** @type {Array<(message: unknown, sender: unknown, sendResponse: (r: unknown) => void) => boolean>} */
  const messageListeners = [];
  const callOrder = [];
  let resolveAccessLevel = () => {};
  const accessLevelGate = new Promise((resolve) => {
    resolveAccessLevel = resolve;
  });
  let gateAccessLevel = false;

  const makeArea = (store, isLocal) => ({
    async get(keys) {
      const list = Array.isArray(keys) ? keys : [keys];
      /** @type {Record<string, unknown>} */
      const out = {};
      for (const key of list) {
        if (key in store) {
          out[key] = structuredClone(store[key]);
        }
      }
      return out;
    },
    async set(items) {
      if (isLocal) {
        callOrder.push("local.set");
      }
      for (const [key, value] of Object.entries(items)) {
        store[key] = structuredClone(value);
      }
    },
    ...(isLocal
      ? {
          async setAccessLevel(opts) {
            callOrder.push(`setAccessLevel:${opts.accessLevel}`);
            if (gateAccessLevel) {
              await accessLevelGate;
            }
            callOrder.push("setAccessLevel:done");
          },
        }
      : {}),
  });

  return {
    localData,
    sessionData,
    callOrder,
    setGateAccessLevel(val) {
      gateAccessLevel = val;
    },
    releaseAccessLevel() {
      resolveAccessLevel();
    },
    dispatchMessage(message, sender) {
      return new Promise((resolve) => {
        for (const fn of messageListeners) {
          fn(message, sender, resolve);
        }
      });
    },
    api: {
      storage: {
        local: makeArea(localData, true),
        session: makeArea(sessionData, false),
      },
      runtime: {
        id: EXT_ID,
        getManifest: () => ({ version: "0.1.0" }),
        getURL: (path) => `chrome-extension://${EXT_ID}/${path}`,
        onInstalled: { addListener() {} },
        onStartup: { addListener() {} },
        onMessage: {
          addListener(fn) {
            messageListeners.push(fn);
          },
        },
      },
      alarms: {
        async get() {
          return undefined;
        },
        create() {},
        onAlarm: { addListener() {} },
      },
      tabs: {
        onRemoved: { addListener() {} },
      },
    },
  };
}

test("L12: isYoutubeMusicTabSender requires origin or url matching music.youtube.com", () => {
  const prevChrome = globalThis.chrome;
  const mock = createMockChrome();
  globalThis.chrome = mock.api;
  try {
    assert.equal(
      isYoutubeMusicTabSender({ id: EXT_ID, tab: { id: 1 } }),
      false,
    );
    assert.equal(
      isYoutubeMusicTabSender({
        id: EXT_ID,
        tab: { id: 1 },
        origin: "https://music.youtube.com",
      }),
      true,
    );
    assert.equal(
      isYoutubeMusicTabSender({
        id: EXT_ID,
        tab: { id: 1 },
        url: "https://music.youtube.com/watch?v=VidSample01",
      }),
      true,
    );
    assert.equal(
      isYoutubeMusicTabSender({
        id: EXT_ID,
        tab: { id: 1 },
        origin: "https://evil.example",
        url: "https://music.youtube.com/",
      }),
      false,
    );
    assert.equal(
      isYoutubeMusicTabSender({
        id: EXT_ID,
        tab: { id: 1 },
        origin: "https://music.youtube.com",
        url: "https://evil.example/",
      }),
      false,
    );
  } finally {
    globalThis.chrome = prevChrome;
  }
});

test("M14: mergeDrainedQueue preserves concurrent backoff reset when backoff epoch advances", () => {
  const r1 = { id: 1 };
  const r2 = { id: 2 };
  const snapshotPending = [r1];
  const current = {
    pending: [r1, r2],
    refused: [],
    backoffIndex: 0,
    nextRetryAt: null,
  };
  const drained = {
    queue: {
      pending: [r1],
      refused: [],
      backoffIndex: 2,
      nextRetryAt: 1700000060,
    },
    lastStatus: { ok: false, status: 503, terminal: false, message: "down" },
  };

  // Same epoch: drained backoff applies.
  const sameEpoch = mergeDrainedQueue(current, snapshotPending, drained, 5, 5);
  assert.equal(sameEpoch.backoffIndex, 2);
  assert.equal(sameEpoch.nextRetryAt, 1700000060);
  assert.deepEqual(sameEpoch.pending, [r1, r2]);

  // Advanced epoch (concurrent backoff reset): current backoff is preserved.
  const before = getBackoffEpoch();
  const after = bumpBackoffEpoch();
  assert.equal(after, before + 1);
  const resetMerged = mergeDrainedQueue(
    current,
    snapshotPending,
    drained,
    before,
    after,
  );
  assert.equal(resetMerged.backoffIndex, 0);
  assert.equal(resetMerged.nextRetryAt, null);
  assert.deepEqual(resetMerged.pending, [r1, r2]);
});

test("L16: trackedRelayFetch ignores stale out-of-order responses", async () => {
  const prevChrome = globalThis.chrome;
  const mock = createMockChrome();
  globalThis.chrome = mock.api;
  try {
    /** @type {Array<(res: Response) => void>} */
    const resolvers = [];
    const trackedFetch = createTrackedRelayFetch(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve);
        }),
    );

    const p1 = trackedFetch("http://127.0.0.1:47832/1/submit-listens", {});
    const p2 = trackedFetch("http://127.0.0.1:47832/1/submit-listens", {});

    // Newer request (#2) finishes first with 200 OK.
    resolvers[1](new Response("ok", { status: 200 }));
    await p2;
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].ok, true);
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].status, 200);

    // Older request (#1) finishes late with 503: must NOT overwrite #2's status.
    resolvers[0](new Response("down", { status: 503 }));
    await p1;
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].ok, true);
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].status, 200);
  } finally {
    globalThis.chrome = prevChrome;
  }
});

test("M15 & N8: worker awaits ensureStorageAccessLevel and closes open play when clearing token", async () => {
  const prevChrome = globalThis.chrome;
  const prevFetch = globalThis.fetch;
  const mock = createMockChrome();
  mock.setGateAccessLevel(true);
  globalThis.chrome = mock.api;

  /** @type {Array<{ url: string, body: Record<string, unknown> }>} */
  const posted = [];
  globalThis.fetch = async (url, init) => {
    posted.push({
      url: String(url),
      body: JSON.parse(String(init?.body ?? "{}")),
    });
    return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
  };

  try {
    await import("../extension/worker.js");

    const trustedSender = {
      id: EXT_ID,
      url: `chrome-extension://${EXT_ID}/options.html`,
    };
    const tabSender = {
      id: EXT_ID,
      tab: { id: 10 },
      origin: "https://music.youtube.com",
      url: "https://music.youtube.com/watch?v=VidSample01",
    };

    // N8: saveConfig waits for setAccessLevel to finish before local.set.
    const savePromise = mock.dispatchMessage(
      {
        type: "saveConfig",
        token: TOKEN,
        storePort: 47831,
        relayPort: 47832,
        enabled: true,
        device: "",
        deviceType: "",
      },
      trustedSender,
    );
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(mock.localData[STORAGE_KEY_CONFIG], undefined);
    mock.releaseAccessLevel();
    const saveRes = await savePromise;
    assert.equal(saveRes.ok, true);
    assert.ok(
      mock.callOrder.indexOf("setAccessLevel:done") <
        mock.callOrder.indexOf("local.set"),
    );

    // Start playing and advance 5 seconds so play is eligible for a single listen.
    await mock.dispatchMessage(
      {
        type: "snapshot",
        isAd: false,
        now: 1700000000,
        state: "playing",
        title: "Harbor Lights",
        artist: "The Paper Lanterns",
        album: "Noon Tides",
        pageUrl: "https://music.youtube.com/watch?v=VidSample01",
        linkHref: null,
        artwork: [],
        position: 0,
        duration: 240,
        playbackRate: 1.0,
      },
      tabSender,
    );
    await mock.dispatchMessage(
      {
        type: "snapshot",
        isAd: false,
        now: 1700000005,
        state: "playing",
        title: "Harbor Lights",
        artist: "The Paper Lanterns",
        album: "Noon Tides",
        pageUrl: "https://music.youtube.com/watch?v=VidSample01",
        linkHref: null,
        artwork: [],
        position: 5,
        duration: 240,
        playbackRate: 1.0,
      },
      tabSender,
    );

    // M15: Clearing the token submits `stopped` to relay, enqueues the eligible
    // `single` listen, and resets engineState.
    const clearRes = await mock.dispatchMessage(
      {
        type: "saveConfig",
        token: "",
        storePort: 47831,
        relayPort: 47832,
        enabled: true,
        device: "",
        deviceType: "",
      },
      trustedSender,
    );
    assert.equal(clearRes.ok, true);
    await new Promise((r) => setTimeout(r, 10));

    const stoppedCalls = posted.filter(
      (call) =>
        call.body.listen_type === "playing_now" &&
        call.body.payload[0].track_metadata.additional_info.ls_state ===
          "stopped",
    );
    assert.equal(stoppedCalls.length, 1);
    assert.equal(mock.localData[STORAGE_KEY_QUEUE].pending.length, 1);
    assert.equal(
      mock.localData[STORAGE_KEY_QUEUE].pending[0].listen_type,
      "single",
    );
    assert.equal(mock.sessionData.engineState.openPlay, null);
  } finally {
    globalThis.chrome = prevChrome;
    globalThis.fetch = prevFetch;
  }
});

test("relay status updates serialize seq checks and session writes under withLock", async () => {
  const prevChrome = globalThis.chrome;
  const prevFetch = globalThis.fetch;
  const mock = createMockChrome();
  globalThis.chrome = mock.api;

  /** @type {Promise<void>} */
  let tail = Promise.resolve();
  /** @template T @param {() => Promise<T>} task @returns {Promise<T>} */
  const withLock = (task) => {
    const next = tail.then(task, task);
    tail = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  };

  let releaseFirstSet = () => {};
  let firstSetGated = true;
  const originalSessionSet = mock.api.storage.session.set;
  mock.api.storage.session.set = async (items) => {
    if (firstSetGated && SESSION_KEY_RELAY_STATUS in items) {
      firstSetGated = false;
      await new Promise((resolve) => {
        releaseFirstSet = resolve;
      });
    }
    return originalSessionSet(items);
  };

  try {
    const seq1 = nextRelayStatusSeq();
    const seq2 = nextRelayStatusSeq();

    // Start writing seq1 (gated inside saveSession while holding withLock).
    const write1 = recordRelayStatusIfLatest(
      seq1,
      { ok: false, status: 503, message: "older", updatedAt: 10 },
      withLock,
    );
    await new Promise((r) => setTimeout(r, 0));

    // Queue seq2 behind withLock; it must run strictly after seq1's saveSession.
    const write2 = recordRelayStatusIfLatest(
      seq2,
      { ok: true, status: 200, message: "newer", updatedAt: 20 },
      withLock,
    );

    releaseFirstSet();
    const [applied1, applied2] = await Promise.all([write1, write2]);
    assert.equal(applied1, true);
    assert.equal(applied2, true);
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].message, "newer");

    // A stale handleTestConnection whose relaySeq is overtaken before withLock
    // must not overwrite the newer relay status.
    mock.localData[STORAGE_KEY_CONFIG] = {
      token: TOKEN,
      storePort: 47831,
      relayPort: 47832,
      enabled: true,
      device: "",
      deviceType: "",
    };
    let releaseProbe = () => {};
    globalThis.fetch = async (url) => {
      if (String(url).includes("/now")) {
        await new Promise((resolve) => {
          releaseProbe = resolve;
        });
        return new Response("down", { status: 503 });
      }
      return new Response(JSON.stringify({ valid: true }), { status: 200 });
    };
    const probePromise = handleTestConnection({}, withLock);
    await new Promise((r) => setTimeout(r, 0));

    const newerSeq = nextRelayStatusSeq();
    await recordRelayStatusIfLatest(
      newerSeq,
      { ok: true, status: 200, message: "latest-live", updatedAt: 30 },
      withLock,
    );
    releaseProbe();
    const probeRes = await probePromise;
    assert.equal(probeRes.ok, true);
    assert.equal(
      mock.sessionData[SESSION_KEY_RELAY_STATUS].message,
      "latest-live",
    );

    // L1: A superseded probe must not overwrite store or relay status when
    // saved config changes while the probe is in flight.
    const keptStore = { ok: true, status: 200, message: "kept-store", updatedAt: 40 };
    const keptRelay = { ok: true, status: 200, message: "kept-relay", updatedAt: 40 };
    mock.sessionData[SESSION_KEY_STORE_STATUS] = keptStore;
    mock.sessionData[SESSION_KEY_RELAY_STATUS] = keptRelay;
    let releaseSuperseded = () => {};
    globalThis.fetch = async (url) => {
      if (String(url).includes("/now")) {
        await new Promise((resolve) => { releaseSuperseded = resolve; });
        return new Response("down", { status: 503 });
      }
      return new Response(JSON.stringify({ valid: false }), { status: 401 });
    };
    const supersededProbe = handleTestConnection({}, withLock);
    await new Promise((r) => setTimeout(r, 0));
    mock.localData[STORAGE_KEY_CONFIG] = {
      ...mock.localData[STORAGE_KEY_CONFIG],
      token: "b".repeat(64),
      storePort: 47931,
      relayPort: 47932,
    };
    releaseSuperseded();
    assert.equal((await supersededProbe).ok, true);
    assert.equal(mock.sessionData[SESSION_KEY_STORE_STATUS].message, "kept-store");
    assert.equal(mock.sessionData[SESSION_KEY_RELAY_STATUS].message, "kept-relay");
  } finally {
    globalThis.chrome = prevChrome;
    globalThis.fetch = prevFetch;
  }
});
