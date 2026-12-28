// Unit tests for extension/src/engine.js.
import assert from "node:assert/strict";
import test from "node:test";

import {
  HEARTBEAT_INTERVAL_S,
  MAX_PIECE,
  MINIMUM_HEARD_S,
  PAUSE_SPLIT_S,
  REPEAT_WINDOW_S,
  SCRUB_TOLERANCE_S,
  initialState,
  stepDisable,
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
    videoId: "dQw4w9WgXcQ",
    artworkUrl: "https://example.com/art.jpg",
    position: 0,
    duration: 240,
    ...overrides,
  };
}

test("exports expected scrobbler rule constants", () => {
  assert.equal(MINIMUM_HEARD_S, 2.0);
  assert.equal(SCRUB_TOLERANCE_S, 1.5);
  assert.equal(REPEAT_WINDOW_S, 3.0);
  assert.equal(PAUSE_SPLIT_S, 1800.0);
  assert.equal(HEARTBEAT_INTERVAL_S, 30.0);
  assert.equal(MAX_PIECE, 999);
});

test("track start emits playing_now and short plays <= 2.0s emit no single on close", () => {
  const newUuid = makeUuidSeq();
  const deps = { newUuid };

  let res = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps);
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].state, "playing");
  assert.equal(res.actions[0].play.ls_play_id, "uuid-0001");
  assert.equal(res.actions[0].play.ls_piece, 1);
  assert.equal(res.actions[0].position, 0);
  assert.equal(res.actions[0].measuredAt, 1000);

  // Advance exactly 2.0s (at floor, not past it).
  res = stepSnapshot(res.state, makeSnap({ now: 1002, position: 2.0 }), deps);
  assert.deepEqual(res.actions, []);
  assert.equal(res.state.openPlay.heardSeconds, 2.0);

  // Switch track: heardSeconds === 2.0, so no single is emitted.
  res = stepSnapshot(
    res.state,
    makeSnap({ now: 1003, title: "Next Song", videoId: "abcDEF12345" }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].play.ls_play_id, "uuid-0002");
});

test("plays > 2.0s emit single with ls_play_id, ls_piece, startedAt, and heardSeconds", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(
    state,
    makeSnap({ now: 1002.5, position: 2.5 }),
    deps,
  ).state;

  // Delayed metadata update (album changes) closes prior track and starts new one.
  const res = stepSnapshot(
    state,
    makeSnap({ now: 1003, album: "Corrected Album", position: 3.0 }),
    deps,
  );
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_play_id, "uuid-0001");
  assert.equal(res.actions[0].play.ls_piece, 1);
  assert.equal(res.actions[0].play.startedAt, 1000);
  assert.equal(res.actions[0].play.heardSeconds, 2.5);
  assert.equal(res.actions[1].kind, "playing_now");
  assert.equal(res.actions[1].play.ls_play_id, "uuid-0002");
});

test("track start in paused state emits paused playing_now and never heartbeats", () => {
  const deps = { newUuid: makeUuidSeq() };

  let res = stepSnapshot(
    initialState(),
    makeSnap({ now: 1000, state: "paused", position: 12 }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].state, "paused");
  assert.equal(res.state.lastHeartbeatAt, null);

  // Subsequent paused snapshots beyond 30s emit nothing.
  res = stepSnapshot(
    res.state,
    makeSnap({ now: 1045, state: "paused", position: 12 }),
    deps,
  );
  assert.deepEqual(res.actions, []);
  assert.equal(res.state.lastHeartbeatAt, null);
});

