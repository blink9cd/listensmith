// Pure, JSON-serializable playback state machine mirroring scrobbler's
// Engine.swift rules for YouTube Music playback snapshots.

/**
 * @typedef {import("./snapshot.js").AdSnapshot} AdSnapshot
 * @typedef {import("./snapshot.js").TrackSnapshot} TrackSnapshot
 * @typedef {import("./snapshot.js").PlaybackState} PlaybackState
 *
 * @typedef {object} OpenPlay
 * @property {string} ls_play_id  lowercase UUID shared by all pieces of a play
 * @property {number} ls_piece  1-based piece number, rolling over past MAX_PIECE
 * @property {string} title
 * @property {string} artist
 * @property {string | null} album
 * @property {string | null} videoId
 * @property {string | null} artworkUrl
 * @property {number | null} duration
 * @property {number} startedAt  Unix seconds when this piece started
 * @property {number} heardSeconds  seconds heard in this piece
 * @property {number} lastPosition  last observed playback position in seconds
 * @property {number} lastReadAt  Unix seconds of the last position observation
 * @property {number | null} pausedAt  Unix seconds when paused, or null while playing
 * @property {number} playbackRate  positive playback speed multiplier (default 1.0)
 *
 * @typedef {object} EngineState
 * @property {number | null} activeTabId
 * @property {OpenPlay | null} openPlay
 * @property {number | null} lastEventAt
 * @property {number | null} lastHeartbeatAt
 *
 * @typedef {object} PlayingNowAction
 * @property {"playing_now"} kind
 * @property {OpenPlay} play
 * @property {PlaybackState} state
 * @property {number} position
 * @property {number} measuredAt
 *
 * @typedef {object} SingleAction
 * @property {"single"} kind
 * @property {OpenPlay} play
 *
 * @typedef {PlayingNowAction | SingleAction} EngineAction
 *
 * @typedef {object} StepResult
 * @property {EngineState} state
 * @property {EngineAction[]} actions
 *
 * @typedef {object} StepDeps
 * @property {() => string} newUuid
 */

/** Minimum heard seconds required (strictly greater than) to emit a single. */
export const MINIMUM_HEARD_S = 2.0;
/** Maximum drift between elapsed wall time and position delta before a read is a scrub. */
export const SCRUB_TOLERANCE_S = 1.5;
/** Start-of-track window (seconds) that seeking back into from past it counts as a repeat. */
export const REPEAT_WINDOW_S = 3.0;
/** Pause or sleep gap (seconds) that splits a play into a new piece. */
export const PAUSE_SPLIT_S = 1800.0;
/** Interval (seconds) between playing_now heartbeats while playing. */
export const HEARTBEAT_INTERVAL_S = 30.0;
/** Maximum piece number before rolling over to a fresh play UUID and piece 1. */
export const MAX_PIECE = 999;

/** Return a fresh idle EngineState with no open play. @returns {EngineState} */
export function initialState() {
  return {
    activeTabId: null,
    openPlay: null,
    lastEventAt: null,
    lastHeartbeatAt: null,
  };
}

/** Return whether a TrackSnapshot matches the identity of an OpenPlay.
 * @param {OpenPlay} play
 * @param {TrackSnapshot} snapshot
 * @returns {boolean}
 */
function isSameTrack(play, snapshot) {
  return (
    (play.videoId ?? "") === (snapshot.videoId ?? "") &&
    play.title === snapshot.title &&
    play.artist === snapshot.artist &&
    (play.album ?? "") === (snapshot.album ?? "")
  );
}

/**
 * Return whether a snapshot jumped back into the repeat window from past it.
 * @param {OpenPlay} play
 * @param {TrackSnapshot} snapshot
 * @returns {boolean}
 */
function isRepeat(play, snapshot) {
  return (
    snapshot.position <= REPEAT_WINDOW_S && play.lastPosition > REPEAT_WINDOW_S
  );
}

