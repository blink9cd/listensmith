// stream.js with its browser seams faked: EventSource, fetch, setTimeout
// (node's mock timers), and the Wake Lock. Nothing here opens a socket.
import assert from "node:assert/strict";
import test, { mock } from "node:test";

import {
  CACHE_CAP,
  RECONNECT_SCHEDULE_MS,
  connect,
  fetchOnce,
  getFresh,
  keepAwake,
} from "./stream.js";

/** A stand-in EventSource recording every instance and its listeners. */
class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  /** @type {FakeEventSource[]} */
  static made = [];

  constructor(url) {
    this.url = url;
    this.readyState = FakeEventSource.CONNECTING;
    this.listeners = new Map();
    FakeEventSource.made.push(this);
  }

  addEventListener(type, listener) {
    this.listeners.set(type, listener);
  }

  /** Fire `type` with `readyState` set to `state`. */
  fire(type, state, data) {
    this.readyState = state;
    this.listeners.get(type)({ data });
  }
}

/** Run `body` with the fake EventSource and mock timers installed. */
function withFakes(body) {
  const saved = globalThis.EventSource;
  globalThis.EventSource = FakeEventSource;
  FakeEventSource.made = [];
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
    body();
  } finally {
    mock.timers.reset();
    globalThis.EventSource = saved;
  }
}

test("each now event's view reaches onView; a non-JSON one is skipped", () => {
  withFakes(() => {
    const seen = [];
    const warn = mock.method(console, "warn", () => {});
    connect("/events", (view) => seen.push(view));
    const [source] = FakeEventSource.made;
    assert.equal(source.url, "/events");
    source.fire("now", FakeEventSource.OPEN, '{"state":"idle"}');
    source.fire("now", FakeEventSource.OPEN, "not json");
    assert.deepEqual(seen, [{ state: "idle" }]);
    assert.equal(warn.mock.callCount(), 1);
    warn.mock.restore();
  });
});

test("each build event's id reaches onBuild; a non-JSON one is skipped", () => {
  withFakes(() => {
    const builds = [];
    const views = [];
    const warn = mock.method(console, "warn", () => {});
    connect(
      "/events",
      (view) => views.push(view),
      (id) => builds.push(id),
    );
    const [source] = FakeEventSource.made;
    source.fire("build", FakeEventSource.OPEN, '{"id":"a1b2c3d4e5f60718"}');
    source.fire("build", FakeEventSource.OPEN, "not json");
    source.fire("build", FakeEventSource.OPEN, "{}");
    assert.deepEqual(builds, ["a1b2c3d4e5f60718", undefined]);
    assert.deepEqual(views, []);
    assert.equal(warn.mock.callCount(), 1);
    warn.mock.restore();
  });
});

test("without onBuild a build event is ignored", () => {
  withFakes(() => {
    connect("/events", () => {});
    const [source] = FakeEventSource.made;
    assert.equal(source.listeners.has("build"), false);
  });
});

test("an error the browser retries itself opens nothing new", () => {
  withFakes(() => {
    connect("/events", () => {});
    FakeEventSource.made[0].fire("error", FakeEventSource.CONNECTING);
    mock.timers.tick(Math.max(...RECONNECT_SCHEDULE_MS));
    assert.equal(FakeEventSource.made.length, 1);
  });
});

test("a closed stream reopens on the escalating schedule, capped", () => {
  withFakes(() => {
    connect("/events", () => {});
    const waits = [...RECONNECT_SCHEDULE_MS, RECONNECT_SCHEDULE_MS.at(-1)];
    waits.forEach((wait, index) => {
      FakeEventSource.made[index].fire("error", FakeEventSource.CLOSED);
      mock.timers.tick(wait - 1);
      assert.equal(FakeEventSource.made.length, index + 1, `before ${wait}`);
      mock.timers.tick(1);
      assert.equal(FakeEventSource.made.length, index + 2, `at ${wait}`);
    });
  });
});

test("a successful open starts the schedule again from its first wait", () => {
  withFakes(() => {
    connect("/events", () => {});
    FakeEventSource.made[0].fire("error", FakeEventSource.CLOSED);
    mock.timers.tick(RECONNECT_SCHEDULE_MS[0]);
    FakeEventSource.made[1].fire("error", FakeEventSource.CLOSED);
    mock.timers.tick(RECONNECT_SCHEDULE_MS[1]);
    const third = FakeEventSource.made[2];
    third.fire("open", FakeEventSource.OPEN);
    third.fire("error", FakeEventSource.CLOSED);
    mock.timers.tick(RECONNECT_SCHEDULE_MS[0]);
    assert.equal(FakeEventSource.made.length, 4);
  });
});

/** Install a fetch answering every path with `{path}`; return its calls. */
function fakeFetch(t, ok = true) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (path) => {
    calls.push(path);
    return { ok, json: async () => ({ path }) };
  });
  return calls;
}

