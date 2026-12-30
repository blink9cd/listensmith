import Foundation
import XCTest

@testable import PodcastsCore

private struct TestConfigError: Error {}

private final class BlockingClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private var continuations: [CheckedContinuation<HTTPResult, Never>] = []
  private var waiters: [CheckedContinuation<Void, Never>] = []
  private(set) var recordedBodies: [Data] = []

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    await withCheckedContinuation { continuation in
      lock.withLock {
        recordedBodies.append(body)
        continuations.append(continuation)
        if !waiters.isEmpty {
          waiters.removeFirst().resume()
        }
      }
    }
  }

  func waitForNextPost() async {
    await withCheckedContinuation { waiter in
      lock.withLock {
        if !continuations.isEmpty {
          waiter.resume()
        } else {
          waiters.append(waiter)
        }
      }
    }
  }

  func resumeNext(with result: HTTPResult) {
    let next: CheckedContinuation<HTTPResult, Never>? = lock.withLock {
      continuations.isEmpty ? nil : continuations.removeFirst()
    }
    next?.resume(returning: result)
  }
}

private final class SequenceClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  private var results: [HTTPResult]
  private(set) var callCount = 0

  init(_ results: [HTTPResult]) {
    self.results = results
  }

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      callCount += 1
      return results.isEmpty ? .response(status: 200, body: Data()) : results.removeFirst()
    }
  }
}

private final class BoxClock: @unchecked Sendable {
  private let lock = NSLock()
  private var date: Date

  init(_ initial: Date) { self.date = initial }
  func now() -> Date { lock.withLock { date } }
  func advance(by seconds: TimeInterval) {
    lock.withLock { date = date.addingTimeInterval(seconds) }
  }
}

final class NowPlayingAndDrainerTests: XCTestCase {
  private let storeURL = URL(string: "http://127.0.0.1:47831/1/submit-listens")!
  private let relayURL = URL(string: "http://127.0.0.1:47832/1/submit-listens")!

