import Foundation
import Testing

@testable import SpotifyCore

private struct QueueTempDirs {
  let root: URL
  let queue: URL
  let refused: URL
}

private func makeTempDirs() throws -> QueueTempDirs {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-queue-tests-\(UUID().uuidString)")
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  return QueueTempDirs(
    root: root,
    queue: root.appendingPathComponent("queue"),
    refused: root.appendingPathComponent("refused")
  )
}

private func makeClosedPlay(
  playId: String = "12345678-1234-4123-8123-123456789abc",
  piece: Int = 1,
  startedAt: Double = 1_735_000_000.0,
  heardSeconds: Double = 42.0,
  title: String = "Test Track"
) -> ClosedPlay {
  ClosedPlay(
    snapshot: TrackSnapshot(
      kind: .track,
      trackId: "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
      title: title,
      artist: "Test Artist",
      album: "Test Album",
      durationSeconds: 180.0,
      positionSeconds: 42.0,
      state: .playing
    ),
    playId: playId,
    piece: piece,
    startedAt: startedAt,
    heardSeconds: heardSeconds
  )
}

private struct RecordedHTTPRequest: Sendable {
  let url: URL
  let headers: [String: String]
  let body: Data
  let timeout: TimeInterval
}

private actor FakeHTTPClient: HTTPClient {
  private var responses: [HTTPResult]
  private(set) var recordedRequests: [RecordedHTTPRequest] = []

  init(responses: [HTTPResult]) {
    self.responses = responses
  }

  func enqueueResponse(_ response: HTTPResult) {
    responses.append(response)
  }

  func post(url: URL, headers: [String: String], body: Data, timeout: TimeInterval) async
    -> HTTPResult
  {
    recordedRequests.append(
      RecordedHTTPRequest(url: url, headers: headers, body: body, timeout: timeout)
    )
    return responses.isEmpty ? .response(status: 200, body: Data()) : responses.removeFirst()
  }
}

@Test func queueStoreEnqueuesAtomicallyAndListsInSortedOrder() throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  let second = try store.enqueue(
    makeClosedPlay(
      playId: "12345678-1234-4123-8123-123456789002", piece: 1, startedAt: 1_735_000_200.0),
    version: "0.1.0"
  )
  let first = try store.enqueue(
    makeClosedPlay(
      playId: "12345678-1234-4123-8123-123456789001", piece: 2, startedAt: 1_735_000_100.0),
    version: "0.1.0"
  )

  #expect(
    first.file.lastPathComponent == "1735000100-12345678-1234-4123-8123-123456789001-002.json")
  #expect(
    second.file.lastPathComponent == "1735000200-12345678-1234-4123-8123-123456789002-001.json")

  let pending = try store.pending()
  #expect(
    pending.map(\.lastPathComponent) == [
      first.file.lastPathComponent,
      second.file.lastPathComponent,
    ])
  #expect(try store.queueDepth() == 2)
  #expect(try store.refusedCount() == 0)
}

@Test func queueStoreRefusesOversizedRecordImmediately() throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  let hugeTitle = String(repeating: "x", count: QueueStore.maxRecordBytes + 100)
  let result = try store.enqueue(makeClosedPlay(title: hugeTitle), version: "0.1.0")

  guard case .refused(let file) = result else {
    Issue.record("Expected oversized record to be written directly to refusedDir")
    return
  }
  #expect(file.deletingLastPathComponent().path == dirs.refused.path)
  #expect(try store.queueDepth() == 0)
  #expect(try store.refusedCount() == 1)

  let sidecar = QueueStore.sidecarURL(for: file, in: dirs.refused)
  #expect(FileManager.default.fileExists(atPath: sidecar.path))

  // An entry between maxEntryBytes (10 KiB) and maxRecordBytes (14 KiB) is also refused on enqueue,
  // while QueueStore.read still accepts on-disk envelopes up to maxRecordBytes.
  let mediumTitle = String(repeating: "m", count: QueueStore.maxEntryBytes + 100)
  let mediumResult = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789099", title: mediumTitle),
    version: "0.1.0"
  )
  guard case .refused(let mediumFile) = mediumResult else {
    Issue.record("Expected entry over maxEntryBytes to be refused immediately")
    return
  }
  let mediumBytes = try store.read(mediumFile)
  #expect(mediumBytes.count <= QueueStore.maxRecordBytes)
}

@Test @MainActor func queueDrainerDeletesOn200AndRefusesOn400And413() async throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789001", startedAt: 1_735_000_001.0),
    version: "0.1.0"
  )
  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789002", startedAt: 1_735_000_002.0),
    version: "0.1.0"
  )
  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789003", startedAt: 1_735_000_003.0),
    version: "0.1.0"
  )

  let client = FakeHTTPClient(responses: [
    .response(status: 200, body: Data("{\"status\":\"ok\"}".utf8)),
    .response(status: 400, body: Data("{\"error\":\"bad payload\"}".utf8)),
    .response(status: 413, body: Data("{\"error\":\"too large\"}".utf8)),
  ])
  let submitURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: client,
    submitURL: { submitURL },
    token: { "test-secret-token" },
    clock: { Date(timeIntervalSince1970: 1_735_000_500.0) }
  )

  let outcome = await drainer.drain()
  #expect(outcome == .drained)
  #expect(try store.queueDepth() == 0)
  #expect(try store.refusedCount() == 2)
  #expect(drainer.backoffIndex == 0)
  #expect(drainer.nextAttemptAt == nil)
  let requests = await client.recordedRequests
  #expect(requests.count == 3)
  #expect(requests[0].headers["Authorization"] == "Token test-secret-token")

  let refusedFiles = try FileManager.default.contentsOfDirectory(atPath: dirs.refused.path).sorted()
  #expect(refusedFiles.count == 4)  // 2 refused records + 2 .why.json sidecars
  for sidecarName in refusedFiles where sidecarName.hasSuffix(".why.json") {
    let data = try Data(contentsOf: dirs.refused.appendingPathComponent(sidecarName))
    let parsed = try JSONSerialization.jsonObject(with: data) as? [String: Any]
    #expect(parsed?["status"] as? Int == 400 || parsed?["status"] as? Int == 413)
  }
}