test("scrub tolerance credits max(0, min(moved, elapsed)) within 1.5s and emits playing_now past 1.5s", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(
    initialState(),
    makeSnap({ now: 1000, position: 10 }),
    deps,
  ).state;

  // Moved 2.5s in 2.0s elapsed (diff 0.5 <= 1.5): credits min(2.5, 2.0) = 2.0.
  let res = stepSnapshot(state, makeSnap({ now: 1002, position: 12.5 }), deps);
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.heardSeconds, 2.0);

  // Moved 1.0s in 2.0s elapsed (diff 1.0 <= 1.5): credits min(1.0, 2.0) = 1.0.
  res = stepSnapshot(state, makeSnap({ now: 1004, position: 13.5 }), deps);
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.heardSeconds, 3.0);

  // Scrub forward by 30s in 2.0s elapsed (diff 28 > 1.5): credits 0, emits playing_now.
  res = stepSnapshot(state, makeSnap({ now: 1006, position: 43.5 }), deps);
  assert.equal(res.state.openPlay.heardSeconds, 3.0);
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].position, 43.5);
  assert.equal(res.state.lastHeartbeatAt, 1006);
});

test("repeat window closes previous play and starts new UUID when seeking back into <= 3.0s from > 3.0s", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(
    state,
    makeSnap({ now: 1002, position: 2.0 }),
    deps,
  ).state;

  // Jump back while still inside repeat window (2.0 -> 0.5): scrub, not repeat.
  let res = stepSnapshot(state, makeSnap({ now: 1004, position: 0.5 }), deps);
  state = res.state;
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(state.openPlay.ls_play_id, "uuid-0001");

  // Play past repeat window (0.5 -> 5.0 over 4.5s), then seek back to 1.0s.
  state = stepSnapshot(
    state,
    makeSnap({ now: 1008.5, position: 5.0 }),
    deps,
  ).state;
  res = stepSnapshot(state, makeSnap({ now: 1010, position: 1.0 }), deps);
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_play_id, "uuid-0001");
  assert.equal(res.actions[0].play.heardSeconds, 6.5);
  assert.equal(res.actions[1].kind, "playing_now");
  assert.equal(res.actions[1].play.ls_play_id, "uuid-0002");
  assert.equal(res.actions[1].play.ls_piece, 1);
});

test("pause < 1800s keeps same ls_play_id and ls_piece; pause >= 1800s splits piece and rolls over past 999", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(state, makeSnap({ now: 1005, position: 5 }), deps).state;

  // Pause at t=1007 (credits 2s -> 7s total), resume after 1799s (< 1800s).
  let res = stepSnapshot(
    state,
    makeSnap({ now: 1007, state: "paused", position: 7 }),
    deps,
  );
  state = res.state;
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].state, "paused");
  assert.equal(state.openPlay.heardSeconds, 7);

  res = stepSnapshot(state, makeSnap({ now: 2806, position: 7 }), deps);
  state = res.state;
  assert.equal(res.actions.length, 1);
  assert.equal(state.openPlay.ls_play_id, "uuid-0001");
  assert.equal(state.openPlay.ls_piece, 1);
  assert.equal(state.openPlay.heardSeconds, 7);

  // Pause at t=2808, resume after exactly 1800s -> closes piece 1 and starts piece 2.
  state = stepSnapshot(
    state,
    makeSnap({ now: 2808, state: "paused", position: 9 }),
    deps,
  ).state;
  res = stepSnapshot(state, makeSnap({ now: 4608, position: 9 }), deps);
  state = res.state;
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_piece, 1);
  assert.equal(state.openPlay.ls_play_id, "uuid-0001");
  assert.equal(state.openPlay.ls_piece, 2);
  assert.equal(state.openPlay.heardSeconds, 0);
  assert.equal(state.openPlay.startedAt, 4608);

  // Piece 999 rolls over to a fresh UUID and piece 1 after another >= 1800s pause.
  const atMax = {
    ...state,
    openPlay: {
      ...state.openPlay,
      ls_piece: MAX_PIECE,
      heardSeconds: 5,
      pausedAt: 5000,
    },
    lastHeartbeatAt: null,
  };
  res = stepSnapshot(atMax, makeSnap({ now: 6800, position: 15 }), deps);
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_piece, MAX_PIECE);
  assert.equal(res.state.openPlay.ls_play_id, "uuid-0002");
  assert.equal(res.state.openPlay.ls_piece, 1);
});

