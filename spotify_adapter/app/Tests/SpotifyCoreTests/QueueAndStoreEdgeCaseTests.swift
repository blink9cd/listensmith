import Foundation
import Testing

@testable import SpotifyCore

private actor BlockingEdgeHTTPClient: HTTPClient {
  private var continuation: CheckedContinuation<HTTPResult, Never>?
  private var onPostStarted: CheckedContinuation<Void, Never>?

  func waitForPostStart() async {
    await withCheckedContinuation { cont in
      onPostStarted = cont
    }
  }

  func resumePost(with result: HTTPResult) {
    continuation?.resume(returning: result)
    continuation = nil
  }

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    onPostStarted?.resume()
    onPostStarted = nil
    return await withCheckedContinuation { cont in
      continuation = cont
    }
  }
}

private func makeEdgePlay(
  playId: String = "12345678-1234-4123-8123-123456789abc",
  piece: Int = 1,
  startedAt: Double = 1_735_000_000.0
) -> ClosedPlay {
  ClosedPlay(
    snapshot: makeEdgeSnapshot(),
    playId: playId,
    piece: piece,
    startedAt: startedAt,
    heardSeconds: 30.0
  )
}

@Test func queueStoreCoversValidationClampingAndSidecarFormats() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-store-validation-\(UUID().uuidString)")
  let queueDir = root.appendingPathComponent("queue")
  let refusedDir = root.appendingPathComponent("refused")
  defer { try? FileManager.default.removeItem(at: root) }

  let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
  #expect(throws: QueueStoreError.invalidPlayId) {
    try store.enqueue(makeEdgePlay(playId: "not-a-uuid"), version: "0.1.0")
  }
  #expect(throws: QueueStoreError.invalidPiece) {
    try store.enqueue(makeEdgePlay(piece: 0), version: "0.1.0")
  }

  for timestamp in [Double.nan, 0.0, 1e12] {
    _ = try store.enqueue(makeEdgePlay(startedAt: timestamp), version: "0.1.0")
  }

  let pending = try store.pending()
  try store.refuse(pending[0], status: 400, body: Data("plain text error".utf8))
  try store.refuse(pending[1], status: 413, body: Data())
  try store.remove(queueDir.appendingPathComponent("does-not-exist.json"))
  #expect(throws: QueueStoreError.self) { try store.remove(queueDir) }
  #expect(throws: QueueStoreError.self) {
    try store.refuse(queueDir.appendingPathComponent("missing.json"), status: 400, body: Data())
  }
}

@Test func queueStoreAndStatusStoreCoverOpenAndRenameFailures() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-store-posix-\(UUID().uuidString)")
  let queueDir = root.appendingPathComponent("queue")
  let refusedDir = root.appendingPathComponent("refused")
  let readOnlyDir = root.appendingPathComponent("readonly")
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700], ofItemAtPath: readOnlyDir.path
    )
    try? FileManager.default.removeItem(at: root)
  }

  try FileManager.default.createDirectory(
    at: root,
    withIntermediateDirectories: true,
    attributes: [.posixPermissions: 0o700]
  )
  try FileManager.default.createDirectory(
    at: readOnlyDir,
    withIntermediateDirectories: true,
    attributes: [.posixPermissions: 0o700]
  )
  try FileManager.default.setAttributes([.posixPermissions: 0o500], ofItemAtPath: readOnlyDir.path)

  let validPlay = makeEdgePlay()
  let roQueue = QueueStore(queueDir: readOnlyDir, refusedDir: refusedDir)
  #expect(throws: QueueStoreError.self) { try roQueue.enqueue(validPlay, version: "0.1.0") }

  let status = AdapterStatus(
    running: true,
    automationState: .unknown,
    spotifyRunning: false,
    queueDepth: 0,
    refusedCount: 0,
    droppedNotices: 0,
    updatedAt: 1_735_000_000.0
  )
  let roStatus = StatusStore(statusFile: readOnlyDir.appendingPathComponent("status.json"))
  #expect(throws: StatusStoreError.self) { try roStatus.write(status) }

  let dirAsStatusFile = root.appendingPathComponent("status-dir")
  try FileManager.default.createDirectory(at: dirAsStatusFile, withIntermediateDirectories: true)
  #expect(throws: StatusStoreError.self) {
    try StatusStore(statusFile: dirAsStatusFile).write(status)
  }

  let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
  let blockingDest = queueDir.appendingPathComponent(
    "1735000000-12345678-1234-4123-8123-123456789abc-001.json"
  )
  try FileManager.default.createDirectory(at: blockingDest, withIntermediateDirectories: true)
  #expect(throws: QueueStoreError.self) { try store.enqueue(validPlay, version: "0.1.0") }
}

