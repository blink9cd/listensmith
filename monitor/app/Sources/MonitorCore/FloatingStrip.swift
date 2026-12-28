import Foundation

/// Width and height of the floating strip, in points.
public struct StripSize: Equatable, Sendable {
  /// Strip width in points.
  public let width: Double
  /// Strip height in points.
  public let height: Double

  /// Build a strip size from `width` and `height`.
  public init(width: Double, height: Double) {
    self.width = width
    self.height = height
  }
}

/// Top-left or bottom-left origin coordinates of the floating strip, in points.
public struct StripOrigin: Equatable, Sendable {
  /// Horizontal coordinate in screen points.
  public let originX: Double
  /// Vertical coordinate in screen points.
  public let originY: Double

  /// Build an origin from `originX` and `originY`.
  public init(originX: Double, originY: Double) {
    self.originX = originX
    self.originY = originY
  }
}

/// Visible screen rectangle used to clamp and center the floating strip.
public struct StripBounds: Equatable, Sendable {
  /// Left edge of the visible screen frame.
  public let minX: Double
  /// Bottom edge of the visible screen frame.
  public let minY: Double
  /// Width of the visible screen frame.
  public let width: Double
  /// Height of the visible screen frame.
  public let height: Double

  /// Build screen bounds from `minX`, `minY`, `width`, and `height`.
  public init(minX: Double, minY: Double, width: Double, height: Double) {
    self.minX = minX
    self.minY = minY
    self.width = width
    self.height = height
  }
}

/// One word in the floating desktop lyrics strip with its live fill fraction (`0...1`).
public struct FloatingStripWord: Equatable, Sendable {
  /// The word's display text.
  public let text: String
  /// Fill progress from `0` (not yet sung) to `1` (completed).
  public let fill: Double
  /// True on the single word currently being sung at this instant.
  public let isCurrent: Bool

  /// A word with its display `text`, clamped `fill` fraction, and `isCurrent` flag.
  public init(text: String, fill: Double, isCurrent: Bool = false) {
    self.text = text
    self.fill = fill
    self.isCurrent = isCurrent
  }
}

/// Two-line model drawn by the floating desktop lyrics strip (item 49).
public struct FloatingStripModel: Equatable, Sendable {
  /// Currently playing track title.
  public let trackTitle: String
  /// Currently playing artist name.
  public let artistName: String
  /// Current lyric line or instrumental mark.
  public let current: LyricContent
  /// Next upcoming lyric line or mark, or nil when at the final stamp.
  public let next: LyricContent?
  /// Smooth progress (`0...1`) across the current line's span.
  public let lineProgress: Double
  /// Per-word fill values when the current line carries word stamps; empty otherwise.
  public let words: [FloatingStripWord]

  /// Build a floating strip model for one playback instant.
  public init(
    trackTitle: String, artistName: String, current: LyricContent, next: LyricContent?,
    lineProgress: Double, words: [FloatingStripWord]
  ) {
    self.trackTitle = trackTitle
    self.artistName = artistName
    self.current = current
    self.next = next
    self.lineProgress = lineProgress
    self.words = words
  }
}

/// Pure logic for the floating desktop lyrics strip: visibility, 2-line selection,
/// word/line progress fills, and drag snap-to-center geometry.
public enum FloatingStrip {
  /// Distance in points within which a dragged strip snaps to exact horizontal center.
  public static let defaultSnapThreshold: Double = 24
  /// Default vertical distance above the bottom of the visible screen, in points.
  public static let defaultBottomMargin: Double = 72
  /// Fallback duration (ms) for a word with no explicit end and no following word.
  public static let fallbackWordDurationMs: Double = 450

