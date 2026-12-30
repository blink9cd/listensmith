import Foundation
import XCTest

@testable import PodcastsCore

private final class FakePodcastsReader: PodcastsDatabaseReading, @unchecked Sendable {
  private let lock = NSLock()
  var statResult: Result<FileSignature, Error>
  var readResult: Result<EpisodeReadResult, Error>
  private(set) var readCalls = 0

  init(
    statResult: Result<FileSignature, Error>,
    readResult: Result<EpisodeReadResult, Error>
  ) {
    self.statResult = statResult
    self.readResult = readResult
  }

  func statSignature() throws -> FileSignature {
    try lock.withLock { try statResult.get() }
  }

  func readPlayedEpisodes() throws -> [EpisodeRow] {
    try readPlayedEpisodesWithDiagnostics().episodes
  }

  func readPlayedEpisodesWithDiagnostics() throws -> EpisodeReadResult {
    try lock.withLock {
      readCalls += 1
      return try readResult.get()
    }
  }
}

private final class FakeHTTPClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  var nextResult: HTTPResult = .response(status: 200, body: Data())
  private(set) var requests: [(url: URL, body: Data)] = []

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      requests.append((url, body))
      return nextResult
    }
  }
}

private final class MutableClock: @unchecked Sendable {
  private let lock = NSLock()
  var current: Date

  init(_ initial: Date) {
    self.current = initial
  }

  func now() -> Date {
    lock.withLock { current }
  }

  func set(_ date: Date) {
    lock.withLock { current = date }
  }
}

private func makeSignature(walSize: Int64) -> FileSignature {
  FileSignature(
    mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
    walFile: FileStat(size: walSize, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
  )
}

private func makeEpisode(
  uuid: String = "ep-1",
  playhead: Double,
  playCount: Int = 0,
  playState: Int = 1,
  lastDatePlayedUnix: Double
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: 1_000_808_332_992,
    guid: "guid-\(uuid)",
    episodeTitle: "Episode 1",
    showTitle: "Show 1",
    author: "Host",
    durationSeconds: 1800,
    playheadSeconds: playhead,
    playState: playState,
    playCount: playCount,
    manuallySet: false,
    lastDatePlayedUnix: lastDatePlayedUnix,
    episodeArtworkTemplate: nil,
    podcastImageUrl: nil
  )
}

final class CoordinatorTests: XCTestCase {
  @MainActor
  private struct Harness {
    let coordinator: PodcastsCoordinator
    let queueStore: QueueStore
    let watermarkStore: WatermarkStore
    let statusStore: StatusStore
    let http: FakeHTTPClient
    let clock: MutableClock
  }

  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-coord-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  @MainActor
  private func makeHarness(
    reader: FakePodcastsReader,
    dir: URL,
    queueDir: URL? = nil,
    initialDate: Date = Date(timeIntervalSince1970: 1_750_000_000)
  ) -> Harness {
    let http = FakeHTTPClient()
    let clock = MutableClock(initialDate)
    let queueStore = QueueStore(
      queueDir: queueDir ?? dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )
    let watermarkStore = WatermarkStore(
      watermarkFile: dir.appendingPathComponent("state/watermark.json")
    )
    let statusStore = StatusStore(
      statusFile: dir.appendingPathComponent("state/status.json")
    )
    let drainer = QueueDrainer(
      store: queueStore,
      client: http,
      submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
      token: { "token" },
      clock: { clock.now() }
    )
    let sink = NetworkNowPlayingSink(
      client: http,
      relayURL: { URL(string: "http://127.0.0.1:47832/1/submit-listens")! },
      token: { "token" },
      version: "0.1.0",
      clock: { clock.now() }
    )
    let coordinator = PodcastsCoordinator(
      reader: reader,
      watermarkStore: watermarkStore,
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: statusStore
    )
    return Harness(
      coordinator: coordinator,
      queueStore: queueStore,
      watermarkStore: watermarkStore,
      statusStore: statusStore,
      http: http,
      clock: clock
    )
  }

