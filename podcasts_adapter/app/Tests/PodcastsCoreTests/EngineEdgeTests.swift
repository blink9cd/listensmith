import Foundation
import XCTest

@testable import PodcastsCore

private final class EdgeSequenceIds: @unchecked Sendable {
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

private func makeEdgeEpisode(
  uuid: String = "ep-1",
  durationSeconds: Double? = 100.0,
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

final class EngineEdgeTests: XCTestCase {
  func testPreloadedWatermarkZeroResetCompletionAndIdleTimers() {
    let seq = EdgeSequenceIds(["11111111-1111-4111-8111-111111111111"])
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)

    let initialEntry = EpisodeWatermark(
      playCount: 0,
      playheadSeconds: 200.0,
      lastDatePlayedUnix: baseTime.timeIntervalSince1970 - 100
    )
    let preloaded = WatermarkState(episodes: ["ep-1": initialEntry])
    var engine = Engine(watermark: preloaded, playIdGenerator: { seq.next() })

    // Live start with playState != 1 and delta <= 0 -> initialHeardMs == 0.
    let startTime = baseTime.addingTimeInterval(5)
    let startRow = makeEdgeEpisode(
      playheadSeconds: 90.0,
      playState: 2,
      lastDatePlayedUnix: startTime.timeIntervalSince1970
    )
    let startOut = engine.processSnapshot([startRow], at: startTime)
    XCTAssertEqual(startOut.nowPlaying?.state, .playing)
    XCTAssertEqual(engine.activeSession?.heardMs, 0)

    // Unchanged snapshot and checkTimers before pause timeout emit nothing.
    let idleTime = startTime.addingTimeInterval(5)
    XCTAssertTrue(engine.checkTimers(at: idleTime).closedPlays.isEmpty)
    XCTAssertFalse(engine.processSnapshot([startRow], at: idleTime).watermarkChanged)

    // Active session tick with playState != 1 but advancing playhead.
    let tick2Time = startTime.addingTimeInterval(6)
    let tick2Row = makeEdgeEpisode(
      playheadSeconds: 95.0,
      playState: 2,
      lastDatePlayedUnix: tick2Time.timeIntervalSince1970
    )
    _ = engine.processSnapshot([tick2Row], at: tick2Time)
    XCTAssertEqual(engine.activeSession?.heardMs, 5_000)

    // Live completion where playhead resets to 0.0 -> adds remaining 5s (100 - 95).
    let completeTime = tick2Time.addingTimeInterval(5)
    let completedRow = makeEdgeEpisode(
      playheadSeconds: 0.0,
      playState: 0,
      playCount: 1,
      lastDatePlayedUnix: completeTime.timeIntervalSince1970
    )
    let completeOut = engine.processSnapshot([completedRow], at: completeTime)
    XCTAssertEqual(completeOut.closedPlays.count, 1)
    XCTAssertEqual(completeOut.closedPlays[0].durationPlayedMs, 10_000)
  }

  func testTinyActiveSessionFlushTieBreakSortAndNoDurationPartialJump() {
    let seq = EdgeSequenceIds([
      "22222222-2222-4222-8222-222222222222",
      "33333333-3333-4333-8333-333333333333",
    ])
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    var engine = Engine(playIdGenerator: { seq.next() })
    _ = engine.processSnapshot([], at: baseTime)

    // Tiny live session (heardMs <= 2000) flushed by a non-live synced jump preserves piece 1.
    let tinyStart = baseTime.addingTimeInterval(10)
    let tinyRow = makeEdgeEpisode(
      uuid: "ep-tiny",
      durationSeconds: nil,
      playheadSeconds: 1.0,
      playState: 1,
      lastDatePlayedUnix: tinyStart.timeIntervalSince1970
    )
    _ = engine.processSnapshot([tinyRow], at: tinyStart)
    XCTAssertEqual(engine.activeSession?.heardMs, 1_000)

    // Synced partial jump on ep-tiny (no duration) + tie-break sort with ep-other at same unix.
    let syncPoll = tinyStart.addingTimeInterval(30)
    let sharedUnix = syncPoll.timeIntervalSince1970 - 120
    let syncedTiny = makeEdgeEpisode(
      uuid: "ep-tiny",
      durationSeconds: nil,
      playheadSeconds: 51.0,
      playState: 1,
      lastDatePlayedUnix: sharedUnix
    )
    let syncedOther = makeEdgeEpisode(
      uuid: "ep-other",
      durationSeconds: nil,
      playheadSeconds: 40.0,
      playState: 1,
      lastDatePlayedUnix: sharedUnix
    )
    let syncOut = engine.processSnapshot([syncedTiny, syncedOther], at: syncPoll)
    XCTAssertEqual(syncOut.closedPlays.count, 2)
    XCTAssertEqual(syncOut.closedPlays[0].episode.uuid, "ep-other")
    XCTAssertEqual(syncOut.closedPlays[0].durationPlayedMs, 40_000)
    XCTAssertEqual(syncOut.closedPlays[1].episode.uuid, "ep-tiny")
    XCTAssertEqual(syncOut.closedPlays[1].piece, 1)
    XCTAssertEqual(syncOut.closedPlays[1].durationPlayedMs, 50_000)
  }

  func testLiveTickExtrapolatesPositionByWriteLagAndRate() {
    var engine = Engine(playIdGenerator: { "11111111-2222-4333-8444-555555555555" })
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    _ = engine.processSnapshot([], at: baseTime)

    // Apple Podcasts wrote ZPLAYHEAD 1.6s before our poll ran (default 1.0x rate).
    let pollTime = baseTime.addingTimeInterval(10.0)
    let laggedRow = makeEdgeEpisode(
      uuid: "ep-lag",
      playheadSeconds: 42.5,
      playState: 1,
      lastDatePlayedUnix: pollTime.timeIntervalSince1970 - 1.6
    )
    let out = engine.processSnapshot([laggedRow], at: pollTime)
    XCTAssertEqual(out.nowPlaying?.measuredAt, pollTime.timeIntervalSince1970)
    XCTAssertEqual(out.nowPlaying?.positionSeconds ?? 0, 44.1, accuracy: 0.001)
    // Watermark retains raw ZPLAYHEAD so listen duration accounting is unaffected.
    XCTAssertEqual(engine.watermark?.episodes["ep-lag"]?.playheadSeconds, 42.5)

    // Lag > 5s is capped at 5s and scaled by valid playbackRate (1.5x).
    let ratePollTime = pollTime.addingTimeInterval(10.0)
    let ratedRow = EpisodeRow(
      uuid: "ep-lag",
      episodeTitle: "Episode",
      showTitle: "Show",
      durationSeconds: 1800.0,
      playheadSeconds: 100.0,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: ratePollTime.timeIntervalSince1970 - 8.0,
      playbackRate: 1.5
    )
    let ratedOut = engine.processSnapshot([ratedRow], at: ratePollTime)
    XCTAssertEqual(ratedOut.nowPlaying?.positionSeconds ?? 0, 107.5, accuracy: 0.001)

    // Duration cap prevents extrapolating past the end of the episode.
    let endPollTime = ratePollTime.addingTimeInterval(10.0)
    let nearEndRow = makeEdgeEpisode(
      uuid: "ep-lag",
      durationSeconds: 1800.0,
      playheadSeconds: 1799.0,
      playState: 1,
      lastDatePlayedUnix: endPollTime.timeIntervalSince1970 - 2.0
    )
    let endOut = engine.processSnapshot([nearEndRow], at: endPollTime)
    XCTAssertEqual(endOut.nowPlaying?.positionSeconds ?? 0, 1800.0, accuracy: 0.001)

    // Forward clock skew clamps lag to 0 (never shifts backward), and nil duration skips cap.
    let futurePollTime = endPollTime.addingTimeInterval(10.0)
    let futureRow = makeEdgeEpisode(
      uuid: "ep-lag",
      durationSeconds: nil,
      playheadSeconds: 52.5,
      playState: 1,
      lastDatePlayedUnix: futurePollTime.timeIntervalSince1970 + 0.5
    )
    let futureOut = engine.processSnapshot([futureRow], at: futurePollTime)
    XCTAssertEqual(futureOut.nowPlaying?.positionSeconds ?? 0, 52.5, accuracy: 0.001)
    XCTAssertEqual(futureOut.nowPlaying?.measuredAt, futurePollTime.timeIntervalSince1970)
  }

  func testPieceRollsOverAtMaxPieceOnLongPause() {
    let seq = EdgeSequenceIds([
      "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    ])
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)

    let initialEntry = EpisodeWatermark(
      playCount: 0,
      playheadSeconds: 10.0,
      lastDatePlayedUnix: baseTime.timeIntervalSince1970 - 60,
      playId: "11111111-1111-4111-8111-111111111111",
      nextPiece: Engine.maxPiece
    )
    var engine = Engine(
      watermark: WatermarkState(episodes: ["ep-1": initialEntry]),
      playIdGenerator: { seq.next() }
    )
    let liveTime = baseTime.addingTimeInterval(5)
    let liveRow = makeEdgeEpisode(
      uuid: "ep-1",
      durationSeconds: 3600.0,
      playheadSeconds: 20.0,
      playState: 1,
      lastDatePlayedUnix: liveTime.timeIntervalSince1970
    )
    _ = engine.processSnapshot([liveRow], at: liveTime)
    let pauseOut = engine.checkTimers(at: liveTime.addingTimeInterval(Engine.longPauseSeconds + 1))
    XCTAssertEqual(pauseOut.closedPlays.count, 1)
    XCTAssertEqual(pauseOut.closedPlays[0].playId, "11111111-1111-4111-8111-111111111111")
    XCTAssertEqual(pauseOut.closedPlays[0].piece, 999)
    XCTAssertEqual(
      engine.watermark?.episodes["ep-1"]?.playId,
      "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    )
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.nextPiece, 1)
  }

  func testPieceRollsOverAtMaxPieceOnSyncedPartialJump() {
    let seq = EdgeSequenceIds([
      "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    ])
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)

    let syncEntry = EpisodeWatermark(
      playCount: 0,
      playheadSeconds: 20.0,
      lastDatePlayedUnix: baseTime.timeIntervalSince1970,
      playId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      nextPiece: Engine.maxPiece
    )
    var syncEngine = Engine(
      watermark: WatermarkState(episodes: ["ep-2": syncEntry]),
      playIdGenerator: { seq.next() }
    )
    let syncTime = baseTime.addingTimeInterval(300)
    let syncedRow = makeEdgeEpisode(
      uuid: "ep-2",
      durationSeconds: 3600.0,
      playheadSeconds: 80.0,
      playState: 1,
      lastDatePlayedUnix: syncTime.timeIntervalSince1970 - 120
    )
    let syncOut = syncEngine.processSnapshot([syncedRow], at: syncTime)
    XCTAssertEqual(syncOut.closedPlays.count, 1)
    XCTAssertEqual(syncOut.closedPlays[0].piece, 999)
    XCTAssertEqual(
      syncEngine.watermark?.episodes["ep-2"]?.playId,
      "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    )
    XCTAssertEqual(syncEngine.watermark?.episodes["ep-2"]?.nextPiece, 1)
  }
}
