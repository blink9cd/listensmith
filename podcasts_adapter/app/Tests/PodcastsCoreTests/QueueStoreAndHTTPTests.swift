import Foundation
import XCTest

@testable import PodcastsCore

private struct SampleTransportError: Error {}

final class QueueStoreAndHTTPTests: XCTestCase {
  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-qhttp-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(
      at: dir,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: 0o700]
    )
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func makePlay(
    playId: String = "11111111-2222-4333-8444-555555555555",
    piece: Int = 1,
    title: String = "Episode 1"
  ) -> ClosedPlay {
    let episode = EpisodeRow(
      uuid: "ep-1",
      storeTrackId: 1_000_808_332_992,
      guid: "guid-1",
      episodeTitle: title,
      showTitle: "Show 1",
      author: "Host",
      durationSeconds: 1800,
      playheadSeconds: 60,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: 1_750_000_100,
      episodeArtworkTemplate: nil,
      podcastImageUrl: nil
    )
    return ClosedPlay(
      episode: episode,
      playId: playId,
      piece: piece,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 60_000,
      isLive: true
    )
  }

  func testLoopbackValidatorAndStreamingResponseHelpers() async throws {
    XCTAssertTrue(LoopbackValidator.isLoopback(URL(string: "http://127.0.0.1:47831/x")!))
    XCTAssertTrue(LoopbackValidator.isLoopback(URL(string: "https://127.0.0.1:47831/x")!))
    XCTAssertFalse(LoopbackValidator.isLoopback(URL(string: "ftp://127.0.0.1/x")!))
    XCTAssertFalse(LoopbackValidator.isLoopback(URL(string: "http://localhost:47831/x")!))

    XCTAssertEqual(
      LoopbackHTTPClient.sanitizedReason(for: URLError(.timedOut)),
      "URL error \(URLError.timedOut.rawValue)"
    )
    XCTAssertEqual(
      LoopbackHTTPClient.sanitizedReason(for: SampleTransportError()),
      "transport error"
    )

    let url = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
    let nonHTTP = LoopbackHTTPClient.handleResponse(
      URLResponse(url: url, mimeType: nil, expectedContentLength: 0, textEncodingName: nil),
      body: Data()
    )
    XCTAssertEqual(nonHTTP, .failed(reason: "not an HTTP response"))

    let httpResp = try XCTUnwrap(
      HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)
    )
    XCTAssertEqual(
      LoopbackHTTPClient.handleResponse(httpResp, body: Data()),
      .response(status: 200, body: Data())
    )

    let overCapStream = AsyncStream<UInt8> { continuation in
      for _ in 0..<(LoopbackHTTPClient.maxBodyBytes + 100) { continuation.yield(0x41) }
      continuation.finish()
    }
    let collected = try await LoopbackHTTPClient.collect(
      overCapStream,
      limit: LoopbackHTTPClient.maxBodyBytes
    )
    XCTAssertEqual(collected, Data(repeating: 0x41, count: LoopbackHTTPClient.maxBodyBytes))

    let zeroCollected = try await LoopbackHTTPClient.collect(overCapStream, limit: 0)
    XCTAssertEqual(zeroCollected, Data())
  }

  func testAtomicWriteOpenAndRenameFailures() throws {
    let dir = try makeTempDir()

    let readOnlyDir = dir.appendingPathComponent("ro-dir", isDirectory: true)
    try FileManager.default.createDirectory(at: readOnlyDir, withIntermediateDirectories: true)
    try FileManager.default.setAttributes(
      [.posixPermissions: 0o500],
      ofItemAtPath: readOnlyDir.path
    )
    defer {
      try? FileManager.default.setAttributes(
        [.posixPermissions: 0o700],
        ofItemAtPath: readOnlyDir.path
      )
    }
    let roStore = StatusStore(statusFile: readOnlyDir.appendingPathComponent("status.json"))
    let status = AdapterStatus(
      running: true,
      accessState: .accessible,
      dbFound: true,
      queueDepth: 0,
      refusedCount: 0,
      skippedRows: 0,
      updatedAt: 1_750_000_000
    )
    XCTAssertThrowsError(try roStore.write(status)) { error in
      guard case StatusStoreError.posixError(let call, _) = error else {
        return XCTFail("expected posixError, got \(error)")
      }
      XCTAssertEqual(call, "open")
    }

    let destDir = dir.appendingPathComponent("dest-is-dir", isDirectory: true)
    try FileManager.default.createDirectory(at: destDir, withIntermediateDirectories: true)
    try Data("x".utf8).write(to: destDir.appendingPathComponent("child"))
    let badDestStore = WatermarkStore(watermarkFile: destDir)
    XCTAssertThrowsError(try badDestStore.save(WatermarkState())) { error in
      guard case WatermarkStoreError.posixError(let call, _) = error else {
        return XCTFail("expected posixError, got \(error)")
      }
      XCTAssertEqual(call, "rename")
    }
  }

  func testQueueStoreValidationOversizedRemoveAndRefuse() throws {
    let dir = try makeTempDir()
    let queueDir = dir.appendingPathComponent("queue")
    let refusedDir = dir.appendingPathComponent("refused")
    let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)

    XCTAssertEqual(try store.queueDepth(), 0)
    XCTAssertEqual(try store.refusedCount(), 0)

    XCTAssertThrowsError(try store.enqueue(makePlay(playId: "not-a-uuid"), version: "0.1.0")) {
      XCTAssertEqual($0 as? QueueStoreError, .invalidPlayId)
    }
    XCTAssertThrowsError(try store.enqueue(makePlay(piece: 0), version: "0.1.0")) {
      XCTAssertEqual($0 as? QueueStoreError, .invalidPiece)
    }

    let queued = try store.enqueue(makePlay(), version: "0.1.0")
    XCTAssertTrue(FileManager.default.fileExists(atPath: queued.file.path))

    let bigTitle = String(repeating: "A", count: QueueStore.maxRecordBytes + 100)
    let refused = try store.enqueue(makePlay(title: bigTitle), version: "0.1.0")
    guard case .refused = refused else { return XCTFail("expected oversized play to be refused") }
    XCTAssertThrowsError(try store.read(refused.file)) {
      XCTAssertEqual($0 as? QueueStoreError, .recordTooLarge)
    }

    try store.remove(queueDir.appendingPathComponent("does-not-exist.json"))
    XCTAssertThrowsError(try store.remove(queueDir)) { error in
      guard case QueueStoreError.posixError(let call, _) = error else {
        return XCTFail("expected unlink posixError, got \(error)")
      }
      XCTAssertEqual(call, "unlink")
    }

    let textName = "1750000101-11111111-2222-4333-8444-555555555555-001.json"
    let emptyName = "1750000102-11111111-2222-4333-8444-555555555555-001.json"
    let textFile = queueDir.appendingPathComponent(textName)
    let emptyFile = queueDir.appendingPathComponent(emptyName)
    try Data("{}".utf8).write(to: textFile)
    try Data("{}".utf8).write(to: emptyFile)
    try store.refuse(textFile, status: 400, body: Data("plain text reason".utf8))
    try store.refuse(emptyFile, status: 400, body: Data())

    XCTAssertThrowsError(
      try store.refuse(queueDir.appendingPathComponent("missing.json"), status: 400, body: Data())
    ) { error in
      guard case QueueStoreError.posixError(let call, _) = error else {
        return XCTFail("expected rename posixError, got \(error)")
      }
      XCTAssertEqual(call, "rename")
    }
  }
}