@Test @MainActor func queueDrainerStopsBatchAndAdvancesBackoffOnTransientErrors() async throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789001", startedAt: 1_735_000_001.0),
    version: "0.1.0"
  )
  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789002", startedAt: 1_735_000_002.0),
    version: "0.1.0"
  )
  let client = FakeHTTPClient(responses: [
    .response(status: 401, body: Data()),
    .response(status: 503, body: Data()),
    .failed(reason: "connection refused"),
    .response(status: 500, body: Data()),
    .response(status: 500, body: Data()),
  ])
  nonisolated(unsafe) var now = 1_735_000_000.0
  let submitURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: client,
    submitURL: { submitURL },
    token: { "test-secret-token" },
    clock: { Date(timeIntervalSince1970: now) }
  )

  for (attempt, expectedDelay) in [5.0, 15.0, 60.0, 300.0, 300.0].enumerated() {
    guard case .stopped = await drainer.drain() else {
      Issue.record("Expected .stopped on attempt \(attempt)")
      return
    }
    #expect(await client.recordedRequests.count == attempt + 1)
    #expect(try store.queueDepth() == 2)
    #expect(drainer.nextAttemptAt == Date(timeIntervalSince1970: now + expectedDelay))
    #expect(await drainer.drain() == .idle)
    #expect(await client.recordedRequests.count == attempt + 1)
    now += expectedDelay
  }

  await client.enqueueResponse(.response(status: 200, body: Data()))
  await client.enqueueResponse(.response(status: 200, body: Data()))
  #expect(await drainer.drain() == .drained)
  #expect(try store.queueDepth() == 0)
  #expect(drainer.backoffIndex == 0)
  #expect(drainer.nextAttemptAt == nil)
}

@Test @MainActor func queueDrainerRefusesOversizedQueuedFileAndDrainsNext() async throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  try FileManager.default.createDirectory(
    at: dirs.queue, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])

  // Plant an oversized file chronologically before a valid queued record.
  let oversizedURL = dirs.queue.appendingPathComponent(
    "1735000001-12345678-1234-4123-8123-123456789001-001.json"
  )
  let oversizedData = Data(repeating: 0x61, count: QueueStore.maxRecordBytes + 64)
  try oversizedData.write(to: oversizedURL)

  _ = try store.enqueue(
    makeClosedPlay(playId: "12345678-1234-4123-8123-123456789002", startedAt: 1_735_000_002.0),
    version: "0.1.0"
  )

  let client = FakeHTTPClient(responses: [.response(status: 200, body: Data())])
  let submitURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: client,
    submitURL: { submitURL },
    token: { "test-secret-token" }
  )

  let outcome = await drainer.drain()
  #expect(outcome == .drained)
  #expect(try store.queueDepth() == 0)
  #expect(try store.refusedCount() == 1)
  #expect(await client.recordedRequests.count == 1)

  let refusedFile = dirs.refused.appendingPathComponent(oversizedURL.lastPathComponent)
  let sidecar = QueueStore.sidecarURL(for: refusedFile, in: dirs.refused)
  #expect(FileManager.default.fileExists(atPath: refusedFile.path))
  #expect(FileManager.default.fileExists(atPath: sidecar.path))
  let sidecarObj =
    try JSONSerialization.jsonObject(with: Data(contentsOf: sidecar)) as? [String: Any]
  #expect(sidecarObj?["status"] as? Int == 413)
}

@Test func loopbackValidatorAcceptsOnly127001HttpAndHttps() {
  #expect(LoopbackValidator.isLoopback(URL(string: "http://127.0.0.1:47831/1/submit-listens")!))
  #expect(LoopbackValidator.isLoopback(URL(string: "https://127.0.0.1:47831/1/submit-listens")!))
  #expect(!LoopbackValidator.isLoopback(URL(string: "http://localhost:47831/1/submit-listens")!))
  #expect(!LoopbackValidator.isLoopback(URL(string: "http://[::1]:47831/1/submit-listens")!))
  #expect(!LoopbackValidator.isLoopback(URL(string: "https://example.com/1/submit-listens")!))
  #expect(!LoopbackValidator.isLoopback(URL(string: "ftp://127.0.0.1/file")!))
  #expect(!LoopbackValidator.isLoopback(URL(string: "file:///tmp/record.json")!))
}

@Test @MainActor func queueDrainerRejectsNonLoopbackURLWithoutCallingClient() async throws {
  let dirs = try makeTempDirs()
  defer { try? FileManager.default.removeItem(at: dirs.root) }

  let store = QueueStore(queueDir: dirs.queue, refusedDir: dirs.refused)
  _ = try store.enqueue(makeClosedPlay(), version: "0.1.0")

  let client = FakeHTTPClient(responses: [.response(status: 200, body: Data())])
  let externalURL = URL(string: "https://example.com/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: client,
    submitURL: { externalURL },
    token: { "test-secret-token" }
  )

  let outcome = await drainer.drain()
  #expect(outcome == .stopped(error: "non-loopback store url refused"))
  #expect(await client.recordedRequests.isEmpty)
  #expect(try store.queueDepth() == 1)
}
