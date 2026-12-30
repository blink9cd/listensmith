import Foundation
import Testing

@testable import SpotifyCore

private func makeSnapshot(
  kind: TrackKind = .track,
  trackId: String = "spotify:track:track-a",
  title: String = "Song A",
  artist: String = "Artist A",
  album: String? = "Album A",
  durationSeconds: Double? = 200.0,
  positionSeconds: Double? = 0.0,
  state: PlayerState = .playing,
  artworkUrl: String? = nil
) -> TrackSnapshot {
  TrackSnapshot(
    kind: kind,
    trackId: trackId,
    title: title,
    artist: artist,
    album: album,
    durationSeconds: durationSeconds,
    positionSeconds: positionSeconds,
    state: state,
    artworkUrl: artworkUrl
  )
}

private func t(_ seconds: Double) -> Date {
  Date(timeIntervalSince1970: 1_735_000_000.0 + seconds)
}

private func sequentialPlayIds() -> @Sendable () -> String {
  let lock = NSLock()
  nonisolated(unsafe) var counter = 0
  return {
    lock.lock()
    defer { lock.unlock() }
    counter += 1
    let suffix = String(format: "%012d", counter)
    return "00000000-0000-4000-8000-\(suffix)"
  }
}

@Test func engineConstantsMatchContract() {
  #expect(Engine.minimumHeard == 2.0)
  #expect(Engine.pollInterval == 2.0)
  #expect(Engine.scrubTolerance == 1.5)
  #expect(Engine.repeatWindow == 3.0)
  #expect(Engine.pauseSplit == 1800.0)
  #expect(Engine.heartbeatInterval == 30.0)
  #expect(Engine.lastPiece == 999)
}

@Test func emitFloorDropsAtOrBelowTwoSecondsAndEmitsAbove() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  // Play track A for exactly 2.0 seconds -> dropped on track switch.
  let startA = engine.ingest(
    makeSnapshot(trackId: "spotify:track:a", positionSeconds: 0.0), at: t(0))
  #expect(startA.closedPlays.isEmpty)
  #expect(startA.nowPlaying?.state == .playing)

  let midA = engine.ingest(
    makeSnapshot(trackId: "spotify:track:a", positionSeconds: 2.0), at: t(2.0))
  #expect(midA.closedPlays.isEmpty)
  #expect(midA.nowPlaying == nil)

  // Switch to track B: track A had exactly 2.0s heard -> must be dropped.
  let switchToB = engine.ingest(
    makeSnapshot(trackId: "spotify:track:b", title: "Song B", positionSeconds: 0.0),
    at: t(2.5)
  )
  #expect(switchToB.closedPlays.isEmpty)
  #expect(switchToB.nowPlaying?.snapshot.trackId == "spotify:track:b")

  // Play track B for 2.1 seconds -> emitted on switch to track C.
  _ = engine.ingest(
    makeSnapshot(trackId: "spotify:track:b", title: "Song B", positionSeconds: 2.1),
    at: t(4.6)
  )
  let switchToC = engine.ingest(
    makeSnapshot(trackId: "spotify:track:c", title: "Song C", positionSeconds: 0.0),
    at: t(5.0)
  )
  #expect(switchToC.closedPlays.count == 1)
  #expect(switchToC.closedPlays[0].snapshot.trackId == "spotify:track:b")
  #expect(abs(switchToC.closedPlays[0].heardSeconds - 2.1) < 0.001)
}

@Test func scrubToleranceCreditsNormalDriftAndIgnoresScrubJumps() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(positionSeconds: 10.0), at: t(0))
  // Elapsed 2.0s, moved 3.4s -> diff 1.4s <= 1.5s tolerance -> credits min(3.4, 2.0) = 2.0s.
  let slightDrift = engine.ingest(makeSnapshot(positionSeconds: 13.4), at: t(2.0))
  #expect(slightDrift.nowPlaying == nil)

  // Elapsed 2.0s, moved 50.0s -> diff 48.0s > 1.5s -> scrub! Credits 0 and emits nowPlaying.
  let scrubForward = engine.ingest(makeSnapshot(positionSeconds: 63.4), at: t(4.0))
  #expect(scrubForward.nowPlaying?.positionSeconds == 63.4)
  #expect(scrubForward.nowPlaying?.state == .playing)

  // Play 2.0s more cleanly so total heard is 4.0s.
  _ = engine.ingest(makeSnapshot(positionSeconds: 65.4), at: t(6.0))
  let quit = engine.spotifyQuit(at: t(6.5))
  #expect(quit.closedPlays.count == 1)
  #expect(abs(quit.closedPlays[0].heardSeconds - 4.0) < 0.001)
}