  private func makeTempDir() throws -> URL {
    let dir = FileManager.default.temporaryDirectory
      .appendingPathComponent("podcasts-npdrain-tests-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
    return dir
  }

  private func makeEvent(title: String, position: Double) -> NowPlayingEvent {
    let episode = EpisodeRow(
      uuid: "ep-1",
      storeTrackId: 1_000_808_332_992,
      guid: "guid-1",
      episodeTitle: title,
      showTitle: "Show 1",
      author: "Host",
      durationSeconds: 1800,
      playheadSeconds: position,
      playState: 1,
      playCount: 0,
      manuallySet: false,
      lastDatePlayedUnix: 1_750_000_100,
      episodeArtworkTemplate: nil,
      podcastImageUrl: nil
    )
    return NowPlayingEvent(
      episode: episode,
      playId: "11111111-2222-4333-8444-555555555555",
      state: .playing,
      positionSeconds: position,
      measuredAt: 1_750_000_100
    )
  }

  private func makePlay(piece: Int = 1) -> ClosedPlay {
    ClosedPlay(
      episode: makeEvent(title: "Episode 1", position: 60).episode,
      playId: "11111111-2222-4333-8444-555555555555",
      piece: piece,
      listenedAt: 1_750_000_100,
      durationPlayedMs: 60_000,
      isLive: true
    )
  }

  @MainActor
  func testNowPlayingSinkCoalescesInFlightAndHandlesErrors() async {
    let blocking = BlockingClient()
    let fixedDate = Date(timeIntervalSince1970: 1_750_000_999)
    let sink = NetworkNowPlayingSink(
      client: blocking,
      relayURL: { [relayURL] in relayURL },
      token: { "secret-token" },
      version: "0.1.0",
      deviceIdentity: { DeviceIdentity(device: "Mac", deviceType: "desktop") },
      clock: { fixedDate }
    )

    sink.publish(makeEvent(title: "First", position: 10))
    await blocking.waitForNextPost()
    sink.publish(makeEvent(title: "Dropped", position: 20))
    sink.publish(makeEvent(title: "Latest", position: 30))
    blocking.resumeNext(with: .response(status: 200, body: Data()))
    await blocking.waitForNextPost()
    blocking.resumeNext(with: .response(status: 503, body: Data()))
    await sink.waitUntilIdle()

    XCTAssertEqual(blocking.recordedBodies.count, 2)
    XCTAssertEqual(sink.lastOkAt, fixedDate)
    XCTAssertEqual(sink.lastError, "relay answered 503")
  }

  @MainActor
  func testNowPlayingSinkDefaultClockFailureNonLoopbackAndPrepError() async {
    let event = makeEvent(title: "First", position: 10)
    let seqClient = SequenceClient([
      .failed(reason: "connection refused"),
      .response(status: 200, body: Data()),
    ])
    let sink = NetworkNowPlayingSink(
      client: seqClient,
      relayURL: { [relayURL] in relayURL },
      token: { "t" },
      version: "0.1.0"
    )
    sink.publish(event)
    await sink.waitUntilIdle()
    XCTAssertEqual(sink.lastError, "relay unreachable: connection refused")

    sink.publish(event)
    await sink.waitUntilIdle()
    XCTAssertNil(sink.lastError)
    XCTAssertNotNil(sink.lastOkAt)

    let unused = SequenceClient([])
    let badHost = NetworkNowPlayingSink(
      client: unused,
      relayURL: { URL(string: "https://example.invalid/1/submit-listens")! },
      token: { "t" },
      version: "0.1.0"
    )
    badHost.publish(event)
    await badHost.waitUntilIdle()
    XCTAssertEqual(badHost.lastError, "non-loopback relay url refused")
    XCTAssertEqual(unused.callCount, 0)

    let prepFail = NetworkNowPlayingSink(
      client: unused,
      relayURL: { throw TestConfigError() },
      token: { "t" },
      version: "0.1.0"
    )
    prepFail.publish(event)
    await prepFail.waitUntilIdle()
    XCTAssertEqual(prepFail.lastError, "relay request preparation failed")
  }

  @MainActor
  func testQueueDrainerIdleConcurrencyAndConfigErrors() async throws {
    let dir = try makeTempDir()
    let store = QueueStore(
      queueDir: dir.appendingPathComponent("queue"),
      refusedDir: dir.appendingPathComponent("refused")
    )

    let idleDrainer = QueueDrainer(
      store: store,
      client: SequenceClient([]),
      submitURL: { [storeURL] in storeURL },
      token: { "t" }
    )
    let emptyOut = await idleDrainer.drain()
    XCTAssertEqual(emptyOut, .idle)

    _ = try store.enqueue(makePlay(piece: 1), version: "0.1.0")
    let blocking = BlockingClient()
    let concurrent = QueueDrainer(
      store: store,
      client: blocking,
      submitURL: { [storeURL] in storeURL },
      token: { "t" }
    )
    let firstTask = Task { await concurrent.drain() }
    await blocking.waitForNextPost()
    let secondOut = await concurrent.drain()
    XCTAssertEqual(secondOut, .idle)
    blocking.resumeNext(with: .response(status: 200, body: Data()))
    let firstOut = await firstTask.value
    XCTAssertEqual(firstOut, .drained)

    _ = try store.enqueue(makePlay(piece: 2), version: "0.1.0")
    let nonLoop = QueueDrainer(
      store: store,
      client: SequenceClient([]),
      submitURL: { URL(string: "https://example.invalid/1/submit-listens")! },
      token: { "t" }
    )
    let nonLoopOut = await nonLoop.drain()
    XCTAssertEqual(nonLoopOut, .stopped(error: "non-loopback store url refused"))

    let badToken = QueueDrainer(
      store: store,
      client: SequenceClient([]),
      submitURL: { [storeURL] in storeURL },
      token: { throw TestConfigError() }
    )
    let badTokenOut = await badToken.drain()
    XCTAssertEqual(badTokenOut, .stopped(error: "config or token unreadable"))
  }

  @MainActor
  func testQueueDrainerHTTPStatusesBackoffAndDiskErrors() async throws {
    let dir = try makeTempDir()
    let queueDir = dir.appendingPathComponent("queue")
    let refusedDir = dir.appendingPathComponent("refused")
    let store = QueueStore(queueDir: queueDir, refusedDir: refusedDir)
    _ = try store.enqueue(makePlay(piece: 1), version: "0.1.0")

    let clock = BoxClock(Date(timeIntervalSince1970: 1_750_000_000))
    let statusDrainer = QueueDrainer(
      store: store,
      client: SequenceClient([
        .response(status: 401, body: Data()),
        .response(status: 500, body: Data()),
        .failed(reason: "connection refused"),
        .response(status: 200, body: Data()),
      ]),
      submitURL: { [storeURL] in storeURL },
      token: { "t" },
      clock: { clock.now() }
    )
    let out401 = await statusDrainer.drain()
    XCTAssertEqual(out401, .stopped(error: "token refused"))
    let backoffIdle = await statusDrainer.drain()
    XCTAssertEqual(backoffIdle, .idle)

    clock.advance(by: 6)
    let out500 = await statusDrainer.drain()
    XCTAssertEqual(out500, .stopped(error: "store answered 500"))
    clock.advance(by: 20)
    let outFail = await statusDrainer.drain()
    XCTAssertEqual(outFail, .stopped(error: "store unreachable: connection refused"))
    clock.advance(by: 70)
    let outOk = await statusDrainer.drain()
    XCTAssertEqual(outOk, .drained)

    // Oversized file directly in queueDir -> refused automatically with 413.
    let bigName = "1750000105-11111111-2222-4333-8444-555555555555-001.json"
    let bigFile = queueDir.appendingPathComponent(bigName)
    try Data(repeating: 0x20, count: QueueStore.maxRecordBytes + 10).write(to: bigFile)
    let bigOut = await statusDrainer.drain()
    XCTAssertEqual(bigOut, .drained)
    XCTAssertEqual(try store.refusedCount(), 1)
  }

  @MainActor
  func testQueueDrainerStopsWhenRefusedDirIsUnwritable() async throws {
    let dir = try makeTempDir()
    let queueDir = dir.appendingPathComponent("queue")
    let blockedRefused = dir.appendingPathComponent("blocked-refused")
    try AtomicWrite.ensureDirectory(queueDir)
    try Data("blocker".utf8).write(to: blockedRefused)

    let blockedStore = QueueStore(queueDir: queueDir, refusedDir: blockedRefused)
    let blockedDrainer = QueueDrainer(
      store: blockedStore,
      client: SequenceClient([.response(status: 400, body: Data())]),
      submitURL: { [storeURL] in storeURL },
      token: { "t" }
    )

    let bigFile = queueDir.appendingPathComponent(
      "1750000106-11111111-2222-4333-8444-555555555555-001.json"
    )
    try Data(repeating: 0x20, count: QueueStore.maxRecordBytes + 10).write(to: bigFile)
    let bigUnwritable = await blockedDrainer.drain()
    XCTAssertEqual(bigUnwritable, .stopped(error: "queue unwritable"))
    try FileManager.default.removeItem(at: bigFile)

    _ = try blockedStore.enqueue(makePlay(piece: 3), version: "0.1.0")
    let settleFail = await blockedDrainer.drain()
    XCTAssertEqual(settleFail, .stopped(error: "queue unwritable"))
  }
}

extension NowPlayingAndDrainerTests {
  @MainActor
  func testQueueDrainerStopsWhenQueueFileOrDirIsUnreadable() async throws {
    let dir = try makeTempDir()
    let queueDir = dir.appendingPathComponent("queue")
    let store = QueueStore(queueDir: queueDir, refusedDir: dir.appendingPathComponent("refused"))
    let enqueued = try store.enqueue(makePlay(piece: 3), version: "0.1.0")

    try FileManager.default.setAttributes(
      [.posixPermissions: 0o000],
      ofItemAtPath: enqueued.file.path
    )
    defer {
      try? FileManager.default.setAttributes(
        [.posixPermissions: 0o600],
        ofItemAtPath: enqueued.file.path
      )
    }
    let unreadDrainer = QueueDrainer(
      store: store,
      client: SequenceClient([]),
      submitURL: { [storeURL] in storeURL },
      token: { "t" }
    )
    let unreadFileOut = await unreadDrainer.drain()
    XCTAssertEqual(unreadFileOut, .stopped(error: "queue unreadable"))

    try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: queueDir.path)
    defer {
      try? FileManager.default.setAttributes(
        [.posixPermissions: 0o700],
        ofItemAtPath: queueDir.path
      )
    }
    let unreadDirOut = await unreadDrainer.drain()
    XCTAssertEqual(unreadDirOut, .stopped(error: "queue unreadable"))
  }
}