test("sleep gap > 1800s while playing infers pause at lastEventAt and splits on wake", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(state, makeSnap({ now: 1005, position: 5 }), deps).state;

  // Wake 1801s later while still playing: splits piece without crediting sleep time.
  let res = stepSnapshot(state, makeSnap({ now: 2806, position: 5 }), deps);
  state = res.state;
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_piece, 1);
  assert.equal(res.actions[0].play.heardSeconds, 5);
  assert.equal(state.openPlay.ls_piece, 2);
  assert.equal(state.openPlay.heardSeconds, 0);

  // Sleep gap followed by a paused snapshot announces the inferred pause once.
  res = stepSnapshot(
    state,
    makeSnap({ now: 4607, state: "paused", position: 5 }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].state, "paused");
  assert.equal(res.state.openPlay.pausedAt, 2806);
});

test("heartbeat emits playing_now every 30.0s while playing and handles missing lastHeartbeatAt", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(initialState(), makeSnap({ now: 1000 }), deps).state;
  assert.equal(state.lastHeartbeatAt, 1000);

  // At t=1029 (29s elapsed): no heartbeat.
  let res = stepSnapshot(state, makeSnap({ now: 1029, position: 29 }), deps);
  state = res.state;
  assert.deepEqual(res.actions, []);

  // At t=1030 (30s elapsed): emits playing_now heartbeat.
  res = stepSnapshot(state, makeSnap({ now: 1030, position: 30 }), deps);
  state = res.state;
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.actions[0].measuredAt, 1030);
  assert.equal(state.lastHeartbeatAt, 1030);

  // Restored playing state with null lastHeartbeatAt emits immediately.
  res = stepSnapshot(
    { ...state, lastHeartbeatAt: null },
    makeSnap({ now: 1032, position: 32 }),
    deps,
  );
  assert.equal(res.actions.length, 1);
  assert.equal(res.state.lastHeartbeatAt, 1032);
});

test("ad snapshot pauses accumulation without emitting ad metadata or closing the track", () => {
  const deps = { newUuid: makeUuidSeq() };

  // Ad before any track is ignored cleanly.
  let res = stepSnapshot(
    initialState(),
    { isAd: true, tabId: 1, now: 990 },
    deps,
  );
  assert.deepEqual(res.actions, []);
  assert.equal(res.state.openPlay, null);

  let state = stepSnapshot(res.state, makeSnap({ now: 1000 }), deps).state;
  state = stepSnapshot(state, makeSnap({ now: 1005, position: 5 }), deps).state;

  // Ad starts at t=1006, continues at t=1015: no actions, pausedAt stays 1006.
  res = stepSnapshot(state, { isAd: true, tabId: 1, now: 1006 }, deps);
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.pausedAt, 1006);
  assert.equal(state.lastHeartbeatAt, null);

  res = stepSnapshot(state, { isAd: true, tabId: 1, now: 1015 }, deps);
  state = res.state;
  assert.deepEqual(res.actions, []);
  assert.equal(state.openPlay.pausedAt, 1006);

  // Track resumes at t=1020: same play ID and piece, ad duration not credited.
  res = stepSnapshot(state, makeSnap({ now: 1020, position: 5 }), deps);
  assert.equal(res.actions.length, 1);
  assert.equal(res.actions[0].kind, "playing_now");
  assert.equal(res.state.openPlay.ls_play_id, "uuid-0001");
  assert.equal(res.state.openPlay.ls_piece, 1);
  assert.equal(res.state.openPlay.heardSeconds, 5);
  assert.equal(res.state.openPlay.pausedAt, null);
});

