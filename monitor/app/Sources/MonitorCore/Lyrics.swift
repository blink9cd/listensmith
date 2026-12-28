import Foundation

/// One timed word inside a lyric line, present when the relay parsed TTML or enhanced LRC.
public struct TimedWord: Equatable, Sendable, Decodable {
  /// The word's start, in milliseconds into the track.
  public let milliseconds: Double
  /// Optional explicit end, in milliseconds into the track.
  public let endMilliseconds: Double?
  /// The word's text, as the relay sent it.
  public let text: String

  enum CodingKeys: String, CodingKey {
    case text
    case milliseconds = "ms"
    case endMilliseconds = "end"
  }

  /// A word starting at `milliseconds` (optionally ending at `endMilliseconds`) saying `text`.
  public init(milliseconds: Double, endMilliseconds: Double? = nil, text: String) {
    self.milliseconds = milliseconds
    self.endMilliseconds = endMilliseconds
    self.text = text
  }
}

/// One timed line of lyrics: when it starts, what it says, and optional per-word stamps.
public struct TimedLine: Equatable, Sendable, Decodable {
  /// The line's start, in milliseconds into the track.
  public let milliseconds: Double
  /// The line's text, as the relay sent it.
  public let text: String
  /// Optional per-word timing stamps when supplied by the relay.
  public let words: [TimedWord]?

  /// The relay's `ms` key carries the start.
  enum CodingKeys: String, CodingKey {
    case text
    case milliseconds = "ms"
    case words
  }

  /// A line starting at `milliseconds` that says `text` with optional `words`.
  public init(milliseconds: Double, text: String, words: [TimedWord]? = nil) {
    self.milliseconds = milliseconds
    self.text = text
    self.words = words
  }
}

/// The relay's answer to `/lyrics/<key>`: timed lines, plain text, or nothing.
public enum LyricsDoc: Equatable, Sendable {
  /// Lines with start stamps, in the order the relay sent them.
  case timed([TimedLine])
  /// Lyrics without stamps.
  case untimed(String)
  /// The relay has no lyrics for the track.
  case none

  /// The wire shape: a kind and whichever of the lines or the text it carries.
  private struct Wire: Decodable {
    let kind: String
    let lines: [TimedLine]?
    let text: String?
  }

  /// The answer in `data`, or nil when it is malformed JSON, its kind is missing or unknown,
  /// a timed answer has no lines array, an untimed one has no text, or any line lacks its
  /// stamp or text: a partial answer is refused rather than guessed at.
  public static func decode(_ data: Data) -> LyricsDoc? {
    guard let wire = try? JSONDecoder().decode(Wire.self, from: data) else { return nil }
    switch wire.kind {
    case "timed": return wire.lines.map { .timed($0) }
    case "untimed": return wire.text.map { .untimed($0) }
    case "none": return LyricsDoc.none
    default: return nil
    }
  }
}

/// Which timed line is current, ported from the live page's `lyrics.js` and the stamps its
/// `lyrics_pane.js` builds, so the menu bar follows the same line the page highlights.
///
/// The lyrics never decide that a track has ended: past the last line
/// the outro's gap mark is current, and the end mark only while the relay's view says
/// `ended`, whatever the position.
public enum LyricsTiming {
  /// The outro's lead after the last line when a song has too few lines to measure a gap.
  public static let outroGapFallbackMs: Double = 4000
  /// How early a sung line becomes current before its stamp, matching `lyrics.js`'s
  /// `LINE_LEAD_MS`. Clamped to half the gap from the previous stamp so rapid lines never
  /// overlap, and never applied to wordless marks (intro/gap/outro).
  public static let lineLeadMs: Double = 500
  /// The stamps are in milliseconds; the track's position is in seconds.
  public static let millisecondsPerSecond: Double = 1000

  /// `seconds` on the stamps' millisecond scale.
  public static func milliseconds(_ seconds: Double) -> Double {
    seconds * millisecondsPerSecond
  }

  /// When the outro's gap after the last line starts: the last line's start plus the median
  /// gap between consecutive starts, or plus the fallback when there are fewer than two
  /// lines (counting from 0 when there are none) or the median is not above zero, so the
  /// last line is always current at its own moment, as on the live page.
  public static func outroGapMs(_ lines: [TimedLine]) -> Double {
    let last = lines.last?.milliseconds ?? 0
    guard lines.count >= 2 else { return last + outroGapFallbackMs }
    let gaps = zip(lines.dropFirst(), lines).map { $0.milliseconds - $1.milliseconds }
    let gap = median(gaps)
    return last + (gap > 0 ? gap : outroGapFallbackMs)
  }

  /// The median of `values`, which must not be empty; the mean of the middle two when their
  /// count is even.
  static func median(_ values: [Double]) -> Double {
    let sorted = values.sorted()
    let middle = sorted.count / 2
    if sorted.count % 2 == 1 { return sorted[middle] }
    return (sorted[middle - 1] + sorted[middle]) / 2
  }

