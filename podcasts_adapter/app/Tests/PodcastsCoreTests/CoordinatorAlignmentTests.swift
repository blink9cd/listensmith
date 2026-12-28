import Foundation
import Testing

@testable import PodcastsCore

private final class StubAlignReader: PodcastsDatabaseReading, @unchecked Sendable {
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

private final class RecordingAlignHTTPClient: HTTPClient, @unchecked Sendable {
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
    }
    return .response(status: 200, body: Data())
  }

  func supplementBodies() -> [Data] {
    lock.withLock {
      requests
        .filter { $0.url.path == "/1/now-playing-supplement" }
        .map(\.body)
    }
  }
}

private final class StubTranscriptAligner: TranscriptAligning, @unchecked Sendable {
  private let lock = NSLock()
  private var nextResult: TranscriptAlignmentResult
  private var delayNanoseconds: UInt64
  private(set) var callPlayheads: [Double] = []

  init(result: TranscriptAlignmentResult, delayNanoseconds: UInt64 = 0) {
    self.nextResult = result
    self.delayNanoseconds = delayNanoseconds
  }

  func setResult(_ result: TranscriptAlignmentResult, delayNanoseconds: UInt64 = 0) {
    lock.withLock {
      self.nextResult = result
      self.delayNanoseconds = delayNanoseconds
    }
  }

  func align(
    episode: EpisodeRow,
    transcript: TimedTranscript,
    playheadSeconds: Double
  ) async -> TranscriptAlignmentResult {
    let (result, delay) = lock.withLock {
      callPlayheads.append(playheadSeconds)
      return (nextResult, delayNanoseconds)
    }
    if delay > 0 {
      try? await Task.sleep(nanoseconds: delay)
    }
    return result
  }

  func recordedPlayheads() -> [Double] {
    lock.withLock { callPlayheads }
  }
}

@MainActor
private struct AlignHarness {
  let dir: URL
  let ttmlDir: URL
  let reader: StubAlignReader
  let http: RecordingAlignHTTPClient
  let supplementSink: NetworkSupplementSink
  let aligner: StubTranscriptAligner
  let coordinator: PodcastsCoordinator
}

private func makeAlignSig(_ walSize: Int64) -> FileSignature {
  FileSignature(
    mainFile: FileStat(size: 4096, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0),
    walFile: FileStat(size: walSize, mtimeSeconds: 1_750_000_000, mtimeNanoseconds: 0)
  )
}

private func writeSampleTTML(to ttmlDir: URL) throws {
  let ttmlXML = """
    <tt xmlns="http://www.w3.org/ns/ttml"
        xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body dur="1800.000"><div><p>
        <span podcasts:unit="sentence" begin="10.000" end="12.000">
          <span podcasts:unit="word" begin="10.000" end="12.000">Hello</span>
        </span>
      </p></div></body>
    </tt>
    """
  try Data(ttmlXML.utf8).write(to: ttmlDir.appendingPathComponent("tr_align-777001.ttml"))
}

private final class LockedAlignMode: @unchecked Sendable {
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
private func makeAlignHarness(
  prefix: String,
  result: TranscriptAlignmentResult,
  delayNanoseconds: UInt64 = 0,
  transcriptModeProvider: @escaping @Sendable () -> TranscriptMode = { .lines }
) throws -> AlignHarness {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

  let container = dir.appendingPathComponent("container", isDirectory: true)
  let ttmlDir = container.appendingPathComponent("Library/Cache/Assets/TTML", isDirectory: true)
  try FileManager.default.createDirectory(at: ttmlDir, withIntermediateDirectories: true)
  try writeSampleTTML(to: ttmlDir)

  let reader = StubAlignReader(signature: makeAlignSig(100), episodes: [])
  let http = RecordingAlignHTTPClient()
  let queueStore = QueueStore(
    queueDir: dir.appendingPathComponent("queue"),
    refusedDir: dir.appendingPathComponent("refused")
  )
  let supplementSink = NetworkSupplementSink(
    client: http,
    relayURL: { URL(string: "http://127.0.0.1:47832/1/now-playing-supplement")! },
    token: { "tok" }
  )
  let aligner = StubTranscriptAligner(result: result, delayNanoseconds: delayNanoseconds)
  let coordinator = PodcastsCoordinator(
    reader: reader,
    watermarkStore: WatermarkStore(watermarkFile: dir.appendingPathComponent("state/wm.json")),
    queueStore: queueStore,
    queueDrainer: QueueDrainer(
      store: queueStore,
      client: http,
      submitURL: { URL(string: "http://127.0.0.1:47831/1/submit-listens")! },
      token: { "tok" }
    ),
    nowPlayingSink: NetworkNowPlayingSink(
      client: http,
      relayURL: { URL(string: "http://127.0.0.1:47832/1/submit-listens")! },
      token: { "tok" },
      version: "0.1.0"
    ),
    statusStore: StatusStore(statusFile: dir.appendingPathComponent("state/status.json")),
    supplementSink: supplementSink,
    transcriptContainerURL: container,
    transcriptAligner: aligner,
    transcriptModeProvider: transcriptModeProvider
  )
  return AlignHarness(
    dir: dir,
    ttmlDir: ttmlDir,
    reader: reader,
    http: http,
    supplementSink: supplementSink,
    aligner: aligner,
    coordinator: coordinator
  )
}

private func makeAlignedEpisode(
  uuid: String = "ep-align-1",
  playhead: Double,
  lastPlayed: Date,
  withTranscript: Bool = true,
  withNotes: Bool = true
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: 777_001,
    episodeTitle: "Aligned Episode",
    showTitle: "Sample Show",
    durationSeconds: 1860,
    playheadSeconds: playhead,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: lastPlayed.timeIntervalSince1970,
    episodeDescriptionPlain: withNotes ? "Episode notes." : nil,
    transcriptIdentifier: withTranscript ? "tr_align" : nil
  )
}

