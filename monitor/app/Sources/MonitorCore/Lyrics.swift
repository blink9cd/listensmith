import Foundation

/// One timed line of lyrics: when it starts and what it says. The relay's per-word stamps
/// are not read, since the menu bar shows a line at a time.
public struct TimedLine: Equatable, Sendable, Decodable {
  /// The line's start, in milliseconds into the track.
  public let milliseconds: Double
  /// The line's text, as the relay sent it.
  public let text: String

  /// The relay's `ms` key carries the start.
  enum CodingKeys: String, CodingKey {
    case text
    case milliseconds = "ms"
  }

  /// A line starting at `milliseconds` that says `text`.
  public init(milliseconds: Double, text: String) {
    self.milliseconds = milliseconds
    self.text = text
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
public enum LyricsTiming {
  /// The end stamp's text: none, since the bar and the box know the end stamp by its place,
  /// last, and show the end mark for it.
  public static let endStampText = ""
  /// The end mark's lead when a song has too few lines to measure a gap.
  public static let endMarkFallbackMs: Double = 4000
  /// The stamps are in milliseconds; the track's position is in seconds.
  public static let millisecondsPerSecond: Double = 1000

  /// `seconds` on the stamps' millisecond scale.
  public static func milliseconds(_ seconds: Double) -> Double {
    seconds * millisecondsPerSecond
  }

  /// When the end mark after the last line starts: the last line's start plus the median
  /// gap between consecutive starts, or plus the fallback when there are fewer than two
  /// lines (counting from 0 when there are none).
  public static func endMarkMs(_ lines: [TimedLine]) -> Double {
    let last = lines.last?.milliseconds ?? 0
    guard lines.count >= 2 else { return last + endMarkFallbackMs }
    let gaps = zip(lines.dropFirst(), lines).map { $0.milliseconds - $1.milliseconds }
    return last + median(gaps)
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

  /// The lines as shown, followed by the end stamp, the list the current index runs over.
  /// The end stamp is timed from the lines as given, so the intro never moves it.
  public static func stamps(_ lines: [TimedLine]) -> [TimedLine] {
    withIntro(lines) + [TimedLine(milliseconds: endMarkMs(lines), text: endStampText)]
  }

  /// The index of the last stamp starting at or before `position`, else -1. The relay sends the
  /// stamps in order, so the scan stops at the first later one, as the page's does.
  public static func currentIndex(_ stamps: [TimedLine], atMilliseconds position: Double) -> Int {
    var found = -1
    for (index, stamp) in stamps.enumerated() {
      if stamp.milliseconds > position { break }
      found = index
    }
    return found
  }

  /// The menu bar's content at `position`: the current line trimmed of surrounding
  /// whitespace, the start mark before the first sung line, the gap mark on a wordless line
  /// after it, and the end mark once the end stamp is current.
  public static func barContent(_ lines: [TimedLine], atMilliseconds position: Double)
    -> LyricContent
  {
    let shown = withIntro(lines)
    let index = currentIndex(stamps(lines), atMilliseconds: position)
    guard index >= 0 else { return .mark(.start) }
    guard index < shown.count else { return .mark(.end) }
    let text = shown[index].text.trimmingCharacters(in: .whitespacesAndNewlines)
    return row(text, intro: index < firstSungIndex(shown))
  }

  /// The menu box's rows, one per stamp: each line as shown as a row, then the end mark.
  public static func boxRows(_ lines: [TimedLine]) -> [LyricContent] {
    let shown = withIntro(lines)
    let firstSung = firstSungIndex(shown)
    return shown.enumerated().map { row($0.element.text, intro: $0.offset < firstSung) }
      + [.mark(.end)]
  }

  /// `text` as a row: the start mark when wordless in the `intro`, else the gap mark, so no
  /// row is ever empty; otherwise the line unchanged.
  static func row(_ text: String, intro: Bool) -> LyricContent {
    guard isWordless(text) else { return .line(text) }
    return .mark(intro ? .start : .gap)
  }

  /// The start of the first stamp strictly after `position`, when the bar's text may next change,
  /// or nil when no stamp is left.
  public static func nextChangeMs(_ stamps: [TimedLine], afterMilliseconds position: Double)
    -> Double?
  {
    stamps.first { $0.milliseconds > position }?.milliseconds
  }
}
