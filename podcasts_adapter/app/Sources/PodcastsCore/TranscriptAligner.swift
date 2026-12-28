import Foundation

/// Result of checking and optionally aligning a canonical TTML transcript against local audio.
public enum TranscriptAlignmentResult: Equatable, Sendable {
  /// Transcript timestamps should be shifted by `offsetMs` to match local DAI audio.
  case aligned(offsetMs: Int)
  /// Episode and transcript durations match within tolerance; no shift is needed.
  case unchanged
  /// Durations diverge (or cannot be verified) and offline Shazam matching could not align.
  case driftedUnaligned
}

/// Offline audio-slice matcher comparing a local episode audio slice against a cached reference
/// Shazam signature.
public protocol ShazamSliceMatching: Sendable {
  /// Returns the canonical `matchOffset` in seconds inside `signatureURL` corresponding to
  /// `sliceStartSeconds` in `audioURL`, or `nil` when no match is found.
  func matchSliceOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStartSeconds: Double,
    sliceDurationSeconds: Double
  ) async -> Double?

  /// Probes `sliceStarts` in order and returns the first valid `(sliceStart, canonicalOffset)`
  /// match, or `nil` when none matches.
  func matchFirstOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStarts: [Double],
    sliceDurationSeconds: Double
  ) async -> (sliceStart: Double, canonicalOffset: Double)?
}

extension ShazamSliceMatching {
  /// Default implementation probing each slice via `matchSliceOffsetSeconds`.
  public func matchFirstOffsetSeconds(
    audioURL: URL,
    signatureURL: URL,
    sliceStarts: [Double],
    sliceDurationSeconds: Double
  ) async -> (sliceStart: Double, canonicalOffset: Double)? {
    for sliceStart in sliceStarts {
      if let canonicalOffset = await matchSliceOffsetSeconds(
        audioURL: audioURL,
        signatureURL: signatureURL,
        sliceStartSeconds: sliceStart,
        sliceDurationSeconds: sliceDurationSeconds
      ),
        ShazamTranscriptAligner.isValidMatch(
          sliceStart: sliceStart,
          canonicalOffset: canonicalOffset
        )
      {
        return (sliceStart, canonicalOffset)
      }
    }
    return nil
  }
}

/// Locates cached Apple Podcasts audio files and Shazam reference signatures with traversal and
/// symlink-escape guards.
public enum ShazamAssetLocator {
  /// Audio file extensions checked inside `<containerURL>/Library/Cache`.
  public static let audioExtensions = ["mp3", "m4a", "aac", "mp4"]

  private static let cacheRelativeDir = "Library/Cache"
  private static let signaturesRelativeDir = "Library/Cache/Assets/ShazamSignatures"

  /// Resolves the first existing `<containerURL>/Library/Cache/<episodeUUID>.<ext>` file,
  /// rejecting invalid names, traversal components, directories, and symlink escapes.
  public static func resolveAudioURL(containerURL: URL, episodeUUID: String) -> URL? {
    guard !episodeUUID.isEmpty,
      !episodeUUID.contains("/"),
      !episodeUUID.contains("\0"),
      !episodeUUID.contains("..")
    else { return nil }

    let cacheRoot =
      containerURL
      .appendingPathComponent(cacheRelativeDir, isDirectory: true)
      .standardizedFileURL
      .resolvingSymlinksInPath()
    for ext in audioExtensions {
      if let found = resolveContainedFile(root: cacheRoot, name: "\(episodeUUID).\(ext)") {
        return found
      }
    }
    return nil
  }

  /// Resolves
  /// `<containerURL>/Library/Cache/Assets/ShazamSignatures/<transcriptIdentifier>-<storeTrackId>.shazamsignature`,
  /// rejecting invalid inputs, traversal components, symlink escapes, and missing files.
  public static func resolveSignatureURL(
    containerURL: URL,
    transcriptIdentifier: String,
    storeTrackId: Int64
  ) -> URL? {
    guard !transcriptIdentifier.isEmpty,
      storeTrackId > 0,
      !transcriptIdentifier.hasPrefix("/"),
      !transcriptIdentifier.contains("\0"),
      !transcriptIdentifier.split(separator: "/").contains("..")
    else { return nil }

    let sigRoot =
      containerURL
      .appendingPathComponent(signaturesRelativeDir, isDirectory: true)
      .standardizedFileURL
      .resolvingSymlinksInPath()
    return resolveContainedFile(
      root: sigRoot,
      name: "\(transcriptIdentifier)-\(storeTrackId).shazamsignature"
    )
  }