/**
 * Carry an open play's position forward to `now` while playing, clamped to
 * PAUSE_SPLIT_S and the track duration when known.
 * @param {OpenPlay} play
 * @param {number} now
 * @returns {number}
 */
function carriedPosition(play, now) {
  if (play.pausedAt !== null) {
    return play.lastPosition;
  }
  const rate = play.playbackRate ?? 1.0;
  const elapsed = Math.min(Math.max(0, now - play.lastReadAt), PAUSE_SPLIT_S);
  const carried = play.lastPosition + elapsed * rate;
  return play.duration !== null ? Math.min(carried, play.duration) : carried;
}

/**
 * Apply the sleep rule: a gap exceeding PAUSE_SPLIT_S while playing implies
 * the play paused at `lastEventAt`.
 * @param {OpenPlay | null} play
 * @param {number | null} lastEventAt
 * @param {number} now
 * @returns {OpenPlay | null}
 */
function applySleepGap(play, lastEventAt, now) {
  if (
    play !== null &&
    lastEventAt !== null &&
    now - lastEventAt > PAUSE_SPLIT_S &&
    play.pausedAt === null
  ) {
    return { ...play, pausedAt: lastEventAt };
  }
  return play;
}

/**
 * Build the closing single action for a play if its heardSeconds exceed the floor.
 * @param {OpenPlay | null} play
 * @returns {EngineAction[]}
 */
function closeActions(play) {
  if (play !== null && play.heardSeconds > MINIMUM_HEARD_S) {
    return [{ kind: "single", play }];
  }
  return [];
}

/**
 * Build a playing_now action for `play` in `state` at `position` and `measuredAt`.
 * @param {OpenPlay} play
 * @param {PlaybackState} state
 * @param {number} position
 * @param {number} measuredAt
 * @returns {PlayingNowAction}
 */
function playingNowAction(play, state, position, measuredAt) {
  return { kind: "playing_now", play, state, position, measuredAt };
}

/**
 * Close any open play with a stopped playing_now and optional single action.
 * @param {OpenPlay | null} play
 * @param {number} now
 * @returns {StepResult}
 */
function closeAll(play, now) {
  /** @type {EngineAction[]} */
  const actions = [];
  if (play !== null) {
    actions.push(
      playingNowAction(play, "stopped", carriedPosition(play, now), now),
      ...closeActions(play),
    );
  }
  return {
    state: {
      activeTabId: null,
      openPlay: null,
      lastEventAt: now,
      lastHeartbeatAt: null,
    },
    actions,
  };
}

/**
 * Start the next piece of `play` after a long pause, rolling over past MAX_PIECE.
 * @param {OpenPlay} play
 * @param {number} now
 * @param {() => string} newUuid
 * @returns {OpenPlay}
 */
function splitPiece(play, now, newUuid) {
  const rollover = play.ls_piece >= MAX_PIECE;
  return {
    ...play,
    ls_play_id: rollover ? newUuid().toLowerCase() : play.ls_play_id,
    ls_piece: rollover ? 1 : play.ls_piece + 1,
    startedAt: now,
    heardSeconds: 0,
  };
}

/**
 * Open a brand-new play for `snapshot` with piece 1 and zero heard seconds.
 * @param {TrackSnapshot} snapshot
 * @param {() => string} newUuid
 * @returns {StepResult}
 */
function beginPlay(snapshot, newUuid) {
  const isPlaying = snapshot.state === "playing";
  /** @type {OpenPlay} */
  const play = {
    ls_play_id: newUuid().toLowerCase(),
    ls_piece: 1,
    title: snapshot.title,
    artist: snapshot.artist,
    album: snapshot.album,
    videoId: snapshot.videoId,
    artworkUrl: snapshot.artworkUrl,
    duration: snapshot.duration,
    startedAt: snapshot.now,
    heardSeconds: 0,
    lastPosition: snapshot.position,
    lastReadAt: snapshot.now,
    pausedAt: isPlaying ? null : snapshot.now,
    playbackRate: snapshot.playbackRate ?? 1.0,
  };
  return {
    state: {
      activeTabId: snapshot.tabId,
      openPlay: play,
      lastEventAt: snapshot.now,
      lastHeartbeatAt: isPlaying ? snapshot.now : null,
    },
    actions: [
      playingNowAction(play, snapshot.state, snapshot.position, snapshot.now),
    ],
  };
}

