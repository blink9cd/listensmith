import Foundation

/// A single word-level timing entry inside a `TranscriptLine`.
public struct TranscriptWord: Equatable, Sendable {
  // swiftlint:disable:next identifier_name
  public let ms: Int  // contract field name
  public let end: Int?
  public let text: String
  public let space: Bool

  // swiftlint:disable:next identifier_name
  public init(ms: Int, end: Int? = nil, text: String, space: Bool = true) {
    self.ms = ms
    self.end = end
    self.text = text
    self.space = space
  }
}

/// A single sentence-level timed transcript line with optional word timings.
public struct TranscriptLine: Equatable, Sendable {
  // swiftlint:disable:next identifier_name
  public let ms: Int  // contract field name
  public let end: Int?
  public let text: String
  public let words: [TranscriptWord]

  // swiftlint:disable:next identifier_name
  public init(ms: Int, end: Int? = nil, text: String, words: [TranscriptWord] = []) {
    self.ms = ms
    self.end = end
    self.text = text
    self.words = words
  }
}

/// Parsed timed transcript ready for `POST /1/now-playing-supplement`.
public struct TimedTranscript: Equatable, Sendable {
  public let lines: [TranscriptLine]
  public let durationSeconds: Double?

  public init(lines: [TranscriptLine], durationSeconds: Double? = nil) {
    self.lines = lines
    self.durationSeconds = durationSeconds
  }
}

/// Resolves and parses Apple Podcasts' cached TTML timed transcripts.
public enum TTMLParser {
  /// Maximum timestamp in milliseconds (24 days, matching `relay`'s contract limit).
  public static let maxTimestampMs = 2_073_600_000
  /// Maximum number of timed lines accepted in one transcript.
  public static let maxLines = 10_000
  /// Maximum TTML cache file size loaded into memory (16 MiB).
  public static let maxFileBytes = 16 * 1024 * 1024

  private static let ttmlRelativeDir = "Library/Cache/Assets/TTML"

  /// Resolves `<containerURL>/Library/Cache/Assets/TTML/<transcriptIdentifier>-<storeTrackId>.ttml`,
  /// rejecting invalid inputs, traversal components, and symlink escapes outside the TTML cache.
  public static func resolveTranscriptURL(
    containerURL: URL,
    transcriptIdentifier: String,
    storeTrackId: Int64
  ) -> URL? {
    guard !transcriptIdentifier.isEmpty,
      storeTrackId > 0,
      !transcriptIdentifier.hasPrefix("/"),
      !transcriptIdentifier.contains("\0"),
      !transcriptIdentifier.split(separator: "/").contains("..")
    else {
      return nil
    }

    let ttmlRoot =
      containerURL
      .appendingPathComponent(ttmlRelativeDir, isDirectory: true)
      .standardizedFileURL
      .resolvingSymlinksInPath()
    let candidate =
      ttmlRoot
      .appendingPathComponent("\(transcriptIdentifier)-\(storeTrackId).ttml")
      .standardizedFileURL
      .resolvingSymlinksInPath()
    let rootPrefix = ttmlRoot.path + "/"
    guard candidate.path.hasPrefix(rootPrefix) else {
      return nil
    }
    var isDirectory: ObjCBool = false
    if FileManager.default.fileExists(atPath: candidate.path, isDirectory: &isDirectory),
      isDirectory.boolValue
    {
      return nil
    }
    return candidate
  }

  /// Parses a TTML timestamp (`S[.mmm]`, `M:SS[.mmm]`, or `H:MM:SS[.mmm]`) into milliseconds.
  ///
  /// Returns `nil` for negative, malformed, non-finite, or out-of-range (`> maxTimestampMs`) values.
  public static func parseTimestampMs(_ raw: String) -> Int? {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else {
      return nil
    }
    let parts = trimmed.split(separator: ":", omittingEmptySubsequences: false)
    guard (1...3).contains(parts.count),
      let seconds = parseSeconds(parts[parts.count - 1])
    else {
      return nil
    }

    let totalSeconds: Double
    switch parts.count {
    case 1:
      totalSeconds = seconds
    case 2:
      guard let minutes = parseUnsignedInt(parts[0]) else { return nil }
      totalSeconds = Double(minutes) * 60.0 + seconds
    default:
      guard let hours = parseUnsignedInt(parts[0]),
        let minutes = parseUnsignedInt(parts[1])
      else {
        return nil
      }
      totalSeconds = Double(hours) * 3600.0 + Double(minutes) * 60.0 + seconds
    }

    let msDouble = totalSeconds * 1000.0
    guard msDouble.isFinite, msDouble >= 0, msDouble <= Double(maxTimestampMs) else {
      return nil
    }
    return Int(msDouble.rounded())
  }

