import Foundation
import XCTest

@testable import PodcastsCore

private final class SequenceIds: @unchecked Sendable {
  private let lock = NSLock()
  private let ids: [String]
  private var index = 0

  init(_ ids: [String]) {
    self.ids = ids
  }

  func next() -> String {
    lock.withLock {
      let value = ids[min(index, ids.count - 1)]
      index += 1
      return value
    }
  }
}

private func makeTestEpisode(
  uuid: String = "ep-1",
  durationSeconds: Double? = 1800.0,
  playheadSeconds: Double = 0.0,
  playState: Int = 1,
  playCount: Int = 0,
  lastDatePlayedUnix: Double = 1_750_000_000.0
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: 1_000_808_332_992,
    guid: "guid-\(uuid)",
    episodeTitle: "Episode \(uuid)",
    showTitle: "Test Show",
    author: "Host",
    durationSeconds: durationSeconds,
    playheadSeconds: playheadSeconds,
    playState: playState,
    playCount: playCount,
    manuallySet: false,
    lastDatePlayedUnix: lastDatePlayedUnix,
    episodeArtworkTemplate: nil,
    podcastImageUrl: nil
  )
}

private func deterministicIds(_ ids: [String]) -> @Sendable () -> String {
  let seq = SequenceIds(ids)
  return { seq.next() }
}

final class EngineTests: XCTestCase {
  func testFirstRunBaselineEmitsZeroListens() {
    var engine = Engine(
      playIdGenerator: deterministicIds(["11111111-2222-4333-8444-555555555555"])
    )
    let now = Date(timeIntervalSince1970: 1_750_000_000)
    let baselineRow = makeTestEpisode(
      uuid: "ep-old",
      playheadSeconds: 400.0,
      playState: 1,
      playCount: 1,
      lastDatePlayedUnix: 1_749_999_000
    )

    let output = engine.processSnapshot([baselineRow], at: now)
    XCTAssertTrue(output.closedPlays.isEmpty)
    XCTAssertNil(output.nowPlaying)
    XCTAssertTrue(output.watermarkChanged)
    XCTAssertEqual(engine.watermark?.episodes["ep-old"]?.playCount, 1)
    XCTAssertEqual(engine.watermark?.episodes["ep-old"]?.playheadSeconds, 400.0)
  }

  func testLiveTicksFilterSeeksAndEmitPausedAfter15s() {
    let playId = "11111111-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([playId]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    let firstOut = sendLiveTick(&engine, at: baseTime.addingTimeInterval(10), playhead: 10.0)
    XCTAssertTrue(firstOut.closedPlays.isEmpty)
    XCTAssertEqual(firstOut.nowPlaying?.state, .playing)
    XCTAssertEqual(firstOut.nowPlaying?.positionSeconds, 10.0)

    _ = sendLiveTick(&engine, at: baseTime.addingTimeInterval(20), playhead: 20.0)
    // Forward seek (+300s) and rewind (-15s) are ignored by the seek filter.
    _ = sendLiveTick(&engine, at: baseTime.addingTimeInterval(22), playhead: 320.0)
    _ = sendLiveTick(&engine, at: baseTime.addingTimeInterval(24), playhead: 305.0)
    let lastTickTime = baseTime.addingTimeInterval(34)
    _ = sendLiveTick(&engine, at: lastTickTime, playhead: 315.0)

    let pausedOut = engine.checkTimers(at: lastTickTime.addingTimeInterval(15))
    XCTAssertEqual(pausedOut.nowPlaying?.state, .paused)
    XCTAssertEqual(pausedOut.nowPlaying?.positionSeconds, 315.0)
    XCTAssertTrue(pausedOut.closedPlays.isEmpty)

    let idleAgain = engine.checkTimers(at: lastTickTime.addingTimeInterval(20))
    XCTAssertNil(idleAgain.nowPlaying)
    XCTAssertEqual(engine.activeSession?.heardMs, 30_000)
  }

