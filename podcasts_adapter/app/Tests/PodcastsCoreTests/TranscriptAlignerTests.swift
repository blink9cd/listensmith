import Foundation
import Testing

@testable import PodcastsCore

private final class StubSliceMatcher: ShazamSliceMatching, @unchecked Sendable {
  private let lock = NSLock()
  private let handler: @Sendable (Double) -> Double?
  private(set) var requestedStarts: [Double] = []

  init(handler: @escaping @Sendable (Double) -> Double?) {
    self.handler = handler
  }

  func matchSliceOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStartSeconds: Double,
    sliceDurationSeconds: Double
  ) async -> Double? {
    lock.withLock {
      requestedStarts.append(sliceStartSeconds)
    }
    return handler(sliceStartSeconds)
  }

  func recordedStarts() -> [Double] {
    lock.withLock { requestedStarts }
  }
}

private func makeAlignerEpisode(
  uuid: String = "ep-dai-1",
  storeTrackId: Int64? = 900_001,
  durationSeconds: Double? = 1860.0,
  transcriptIdentifier: String? = "tr_ep1"
) -> EpisodeRow {
  EpisodeRow(
    uuid: uuid,
    storeTrackId: storeTrackId,
    episodeTitle: "DAI Episode",
    showTitle: "Sample Show",
    durationSeconds: durationSeconds,
    playheadSeconds: 120.0,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: 1_750_000_000,
    transcriptIdentifier: transcriptIdentifier
  )
}

@Test func timedTranscriptShiftedHandlesZeroPositiveNegativeAndClamping() {
  let transcript = TimedTranscript(
    lines: [
      TranscriptLine(
        ms: 1000,
        end: 2500,
        text: "First",
        words: [
          TranscriptWord(ms: 1000, end: 1500, text: "First"),
          TranscriptWord(ms: 1600, end: 2500, text: "word"),
        ]
      ),
      TranscriptLine(
        ms: TTMLParser.maxTimestampMs - 500,
        end: TTMLParser.maxTimestampMs,
        text: "Last",
        words: [TranscriptWord(ms: TTMLParser.maxTimestampMs - 500, end: nil, text: "Last")]
      ),
    ],
    durationSeconds: 1800.0
  )

  #expect(transcript.shifted(byOffsetMs: 0) == transcript)

  let positive = transcript.shifted(byOffsetMs: 2000)
  #expect(positive.lines[0].ms == 3000)
  #expect(positive.lines[0].end == 4500)
  #expect(positive.lines[0].words[0].ms == 3000)
  #expect(positive.lines[0].words[1].end == 4500)
  #expect(positive.lines[1].ms == TTMLParser.maxTimestampMs)
  #expect(positive.lines[1].end == TTMLParser.maxTimestampMs)
  #expect(positive.lines[1].words[0].ms == TTMLParser.maxTimestampMs)
  #expect(positive.lines[1].words[0].end == nil)
  #expect(positive.durationSeconds == 1800.0)

  let negative = transcript.shifted(byOffsetMs: -2000)
  #expect(negative.lines[0].ms == 0)
  #expect(negative.lines[0].end == 500)
  #expect(negative.lines[0].words[0].ms == 0)
  #expect(negative.lines[0].words[0].end == 0)
  #expect(negative.lines[0].words[1].ms == 0)
  #expect(negative.lines[0].words[1].end == 500)
}

@Test func timedTranscriptPlainTextJoinsAndTruncatesUTF8Safely() {
  let transcript = TimedTranscript(lines: [
    TranscriptLine(ms: 0, text: "Hello"),
    TranscriptLine(ms: 1000, text: "caf\u{00E9} \u{1F600}"),
  ])
  #expect(transcript.plainText() == "Hello\ncaf\u{00E9} \u{1F600}")
  // "Hello\ncaf" = 9 bytes, "é" = 2 bytes (total 11), " " = 1 (12), emoji = 4 (16).
  #expect(transcript.plainText(maxBytes: 10) == "Hello\ncaf")
  #expect(transcript.plainText(maxBytes: 14) == "Hello\ncaf\u{00E9}")
  #expect(transcript.plainText(maxBytes: 0) == nil)

  let empty = TimedTranscript(lines: [TranscriptLine(ms: 0, text: "   ")])
  #expect(empty.plainText() == nil)

  let leadingEmoji = TimedTranscript(lines: [TranscriptLine(ms: 0, text: "\u{1F600}")])
  #expect(leadingEmoji.plainText(maxBytes: 2) == nil)
}

