// The animation-frame loop: it redraws while the shown view plays, and a
// draw that throws still leaves the next frame armed.
import assert from "node:assert/strict";
import test from "node:test";

import { frameLoop } from "./frame_loop.js";

/** A fake frame scheduler: request queues, cancel drops, step runs one. */
function fakeFrames() {
  /** @type {Map<number, () => void>} */
  const queued = new Map();
  let next = 1;
  return {
    queued,
    request(run) {
      const id = next;
      next += 1;
      queued.set(id, run);
      return id;
    },
    cancel(id) {
      queued.delete(id);
    },
    step() {
      const [id, run] = queued.entries().next().value;
      queued.delete(id);
      run();
    },
  };
}

test("a playing view draws now and arms the next frame", () => {
  const frames = fakeFrames();
  let draws = 0;
  const loop = frameLoop(
    () => (draws += 1),
    () => true,
    frames,
  );
  loop.restart();
  frames.step();
  assert.equal(draws, 2);
  assert.equal(frames.queued.size, 1);
});

test("a view that is not playing draws once and arms nothing", () => {
  const frames = fakeFrames();
  let draws = 0;
  const loop = frameLoop(
    () => (draws += 1),
    () => false,
    frames,
  );
  loop.restart();
  assert.equal(draws, 1);
  assert.equal(frames.queued.size, 0);
});

test("a restart cancels the frame already armed", () => {
  const frames = fakeFrames();
  const loop = frameLoop(
    () => {},
    () => true,
    frames,
  );
  loop.restart();
  loop.restart();
  assert.equal(frames.queued.size, 1);
});

test("a draw that throws still arms the next frame", () => {
  const frames = fakeFrames();
  let fail = true;
  let draws = 0;
  const draw = () => {
    draws += 1;
    if (fail) {
      throw new Error("bad record");
    }
  };
  const loop = frameLoop(draw, () => true, frames);
  assert.throws(() => loop.restart(), /bad record/);
  assert.equal(frames.queued.size, 1);
  assert.throws(() => frames.step(), /bad record/);
  assert.equal(frames.queued.size, 1);
  fail = false;
  frames.step();
  assert.equal(draws, 3);
});
