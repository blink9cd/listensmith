// Unit tests for extension/src/queue.js.
import assert from "node:assert/strict";
import test from "node:test";

import {
  BACKOFF_SCHEDULE_S,
  MAX_PENDING,
  MAX_REFUSED,
  drain,
  enqueue,
  initialQueue,
} from "../extension/src/queue.js";

function rec(id) {
  return { listen_type: "single", payload: [{ id }] };
}

test("initialQueue returns empty pending/refused lists and zero backoff", () => {
  assert.deepEqual(initialQueue(), {
    pending: [],
    refused: [],
    backoffIndex: 0,
    nextRetryAt: null,
  });
  assert.deepEqual(BACKOFF_SCHEDULE_S, [5, 15, 60, 300]);
  assert.equal(MAX_PENDING, 500);
  assert.equal(MAX_REFUSED, 50);
});

test("enqueue appends immutably and caps pending at 500 oldest-first", () => {
  let q = initialQueue();
  for (let i = 1; i <= 505; i += 1) {
    q = enqueue(q, rec(i));
  }

  assert.equal(q.pending.length, 500);
  assert.deepEqual(q.pending[0], rec(6));
  assert.deepEqual(q.pending[499], rec(505));
});

test("drain on empty queue does not call sendFn", async () => {
  let calls = 0;
  const result = await drain(initialQueue(), 1000, async () => {
    calls += 1;
    return { ok: true, status: 200, terminal: false, message: "ok" };
  });

  assert.equal(calls, 0);
  assert.equal(result.lastStatus, null);
  assert.deepEqual(result.queue, initialQueue());
});

test("drain removes items on 200 and resets backoff", async () => {
  let q = enqueue(enqueue(initialQueue(), rec(1)), rec(2));
  q = { ...q, backoffIndex: 2, nextRetryAt: 900 };

  const sent = [];
  const result = await drain(q, 1000, async (item) => {
    sent.push(item);
    return { ok: true, status: 200, terminal: false, message: "ok" };
  });

  assert.deepEqual(sent, [rec(1), rec(2)]);
  assert.deepEqual(result.queue, {
    pending: [],
    refused: [],
    backoffIndex: 0,
    nextRetryAt: null,
  });
  assert.equal(result.lastStatus?.status, 200);
});

test("drain moves 400 and 413 items to refused, caps refused at 50, and continues draining", async () => {
  let q = initialQueue();
  for (let i = 1; i <= 52; i += 1) {
    q = enqueue(q, rec(i));
  }
  q = enqueue(q, rec(53));

  let index = 0;
  const result = await drain(q, 2000, async () => {
    index += 1;
    if (index <= 51) {
      return {
        ok: false,
        status: 413,
        terminal: true,
        message: "payload too large",
      };
    }
    if (index === 52) {
      return {
        ok: false,
        status: 400,
        terminal: true,
        message: "bad schema",
      };
    }
    return { ok: true, status: 200, terminal: false, message: "ok" };
  });

  assert.equal(result.queue.pending.length, 0);
  assert.equal(result.queue.refused.length, 50);
  assert.deepEqual(result.queue.refused[0], {
    record: rec(3),
    status: 413,
    message: "payload too large",
  });
  assert.deepEqual(result.queue.refused[49], {
    record: rec(52),
    status: 400,
    message: "bad schema",
  });
  assert.equal(result.lastStatus?.status, 200);
});

test("drain stops batch on 401/503/network error, advances [5, 15, 60, 300]s backoff, and respects nextRetryAt", async () => {
  let q = enqueue(enqueue(initialQueue(), rec(1)), rec(2));
  const failures = [
    { ok: false, status: 503, terminal: false, message: "unavailable" },
    { ok: false, status: 401, terminal: false, message: "unauthorized" },
    { ok: false, status: 0, terminal: false, message: "network error" },
    { ok: false, status: 503, terminal: false, message: "still down" },
    { ok: false, status: 503, terminal: false, message: "capped at 300" },
  ];
  const expectedDelays = [5, 15, 60, 300, 300];
  let now = 1000;

  for (let i = 0; i < failures.length; i += 1) {
    let calls = 0;
    const res = await drain(q, now, async () => {
      calls += 1;
      return failures[i];
    });
    assert.equal(calls, 1, `attempt ${i} should stop after first failure`);
    assert.equal(res.queue.pending.length, 2);
    assert.equal(res.queue.nextRetryAt, now + expectedDelays[i]);
    assert.deepEqual(res.lastStatus, failures[i]);

    // Before nextRetryAt, drain skips sending completely.
    let earlyCalls = 0;
    const skipped = await drain(
      res.queue,
      now + expectedDelays[i] - 1,
      async () => {
        earlyCalls += 1;
        return { ok: true, status: 200, terminal: false, message: "ok" };
      },
    );
    assert.equal(earlyCalls, 0);
    assert.equal(skipped.lastStatus, null);
    assert.deepEqual(skipped.queue, res.queue);

    q = res.queue;
    now = /** @type {number} */ (res.queue.nextRetryAt);
  }
});