  func testLongPauseFlushesPiece1AndResumeCompletesPiece2() {
    let playId = "11111111-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([playId]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    let tickTime = baseTime.addingTimeInterval(10)
    _ = sendLiveTick(&engine, at: tickTime, playhead: 10.0)

    // 30-minute pause (ruling A5) flushes piece 1 and increments nextPiece to 2.
    let longPauseTime = tickTime.addingTimeInterval(1800)
    let flushOut = engine.checkTimers(at: longPauseTime)
    XCTAssertEqual(flushOut.closedPlays.count, 1)
    XCTAssertEqual(flushOut.closedPlays[0].playId, playId)
    XCTAssertEqual(flushOut.closedPlays[0].piece, 1)
    XCTAssertEqual(flushOut.closedPlays[0].durationPlayedMs, 10_000)
    XCTAssertTrue(flushOut.closedPlays[0].isLive)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.nextPiece, 2)

    // Resuming later reuses playId and emits piece 2 on completion.
    let resumeTime = longPauseTime.addingTimeInterval(60)
    _ = sendLiveTick(&engine, at: resumeTime, playhead: 20.0)
    let completeTime = resumeTime.addingTimeInterval(10)
    let completedRow = makeTestEpisode(
      playheadSeconds: 30.0,
      playState: 0,
      playCount: 1,
      lastDatePlayedUnix: completeTime.timeIntervalSince1970
    )
    let completeOut = engine.processSnapshot([completedRow], at: completeTime)
    XCTAssertEqual(completeOut.closedPlays.count, 1)
    XCTAssertEqual(completeOut.closedPlays[0].playId, playId)
    XCTAssertEqual(completeOut.closedPlays[0].piece, 2)
    XCTAssertEqual(completeOut.closedPlays[0].durationPlayedMs, 20_000)
    XCTAssertNil(engine.watermark?.episodes["ep-1"]?.playId)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.nextPiece, 1)
  }

  func testEpisodeSwitchAndReturnToStartRulingA4() {
    let id1 = "11111111-2222-4333-8444-555555555555"
    let id2 = "22222222-2222-4333-8444-555555555555"
    let id3 = "33333333-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([id1, id2, id3]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    _ = sendLiveTick(&engine, at: baseTime.addingTimeInterval(10), playhead: 10.0)

    // Return within 3s of 0 (ruling A4) flushes id1 and starts fresh id2.
    let restartOut = sendLiveTick(&engine, at: baseTime.addingTimeInterval(12), playhead: 1.5)
    XCTAssertEqual(restartOut.closedPlays.count, 1)
    XCTAssertEqual(restartOut.closedPlays[0].playId, id1)
    XCTAssertEqual(restartOut.nowPlaying?.playId, id2)

    let resumeTime = baseTime.addingTimeInterval(22)
    _ = sendLiveTick(&engine, at: resumeTime, playhead: 11.5)

    let switchTime = baseTime.addingTimeInterval(32)
    let switchOut = engine.processSnapshot(
      [
        makeTestEpisode(
          uuid: "ep-1",
          playheadSeconds: 11.5,
          lastDatePlayedUnix: resumeTime.timeIntervalSince1970
        ),
        makeTestEpisode(
          uuid: "ep-2",
          playheadSeconds: 10.0,
          lastDatePlayedUnix: switchTime.timeIntervalSince1970
        ),
      ],
      at: switchTime
    )
    XCTAssertEqual(switchOut.closedPlays.count, 1)
    XCTAssertEqual(switchOut.closedPlays[0].playId, id2)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.playId, id2)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.nextPiece, 2)
    XCTAssertEqual(switchOut.nowPlaying?.playId, id3)
  }

  private func sendLiveTick(
    _ engine: inout Engine,
    at time: Date,
    playhead: Double
  ) -> EngineOutput {
    let row = makeTestEpisode(
      playheadSeconds: playhead,
      playState: 1,
      lastDatePlayedUnix: time.timeIntervalSince1970
    )
    return engine.processSnapshot([row], at: time)
  }
}