/**
 * Handle a same-track snapshot while the open play is paused (including
 * buffering, ad-paused, or sleep-inferred pause).
 * @param {OpenPlay} play
 * @param {number} pausedAt
 * @param {TrackSnapshot} snapshot
 * @param {number | null} lastHeartbeatAt
 * @param {() => string} newUuid
 * @returns {StepResult}
 */
function stepPausedTrack(play, pausedAt, snapshot, lastHeartbeatAt, newUuid) {
  /** @type {OpenPlay} */
  let updated = {
    ...play,
    lastPosition: snapshot.position,
    lastReadAt: snapshot.now,
    playbackRate: snapshot.playbackRate ?? play.playbackRate ?? 1.0,
  };
  if (snapshot.state !== "playing") {
    // Announce an inferred pause (from sleep gap) once if we were last playing.
    const actions =
      lastHeartbeatAt !== null
        ? [
            playingNowAction(
              updated,
              snapshot.state,
              snapshot.position,
              snapshot.now,
            ),
          ]
        : [];
    return {
      state: {
        activeTabId: snapshot.tabId,
        openPlay: updated,
        lastEventAt: snapshot.now,
        lastHeartbeatAt: null,
      },
      actions,
    };
  }

  /** @type {EngineAction[]} */
  const actions = [];
  if (snapshot.now - pausedAt >= PAUSE_SPLIT_S) {
    const closed = closeActions(updated);
    if (closed.length > 0) {
      actions.push(...closed);
      updated = splitPiece(updated, snapshot.now, newUuid);
    } else {
      updated = { ...updated, startedAt: snapshot.now, heardSeconds: 0 };
    }
  }
  updated = { ...updated, pausedAt: null };
  actions.push(
    playingNowAction(updated, "playing", snapshot.position, snapshot.now),
  );
  return {
    state: {
      activeTabId: snapshot.tabId,
      openPlay: updated,
      lastEventAt: snapshot.now,
      lastHeartbeatAt: snapshot.now,
    },
    actions,
  };
}

/**
 * Handle a same-track snapshot while the open play is actively playing.
 * @param {OpenPlay} play
 * @param {TrackSnapshot} snapshot
 * @param {number | null} lastHeartbeatAt
 * @returns {StepResult}
 */
function stepPlayingTrack(play, snapshot, lastHeartbeatAt) {
  const prevRate = play.playbackRate ?? 1.0;
  const nextRate = snapshot.playbackRate ?? 1.0;
  const elapsed = snapshot.now - play.lastReadAt;
  const moved = snapshot.position - play.lastPosition;
  const expectedMoved = elapsed * prevRate;
  const jumped = Math.abs(moved - expectedMoved) > SCRUB_TOLERANCE_S;
  const credit = jumped ? 0 : Math.max(0, Math.min(moved / prevRate, elapsed));

  const isPlaying = snapshot.state === "playing";
  /** @type {OpenPlay} */
  const updated = {
    ...play,
    heardSeconds: play.heardSeconds + credit,
    lastPosition: snapshot.position,
    lastReadAt: snapshot.now,
    pausedAt: isPlaying ? null : snapshot.now,
    playbackRate: nextRate,
  };

  if (!isPlaying) {
    return {
      state: {
        activeTabId: snapshot.tabId,
        openPlay: updated,
        lastEventAt: snapshot.now,
        lastHeartbeatAt: null,
      },
      actions: [
        playingNowAction(
          updated,
          snapshot.state,
          snapshot.position,
          snapshot.now,
        ),
      ],
    };
  }

  const heartbeatDue =
    lastHeartbeatAt === null ||
    snapshot.now - lastHeartbeatAt >= HEARTBEAT_INTERVAL_S;
  const rateChanged = nextRate !== prevRate;
  const emitNow = jumped || rateChanged || heartbeatDue;
  return {
    state: {
      activeTabId: snapshot.tabId,
      openPlay: updated,
      lastEventAt: snapshot.now,
      lastHeartbeatAt: emitNow ? snapshot.now : lastHeartbeatAt,
    },
    actions: emitNow
      ? [playingNowAction(updated, "playing", snapshot.position, snapshot.now)]
      : [],
  };
}

