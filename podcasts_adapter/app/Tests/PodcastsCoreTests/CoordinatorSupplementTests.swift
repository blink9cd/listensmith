import Foundation
import Testing

@testable import PodcastsCore

private final class StubReader: PodcastsDatabaseReading, @unchecked Sendable {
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
}

private final class RecordingHTTPClient: HTTPClient, @unchecked Sendable {
  private let lock = NSLock()
  var nextSupplementResult: HTTPResult = .response(status: 200, body: Data())
  private(set) var requests: [(url: URL, body: Data)] = []

  func post(
    url: URL,
    headers: [String: String],
    body: Data,
    timeout: TimeInterval
  ) async -> HTTPResult {
    lock.withLock {
      requests.append((url, body))
      if url.path == "/1/now-playing-supplement" {
        return nextSupplementResult
      }
      return .response(status: 200, body: Data())
    }
  }

  func supplementBodies() -> [Data] {
    lock.withLock {
      requests
        .filter { $0.url.path == "/1/now-playing-supplement" }
        .map(\.body)
    }
  }
}

@MainActor
private struct SupplementHarness {
  let dir: URL
  let ttmlDir: URL
  let reader: StubReader
  let http: RecordingHTTPClient
  let supplementSink: NetworkSupplementSink
  let coordinator: PodcastsCoordinator
}

private func makeSig(_ walSize: Int64) -> FileSignature {
  FileSignature(
    mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
    walFile: FileStat(size: walSize, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
  )
}

private final class LockedTranscriptMode: @unchecked Sendable {
  private let lock = NSLock()
  private var mode: TranscriptMode

  init(_ mode: TranscriptMode) {
    self.mode = mode
  }

  func current() -> TranscriptMode {
    lock.withLock { mode }
  }

  func set(_ next: TranscriptMode) {
    lock.withLock { mode = next }
  }
}

@MainActor
private func buildSupplementCoordinator(
  dir: URL,
  reader: StubReader,
  http: RecordingHTTPClient,
  supplementSink: NetworkSupplementSink,
  transcriptModeProvider: (@Sendable () -> TranscriptMode)?
) -> PodcastsCoordinator {
  let container = dir.appendingPathComponent("container", isDirectory: true)
  let nowPlayingSink = NetworkNowPlayingSink(
    client: http,
    relayURL: { URL(string: "http://127.0.0.1:47832/1/submit-listens")! },
    token: { "tok" },
    version: "0.1.0"
  )
  let queueStore = QueueStore(
    queueDir: dir.appendingPathComponent("queue"),
    refusedDir: dir.appendingPathComponent("refused")
  )
  let watermarkStore = WatermarkStore(watermarkFile: dir.appendingPathComponent("state/wm.json"))
  let queueDrainer = QueueDrainer(
    store: queueStore,
    client: http,
    submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
    token: { "tok" }
  )
  let statusStore = StatusStore(statusFile: dir.appendingPathComponent("state/status.json"))
  if let transcriptModeProvider {
    return PodcastsCoordinator(
      reader: reader,
      watermarkStore: watermarkStore,
      queueStore: queueStore,
      queueDrainer: queueDrainer,
      nowPlayingSink: nowPlayingSink,
      statusStore: statusStore,
      supplementSink: supplementSink,
      transcriptContainerURL: container,
      transcriptModeProvider: transcriptModeProvider
    )
  }
  return PodcastsCoordinator(
    reader: reader,
    watermarkStore: watermarkStore,
    queueStore: queueStore,
    queueDrainer: queueDrainer,
    nowPlayingSink: nowPlayingSink,
    statusStore: statusStore,
    supplementSink: supplementSink,
    transcriptContainerURL: container
  )
}

@MainActor
private func makeSupplementHarness(
  prefix: String,
  transcriptModeProvider: (@Sendable () -> TranscriptMode)? = nil
) throws -> SupplementHarness {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

  let container = dir.appendingPathComponent("container", isDirectory: true)
  let ttmlDir = container.appendingPathComponent("Library/Cache/Assets/TTML", isDirectory: true)
  try FileManager.default.createDirectory(at: ttmlDir, withIntermediateDirectories: true)

  let reader = StubReader(signature: makeSig(100), episodes: [])
  let http = RecordingHTTPClient()
  let supplementSink = NetworkSupplementSink(
    client: http,
    relayURL: { URL(string: "http://127.0.0.1:47832/1/now-playing-supplement")! },
    token: { "tok" }
  )
  let coordinator = buildSupplementCoordinator(
    dir: dir,
    reader: reader,
    http: http,
    supplementSink: supplementSink,
    transcriptModeProvider: transcriptModeProvider
  )
  return SupplementHarness(
    dir: dir,
    ttmlDir: ttmlDir,
    reader: reader,
    http: http,
    supplementSink: supplementSink,
    coordinator: coordinator
  )
}

private func makeSupplementEpisode(
  uuid: String = "ep-1",
  playhead: Double,
  playCount: Int = 0,
  playState: Int = 1,
  lastPlayed: Date,
  withNotes: Bool = true
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: 555_001,
    episodeTitle: "Episode One",
    showTitle: "Sample Show",
    durationSeconds: 1800,
    playheadSeconds: playhead,
    playState: playState,
    playCount: playCount,
    manuallySet: false,
    lastDatePlayedUnix: lastPlayed.timeIntervalSince1970,
    episodeDescriptionPlain: withNotes ? "Plain episode notes." : nil,
    showDescription: withNotes ? "<p>Show summary.</p>" : nil,
    transcriptIdentifier: withNotes ? "cached_ep1" : nil,
    playbackRate: 1.5
  )
}

