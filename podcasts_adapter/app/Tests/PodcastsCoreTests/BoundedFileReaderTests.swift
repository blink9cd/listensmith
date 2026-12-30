import Foundation
import Testing

@testable import PodcastsCore

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

@Test func boundedFileReaderReadsRegularFilesAndRejectsInvalidOrOversizeInputs() throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-bounded-reader-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  // Regular file within limit.
  let smallFile = dir.appendingPathComponent("small.txt")
  let payload = Data("hello".utf8)
  try payload.write(to: smallFile)
  #expect(BoundedFileReader.readData(at: smallFile, maxBytes: 5) == payload)
  let withMtime = try #require(BoundedFileReader.readDataWithMtime(at: smallFile, maxBytes: 10))
  #expect(withMtime.data == payload)
  #expect(withMtime.modifiedAt.timeIntervalSince1970 > 0)

  // Empty regular file (0 bytes) returns empty Data.
  let emptyFile = dir.appendingPathComponent("empty.txt")
  try Data().write(to: emptyFile)
  #expect(BoundedFileReader.readData(at: emptyFile, maxBytes: 0) == Data())

  // Oversize file is rejected.
  #expect(BoundedFileReader.readData(at: smallFile, maxBytes: 4) == nil)
  #expect(BoundedFileReader.readDataWithMtime(at: smallFile, maxBytes: 4) == nil)

  // Negative maxBytes is rejected.
  #expect(BoundedFileReader.readData(at: smallFile, maxBytes: -1) == nil)

  // Missing file is rejected.
  let missingFile = dir.appendingPathComponent("missing.txt")
  #expect(BoundedFileReader.readData(at: missingFile, maxBytes: 1024) == nil)

  // Directory is rejected.
  let subDir = dir.appendingPathComponent("subdir", isDirectory: true)
  try FileManager.default.createDirectory(at: subDir, withIntermediateDirectories: true)
  #expect(BoundedFileReader.readData(at: subDir, maxBytes: 1024) == nil)

  // Symlink is rejected via O_NOFOLLOW.
  let symlinkFile = dir.appendingPathComponent("link.txt")
  try FileManager.default.createSymbolicLink(at: symlinkFile, withDestinationURL: smallFile)
  #expect(BoundedFileReader.readData(at: symlinkFile, maxBytes: 1024) == nil)
  #expect(BoundedFileReader.readDataWithMtime(at: symlinkFile, maxBytes: 1024) == nil)

  // Named pipe (FIFO) is rejected without blocking via O_NONBLOCK + S_IFREG check.
  let fifo = dir.appendingPathComponent("pipe.fifo")
  #expect(mkfifo(fifo.path, 0o600) == 0)
  #expect(BoundedFileReader.readDataWithMtime(at: fifo, maxBytes: 1024) == nil)
}

private struct InvalidBatchMatcher: ShazamSliceMatching {
  func matchSliceOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStartSeconds: Double,
    sliceDurationSeconds: Double
  ) async -> Double? {
    nil
  }

  func matchFirstOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStarts: [Double],
    sliceDurationSeconds: Double
  ) async -> (sliceStart: Double, canonicalOffset: Double)? {
    (sliceStart: 120.0, canonicalOffset: -5.0)
  }
}

@Test func shazamTranscriptAlignerRejectsInvalidBatchMatchResult() async throws {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("podcasts-batch-invalid-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: dir) }

  let cacheDir = dir.appendingPathComponent("Library/Cache", isDirectory: true)
  let sigDir = dir.appendingPathComponent(
    "Library/Cache/Assets/ShazamSignatures",
    isDirectory: true
  )
  try FileManager.default.createDirectory(at: sigDir, withIntermediateDirectories: true)
  try Data([1]).write(to: cacheDir.appendingPathComponent("ep-1.mp3"))
  try Data([2]).write(to: sigDir.appendingPathComponent("tr_1-42.shazamsignature"))

  let episode = EpisodeRow(
    uuid: "ep-1",
    storeTrackId: 42,
    episodeTitle: "Episode",
    showTitle: "Show",
    durationSeconds: 1860.0,
    playheadSeconds: 120.0,
    playState: 1,
    playCount: 0,
    manuallySet: false,
    lastDatePlayedUnix: 1_750_000_000,
    transcriptIdentifier: "tr_1"
  )
  let transcript = TimedTranscript(
    lines: [TranscriptLine(ms: 1000, end: 2000, text: "Line")],
    durationSeconds: 1800.0
  )
  let aligner = ShazamTranscriptAligner(containerURL: dir, matcher: InvalidBatchMatcher())
  let result = await aligner.align(episode: episode, transcript: transcript, playheadSeconds: 120.0)
  #expect(result == .driftedUnaligned)
}
