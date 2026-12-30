import Foundation
import XCTest

@testable import PodcastsCore

private final class ErrorStubReader: PodcastsDatabaseReading, @unchecked Sendable {
  private let lock = NSLock()
  var statResult: Result<FileSignature, Error>
  var readResult: Result<EpisodeReadResult, Error>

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
    try lock.withLock { try readResult.get() }
  }
}

private final class StubNoopHTTPClient: HTTPClient, @unchecked Sendable {
  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    .response(status: 200, body: Data())
  }
}

private final class LogRecorder: @unchecked Sendable {
  private let lock = NSLock()
  private var entries: [String] = []
  func append(_ message: String) { lock.withLock { entries.append(message) } }
  var isEmpty: Bool { lock.withLock { entries.isEmpty } }
}

private struct GenericProbeError: Error {}

final class CoordinatorErrorTests: XCTestCase {
  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-coord-err-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func makeSignature(walSize: Int64) -> FileSignature {
    FileSignature(
      mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
      walFile: FileStat(size: walSize, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
    )
  }

  @MainActor
  private struct BlockedSetup {
    let coordinator: PodcastsCoordinator
    let queueDir: URL
    let refusedDir: URL
  }

  @MainActor
  private func makeBlockedCoordinator(
    reader: ErrorStubReader,
    dir: URL,
    logs: LogRecorder
  ) throws -> BlockedSetup {
    let blockedParent = dir.appendingPathComponent("blocked-state")
    try Data("blocker".utf8).write(to: blockedParent)

    let queueDir = dir.appendingPathComponent("unreadable-queue")
    let refusedDir = dir.appendingPathComponent("unreadable-refused")
    try FileManager.default.createDirectory(at: queueDir, withIntermediateDirectories: true)
    try FileManager.default.createDirectory(at: refusedDir, withIntermediateDirectories: true)
    try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: queueDir.path)
    try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: refusedDir.path)

    let queueStore = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
    let http = StubNoopHTTPClient()
    let drainer = QueueDrainer(
      store: queueStore,
      client: http,
      submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
      token: { "token" }
    )
    let sink = NetworkNowPlayingSink(
      client: http,
      relayURL: { URL(string: "http://127.0.0.1:47832/1/submit-listens")! },
      token: { "token" },
      version: "0.1.0"
    )
    let coordinator = PodcastsCoordinator(
      reader: reader,
      watermarkStore: WatermarkStore(
        watermarkFile: blockedParent.appendingPathComponent("watermark.json")
      ),
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: StatusStore(
        statusFile: blockedParent.appendingPathComponent("status.json")
      ),
      engine: Engine(),
      onLog: { message in logs.append(message) }
    )
    return BlockedSetup(coordinator: coordinator, queueDir: queueDir, refusedDir: refusedDir)
  }

  @MainActor
  func testDatabaseErrorsUnreadableQueueAndBlockedPersistence() throws {
    let dir = try makeTempDir()
    let startTime = Date(timeIntervalSince1970: 1_750_000_000)
    let reader = ErrorStubReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .failure(DatabaseAccessError.sqliteError(11, "malformed"))
    )
    let logs = LogRecorder()
    let setup = try makeBlockedCoordinator(reader: reader, dir: dir, logs: logs)
    let coordinator = setup.coordinator
    defer {
      try? FileManager.default.setAttributes(
        [.posixPermissions: 0o700],
        ofItemAtPath: setup.queueDir.path
      )
      try? FileManager.default.setAttributes(
        [.posixPermissions: 0o700],
        ofItemAtPath: setup.refusedDir.path
      )
    }

    coordinator.tick(now: startTime)
    XCTAssertEqual(coordinator.recommendedPollInterval, PodcastsCoordinator.pollInterval)
    let status = coordinator.currentStatus(now: startTime)
    XCTAssertEqual(status.queueDepth, 0)
    XCTAssertEqual(status.refusedCount, 0)
    XCTAssertEqual(status.lastError, "Podcasts database unreadable: malformed")

    reader.statResult = .failure(DatabaseAccessError.notFound)
    coordinator.tick(now: startTime.addingTimeInterval(2))
    XCTAssertEqual(coordinator.accessState, .missing)
    XCTAssertEqual(coordinator.lastError, "Podcasts database not found")

    reader.statResult = .failure(GenericProbeError())
    coordinator.tick(now: startTime.addingTimeInterval(4))
    XCTAssertEqual(coordinator.lastError, "Podcasts database unreadable")

    reader.statResult = .success(makeSignature(walSize: 2048))
    reader.readResult = .success(EpisodeReadResult(episodes: [], skippedRows: 0))
    coordinator.tick(now: startTime.addingTimeInterval(6))
    XCTAssertEqual(coordinator.lastError, "watermark write failed")
    XCTAssertFalse(logs.isEmpty)
  }

  @MainActor
  func testCorruptWatermarkIsNeverOverwritten() throws {
    let dir = try makeTempDir()
    let watermarkURL = dir.appendingPathComponent("state/watermark.json")
    let statusURL = dir.appendingPathComponent("state/status.json")
    try FileManager.default.createDirectory(
      at: watermarkURL.deletingLastPathComponent(),
      withIntermediateDirectories: true
    )
    let corruptBytes = Data("{not valid json".utf8)
    try corruptBytes.write(to: watermarkURL)

    let reader = ErrorStubReader(
      statResult: .success(makeSignature(walSize: 1024)),
      readResult: .success(EpisodeReadResult(episodes: [], skippedRows: 0))
    )
    let queueStore = QueueStore(
      queueDir: dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )
    let http = StubNoopHTTPClient()
    let drainer = QueueDrainer(
      store: queueStore,
      client: http,
      submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
      token: { "token" }
    )
    let sink = NetworkNowPlayingSink(
      client: http,
      relayURL: { URL(string: "http://127.0.0.1:47832/1/submit-listens")! },
      token: { "token" },
      version: "0.1.0"
    )
    let logs = LogRecorder()
    let coordinator = PodcastsCoordinator(
      reader: reader,
      watermarkStore: WatermarkStore(watermarkFile: watermarkURL),
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: StatusStore(statusFile: statusURL),
      onLog: { message in logs.append(message) }
    )

    let tickResult = coordinator.tick(now: Date(timeIntervalSince1970: 1_750_000_000))
    XCTAssertFalse(tickResult)
    XCTAssertEqual(coordinator.lastError, "watermark corrupt or unreadable")
    XCTAssertEqual(try Data(contentsOf: watermarkURL), corruptBytes)
    XCTAssertFalse(logs.isEmpty)
  }
}