@Test func repeatWindowClosesOldPlayAndStartsNewPlayWhenJumpingBackToStart() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(positionSeconds: 0.0), at: t(0))
  // Jump within repeat window (<= 3.0s) is a scrub, not a repeat.
  let earlyScrub = engine.ingest(makeSnapshot(positionSeconds: 2.5), at: t(2.5))
  #expect(earlyScrub.closedPlays.isEmpty)
  let backInsideWindow = engine.ingest(makeSnapshot(positionSeconds: 0.5), at: t(3.0))
  #expect(backInsideWindow.closedPlays.isEmpty)

  // Move past repeatWindow (> 3.0s) and accumulate > 2.0s.
  _ = engine.ingest(makeSnapshot(positionSeconds: 10.0), at: t(5.0))
  _ = engine.ingest(makeSnapshot(positionSeconds: 14.0), at: t(9.0))

  // Jump back into repeat window (<= 3.0s) from 14.0s -> closes old play and opens new one.
  let repeated = engine.ingest(makeSnapshot(positionSeconds: 0.5), at: t(10.0))
  #expect(repeated.closedPlays.count == 1)
  #expect(repeated.closedPlays[0].playId == "00000000-0000-4000-8000-000000000001")
  #expect(repeated.nowPlaying?.playId == "00000000-0000-4000-8000-000000000002")
}

@Test func pauseSplitIncrementsPieceAndRollsOverPastLastPiece() throws {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(durationSeconds: 10_000.0, positionSeconds: 0.0), at: t(0))
  _ = engine.ingest(makeSnapshot(durationSeconds: 10_000.0, positionSeconds: 5.0), at: t(5.0))
  let paused = engine.ingest(
    makeSnapshot(durationSeconds: 10_000.0, positionSeconds: 5.0, state: .paused),
    at: t(5.0)
  )
  #expect(paused.nowPlaying?.state == .paused)

  // Resume after 1800s -> closes piece 1 and starts piece 2 with same playId.
  var currentPos = 5.0
  var currentTime = 1805.0
  let resumed = engine.ingest(
    makeSnapshot(durationSeconds: 10_000.0, positionSeconds: currentPos, state: .playing),
    at: t(currentTime)
  )
  try #require(resumed.closedPlays.count == 1)
  #expect(resumed.closedPlays[0].piece == 1)
  #expect(resumed.closedPlays[0].playId == "00000000-0000-4000-8000-000000000001")
  #expect(engine.openPlay?.piece == 2)
  #expect(engine.openPlay?.playId == "00000000-0000-4000-8000-000000000001")

  // Simulate advancing through 998 more long pauses to reach piece 999 and roll over past it.
  var sawRollover = false
  for _ in 2...Engine.lastPiece {
    currentTime += 3.0
    currentPos += 3.0
    _ = engine.ingest(
      makeSnapshot(durationSeconds: 10_000.0, positionSeconds: currentPos, state: .playing),
      at: t(currentTime)
    )
    _ = engine.ingest(
      makeSnapshot(durationSeconds: 10_000.0, positionSeconds: currentPos, state: .paused),
      at: t(currentTime)
    )
    currentTime += Engine.pauseSplit
    let split = engine.ingest(
      makeSnapshot(durationSeconds: 10_000.0, positionSeconds: currentPos, state: .playing),
      at: t(currentTime)
    )
    if engine.openPlay?.piece == 1 {
      sawRollover = true
      try #require(split.closedPlays.count == 1)
      #expect(split.closedPlays[0].piece == 999)
      #expect(split.closedPlays[0].playId == "00000000-0000-4000-8000-000000000001")
      #expect(engine.openPlay?.playId == "00000000-0000-4000-8000-000000000002")
    }
  }
  #expect(sawRollover)
  #expect(engine.openPlay?.piece == 1)
  #expect(engine.openPlay?.playId == "00000000-0000-4000-8000-000000000002")
}