  /// Whether `text` has no words, so its line draws a mark.
  static func isWordless(_ text: String) -> Bool {
    text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  /// `lines` as shown, with the intro the live page draws too: every
  /// line before the first sung one folds into one wordless stamp at 0:00, which is also added
  /// when the first sung line starts late. A song sung from 0:00, or with no sung line, is
  /// left as it is.
  public static func withIntro(_ lines: [TimedLine]) -> [TimedLine] {
    guard let firstSung = lines.firstIndex(where: { !isWordless($0.text) }),
      firstSung > 0 || lines[firstSung].milliseconds > 0
    else { return lines }
    return [TimedLine(milliseconds: 0, text: "")] + lines[firstSung...]
  }

  /// The index of the first sung line of `shown`: every wordless line before it is the intro,
  /// drawn as the start mark. With no sung line there is no intro, so 0.
  static func firstSungIndex(_ shown: [TimedLine]) -> Int {
    shown.firstIndex { !isWordless($0.text) } ?? 0
  }

  /// The lines as shown, then the outro's wordless gap stamp when the last shown line is
  /// sung: the list the current index runs over. A last line already wordless is the outro
  /// itself, so nothing is added after it. The outro stamp is timed from the lines as given,
  /// so the intro never moves it. No stamp stands for the end, which only `ended` shows.
  public static func stamps(_ lines: [TimedLine]) -> [TimedLine] {
    let shown = withIntro(lines)
    guard let last = shown.last, !isWordless(last.text) else { return shown }
    return shown + [TimedLine(milliseconds: outroGapMs(lines), text: "")]
  }

  /// When `stamps[index]` becomes current, applying `leadMs` to sung lines while leaving
  /// wordless marks on their own stamps and clamping tight gaps to half the distance from
  /// the previous stamp.
  public static func lineStartMs(
    _ stamps: [TimedLine], at index: Int, leadMs: Double = lineLeadMs
  ) -> Double {
    let stamp = stamps[index]
    if isWordless(stamp.text) { return stamp.milliseconds }
    let maxLead =
      index == 0
      ? max(0, stamp.milliseconds)
      : max(0, stamp.milliseconds - stamps[index - 1].milliseconds) / 2
    return stamp.milliseconds - min(leadMs, maxLead)
  }

  /// The index of the last stamp whose effective start is at or before `position`, else -1.
  /// The relay sends the stamps in order, so the scan stops at the first later one, as the
  /// page's does.
  public static func currentIndex(_ stamps: [TimedLine], atMilliseconds position: Double) -> Int {
    var found = -1
    for index in stamps.indices {
      if lineStartMs(stamps, at: index) > position { break }
      found = index
    }
    return found
  }

  /// The menu bar's content at `position`: the end mark whenever the relay says `ended`;
  /// otherwise the current line trimmed of surrounding whitespace, the start mark before the
  /// first sung line, and the gap mark on a wordless line after it, the outro's included.
  public static func barContent(
    _ lines: [TimedLine], atMilliseconds position: Double, ended: Bool
  ) -> LyricContent {
    if ended { return .mark(.end) }
    let shown = stamps(lines)
    let index = currentIndex(shown, atMilliseconds: position)
    guard index >= 0 else { return .mark(.start) }
    let text = shown[index].text.trimmingCharacters(in: .whitespacesAndNewlines)
    return row(text, intro: index < firstSungIndex(shown))
  }

  /// The menu box's rows: one per stamp, the outro's gap included, then the end mark, always
  /// last.
  public static func boxRows(_ lines: [TimedLine]) -> [LyricContent] {
    let shown = stamps(lines)
    let firstSung = firstSungIndex(shown)
    return shown.enumerated().map { row($0.element.text, intro: $0.offset < firstSung) }
      + [.mark(.end)]
  }

  /// The box's current row at `position`: the end row, last, whenever the relay says
  /// `ended`; otherwise the current stamp's row, or nil before the first stamp.
  public static func boxCurrent(
    _ lines: [TimedLine], atMilliseconds position: Double, ended: Bool
  ) -> Int? {
    let shown = stamps(lines)
    if ended { return shown.count }
    let index = currentIndex(shown, atMilliseconds: position)
    return index >= 0 ? index : nil
  }

  /// `text` as a row: the start mark when wordless in the `intro`, else the gap mark, so no
  /// row is ever empty; otherwise the line unchanged.
  static func row(_ text: String, intro: Bool) -> LyricContent {
    guard isWordless(text) else { return .line(text) }
    return .mark(intro ? .start : .gap)
  }

  /// The effective start of the first stamp strictly after `position`, when the bar's text
  /// may next change, or nil when no stamp is left.
  public static func nextChangeMs(_ stamps: [TimedLine], afterMilliseconds position: Double)
    -> Double?
  {
    stamps.indices.lazy.map { lineStartMs(stamps, at: $0) }.first { $0 > position }
  }
}
