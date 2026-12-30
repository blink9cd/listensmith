import Foundation
import XCTest

@testable import PodcastsCore

private final class PausedSeekFakeWidgetReader: WidgetNowPlayingReading, @unchecked Sendable {
  private let lock = NSLock()
  var nextInfo: WidgetNowPlayingInfo?
  private(set) var readCalls = 0

  init(_ initial: WidgetNowPlayingInfo? = nil) {
    self.nextInfo = initial
  }

  func readNowPlaying() -> WidgetNowPlayingInfo? {
    lock.withLock {
      readCalls += 1
      return nextInfo
    }
  }
}

private final class PausedSeekFakeDBReader: PodcastsDatabaseReading, @unchecked Sendable {
  private let lock = NSLock()
  var signature: FileSignature
  var episodes: [EpisodeRow]

  init(signature: FileSignature, episodes: [EpisodeRow]) {
    self.signature = signature
    self.episodes = episodes
  }

  func statSignature() throws -> FileSignature {
    lock.withLock { signature }
  }

  func readPlayedEpisodes() throws -> [EpisodeRow] {
    lock.withLock { episodes }
  }

  func readPlayedEpisodesWithDiagnostics() throws -> EpisodeReadResult {
    lock.withLock { EpisodeReadResult(episodes: episodes, skippedRows: 0) }
  }
}

private final class PausedSeekRecordingHTTPClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private(set) var requests: [(url: URL, body: Data)] = []

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      requests.append((url, body))
      return .response(status: 200, body: Data())
    }
  }
}

private func makePausedSeekEpisode(
  uuid: String = "ep-1",
  storeTrackId: Int64? = 1_000_808_332_992,
  playhead: Double = 30.0,
  lastDatePlayedUnix: Double = 1_750_000_010.0
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: storeTrackId,
    guid: "guid-\(uuid)",
    episodeTitle: "Episode 1",
    showTitle: "Test Show",
    author: "Host",
    durationSeconds: 1800.0,
    playheadSeconds: playhead,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: lastDatePlayedUnix
  )
}

private func makePausedWidgetInfo(
  isPlaying: Bool = false,
  adamId: String? = "1000808332992",
  updatedAtUnix: Double
) -> WidgetNowPlayingInfo {
  WidgetNowPlayingInfo(
    isPlaying: isPlaying,
    adamId: adamId,
    duration: 1800.0,
    timeRemaining: 1750.0,
    updatedAtUnix: updatedAtUnix
  )
}

final class PausedSeekTests: XCTestCase {
  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-paused-seek-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  func testIdlePausedSeekUpdatesWatermarkWithoutStartingSessionOrEmittingNowPlaying() {
    let baseUnix = 1_750_000_000.0
    let savedEntry = EpisodeWatermark(
      playCount: 0,
      playheadSeconds: 30.0,
      lastDatePlayedUnix: baseUnix,
      playId: "saved-play-id",
      nextPiece: 3
    )
    let savedWatermark = WatermarkState(episodes: ["ep-1": savedEntry])
    var engine = Engine(
      watermark: savedWatermark,
      playIdGenerator: { "new-play-id" }
    )

    let seekTime = Date(timeIntervalSince1970: baseUnix + 5.0)
    let row = makePausedSeekEpisode(
      playhead: 45.0,
      lastDatePlayedUnix: seekTime.timeIntervalSince1970
    )
    let pausedWidget = makePausedWidgetInfo(
      isPlaying: false,
      updatedAtUnix: seekTime.timeIntervalSince1970
    )

    let out = engine.processSnapshot([row], at: seekTime, widgetInfo: pausedWidget)
    XCTAssertNil(out.nowPlaying)
    XCTAssertTrue(out.closedPlays.isEmpty)
    XCTAssertTrue(out.watermarkChanged)
    XCTAssertNil(engine.activeSession)

    let entry = engine.watermark?.episodes["ep-1"]
    XCTAssertEqual(entry?.playheadSeconds, 45.0)
    XCTAssertEqual(entry?.lastDatePlayedUnix, seekTime.timeIntervalSince1970)
    XCTAssertEqual(entry?.playCount, 0)
    XCTAssertEqual(entry?.playId, "saved-play-id")
    XCTAssertEqual(entry?.nextPiece, 3)
  }

