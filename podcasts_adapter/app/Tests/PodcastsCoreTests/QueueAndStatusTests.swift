import Foundation
import XCTest

@testable import PodcastsCore

private struct RecordedRequest: Sendable {
  let url: URL
  let headers: [String: String]
  let body: Data
  let timeout: TimeInterval
}

private final class StubHTTPClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private var results: [HTTPResult]
  private(set) var requests: [RecordedRequest] = []

  init(results: [HTTPResult]) {
    self.results = results
  }

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      requests.append(RecordedRequest(url: url, headers: headers, body: body, timeout: timeout))
      if results.isEmpty {
        return .response(status: 200, body: Data())
      }
      return results.removeFirst()
    }
  }
}

final class QueueAndStatusTests: XCTestCase {
  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-core-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func makePlay(
    playId: String = "11111111-2222-4333-8444-555555555555",
    piece: Int = 1,
    listenedAt: Int = 1_750_000_100
  ) -> ClosedPlay {
    let episode = EpisodeRow(
      uuid: "ep-1",
      storeTrackId: 1_000_808_332_992,
      guid: "guid-1",
      episodeTitle: "Episode 1",
      showTitle: "Show 1",
      author: "Author 1",
      durationSeconds: 1800,
      playheadSeconds: 60,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: Double(listenedAt),
      episodeArtworkTemplate: nil,
      podcastImageUrl: nil
    )
    return ClosedPlay(
      episode: episode,
      playId: playId,
      piece: piece,
      listenedAt: listenedAt,
      durationPlayedMs: 60_000,
      isLive: true
    )
  }

  func testWatermarkStoreRoundTripAndMissingReturnsNil() throws {
    let dir = try makeTempDir()
    let store = WatermarkStore(watermarkFile: dir.appendingPathComponent("state/watermark.json"))
    XCTAssertNil(try store.load())

    let entry = EpisodeWatermark(
      playCount: 1,
      playheadSeconds: 120.5,
      lastDatePlayedUnix: 1_750_000_000,
      playId: "11111111-2222-4333-8444-555555555555",
      nextPiece: 2
    )
    let state = WatermarkState(episodes: ["ep-1": entry])
    try store.save(state)
    let loaded = try store.load()
    XCTAssertEqual(loaded, state)
  }

  func testStatusStoreExactJSONKeysAndRoundTrip() throws {
    let dir = try makeTempDir()
    let file = dir.appendingPathComponent("state/status.json")
    let store = StatusStore(statusFile: file)

    let status = AdapterStatus(
      running: true,
      accessState: .accessible,
      dbFound: true,
      queueDepth: 2,
      refusedCount: 1,
      skippedRows: 3,
      lastStoreOkAt: 1_750_000_100,
      lastRelayOkAt: 1_750_000_105,
      lastError: nil,
      updatedAt: 1_750_000_110
    )
    try store.write(status)

    let rawData = try Data(contentsOf: file)
    let rawDict = try XCTUnwrap(
      JSONSerialization.jsonObject(with: rawData) as? [String: Any]
    )
    let expectedKeys: Set<String> = [
      "running",
      "access_state",
      "db_found",
      "queue_depth",
      "refused_count",
      "skipped_rows",
      "last_store_ok_at",
      "last_relay_ok_at",
      "updated_at",
    ]
    XCTAssertTrue(expectedKeys.isSubset(of: Set(rawDict.keys)))
    XCTAssertEqual(rawDict["access_state"] as? String, "ok")
    XCTAssertEqual(rawDict["db_found"] as? Bool, true)
    XCTAssertEqual(rawDict["skipped_rows"] as? Int, 3)

    let decoded = try store.read()
    XCTAssertEqual(decoded, status)
  }

  func testStoresRefuseSymlinksNonRegularAndOversizedFiles() throws {
    let dir = try makeTempDir()
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )
    let realFile = dir.appendingPathComponent("real.json")
    try Data("{}".utf8).write(to: realFile)
    let linkFile = dir.appendingPathComponent("link.json")
    try FileManager.default.createSymbolicLink(at: linkFile, withDestinationURL: realFile)
    let subDir = dir.appendingPathComponent("subdir", isDirectory: true)
    try FileManager.default.createDirectory(at: subDir, withIntermediateDirectories: true)