  /// Parses Apple Podcasts TTML XML bytes into a validated `TimedTranscript`.
  ///
  /// Disables external entity resolution, trims per-word whitespace, enforces monotonic
  /// timestamps and `end >= ms`, caps output at `maxLines`, and returns `nil` on XML errors
  /// or when zero lines are extracted.
  public static func parse(data: Data) -> TimedTranscript? {
    let delegate = TTMLXMLDelegate()
    let parser = XMLParser(data: data)
    parser.shouldResolveExternalEntities = false
    parser.shouldProcessNamespaces = false
    parser.delegate = delegate
    let parsedOrCapped = parser.parse() || delegate.reachedLineCap
    guard parsedOrCapped, !delegate.rejectedEntity, !delegate.lines.isEmpty else {
      return nil
    }
    return TimedTranscript(lines: delegate.lines, durationSeconds: delegate.bodyDurationSeconds)
  }

  private static func parseUnsignedInt(_ part: Substring) -> Int? {
    guard !part.isEmpty, part.allSatisfy({ $0.isASCII && $0.isNumber }) else {
      return nil
    }
    return Int(part)
  }

  private static func parseSeconds(_ part: Substring) -> Double? {
    guard !part.isEmpty else {
      return nil
    }
    var dotCount = 0
    var digitCount = 0
    for char in part {
      if char == "." {
        dotCount += 1
        if dotCount > 1 {
          return nil
        }
      } else if char.isASCII && char.isNumber {
        digitCount += 1
      } else {
        return nil
      }
    }
    guard digitCount > 0, let value = Double(part), value.isFinite, value >= 0 else {
      return nil
    }
    return value
  }
}

private final class TTMLXMLDelegate: NSObject, XMLParserDelegate {
  private struct ActiveWord {
    let beginMs: Int
    let endMs: Int?
    var text: String = ""
  }

  private struct ParsedWord {
    let beginMs: Int
    let endMs: Int?
    let text: String
    let hasLeadingSpace: Bool
    let hasTrailingSpace: Bool
  }

  private struct ActiveSentence {
    let beginMs: Int
    let endMs: Int?
    let spaceBetweenWords: Bool
    var words: [ParsedWord] = []
    var lastWordMs: Int = 0
    var fallbackText: String = ""
  }

  var lines: [TranscriptLine] = []
  var bodyDurationSeconds: Double?
  var reachedLineCap = false
  var rejectedEntity = false
  private var lastLineMs: Int = 0
  private var spaceBetweenWordsStack: [Bool] = [true]
  private var currentSentence: ActiveSentence?
  private var sentenceSpanDepth: Int = 0
  private var currentWord: ActiveWord?
  private var wordSpanDepth: Int = 0

  func parser(
    _ parser: XMLParser,
    didStartElement elementName: String,
    namespaceURI: String?,
    qualifiedName qName: String?,
    attributes attributeDict: [String: String]
  ) {
    let inheritedSpace = spaceBetweenWordsStack[spaceBetweenWordsStack.count - 1]
    let spaceAttr =
      attributeDict["podcasts:spaceBetweenWords"] ?? attributeDict["spaceBetweenWords"]
    let effectiveSpace = spaceAttr.map { $0 != "false" } ?? inheritedSpace
    spaceBetweenWordsStack.append(effectiveSpace)

    if elementName == "body",
      let durRaw = attributeDict["dur"],
      let durMs = TTMLParser.parseTimestampMs(durRaw)
    {
      bodyDurationSeconds = Double(durMs) / 1000.0
      return
    }

    guard elementName == "span" else {
      return
    }
    let unit = attributeDict["podcasts:unit"] ?? attributeDict["unit"]

    if currentSentence == nil {
      if unit == "sentence",
        let beginRaw = attributeDict["begin"],
        let beginMs = TTMLParser.parseTimestampMs(beginRaw)
      {
        let endMs = attributeDict["end"].flatMap(TTMLParser.parseTimestampMs)
        currentSentence = ActiveSentence(
          beginMs: beginMs,
          endMs: endMs,
          spaceBetweenWords: effectiveSpace
        )
        sentenceSpanDepth = 1
      }
      return
    }

    sentenceSpanDepth += 1
    if currentWord == nil {
      if unit == "word",
        let beginRaw = attributeDict["begin"],
        let beginMs = TTMLParser.parseTimestampMs(beginRaw)
      {
        let endMs = attributeDict["end"].flatMap(TTMLParser.parseTimestampMs)
        currentWord = ActiveWord(beginMs: beginMs, endMs: endMs)
        wordSpanDepth = 1
      }
    } else {
      wordSpanDepth += 1
    }
  }