test("fetchOnce asks each wanted route once per key", async (t) => {
  const calls = fakeFetch(t);
  const wants = { lyrics: true, artist: false };
  const first = await fetchOnce("k_once0000001", wants);
  await fetchOnce("k_once0000001", wants);
  assert.deepEqual(calls, ["/lyrics/k_once0000001"]);
  assert.deepEqual(first, {
    lyrics: { path: "/lyrics/k_once0000001" },
    artist: undefined,
    album: undefined,
    song: undefined,
  });
});

test("fetchOnce asks for the album and song notes when wanted", async (t) => {
  const calls = fakeFetch(t);
  const wants = { lyrics: false, artist: false, album: true, song: true };
  const got = await fetchOnce("k_notes000001", wants);
  await fetchOnce("k_notes000001", wants);
  assert.deepEqual(calls, ["/album/k_notes000001", "/song/k_notes000001"]);
  assert.deepEqual(got.album, { path: "/album/k_notes000001" });
  assert.deepEqual(got.song, { path: "/song/k_notes000001" });
});

test("a refused fetch is not cached, so the next event asks again", async (t) => {
  const calls = fakeFetch(t, false);
  const wants = { lyrics: false, artist: true };
  assert.deepEqual(await fetchOnce("k_refused0001", wants), {
    lyrics: undefined,
    artist: undefined,
    album: undefined,
    song: undefined,
  });
  await fetchOnce("k_refused0001", wants);
  assert.equal(calls.length, 2);
});

test("past the cap the oldest cached record is dropped", async (t) => {
  const calls = fakeFetch(t);
  const wants = { lyrics: true, artist: false };
  const keys = Array.from({ length: CACHE_CAP + 1 }, (_, i) => `k_cap${i}`);
  for (const key of keys) {
    await fetchOnce(key, wants);
  }
  // The newest is still held; the oldest was pushed out and is asked again.
  await fetchOnce(keys.at(-1), wants);
  assert.equal(calls.length, CACHE_CAP + 1);
  await fetchOnce(keys[0], wants);
  assert.equal(calls.length, CACHE_CAP + 2);
  assert.equal(calls.at(-1), "/lyrics/k_cap0");
});

test("a refresh asks for the lyrics again, and keeps the new answer", async (t) => {
  const calls = fakeFetch(t);
  const wants = { lyrics: true, artist: true };
  const first = await fetchOnce("k_retimed0001", wants);
  const again = await fetchOnce("k_retimed0001", wants, true);
  // The lyrics are asked twice, the artist record once.
  assert.deepEqual(calls, [
    "/lyrics/k_retimed0001",
    "/artist/k_retimed0001",
    "/lyrics/k_retimed0001",
  ]);
  assert.notEqual(again.lyrics, first.lyrics);
  assert.equal(again.artist, first.artist);
  // The refreshed answer is the one held from now on.
  const held = await fetchOnce("k_retimed0001", wants);
  assert.equal(held.lyrics, again.lyrics);
  assert.equal(calls.length, 3);
});

test("getFresh asks every time, past the browser's cache too", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    calls.push({ path, cache: options.cache });
    return { ok: true, json: async () => ({ albums: [] }) };
  });
  assert.deepEqual(await getFresh("/recent"), { albums: [] });
  await getFresh("/recent");
  assert.deepEqual(calls, [
    { path: "/recent", cache: "no-store" },
    { path: "/recent", cache: "no-store" },
  ]);
});

test("a 503 from /track-facts or /status is no answer, its body unread", async (t) => {
  // A relay that has never read the store answers Track facts 503, with a
  // JSON error body that must never be taken for facts.
  let read = 0;
  t.mock.method(globalThis, "fetch", async () => ({
    ok: false,
    status: 503,
    json: async () => {
      read += 1;
      return { format: 1, track: 0, album: 0, artist: 0, first_played: 0 };
    },
  }));
  assert.equal(await getFresh("/track-facts/k_unread00001"), undefined);
  assert.equal(await getFresh("/status"), undefined);
  assert.equal(read, 0);
});

test("getFresh answers undefined when refused or offline", async (t) => {
  fakeFetch(t, false);
  assert.equal(await getFresh("/recent"), undefined);
  t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("offline");
  });
  assert.equal(await getFresh("/recent"), undefined);
});

/** A stand-in WakeLockSentinel: release() fires its release listeners. */
class FakeSentinel {
  constructor() {
    this.released = false;
    this.listeners = [];
  }

  addEventListener(type, listener) {
    assert.equal(type, "release");
    this.listeners.push(listener);
  }

  /** What the browser does when it drops the lock itself (the page hid). */
  drop() {
    this.released = true;
    for (const listener of this.listeners) {
      listener();
    }
  }

