// Edge-case unit tests for extension/src/engine.js (initial pause and playbackRate).
import assert from "node:assert/strict";
import test from "node:test";

import {
  initialState,
  stepSnapshot,
  stepTabClosed,
} from "../extension/src/engine.js";

function makeUuidSeq() {
  let count = 0;
  return () => {
    count += 1;
    return `UUID-${String(count).padStart(4, "0")}`;
  };
}

function makeSnap(overrides = {}) {
  return {
    isAd: false,
    tabId: 1,
    now: 1000,
    state: "playing",
    title: "Harbor Lights",
    artist: "The Paper Lanterns",
    album: "Noon Tides",
    videoId: "VidSample01",
    artworkUrl: "https://example.com/art.jpg",
    position: 0,
    duration: 240,
    playbackRate: 1.0,
    ...overrides,
  };
}

test("JSON round-trip preserves ls_play_id, ls_piece, heardSeconds, and lastHeartbeatAt", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(
    state,
    makeSnap({ now: 1010, position: 10 }),
    deps,
  ).state;

  const restored = JSON.parse(JSON.stringify(state));
  assert.deepEqual(restored, state);
  assert.equal(restored.openPlay.ls_play_id, "uuid-0001");
  assert.equal(restored.openPlay.ls_piece, 1);
  assert.equal(restored.openPlay.heardSeconds, 10);
  assert.equal(restored.lastHeartbeatAt, 1000);

  // Continuing after service-worker restart fires heartbeat at t=1030.
  const res = stepSnapshot(
    restored,
    makeSnap({ now: 1030, position: 30 }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.state.openPlay.heardSeconds, 30);
  assert.equal(res.state.lastHeartbeatAt, 1030);
});

test("initial pause >= 1800s does not skip piece 1 on first play", () => {
  const deps = { newUuid: makeUuidSeq() };

  // Track starts paused (heardSeconds === 0, ls_piece === 1).
  let res = stepSnapshot(
    initialState(),
    makeSnap({ now: 1000, state: "paused", position: 0 }),
    deps,
  );
  assert.equal(res.state.openPlay.ls_piece, 1);

  // Resume after >= 1800s: stays on piece 1 with refreshed startedAt.
  res = stepSnapshot(
    res.state,
    makeSnap({ now: 3000, state: "playing", position: 0 }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].state, "playing");
  assert.equal(res.state.openPlay.ls_play_id, "uuid-0001");
  assert.equal(res.state.openPlay.ls_piece, 1);
  assert.equal(res.state.openPlay.startedAt, 3000);
  assert.equal(res.state.openPlay.heardSeconds, 0);
});

test("playbackRate scales expected position, carry-forward, and emits playing_now on rate change", () => {
  const deps = { newUuid: makeUuidSeq() };

  // Start at 2.0x speed.
  let res = stepSnapshot(
    initialState(),
    makeSnap({ now: 1000, position: 10, playbackRate: 2.0 }),
    deps,
  );
  let state = res.state;
  assert.equal(state.openPlay.playbackRate, 2.0);

  // Over 2.0s wall time at 2.0x, position moves 4.0s: not a scrub, credits 2.0s wall time.
  res = stepSnapshot(
    state,
    makeSnap({ now: 1002, position: 14, playbackRate: 2.0 }),
    deps,
  );
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.heardSeconds, 2.0);

  // Rate changes from 2.0x to 0.5x at t=1004 (position 18): emits playing_now immediately.
  res = stepSnapshot(
    state,
    makeSnap({ now: 1004, position: 18, playbackRate: 0.5 }),
    deps,
  );
  state = res.state;
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].play.playbackRate, 0.5);
  assert.equal(state.openPlay.heardSeconds, 4.0);

  // Over 2.0s wall time at 0.5x, position moves 1.0s: not a scrub, credits 2.0s.
  res = stepSnapshot(
    state,
    makeSnap({ now: 1006, position: 19, playbackRate: 0.5 }),
    deps,
  );
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.heardSeconds, 6.0);

  // Closing at t=1010 (4s later at 0.5x) carries position forward by 4 * 0.5 = 2s -> 21.
  res = stepTabClosed(state, 1, 1010);
  assert.equal(res.actions[0].state, "stopped");
  assert.equal(res.actions[0].position, 21);

  // Restored state/snapshot without playbackRate defaults to 1.0 safely.
  const legacyPlay = { ...state.openPlay };
  delete legacyPlay.playbackRate;
  const legacySnap = makeSnap({ now: 1008, position: 21 });
  delete legacySnap.playbackRate;
  const legacyRes = stepSnapshot(
    { ...state, openPlay: legacyPlay },
    legacySnap,
    deps,
  );
  assert.equal(legacyRes.state.openPlay.playbackRate, 1.0);

  // Restored paused play and stopped carry without playbackRate also default to 1.0.
  const legacyPaused = { ...legacyPlay, pausedAt: 1006 };
  const pausedSnap = makeSnap({ now: 1007, state: "paused", position: 19 });
  delete pausedSnap.playbackRate;
  const pausedRes = stepSnapshot(
    { ...state, openPlay: legacyPaused, lastHeartbeatAt: null },
    pausedSnap,
    deps,
  );
  assert.equal(pausedRes.state.openPlay.playbackRate, 1.0);

  const legacyStop = stepTabClosed({ ...state, openPlay: legacyPlay }, 1, 1008);
  assert.equal(legacyStop.actions[0].position, 21);

  // beginPlay with missing playbackRate defaults to 1.0.
  const startSnap = makeSnap({ now: 2000 });
  delete startSnap.playbackRate;
  assert.equal(
    stepSnapshot(initialState(), startSnap, deps).state.openPlay.playbackRate,
    1.0,
  );
});
