// idle_wall.js with its seams faked: a clock and interval timers the test
// moves, a /recent fetch it answers by hand, and a fixed screen.
import assert from "node:assert/strict";
import test from "node:test";

import { REFETCH_MIN_MS, idleWall } from "./idle_wall.js";
import { loadRecent } from "./live_test_helpers.mjs";
import {
  CAPTION_INTERVAL_MS,
  SWAP_INTERVAL_MS,
  WALL_DRIFT_PX,
  WALL_SHOWN_MAX,
  gridFor,
  recentKeys,
  swapAt,
} from "./wall.js";

const recent = loadRecent();
const LATENCY_MS = 400;
// How late each tick fires, in turn: a browser's interval drifts later.
const JITTER_MS = [0, 35, 5, 60, 12, 48];

/** Fake seams; `answer(body)` settles the pending fetch. */
function fakeSeams() {
  const timers = [];
  const pending = [];
  const seams = {
    nowMs: 0,
    fetches: 0,
    now: () => seams.nowMs,
    screen: () => ({ width: 1180, height: 820 }),
    fetchRecent: () => {
      seams.fetches += 1;
      return new Promise((resolve) => pending.push(resolve));
    },
    every: (ms, run) => {
      const timer = { at: seams.nowMs + ms, ms, run, ticks: 0 };
      seams.intervalMs = ms;
      timers.push(timer);
      return () => timers.splice(timers.indexOf(timer), 1);
    },
    timers: () => timers.length,
    afters: [],
    after: (ms, run) => {
      const timer = { at: seams.nowMs + ms, run };
      seams.afters.push(timer);
      return () => {
        const at = seams.afters.indexOf(timer);
        if (at >= 0) {
          seams.afters.splice(at, 1);
        }
      };
    },
    /** Run each one-shot timer the clock has reached, once. */
    runDue() {
      const due = seams.afters.filter((timer) => timer.at <= seams.nowMs);
      seams.afters = seams.afters.filter((timer) => !due.includes(timer));
      due.forEach((timer) => timer.run());
    },
    /** Settle the oldest fetch with `body` and let its callback run. */
    async answer(body) {
      pending.shift()(body);
      await new Promise((resolve) => setImmediate(resolve));
    },
    /** Run the one interval's next tick, late by its turn's jitter. */
    tick() {
      const [timer] = timers;
      seams.nowMs = timer.at + JITTER_MS[timer.ticks % JITTER_MS.length];
      timer.ticks += 1;
      timer.at += timer.ms;
      timer.run();
    },
  };
  return seams;
}

test("an answer arriving late still swaps exactly one tile per tick", async () => {
  const seams = fakeSeams();
  const swaps = [];
  const waiting = recentKeys(recent.many).length - WALL_SHOWN_MAX;
  const wall = idleWall(() => {
    const data = wall.data(seams.nowMs);
    if (data.recent) {
      swaps.push(swapAt(data.sinceMs, waiting));
    }
  }, seams);
  wall.sync(true);
  seams.nowMs = LATENCY_MS;
  await seams.answer(recent.many);
  for (let i = 0; i < 12; i += 1) {
    seams.tick();
  }
  // The answer's own redraw, then one more swap on every tick.
  assert.deepEqual(
    swaps,
    Array.from({ length: 13 }, (_, i) => i),
  );
});

test("the wall's data carries the answer, its grid, and its age", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  assert.equal(wall.data(0).recent, undefined);
  assert.deepEqual(wall.data(0).grid, { cols: 0, rows: 0, size: 0 });
  wall.sync(true);
  seams.nowMs = LATENCY_MS;
  await seams.answer(recent.few);
  // The grid is sized for the three albums, inside the room the drift
  // leaves, so a tile at the edge never drifts off the screen.
  const room = 2 * WALL_DRIFT_PX;
  assert.deepEqual(wall.data(LATENCY_MS + 5000), {
    recent: recent.few,
    grid: gridFor(3, 1180 - room, 820 - room),
    nowMs: LATENCY_MS + 5000,
    sinceMs: 5000,
    lost: wall.data(0).lost,
  });
});

test("a turned screen gets a new grid for the same answer", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.sync(true);
  await seams.answer(recent.many);
  const wide = wall.data(0).grid;
  seams.screen = () => ({ width: 820, height: 1180 });
  const tall = wall.data(0).grid;
  assert.deepEqual([wide.cols, wide.rows], [4, 3]);
  assert.deepEqual([tall.cols, tall.rows], [3, 4]);
});