@Test func ttmlParserExtractsBodyDurationAndEffectiveDurationFallback() throws {
  let withDur = """
    <tt xmlns="http://www.w3.org/ns/ttml"
        xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body dur="12:34.500"><div><p>
        <span podcasts:unit="sentence" begin="1.000" end="2.500">Hello</span>
      </p></div></body>
    </tt>
    """
  let parsed = try #require(TTMLParser.parse(data: Data(withDur.utf8)))
  #expect(parsed.durationSeconds == 754.5)
  #expect(parsed.effectiveDurationSeconds == 754.5)

  let withoutDur = """
    <tt xmlns="http://www.w3.org/ns/ttml"
        xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body><div><p>
        <span podcasts:unit="sentence" begin="1.000" end="4.250">Hello</span>
      </p></div></body>
    </tt>
    """
  let fallbackEnd = try #require(TTMLParser.parse(data: Data(withoutDur.utf8)))
  #expect(fallbackEnd.durationSeconds == nil)
  #expect(fallbackEnd.effectiveDurationSeconds == 4.25)

  let msOnly = TimedTranscript(
    lines: [TranscriptLine(ms: 3500, end: nil, text: "Hi")],
    durationSeconds: 0.0
  )
  #expect(msOnly.effectiveDurationSeconds == 3.5)

  let empty = TimedTranscript(lines: [], durationSeconds: .nan)
  #expect(empty.effectiveDurationSeconds == nil)
}

@Test func supplementSerializerEncodesUntimedTranscriptAndHandlesOversize() throws {
  let emptyPayload = SupplementPayload(playId: "id-1", untimedTranscript: "")
  #expect(emptyPayload.isEmpty)

  let untimedOnly = SupplementPayload(playId: "ID-1", untimedTranscript: "Plain transcript text.")
  #expect(!untimedOnly.isEmpty)
  let encoded = try #require(try SupplementSerializer.encode(untimedOnly))
  let obj = try #require(try JSONSerialization.jsonObject(with: encoded) as? [String: Any])
  let lyrics = try #require(obj["lyrics"] as? [String: Any])
  #expect(lyrics["kind"] as? String == "untimed")
  #expect(lyrics["text"] as? String == "Plain transcript text.")

  // Oversize untimed with notes falls back to notes-only.
  let withNotes = SupplementPayload(
    playId: "id-2",
    episodeNotes: "Short notes",
    untimedTranscript: String(repeating: "word ", count: 200)
  )
  let fallbackData = try #require(try SupplementSerializer.encode(withNotes, maxBytes: 120))
  let fallbackObj = try #require(
    try JSONSerialization.jsonObject(with: fallbackData) as? [String: Any]
  )
  #expect(fallbackObj["episode_notes"] as? String == "Short notes")
  #expect(fallbackObj["lyrics"] == nil)

  // Oversize untimed without notes returns nil.
  #expect(try SupplementSerializer.encode(untimedOnly, maxBytes: 20) == nil)
}

