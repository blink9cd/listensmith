import Foundation
import XCTest

@testable import PodcastsCore

private final class FakeWidgetReader: WidgetNowPlayingReading, @unchecked Sendable {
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

private final class FakeDBReader: PodcastsDatabaseReading, @unchecked Sendable {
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

private final class RecordingHTTPClient: HTTPClient, @unchecked Sendable {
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

private func makeWidgetInfo(
  isPlaying: Bool = false,
  adamId: String? = "1000808332992",
  duration: Double? = 1800.0,
  timeRemaining: Double? = 1765.0,
  updatedAtUnix: Double = 100.0
) -> WidgetNowPlayingInfo {
  WidgetNowPlayingInfo(
    isPlaying: isPlaying,
    adamId: adamId,
    duration: duration,
    timeRemaining: timeRemaining,
    updatedAtUnix: updatedAtUnix
  )
}

private func makeWidgetTestEpisode(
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

final class WidgetNowPlayingReaderTests: XCTestCase {
  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-widget-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func writePlist(
    _ object: Any,
    format: PropertyListSerialization.PropertyListFormat,
    to url: URL
  ) throws {
    try FileManager.default.createDirectory(
      at: url.deletingLastPathComponent(),
      withIntermediateDirectories: true
    )
    let data = try PropertyListSerialization.data(
      fromPropertyList: object,
      format: format,
      options: 0
    )
    try data.write(to: url)
  }

  func testPositionSecondsComputesClampsAndHandlesInvalidInputs() {
    XCTAssertEqual(makeWidgetInfo(duration: 1000.0, timeRemaining: 250.0).positionSeconds, 750.0)
    XCTAssertEqual(makeWidgetInfo(duration: 100.0, timeRemaining: 150.0).positionSeconds, 0.0)
    XCTAssertEqual(makeWidgetInfo(duration: 100.0, timeRemaining: -10.0).positionSeconds, 100.0)
    XCTAssertNil(makeWidgetInfo(duration: nil, timeRemaining: 10.0).positionSeconds)
    XCTAssertNil(makeWidgetInfo(duration: 100.0, timeRemaining: nil).positionSeconds)
    XCTAssertNil(makeWidgetInfo(duration: 0.0, timeRemaining: 0.0).positionSeconds)
    XCTAssertNil(makeWidgetInfo(duration: .nan, timeRemaining: 10.0).positionSeconds)
    XCTAssertNil(makeWidgetInfo(duration: 100.0, timeRemaining: .infinity).positionSeconds)
  }

  func testPlistReaderDecodesBinaryAndXMLPlists() throws {
    let dir = try makeTempDir()
    let json =
      #"{"isPlaying":false,"currentEpisodeID":{"adamId":"1000806829907"},"#
      + #""duration":4023.2,"showPlayerArtworkUntilDate":820013623.08,"timeRemaining":840.8}"#
    let jsonData = Data(json.utf8)

    let binaryURL = dir.appendingPathComponent("binary.plist")
    try writePlist(["widgetNowPlayingInfo": jsonData], format: .binary, to: binaryURL)
    let binaryInfo = try XCTUnwrap(
      PlistWidgetNowPlayingReader(plistURL: binaryURL).readNowPlaying()
    )
    XCTAssertFalse(binaryInfo.isPlaying)
    XCTAssertEqual(binaryInfo.adamId, "1000806829907")
    XCTAssertEqual(binaryInfo.duration ?? 0, 4023.2, accuracy: 0.01)
    XCTAssertEqual(binaryInfo.timeRemaining ?? 0, 840.8, accuracy: 0.01)
    XCTAssertGreaterThan(binaryInfo.updatedAtUnix, 0)

    let containerURL = dir.appendingPathComponent("container", isDirectory: true)
    let xmlReader = PlistWidgetNowPlayingReader(containerURL: containerURL)
    try writePlist(["widgetNowPlayingInfo": jsonData], format: .xml, to: xmlReader.plistURL)
    let xmlInfo = try XCTUnwrap(xmlReader.readNowPlaying())
    XCTAssertEqual(xmlInfo.adamId, "1000806829907")
    XCTAssertFalse(xmlInfo.isPlaying)
  }

  func testPlistReaderReturnsNilForMissingAndMalformedInputs() throws {
    let dir = try makeTempDir()

    let missingURL = dir.appendingPathComponent("missing.plist")
    XCTAssertNil(PlistWidgetNowPlayingReader(plistURL: missingURL).readNowPlaying())

    let garbageURL = dir.appendingPathComponent("garbage.plist")
    try Data("not a plist".utf8).write(to: garbageURL)
    XCTAssertNil(PlistWidgetNowPlayingReader(plistURL: garbageURL).readNowPlaying())

    let arrayURL = dir.appendingPathComponent("array.plist")
    try writePlist(["not", "a", "dict"], format: .xml, to: arrayURL)
    XCTAssertNil(PlistWidgetNowPlayingReader(plistURL: arrayURL).readNowPlaying())

    let missingKeyURL = dir.appendingPathComponent("missing-key.plist")
    try writePlist(["otherKey": "value"], format: .binary, to: missingKeyURL)
    XCTAssertNil(PlistWidgetNowPlayingReader(plistURL: missingKeyURL).readNowPlaying())

    let badJSONURL = dir.appendingPathComponent("bad-json.plist")
    try writePlist(["widgetNowPlayingInfo": Data("{bad".utf8)], format: .binary, to: badJSONURL)
    XCTAssertNil(PlistWidgetNowPlayingReader(plistURL: badJSONURL).readNowPlaying())
  }
}

final class WidgetNowPlayingEngineTests: XCTestCase {
  @MainActor
  private struct CoordinatorHarness {
    let coordinator: PodcastsCoordinator
    let dbReader: FakeDBReader
    let widgetReader: FakeWidgetReader
    let sink: NetworkNowPlayingSink
    let http: RecordingHTTPClient
  }

  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-widget-eng-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func makeActiveEngine(
    storeTrackId: Int64? = 1_000_808_332_992,
    playhead: Double = 30.0,
    at baseTime: Date = Date(timeIntervalSince1970: 1_750_000_000)
  ) -> (Engine, Date) {
    var engine = Engine(playIdGenerator: { "11111111-2222-4333-8444-555555555555" })
    _ = engine.processSnapshot([], at: baseTime)
    let tickTime = baseTime.addingTimeInterval(10)
    let row = makeWidgetTestEpisode(
      storeTrackId: storeTrackId,
      playhead: playhead,
      lastDatePlayedUnix: tickTime.timeIntervalSince1970
    )
    let out = engine.processSnapshot([row], at: tickTime)
    XCTAssertEqual(out.nowPlaying?.state, .playing)
    return (engine, tickTime)
  }

  @MainActor
  private func makeHarness(dir: URL) -> CoordinatorHarness {
    let sig1 = FileSignature(
      mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
      walFile: FileStat(size: 100, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
    )
    let dbReader = FakeDBReader(signature: sig1, episodes: [])
    let widgetReader = FakeWidgetReader(nil)
    let http = RecordingHTTPClient()
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue", isDirectory: true),
      refusedDir: dir.appendingPathComponent("refused", isDirectory: true)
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
      watermarkStore: WatermarkStore(
        watermarkFile: dir.appendingPathComponent("state/watermark.json")),
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: StatusStore(statusFile: dir.appendingPathComponent("state/status.json")),
      widgetReader: widgetReader
    )
    return CoordinatorHarness(
      coordinator: coordinator,
      dbReader: dbReader,
      widgetReader: widgetReader,
      sink: sink,
      http: http
    )
  }

  func testEngineAppliesInstantPauseWithWidgetPositionAndFallback() {
    var (engine, tickTime) = makeActiveEngine(playhead: 30.0)
    let pauseTime = tickTime.addingTimeInterval(3)
    let info = makeWidgetInfo(
      timeRemaining: 1765.0,
      updatedAtUnix: pauseTime.timeIntervalSince1970 - 0.5
    )

    let out = engine.applyWidgetNowPlaying(info, at: pauseTime)
    XCTAssertEqual(out.nowPlaying?.state, .paused)
    XCTAssertEqual(out.nowPlaying?.positionSeconds, 35.0)
    XCTAssertEqual(out.nowPlaying?.measuredAt, pauseTime.timeIntervalSince1970 - 0.5)
    XCTAssertTrue(out.closedPlays.isEmpty)
    XCTAssertFalse(out.watermarkChanged)
    XCTAssertEqual(engine.activeSession?.pausedNotified, true)
    XCTAssertEqual(engine.activeSession?.lastPlayheadSeconds, 35.0)
    XCTAssertNil(engine.applyWidgetNowPlaying(info, at: pauseTime.addingTimeInterval(1)).nowPlaying)

    var (engine2, tickTime2) = makeActiveEngine(playhead: 30.0)
    let outOfRange = makeWidgetInfo(
      timeRemaining: 1500.0,
      updatedAtUnix: tickTime2.timeIntervalSince1970 + 2.0
    )
    let fallbackOut = engine2.applyWidgetNowPlaying(outOfRange, at: tickTime2.addingTimeInterval(1))
    XCTAssertEqual(fallbackOut.nowPlaying?.state, .paused)
    XCTAssertEqual(fallbackOut.nowPlaying?.positionSeconds, 30.0)
    XCTAssertEqual(
      fallbackOut.nowPlaying?.measuredAt,
      tickTime2.addingTimeInterval(1).timeIntervalSince1970
    )

    var (engine3, tickTime3) = makeActiveEngine(playhead: 30.0)
    let noPos = makeWidgetInfo(
      duration: nil,
      timeRemaining: nil,
      updatedAtUnix: tickTime3.timeIntervalSince1970
    )
    XCTAssertEqual(
      engine3.applyWidgetNowPlaying(noPos, at: tickTime3.addingTimeInterval(1)).nowPlaying?
        .positionSeconds,
      30.0
    )
  }

  func testEngineIgnoresPlayingMismatchedStaleAndIdleWidgetInfo() {
    let now = Date(timeIntervalSince1970: 1_750_000_012)
    let pausedInfo = makeWidgetInfo(timeRemaining: 1768.0, updatedAtUnix: now.timeIntervalSince1970)

    var idleEngine = Engine()
    XCTAssertNil(idleEngine.applyWidgetNowPlaying(pausedInfo, at: now).nowPlaying)

    var (engine, tickTime) = makeActiveEngine(playhead: 30.0)
    let playingInfo = makeWidgetInfo(isPlaying: true, updatedAtUnix: now.timeIntervalSince1970)
    XCTAssertNil(engine.applyWidgetNowPlaying(playingInfo, at: now).nowPlaying)

    let wrongEpisode = makeWidgetInfo(
      adamId: "9999999999999",
      updatedAtUnix: now.timeIntervalSince1970
    )
    XCTAssertNil(engine.applyWidgetNowPlaying(wrongEpisode, at: now).nowPlaying)
    let nilAdam = makeWidgetInfo(adamId: nil, updatedAtUnix: now.timeIntervalSince1970)
    XCTAssertNil(engine.applyWidgetNowPlaying(nilAdam, at: now).nowPlaying)
    var (nilTrackEngine, _) = makeActiveEngine(storeTrackId: nil, playhead: 30.0)
    XCTAssertNil(nilTrackEngine.applyWidgetNowPlaying(pausedInfo, at: now).nowPlaying)

    let staleInfo = makeWidgetInfo(updatedAtUnix: tickTime.timeIntervalSince1970 - 2.0)
    XCTAssertNil(engine.applyWidgetNowPlaying(staleInfo, at: now).nowPlaying)
    XCTAssertEqual(engine.activeSession?.pausedNotified, false)
  }

  @MainActor
  func testCoordinatorEmitsInstantPauseOnUnchangedTickAndSkipsReadsWhenIdleOrPaused() async throws {
    let harness = makeHarness(dir: try makeTempDir())
    let baseTime = Date(timeIntervalSince1970: 1_750_000_000)

    // Tick 1: baseline (idle) -> must NOT read widget plist.
    harness.coordinator.tick(now: baseTime)
    XCTAssertEqual(harness.widgetReader.readCalls, 0)

    // Tick 2: live playback starts; widget still reports playing.
    let playTime = baseTime.addingTimeInterval(10)
    harness.dbReader.signature = FileSignature(
      mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_010, mtimeNanoseconds: 0),
      walFile: FileStat(size: 200, mtimeSeconds: 1_750_000_010, mtimeNanoseconds: 0)
    )
    harness.dbReader.episodes = [
      makeWidgetTestEpisode(playhead: 30.0, lastDatePlayedUnix: playTime.timeIntervalSince1970)
    ]
    harness.widgetReader.nextInfo = makeWidgetInfo(
      isPlaying: true,
      timeRemaining: 1770.0,
      updatedAtUnix: playTime.timeIntervalSince1970
    )
    harness.coordinator.tick(now: playTime)
    await harness.sink.waitUntilIdle()
    XCTAssertEqual(harness.widgetReader.readCalls, 1)

    // Tick 3: unchanged DB signature, 2s later, widget reports paused -> instant .paused.
    let pauseTime = playTime.addingTimeInterval(2)
    harness.widgetReader.nextInfo = makeWidgetInfo(
      isPlaying: false,
      timeRemaining: 1767.5,
      updatedAtUnix: pauseTime.timeIntervalSince1970
    )
    harness.coordinator.tick(now: pauseTime)
    await harness.sink.waitUntilIdle()
    XCTAssertEqual(harness.widgetReader.readCalls, 2)

    // Tick 4: already paused -> must NOT read widget plist again.
    harness.coordinator.tick(now: pauseTime.addingTimeInterval(2))
    XCTAssertEqual(harness.widgetReader.readCalls, 2)

    XCTAssertEqual(harness.http.requests.count, 2)
    let pausedReq = try XCTUnwrap(harness.http.requests.last)
    let pausedBody = try XCTUnwrap(
      JSONSerialization.jsonObject(with: pausedReq.body) as? [String: Any]
    )
    let payload = try XCTUnwrap((pausedBody["payload"] as? [[String: Any]])?.first)
    let trackMeta = try XCTUnwrap(payload["track_metadata"] as? [String: Any])
    let additional = try XCTUnwrap(trackMeta["additional_info"] as? [String: Any])
    XCTAssertEqual(additional["ls_state"] as? String, "paused")
    XCTAssertEqual(additional["ls_position_seconds"] as? Double ?? -1, 32.5, accuracy: 0.01)
  }
}