test("twelve albums or fewer arm no swap timer, only the caption's", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.sync(true);
  await seams.answer(recent.few);
  assert.equal(seams.timers(), 1);
  assert.equal(seams.intervalMs, CAPTION_INTERVAL_MS);
});

test("no swaps and no caption arm no timer at all", async () => {
  const seams = fakeSeams();
  let redraws = 0;
  const wall = idleWall(() => {
    redraws += 1;
  }, seams);
  wall.sync(true);
  await seams.answer(recent["no-last"]);
  assert.equal(seams.timers(), 0);
  // The answer's own redraw still draws the wall.
  assert.equal(redraws, 1);
  assert.equal(wall.data(0).recent, recent["no-last"]);
});

test("staying idle fetches nothing more; leaving stops the timer and drops the answer", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.sync(true);
  await seams.answer(recent.many);
  wall.sync(true);
  assert.equal(seams.fetches, 1);
  assert.equal(seams.timers(), 1);
  assert.equal(seams.intervalMs, SWAP_INTERVAL_MS);
  wall.sync(false);
  wall.sync(false);
  assert.equal(seams.timers(), 0);
  assert.equal(wall.data(0).recent, undefined);
});

test("an answer arriving after idle ended is dropped, and starts no timer", async () => {
  const seams = fakeSeams();
  let redraws = 0;
  const wall = idleWall(() => {
    redraws += 1;
  }, seams);
  wall.sync(true);
  wall.sync(false);
  await seams.answer(recent.few);
  assert.equal(wall.data(0).recent, undefined);
  assert.equal(seams.timers(), 0);
  assert.equal(redraws, 0);
});

test("a failed fetch leaves idle dark, with no timer", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.sync(true);
  await seams.answer(undefined);
  assert.equal(wall.data(0).recent, undefined);
  assert.equal(seams.timers(), 0);
  wall.sync(false);
  wall.sync(true);
  await seams.answer("not an object");
  assert.equal(wall.data(0).recent, undefined);
});

/** `answer` with every album under a new key, as a restarted relay mints. */
function reminted(answer) {
  return {
    ...answer,
    albums: answer.albums.map((album, i) => ({ ...album, key: `k_new${i}` })),
  };
}

/** An idle wall already showing `answer`, and its seams and redraw count. */
async function showing(answer) {
  const seams = fakeSeams();
  const drawn = { count: 0 };
  const wall = idleWall(() => {
    drawn.count += 1;
  }, seams);
  wall.sync(true);
  await seams.answer(answer);
  return { seams, wall, drawn };
}

test("a reconnect while idle fetches the answer again and shows the new keys", async () => {
  const { seams, wall, drawn } = await showing(recent.many);
  seams.nowMs = 30000;
  wall.reconnected();
  assert.equal(seams.fetches, 2);
  // Until it arrives, the wall keeps what it shows rather than going dark.
  assert.equal(wall.data(seams.nowMs).recent, recent.many);
  seams.nowMs = 30000 + LATENCY_MS;
  const fresh = reminted(recent.many);
  await seams.answer(fresh);
  const data = wall.data(seams.nowMs);
  assert.equal(data.recent, fresh);
  // The swap clock starts again from the new answer, on one timer.
  assert.equal(data.sinceMs, 0);
  assert.equal(seams.timers(), 1);
  assert.equal(drawn.count, 2);
});

test("a reconnect while not idle fetches nothing", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.reconnected();
  wall.sync(true);
  wall.sync(false);
  wall.reconnected();
  assert.equal(seams.fetches, 1);
});

test("a refetch that fails keeps the wall it had", async () => {
  const { seams, wall, drawn } = await showing(recent.many);
  wall.reconnected();
  await seams.answer(undefined);
  assert.equal(wall.data(0).recent, recent.many);
  assert.equal(seams.timers(), 1);
  assert.equal(drawn.count, 1);
});

test("a refetch bringing the same answer leaves the wall and its clock alone", async () => {
  const { seams, wall, drawn } = await showing(recent.many);
  seams.nowMs = 30000;
  wall.reconnected();
  await seams.answer(structuredClone(recent.many));
  assert.equal(wall.data(seams.nowMs).recent, recent.many);
  assert.equal(wall.data(seams.nowMs).sinceMs, 30000);
  assert.equal(drawn.count, 1);
});

test("a refetch arriving after idle ended is dropped", async () => {
  const { seams, wall } = await showing(recent.many);
  wall.reconnected();
  wall.sync(false);
  await seams.answer(reminted(recent.many));
  assert.equal(wall.data(0).recent, undefined);
  assert.equal(seams.timers(), 0);
});