final class EngineSyncedTests: XCTestCase {
  func testSyncedCompletionAndPartialJumpsAreNotLiveAndEmitNoPlayingNow() {
    let id1 = "aaaaaaaa-2222-4333-8444-555555555555"
    let id2 = "bbbbbbbb-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([id1, id2]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    let oldUnix = baseTime.timeIntervalSince1970 - 3600

    _ = engine.processSnapshot(
      [
        makeTestEpisode(uuid: "ep-partial", playheadSeconds: 100.0, lastDatePlayedUnix: oldUnix),
        makeTestEpisode(uuid: "ep-done", playheadSeconds: 600.0, lastDatePlayedUnix: oldUnix),
      ],
      at: baseTime
    )

    let pollTime = baseTime.addingTimeInterval(2)
    let syncedTime = pollTime.timeIntervalSince1970 - 300
    let out = engine.processSnapshot(
      [
        makeTestEpisode(uuid: "ep-partial", playheadSeconds: 450.0, lastDatePlayedUnix: syncedTime),
        makeTestEpisode(
          uuid: "ep-done",
          playheadSeconds: 0.0,
          playState: 0,
          playCount: 1,
          lastDatePlayedUnix: syncedTime + 10
        ),
      ],
      at: pollTime
    )

    XCTAssertNil(out.nowPlaying)
    XCTAssertEqual(out.closedPlays.count, 2)

    XCTAssertEqual(out.closedPlays[0].episode.uuid, "ep-partial")
    XCTAssertFalse(out.closedPlays[0].isLive)
    XCTAssertEqual(out.closedPlays[0].listenedAt, Int(syncedTime))
    XCTAssertEqual(out.closedPlays[0].durationPlayedMs, 350_000)
    XCTAssertEqual(engine.watermark?.episodes["ep-partial"]?.nextPiece, 2)

    XCTAssertEqual(out.closedPlays[1].episode.uuid, "ep-done")
    XCTAssertFalse(out.closedPlays[1].isLive)
    XCTAssertEqual(out.closedPlays[1].listenedAt, Int(syncedTime + 10))
    XCTAssertEqual(out.closedPlays[1].durationPlayedMs, 1_200_000)
    XCTAssertNil(engine.watermark?.episodes["ep-done"]?.playId)
  }

  func testSyncedCompletionWithoutDurationFallsBackToOldPlayheadAndSkipsTiny() {
    var engine = Engine(
      playIdGenerator: deterministicIds(["cccccccc-2222-4333-8444-555555555555"])
    )
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    let oldUnix = baseTime.timeIntervalSince1970 - 600
    _ = engine.processSnapshot(
      [
        makeTestEpisode(
          uuid: "ep-tiny",
          durationSeconds: nil,
          playheadSeconds: 1.5,
          lastDatePlayedUnix: oldUnix
        ),
        makeTestEpisode(
          uuid: "ep-fallback",
          durationSeconds: 0.0,
          playheadSeconds: 45.0,
          lastDatePlayedUnix: oldUnix
        ),
      ],
      at: baseTime
    )

    let pollTime = baseTime.addingTimeInterval(2)
    let out = engine.processSnapshot(
      [
        makeTestEpisode(
          uuid: "ep-tiny",
          durationSeconds: nil,
          playheadSeconds: 0.0,
          playState: 0,
          playCount: 1,
          lastDatePlayedUnix: pollTime.timeIntervalSince1970 - 120
        ),
        makeTestEpisode(
          uuid: "ep-fallback",
          durationSeconds: 0.0,
          playheadSeconds: 0.0,
          playState: 0,
          playCount: 1,
          lastDatePlayedUnix: pollTime.timeIntervalSince1970 - 100
        ),
      ],
      at: pollTime
    )

    XCTAssertEqual(out.closedPlays.count, 1)
    XCTAssertEqual(out.closedPlays[0].episode.uuid, "ep-fallback")
    XCTAssertEqual(out.closedPlays[0].durationPlayedMs, 45_000)
    XCTAssertFalse(out.closedPlays[0].isLive)
  }