  func testIdleLiveStartProceedsForNilStoreTrackIdAndStaleWidget() {
    let seekTime = Date(timeIntervalSince1970: 1_750_000_005.0)
    let pausedWidget = makePausedWidgetInfo(
      isPlaying: false,
      updatedAtUnix: seekTime.timeIntervalSince1970
    )

    // When storeTrackId is nil, widgetMatchesEpisode returns false so live start proceeds.
    var nilTrackEngine = Engine(watermark: WatermarkState(episodes: [:]))
    let nilTrackRow = makePausedSeekEpisode(
      uuid: "ep-nil",
      storeTrackId: nil,
      playhead: 12.0,
      lastDatePlayedUnix: seekTime.timeIntervalSince1970
    )
    let nilTrackOut = nilTrackEngine.processSnapshot(
      [nilTrackRow],
      at: seekTime,
      widgetInfo: pausedWidget
    )
    XCTAssertEqual(nilTrackOut.nowPlaying?.state, .playing)
    XCTAssertEqual(nilTrackEngine.activeSession?.episodeUUID, "ep-nil")

    // When widget paused info is stale (>5s older than lastDatePlayedUnix), live start proceeds.
    var staleWidgetEngine = Engine(watermark: WatermarkState(episodes: [:]))
    let row = makePausedSeekEpisode(
      playhead: 45.0,
      lastDatePlayedUnix: seekTime.timeIntervalSince1970
    )
    let stalePausedWidget = makePausedWidgetInfo(
      isPlaying: false,
      updatedAtUnix: seekTime.timeIntervalSince1970 - 6.0
    )
    let staleOut = staleWidgetEngine.processSnapshot(
      [row],
      at: seekTime,
      widgetInfo: stalePausedWidget
    )
    XCTAssertEqual(staleOut.nowPlaying?.state, .playing)
    XCTAssertEqual(staleWidgetEngine.activeSession?.episodeUUID, "ep-1")
  }

  func testIdleLiveStartProceedsWhenWidgetAdamIdMismatchesEpisode() {
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    var engine = Engine(playIdGenerator: { "11111111-2222-4333-8444-555555555555" })
    _ = engine.processSnapshot([], at: baseTime)

    let playTime = baseTime.addingTimeInterval(5)
    let row = makePausedSeekEpisode(
      storeTrackId: 1_000_808_332_992,
      playhead: 20.0,
      lastDatePlayedUnix: playTime.timeIntervalSince1970
    )
    let otherEpisodeWidget = makePausedWidgetInfo(
      isPlaying: false,
      adamId: "9999999999999",
      updatedAtUnix: playTime.timeIntervalSince1970
    )

    let out = engine.processSnapshot([row], at: playTime, widgetInfo: otherEpisodeWidget)
    XCTAssertEqual(out.nowPlaying?.state, .playing)
    XCTAssertEqual(out.nowPlaying?.positionSeconds, 20.0)
    XCTAssertEqual(engine.activeSession?.episodeUUID, "ep-1")
  }

  private func makePlayingEngine(at baseTime: Date) -> (Engine, Date) {
    var engine = Engine(playIdGenerator: { "11111111-2222-4333-8444-555555555555" })
    _ = engine.processSnapshot([], at: baseTime)
    let playTime = baseTime.addingTimeInterval(10)
    let startRow = makePausedSeekEpisode(
      playhead: 30.0,
      lastDatePlayedUnix: playTime.timeIntervalSince1970
    )
    let playingWidget = makePausedWidgetInfo(
      isPlaying: true,
      updatedAtUnix: playTime.timeIntervalSince1970
    )
    let startOut = engine.processSnapshot([startRow], at: playTime, widgetInfo: playingWidget)
    XCTAssertEqual(startOut.nowPlaying?.state, .playing)
    XCTAssertEqual(engine.activeSession?.pausedNotified, false)
    return (engine, playTime)
  }

  func testActiveSessionPausedTickEmitsPausedDirectlyThenSilentOnSubsequentPausedSeek() {
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    var (engine, playTime) = makePlayingEngine(at: baseTime)

    // Case B1: WAL tick arrives while widget reports fresh paused state -> emit .paused directly.
    let pauseTime = playTime.addingTimeInterval(4)
    let pausedRow = makePausedSeekEpisode(
      playhead: 34.0, lastDatePlayedUnix: pauseTime.timeIntervalSince1970)
    let pauseWidget = makePausedWidgetInfo(
      isPlaying: false, updatedAtUnix: pauseTime.timeIntervalSince1970 - 0.5)
    let pauseOut = engine.processSnapshot([pausedRow], at: pauseTime, widgetInfo: pauseWidget)
    XCTAssertEqual(pauseOut.nowPlaying?.state, .paused)
    XCTAssertEqual(pauseOut.nowPlaying?.positionSeconds, 34.0)
    XCTAssertEqual(pauseOut.nowPlaying?.measuredAt, pauseTime.timeIntervalSince1970)
    XCTAssertTrue(pauseOut.closedPlays.isEmpty)
    XCTAssertTrue(pauseOut.watermarkChanged)
    XCTAssertEqual(engine.activeSession?.pausedNotified, true)
    XCTAssertEqual(engine.activeSession?.lastPlayheadSeconds, 34.0)
    XCTAssertEqual(engine.activeSession?.lastTickAt, playTime)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.playheadSeconds, 34.0)