@Test func shazamAssetLocatorResolvesAudioAndRejectsEscapes() throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-shazam-audio-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  let cacheDir = dir.appendingPathComponent("Library/Cache", isDirectory: true)
  try FileManager.default.createDirectory(at: cacheDir, withIntermediateDirectories: true)

  try Data([1, 2, 3]).write(to: cacheDir.appendingPathComponent("ep-m4a.m4a"))
  let resolvedM4A = ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "ep-m4a")
  #expect(resolvedM4A?.lastPathComponent == "ep-m4a.m4a")

  try Data([1, 2, 3]).write(to: cacheDir.appendingPathComponent("ep-mp3.mp3"))
  let resolvedMP3 = ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "ep-mp3")
  #expect(resolvedMP3?.lastPathComponent == "ep-mp3.mp3")

  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "missing") == nil)
  let dirAsAudio = cacheDir.appendingPathComponent("ep-dir.mp3", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsAudio, withIntermediateDirectories: true)
  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "ep-dir") == nil)

  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "") == nil)
  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "../escape") == nil)
  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "a/b") == nil)
  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "a\0b") == nil)

  let outsideFile = dir.appendingPathComponent("secret.mp3")
  try Data([9]).write(to: outsideFile)
  let escapeAudioLink = cacheDir.appendingPathComponent("ep-link.mp3")
  try FileManager.default.createSymbolicLink(at: escapeAudioLink, withDestinationURL: outsideFile)
  #expect(ShazamAssetLocator.resolveAudioURL(containerURL: dir, episodeUUID: "ep-link") == nil)
}

@Test func shazamAssetLocatorResolvesSignaturesAndRejectsEscapes() throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-shazam-sig-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  let sigDir = dir.appendingPathComponent(
    "Library/Cache/Assets/ShazamSignatures",
    isDirectory: true
  )
  try FileManager.default.createDirectory(at: sigDir, withIntermediateDirectories: true)

  let sigFile = sigDir.appendingPathComponent("tr_1-42.shazamsignature")
  try Data([4, 5, 6]).write(to: sigFile)
  let resolvedSig = ShazamAssetLocator.resolveSignatureURL(
    containerURL: dir,
    transcriptIdentifier: "tr_1",
    storeTrackId: 42
  )
  #expect(resolvedSig?.lastPathComponent == "tr_1-42.shazamsignature")

  let invalidCalls: [(String, Int64)] = [("", 42), ("tr_1", 0), ("../tr_1", 42), ("missing", 42)]
  for (identifier, trackId) in invalidCalls {
    #expect(
      ShazamAssetLocator.resolveSignatureURL(
        containerURL: dir,
        transcriptIdentifier: identifier,
        storeTrackId: trackId
      ) == nil
    )
  }

  let outsideFile = dir.appendingPathComponent("secret.sig")
  try Data([9]).write(to: outsideFile)
  let escapeSigLink = sigDir.appendingPathComponent("esc-42.shazamsignature")
  try FileManager.default.createSymbolicLink(at: escapeSigLink, withDestinationURL: outsideFile)
  #expect(
    ShazamAssetLocator.resolveSignatureURL(
      containerURL: dir,
      transcriptIdentifier: "esc",
      storeTrackId: 42
    ) == nil
  )
}

@Test func shazamTranscriptAlignerHandlesNoDriftMissingAndMatches() async throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-shazam-align-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  let cacheDir = dir.appendingPathComponent("Library/Cache", isDirectory: true)
  let sigDir = dir.appendingPathComponent(
    "Library/Cache/Assets/ShazamSignatures",
    isDirectory: true
  )
  try FileManager.default.createDirectory(at: sigDir, withIntermediateDirectories: true)

  let transcript = TimedTranscript(
    lines: [TranscriptLine(ms: 1000, end: 2000, text: "Line")],
    durationSeconds: 1800.0
  )

  // Duration within 5.0s -> .unchanged without touching matcher.
  let neverMatcher = StubSliceMatcher { _ in nil }
  let alignerNoDrift = ShazamTranscriptAligner(containerURL: dir, matcher: neverMatcher)
  let unchanged = await alignerNoDrift.align(
    episode: makeAlignerEpisode(durationSeconds: 1804.5),
    transcript: transcript,
    playheadSeconds: 120.0
  )
  #expect(unchanged == .unchanged)
  #expect(neverMatcher.recordedStarts().isEmpty)

  // Missing audio/sig -> .driftedUnaligned.
  let missingResult = await alignerNoDrift.align(
    episode: makeAlignerEpisode(durationSeconds: 1860.0),
    transcript: transcript,
    playheadSeconds: 120.0
  )
  #expect(missingResult == .driftedUnaligned)

  try Data([1]).write(to: cacheDir.appendingPathComponent("ep-dai-1.mp3"))
  try Data([2]).write(to: sigDir.appendingPathComponent("tr_ep1-900001.shazamsignature"))

  // First-slice match -> .aligned(offsetMs: +60_000).
  let firstMatcher = StubSliceMatcher { start in start - 60.0 }
  let alignerFirst = ShazamTranscriptAligner(containerURL: dir, matcher: firstMatcher)
  let firstAligned = await alignerFirst.align(
    episode: makeAlignerEpisode(durationSeconds: 1860.0),
    transcript: transcript,
    playheadSeconds: 120.0
  )
  #expect(firstAligned == .aligned(offsetMs: 60_000))
  #expect(firstMatcher.recordedStarts() == [120.0])
}

