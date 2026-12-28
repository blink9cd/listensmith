// The keepers of the answers round two's views fetch: Status polled while
// shown, Track facts once per key change, each adopting only its newest
// answer, with the fetch and the timer faked.
import assert from "node:assert/strict";
import test from "node:test";

import {
  STATUS_POLL_MS,
  keyedKeeper,
  pollKeeper,
  wantedAnswers,
} from "./answer_keepers.js";

/** A fetch the test settles by hand, in any order. */
function fakeFetch() {
  const pending = [];
  const fetch = (...args) =>
    new Promise((resolve) => pending.push({ args, resolve }));
  return {
    fetch,
    pending,
    /** Settle request `index` (in the order asked) with `body`. */
    async answer(index, body) {
      pending[index].resolve(body);
      await new Promise((done) => setImmediate(done));
    },
  };
}

/** An interval the test fires by hand. */
function fakeEvery() {
  const timers = [];
  const every = (ms, run) => {
    const timer = { ms, run };
    timers.push(timer);
    return () => timers.splice(timers.indexOf(timer), 1);
  };
  return { every, timers };
}

/** A parse that keeps objects holding `n`, else refuses. */
const parse = (json) => (typeof json?.n === "number" ? { n: json.n } : null);

/** A poll keeper over fakes, counting redraws. */
function poller() {
  const fetched = fakeFetch();
  const timer = fakeEvery();
  const counts = { redraws: 0 };
  const keeper = pollKeeper(
    () => {
      counts.redraws += 1;
    },
    { fetch: fetched.fetch, every: timer.every },
    parse,
    STATUS_POLL_MS,
  );
  return { keeper, fetched, timer, counts };
}

test("Status is polled every 30 seconds", () => {
  assert.equal(STATUS_POLL_MS, 30000);
});

test("shown, it fetches at once and then on each tick", async () => {
  const { keeper, fetched, timer, counts } = poller();
  assert.equal(keeper.current(), undefined);
  keeper.sync(true);
  keeper.sync(true); // already shown: nothing more
  assert.equal(fetched.pending.length, 1);
  assert.deepEqual(
    timer.timers.map((t) => t.ms),
    [STATUS_POLL_MS],
  );
  await fetched.answer(0, { n: 1 });
  assert.deepEqual(keeper.current(), { n: 1 });
  assert.equal(counts.redraws, 1);
  timer.timers[0].run();
  assert.equal(fetched.pending.length, 2);
  // The same answer again draws nothing new.
  await fetched.answer(1, { n: 1 });
  assert.equal(counts.redraws, 1);
});

test("hidden, it stops polling and drops the answers in flight", async () => {
  const { keeper, fetched, timer, counts } = poller();
  keeper.sync(true);
  keeper.sync(false);
  keeper.sync(false); // already hidden: nothing more
  assert.equal(timer.timers.length, 0);
  await fetched.answer(0, { n: 1 });
  assert.equal(keeper.current(), undefined);
  assert.equal(counts.redraws, 0);
  // Shown again, it fetches again.
  keeper.sync(true);
  assert.equal(fetched.pending.length, 2);
  await fetched.answer(1, { n: 2 });
  assert.deepEqual(keeper.current(), { n: 2 });
});

test("an older answer landing after a newer one is dropped", async () => {
  const { keeper, fetched, timer } = poller();
  keeper.sync(true);
  timer.timers[0].run();
  await fetched.answer(1, { n: 2 });
  await fetched.answer(0, { n: 1 });
  assert.deepEqual(keeper.current(), { n: 2 });
});

test("a failed or malformed answer keeps the one held", async () => {
  const { keeper, fetched, timer } = poller();
  keeper.sync(true);
  await fetched.answer(0, { n: 1 });
  timer.timers[0].run();
  await fetched.answer(1, undefined);
  timer.timers[0].run();
  await fetched.answer(2, { n: "x" });
  assert.deepEqual(keeper.current(), { n: 1 });
});

/** How often the keyed keepers below ask again; any value will do. */
const AGAIN_MS = 30000;

/** Asked again while held: an answer whose `n` is zero. */
const zero = (value) => value.n === 0;