/**
 * Advance the playback state machine with a normalized AdSnapshot or TrackSnapshot.
 * @param {EngineState} state
 * @param {AdSnapshot | TrackSnapshot} snapshot
 * @param {StepDeps} deps
 * @returns {StepResult}
 */
export function stepSnapshot(state, snapshot, { newUuid }) {
  // Multi-tab rule: ignore non-playing or ad snapshots from non-active tabs;
  // a playing snapshot on another tab takes over and closes the previous play.
  if (state.activeTabId !== null && snapshot.tabId !== state.activeTabId) {
    if (snapshot.isAd || snapshot.state !== "playing") {
      return { state, actions: [] };
    }
    const closed = closeActions(state.openPlay);
    const started = beginPlay(snapshot, newUuid);
    return {
      state: started.state,
      actions: [...closed, ...started.actions],
    };
  }

  const play = applySleepGap(state.openPlay, state.lastEventAt, snapshot.now);

  if (snapshot.isAd) {
    if (play === null) {
      return {
        state: {
          activeTabId: null,
          openPlay: null,
          lastEventAt: snapshot.now,
          lastHeartbeatAt: null,
        },
        actions: [],
      };
    }
    const enteringAd = play.pausedAt === null || state.lastHeartbeatAt !== null;
    /** @type {OpenPlay} */
    const pausedPlay = {
      ...play,
      pausedAt: play.pausedAt ?? snapshot.now,
      lastReadAt: snapshot.now,
    };
    return {
      state: {
        activeTabId: state.activeTabId,
        openPlay: pausedPlay,
        lastEventAt: snapshot.now,
        lastHeartbeatAt: null,
      },
      actions: enteringAd
        ? [
            playingNowAction(
              pausedPlay,
              "paused",
              pausedPlay.lastPosition,
              snapshot.now,
            ),
          ]
        : [],
    };
  }

  if (snapshot.state === "stopped") {
    return closeAll(play, snapshot.now);
  }

  if (
    play === null ||
    !isSameTrack(play, snapshot) ||
    isRepeat(play, snapshot)
  ) {
    const closed = closeActions(play);
    const started = beginPlay(snapshot, newUuid);
    return {
      state: started.state,
      actions: [...closed, ...started.actions],
    };
  }

  /** @type {OpenPlay} */
  const enriched = {
    ...play,
    duration: snapshot.duration ?? play.duration,
    artworkUrl: snapshot.artworkUrl ?? play.artworkUrl,
  };

  if (enriched.pausedAt !== null) {
    return stepPausedTrack(
      enriched,
      enriched.pausedAt,
      snapshot,
      state.lastHeartbeatAt,
      newUuid,
    );
  }
  return stepPlayingTrack(enriched, snapshot, state.lastHeartbeatAt);
}

/** Handle a YouTube Music tab closing at `now` (only when `tabId` is active).
 * @param {EngineState} state
 * @param {number} tabId
 * @param {number} now
 * @returns {StepResult}
 */
export function stepTabClosed(state, tabId, now) {
  if (state.activeTabId !== tabId) {
    return { state, actions: [] };
  }
  const play = applySleepGap(state.openPlay, state.lastEventAt, now);
  return closeAll(play, now);
}

/** Handle the adapter being disabled at `now`, emitting stopped and closing any open play.
 * @param {EngineState} state
 * @param {number} now
 * @returns {StepResult}
 */
export function stepDisable(state, now) {
  const play = applySleepGap(state.openPlay, state.lastEventAt, now);
  return closeAll(play, now);
}