private func decodeJSON(_ data: Data) throws -> [String: Any] {
  try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
}

private func decodeLyrics(_ data: Data) throws -> [String: Any] {
  try #require(try decodeJSON(data)["lyrics"] as? [String: Any])
}

@Test @MainActor func coordinatorAlignsShiftsAndRealignsOnLargeSeekUsingCachedTTML() async throws {
  let harness = try makeAlignHarness(
    prefix: "podcasts-align-shift",
    result: .aligned(offsetMs: 5000)
  )
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  // Tick 1: starts playing at 10s -> immediate notes-only publish, then aligned +5000ms shift.
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeAlignSig(200)
  harness.reader.episodes = [makeAlignedEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()

  #expect(harness.http.supplementBodies().count == 2)
  let notesOnlyObj = try decodeJSON(harness.http.supplementBodies()[0])
  #expect(notesOnlyObj["episode_notes"] as? String == "Episode notes.")
  #expect(notesOnlyObj["lyrics"] == nil)

  let firstLyrics = try #require(
    try decodeJSON(harness.http.supplementBodies()[1])["lyrics"] as? [String: Any]
  )
  #expect(firstLyrics["kind"] as? String == "timed")
  let firstLines = try #require(firstLyrics["lines"] as? [[String: Any]])
  #expect(firstLines.first?["ms"] as? Int == 15_000)
  #expect(firstLines.first?["words"] == nil)

  // Tick 2: small playhead advance (+10s < 30s) -> does not re-align.
  let tick2 = tick1.addingTimeInterval(10)
  harness.reader.signature = makeAlignSig(300)
  harness.reader.episodes = [makeAlignedEpisode(playhead: 20, lastPlayed: tick2)]
  harness.coordinator.tick(now: tick2)
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 2)
  #expect(harness.aligner.recordedPlayheads() == [10.0])

  // Delete TTML file before seeking >= 30s to prove cached TimedTranscript reuse.
  try FileManager.default.removeItem(
    at: harness.ttmlDir.appendingPathComponent("tr_align-777001.ttml")
  )
  harness.aligner.setResult(.unchanged)
  let tick3 = tick2.addingTimeInterval(5)
  harness.reader.signature = makeAlignSig(400)
  harness.reader.episodes = [makeAlignedEpisode(playhead: 80, lastPlayed: tick3)]
  harness.coordinator.tick(now: tick3)
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()

  #expect(harness.http.supplementBodies().count == 3)
  #expect(harness.aligner.recordedPlayheads() == [10.0, 80.0])
  let secondLyrics = try #require(
    try decodeJSON(harness.http.supplementBodies()[2])["lyrics"] as? [String: Any]
  )
  #expect((secondLyrics["lines"] as? [[String: Any]])?.first?["ms"] as? Int == 10_000)
}

