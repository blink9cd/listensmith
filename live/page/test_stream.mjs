// stream.js with its browser seams faked: EventSource, fetch, and setTimeout
// (node's mock timers). Nothing here opens a socket.
import assert from "node:assert/strict";
import test, { mock } from "node:test";

import {
  CACHE_CAP,
  RECONNECT_SCHEDULE_MS,
  connect,
  fetchOnce,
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
  });
});

test("a refused fetch is not cached, so the next event asks again", async (t) => {
  const calls = fakeFetch(t, false);
  const wants = { lyrics: false, artist: true };
  assert.deepEqual(await fetchOnce("k_refused0001", wants), {
    lyrics: undefined,
    artist: undefined,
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