/** A keyed keeper over a fake fetch and timer, counting redraws. */
function keyed() {
  const fetched = fakeFetch();
  const timer = fakeEvery();
  const counts = { redraws: 0 };
  const keeper = keyedKeeper(
    () => {
      counts.redraws += 1;
    },
    { fetch: fetched.fetch, every: timer.every },
    parse,
    zero,
    AGAIN_MS,
  );
  return { keeper, fetched, timer, counts };
}

test("a key's answer that settles it stops the asking again", async () => {
  const { keeper, fetched, timer } = keyed();
  keeper.sync("k_a");
  assert.deepEqual(
    timer.timers.map((t) => t.ms),
    [AGAIN_MS],
  );
  await fetched.answer(0, { n: 3 });
  assert.equal(timer.timers.length, 0);
});

test("a zero answer is asked again on each tick until it settles", async () => {
  const { keeper, fetched, timer, counts } = keyed();
  keeper.sync("k_a");
  await fetched.answer(0, { n: 0 });
  assert.deepEqual(keeper.current("k_a"), { n: 0 });
  assert.equal(timer.timers.length, 1);
  timer.timers[0].run();
  assert.deepEqual(
    fetched.pending.map((p) => p.args),
    [["k_a"], ["k_a"]],
  );
  // The same key on later frames starts no second timer.
  keeper.sync("k_a");
  assert.equal(timer.timers.length, 1);
  // The same zero again keeps the answer held and draws nothing new.
  const before = keeper.current("k_a");
  await fetched.answer(1, { n: 0 });
  assert.equal(keeper.current("k_a"), before);
  assert.equal(counts.redraws, 1);
  timer.timers[0].run();
  await fetched.answer(2, { n: 1 });
  assert.deepEqual(keeper.current("k_a"), { n: 1 });
  assert.equal(timer.timers.length, 0);
  assert.equal(counts.redraws, 2);
});

test("no good answer yet is asked again, and a failure never replaces one", async () => {
  const { keeper, fetched, timer } = keyed();
  keeper.sync("k_a");
  // getFresh answers undefined for a 503, a 404, or a network error.
  await fetched.answer(0, undefined);
  assert.equal(timer.timers.length, 1);
  timer.timers[0].run();
  await fetched.answer(1, { n: 0 });
  timer.timers[0].run();
  await fetched.answer(2, undefined);
  assert.deepEqual(keeper.current("k_a"), { n: 0 });
  assert.equal(timer.timers.length, 1);
});

test("an older ask landing after a newer answer is dropped", async () => {
  const { keeper, fetched, timer } = keyed();
  keeper.sync("k_a");
  timer.timers[0].run();
  await fetched.answer(1, { n: 0 });
  await fetched.answer(0, { n: 5 });
  assert.deepEqual(keeper.current("k_a"), { n: 0 });
  assert.equal(timer.timers.length, 1);
});

test("a new key or a hidden tile stops the old key's asking again", async () => {
  const { keeper, fetched, timer } = keyed();
  keeper.sync("k_a");
  keeper.sync("k_b");
  assert.equal(timer.timers.length, 1);
  keeper.sync(null);
  keeper.sync(null);
  assert.equal(timer.timers.length, 0);
  // Shown again, the same key is asked again, with its own timer.
  keeper.sync("k_b");
  assert.equal(timer.timers.length, 1);
  assert.deepEqual(
    fetched.pending.map((p) => p.args),
    [["k_a"], ["k_b"], ["k_b"]],
  );
});

test("Track facts is fetched once per key change while shown", async () => {
  const { keeper, fetched, counts } = keyed();
  keeper.sync(null); // not shown
  assert.equal(fetched.pending.length, 0);
  keeper.sync("k_a");
  keeper.sync("k_a");
  assert.deepEqual(
    fetched.pending.map((p) => p.args),
    [["k_a"]],
  );
  await fetched.answer(0, { n: 12 });
  assert.deepEqual(keeper.current("k_a"), { n: 12 });
  assert.equal(counts.redraws, 1);
  // Another key's facts are not this one's.
  assert.equal(keeper.current("k_b"), undefined);
  keeper.sync("k_b");
  keeper.sync(null);
  keeper.sync("k_a"); // back again: its counts may have grown
  assert.deepEqual(
    fetched.pending.map((p) => p.args),
    [["k_a"], ["k_b"], ["k_a"]],
  );
});