  @MainActor
  func testAccessDeniedRecoversAutomaticallyAndRecordsSkippedRows() throws {
    let dir = try makeTempDir()
    let reader = FakePodcastsReader(
      statResult: .failure(DatabaseAccessError.permissionDenied),
      readResult: .success(EpisodeReadResult(episodes: [], skippedRows: 0))
    )
    let harness = makeHarness(reader: reader, dir: dir)

    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    harness.coordinator.tick(now: startTime)
    let deniedStatus = try harness.statusStore.read()
    XCTAssertEqual(deniedStatus.accessState, .denied)
    XCTAssertFalse(deniedStatus.dbFound)
    XCTAssertTrue(deniedStatus.running)
    XCTAssertEqual(harness.coordinator.recommendedPollInterval, 15.0)

    // Full Disk Access is granted: reader recovers on next tick.
    reader.statResult = .success(makeSignature(walSize: 1024))
    let initialRow = makeEpisode(
      playhead: 0,
      lastDatePlayedUnix: startTime.timeIntervalSince1970 - 60
    )
    reader.readResult = .success(
      EpisodeReadResult(episodes: [initialRow], skippedRows: 2)
    )
    let recoveredTime = startTime.addingTimeInterval(15)
    harness.coordinator.tick(now: recoveredTime)
    let recoveredStatus = try harness.statusStore.read()
    XCTAssertEqual(recoveredStatus.accessState, .accessible)
    XCTAssertTrue(recoveredStatus.dbFound)
    XCTAssertEqual(recoveredStatus.skippedRows, 2)
    XCTAssertNil(recoveredStatus.lastError)
    XCTAssertEqual(reader.readCalls, 1)

    // Unchanged signature skips SQLite read on next tick.
    harness.coordinator.tick(now: recoveredTime.addingTimeInterval(2))
    XCTAssertEqual(reader.readCalls, 1)
  }

  @MainActor
  func testWatermarkNotAdvancedWhenQueueEnqueueFails() throws {
    let dir = try makeTempDir()
    let brokenQueuePath = dir.appendingPathComponent("queue-is-a-file")
    try Data("blocker".utf8).write(to: brokenQueuePath)

    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    let baselineRow = makeEpisode(
      playhead: 0,
      playCount: 0,
      lastDatePlayedUnix: startTime.timeIntervalSince1970 - 600
    )
    let reader = FakePodcastsReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .success(EpisodeReadResult(episodes: [baselineRow], skippedRows: 0))
    )
    let harness = makeHarness(reader: reader, dir: dir, queueDir: brokenQueuePath)

    // Tick 1 writes baseline watermark (no listens queued, so succeeds).
    harness.coordinator.tick(now: startTime)
    let baseline = try XCTUnwrap(try harness.watermarkStore.load())
    XCTAssertEqual(baseline.episodes["ep-1"]?.playCount, 0)

    // Tick 2 has a synced completion jump -> queue write fails -> watermark stays at playCount 0.
    reader.statResult = .success(makeSignature(walSize: 2048))
    let completedRow = makeEpisode(
      playhead: 0,
      playCount: 1,
      playState: 0,
      lastDatePlayedUnix: startTime.timeIntervalSince1970 - 300
    )
    reader.readResult = .success(EpisodeReadResult(episodes: [completedRow], skippedRows: 0))
    harness.coordinator.tick(now: startTime.addingTimeInterval(2))