  /// Current strip model for `latest` and `lyrics` at `now`, or nil whenever the strip
  /// should stay hidden (disabled, paused/idle/ended, no track, or no timed lyrics).
  public static func model(
    lyrics: LyricsState, latest: ArrivedView?, now: Double, enabled: Bool
  ) -> FloatingStripModel? {
    guard enabled, let latest, latest.view.state == .playing, !latest.view.ended,
      let track = latest.view.track, case .loaded(.timed(let lines)) = lyrics, !lines.isEmpty
    else { return nil }

    let shown = LyricsTiming.stamps(lines)
    let firstSung = LyricsTiming.firstSungIndex(shown)
    let positionMs = LyricsTiming.milliseconds(latest.position(at: now))
    let rawIndex = LyricsTiming.currentIndex(shown, atMilliseconds: positionMs)
    let index = max(0, rawIndex)
    let stamp = shown[index]
    let current = LyricsTiming.row(
      stamp.text.trimmingCharacters(in: .whitespacesAndNewlines), intro: index < firstSung)
    let next: LyricContent? =
      index + 1 < shown.count
      ? LyricsTiming.row(
        shown[index + 1].text.trimmingCharacters(in: .whitespacesAndNewlines),
        intro: index + 1 < firstSung)
      : nil

    let spanStart = stamp.milliseconds
    let spanEnd =
      index + 1 < shown.count
      ? shown[index + 1].milliseconds
      : spanStart + LyricsTiming.outroGapFallbackMs
    let rawProgress =
      spanEnd > spanStart ? (positionMs - spanStart) / (spanEnd - spanStart) : 1
    let progress = clamp01(rawProgress)
    let words = wordProgress(stamp.words, atMilliseconds: positionMs, lineEndMs: spanEnd)

    return FloatingStripModel(
      trackTitle: track.title ?? "", artistName: track.artist ?? "", current: current, next: next,
      lineProgress: progress, words: words)
  }

  /// Per-word fill fractions (`0...1`) and active word flag at `position`, or `[]`.
  static func wordProgress(
    _ words: [TimedWord]?, atMilliseconds position: Double, lineEndMs: Double
  ) -> [FloatingStripWord] {
    guard let words, !words.isEmpty else { return [] }
    let activeIdx = words.lastIndex { position >= $0.milliseconds }
    return words.indices.map { idx in
      let word = words[idx]
      let nextStart = idx + 1 < words.count ? words[idx + 1].milliseconds : lineEndMs
      let end = word.endMilliseconds ?? max(nextStart, word.milliseconds + fallbackWordDurationMs)
      let span = end - word.milliseconds
      let rawFill: Double =
        span > 0
        ? (position - word.milliseconds) / span
        : (position >= word.milliseconds ? 1 : 0)
      return FloatingStripWord(text: word.text, fill: clamp01(rawFill), isCurrent: idx == activeIdx)
    }
  }

  /// Clamp `value` into `0...1`.
  static func clamp01(_ value: Double) -> Double {
    min(max(value, 0), 1)
  }

  /// Default horizontally centered origin near the bottom of `bounds`.
  public static func defaultOrigin(
    size: StripSize, in bounds: StripBounds, bottomMargin: Double = defaultBottomMargin
  ) -> StripOrigin {
    let centeredX = bounds.minX + (bounds.width - size.width) / 2
    let maxY = bounds.minY + max(0, bounds.height - size.height)
    let clampedY = min(max(bounds.minY + bottomMargin, bounds.minY), maxY)
    return StripOrigin(originX: centeredX, originY: clampedY)
  }

  /// Clamp `origin` inside `bounds` and snap horizontally to exact center when within
  /// `snapThreshold` points of center.
  public static func snapOrigin(
    _ origin: StripOrigin, size: StripSize, in bounds: StripBounds,
    snapThreshold: Double = defaultSnapThreshold
  ) -> StripOrigin {
    let maxX = bounds.minX + max(0, bounds.width - size.width)
    let maxY = bounds.minY + max(0, bounds.height - size.height)
    var clampedX = min(max(origin.originX, bounds.minX), maxX)
    let clampedY = min(max(origin.originY, bounds.minY), maxY)
    let centeredX = bounds.minX + (bounds.width - size.width) / 2
    if abs(clampedX - centeredX) <= snapThreshold {
      clampedX = centeredX
    }
    return StripOrigin(originX: clampedX, originY: clampedY)
  }
}