private func writeSampleSupplementTTML(to ttmlDir: URL) throws {
  let ttmlXML = """
    <tt xmlns="http://www.w3.org/ns/ttml"
        xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body><div><p>
        <span podcasts:unit="sentence" begin="1.000" end="2.000">
          <span podcasts:unit="word" begin="1.000" end="2.000">Hello</span>
        </span>
      </p></div></body>
    </tt>
    """
  try Data(ttmlXML.utf8).write(to: ttmlDir.appendingPathComponent("cached_ep1-555001.ttml"))
}

private func decodeSupplementJSON(_ data: Data) throws -> [String: Any] {
  try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
}

private func decodeSupplementLyrics(_ data: Data) throws -> [String: Any] {
  try #require(try decodeSupplementJSON(data)["lyrics"] as? [String: Any])
}

@Test @MainActor func coordinatorPublishesSupplementAndRetriesWhenTranscriptAppears() async throws {
  let harness = try makeSupplementHarness(prefix: "podcasts-coord-supp")
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  // Tick 1: episode starts playing with notes, no cached TTML yet.
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeSig(200)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)

  let firstObj = try decodeSupplementJSON(harness.http.supplementBodies()[0])
  #expect(firstObj["episode_notes"] as? String == "Plain episode notes.")
  #expect(firstObj["show_notes"] as? String == "Show summary.")
  #expect(firstObj["lyrics"] == nil)

  // Tick 2: same playId, still no TTML -> should not re-post notes.
  let tick2 = tick1.addingTimeInterval(10)
  harness.reader.signature = makeSig(300)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 20, lastPlayed: tick2)]
  harness.coordinator.tick(now: tick2)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)

  // Tick 3: TTML file appears on disk -> publishes supplement with transcript (default .lines).
  try writeSampleSupplementTTML(to: harness.ttmlDir)
  let tick3 = tick2.addingTimeInterval(10)
  harness.reader.signature = makeSig(400)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 30, lastPlayed: tick3)]
  harness.coordinator.tick(now: tick3)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 2)

  let secondLyrics = try #require(
    try decodeSupplementJSON(harness.http.supplementBodies()[1])["lyrics"] as? [String: Any]
  )
  let secondLines = try #require(secondLyrics["lines"] as? [[String: Any]])
  #expect(secondLines[0]["words"] == nil)

  // Tick 4: same playId after transcript already sent -> does not re-post.
  let tick4 = tick3.addingTimeInterval(10)
  harness.reader.signature = makeSig(500)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 40, lastPlayed: tick4)]
  harness.coordinator.tick(now: tick4)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 2)
}