@Test func heartbeatEmitsOnlyWhilePlaying() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  // Idle -> nil.
  #expect(engine.heartbeat(at: t(0)) == nil)

  // Playing -> emits carried position.
  _ = engine.ingest(makeSnapshot(positionSeconds: 10.0), at: t(0))
  let heartbeat = engine.heartbeat(at: t(30.0))
  #expect(heartbeat?.state == .playing)
  #expect(heartbeat?.positionSeconds == 40.0)
  #expect(heartbeat?.measuredAt == t(30.0).timeIntervalSince1970)

  // Paused -> nil.
  _ = engine.ingest(makeSnapshot(positionSeconds: 40.0, state: .paused), at: t(30.0))
  #expect(engine.heartbeat(at: t(60.0)) == nil)
}

@Test func adPausesOpenPlayWithoutEmittingAdMetadataOrClosingSong() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(trackId: "spotify:track:song", positionSeconds: 0.0), at: t(0))
  _ = engine.ingest(makeSnapshot(trackId: "spotify:track:song", positionSeconds: 5.0), at: t(5.0))

  // Ad interrupts at t=5 for 30 seconds.
  let adStart = engine.ingest(
    makeSnapshot(
      kind: .advertisement,
      trackId: "spotify:ad:promo-1",
      title: "Buy Widgets",
      artist: "",
      positionSeconds: 0.0,
      state: .playing
    ),
    at: t(6.0)
  )
  #expect(adStart.closedPlays.isEmpty)
  #expect(adStart.nowPlaying == nil)
  #expect(engine.heartbeat(at: t(20.0)) == nil)

  // Song resumes at position 5.0 after ad finishes (t=36).
  let resumed = engine.ingest(
    makeSnapshot(trackId: "spotify:track:song", positionSeconds: 5.0, state: .playing),
    at: t(36.0)
  )
  #expect(resumed.closedPlays.isEmpty)
  #expect(resumed.nowPlaying?.snapshot.trackId == "spotify:track:song")
  #expect(resumed.nowPlaying?.playId == "00000000-0000-4000-8000-000000000001")

  // Play 4 more seconds -> total heard should be 5 + 4 = 9s (30s ad NOT counted).
  _ = engine.ingest(
    makeSnapshot(trackId: "spotify:track:song", positionSeconds: 9.0, state: .playing),
    at: t(40.0)
  )
  let quit = engine.spotifyQuit(at: t(40.0))
  #expect(quit.closedPlays.count == 1)
  #expect(abs(quit.closedPlays[0].heardSeconds - 9.0) < 0.001)
  #expect(quit.closedPlays[0].playId == "00000000-0000-4000-8000-000000000001")
}

@Test func spotifyQuitEmitsStoppedAndClosesPlayAboveFloor() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(positionSeconds: 0.0), at: t(0))
  _ = engine.ingest(makeSnapshot(positionSeconds: 10.0), at: t(10.0))

  let quit = engine.spotifyQuit(at: t(11.0))
  #expect(quit.nowPlaying?.state == .stopped)
  #expect(quit.nowPlaying?.playId == "00000000-0000-4000-8000-000000000001")
  #expect(quit.closedPlays.count == 1)
  #expect(abs(quit.closedPlays[0].heardSeconds - 10.0) < 0.001)
  #expect(engine.openPlay == nil)

  // Second quit while idle is a no-op.
  let idleQuit = engine.spotifyQuit(at: t(12.0))
  #expect(idleQuit.closedPlays.isEmpty)
  #expect(idleQuit.nowPlaying == nil)
}

@Test func longPauseBelowEmitFloorResetsPieceWithoutAdvancingNumber() {
  var engine = Engine(newPlayId: sequentialPlayIds())

  _ = engine.ingest(makeSnapshot(positionSeconds: 0.0), at: t(0))
  _ = engine.ingest(makeSnapshot(positionSeconds: 1.5), at: t(1.5))
  _ = engine.ingest(makeSnapshot(positionSeconds: 1.5, state: .paused), at: t(1.5))

  let resumeAt = 1.5 + Engine.pauseSplit
  let resumed = engine.ingest(
    makeSnapshot(positionSeconds: 1.5, state: .playing),
    at: t(resumeAt)
  )
  #expect(resumed.closedPlays.isEmpty)
  #expect(engine.openPlay?.piece == 1)
  #expect(engine.openPlay?.heardSeconds == 0.0)
  #expect(engine.openPlay?.startedAt == t(resumeAt).timeIntervalSince1970)
}