  async release() {
    this.drop();
  }
}

/** A refusal shaped like the browser's, a DOMException's name and all. */
function refusal() {
  return Object.assign(new Error("refused"), { name: "NotAllowedError" });
}

/**
 * Run `body` with a fake navigator.wakeLock and document installed. The
 * fake's `requests` holds a grant and a refuse for each request, so a test
 * settles them when it wants; `sentinels` holds each lock granted.
 */
async function withWakeLock(body, { supported = true } = {}) {
  const saved = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const fake = { requests: [], sentinels: [], listeners: new Map() };
  const wakeLock = {
    request: (type) => {
      assert.equal(type, "screen");
      return new Promise((resolve, reject) => {
        const grant = () => {
          const sentinel = new FakeSentinel();
          fake.sentinels.push(sentinel);
          resolve(sentinel);
        };
        fake.requests.push({ grant, refuse: () => reject(refusal()) });
      });
    },
  };
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: supported ? { wakeLock } : {},
  });
  globalThis.document = {
    visibilityState: "visible",
    addEventListener: (type, listener) => fake.listeners.set(type, listener),
  };
  fake.show = (state) => {
    globalThis.document.visibilityState = state;
    fake.listeners.get("visibilitychange")();
  };
  try {
    await body(fake);
  } finally {
    Object.defineProperty(globalThis, "navigator", saved);
    delete globalThis.document;
  }
}

/** Let every settled promise's callbacks run. */
const flush = () => new Promise((resolve) => setImmediate(resolve));

test("with no Wake Lock in the browser, wanting it does nothing", async () => {
  await withWakeLock(
    async (fake) => {
      const setAwake = keepAwake();
      setAwake(true);
      setAwake(false);
      assert.equal(fake.listeners.size, 0);
    },
    { supported: false },
  );
});

test("wanted, the lock is asked for once and held", async () => {
  await withWakeLock(async (fake) => {
    const setAwake = keepAwake();
    assert.equal(fake.requests.length, 0);
    setAwake(true);
    setAwake(true); // still pending: no second request
    fake.requests[0].grant();
    await flush();
    setAwake(true); // held: no second request
    assert.equal(fake.requests.length, 1);
  });
});

test("a release that fails is logged, never left unhandled", async (t) => {
  await withWakeLock(async (fake) => {
    const info = t.mock.method(console, "info", () => {});
    const setAwake = keepAwake();
    setAwake(true);
    fake.requests[0].grant();
    await flush();
    fake.sentinels[0].release = async () => {
      throw refusal();
    };
    setAwake(false);
    await flush();
    assert.equal(info.mock.callCount(), 1);
    assert.match(info.mock.calls[0].arguments[0], /release/);
  });
});

test("unwanted, the held lock is released, and asked for again later", async () => {
  await withWakeLock(async (fake) => {
    const setAwake = keepAwake();
    setAwake(true);
    fake.requests[0].grant();
    await flush();
    setAwake(false);
    assert.equal(fake.sentinels[0].released, true);
    setAwake(false); // nothing held: nothing to release
    setAwake(true);
    assert.equal(fake.requests.length, 2);
  });
});

test("a lock granted after it stopped being wanted is released at once", async () => {
  await withWakeLock(async (fake) => {
    const setAwake = keepAwake();
    setAwake(true);
    setAwake(false);
    fake.requests[0].grant();
    await flush();
    assert.equal(fake.sentinels[0].released, true);
  });
});

test("hidden, nothing is asked until the page is visible and wants it", async () => {
  await withWakeLock(async (fake) => {
    const setAwake = keepAwake();
    fake.show("hidden");
    setAwake(true);
    assert.equal(fake.requests.length, 0);
    fake.show("visible");
    assert.equal(fake.requests.length, 1);
  });
});

test("visible again while unwanted, nothing is asked", async () => {
  await withWakeLock(async (fake) => {
    keepAwake();
    fake.show("hidden");
    fake.show("visible");
    assert.equal(fake.requests.length, 0);
  });
});

test("a lock the browser dropped on hiding is asked again on showing", async () => {
  await withWakeLock(async (fake) => {
    const setAwake = keepAwake();
    setAwake(true);
    fake.requests[0].grant();
    await flush();
    fake.sentinels[0].drop();
    fake.show("visible");
    assert.equal(fake.requests.length, 2);
  });
});

test("a refused request is logged, and the next want asks again", async (t) => {
  await withWakeLock(async (fake) => {
    const info = t.mock.method(console, "info", () => {});
    const setAwake = keepAwake();
    setAwake(true);
    fake.requests[0].refuse();
    await flush();
    assert.equal(info.mock.callCount(), 1);
    assert.match(info.mock.calls[0].arguments[0], /NotAllowedError/);
    setAwake(true);
    assert.equal(fake.requests.length, 2);
  });
});