@Test func shazamTranscriptAlignerRetriesAdBreakDedupesAndHandlesAllMiss() async throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-shazam-retry-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  let cacheDir = dir.appendingPathComponent("Library/Cache", isDirectory: true)
  let sigDir = dir.appendingPathComponent(
    "Library/Cache/Assets/ShazamSignatures",
    isDirectory: true
  )
  try FileManager.default.createDirectory(at: sigDir, withIntermediateDirectories: true)
  try Data([1]).write(to: cacheDir.appendingPathComponent("ep-dai-1.mp3"))
  try Data([2]).write(to: sigDir.appendingPathComponent("tr_ep1-900001.shazamsignature"))

  let transcript = TimedTranscript(
    lines: [TranscriptLine(ms: 1000, end: 2000, text: "Line")],
    durationSeconds: 1800.0
  )

  // Ad break at playhead (120.0 misses, +30.0 = 150.0 matches).
  let retryMatcher = StubSliceMatcher { start in start == 150.0 ? 105.0 : nil }
  let alignerRetry = ShazamTranscriptAligner(containerURL: dir, matcher: retryMatcher)
  let retryAligned = await alignerRetry.align(
    episode: makeAlignerEpisode(durationSeconds: 1860.0),
    transcript: transcript,
    playheadSeconds: 120.0
  )
  #expect(retryAligned == .aligned(offsetMs: 45_000))
  #expect(retryMatcher.recordedStarts() == [120.0, 150.0])

  // Duplicate clamped starts at playhead == 0 and all-miss -> .driftedUnaligned.
  let allMissMatcher = StubSliceMatcher { _ in -1.0 }
  let alignerAllMiss = ShazamTranscriptAligner(containerURL: dir, matcher: allMissMatcher)
  let allMiss = await alignerAllMiss.align(
    episode: makeAlignerEpisode(durationSeconds: 100.0),
    transcript: transcript,
    playheadSeconds: 0.0
  )
  #expect(allMiss == .driftedUnaligned)
  #expect(allMissMatcher.recordedStarts() == [0.0, 30.0, 90.0])

  // Clamping near episode end (epDur = 50 -> max start = 44.0 with 6s tail margin).
  let tailMatcher = StubSliceMatcher { _ in nil }
  let alignerTail = ShazamTranscriptAligner(containerURL: dir, matcher: tailMatcher)
  _ = await alignerTail.align(
    episode: makeAlignerEpisode(durationSeconds: 50.0),
    transcript: transcript,
    playheadSeconds: 45.0
  )
  #expect(tailMatcher.recordedStarts() == [44.0, 15.0, 0.0])

  // Huge canonical offset exceeding TTMLParser.maxTimestampMs is ignored safely without overflow.
  let overflowMatcher = StubSliceMatcher { _ in Double(TTMLParser.maxTimestampMs) }
  let alignerOverflow = ShazamTranscriptAligner(containerURL: dir, matcher: overflowMatcher)
  let overflowResult = await alignerOverflow.align(
    episode: makeAlignerEpisode(durationSeconds: 1860.0),
    transcript: transcript,
    playheadSeconds: 120.0
  )
  #expect(overflowResult == .driftedUnaligned)

  // Exercise LiveShazamSliceMatcher initializer (live seam covered via coverage ignore).
  _ = LiveShazamSliceMatcher()
}
