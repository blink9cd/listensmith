import Foundation

extension TimedTranscript {
  /// Default maximum UTF-8 byte length for untimed transcript fallback (`256 KiB`).
  public static let defaultMaxUntimedBytes = 256 * 1024

  /// Authoritative transcript duration in seconds, falling back to the final line timestamp.
  public var effectiveDurationSeconds: Double? {
    if let durationSeconds, durationSeconds.isFinite, durationSeconds > 0 {
      return durationSeconds
    }
    return (lines.last?.end ?? lines.last?.ms).map { Double($0) / 1000.0 }
  }

  /// Returns a copy with every line and word timestamp shifted by `offsetMs`, clamped to
  /// `0...TTMLParser.maxTimestampMs` while preserving monotonic order and `end >= ms`.
  public func shifted(byOffsetMs offsetMs: Int) -> TimedTranscript {
    if offsetMs == 0 {
      return self
    }
    var shiftedLines: [TranscriptLine] = []
    shiftedLines.reserveCapacity(lines.count)
    var lastLineMs = 0

    for line in lines {
      let lineMs = Self.clampTimestamp(line.ms, offsetMs: offsetMs, minMs: lastLineMs)
      lastLineMs = lineMs
      let lineEnd = line.end.map { Self.clampTimestamp($0, offsetMs: offsetMs, minMs: lineMs) }

      var shiftedWords: [TranscriptWord] = []
      shiftedWords.reserveCapacity(line.words.count)
      var lastWordMs = lineMs
      for word in line.words {
        let wordMs = Self.clampTimestamp(word.ms, offsetMs: offsetMs, minMs: lastWordMs)
        lastWordMs = wordMs
        let wordEnd = word.end.map { Self.clampTimestamp($0, offsetMs: offsetMs, minMs: wordMs) }
        shiftedWords.append(
          TranscriptWord(ms: wordMs, end: wordEnd, text: word.text, space: word.space)
        )
      }

      shiftedLines.append(
        TranscriptLine(ms: lineMs, end: lineEnd, text: line.text, words: shiftedWords)
      )
    }

    return TimedTranscript(lines: shiftedLines, durationSeconds: durationSeconds)
  }

  /// Joins all line text with newlines, trims whitespace, and truncates safely on UTF-8 scalar
  /// boundaries to at most `maxBytes` bytes.
  public func plainText(maxBytes: Int = defaultMaxUntimedBytes) -> String? {
    guard maxBytes > 0 else {
      return nil
    }
    let joined =
      lines
      .map(\.text)
      .joined(separator: "\n")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    guard !joined.isEmpty else {
      return nil
    }
    if joined.utf8.count <= maxBytes {
      return joined
    }
    var usedBytes = 0
    var scalars = String.UnicodeScalarView()
    for scalar in joined.unicodeScalars {
      let scalarBytes = scalar.utf8.count
      if usedBytes + scalarBytes > maxBytes {
        break
      }
      scalars.append(scalar)
      usedBytes += scalarBytes
    }
    let truncated = String(scalars).trimmingCharacters(in: .whitespacesAndNewlines)
    return truncated.isEmpty ? nil : truncated
  }

  private static func clampTimestamp(_ value: Int, offsetMs: Int, minMs: Int) -> Int {
    let (sum, overflow) = value.addingReportingOverflow(offsetMs)
    if overflow {
      return offsetMs >= 0 ? TTMLParser.maxTimestampMs : minMs
    }
    return min(TTMLParser.maxTimestampMs, max(minMs, sum))
  }
}