test("only the newest of two refetches is kept", async () => {
  const { seams, wall } = await showing(recent.many);
  wall.reconnected();
  wall.reconnected();
  const newest = reminted(recent.many);
  await seams.answer(reminted(recent.few));
  assert.equal(wall.data(0).recent, recent.many);
  await seams.answer(newest);
  assert.equal(wall.data(0).recent, newest);
});

test("a lost cover refetches the answer, at most once per REFETCH_MIN_MS", async () => {
  const { seams, wall } = await showing(recent.many);
  const { lost } = wall.data(0);
  // Too soon after the idle spell's own fetch: nothing.
  seams.nowMs = REFETCH_MIN_MS - 1;
  lost();
  assert.equal(seams.fetches, 1);
  seams.nowMs = REFETCH_MIN_MS;
  lost();
  // A burst of lost covers, the fetch still pending or just answered, asks once.
  lost();
  assert.equal(seams.fetches, 2);
  const fresh = reminted(recent.many);
  await seams.answer(fresh);
  assert.equal(wall.data(0).recent, fresh);
  lost();
  assert.equal(seams.fetches, 2);
  seams.nowMs = 2 * REFETCH_MIN_MS;
  lost();
  assert.equal(seams.fetches, 3);
});

test("a lost cover inside the window fetches once, when the window ends", async () => {
  const { seams, wall } = await showing(recent.few);
  const { lost } = wall.data(0);
  // A cover fails its retry a few seconds after the fetch that drew it.
  seams.nowMs = 5000;
  lost();
  lost();
  assert.equal(seams.fetches, 1);
  assert.equal(seams.afters.length, 1);
  seams.nowMs = REFETCH_MIN_MS - 1;
  seams.runDue();
  assert.equal(seams.fetches, 1);
  seams.nowMs = REFETCH_MIN_MS;
  seams.runDue();
  assert.equal(seams.fetches, 2);
  seams.nowMs = 3 * REFETCH_MIN_MS;
  seams.runDue();
  assert.equal(seams.fetches, 2);
});

test("a deferred refetch is dropped on leaving idle", async () => {
  const { seams, wall } = await showing(recent.few);
  seams.nowMs = 5000;
  wall.data(0).lost();
  wall.sync(false);
  assert.equal(seams.afters.length, 0);
  seams.nowMs = REFETCH_MIN_MS;
  seams.runDue();
  assert.equal(seams.fetches, 1);
});

test("another fetch starting drops the deferred one", async () => {
  const { seams, wall } = await showing(recent.few);
  seams.nowMs = 5000;
  wall.data(0).lost();
  wall.reconnected();
  assert.equal(seams.fetches, 2);
  assert.equal(seams.afters.length, 0);
});

test("a lost cover while a fetch is pending asks nothing more, however late", async () => {
  const { seams, wall } = await showing(recent.few);
  wall.reconnected();
  seams.nowMs = 2 * REFETCH_MIN_MS + 1;
  wall.data(0).lost();
  assert.equal(seams.fetches, 2);
  assert.equal(seams.afters.length, 0);
});

test("a lost cover while not idle fetches nothing", async () => {
  const { seams, wall } = await showing(recent.many);
  const { lost } = wall.data(0);
  wall.sync(false);
  seams.nowMs = REFETCH_MIN_MS;
  lost();
  assert.equal(seams.fetches, 1);
});

test("the answer alone, for a wall tile, never measures the screen", async () => {
  const seams = fakeSeams();
  let measured = 0;
  seams.screen = () => {
    measured += 1;
    return { width: 1180, height: 820 };
  };
  const wall = idleWall(() => {}, seams);
  wall.sync(true);
  seams.nowMs = LATENCY_MS;
  await seams.answer(recent.few);
  const held = wall.answer(LATENCY_MS + 2000);
  assert.deepEqual(held, {
    recent: recent.few,
    nowMs: LATENCY_MS + 2000,
    sinceMs: 2000,
    lost: held.lost,
  });
  assert.equal(typeof held.lost, "function");
  assert.equal(measured, 0);
});

test("refresh asks for the answer again only while it is wanted", async () => {
  const seams = fakeSeams();
  const wall = idleWall(() => {}, seams);
  wall.refresh();
  assert.equal(seams.fetches, 0);
  // Wanted by a wall tile while a track plays, not only by idle.
  wall.sync(true);
  await seams.answer(recent.few);
  wall.refresh();
  assert.equal(seams.fetches, 2);
  await seams.answer(recent.many);
  assert.equal(wall.answer(0).recent, recent.many);
});