  func testSyncedPartialJumpOnActiveSessionFlushesLivePieceAndAdvancesPieceNumber() {
    let playId = "dddddddd-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([playId]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    // Live Mac play for 10s (piece 1 in memory).
    let liveTime = baseTime.addingTimeInterval(10)
    let liveRow = makeTestEpisode(
      playheadSeconds: 10.0,
      playState: 1,
      lastDatePlayedUnix: liveTime.timeIntervalSince1970
    )
    _ = engine.processSnapshot([liveRow], at: liveTime)

    // Non-live synced partial jump arrives for the same episode before 30-min timeout.
    let pollTime = liveTime.addingTimeInterval(60)
    let syncedUnix = pollTime.timeIntervalSince1970 - 45
    let syncedRow = makeTestEpisode(
      playheadSeconds: 310.0,
      playState: 1,
      lastDatePlayedUnix: syncedUnix
    )
    let out = engine.processSnapshot([syncedRow], at: pollTime)

    XCTAssertNil(engine.activeSession)
    XCTAssertNil(out.nowPlaying)
    XCTAssertEqual(out.closedPlays.count, 2)
    XCTAssertEqual(out.closedPlays[0].playId, playId)
    XCTAssertEqual(out.closedPlays[0].piece, 1)
    XCTAssertEqual(out.closedPlays[0].durationPlayedMs, 10_000)
    XCTAssertTrue(out.closedPlays[0].isLive)

    XCTAssertEqual(out.closedPlays[1].playId, playId)
    XCTAssertEqual(out.closedPlays[1].piece, 2)
    XCTAssertEqual(out.closedPlays[1].durationPlayedMs, 300_000)
    XCTAssertFalse(out.closedPlays[1].isLive)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.nextPiece, 3)
  }

  func testSyncedCompletionOnActiveSessionFlushesLivePieceAndEmitsSyncedCompletion() {
    let playId = "eeeeeeee-2222-4333-8444-555555555555"
    var engine = Engine(playIdGenerator: deterministicIds([playId]))
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    // Live Mac play for 10s of an 1800s episode (piece 1 in memory).
    let liveTime = baseTime.addingTimeInterval(10)
    let liveRow = makeTestEpisode(
      durationSeconds: 1800.0,
      playheadSeconds: 10.0,
      playState: 1,
      lastDatePlayedUnix: liveTime.timeIntervalSince1970
    )
    _ = engine.processSnapshot([liveRow], at: liveTime)

    // Non-recent synced completion arrives for the same episode.
    let pollTime = liveTime.addingTimeInterval(120)
    let syncedUnix = pollTime.timeIntervalSince1970 - 60
    let completedRow = makeTestEpisode(
      durationSeconds: 1800.0,
      playheadSeconds: 0.0,
      playState: 0,
      playCount: 1,
      lastDatePlayedUnix: syncedUnix
    )
    let out = engine.processSnapshot([completedRow], at: pollTime)

    XCTAssertNil(engine.activeSession)
    XCTAssertEqual(out.closedPlays.count, 2)
    XCTAssertEqual(out.closedPlays[0].playId, playId)
    XCTAssertEqual(out.closedPlays[0].piece, 1)
    XCTAssertEqual(out.closedPlays[0].durationPlayedMs, 10_000)
    XCTAssertTrue(out.closedPlays[0].isLive)

    XCTAssertEqual(out.closedPlays[1].playId, playId)
    XCTAssertEqual(out.closedPlays[1].piece, 2)
    XCTAssertEqual(out.closedPlays[1].durationPlayedMs, 1_790_000)
    XCTAssertFalse(out.closedPlays[1].isLive)
    XCTAssertNil(engine.watermark?.episodes["ep-1"]?.playId)
  }
}