    let afterFailure = try XCTUnwrap(try harness.watermarkStore.load())
    XCTAssertEqual(afterFailure.episodes["ep-1"]?.playCount, 0)
    let status = harness.coordinator.currentStatus(now: startTime.addingTimeInterval(2))
    XCTAssertNotNil(status.lastError)
  }

  @MainActor
  func testTransientStoreErrorClearsAfterDrainQueueRecovers() async throws {
    let dir = try makeTempDir()
    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    let reader = FakePodcastsReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .success(EpisodeReadResult(episodes: [], skippedRows: 0))
    )
    let harness = makeHarness(reader: reader, dir: dir, initialDate: startTime)
    harness.coordinator.tick(now: startTime)

    let play = ClosedPlay(
      episode: makeEpisode(playhead: 60, lastDatePlayedUnix: startTime.timeIntervalSince1970),
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: Int(startTime.timeIntervalSince1970),
      durationPlayedMs: 60_000,
      isLive: true
    )
    _ = try harness.queueStore.enqueue(play, version: "0.1.0")

    harness.http.nextResult = .response(status: 503, body: Data())
    let failedOutcome = await harness.coordinator.drainQueue(now: startTime)
    XCTAssertEqual(failedOutcome, .stopped(error: "store unavailable"))
    XCTAssertEqual(harness.coordinator.currentStatus(now: startTime).lastError, "store unavailable")

    let recoveredTime = startTime.addingTimeInterval(10)
    harness.clock.set(recoveredTime)
    harness.http.nextResult = .response(status: 200, body: Data())
    let recoveredOutcome = await harness.coordinator.drainQueue(now: recoveredTime)
    XCTAssertEqual(recoveredOutcome, .drained)
    XCTAssertNil(harness.coordinator.currentStatus(now: recoveredTime).lastError)
    XCTAssertNil(try harness.statusStore.read().lastError)
  }

  @MainActor
  func testCheckTimersRollsBackEngineWhenQueueWriteFailsAndRetriesCleanly() throws {
    let dir = try makeTempDir()
    let queueDir = dir.appendingPathComponent("queue")
    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    let reader = FakePodcastsReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .success(EpisodeReadResult(episodes: [], skippedRows: 0))
    )
    let harness = makeHarness(reader: reader, dir: dir, queueDir: queueDir, initialDate: startTime)
    harness.coordinator.tick(now: startTime)

    // Start live playback at t+10s.
    let liveTime = startTime.addingTimeInterval(10)
    reader.statResult = .success(makeSignature(walSize: 2048))
    let playingRow = makeEpisode(playhead: 10, lastDatePlayedUnix: liveTime.timeIntervalSince1970)
    reader.readResult = .success(EpisodeReadResult(episodes: [playingRow], skippedRows: 0))
    harness.coordinator.tick(now: liveTime)

    // Block queueDir with a regular file before the 30-min checkTimers flush (unchanged signature).
    try? FileManager.default.removeItem(at: queueDir)
    try Data("blocker".utf8).write(to: queueDir)
    let pauseFlushTime = liveTime.addingTimeInterval(1800)
    harness.coordinator.tick(now: pauseFlushTime)
    XCTAssertEqual(
      harness.coordinator.currentStatus(now: pauseFlushTime).lastError,
      "queue write failed"
    )
    XCTAssertEqual(try harness.watermarkStore.load()?.episodes["ep-1"]?.nextPiece, 1)

    // Restore queueDir and retry: rolled-back activeSession flushes and clears persistenceError.
    try FileManager.default.removeItem(at: queueDir)
    try FileManager.default.createDirectory(
      at: queueDir,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: 0o700]
    )
    let retryTime = pauseFlushTime.addingTimeInterval(2)
    XCTAssertTrue(harness.coordinator.tick(now: retryTime))
    XCTAssertEqual(try harness.queueStore.queueDepth(), 1)
    XCTAssertEqual(try harness.watermarkStore.load()?.episodes["ep-1"]?.nextPiece, 2)
    XCTAssertNil(harness.coordinator.currentStatus(now: retryTime).lastError)

    // Subsequent unchanged tick with no new closed plays returns false.
    XCTAssertFalse(harness.coordinator.tick(now: retryTime.addingTimeInterval(2)))
  }

  @MainActor
  func testTickReturnValueReflectsEnqueuedListens() throws {
    let dir = try makeTempDir()
    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    let baselineRow = makeEpisode(
      playhead: 0,
      playCount: 0,
      lastDatePlayedUnix: startTime.timeIntervalSince1970 - 600
    )
    let reader = FakePodcastsReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .success(EpisodeReadResult(episodes: [baselineRow], skippedRows: 0))
    )
    let harness = makeHarness(reader: reader, dir: dir, initialDate: startTime)

    // Baseline tick enqueues nothing -> false.
    XCTAssertFalse(harness.coordinator.tick(now: startTime))

    // Synced completion jump enqueues a closed listen -> true.
    reader.statResult = .success(makeSignature(walSize: 2048))
    let completedRow = makeEpisode(
      playhead: 0,
      playCount: 1,
      playState: 0,
      lastDatePlayedUnix: startTime.timeIntervalSince1970 - 300
    )
    reader.readResult = .success(EpisodeReadResult(episodes: [completedRow], skippedRows: 0))
    XCTAssertTrue(harness.coordinator.tick(now: startTime.addingTimeInterval(2)))
    XCTAssertEqual(try harness.queueStore.queueDepth(), 1)
  }
}