    // Case B2: already-paused active session receives another WAL tick (paused seek) -> silent.
    let seekTime = pauseTime.addingTimeInterval(4)
    let seekRow = makePausedSeekEpisode(
      playhead: 120.0, lastDatePlayedUnix: seekTime.timeIntervalSince1970)
    let seekWidget = makePausedWidgetInfo(
      isPlaying: false, updatedAtUnix: seekTime.timeIntervalSince1970)
    let seekOut = engine.processSnapshot([seekRow], at: seekTime, widgetInfo: seekWidget)
    XCTAssertNil(seekOut.nowPlaying)
    XCTAssertTrue(seekOut.closedPlays.isEmpty)
    XCTAssertTrue(seekOut.watermarkChanged)
    XCTAssertEqual(engine.activeSession?.pausedNotified, true)
    XCTAssertEqual(engine.activeSession?.lastPlayheadSeconds, 120.0)
    XCTAssertEqual(engine.activeSession?.lastTickAt, playTime)
    XCTAssertEqual(engine.watermark?.episodes["ep-1"]?.playheadSeconds, 120.0)

    // Resuming playback with widget isPlaying == true emits .playing again.
    let resumeTime = seekTime.addingTimeInterval(4)
    let resumeRow = makePausedSeekEpisode(
      playhead: 124.0, lastDatePlayedUnix: resumeTime.timeIntervalSince1970)
    let resumeWidget = makePausedWidgetInfo(
      isPlaying: true, updatedAtUnix: resumeTime.timeIntervalSince1970)
    let resumeOut = engine.processSnapshot([resumeRow], at: resumeTime, widgetInfo: resumeWidget)
    XCTAssertEqual(resumeOut.nowPlaying?.state, .playing)
    XCTAssertEqual(resumeOut.nowPlaying?.positionSeconds, 124.0)
    XCTAssertEqual(engine.activeSession?.pausedNotified, false)
  }

  @MainActor
  private struct PausedSeekHarness {
    let coordinator: PodcastsCoordinator
    let dbReader: PausedSeekFakeDBReader
    let widgetReader: PausedSeekFakeWidgetReader
    let watermarkStore: WatermarkStore
    let sink: NetworkNowPlayingSink
    let http: PausedSeekRecordingHTTPClient
  }

  @MainActor
  private func makeHarness(dir: URL, initialRow: EpisodeRow) -> PausedSeekHarness {
    let dbReader = PausedSeekFakeDBReader(
      signature: FileSignature(
        mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
        walFile: FileStat(size: 100, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
      ),
      episodes: [initialRow]
    )
    let widgetReader = PausedSeekFakeWidgetReader(nil)
    let http = PausedSeekRecordingHTTPClient()
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue", isDirectory: true),
      refusedDir: dir.appendingPathComponent("refused", isDirectory: true)
    )
    let watermarkStore = WatermarkStore(
      watermarkFile: dir.appendingPathComponent("state/watermark.json")
    )
    let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!
    let storeURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
    let sink = NetworkNowPlayingSink(
      client: http,
      relayURL: { relayURL },
      token: { "test-token" },
      version: "0.1.0",
      deviceIdentity: { DeviceIdentity() }
    )
    let drainer = QueueDrainer(
      store: queueStore,
      client: http,
      submitURL: { storeURL },
      token: { "test-token" }
    )
    let coordinator = PodcastsCoordinator(
      reader: dbReader,
      watermarkStore: watermarkStore,
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: StatusStore(statusFile: dir.appendingPathComponent("state/status.json")),
      widgetReader: widgetReader
    )
    return PausedSeekHarness(
      coordinator: coordinator,
      dbReader: dbReader,
      widgetReader: widgetReader,
      watermarkStore: watermarkStore,
      sink: sink,
      http: http
    )
  }

  @MainActor
  func testCoordinatorSuppressesIdlePausedSeekEndToEnd() async throws {
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)
    let initialRow = makePausedSeekEpisode(
      playhead: 30.0,
      lastDatePlayedUnix: baseTime.timeIntervalSince1970 - 60.0
    )
    let harness = makeHarness(dir: try makeTempDir(), initialRow: initialRow)

    // Tick 1: capture baseline (no widget read, no HTTP requests).
    harness.coordinator.tick(now: baseTime)
    XCTAssertEqual(harness.widgetReader.readCalls, 0)
    XCTAssertTrue(harness.http.requests.isEmpty)

    // Tick 2: user scrubs while paused -> WAL changes, widget says paused -> NO playing_now.
    let seekTime = baseTime.addingTimeInterval(6)
    harness.dbReader.signature = FileSignature(
      mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_006, mtimeNanoseconds: 0),
      walFile: FileStat(size: 200, mtimeSeconds: 1_750_000_006, mtimeNanoseconds: 0)
    )
    harness.dbReader.episodes = [
      makePausedSeekEpisode(playhead: 42.0, lastDatePlayedUnix: seekTime.timeIntervalSince1970)
    ]
    harness.widgetReader.nextInfo = makePausedWidgetInfo(
      isPlaying: false,
      updatedAtUnix: seekTime.timeIntervalSince1970
    )
    harness.coordinator.tick(now: seekTime)
    await harness.sink.waitUntilIdle()

    XCTAssertEqual(harness.widgetReader.readCalls, 1)
    XCTAssertTrue(harness.http.requests.isEmpty)
    let persisted = try harness.watermarkStore.load()
    XCTAssertEqual(persisted?.episodes["ep-1"]?.playheadSeconds, 42.0)
  }
}