  func parser(_ parser: XMLParser, foundCharacters string: String) {
    if currentWord != nil {
      currentWord?.text.append(string)
    } else if currentSentence != nil {
      currentSentence?.fallbackText.append(string)
    }
  }

  func parser(
    _ parser: XMLParser,
    foundInternalEntityDeclarationWithName name: String,
    value: String?
  ) {
    rejectedEntity = true
    parser.abortParsing()
  }

  func parser(
    _ parser: XMLParser,
    didEndElement elementName: String,
    namespaceURI: String?,
    qualifiedName qName: String?
  ) {
    spaceBetweenWordsStack.removeLast()
    guard elementName == "span", var sentence = currentSentence else {
      return
    }

    if let word = currentWord {
      wordSpanDepth -= 1
      if wordSpanDepth == 0 {
        currentWord = nil
        finishCurrentWord(word, into: &sentence)
        currentSentence = sentence
      }
    }

    sentenceSpanDepth -= 1
    if sentenceSpanDepth == 0 {
      currentSentence = nil
      finishCurrentSentence(sentence, parser: parser)
    }
  }

  private func finishCurrentWord(_ word: ActiveWord, into sentence: inout ActiveSentence) {
    let trimmed = word.text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else {
      return
    }
    let hasLeadingSpace = word.text[word.text.startIndex].isWhitespace
    let hasTrailingSpace = word.text[word.text.index(before: word.text.endIndex)].isWhitespace
    let clampedMs = max(word.beginMs, sentence.lastWordMs)
    let end = word.endMs.map { max($0, clampedMs) }
    sentence.words.append(
      ParsedWord(
        beginMs: clampedMs,
        endMs: end,
        text: trimmed,
        hasLeadingSpace: hasLeadingSpace,
        hasTrailingSpace: hasTrailingSpace
      )
    )
    sentence.lastWordMs = clampedMs
  }

  private func finishCurrentSentence(_ sentence: ActiveSentence, parser: XMLParser) {
    let words = buildTranscriptWords(
      sentence.words,
      spaceBetweenWords: sentence.spaceBetweenWords
    )
    let text: String
    if !words.isEmpty {
      text = joinWords(words)
    } else {
      text = sentence.fallbackText.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    guard !text.isEmpty else {
      return
    }
    let clampedMs = max(sentence.beginMs, lastLineMs)
    let end = sentence.endMs.map { max($0, clampedMs) }
    lines.append(TranscriptLine(ms: clampedMs, end: end, text: text, words: words))
    lastLineMs = clampedMs
    if lines.count >= TTMLParser.maxLines {
      reachedLineCap = true
      parser.abortParsing()
    }
  }

  private func buildTranscriptWords(
    _ rawWords: [ParsedWord],
    spaceBetweenWords: Bool
  ) -> [TranscriptWord] {
    rawWords.enumerated().map { index, word in
      let space: Bool
      if spaceBetweenWords || index + 1 >= rawWords.count {
        space = true
      } else {
        space = word.hasTrailingSpace || rawWords[index + 1].hasLeadingSpace
      }
      return TranscriptWord(ms: word.beginMs, end: word.endMs, text: word.text, space: space)
    }
  }

  private func joinWords(_ words: [TranscriptWord]) -> String {
    var result = ""
    for (index, word) in words.enumerated() {
      result.append(word.text)
      if index + 1 < words.count && word.space {
        result.append(" ")
      }
    }
    return result
  }
}