test("multi-tab: playing Tab B closes Tab A and takes over; paused/ad Tab B is ignored", () => {
  const deps = { newUuid: makeUuidSeq() };

  let state = stepSnapshot(
    initialState(),
    makeSnap({ tabId: 1, now: 1000 }),
    deps,
  ).state;
  state = stepSnapshot(
    state,
    makeSnap({ tabId: 1, now: 1005, position: 5 }),
    deps,
  ).state;

  // Non-active tab paused, stopped, or showing an ad is ignored.
  for (const ignored of [
    makeSnap({ tabId: 2, now: 1006, state: "paused", title: "Other" }),
    makeSnap({ tabId: 2, now: 1007, state: "stopped", title: "Other" }),
    { isAd: true, tabId: 2, now: 1008 },
  ]) {
    const res = stepSnapshot(state, ignored, deps);
    assert.deepEqual(res.actions, []);
    assert.equal(res.state, state);
  }

  // Non-active tab starts playing: closes Tab A (> 2.0s -> single) and takes over.
  const res = stepSnapshot(
    state,
    makeSnap({
      tabId: 2,
      now: 1009,
      title: "Tab Two Song",
      videoId: "zzzYYY12345",
    }),
    deps,
  );
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].kind, "single");
  assert.equal(res.actions[0].play.ls_play_id, "uuid-0001");
  assert.equal(res.actions[1].kind, "playing_now");
  assert.equal(res.actions[1].play.ls_play_id, "uuid-0002");
  assert.equal(res.state.activeTabId, 2);
});

test("stopped snapshot, stepTabClosed, and stepDisable emit stopped and close open play", () => {
  const deps = { newUuid: makeUuidSeq() };

  // Stopped snapshot with no open play emits nothing.
  let res = stepSnapshot(
    initialState(),
    makeSnap({ now: 1000, state: "stopped" }),
    deps,
  );
  assert.deepEqual(res.actions, []);

  // Null duration/album/videoId/artwork exercises unclamped carry and nullish checks.
  const bare = {
    duration: null,
    album: null,
    videoId: null,
    artworkUrl: null,
  };
  let state = stepSnapshot(
    initialState(),
    makeSnap({ ...bare, now: 1000, position: 10 }),
    deps,
  ).state;
  state = stepSnapshot(
    state,
    makeSnap({ ...bare, now: 1005, position: 15 }),
    deps,
  ).state;
  res = stepSnapshot(
    state,
    makeSnap({ ...bare, now: 1008, state: "stopped", position: 15 }),
    deps,
  );
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].state, "stopped");
  assert.equal(res.actions[0].position, 18);
  assert.equal(res.actions[1].kind, "single");

  // stepTabClosed ignores inactive tab, closes active tab clamped to duration.
  state = stepSnapshot(
    initialState(),
    makeSnap({ tabId: 7, now: 2000, position: 235, duration: 240 }),
    deps,
  ).state;
  state = stepSnapshot(
    state,
    makeSnap({ tabId: 7, now: 2003, position: 238, duration: 240 }),
    deps,
  ).state;
  res = stepTabClosed(state, 99, 2004);
  assert.deepEqual(res.actions, []);
  assert.equal(res.state, state);

  res = stepTabClosed(state, 7, 2010);
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].state, "stopped");
  assert.equal(res.actions[0].position, 240);
  assert.equal(res.actions[1].kind, "single");

  // stepTabClosed and stepDisable after a sleep gap (> 1800s) do not carry forward.
  const sleeping = stepSnapshot(
    stepSnapshot(initialState(), makeSnap({ tabId: 8, now: 3000 }), deps).state,
    makeSnap({ tabId: 8, now: 3005, position: 5 }),
    deps,
  ).state;
  assert.equal(stepTabClosed(sleeping, 8, 4806).actions[0].position, 5);
  assert.equal(stepDisable(sleeping, 4806).actions[0].position, 5);

  // stepDisable on idle state emits nothing; on paused play keeps paused position.
  assert.deepEqual(stepDisable(initialState(), 3000).actions, []);
  state = stepSnapshot(initialState(), makeSnap({ now: 3000 }), deps).state;
  state = stepSnapshot(
    state,
    makeSnap({ now: 3004, state: "paused", position: 4 }),
    deps,
  ).state;
  res = stepDisable(state, 3020);
  assert.equal(res.actions.length, 2);
  assert.equal(res.actions[0].state, "stopped");
  assert.equal(res.actions[0].position, 4);
  assert.equal(res.actions[1].kind, "single");
});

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