test("only the newest key's answer is adopted", async () => {
  const { keeper, fetched, counts } = keyed();
  keeper.sync("k_a");
  keeper.sync("k_b");
  await fetched.answer(1, { n: 2 });
  await fetched.answer(0, { n: 1 });
  assert.equal(keeper.current("k_a"), undefined);
  assert.deepEqual(keeper.current("k_b"), { n: 2 });
  assert.equal(counts.redraws, 1);
});

test("a 503 for a key asked again never replaces its earlier good facts", async () => {
  const { keeper, fetched, counts } = keyed();
  keeper.sync("k_a");
  await fetched.answer(0, { n: 12 });
  keeper.sync("k_b");
  keeper.sync("k_a");
  // getFresh answers undefined for a 503, a 404, or a network error.
  await fetched.answer(1, undefined);
  await fetched.answer(2, undefined);
  assert.deepEqual(keeper.current("k_a"), { n: 12 });
  assert.equal(keeper.current("k_b"), undefined);
  assert.equal(counts.redraws, 1);
});

test("a failed or malformed facts answer holds nothing, and marks the key failed", async () => {
  const { keeper, fetched, counts } = keyed();
  keeper.sync("k_a");
  await fetched.answer(0, undefined);
  assert.equal(keeper.failed("k_a"), true);
  keeper.sync("k_b");
  // A new key is still being asked: not failed, though the last one was.
  assert.equal(keeper.failed("k_b"), false);
  assert.equal(keeper.failed("k_a"), false);
  await fetched.answer(1, { n: "x" });
  assert.equal(keeper.current("k_b"), undefined);
  assert.equal(keeper.failed("k_b"), true);
  // Each failure redraws once, so its tile can say there is no answer.
  assert.equal(counts.redraws, 2);
});

test("a key is failed only from its first bad answer until a good one", async () => {
  const { keeper, fetched, timer, counts } = keyed();
  keeper.sync("k_a");
  // Still asking: nothing has answered yet.
  assert.equal(keeper.failed("k_a"), false);
  await fetched.answer(0, undefined);
  assert.equal(keeper.failed("k_a"), true);
  assert.equal(counts.redraws, 1);
  // Failing again on the retry draws nothing new.
  timer.timers[0].run();
  await fetched.answer(1, undefined);
  assert.equal(counts.redraws, 1);
  // A good answer ends it, and a failure after one never brings it back.
  timer.timers[0].run();
  await fetched.answer(2, { n: 0 });
  assert.equal(keeper.failed("k_a"), false);
  timer.timers[0].run();
  await fetched.answer(3, undefined);
  assert.equal(keeper.failed("k_a"), false);
  assert.equal(counts.redraws, 2);
});

test("a failure from before a key change marks nothing failed", async () => {
  const { keeper, fetched, counts } = keyed();
  keeper.sync("k_a");
  keeper.sync("k_b");
  await fetched.answer(0, undefined);
  assert.equal(keeper.failed("k_a"), false);
  assert.equal(keeper.failed("k_b"), false);
  assert.equal(counts.redraws, 0);
});

test("which answers the drawn tiles want fetched", () => {
  assert.deepEqual(wantedAnswers("idle", []), {
    recent: true,
    status: false,
    facts: false,
  });
  assert.deepEqual(wantedAnswers("idle", ["facts", "album", "artist-album"]), {
    recent: true,
    status: false,
    facts: false,
  });
  assert.deepEqual(wantedAnswers("timed", ["cover", "lyrics"]), {
    recent: false,
    status: false,
    facts: false,
  });
  assert.deepEqual(wantedAnswers("art", ["wall", "status", "facts"]), {
    recent: true,
    status: true,
    facts: true,
  });
  assert.deepEqual(wantedAnswers("art", ["album"]), {
    recent: false,
    status: false,
    facts: true,
  });
  assert.deepEqual(wantedAnswers("art", ["artist-album"]), {
    recent: false,
    status: false,
    facts: true,
  });
  assert.deepEqual(wantedAnswers("art", ["history"]), {
    recent: true,
    status: false,
    facts: false,
  });
});