@Test @MainActor func coordinatorDegradesToUntimedOnDriftedUnaligned() async throws {
  let harness = try makeAlignHarness(prefix: "podcasts-align-untimed", result: .driftedUnaligned)
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeAlignSig(200)
  harness.reader.episodes = [makeAlignedEpisode(playhead: 10, lastPlayed: tick1, withNotes: false)]
  harness.coordinator.tick(now: tick1)
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()

  // With no notes, only the untimed fallback payload is published.
  #expect(harness.http.supplementBodies().count == 1)
  let lyrics = try decodeLyrics(harness.http.supplementBodies()[0])
  #expect(lyrics["kind"] as? String == "untimed" && lyrics["text"] as? String == "Hello")
}

@Test @MainActor func coordinatorPublishesNotesImmediatelyAndCancelsAlignmentOnStopped()
  async throws
{
  let harness = try makeAlignHarness(
    prefix: "podcasts-align-cancel",
    result: .aligned(offsetMs: 3000),
    delayNanoseconds: 50_000_000
  )
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  let episode = makeAlignedEpisode(playhead: 10, lastPlayed: startTime)
  let playingEvent = NowPlayingEvent(
    episode: episode,
    playId: "play-cancel-1",
    state: .playing,
    positionSeconds: 10,
    measuredAt: startTime.timeIntervalSince1970
  )
  harness.coordinator.publishSupplementIfNeeded(for: playingEvent)
  let inFlightTask = try #require(harness.coordinator.alignmentTask)

  // Notes-only supplement publishes immediately without waiting for alignment.
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)
  let immediateObj = try decodeJSON(harness.http.supplementBodies()[0])
  #expect(immediateObj["episode_notes"] as? String == "Episode notes.")
  #expect(immediateObj["lyrics"] == nil)

  let stoppedEvent = NowPlayingEvent(
    episode: episode,
    playId: "play-cancel-1",
    state: .stopped,
    positionSeconds: 10,
    measuredAt: startTime.timeIntervalSince1970 + 1
  )
  harness.coordinator.publishSupplementIfNeeded(for: stoppedEvent)
  await inFlightTask.value
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.http.supplementBodies().count == 1)
}

@Test @MainActor func coordinatorReusesAlignmentOnModeToggleAndSkipsWhenOff() async throws {
  let modeBox = LockedAlignMode(.off)
  let harness = try makeAlignHarness(
    prefix: "podcasts-align-tmode",
    result: .aligned(offsetMs: 4000),
    transcriptModeProvider: { modeBox.current() }
  )
  defer { try? FileManager.default.removeItem(at: harness.dir) }

  let startTime = Date(timeIntervalSince1970: 1_750_000_000)
  harness.coordinator.tick(now: startTime)

  // Tick 1 (.off): notes-only, zero Shazam alignment calls.
  let tick1 = startTime.addingTimeInterval(10)
  harness.reader.signature = makeAlignSig(200)
  harness.reader.episodes = [makeAlignedEpisode(playhead: 10, lastPlayed: tick1)]
  harness.coordinator.tick(now: tick1)
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.aligner.recordedPlayheads().isEmpty && harness.http.supplementBodies().count == 1)

  // Toggle .off -> .words on unchanged-DB tick: runs alignment once and includes words.
  modeBox.set(.words)
  harness.coordinator.tick(now: tick1.addingTimeInterval(2))
  await harness.coordinator.waitForAlignment()
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.aligner.recordedPlayheads() == [10.0])
  let wordsLines = try #require(
    try decodeLyrics(harness.http.supplementBodies()[1])["lines"] as? [[String: Any]]
  )
  #expect(wordsLines[0]["ms"] as? Int == 14_000 && wordsLines[0]["words"] != nil)

  // Toggle .words -> .lines on unchanged-DB tick: reuses cached alignment (zero re-alignment).
  modeBox.set(.lines)
  harness.coordinator.tick(now: tick1.addingTimeInterval(4))
  await harness.supplementSink.waitUntilIdle()
  #expect(harness.aligner.recordedPlayheads() == [10.0])
  let linesOnly = try #require(
    try decodeLyrics(harness.http.supplementBodies()[2])["lines"] as? [[String: Any]]
  )
  #expect(linesOnly[0]["ms"] as? Int == 14_000 && linesOnly[0]["words"] == nil)

  // Toggle .lines -> .off on unchanged-DB tick: publishes clearLyrics ("kind": "none").
  modeBox.set(.off)
  harness.coordinator.tick(now: tick1.addingTimeInterval(6))
  await harness.supplementSink.waitUntilIdle()
  #expect(try decodeLyrics(harness.http.supplementBodies()[3])["kind"] as? String == "none")
}