@Test @MainActor func coordinatorResetsOnStoppedAndSkipsEmptySupplement() async throws {
  let harness = try makeSupplementHarness(prefix: "podcasts-coord-reset")
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  // Start playing episode with notes.
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeSig(200)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)

  // Explicit .stopped event resets playId tracking so a replay of the same playId republishes.
  let stoppedEvent = NowPlayingEvent(
    episode: makeSupplementEpisode(playhead: 10, lastPlayed: tick1),
    playId: "11111111-2222-4333-8444-555555555555",
    state: .stopped,
    positionSeconds: 10,
    measuredAt: tick1.timeIntervalSince1970
  )
  harness.coordinator.publishSupplementIfNeeded(for: stoppedEvent)

  // New episode with no notes and no transcript -> records playId without posting.
  let tick3 = tick1.addingTimeInterval(20)
  harness.reader.signature = makeSig(400)
  harness.reader.episodes = [
    makeSupplementEpisode(uuid: "ep-2", playhead: 10, lastPlayed: tick3, withNotes: false)
  ]
  harness.coordinator.tick(now: tick3)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)
}

@Test @MainActor func coordinatorSurfacesSupplementSinkLastError() async throws {
  let harness = try makeSupplementHarness(prefix: "podcasts-coord-supp-err")
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  harness.http.nextSupplementResult = .response(status: 503, body: Data())
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeSig(200)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  await harness.supplementSink.waitUntilIdle()

  #expect(harness.coordinator.lastError == harness.supplementSink.lastError)
  #expect(harness.coordinator.lastError != nil)
}

@Test @MainActor func coordinatorHandlesTranscriptModeOffLinesWordsAndLiveToggles() async throws {
  let modeBox = LockedTranscriptMode(.off)
  let harness = try makeSupplementHarness(
    prefix: "podcasts-coord-tmode",
    transcriptModeProvider: { modeBox.current() }
  )
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  // Start in .off with no TTML -> notes-only; second .off tick does not re-post.
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeSig(200)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  let tick2 = tick1.addingTimeInterval(5)
  harness.reader.signature = makeSig(250)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 15, lastPlayed: tick2)]
  harness.coordinator.tick(now: tick2)
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1 && harness.coordinator.cachedTranscript == nil)

  // Toggle .off -> .lines while TTML is missing -> no extra publish.
  modeBox.set(.lines)
  harness.coordinator.tick(now: tick2.addingTimeInterval(2))
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)

  // Write TTML, toggle .lines -> .words on unchanged-DB tick -> publishes words.
  try writeSampleSupplementTTML(to: harness.ttmlDir)
  modeBox.set(.words)
  harness.coordinator.tick(now: tick2.addingTimeInterval(4))
  await harness.supplementSink.waitUntilIdle()
  let wordsLines = try #require(
    try decodeSupplementLyrics(harness.http.supplementBodies()[1])["lines"] as? [[String: Any]]
  )
  #expect(wordsLines[0]["words"] != nil)

  // Toggle .words -> .lines on changed-DB tick -> omits words.
  modeBox.set(.lines)
  let tick3 = tick2.addingTimeInterval(6)
  harness.reader.signature = makeSig(300)
  harness.reader.episodes = [makeSupplementEpisode(playhead: 21, lastPlayed: tick3)]
  harness.coordinator.tick(now: tick3)
  await harness.supplementSink.waitUntilIdle()
  let linesOnly = try #require(
    try decodeSupplementLyrics(harness.http.supplementBodies()[2])["lines"] as? [[String: Any]]
  )
  #expect(linesOnly[0]["words"] == nil)

  // Toggle .lines -> .off on unchanged-DB tick -> sends lyrics kind "none".
  modeBox.set(.off)
  harness.coordinator.tick(now: tick3.addingTimeInterval(2))
  await harness.supplementSink.waitUntilIdle()
  let cleared = try decodeSupplementLyrics(harness.http.supplementBodies()[3])
  #expect(cleared["kind"] as? String == "none")
}
