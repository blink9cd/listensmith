import Foundation
import Testing

@testable import PodcastsCore

private func makeShazamFixtureDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  let cacheDir = dir.appendingPathComponent("Library/Cache", isDirectory: true)
  let sigDir = dir.appendingPathComponent(
    "Library/Cache/Assets/ShazamSignatures",
    isDirectory: true
  )
  try FileManager.default.createDirectory(at: sigDir, withIntermediateDirectories: true)
  try Data([1]).write(to: cacheDir.appendingPathComponent("ep-dai-1.mp3"))
  try Data([2]).write(to: sigDir.appendingPathComponent("tr_ep1-900001.shazamsignature"))
  return dir
}

@Test func shazamTranscriptAlignerRetriesAdBreakAndDedupesStarts() async throws {
  let dir = try makeShazamFixtureDir(prefix: "podcasts-shazam-retry")
  defer { try? FileManager.default.removeItem(at: dir) }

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
}

@Test func shazamTranscriptAlignerClampsTailAndHandlesOverflowOffset() async throws {
  let dir = try makeShazamFixtureDir(prefix: "podcasts-shazam-bounds")
  defer { try? FileManager.default.removeItem(at: dir) }

  let transcript = TimedTranscript(
    lines: [TranscriptLine(ms: 1000, end: 2000, text: "Line")],
    durationSeconds: 1800.0
  )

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