@Test @MainActor func queueDrainerIgnoresReentryAndStopsOnTokenError() async throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-drainer-reentry-\(UUID().uuidString)")
  let queueDir = root.appendingPathComponent("queue")
  let refusedDir = root.appendingPathComponent("refused")
  defer { try? FileManager.default.removeItem(at: root) }

  let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
  let play = makeEdgePlay()
  _ = try store.enqueue(play, version: "0.1.0")

  let blockingClient = BlockingEdgeHTTPClient()
  let submitURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  let drainer = QueueDrainer(
    store: store,
    client: blockingClient,
    submitURL: { submitURL },
    token: { "secret" }
  )
  let firstTask = Task { @MainActor in await drainer.drain() }
  await blockingClient.waitForPostStart()
  #expect(await drainer.drain() == .idle)
  await blockingClient.resumePost(with: .response(status: 200, body: Data()))
  #expect(await firstTask.value == .drained)

  _ = try store.enqueue(play, version: "0.1.0")
  let badTokenDrainer = QueueDrainer(
    store: store,
    client: FailingEdgeHTTPClient(),
    submitURL: { submitURL },
    token: { throw StubEdgeError.boom }
  )
  #expect(await badTokenDrainer.drain() == .stopped(error: "config or token unreadable"))
}

@Test @MainActor func queueDrainerCoversStorageFailureBranches() async throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-drainer-storage-\(UUID().uuidString)")
  let queueDir = root.appendingPathComponent("queue")
  let refusedDir = root.appendingPathComponent("refused")
  defer {
    try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: queueDir.path)
    try? FileManager.default.removeItem(at: root)
  }

  let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
  let submitURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  _ = try store.enqueue(makeEdgePlay(), version: "0.1.0")
  try Data("file".utf8).write(to: refusedDir)

  let refusalFailDrainer = QueueDrainer(
    store: store,
    client: RecordingHTTPClient(status: 400),
    submitURL: { submitURL },
    token: { "secret" }
  )
  #expect(await refusalFailDrainer.drain() == .stopped(error: "queue unwritable"))

  let oversizedURL = queueDir.appendingPathComponent(
    "1735000001-12345678-1234-4123-8123-123456789001-001.json"
  )
  try Data(repeating: 0x61, count: QueueStore.maxRecordBytes + 16).write(to: oversizedURL)
  let okDrainer = QueueDrainer(
    store: store,
    client: RecordingHTTPClient(status: 200),
    submitURL: { submitURL },
    token: { "secret" }
  )
  #expect(await okDrainer.drain() == .stopped(error: "queue unwritable"))

  try FileManager.default.removeItem(at: oversizedURL)
  let badEntry = queueDir.appendingPathComponent(
    "1735000000-00000000-0000-4000-8000-000000000001-001.json"
  )
  try FileManager.default.createDirectory(at: badEntry, withIntermediateDirectories: true)
  #expect(await okDrainer.drain() == .stopped(error: "queue unreadable"))

  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: queueDir.path)
  #expect(await okDrainer.drain() == .stopped(error: "queue unreadable"))
}