  private static func resolveContainedFile(root: URL, name: String) -> URL? {
    let candidate = root.appendingPathComponent(name).standardizedFileURL.resolvingSymlinksInPath()
    guard candidate.path.hasPrefix(root.path + "/") else { return nil }
    var isDirectory: ObjCBool = false
    guard FileManager.default.fileExists(atPath: candidate.path, isDirectory: &isDirectory),
      !isDirectory.boolValue
    else { return nil }
    return candidate
  }
}

/// Aligns a canonical TTML transcript to the user's locally playing episode audio.
public protocol TranscriptAligning: Sendable {
  /// Determines whether `transcript` matches `episode` as-is, needs a millisecond offset shift,
  /// or must degrade to untimed text.
  func align(
    episode: EpisodeRow,
    transcript: TimedTranscript,
    playheadSeconds: Double
  ) async -> TranscriptAlignmentResult
}

/// Offline ShazamKit-backed DAI transcript aligner.
public struct ShazamTranscriptAligner: TranscriptAligning {
  /// Maximum duration delta (seconds) treated as non-drifted without audio matching.
  public static let maxNoDriftSeconds: Double = 5.0
  /// Duration (seconds) of each audio slice sampled around the playhead.
  public static let sliceDurationSeconds: Double = 6.0
  /// Probe offsets (seconds) relative to the playhead to step past mid-roll ad breaks.
  public static let probeOffsetsSeconds: [Double] = [0.0, 30.0, -30.0, 90.0, -90.0]

  private static let tailMarginSeconds: Double = 6.0

  private let containerURL: URL
  private let matcher: any ShazamSliceMatching

  public init(
    containerURL: URL,
    matcher: any ShazamSliceMatching = LiveShazamSliceMatcher()
  ) {
    self.containerURL = containerURL
    self.matcher = matcher
  }

  public func align(
    episode: EpisodeRow,
    transcript: TimedTranscript,
    playheadSeconds: Double
  ) async -> TranscriptAlignmentResult {
    if let epDur = episode.durationSeconds,
      let trDur = transcript.effectiveDurationSeconds,
      epDur.isFinite,
      epDur > 0,
      abs(epDur - trDur) <= Self.maxNoDriftSeconds
    {
      return .unchanged
    }

    guard let transcriptIdentifier = episode.transcriptIdentifier,
      let storeTrackId = episode.storeTrackId,
      let audioURL = ShazamAssetLocator.resolveAudioURL(
        containerURL: containerURL,
        episodeUUID: episode.uuid
      ),
      let signatureURL = ShazamAssetLocator.resolveSignatureURL(
        containerURL: containerURL,
        transcriptIdentifier: transcriptIdentifier,
        storeTrackId: storeTrackId
      )
    else {
      return .driftedUnaligned
    }

    var attemptedStarts: Set<Double> = []
    var sliceStarts: [Double] = []
    for delta in Self.probeOffsetsSeconds {
      var sliceStart = max(0.0, playheadSeconds + delta)
      if let epDur = episode.durationSeconds, epDur > Self.tailMarginSeconds {
        sliceStart = min(sliceStart, epDur - Self.tailMarginSeconds)
      }
      if attemptedStarts.insert(sliceStart).inserted {
        sliceStarts.append(sliceStart)
      }
    }

    guard
      let match = await matcher.matchFirstOffsetSeconds(
        audioURL: audioURL,
        signatureURL: signatureURL,
        sliceStarts: sliceStarts,
        sliceDurationSeconds: Self.sliceDurationSeconds
      ),
      Self.isValidMatch(sliceStart: match.sliceStart, canonicalOffset: match.canonicalOffset)
    else {
      return .driftedUnaligned
    }
    let offsetMs = Int(((match.sliceStart - match.canonicalOffset) * 1000.0).rounded())
    return .aligned(offsetMs: offsetMs)
  }

  internal static func isValidMatch(sliceStart: Double, canonicalOffset: Double) -> Bool {
    guard canonicalOffset.isFinite, canonicalOffset >= 0 else {
      return false
    }
    let offsetSeconds = sliceStart - canonicalOffset
    return offsetSeconds.isFinite
      && abs(offsetSeconds) <= Double(TTMLParser.maxTimestampMs) / 1000.0
  }
}