    XCTAssertThrowsError(try queueStore.read(linkFile))
    XCTAssertThrowsError(try queueStore.read(subDir))
    XCTAssertThrowsError(try queueStore.read(dir.appendingPathComponent("absent.json")))

    let statusStore = StatusStore(statusFile: linkFile)
    XCTAssertThrowsError(try statusStore.read())
    let bigStatus = dir.appendingPathComponent("big-status.json")
    try Data(repeating: 0x20, count: StatusStore.maxStatusBytes + 1).write(to: bigStatus)
    XCTAssertThrowsError(try StatusStore(statusFile: bigStatus).read())

    let emptyFile = dir.appendingPathComponent("empty.json")
    try Data().write(to: emptyFile)
    XCTAssertEqual(try queueStore.read(emptyFile), Data())

    XCTAssertThrowsError(try WatermarkStore(watermarkFile: linkFile).load())
    XCTAssertThrowsError(try WatermarkStore(watermarkFile: subDir).load())
  }

  @MainActor
  func testQueueStoreAndDrainerHandle200And400RefusalAndBackoff() async throws {
    let dir = try makeTempDir()
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )

    _ = try queueStore.enqueue(makePlay(piece: 1, listenedAt: 1_750_000_100), version: "0.1.0")
    _ = try queueStore.enqueue(makePlay(piece: 2, listenedAt: 1_750_000_200), version: "0.1.0")
    _ = try queueStore.enqueue(makePlay(piece: 3, listenedAt: 1_750_000_300), version: "0.1.0")
    XCTAssertEqual(try queueStore.queueDepth(), 3)

    let client = StubHTTPClient(results: [
      .response(status: 200, body: Data()),
      .response(status: 400, body: Data(#"{"error":"bad payload"}"#.utf8)),
      .response(status: 503, body: Data()),
    ])
    let now = Date(timeIntervalSince1970: 1_750_000_500)
    let drainer = QueueDrainer(
      store: queueStore,
      client: client,
      submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
      token: { "test-token" },
      clock: { now }
    )

    let outcome = await drainer.drain()
    XCTAssertEqual(outcome, .stopped(error: "store unavailable"))
    XCTAssertEqual(try queueStore.queueDepth(), 1)
    XCTAssertEqual(try queueStore.refusedCount(), 1)
    XCTAssertEqual(drainer.backoffIndex, 1)
    XCTAssertEqual(drainer.nextAttemptAt, now.addingTimeInterval(5))
    XCTAssertEqual(client.requests.first?.timeout, LoopbackHTTPClient.defaultTimeout)
  }

  func testLoopbackHTTPClientRefusesNonLoopback() async {
    let client = LoopbackHTTPClient()
    let result = await client.post(
      url: URL(string: "https://example.invalid/1/submit-listens")!,
      headers: [:],
      body: Data(),
      timeout: 5.0
    )
    XCTAssertEqual(result, .failed(reason: "non-loopback host refused"))
  }

  func testQueueStoreRefusesEntryExceedingMaxEntryBytesWhileReadAllowsEnvelopeCap() throws {
    let dir = try makeTempDir()
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )
    let largeTitle = String(repeating: "a", count: QueueStore.maxEntryBytes + 100)
    let episode = EpisodeRow(
      uuid: "ep-big",
      storeTrackId: 1_000_808_332_992,
      guid: "guid-big",
      episodeTitle: largeTitle,
      showTitle: "Show 1",
      author: "Author 1",
      durationSeconds: 1800,
      playheadSeconds: 60,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: 1_750_000_100,
      episodeArtworkTemplate: nil,
      podcastImageUrl: nil
    )
    let bigPlay = ClosedPlay(
      episode: episode,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: 1,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 60_000,
      isLive: true
    )
    let outcome = try queueStore.enqueue(bigPlay, version: "0.1.0")
    guard case .refused(let refusedURL) = outcome else {
      return XCTFail("expected entry over maxEntryBytes to be refused")
    }
    XCTAssertEqual(try queueStore.queueDepth(), 0)
    XCTAssertEqual(try queueStore.refusedCount(), 1)
    let onDisk = try queueStore.read(refusedURL)
    XCTAssertLessThanOrEqual(onDisk.count, QueueStore.maxRecordBytes)
  }
}
